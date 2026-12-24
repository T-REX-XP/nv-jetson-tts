use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};
use std::{
    env,
    net::SocketAddr,
    path::PathBuf,
    time::{SystemTime, UNIX_EPOCH},
};

pub const FORMATS: &[&str] = &["mp3", "opus", "wav", "m4b"];
pub const SPEEDS: &[f64] = &[0.8, 1.0, 1.2, 1.5];

/// Coordinator build identity reported in the cluster status: the build
/// version when one was baked in (TTS_BUILD_VERSION, exported by CI and the
/// Jetson runbook), else the crate version. Node agents report their own
/// TTS_NODE_VERSION / VERSION file instead (cluster_agent.py node_version).
pub const VERSION: &str = match option_env!("TTS_BUILD_VERSION") {
    Some(version) => version,
    None => env!("CARGO_PKG_VERSION"),
};
pub const STYLES: &[&str] = &[
    "neutral",
    "excited",
    "angry",
    "happy",
    "annoyed",
    "sad",
    "surprised",
    "thoughtful",
    "curious",
    "whispers",
    "shouting",
    "sarcastic",
    "laughing",
];

#[derive(Clone, Copy, Serialize)]
pub struct Engine {
    pub id: &'static str,
    pub name: &'static str,
    pub language: &'static str,
    pub voices: &'static [&'static str],
    pub styles: &'static [&'static str],
    pub backend: &'static str,
    pub speeds: &'static [f64],
}
const SUPERTONIC_VOICES: &[&str] = &["M1", "M2", "M3", "M4", "M5", "F1", "F2", "F3", "F4", "F5"];
const HOLOS_VOICES: &[&str] = &[
    "male-baritone-mature-warm",
    "female-mezzo-young-light",
    "male-bass-adult-ringing",
];
const MOVA_VOICES: &[&str] = &["tetiana", "mykyta", "oleksa"];
const FISH_VOICES: &[&str] = &["tetiana"];

pub const ENGINES: &[Engine] = &[
    Engine {
        id: "liltts-gpu",
        name: "liltts",
        language: "Ukrainian",
        voices: &["Siren", "Boyd"],
        styles: STYLES,
        backend: "CUDA",
        speeds: SPEEDS,
    },
    Engine {
        id: "liltts-cpu",
        name: "liltts",
        language: "Ukrainian",
        voices: &["Siren", "Boyd"],
        styles: STYLES,
        backend: "CPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "piper-lada",
        name: "Piper Lada",
        language: "Ukrainian",
        voices: &["lada"],
        styles: &["neutral"],
        backend: "CPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "piper-medium",
        name: "Piper Medium",
        language: "Ukrainian",
        voices: &["lada", "mykyta", "tetiana"],
        styles: &["neutral"],
        backend: "CPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "piper-rknn-lada",
        name: "Piper Lada",
        language: "Ukrainian",
        voices: &["lada"],
        styles: &["neutral"],
        backend: "RK3588 NPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "piper-rknn-medium",
        name: "Piper Medium",
        language: "Ukrainian",
        voices: &["lada", "mykyta", "tetiana"],
        styles: &["neutral"],
        backend: "RK3588 NPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "piper-english",
        name: "Piper English",
        language: "English",
        voices: &["lessac"],
        styles: &["neutral"],
        backend: "CPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "holos-int8",
        name: "HolosTTS INT8",
        language: "Ukrainian",
        voices: HOLOS_VOICES,
        styles: &["neutral"],
        backend: "CPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "holos-cuda",
        name: "HolosTTS",
        language: "Ukrainian",
        voices: HOLOS_VOICES,
        styles: &["neutral"],
        backend: "Jetson CUDA decoder + CPU frontend",
        speeds: SPEEDS,
    },
    Engine {
        id: "holos-rknn-acoustic",
        name: "HolosTTS",
        language: "Ukrainian",
        voices: HOLOS_VOICES,
        styles: &["neutral"],
        backend: "RK3588 NPU acoustic + CPU vocoder",
        speeds: SPEEDS,
    },
    Engine {
        id: "supertonic-rknn-v3",
        name: "Supertonic 3",
        language: "Ukrainian",
        voices: SUPERTONIC_VOICES,
        styles: &["neutral"],
        backend: "RK3588 NPU + CPU estimator",
        speeds: SPEEDS,
    },
    Engine {
        id: "supertonic-cm5-v3",
        name: "Supertonic 3",
        language: "Ukrainian",
        voices: SUPERTONIC_VOICES,
        styles: &["neutral"],
        backend: "RK3588 CPU",
        speeds: SPEEDS,
    },
    Engine {
        id: "grainspeech-cm5-native",
        name: "GrainSpeech",
        language: "Ukrainian",
        voices: &["uk-serhiy", "uk-tetiana", "uk-mykyta", "uk-oleksa"],
        styles: &["neutral"],
        backend: "RK3588 CPU (NEON)",
        speeds: &[1.0],
    },
    Engine {
        id: "mova-tts",
        name: "mova-tts",
        language: "Ukrainian",
        voices: MOVA_VOICES,
        styles: &["neutral"],
        backend: "RK3588 CPU (llama.cpp)",
        speeds: &[1.0],
    },
    Engine {
        id: "fish-speech-uk",
        name: "fish-speech-uk",
        language: "Ukrainian",
        voices: FISH_VOICES,
        styles: &["neutral"],
        backend: "RK3588 CPU (fish-speech)",
        speeds: &[1.0],
    },
];

pub fn engine(id: &str) -> Option<&'static Engine> {
    ENGINES.iter().find(|e| e.id == id)
}
pub fn remote_engine(id: &str) -> bool {
    id.contains("-rknn-") || id.contains("-cm5-") || id == "mova-tts" || id == "fish-speech-uk"
}
pub fn node_pause_key(remote: bool) -> &'static str {
    if remote {
        "cm5_paused"
    } else {
        "jetson_paused"
    }
}
pub fn stream_rate(id: &str) -> Option<u32> {
    match id {
        "liltts-gpu"
        | "liltts-cpu"
        | "holos-int8"
        | "holos-cuda"
        | "holos-rknn-acoustic"
        | "mova-tts" => Some(24000),
        "piper-rknn-lada" | "piper-lada" => Some(16000),
        "piper-rknn-medium" | "piper-medium" | "piper-english" | "grainspeech-cm5-native" => {
            Some(22050)
        }
        "supertonic-rknn-v3" | "supertonic-cm5-v3" | "fish-speech-uk" => Some(44100),
        _ => None,
    }
}

/// Remote render stream timeouts: (idle seconds between bytes, total seconds).
/// The default (60, 3600) fits the fast engines. The fish-speech batch lane
/// renders at the measured median RTF 44.04 (results/fishspeech/rtf-cm5.json):
/// its first audio byte follows the reference prefill plus the first 256-token
/// VQGAN decode block (~19 min at the measured ~0.49 tokens/s), later bytes
/// arrive ~9 min apart, and a 5-minute chapter needs ~4 h — so it gets
/// (3600, 12 * 3600). Never the default engine; batch lane only.
pub fn stream_timeouts(id: &str) -> (u64, u64) {
    match id {
        "fish-speech-uk" => (3600, 12 * 3600),
        _ => (60, 3600),
    }
}
pub fn extension(format: &str) -> &str {
    if format == "opus" {
        "ogg"
    } else {
        format
    }
}
pub fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Prefs {
    pub engine: String,
    pub voice: String,
    pub style: String,
    pub format: String,
    pub speed: f64,
    /// Emotion mixer: style tag -> weight in [-1, 1] (reference worker.js mixWeights).
    /// Additive: None means "no mixer", existing jobs and payloads unchanged.
    #[serde(default)]
    pub emotion_mix: Option<std::collections::BTreeMap<String, f64>>,
    /// Emotion strength multiplier (reference style_strength, UI 0-2, model 0-4).
    #[serde(default)]
    pub emotion_strength: Option<f64>,
}

impl Default for Prefs {
    fn default() -> Self {
        Self {
            engine: "liltts-gpu".into(),
            voice: "Siren".into(),
            style: "neutral".into(),
            format: "mp3".into(),
            speed: 1.0,
            emotion_mix: None,
            emotion_strength: None,
        }
    }
}

impl Prefs {
    pub fn validate(&self) -> Result<()> {
        let e = engine(&self.engine).context("Unknown engine")?;
        if !e.voices.contains(&self.voice.as_str()) {
            bail!("Voice is unavailable for this engine");
        }
        if !e.styles.contains(&self.style.as_str()) {
            bail!("Style is unavailable for this engine");
        }
        if !FORMATS.contains(&self.format.as_str()) {
            bail!("Unknown audio format");
        }
        if !e.speeds.contains(&self.speed) {
            bail!("Unsupported speech speed");
        }
        if self.emotion_mix.is_some() || self.emotion_strength.is_some() {
            // Emotion mixer / strength drive the lilTTS style_weights and style_strength
            // inputs (reference worker.js:348-376); other engines have no such inputs.
            if !self.engine.starts_with("liltts-") {
                bail!("Emotion controls are available for liltts engines only");
            }
            if self.engine == "liltts-gpu" {
                bail!("Emotion controls need liltts-cpu (the GPU probe carries no style weights)");
            }
            if let Some(mix) = &self.emotion_mix {
                for (tag, weight) in mix {
                    if tag == "neutral" || !e.styles.contains(&tag.as_str()) {
                        bail!("Unknown emotion style");
                    }
                    if !(-1.0..=1.0).contains(weight) {
                        bail!("Emotion weight outside [-1, 1]");
                    }
                }
            }
            if let Some(strength) = self.emotion_strength {
                if strength <= 0.0 || strength > 4.0 {
                    bail!("Emotion strength outside (0, 4]");
                }
            }
        }
        Ok(())
    }
    pub fn set(&mut self, field: &str, value: &str) -> Result<()> {
        match field {
            "engine" => {
                let e = engine(value).context("Unknown engine")?;
                self.engine = value.into();
                if !e.voices.contains(&self.voice.as_str()) {
                    self.voice = e.voices[0].into();
                }
                if !e.styles.contains(&self.style.as_str()) {
                    self.style = "neutral".into();
                }
                if !e.speeds.contains(&self.speed) {
                    self.speed = 1.0;
                }
            }
            "voice" => self.voice = value.into(),
            "style" => self.style = value.into(),
            "format" => self.format = value.into(),
            "speed" => self.speed = value.parse().context("Invalid speed")?,
            _ => bail!("Unknown preference"),
        }
        self.validate()
    }
}

#[derive(Clone)]
pub struct Config {
    pub data: PathBuf,
    pub artifacts: PathBuf,
    pub research: PathBuf,
    pub python: PathBuf,
    pub worker: PathBuf,
    pub bind: SocketAddr,
    pub admin_password: String,
    pub telegram_token: Option<String>,
    pub telegram_base: String,
    pub ffmpeg: String,
    pub max_chars: usize,
    pub daily_chars: usize,
    pub queue_limit: i64,
    pub per_user_limit: i64,
    pub retention_hours: i64,
    pub prewarm: bool,
    pub local_worker: bool,
    pub master_name: String,
    pub discovery_port: u16,
    pub metrics_token: Option<String>,
    pub cm5_url: Option<String>,
    pub cm5_token: Option<String>,
    pub direction_provider: String,
    pub attribution_review_threshold: f64,
    pub mistral_api_key: Option<String>,
    pub mistral_model: Option<String>,
    pub mistral_base_url: String,
}

/// Review threshold for the studio speaker queue (`studio_review`): spoken
/// clips whose attribution confidence is below it are queued for review.
/// Missing, unparsable or out-of-range values fall back to 0.5 (below the
/// "model" confidence level queues for review).
fn parse_review_threshold(raw: Option<&str>) -> f64 {
    raw.and_then(|raw| raw.trim().parse::<f64>().ok())
        .filter(|threshold| (0.0..=1.0).contains(threshold))
        .unwrap_or(0.5)
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let cwd = env::current_dir()?;
        let research = env::var_os("TTS_RESEARCH_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| cwd.join(".."));
        let data = env::var_os("TTS_DATA_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| cwd.join("data"));
        let admin_password =
            env::var("TTS_ADMIN_PASSWORD").context("TTS_ADMIN_PASSWORD is required")?;
        if admin_password.len() < 16 {
            bail!("TTS_ADMIN_PASSWORD must contain at least 16 characters");
        }
        let value = |name, default: &str| env::var(name).unwrap_or_else(|_| default.into());
        let token = env::var("TTS_BOT_TOKEN")
            .ok()
            .filter(|s| !s.trim().is_empty());
        let cm5_url = env::var("TTS_CM5_URL")
            .ok()
            .filter(|s| !s.trim().is_empty());
        let cm5_token = env::var("TTS_CM5_TOKEN").ok().filter(|s| s.len() >= 32);
        if cm5_url.is_some() != cm5_token.is_some() {
            bail!("Configure both TTS_CM5_URL and TTS_CM5_TOKEN");
        }
        std::fs::create_dir_all(&data)?;
        let data = data.canonicalize()?;
        let artifacts = env::var_os("TTS_ARTIFACTS_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| data.clone());
        std::fs::create_dir_all(&artifacts)?;
        let artifacts = artifacts.canonicalize()?;
        if env::var("TTS_REQUIRE_SHARED_MOUNT").as_deref() == Ok("1")
            && !artifacts.join(".tts-shared-volume").is_file()
        {
            bail!("Shared artifact volume marker is missing; check the mounted storage");
        }
        let cfg = Self {
            python: env::var_os("TTS_PYTHON")
                .map(PathBuf::from)
                .unwrap_or_else(|| research.join(".venv/bin/python")),
            worker: env::var_os("TTS_WORKER")
                .map(PathBuf::from)
                .unwrap_or_else(|| cwd.join("tts_worker.py")),
            data,
            artifacts,
            research,
            admin_password,
            bind: value("TTS_ADMIN_BIND", "127.0.0.1:8098")
                .parse()
                .context("Invalid TTS_ADMIN_BIND")?,
            telegram_token: token,
            telegram_base: value("TTS_TELEGRAM_BASE", "https://api.telegram.org")
                .trim_end_matches('/')
                .into(),
            ffmpeg: value("TTS_FFMPEG", "ffmpeg"),
            max_chars: value("TTS_MAX_CHARS", "50000").parse()?,
            daily_chars: value("TTS_DAILY_CHARS", "100000").parse()?,
            queue_limit: value("TTS_QUEUE_LIMIT", "50").parse()?,
            per_user_limit: value("TTS_PER_USER_LIMIT", "3").parse()?,
            retention_hours: value("TTS_RETENTION_HOURS", "24").parse()?,
            prewarm: value("TTS_PREWARM_GPU", "1") == "1",
            local_worker: value("TTS_LOCAL_WORKER", "1") == "1",
            master_name: value("TTS_MASTER_NAME", "Jetson Nano"),
            discovery_port: value("TTS_CLUSTER_DISCOVERY_PORT", "8100").parse()?,
            metrics_token: env::var("TTS_METRICS_TOKEN").ok().filter(|s| !s.is_empty()),
            cm5_url: cm5_url.map(|url| url.trim_end_matches('/').to_owned()),
            cm5_token,
            direction_provider: value("TTS_DIRECTION_PROVIDER", "worker"),
            attribution_review_threshold: parse_review_threshold(
                env::var("TTS_ATTRIBUTION_REVIEW_THRESHOLD").ok().as_deref(),
            ),
            mistral_api_key: env::var("TTS_MISTRAL_API_KEY")
                .ok()
                .filter(|s| !s.trim().is_empty()),
            mistral_model: env::var("TTS_MISTRAL_MODEL")
                .ok()
                .filter(|s| !s.trim().is_empty()),
            mistral_base_url: value("TTS_MISTRAL_BASE_URL", "https://api.mistral.ai")
                .trim_end_matches('/')
                .into(),
        };
        if !(100..=200000).contains(&cfg.max_chars)
            || cfg.daily_chars < cfg.max_chars
            || cfg.queue_limit < 1
            || cfg.per_user_limit < 1
            || cfg.retention_hours < 1
        {
            bail!("Invalid queue, text or retention limits");
        }
        std::fs::create_dir_all(&cfg.data)?;
        Ok(cfg)
    }

    pub fn job_dir(&self, id: &str) -> PathBuf {
        self.artifacts.join("jobs").join(id)
    }
    pub fn engines(&self) -> Vec<&'static Engine> {
        ENGINES
            .iter()
            .filter(|engine| !remote_engine(engine.id) && self.validate_engine(engine.id).is_ok())
            .collect()
    }
    pub fn validate_engine(&self, id: &str) -> Result<()> {
        if engine(id).is_none() {
            bail!("Unknown engine");
        }
        if !remote_engine(id) && !self.local_worker {
            bail!("Local synthesis worker is disabled");
        }
        if id == "holos-cuda"
            && (!self
                .research
                .join(".cache/holos-accelerator/holos_cuda")
                .is_file()
                || !self
                    .research
                    .join(".cache/holos-accelerator/decoder_cuda.onnx")
                    .is_file())
        {
            bail!("Holos CUDA decoder is not installed");
        }
        Ok(())
    }
    pub fn audio_path(&self, id: &str, format: &str) -> PathBuf {
        self.job_dir(id)
            .join(format!("audio.{}", extension(format)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn version_is_never_empty() {
        assert!(!VERSION.is_empty());
    }

    #[test]
    fn review_threshold_parsing_falls_back_to_default() {
        assert_eq!(parse_review_threshold(None), 0.5);
        assert_eq!(parse_review_threshold(Some("")), 0.5);
        assert_eq!(parse_review_threshold(Some("junk")), 0.5);
        // Out-of-range values fall back to the default too.
        assert_eq!(parse_review_threshold(Some("2.0")), 0.5);
        assert_eq!(parse_review_threshold(Some("-0.5")), 0.5);
        assert_eq!(parse_review_threshold(Some(" 0.75 ")), 0.75);
        assert_eq!(parse_review_threshold(Some("0")), 0.0);
        assert_eq!(parse_review_threshold(Some("1.0")), 1.0);
    }

    fn emotion_prefs() -> Prefs {
        Prefs {
            engine: "liltts-cpu".into(),
            emotion_mix: Some(std::collections::BTreeMap::from([(
                "happy".to_string(),
                0.9,
            )])),
            emotion_strength: Some(1.2),
            ..Default::default()
        }
    }

    #[test]
    fn emotion_mix_validates_for_liltts_cpu() {
        assert!(emotion_prefs().validate().is_ok());
    }

    #[test]
    fn emotion_rejected_for_non_liltts_and_gpu_engines() {
        let mut p = emotion_prefs();
        p.engine = "piper-lada".into();
        p.voice = "lada".into();
        assert!(p.validate().is_err());
        let mut gpu = emotion_prefs();
        gpu.engine = "liltts-gpu".into();
        assert!(gpu.validate().is_err());
    }

    #[test]
    fn emotion_rejects_unknown_tags_and_out_of_range_values() {
        let mut p = emotion_prefs();
        p.emotion_mix = Some(std::collections::BTreeMap::from([(
            "bogus".to_string(),
            0.5,
        )]));
        assert!(p.validate().is_err());
        p.emotion_mix = Some(std::collections::BTreeMap::from([(
            "neutral".to_string(),
            0.5,
        )]));
        assert!(p.validate().is_err());
        p.emotion_mix = Some(std::collections::BTreeMap::from([(
            "happy".to_string(),
            1.5,
        )]));
        assert!(p.validate().is_err());
        p.emotion_mix = None;
        p.emotion_strength = Some(0.0);
        assert!(p.validate().is_err());
        p.emotion_strength = Some(5.0);
        assert!(p.validate().is_err());
    }

    #[test]
    fn prefs_without_emotion_fields_still_deserialize() {
        let p: Prefs = serde_json::from_str(
            r#"{"engine":"liltts-cpu","voice":"Siren","style":"neutral","format":"wav","speed":1.0}"#,
        )
        .unwrap();
        assert!(p.emotion_mix.is_none() && p.emotion_strength.is_none());
        assert!(p.validate().is_ok());
    }
}
