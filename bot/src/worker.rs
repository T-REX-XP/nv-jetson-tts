use crate::{db::Job, App};
use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use std::{
    path::Path,
    process::Stdio,
    sync::{atomic::Ordering, Arc},
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader, Lines},
    process::{Child, ChildStdin, ChildStdout, Command},
    time::{timeout, Instant},
};

struct Bridge {
    child: Child,
    input: ChildStdin,
    output: Lines<BufReader<ChildStdout>>,
}

impl Bridge {
    async fn start(app: &App) -> Result<Self> {
        let mut command = Command::new(&app.cfg.python);
        command
            .arg(&app.cfg.worker)
            .arg("--research")
            .arg(&app.cfg.research);
        if app.cfg.prewarm {
            command.arg("--prewarm");
        }
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .kill_on_drop(true)
            .spawn()
            .context("Starting synthesis bridge")?;
        let input = child.stdin.take().context("Worker stdin unavailable")?;
        let mut output =
            BufReader::new(child.stdout.take().context("Worker stdout unavailable")?).lines();
        let ready = timeout(Duration::from_secs(90), output.next_line())
            .await??
            .context("Worker exited during startup")?;
        let event: Value = serde_json::from_str(&ready).context("Invalid worker handshake")?;
        if event["type"] != "ready" {
            bail!("Worker is unavailable");
        }
        app.worker_ready.store(true, Ordering::Relaxed);
        Ok(Self {
            child,
            input,
            output,
        })
    }
    async fn stop(mut self, app: &App) {
        app.worker_ready.store(false, Ordering::Relaxed);
        let _ = self.child.kill().await;
    }
    async fn render(&mut self, app: &App, job: &Job, path: &Path) -> Result<(f64, f64)> {
        let mut request = json!({"text":job.text,"engine":job.prefs.engine,"voice":job.prefs.voice,"style":job.prefs.style,
            "speed":job.prefs.speed,"output":path});
        if let Some(mix) = &job.prefs.emotion_mix {
            request["emotion_mix"] = json!(mix);
        }
        if let Some(strength) = job.prefs.emotion_strength {
            request["emotion_strength"] = json!(strength);
        }
        self.input.write_all(request.to_string().as_bytes()).await?;
        self.input.write_all(b"\n").await?;
        self.input.flush().await?;
        let deadline = Instant::now() + Duration::from_secs(3600);
        loop {
            tokio::select! {
                line=self.output.next_line()=>{
                    let line=line?.context("Synthesis worker exited")?;
                    let event:Value=serde_json::from_str(&line).context("Invalid synthesis response")?;
                    match event["type"].as_str(){
                        Some("progress")=>app.db.progress(&job.id,event["completed"].as_i64().unwrap_or(0),event["total"].as_i64().unwrap_or(0),event["work_completed"].as_i64().unwrap_or(0),event["work_total"].as_i64().unwrap_or(0),event["rendered_seconds"].as_f64().unwrap_or(0.0))?,
                        Some("done")=>return Ok((event["audio_seconds"].as_f64().context("Missing audio duration")?,event["synthesis_seconds"].as_f64().context("Missing synthesis duration")?)),
                        Some("error")=>bail!("{}",event["message"].as_str().unwrap_or("Synthesis failed")),
                        _=>bail!("Unrecognized worker event"),
                    }
                }
                _=tokio::time::sleep(Duration::from_millis(250))=>{
                    if app.db.cancelled(&job.id)? { bail!("Job cancelled"); }
                    if Instant::now()>deadline { bail!("Synthesis exceeded its one-hour time limit"); }
                }
            }
        }
    }
}

pub async fn run(app: Arc<App>) {
    let mut bridge = None;
    // Keep the GPU graph resident between jobs whenever it is selected.
    if app.cfg.prewarm {
        match Bridge::start(&app).await {
            Ok(value) => bridge = Some(value),
            Err(error) => tracing::warn!(%error,"Worker startup failed; will retry on demand"),
        }
    }
    let engines = app
        .cfg
        .engines()
        .iter()
        .map(|engine| engine.id.into())
        .collect::<Vec<String>>();
    loop {
        let job = match app.db.claim("jetson", &engines) {
            Ok(Some(job)) => job,
            Ok(None) => {
                tokio::select! { _=app.wake.notified()=>{}, _=tokio::time::sleep(Duration::from_secs(2))=>{} }
                continue;
            }
            Err(error) => {
                tracing::error!(%error,"Queue lookup failed");
                tokio::time::sleep(Duration::from_secs(2)).await;
                continue;
            }
        };
        let id = job.id.clone();
        match process(&app, &job, &mut bridge).await {
            Ok(()) => {
                app.delivery_wake.notify_one();
                tracing::info!(%id,"Job complete");
            }
            Err(error) => {
                tracing::warn!(%id,%error,"Job ended unsuccessfully");
                if let Err(db_error) = app.db.fail(
                    &id,
                    &error.to_string().chars().take(500).collect::<String>(),
                ) {
                    tracing::error!(%db_error,"Failed to record job state");
                }
                app.delivery_wake.notify_one();
                if let Some(value) = bridge.take() {
                    value.stop(&app).await;
                }
                let _ = tokio::fs::remove_dir_all(app.cfg.job_dir(&id)).await;
            }
        }
    }
}

async fn process(app: &App, job: &Job, bridge: &mut Option<Bridge>) -> Result<()> {
    let folder = app.cfg.job_dir(&job.id);
    tokio::fs::create_dir_all(&folder).await?;
    let wave = folder.join("source.wav");
    if app.db.cancelled(&job.id)? {
        bail!("Job cancelled");
    }
    if bridge.is_none() {
        *bridge = Some(Bridge::start(app).await?);
    }
    if app.db.cancelled(&job.id)? {
        bail!("Job cancelled");
    }
    let (audio, seconds) = bridge
        .as_mut()
        .context("Worker missing")?
        .render(app, job, &wave)
        .await?;
    finish(app, job, audio, seconds).await
}

pub async fn finish(app: &App, job: &Job, audio: f64, seconds: f64) -> Result<()> {
    let wave = app.cfg.job_dir(&job.id).join("source.wav");
    let output = app.cfg.audio_path(&job.id, &job.prefs.format);
    if app.db.cancelled(&job.id)? {
        bail!("Job cancelled");
    }
    app.db.begin_encoding(&job.id, audio, seconds)?;
    let mut encoded = false;
    if job.prefs.format != "wav" {
        for node in crate::cluster::transcode_targets(app, &job.prefs.format) {
            app.db.encoding_node(&job.id, &node.id)?;
            match crate::remote::transcode(&node, &wave, &output, &job.prefs.format).await {
                Ok(()) => {
                    encoded = true;
                    break;
                }
                Err(error) => {
                    tracing::warn!(%error,node=%node.id,"Remote audio encoding failed; trying the next encoder")
                }
            }
        }
    }
    if !encoded {
        app.db.encoding_node(&job.id, "jetson")?;
        encode(app, &wave, &output, &job.prefs.format).await?;
    }
    if wave != output && wave.exists() {
        let _ = tokio::fs::remove_file(&wave).await;
    }
    let bytes = tokio::fs::metadata(&output).await?.len();
    if bytes == 0 {
        bail!("Encoder produced an empty file");
    }
    if !app.db.finish(&job.id, audio, seconds, bytes as i64)? {
        bail!("Job cancelled");
    }
    Ok(())
}

async fn encode(app: &App, input: &Path, output: &Path, format: &str) -> Result<()> {
    if format == "wav" {
        tokio::fs::rename(input, output).await?;
        return Ok(());
    }
    let mut command = Command::new(&app.cfg.ffmpeg);
    command
        .args(["-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i"])
        .arg(input)
        .args(["-vn", "-ac", "1"]);
    match format {
        "mp3" => {
            command.args(["-c:a", "libmp3lame", "-b:a", "64k"]);
        }
        "opus" => {
            command.args([
                "-c:a",
                "libopus",
                "-b:a",
                "48k",
                "-application",
                "voip",
                "-ar",
                "48000",
            ]);
        }
        "m4b" => {
            command.args([
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                "-f",
                "mp4",
                "-movflags",
                "+faststart",
                "-metadata",
                "title=Jetson audiobook",
            ]);
        }
        _ => bail!("Invalid output format"),
    }
    let result = timeout(
        Duration::from_secs(900),
        command.arg(output).kill_on_drop(true).output(),
    )
    .await??;
    if !result.status.success() {
        bail!(
            "Audio encoding failed: {}",
            String::from_utf8_lossy(&result.stderr)
                .chars()
                .take(300)
                .collect::<String>()
        );
    }
    Ok(())
}
