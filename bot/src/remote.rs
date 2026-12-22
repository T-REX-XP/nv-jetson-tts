use crate::{db::Job, model::stream_rate, worker, App};
use anyhow::{bail, Context, Result};
use base64::{engine::general_purpose::STANDARD, Engine};
use reqwest::{Client, Response};
use serde_json::{json, Value};
use std::{
    sync::{atomic::Ordering, Arc},
    time::Duration,
};
use tokio::{
    fs,
    io::{AsyncSeekExt, AsyncWriteExt},
    time::{timeout, Instant},
};
use tokio_util::io::ReaderStream;

fn client() -> Result<Client> {
    Ok(Client::builder()
        .connect_timeout(Duration::from_secs(3))
        .redirect(reqwest::redirect::Policy::none())
        .no_proxy()
        .build()?)
}

pub async fn direct_book(app: &App, input: &Value) -> Result<Value> {
    let response = client()?
        .post(format!(
            "{}/direct-book",
            app.cfg
                .cm5_url
                .as_deref()
                .context("Orange Pi worker is not configured")?
        ))
        .bearer_auth(app.cfg.cm5_token.as_deref().context("NPU token missing")?)
        .timeout(Duration::from_secs(960))
        .json(input)
        .send()
        .await?
        .error_for_status()?;
    Ok(response.json().await?)
}

pub async fn mix_book(
    app: &App,
    archive: &std::path::Path,
    output: &std::path::Path,
) -> Result<f64> {
    let file = fs::File::open(archive).await?;
    let length = file.metadata().await?.len();
    let mut response = client()?
        .post(format!(
            "{}/mix-book",
            app.cfg
                .cm5_url
                .as_deref()
                .context("Orange Pi worker is not configured")?
        ))
        .bearer_auth(app.cfg.cm5_token.as_deref().context("NPU token missing")?)
        .timeout(Duration::from_secs(600))
        .header("Content-Type", "application/zip")
        .header("Content-Length", length)
        .body(reqwest::Body::wrap_stream(ReaderStream::new(file)))
        .send()
        .await?
        .error_for_status()?;
    let samples = response
        .headers()
        .get("x-audio-samples")
        .context("Mixer sample count missing")?
        .to_str()?
        .parse::<u64>()?;
    let expected = response
        .content_length()
        .context("Mixer audio size missing")?;
    if samples == 0 || expected != samples * 2 + 44 || expected > 128 * 1024 * 1024 {
        bail!("Invalid soundtrack audio size");
    }
    let mut file = fs::File::create(output).await?;
    let mut received = 0;
    while let Some(chunk) = response.chunk().await? {
        received += chunk.len() as u64;
        if received > expected {
            bail!("Soundtrack response exceeds declared size");
        }
        file.write_all(&chunk).await?;
    }
    file.flush().await?;
    if received != expected {
        bail!("Incomplete soundtrack audio");
    }
    Ok(samples as f64 / 24000.0)
}

pub async fn mix_demo(app: &App, settings: &Value) -> Result<Vec<u8>> {
    let response = timeout(
        Duration::from_secs(20),
        client()?
            .post(format!(
                "{}/mix-demo",
                app.cfg
                    .cm5_url
                    .as_deref()
                    .context("Orange Pi worker is not configured")?
            ))
            .bearer_auth(app.cfg.cm5_token.as_deref().context("NPU token missing")?)
            .json(settings)
            .send(),
    )
    .await??
    .error_for_status()?;
    if response
        .content_length()
        .is_none_or(|length| length == 0 || length > 8 * 1024 * 1024)
    {
        bail!("Invalid mix audio size");
    }
    let audio = timeout(Duration::from_secs(20), response.bytes()).await??;
    if audio.len() < 44 || &audio[..4] != b"RIFF" {
        bail!("Invalid mix WAV");
    }
    Ok(audio.to_vec())
}

async fn health(app: &App, client: &Client) -> Result<Value> {
    let response = timeout(
        Duration::from_secs(3),
        client
            .get(format!(
                "{}/health",
                app.cfg.cm5_url.as_deref().context("NPU URL missing")?
            ))
            .bearer_auth(app.cfg.cm5_token.as_deref().context("NPU token missing")?)
            .send(),
    )
    .await??;
    let status: Value =
        timeout(Duration::from_secs(3), response.error_for_status()?.json()).await??;
    if status["ready"] != true {
        bail!("NPU worker is warming up");
    }
    Ok(status)
}

pub async fn monitor(app: Arc<App>) {
    let Ok(client) = client() else { return };
    loop {
        let status = health(&app, &client).await;
        app.cm5_online.store(status.is_ok(), Ordering::Relaxed);
        if let Ok(mut value) = app.cm5_status.lock() {
            *value = status.unwrap_or_else(|_| json!({"ready":false,"node":"orange-pi-cm5"}));
        }
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

pub async fn run(app: Arc<App>) {
    let Ok(client) = client() else { return };
    loop {
        let idle = health(&app, &client)
            .await
            .is_ok_and(|value| value["busy"] == false);
        if idle {
            match app.db.claim(true) {
                Ok(Some(job)) => {
                    if let Err(error) = process(&app, &client, &job).await {
                        tracing::warn!(id=%job.id,%error,"CM5 job failed");
                        let _ = app.db.fail(
                            &job.id,
                            &error.to_string().chars().take(500).collect::<String>(),
                        );
                        let _ = fs::remove_dir_all(app.cfg.job_dir(&job.id)).await;
                    } else {
                        tracing::info!(id=%job.id,"CM5 job complete");
                    }
                    app.delivery_wake.notify_one();
                    app.wake.notify_waiters();
                    continue;
                }
                Ok(None) => {}
                Err(error) => tracing::warn!(%error,"CM5 queue lookup failed"),
            }
        }
        tokio::select! { _=app.wake.notified()=>{}, _=tokio::time::sleep(Duration::from_millis(800))=>{} }
    }
}

fn wav_header(rate: u32, length: u32) -> Vec<u8> {
    let mut header = Vec::with_capacity(44);
    header.extend(b"RIFF");
    header.extend((36 + length).to_le_bytes());
    header.extend(b"WAVEfmt ");
    header.extend(16_u32.to_le_bytes());
    header.extend(1_u16.to_le_bytes()); // PCM
    header.extend(1_u16.to_le_bytes()); // mono
    header.extend(rate.to_le_bytes());
    header.extend((rate * 2).to_le_bytes());
    header.extend(2_u16.to_le_bytes());
    header.extend(16_u16.to_le_bytes());
    header.extend(b"data");
    header.extend(length.to_le_bytes());
    header
}

async fn render(app: &App, job: &Job, mut response: Response, rate: u32) -> Result<(f64, f64)> {
    let measured_rate = response
        .headers()
        .get("x-audio-sample-rate")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u32>().ok());
    if measured_rate != Some(rate) {
        bail!("CM5 sample rate mismatch");
    }
    let folder = app.cfg.job_dir(&job.id);
    fs::create_dir_all(&folder).await?;
    let partial = folder.join("source.wav.partial");
    let mut file = fs::File::create(&partial).await?;
    file.write_all(&wav_header(rate, 0)).await?;
    let mut received = 0_u32;
    let mut pending = Vec::new();
    let mut complete = false;
    let mut synthesis_seconds = 0.0;
    let deadline = Instant::now() + Duration::from_secs(3600);
    let mut last_data = Instant::now();
    let mut cancel = tokio::time::interval(Duration::from_millis(200));
    while !complete {
        tokio::select! {
            chunk=response.chunk()=>{
                let chunk = chunk?.context("CM5 stream ended before completion")?;
                last_data = Instant::now();
                pending.extend_from_slice(&chunk);
                while let Some(end) = pending.iter().position(|byte| *byte == b'\n') {
                    if end > 100_000 { bail!("Invalid CM5 event size"); }
                    let event: Value = serde_json::from_slice(&pending[..end]).context("Invalid CM5 event")?;
                    pending.drain(..=end);
                    match event["type"].as_str() {
                        Some("audio") => {
                            let pcm = STANDARD.decode(event["pcm"].as_str().context("Missing CM5 PCM")?)?;
                            if pcm.is_empty() || pcm.len() % 2 != 0 { bail!("Invalid CM5 PCM"); }
                            received = received.checked_add(pcm.len() as u32).filter(|n| *n < u32::MAX-36).context("Audio too large")?;
                            file.write_all(&pcm).await?;
                            file.flush().await?;
                        }
                        Some("progress") => app.db.progress(&job.id,event["completed"].as_i64().unwrap_or(0),
                            event["total"].as_i64().unwrap_or(0),event["work_completed"].as_i64().unwrap_or(0),
                            event["work_total"].as_i64().unwrap_or(0),received as f64/(rate as f64*2.0))?,
                        Some("done") => {
                            if received == 0 || event["samples"].as_u64() != Some((received/2) as u64) {
                                bail!("Incomplete CM5 audio");
                            }
                            synthesis_seconds = event["synthesis_seconds"].as_f64().filter(|v|v.is_finite() && *v>0.0).context("Invalid remote timing")?;
                            complete = true;
                            break;
                        }
                        Some("error") => bail!("CM5: {}",event["message"].as_str().unwrap_or("Synthesis failed")),
                        _ => bail!("Unknown CM5 event"),
                    }
                }
                if pending.len()>100_000 { bail!("Invalid CM5 event size"); }
            }
            _=cancel.tick()=>{
                if app.db.cancelled(&job.id)? { bail!("Job cancelled"); }
                if Instant::now()>deadline || last_data.elapsed()>Duration::from_secs(60) { bail!("CM5 stream timed out"); }
            }
        }
    }
    file.seek(std::io::SeekFrom::Start(0)).await?;
    file.write_all(&wav_header(rate, received)).await?;
    file.flush().await?;
    drop(file);
    fs::rename(partial, folder.join("source.wav")).await?;
    Ok((received as f64 / (rate as f64 * 2.0), synthesis_seconds))
}

async fn process(app: &App, client: &Client, job: &Job) -> Result<()> {
    let rate = stream_rate(&job.prefs.engine).context("No remote sample rate")?;
    if app.db.cancelled(&job.id)? {
        bail!("Job cancelled");
    }
    let response = timeout(Duration::from_secs(30), client.post(format!("{}/render", app.cfg.cm5_url.as_deref().context("CM5 URL missing")?))
        .bearer_auth(app.cfg.cm5_token.as_deref().context("CM5 token missing")?)
        .json(&json!({"text":job.text,"engine":job.prefs.engine,"voice":job.prefs.voice,"style":job.prefs.style,"speed":job.prefs.speed}))
        .send()).await??.error_for_status()?;
    let (audio, seconds) = render(app, job, response, rate).await?;
    worker::finish(app, job, audio, seconds).await
}
