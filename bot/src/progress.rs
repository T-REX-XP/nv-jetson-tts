use crate::{
    db::{Job, ProgressSnapshot},
    model::engine,
};
use std::collections::HashMap;

#[derive(Clone, Copy)]
pub struct Estimate {
    pub position: Option<usize>,
    pub remaining: Option<f64>,
    pub paused: bool,
}

// Text-weighted progress is exact for emitted work units. Old jobs retain their chunk-based progress.
fn fraction(job: &Job) -> f64 {
    if job.state == "completed" || job.phase == "encoding" {
        return 1.0;
    }
    let (done, total) = if job.work_total > 0 {
        (job.work_completed, job.work_total)
    } else {
        (job.completed, job.total)
    };
    if total > 0 {
        (done as f64 / total as f64).clamp(0.0, 1.0)
    } else {
        0.0
    }
}

fn audio_seconds(job: &Job) -> f64 {
    if let Some(duration) = job.duration {
        return duration;
    }
    let part = fraction(job);
    if part >= 0.1 && job.rendered_seconds > 0.0 {
        return job.rendered_seconds / part;
    }
    (job.chars as f64 / (14.0 * job.prefs.speed)).max(job.rendered_seconds)
}

// Before enough real jobs exist, the rates approximate the measured Nano benchmarks.
fn synthesis_seconds(job: &Job, rates: &HashMap<String, f64>) -> f64 {
    estimate_synthesis(&job.prefs, job.chars as usize, rates)
}

pub(crate) fn estimate_synthesis(
    prefs: &crate::model::Prefs,
    chars: usize,
    rates: &HashMap<String, f64>,
) -> f64 {
    let adjusted_chars = chars as f64 / prefs.speed;
    if let Some(rate) = rates
        .get(&prefs.engine)
        .filter(|rate| rate.is_finite() && **rate > 0.0)
    {
        return (adjusted_chars * rate + 0.5).max(1.0);
    }
    let (rate, startup) = match prefs.engine.as_str() {
        "liltts-gpu" => (0.008, 1.0),
        "liltts-cpu" => (0.028, 4.0),
        "piper-lada" => (0.014, 4.0),
        "piper-rknn-lada" => (0.005, 0.6),
        "piper-rknn-medium" => (0.009, 1.2),
        "supertonic-rknn-v3" => (0.045, 2.0),
        "supertonic-cm5-v3" => (0.060, 2.0),
        "grainspeech-cm5-native" => (0.012, 0.6),
        "mova-tts" => (0.26, 2.0),
        // Measured median RTF 44.04 at ~14.8 chars per audio second
        // (results/fishspeech/rtf-cm5.json) -> ~3.0 wall seconds per char;
        // 30 s startup covers a just-loaded sidecar's first-render warm-up.
        "fish-speech-uk" => (3.0, 30.0),
        "holos-int8" => (0.08, 7.0),
        "holos-cuda" => (0.09, 6.0),
        "holos-rknn-acoustic" => (0.08, 2.0),
        _ => (0.023, 4.0),
    };
    adjusted_chars * rate + startup
}

fn encoding_seconds(job: &Job) -> f64 {
    if job.prefs.format == "wav" {
        0.5
    } else {
        0.5 + audio_seconds(job) * 0.02
    }
}

fn upload_seconds(job: &Job) -> f64 {
    let estimated_bytes = audio_seconds(job)
        * match job.prefs.format.as_str() {
            "wav" => 48_000.0,
            "opus" => 6_000.0,
            _ => 8_000.0,
        };
    2.0 + job
        .bytes
        .map(|bytes| bytes as f64)
        .unwrap_or(estimated_bytes)
        / 1_048_576.0
}

pub(crate) fn processing_remaining(job: &Job, rates: &HashMap<String, f64>, now: i64) -> f64 {
    let planned = synthesis_seconds(job, rates);
    let encode = encoding_seconds(job);
    if job.state == "queued" {
        return planned + encode;
    }
    if job.cancel_requested {
        return 1.0;
    }
    let elapsed = (now - job.started.unwrap_or(now)).max(0) as f64;
    if job.phase == "encoding" {
        let encoding_elapsed = (elapsed - job.synthesis_seconds.unwrap_or(elapsed)).max(0.0);
        return (encode - encoding_elapsed).max(0.5);
    }
    let part = fraction(job);
    // Blend observed characters/second with the historical estimate once enough text is rendered.
    let historical = planned * (1.0 - part);
    let remaining = if (0.1..1.0).contains(&part) {
        let observed = elapsed * (1.0 - part) / part;
        observed * 0.75 + historical * 0.25
    } else if part >= 1.0 {
        0.0
    } else {
        historical
    };
    remaining + encode
}

pub fn terminal(job: &Job) -> bool {
    matches!(job.state.as_str(), "failed" | "cancelled")
        || (job.state == "completed"
            && matches!(
                job.delivery.as_str(),
                "sent" | "failed" | "expired" | "local"
            ))
}

pub fn estimates(snapshot: &ProgressSnapshot, now: i64) -> HashMap<String, Estimate> {
    let mut result = HashMap::new();
    let mut loads = vec![0.0_f64; snapshot.slots.len()];
    let mut ahead: Vec<&Job> = Vec::new();
    for job in &snapshot.jobs {
        let estimate = if matches!(job.state.as_str(), "queued" | "running") {
            let processing = processing_remaining(job, &snapshot.engine_rates, now);
            let running = job.state == "running";
            let finish = if running {
                if let Some(i) = snapshot
                    .slots
                    .iter()
                    .position(|slot| job.node_id.as_deref() == Some(&slot.id))
                {
                    loads[i] = loads[i].max(processing);
                }
                Some(processing)
            } else {
                reserve(snapshot, &mut loads, &job.prefs.engine, processing)
            };
            let paused = snapshot.paused && !running;
            let position = 1 + ahead
                .iter()
                .filter(|previous| {
                    previous.prefs.engine == job.prefs.engine
                        || snapshot.slots.iter().any(|slot| {
                            slot.engines.contains(&previous.prefs.engine)
                                && slot.engines.contains(&job.prefs.engine)
                        })
                })
                .count();
            ahead.push(job);
            Estimate {
                position: Some(position),
                remaining: if paused || job.cancel_requested {
                    None
                } else {
                    finish.map(|t| t + upload_seconds(job))
                },
                paused,
            }
        } else {
            nonqueued_estimate(job, now)
        };
        result.insert(job.id.clone(), estimate);
    }
    result
}

pub fn reserve(
    snapshot: &ProgressSnapshot,
    loads: &mut [f64],
    engine: &str,
    duration: f64,
) -> Option<f64> {
    let (index, _) = snapshot
        .slots
        .iter()
        .enumerate()
        .filter(|(_, slot)| slot.engines.iter().any(|id| id == engine))
        .min_by(|(a, _), (b, _)| loads[*a].total_cmp(&loads[*b]))?;
    loads[index] += duration;
    Some(loads[index])
}

pub fn queue_loads(snapshot: &ProgressSnapshot, now: i64) -> Vec<f64> {
    let mut loads = vec![0.0_f64; snapshot.slots.len()];
    for job in &snapshot.jobs {
        let duration = processing_remaining(job, &snapshot.engine_rates, now);
        if job.state == "running" {
            if let Some(i) = snapshot
                .slots
                .iter()
                .position(|slot| job.node_id.as_deref() == Some(&slot.id))
            {
                loads[i] = loads[i].max(duration);
            }
        } else if job.state == "queued" {
            reserve(snapshot, &mut loads, &job.prefs.engine, duration);
        }
    }
    loads
}

pub fn nonqueued_estimate(job: &Job, now: i64) -> Estimate {
    let remaining = if job.state == "completed" {
        match job.delivery.as_str() {
            "sent" | "local" => Some(0.0),
            "sending" => Some(upload_seconds(job)),
            "pending" => Some((job.next_attempt - now).max(0) as f64 + upload_seconds(job)),
            _ => None,
        }
    } else {
        None
    };
    Estimate {
        position: None,
        remaining,
        paused: false,
    }
}

fn time_label(seconds: f64) -> String {
    if seconds <= 0.0 {
        return "0s".into();
    }
    // Round longer estimates to five-second increments rather than implying precise deadlines.
    let seconds = (if seconds > 10.0 {
        (seconds / 5.0).ceil() * 5.0
    } else {
        seconds.ceil()
    }) as u64;
    if seconds >= 3600 {
        format!("~{}h {}m", seconds / 3600, (seconds / 60) % 60)
    } else if seconds >= 60 {
        format!("~{}m {}s", seconds / 60, seconds % 60)
    } else {
        format!("~{seconds}s")
    }
}

fn duration_label(seconds: f64) -> String {
    let seconds = seconds.round().max(0.0) as u64;
    if seconds >= 3600 {
        format!(
            "{}h {}m {}s",
            seconds / 3600,
            (seconds / 60) % 60,
            seconds % 60
        )
    } else if seconds >= 60 {
        format!("{}m {}s", seconds / 60, seconds % 60)
    } else {
        format!("{seconds}s")
    }
}

fn generation_label(job: &Job) -> Option<String> {
    let seconds = job.synthesis_seconds.filter(|seconds| *seconds > 0.0)?;
    let duration = job.duration?;
    let elapsed = if seconds < 60.0 {
        format!("{seconds:.1}s")
    } else {
        duration_label(seconds)
    };
    Some(format!(
        "Generated in {elapsed} · {:.1}× real time",
        duration / seconds
    ))
}

fn voice_label(job: &Job) -> String {
    let label = engine(&job.prefs.engine)
        .map(|engine| format!("{} · {}", engine.name, engine.backend))
        .unwrap_or_else(|| job.prefs.engine.clone());
    format!("{label} · {}", job.prefs.voice)
}

fn escape_html(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

pub fn text(job: &Job, estimate: Estimate, now: i64) -> String {
    let (icon, stage) = match job.state.as_str() {
        "queued" if estimate.paused => ("⏸", "Waiting (queue paused)"),
        "queued" => ("⏳", "Queued"),
        "running" if job.cancel_requested => ("🛑", "Cancelling"),
        "running" => match job.phase.as_str() {
            "starting" => ("⚙️", "Starting synthesis"),
            "encoding" => ("⚙️", "Encoding audio"),
            _ => ("🎙", "Synthesizing speech"),
        },
        "completed" => match job.delivery.as_str() {
            "sent" => ("✅", "Audio delivered"),
            "sending" => ("📤", "Uploading audio"),
            "pending" if job.delivery_attempts > 0 => ("⏳", "Waiting for delivery retry"),
            "pending" => ("📤", "Audio ready, awaiting upload"),
            "failed" => ("⚠️", "Audio ready, delivery failed"),
            "expired" => ("⌛", "Audio expired"),
            _ => ("✅", "Completed"),
        },
        "cancelled" => ("🛑", "Cancelled"),
        "failed" => ("⚠️", "Synthesis failed"),
        _ => ("⚙️", "Processing"),
    };
    let pct = (fraction(job) * 100.0).floor() as usize;
    let bar = format!("{}{}", "█".repeat(pct / 10), "░".repeat(10 - pct / 10));
    let position = match estimate.position {
        Some(1) if job.state == "running" => "1 (processing now)".into(),
        Some(n) => format!("{n} ({} ahead)", n - 1),
        None => "— (left queue)".into(),
    };
    let eta = if estimate.paused {
        "Queue paused".into()
    } else {
        estimate
            .remaining
            .map(time_label)
            .unwrap_or_else(|| "—".into())
    };
    let mut text = format!("<b>Jetson TTS</b> · Job <code>{}</code>\n{icon} <b>{stage}</b>\n\n<code>{bar}</code> <b>{pct}%</b>", &job.id[..8]);
    if job.total > 0 {
        text.push_str(&format!(" · {}/{} segments", job.completed, job.total));
    }
    text.push_str(&format!(
        "\n📋 Queue position: {position}\n⏳ Estimated time remaining: {eta}"
    ));
    if let Some(started) = job.started {
        let elapsed = (job.finished.unwrap_or(now) - started).max(0) as f64;
        let label = if job.finished.is_some() {
            "Render time"
        } else {
            "Elapsed"
        };
        text.push_str(&format!("\n⏱ {label}: {}", duration_label(elapsed)));
    }

    if let Some(duration) = job.duration {
        text.push_str(&format!(
            "\n\n🎧 Audio duration: {}",
            duration_label(duration)
        ));
    } else if job.rendered_seconds > 0.0 {
        text.push_str(&format!(
            "\n\n🎧 Audio rendered: {}",
            duration_label(job.rendered_seconds)
        ));
        if job.state == "running" {
            text.push_str(&format!(" / ~{}", duration_label(audio_seconds(job))));
        }
    } else if matches!(job.state.as_str(), "queued" | "running") {
        text.push_str(&format!(
            "\n\n🎧 Est. audio duration: ~{}",
            duration_label(audio_seconds(job))
        ));
    }
    if let Some(generation) = generation_label(job) {
        text.push_str(&format!("\n⚡ {generation}"));
    }
    text.push_str(&format!(
        "\n\n🔊 {}\n🎚 {} · {}× · {}",
        escape_html(&voice_label(job)),
        escape_html(&job.prefs.format.to_uppercase()),
        job.prefs.speed,
        escape_html(&job.prefs.style)
    ));
    if let Some(error) = job.error.as_ref().or(job.delivery_error.as_ref()) {
        text.push_str(&format!(
            "\n\n⚠️ {}",
            escape_html(&error.chars().take(250).collect::<String>())
        ));
    }
    text
}

pub fn caption(job: &Job, index: usize, total: usize) -> String {
    let mut text = format!(
        "🎧 {} · {}",
        duration_label(audio_seconds(job)),
        job.prefs.format.to_uppercase()
    );
    if total > 1 {
        text.push_str(&format!(" total · Part {}/{}", index + 1, total));
    }
    if let Some(generation) = generation_label(job) {
        text.push_str(&format!("\n⚡ {generation}"));
    }
    text.push_str(&format!("\n🔊 {} · Job {}", voice_label(job), &job.id[..8]));
    text
}
