use crate::{
    model::{stream_rate, Prefs, FORMATS, SPEEDS},
    App,
};
use axum::{
    body::Body,
    extract::{DefaultBodyLimit, Path, Request, State},
    http::{header, StatusCode},
    middleware::{self, Next},
    response::{Html, IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    path::Path as FsPath,
    sync::{atomic::Ordering, Arc},
};
use subtle::ConstantTimeEq;
use tokio_util::io::ReaderStream;

#[derive(Debug)]
pub(crate) struct ApiError(pub StatusCode, pub String);
impl From<anyhow::Error> for ApiError {
    fn from(error: anyhow::Error) -> Self {
        Self(StatusCode::BAD_REQUEST, error.to_string())
    }
}
impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"error":self.1}))).into_response()
    }
}
pub(crate) type ApiResult<T> = Result<T, ApiError>;

pub fn router(app: Arc<App>) -> Router {
    Router::new()
        .route("/", get(index))
        .route("/jobs", get(jobs_page))
        .route("/users", get(users_page))
        .route("/nodes", get(nodes_page))
        .route("/engines", get(engines_page))
        .route("/sound-lab", get(sound_lab))
        .route("/style.css", get(css))
        .route("/app.js", get(js))
        .route("/shell.js", get(shell_js))
        .route("/icons.svg", get(icons))
        .route("/sound-lab.js", get(sound_lab_js))
        .route("/sandbox", get(sandbox))
        .route("/sandbox.css", get(sandbox_css))
        .route("/sandbox.js", get(sandbox_js))
        .route("/favicon.svg", get(favicon))
        .route("/fonts/{name}", get(font))
        .route("/api/state", get(state))
        .route("/api/status", get(status))
        .route("/api/jobs", post(submit))
        .route("/api/jobs/{id}", get(job_status))
        .route("/api/speech/stream", post(speech_stream))
        .route("/api/jobs/{id}/cancel", post(cancel))
        .route("/api/jobs/{id}/retry", post(retry))
        .route("/api/jobs/{id}/resend", post(resend))
        .route("/api/jobs/{id}/audio", get(audio))
        .route("/api/users/{id}/block", post(block))
        .route("/api/queue", post(queue))
        .route("/api/nodes/{node}/pause", post(node_pause))
        .route("/api/sandbox/demo/{variant}", get(sandbox_demo))
        .route("/api/sandbox/mix", post(sandbox_mix))
        .merge(crate::studio::routes())
        .merge(crate::books::routes())
        .merge(crate::cluster::admin_routes())
        .layer(DefaultBodyLimit::max(1_000_000))
        .route_layer(middleware::from_fn_with_state(app.clone(), auth))
        .merge(crate::cluster::agent_routes())
        .with_state(app)
}

async fn auth(State(app): State<Arc<App>>, request: Request, next: Next) -> Response {
    let expected = format!("admin:{}", app.cfg.admin_password);
    let valid = request
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Basic "))
        .and_then(|v| STANDARD.decode(v).ok())
        .is_some_and(|v| v.as_slice().ct_eq(expected.as_bytes()).into());
    if !valid {
        return (
            StatusCode::UNAUTHORIZED,
            [(
                header::WWW_AUTHENTICATE,
                "Basic realm=\"Jetson TTS\", charset=\"UTF-8\"",
            )],
            "Administrator authentication required",
        )
            .into_response();
    }
    if request.method() != axum::http::Method::GET
        && request.method() != axum::http::Method::HEAD
        && request
            .headers()
            .get("x-tts-admin")
            .and_then(|v| v.to_str().ok())
            != Some("1")
    {
        return (
            StatusCode::FORBIDDEN,
            Json(json!({"error":"Missing administrator request header"})),
        )
            .into_response();
    }
    let mut response = next.run(request).await;
    let headers = response.headers_mut();
    headers.insert(header::CACHE_CONTROL, "no-store".parse().unwrap());
    headers.insert(header::X_CONTENT_TYPE_OPTIONS, "nosniff".parse().unwrap());
    headers.insert(header::CONTENT_SECURITY_POLICY,"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'".parse().unwrap());
    headers.insert(header::REFERRER_POLICY, "no-referrer".parse().unwrap());
    response
}

pub(crate) fn page(
    title: &str,
    name: &str,
    content: &str,
    stylesheet: Option<&str>,
    script: &str,
) -> Html<String> {
    let styles = stylesheet.map_or(String::new(), |path| {
        format!("<link rel=\"stylesheet\" href=\"{path}\">")
    });
    let scripts = format!("<script src=\"{script}\" defer></script>");
    Html(
        include_str!("../web/shell.html")
            .replace("{{title}}", title)
            .replace("{{page}}", name)
            .replace("{{styles}}", &styles)
            .replace("{{scripts}}", &scripts)
            .replace("{{content}}", content),
    )
}
async fn index() -> Html<String> {
    page(
        "Overview",
        "overview",
        include_str!("../web/index.html"),
        None,
        "/app.js",
    )
}
async fn jobs_page() -> Html<String> {
    page(
        "Synthesis jobs",
        "jobs",
        include_str!("../web/jobs.html"),
        None,
        "/app.js",
    )
}
async fn users_page() -> Html<String> {
    page(
        "Users",
        "users",
        include_str!("../web/users.html"),
        None,
        "/app.js",
    )
}
async fn nodes_page() -> Html<String> {
    page(
        "Compute nodes",
        "nodes",
        include_str!("../web/nodes.html"),
        None,
        "/app.js",
    )
}
async fn engines_page() -> Html<String> {
    page(
        "Engines &amp; limits",
        "engines",
        include_str!("../web/engines.html"),
        None,
        "/app.js",
    )
}
async fn sandbox() -> Html<String> {
    page(
        "Voice lab",
        "sandbox",
        include_str!("../web/sandbox.html"),
        Some("/sandbox.css"),
        "/sandbox.js",
    )
}
async fn sound_lab() -> Html<String> {
    page(
        "Sound lab",
        "sound-lab",
        include_str!("../web/sound-lab.html"),
        Some("/sandbox.css"),
        "/sound-lab.js",
    )
}
async fn shell_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        include_str!("../web/shell.js"),
    )
}
async fn icons() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "image/svg+xml")],
        include_str!("../web/icons.svg"),
    )
}
async fn sound_lab_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        include_str!("../web/sound-lab.js"),
    )
}
async fn sandbox_css() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
        include_str!("../web/sandbox.css"),
    )
}
async fn sandbox_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        include_str!("../web/sandbox.js"),
    )
}
async fn favicon() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "image/svg+xml")],
        include_str!("../web/favicon.svg"),
    )
}
async fn font(Path(name): Path<String>) -> Response {
    let bytes: &'static [u8] = match name.as_str() {
        "latin.woff2" => include_bytes!("../web/fonts/latin.woff2"),
        "latin-ext.woff2" => include_bytes!("../web/fonts/latin-ext.woff2"),
        "cyrillic.woff2" => include_bytes!("../web/fonts/cyrillic.woff2"),
        "cyrillic-ext.woff2" => include_bytes!("../web/fonts/cyrillic-ext.woff2"),
        _ => return StatusCode::NOT_FOUND.into_response(),
    };
    ([(header::CONTENT_TYPE, "font/woff2")], bytes).into_response()
}
async fn css() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
        include_str!("../web/style.css"),
    )
}
async fn js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        include_str!("../web/app.js"),
    )
}

pub(crate) fn hardware() -> Value {
    let mem = std::fs::read_to_string("/proc/meminfo").unwrap_or_default();
    let lookup = |key: &str| {
        mem.lines()
            .find(|line| line.starts_with(key))
            .and_then(|line| line.split_whitespace().nth(1))
            .and_then(|n| n.parse::<u64>().ok())
            .map(|kb| kb / 1024)
    };
    let total = lookup("MemTotal:");
    let available = lookup("MemAvailable:");
    let load = [
        "/sys/devices/gpu.0/load",
        "/sys/devices/57000000.gpu/load",
        "/sys/devices/platform/57000000.gpu/load",
    ]
    .iter()
    .find_map(|p| {
        std::fs::read_to_string(p)
            .ok()
            .and_then(|s| s.trim().parse::<f64>().ok())
    })
    .map(|n| n / 10.0);
    let mut cpu_temp = None;
    if let Ok(entries) = std::fs::read_dir("/sys/class/thermal") {
        for entry in entries.flatten() {
            let p = entry.path();
            if std::fs::read_to_string(p.join("type"))
                .ok()
                .is_some_and(|s| s.trim().to_lowercase().contains("cpu"))
            {
                cpu_temp = std::fs::read_to_string(p.join("temp"))
                    .ok()
                    .and_then(|s| s.trim().parse::<f64>().ok())
                    .map(|n| n / 1000.0);
                break;
            }
        }
    }
    json!({"ram_total_mib":total,"ram_used_mib":total.zip(available).map(|(t,a)|t.saturating_sub(a)),"gpu_percent":load,"cpu_temp_c":cpu_temp})
}

async fn state(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    let paused = app.db.setting("paused")?.as_deref() == Some("1");
    let hardware = hardware();
    let nodes = crate::cluster::inventory(&app, hardware.clone())?;
    Ok(Json(
        json!({"counts":app.db.counts()?,"jobs":app.db.jobs(None,100)?,"users":app.db.users()?,"engines":crate::cluster::engines(&app),"selectable_engines":crate::studio::engines_for_ui(&app),"formats":FORMATS,"speeds":SPEEDS,
        "paused":paused,"worker_ready":app.worker_ready.load(Ordering::Relaxed),"telegram_configured":app.cfg.telegram_token.is_some(),
        "telegram_online":app.telegram_online.load(Ordering::Relaxed),"started":app.started,"hardware":hardware,"nodes":nodes,
        "synthesis_slots":crate::cluster::slots(&app).len(),
        "shared_artifacts":app.cfg.artifacts != app.cfg.data,
        "cm5_configured":app.cfg.cm5_url.is_some(),"cm5_online":app.cm5_online.load(Ordering::Relaxed),
        "cm5":app.cm5_status.lock().map(|value|value.clone()).unwrap_or_default(),
        "node_paused":{"jetson":crate::cluster::paused(&app,"jetson"),"cm5":crate::cluster::paused(&app,"cm5")},
        "limits":{"max_chars":app.cfg.max_chars,"daily_chars":app.cfg.daily_chars,"queue_limit":app.cfg.queue_limit,"per_user_limit":app.cfg.per_user_limit,"retention_hours":app.cfg.retention_hours}}),
    ))
}

async fn status(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    let counts = app.db.counts()?;
    let nodes = crate::cluster::inventory(&app, Value::Null)?;
    Ok(Json(json!({
        "worker_ready": app.worker_ready.load(Ordering::Relaxed),
        "cm5_configured": app.cfg.cm5_url.is_some(),
        "cm5_online": app.cm5_online.load(Ordering::Relaxed),
        "nodes_total":nodes.len(),
        "nodes_online":nodes.iter().filter(|node|node["online"]==true).count(),
        "active_jobs": counts["queued"].as_i64().unwrap_or(0) + counts["running"].as_i64().unwrap_or(0)
    })))
}

async fn job_status(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let job = app
        .db
        .get_job(&id)?
        .ok_or_else(|| ApiError(StatusCode::NOT_FOUND, "Job not found".into()))?;
    Ok(Json(json!(job)))
}

#[derive(Deserialize)]
struct Submission {
    text: String,
    prefs: Prefs,
}
async fn submit(
    State(app): State<Arc<App>>,
    Json(request): Json<Submission>,
) -> ApiResult<Json<Value>> {
    let id = app
        .db
        .enqueue(0, None, None, None, &request.text, &request.prefs, &app.cfg)?;
    let position = app.db.position(&id)?;
    app.wake.notify_waiters();
    Ok(Json(json!({"id":id,"position":position})))
}

// The native liltts worker emits 24 kHz mono PCM incrementally. Tail the same
// job's WAV data rather than launching a second GPU session or bypassing the queue.
async fn speech_stream(
    State(app): State<Arc<App>>,
    Json(mut request): Json<Submission>,
) -> ApiResult<Response> {
    let rate = stream_rate(&request.prefs.engine).ok_or_else(|| {
        ApiError(
            StatusCode::BAD_REQUEST,
            "Live PCM streaming is unavailable for this engine".into(),
        )
    })?;
    if !crate::cluster::can_render(&app, &request.prefs.engine) {
        return Err(ApiError(
            StatusCode::SERVICE_UNAVAILABLE,
            "No online, unpaused worker offers this engine".into(),
        ));
    }
    if app.db.setting("paused")?.as_deref() == Some("1") {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "Resume the synthesis queue before starting a live stream".into(),
        ));
    }
    request.prefs.format = "wav".into();
    let id = app
        .db
        .enqueue(0, None, None, None, &request.text, &request.prefs, &app.cfg)?;
    app.wake.notify_waiters();
    let (reader, writer) = tokio::io::duplex(64 * 1024);
    tokio::spawn(stream_pcm(app, id.clone(), writer));
    Response::builder()
        .header(header::CONTENT_TYPE, "application/octet-stream")
        .header("x-audio-format", "pcm_s16le")
        .header("x-audio-sample-rate", rate.to_string())
        .header("x-audio-channels", "1")
        .header("x-tts-job-id", id)
        .body(Body::from_stream(ReaderStream::new(reader)))
        .map_err(|error| ApiError(StatusCode::INTERNAL_SERVER_ERROR, error.to_string()))
}

async fn stream_pcm(app: Arc<App>, id: String, mut output: tokio::io::DuplexStream) {
    use tokio::io::{AsyncReadExt, AsyncSeekExt, AsyncWriteExt};
    use tokio::time::{sleep, Duration};
    let dir = app.cfg.job_dir(&id);
    let mut input = None;
    let mut buffer = vec![0_u8; 32 * 1024];
    loop {
        let job = match app.db.get_job(&id) {
            Ok(Some(job)) => job,
            _ => return,
        };
        if matches!(job.state.as_str(), "failed" | "cancelled") {
            return;
        }
        if input.is_none() {
            for name in ["source.wav.partial", "source.wav", "audio.wav"] {
                if let Ok(mut file) = tokio::fs::File::open(dir.join(name)).await {
                    if file.metadata().await.map(|meta| meta.len()).unwrap_or(0) >= 44 {
                        // The worker writes a 44-byte PCM WAV header at a fixed format.
                        if file.seek(std::io::SeekFrom::Start(44)).await.is_err() {
                            return;
                        }
                        input = Some(file);
                        break;
                    }
                }
            }
        }
        if let Some(file) = &mut input {
            match file.read(&mut buffer).await {
                Ok(n) if n > 0 => {
                    if output.write_all(&buffer[..n]).await.is_err() {
                        return;
                    }
                    continue;
                }
                Ok(_) => {}
                Err(_) => return,
            }
        }
        if job.state == "completed" {
            return;
        }
        sleep(Duration::from_millis(35)).await;
    }
}
fn check(changed: bool) -> ApiResult<Json<Value>> {
    if changed {
        Ok(Json(json!({"ok":true})))
    } else {
        Err(ApiError(
            StatusCode::CONFLICT,
            "Operation is unavailable for this state".into(),
        ))
    }
}
async fn cancel(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let changed = app.db.cancel(&id, None)?;
    app.wake.notify_waiters();
    app.delivery_wake.notify_one();
    check(changed)
}
async fn retry(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let changed = app.db.retry(&id, None, &app.cfg)?;
    app.wake.notify_waiters();
    check(changed)
}
async fn resend(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let changed = app.db.resend(&id, None)?;
    app.delivery_wake.notify_one();
    check(changed)
}
#[derive(Deserialize)]
struct Block {
    blocked: bool,
}
async fn block(
    State(app): State<Arc<App>>,
    Path(id): Path<i64>,
    Json(request): Json<Block>,
) -> ApiResult<Json<Value>> {
    let changed = app.db.block(id, request.blocked)?;
    app.wake.notify_waiters();
    check(changed)
}
#[derive(Deserialize)]
struct Queue {
    paused: bool,
}
async fn queue(State(app): State<Arc<App>>, Json(request): Json<Queue>) -> ApiResult<Json<Value>> {
    app.db
        .set_setting("paused", if request.paused { "1" } else { "0" })?;
    app.wake.notify_waiters();
    Ok(Json(json!({"ok":true})))
}
async fn node_pause(
    State(app): State<Arc<App>>,
    Path(node): Path<String>,
    Json(request): Json<Queue>,
) -> ApiResult<Json<Value>> {
    if !crate::cluster::known_node(&app, &node) {
        return Err(ApiError(
            StatusCode::NOT_FOUND,
            "Unknown synthesis node".into(),
        ));
    }
    app.db.set_setting(
        &crate::cluster::pause_key(&node),
        if request.paused { "1" } else { "0" },
    )?;
    app.wake.notify_waiters();
    Ok(Json(json!({"ok":true,"node":node,"paused":request.paused})))
}
async fn sandbox_demo(
    State(app): State<Arc<App>>,
    Path(variant): Path<String>,
) -> ApiResult<Response> {
    let filename = match variant.as_str() {
        "dry" => "dry.wav",
        "mixed" => "mixed.wav",
        _ => return Err(ApiError(StatusCode::NOT_FOUND, "Unknown demo".into())),
    };
    let path = app
        .cfg
        .research
        .join("results/cm5/audiobooker-cm5")
        .join(filename);
    let file = tokio::fs::File::open(path)
        .await
        .map_err(|_| ApiError(StatusCode::NOT_FOUND, "Demo is not installed".into()))?;
    let len = file
        .metadata()
        .await
        .map_err(|e| ApiError(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?
        .len();
    Response::builder()
        .header(header::CONTENT_TYPE, "audio/wav")
        .header(header::CONTENT_LENGTH, len.to_string())
        .body(Body::from_stream(ReaderStream::new(file)))
        .map_err(|e| ApiError(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))
}
#[derive(Deserialize, serde::Serialize)]
struct MixSettings {
    music: f64,
    ambience: f64,
    effect: f64,
    offset_ms: u32,
}
async fn sandbox_mix(
    State(app): State<Arc<App>>,
    Json(settings): Json<MixSettings>,
) -> ApiResult<Response> {
    if ![settings.music, settings.ambience, settings.effect]
        .iter()
        .all(|gain| (0.0..=1.0).contains(gain))
        || settings.offset_ms > 5000
    {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Invalid mix settings".into(),
        ));
    }
    if crate::cluster::book_target(&app, "mix_demo").is_none() {
        return Err(ApiError(
            StatusCode::SERVICE_UNAVAILABLE,
            "No reference mixer is available".into(),
        ));
    }
    let audio = crate::remote::mix_demo(&app, &json!(settings))
        .await
        .map_err(|error| ApiError(StatusCode::BAD_GATEWAY, error.to_string()))?;
    Ok(([(header::CONTENT_TYPE, "audio/wav")], audio).into_response())
}
async fn audio(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Response> {
    let item = app
        .db
        .get_job(&id)?
        .filter(|j| j.state == "completed" && j.bytes.is_some())
        .ok_or_else(|| {
            ApiError(
                StatusCode::NOT_FOUND,
                "Audio is unavailable or expired".into(),
            )
        })?;
    let path = app.cfg.audio_path(&item.id, &item.prefs.format);
    let file = tokio::fs::File::open(&path)
        .await
        .map_err(|_| ApiError(StatusCode::NOT_FOUND, "Audio is unavailable".into()))?;
    let len = file
        .metadata()
        .await
        .map_err(|_| ApiError(StatusCode::NOT_FOUND, "Audio is unavailable".into()))?
        .len();
    let mime = match item.prefs.format.as_str() {
        "mp3" => "audio/mpeg",
        "opus" => "audio/ogg",
        "m4b" => "audio/mp4",
        _ => "audio/wav",
    };
    let ext = FsPath::new(&path)
        .extension()
        .and_then(|x| x.to_str())
        .unwrap_or("wav");
    Response::builder()
        .header(header::CONTENT_TYPE, mime)
        .header(header::CONTENT_LENGTH, len.to_string())
        .header(
            header::CONTENT_DISPOSITION,
            format!("attachment; filename=jetson-{}.{}", &item.id[..8], ext),
        )
        .body(Body::from_stream(ReaderStream::new(file)))
        .map_err(|e| ApiError(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))
}
