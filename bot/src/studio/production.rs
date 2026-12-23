use super::*;
use crate::model::{engine, STYLES};
use std::collections::{BTreeMap, HashMap};

const AMBIENCE: &[&str] = &["none", "forest", "night", "market", "quiet"];
const EFFECTS: &[&str] = &[
    "none",
    "birds",
    "dog",
    "footsteps",
    "rustle",
    "splash",
    "clap",
];

pub(super) fn init(conn: &Connection) -> Result<()> {
    let columns = {
        let mut query = conn.prepare("PRAGMA table_info(studio_segments)")?;
        let rows = query.query_map([], |row| row.get::<_, String>(1))?;
        rows.collect::<rusqlite::Result<Vec<_>>>()?
    };
    for (name, spec) in [
        ("emotion", "TEXT NOT NULL DEFAULT 'neutral'"),
        ("direction_method", "TEXT NOT NULL DEFAULT 'manual'"),
        ("ambient", "TEXT NOT NULL DEFAULT 'none'"),
        ("effect", "TEXT NOT NULL DEFAULT 'none'"),
        ("offset_ms", "INTEGER NOT NULL DEFAULT 180"),
    ] {
        if !columns.iter().any(|column| column == name) {
            conn.execute_batch(&format!(
                "ALTER TABLE studio_segments ADD COLUMN {name} {spec}"
            ))?;
        }
    }
    conn.execute_batch("CREATE TABLE IF NOT EXISTS studio_production (
        project_id TEXT PRIMARY KEY REFERENCES studio_projects(id),
        analysis_state TEXT NOT NULL DEFAULT 'draft', analysis_error TEXT, analyzer TEXT,
        dialogue_groups INTEGER NOT NULL DEFAULT 0, model_groups INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 0, music REAL NOT NULL DEFAULT 0.18,
        ambience REAL NOT NULL DEFAULT 0.24, effect REAL NOT NULL DEFAULT 0.35
    ); UPDATE studio_production SET analysis_state='failed',analysis_error='Analysis interrupted by restart' WHERE analysis_state='analyzing';")?;
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS studio_cast_overrides (
        project_id TEXT NOT NULL REFERENCES studio_projects(id),
        speaker TEXT NOT NULL,
        engine TEXT NOT NULL,
        voice TEXT NOT NULL,
        speed REAL NOT NULL DEFAULT 1.0,
        updated INTEGER NOT NULL,
        PRIMARY KEY (project_id, speaker)
    );",
    )?;
    let prod_columns = {
        let mut query = conn.prepare("PRAGMA table_info(studio_production)")?;
        let rows = query.query_map([], |row| row.get::<_, String>(1))?;
        rows.collect::<rusqlite::Result<Vec<_>>>()?
    };
    for (name, spec) in [
        ("cast_warnings", "TEXT"),
        ("default_provider", "TEXT"),
        ("default_model", "TEXT"),
    ] {
        if !prod_columns.iter().any(|column| column == name) {
            conn.execute_batch(&format!(
                "ALTER TABLE studio_production ADD COLUMN {name} {spec}"
            ))?;
        }
    }
    Ok(())
}

#[derive(Clone, Deserialize, Serialize)]
pub(super) struct Sound {
    pub enabled: bool,
    pub music: f64,
    pub ambience: f64,
    pub effect: f64,
}
impl Default for Sound {
    fn default() -> Self {
        Self {
            enabled: false,
            music: 0.18,
            ambience: 0.24,
            effect: 0.35,
        }
    }
}
pub(super) fn settings(conn: &Connection, id: &str) -> Result<Sound> {
    Ok(conn
        .query_row(
            "SELECT enabled,music,ambience,effect FROM studio_production WHERE project_id=?1",
            [id],
            |r| {
                Ok(Sound {
                    enabled: r.get(0)?,
                    music: r.get(1)?,
                    ambience: r.get(2)?,
                    effect: r.get(3)?,
                })
            },
        )
        .optional()?
        .unwrap_or_default())
}

pub(super) fn details(conn: &Connection, id: &str) -> Result<Value> {
    let mut value = conn.query_row("SELECT analysis_state,analysis_error,analyzer,dialogue_groups,model_groups,cast_warnings FROM studio_production WHERE project_id=?1", [id], |r|
        Ok(json!({"analysis_state":r.get::<_,String>(0)?,"error":r.get::<_,Option<String>>(1)?,"analyzer":r.get::<_,Option<String>>(2)?,
            "dialogue_groups":r.get::<_,i64>(3)?,"model_groups":r.get::<_,i64>(4)?,"cast_warnings":r.get::<_,Option<String>>(5)?}))).optional()?
        .unwrap_or_else(||json!({"analysis_state":"draft"}));
    // cast_warnings is stored as a JSON string; expose it as an array.
    let warnings = value["cast_warnings"].as_str().map(str::to_owned);
    value["cast_warnings"] = match warnings {
        Some(raw) => serde_json::from_str(&raw).unwrap_or_else(|_| json!([])),
        None => json!([]),
    };
    value["sound"] = json!(settings(conn, id)?);
    let mut query = conn.prepare("SELECT s.speaker,s.engine,s.voice,s.speed,COUNT(*) FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE c.project_id=?1 GROUP BY s.speaker,s.engine,s.voice,s.speed ORDER BY COUNT(*) DESC,s.speaker")?;
    let mut cast = BTreeMap::<String, Value>::new();
    for row in query.query_map([id], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
            r.get::<_, f64>(3)?,
            r.get::<_, i64>(4)?,
        ))
    })? {
        let (name, engine, voice, speed, count) = row?;
        if let Some(role) = cast.get_mut(&name) {
            role["clips"] = json!(role["clips"].as_i64().unwrap_or(0) + count);
            role["mixed"] = json!(true);
        } else {
            cast.insert(name.clone(), json!({"name":name,"engine":engine,"voice":voice,"speed":speed,"clips":count,"mixed":false}));
        }
    }
    value["cast"] = json!(cast.into_values().collect::<Vec<_>>());
    // Flag cast roles with a manual override so the console can badge them.
    let pinned: std::collections::HashSet<String> = {
        let mut query =
            conn.prepare("SELECT speaker FROM studio_cast_overrides WHERE project_id=?1")?;
        let rows = query.query_map([id], |row| row.get::<_, String>(0))?;
        rows.collect::<rusqlite::Result<std::collections::HashSet<String>>>()?
    };
    if let Some(roles) = value["cast"].as_array_mut() {
        for role in roles {
            if role["name"]
                .as_str()
                .is_some_and(|name| pinned.contains(name))
            {
                role["pinned"] = json!(true);
            }
        }
    }
    Ok(value)
}

pub(super) fn ensure_unlocked(conn: &Connection, id: &str) -> ApiResult<()> {
    let archived: bool = conn
        .query_row(
            "SELECT archived FROM studio_projects WHERE id=?1",
            [id],
            |r| r.get(0),
        )
        .optional()
        .context("Checking project archive")?
        .ok_or_else(missing)?;
    if archived {
        return Err(conflict(
            "Restore the archived project before editing or rendering",
        ));
    }
    let locked: bool = conn.query_row("SELECT EXISTS(SELECT 1 FROM studio_production WHERE project_id=?1 AND analysis_state='analyzing')", [id], |r|r.get(0)).context("Checking book analysis")?;
    if locked {
        return Err(conflict("Wait for book analysis to finish"));
    }
    Ok(())
}

fn mutable(conn: &Connection, id: &str) -> ApiResult<()> {
    ensure_unlocked(conn, id)?;
    let locked: bool = conn.query_row("SELECT p.export_state IN ('queued','exporting') OR EXISTS(SELECT 1 FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE c.project_id=p.id AND s.state IN ('queued','rendering')) FROM studio_projects p WHERE p.id=?1", [id], |r|r.get(0)).optional().context("Checking book state")?.ok_or_else(missing)?;
    if locked {
        return Err(conflict("Wait for rendering or export to finish"));
    }
    Ok(())
}

fn invalidate(conn: &Connection, id: &str) -> Result<()> {
    conn.execute(
        "UPDATE studio_projects SET export_state='draft',export_error=NULL,updated=?2 WHERE id=?1",
        params![id, now()],
    )?;
    Ok(())
}

/// A manual per-speaker cast override persisted by the admin.
#[derive(Clone, Debug, PartialEq)]
struct OverrideRow {
    speaker: String,
    engine: String,
    voice: String,
    speed: f64,
}

/// Snapshot of a pre-existing segment row, used for selective invalidation.
struct OldSeg {
    speaker: String,
    engine: String,
    voice: String,
    text: String,
    state: String,
    duration: Option<f64>,
    seconds: Option<f64>,
    job_id: Option<String>,
    error: Option<String>,
}

/// Active cast overrides for a project.
fn load_overrides(conn: &Connection, project: &str) -> Result<Vec<OverrideRow>> {
    let mut query = conn.prepare(
        "SELECT speaker,engine,voice,speed FROM studio_cast_overrides WHERE project_id=?1",
    )?;
    let rows = query
        .query_map([project], |row| {
            Ok(OverrideRow {
                speaker: row.get(0)?,
                engine: row.get(1)?,
                voice: row.get(2)?,
                speed: row.get(3)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(rows)
}

/// Upsert one cast override (cast endpoint); manual edits survive re-runs.
fn upsert_override(conn: &Connection, project: &str, speaker: &str, prefs: &Prefs) -> Result<()> {
    conn.execute(
        "INSERT INTO studio_cast_overrides(project_id,speaker,engine,voice,speed,updated)
         VALUES(?1,?2,?3,?4,?5,?6)
         ON CONFLICT(project_id,speaker) DO UPDATE SET engine=excluded.engine,
         voice=excluded.voice,speed=excluded.speed,updated=excluded.updated",
        params![
            project,
            speaker,
            prefs.engine,
            prefs.voice,
            prefs.speed,
            now()
        ],
    )?;
    Ok(())
}

/// Request-scoped pins for the direction input (`input.casting.overrides`),
/// consumed by plan_book/map_cast on both coordinator and worker paths.
fn casting_input(overrides: &[OverrideRow]) -> Value {
    let mut characters = serde_json::Map::new();
    for row in overrides {
        characters.insert(
            row.speaker.clone(),
            json!({"engine": row.engine, "voice": row.voice}),
        );
    }
    json!({"overrides": {"characters": characters}})
}

/// Resolve the override for a speaker against the live engine inventory.
/// Returns the override prefs to apply, or None when the speaker has no
/// override; offline engines are reported via the returned flag so the plan
/// assignment stands and the admin sees a warning.
fn resolve_override<'a>(
    overrides: &'a [OverrideRow],
    speaker: &str,
    available: &[String],
) -> (Option<&'a OverrideRow>, bool) {
    match overrides.iter().find(|row| row.speaker == speaker) {
        Some(row) if available.iter().any(|id| id == &row.engine) => (Some(row), false),
        Some(_) => (None, true),
        None => (None, false),
    }
}

/// Selective invalidation: does an old segment keep its render state under
/// the new plan clip? Compares speaker, engine, voice and compacted text.
fn render_tuple_matches(
    old: (&str, &str, &str, &str),
    speaker: &str,
    engine: &str,
    voice: &str,
    text: &str,
) -> bool {
    old.0 == speaker && old.1 == engine && old.2 == voice && compact(old.3) == compact(text)
}

/// Render states that hold finished audio and must survive an unchanged re-run.
fn keeps_audio(state: &str) -> bool {
    state == "completed"
}

/// Direction provider resolution: explicit request > book default > global
/// settings default > env/config default. Returns (provider, default model).
fn resolve_direction(
    request: &Option<String>,
    book: Option<(String, Option<String>)>,
    global: Option<(String, Option<String>)>,
    env_provider: &str,
) -> (String, Option<String>) {
    if let Some(provider) = request {
        return (provider.clone(), None);
    }
    if let Some((provider, model)) = book {
        return (provider, model);
    }
    if let Some((provider, model)) = global {
        return (provider, model);
    }
    (env_provider.to_string(), None)
}

/// Validate a fixture name and resolve it inside the fixtures directory.
fn resolve_fixture(research: &std::path::Path, name: &str) -> Result<PathBuf> {
    if name.is_empty()
        || name.contains('/')
        || name.contains('\\')
        || name.contains("..")
        || !name.ends_with(".json")
    {
        bail!("Invalid fixture name: {name}");
    }
    let dir = research
        .join("results")
        .join("direction-benchmark")
        .join("fixtures");
    let canonical_dir = dir
        .canonicalize()
        .context("Fixtures directory unavailable")?;
    let canonical = dir.join(name).canonicalize().context("Fixture not found")?;
    if !canonical.starts_with(&canonical_dir) {
        bail!("Fixture escapes the fixtures directory");
    }
    Ok(canonical)
}

/// Score one compare run's plan against a gold fixture via the Python scorer.
async fn score_run(app: &App, script: &PathBuf, fixture: &PathBuf, plan: &Value) -> Result<Value> {
    let work = app
        .cfg
        .data
        .join("direction-tmp")
        .join(Uuid::new_v4().to_string());
    std::fs::create_dir_all(&work).context("Creating scoring work directory")?;
    let plan_path = work.join("plan.json");
    let out_path = work.join("scores.json");
    std::fs::write(&plan_path, serde_json::to_vec(plan)?).context("Writing plan for scoring")?;
    let python = std::fs::canonicalize(&app.cfg.python).unwrap_or_else(|_| app.cfg.python.clone());
    let result = timeout(
        Duration::from_secs(120),
        Command::new(&python)
            .arg(script)
            .arg("--plan")
            .arg(&plan_path)
            .arg("--fixture")
            .arg(fixture)
            .arg("--output")
            .arg(&out_path)
            .output(),
    )
    .await;
    let bytes = std::fs::read(&out_path).context("Reading scores");
    let _ = std::fs::remove_dir_all(&work);
    let output = result.context("Scorer timed out")??;
    if !output.status.success() {
        bail!(
            "Scorer failed: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    Ok(serde_json::from_slice(&bytes?)?)
}

/// List available gold fixtures for the compare dialog.
pub(super) async fn fixtures(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    let dir = app
        .cfg
        .research
        .join("results")
        .join("direction-benchmark")
        .join("fixtures");
    let mut names = Vec::new();
    if let Ok(entries) = std::fs::read_dir(&dir) {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.ends_with(".json") {
                names.push(name);
            }
        }
    }
    names.sort();
    Ok(Json(json!({"fixtures": names})))
}

#[derive(Deserialize)]
pub(super) struct PromoteRequest {
    provider: String,
    model: Option<String>,
    #[serde(default = "default_promote_scope")]
    scope: String,
}

fn default_promote_scope() -> String {
    "book".into()
}

/// Promote a compared config to the book or global direction default.
pub(super) async fn promote(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(request): Json<PromoteRequest>,
) -> ApiResult<Json<Value>> {
    let allowed = ["rules", "worker", "mistral", "rkllm"];
    if !allowed.contains(&request.provider.as_str()) {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            format!("Unknown direction provider: {}", request.provider),
        ));
    }
    let conn = app.db.lock()?;
    match request.scope.as_str() {
        "book" => {
            conn.execute(
                "INSERT INTO studio_production(project_id,default_provider,default_model) VALUES(?1,?2,?3)
                 ON CONFLICT(project_id) DO UPDATE SET default_provider=excluded.default_provider,
                 default_model=excluded.default_model",
                params![id, request.provider, request.model],
            )
            .context("Saving book direction default")?;
        }
        "global" => {
            let value = json!({
                "provider": request.provider.clone(),
                "model": request.model.clone(),
            })
            .to_string();
            conn.execute(
                "INSERT INTO settings(key,value) VALUES('direction_default',?1)
                 ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                params![value],
            )
            .context("Saving global direction default")?;
        }
        other => {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                format!("Unknown promote scope: {other}"),
            ))
        }
    }
    Ok(Json(json!({
        "ok": true,
        "scope": request.scope,
        "provider": request.provider,
        "model": request.model,
    })))
}

#[derive(Deserialize, Serialize)]
struct SourceClip {
    id: String,
    text: String,
}
#[derive(Deserialize, Serialize)]
struct SourceChapter {
    id: String,
    clips: Vec<SourceClip>,
}
#[derive(Deserialize, Serialize)]
struct SourceBook {
    chapters: Vec<SourceChapter>,
    npu: bool,
    supertonic: bool,
    #[serde(default)]
    engines: Vec<String>,
}
#[derive(Deserialize)]
struct DirectedClip {
    source_id: String,
    text: String,
    speaker: String,
    emotion: String,
    method: String,
    ambient: String,
    effect: String,
    offset_ms: i64,
    prefs: Prefs,
}
#[derive(Deserialize)]
struct DirectedChapter {
    id: String,
    clips: Vec<DirectedClip>,
}
#[derive(Deserialize)]
struct Plan {
    chapters: Vec<DirectedChapter>,
    analyzer: String,
    dialogue_groups: i64,
    model_groups: i64,
}

#[derive(Deserialize, Default)]
pub(super) struct DirectRequest {
    provider: Option<String>,
    model: Option<String>,
    chapters: Option<Vec<String>>,
    /// Re-run direction on an already-directed book (manual cast overrides
    /// are preserved; only changed clips lose their rendered audio).
    #[serde(default)]
    force: bool,
}

#[derive(Deserialize)]
pub(super) struct RunSpec {
    provider: String,
    model: Option<String>,
}

#[derive(Deserialize)]
pub(super) struct CompareRequest {
    chapters: Option<Vec<String>>,
    runs: Vec<RunSpec>,
    /// Optional gold fixture file name (inside results/direction-benchmark/fixtures)
    /// to score each successful run against.
    fixture: Option<String>,
}

/// Read the original book text, optionally scoped to selected chapters.
fn read_source(
    app: &App,
    id: &str,
    scope: Option<&[String]>,
    require_draft: bool,
    require_undirected: bool,
) -> ApiResult<SourceBook> {
    let available_engines = crate::cluster::engines(app);
    let supertonic = available_engines
        .iter()
        .any(|e| e.id == "supertonic-rknn-v3");
    let npu = available_engines.iter().any(|e| e.id.contains("-rknn-"));
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Preparing book analysis")?;
    mutable(&tx, id)?;
    if require_undirected {
        let already_directed: bool = tx.query_row("SELECT EXISTS(SELECT 1 FROM studio_production WHERE project_id=?1 AND analysis_state='ready')", [&id], |r|r.get(0)).context("Checking existing direction")?;
        if already_directed {
            return Err(conflict(
                "This book is directed. Edit its cast and scene cues, or direct selected chapters.",
            ));
        }
    }
    let mut chapters = Vec::new();
    {
        let mut query = tx.prepare("SELECT c.id,s.id,s.text,s.state FROM studio_chapters c JOIN studio_segments s ON s.chapter_id=c.id WHERE c.project_id=?1 ORDER BY c.ordinal,s.ordinal").context("Reading original text")?;
        let rows = query
            .query_map([&id], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                ))
            })
            .context("Reading original text")?;
        for row in rows {
            let (chapter, clip, text, state) = row.context("Reading original text")?;
            if let Some(scope) = scope {
                if !scope.iter().any(|wanted| wanted == &chapter) {
                    continue;
                }
            }
            if require_draft && state != "draft" {
                return Err(conflict("Book direction requires draft clips"));
            }
            if chapters
                .last()
                .is_none_or(|c: &SourceChapter| c.id != chapter)
            {
                chapters.push(SourceChapter {
                    id: chapter,
                    clips: Vec::new(),
                });
            }
            chapters
                .last_mut()
                .unwrap()
                .clips
                .push(SourceClip { id: clip, text });
        }
    }
    if chapters.is_empty() {
        return Err(missing());
    }
    Ok(SourceBook {
        chapters,
        npu,
        supertonic,
        engines: available_engines.iter().map(|e| e.id.to_string()).collect(),
    })
}

/// Run one direction provider over the prepared input.
async fn run_provider(app: &App, input: &Value, spec: &RunSpec) -> Result<Value> {
    match spec.provider.as_str() {
        "worker" => crate::remote::direct_book(app, input).await,
        "rules" | "mistral" => {
            run_local_direction(app, input, &spec.provider, spec.model.as_deref()).await
        }
        other => bail!("Unknown direction provider: {other}"),
    }
}

/// Run src/books/cloud_direction.py with the coordinator's Python.
async fn run_local_direction(
    app: &App,
    input: &Value,
    provider: &str,
    model: Option<&str>,
) -> Result<Value> {
    if provider == "mistral" && app.cfg.mistral_api_key.is_none() {
        bail!("TTS_MISTRAL_API_KEY is not configured on the coordinator");
    }
    let script = app.cfg.research.join("src/books/cloud_direction.py");
    if !script.is_file() {
        bail!("Direction script not found: {}", script.display());
    }
    // Work inside the service data dir: the process temp dir may be unset or
    // hold a POSIX-style path (Git Bash exports TEMP=/tmp), which breaks
    // create_dir_all on Windows.
    let work = app
        .cfg
        .data
        .join("direction-tmp")
        .join(Uuid::new_v4().to_string());
    std::fs::create_dir_all(&work).context("Creating direction work directory")?;
    let input_path = work.join("input.json");
    let output_path = work.join("output.json");
    std::fs::write(&input_path, serde_json::to_vec(input)?).context("Writing direction input")?;
    // Canonicalize so Windows accepts the interpreter path (CreateProcess
    // rejects forward slashes in the application name).
    let python = std::fs::canonicalize(&app.cfg.python).unwrap_or_else(|_| app.cfg.python.clone());
    let mut command = Command::new(&python);
    command
        .arg(&script)
        .arg("--input")
        .arg(&input_path)
        .arg("--output")
        .arg(&output_path)
        .arg("--provider")
        .arg(provider);
    if let Some(model) = model {
        command.arg("--model").arg(model);
    }
    if let Some(key) = &app.cfg.mistral_api_key {
        command.env("TTS_MISTRAL_API_KEY", key);
    }
    command.env("TTS_MISTRAL_BASE_URL", &app.cfg.mistral_base_url);
    if let Some(default_model) = &app.cfg.mistral_model {
        command.env("TTS_MISTRAL_MODEL", default_model);
    }
    let result = timeout(Duration::from_secs(900), command.output()).await;
    let output = result
        .context("Direction timed out")?
        .map_err(|error| anyhow::anyhow!("spawning {}: {error}", python.display()))?;
    if !output.status.success() {
        let _ = std::fs::remove_dir_all(&work);
        bail!(
            "Direction provider {provider} failed: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    let bytes = std::fs::read(&output_path).context("Reading direction output")?;
    let _ = std::fs::remove_dir_all(&work);
    Ok(serde_json::from_slice(&bytes)?)
}

/// List direction providers with their purpose (role) and available models.
pub(super) async fn providers(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    let worker = crate::cluster::book_target(&app, "direction").is_some();
    let mut list = vec![
        json!({"id":"rules","label":"Ukrainian speech rules","purpose":"Deterministic baseline: attribution verbs, name cues and turn taking. Free, offline, instant.","local":true,"available":true,"models":[]}),
        json!({"id":"worker","label":"RKLLM worker (on-device NPU)","purpose":"Local Qwen2.5 1.5B on the RK3588 NPU via the CM5 worker. Offline and private; slow on large books — direct page by page.","local":true,"available":worker,"models":[{"id":"qwen2.5-1.5b-rkllm","label":"Qwen2.5 1.5B Instruct (RK3588 NPU)"}]}),
    ];
    let mut mistral = json!({"id":"mistral","label":"Mistral API (cloud)","purpose":"Cloud LLM direction: strong speaker/emotion quality; needs internet and TTS_MISTRAL_API_KEY on the coordinator.","local":false,"available":app.cfg.mistral_api_key.is_some(),"models":[]});
    if app.cfg.mistral_api_key.is_some() {
        match mistral_models(&app).await {
            Ok(models) => mistral["models"] = json!(models),
            Err(error) => mistral["error"] = json!(error.to_string()),
        }
    }
    list.push(mistral);
    Ok(Json(
        json!({"providers": list, "default": app.cfg.direction_provider}),
    ))
}

async fn mistral_models(app: &App) -> Result<Vec<Value>> {
    let key = app
        .cfg
        .mistral_api_key
        .as_deref()
        .context("TTS_MISTRAL_API_KEY is not configured")?;
    let response = reqwest::Client::new()
        .get(format!("{}/v1/models", app.cfg.mistral_base_url))
        .bearer_auth(key)
        .timeout(Duration::from_secs(15))
        .send()
        .await?
        .error_for_status()?;
    let data: Value = response.json().await?;
    let mut models: Vec<Value> = data["data"]
        .as_array()
        .cloned()
        .unwrap_or_default()
        .into_iter()
        .filter(|m| {
            m["id"].as_str().is_some_and(|id| {
                !["embed", "moderation", "ocr", "fim"]
                    .iter()
                    .any(|kind| id.contains(kind))
            })
        })
        .map(|m| json!({"id": m["id"], "label": m["id"]}))
        .collect();
    models.sort_by(|a, b| a["id"].as_str().cmp(&b["id"].as_str()));
    Ok(models)
}

/// Voice metadata catalog for automatic casting plus the active mapping config.
/// The catalog is the curated JSON shared with src/books/voice_registry.py.
pub(super) async fn voices(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    let catalog: Value =
        serde_json::from_str(include_str!("../../../src/books/voices.catalog.json"))
            .context("Parsing voice catalog")?;
    let weight = |name: &str, default: f64| -> f64 {
        std::env::var(name)
            .ok()
            .and_then(|raw| raw.parse::<f64>().ok())
            .unwrap_or(default)
    };
    Ok(Json(json!({
        "catalog": catalog,
        "config": {
            "weights": {
                "tier": weight("TTS_VOICE_MAP_W_TIER", 2.0),
                "distinct": weight("TTS_VOICE_MAP_W_DISTINCT", 3.0),
                "gender": weight("TTS_VOICE_MAP_W_GENDER", 1.5),
            },
            "cast_overrides": std::env::var("TTS_CAST_OVERRIDES").ok(),
            "narrator_voice": std::env::var("TTS_NARRATOR_VOICE").ok(),
            "book_language": std::env::var("TTS_BOOK_LANGUAGE").ok(),
            "coordinator_engines": crate::cluster::engines(&app).iter().map(|e| e.id.to_string()).collect::<Vec<_>>(),
        },
    })))
}

/// Primary (spoken) piece per source clip, in book order.
fn primary_pieces(plan: &Value) -> Vec<(String, String, String)> {
    let mut grouped: Vec<(String, Vec<&Value>)> = Vec::new();
    if let Some(chapters) = plan["chapters"].as_array() {
        for chapter in chapters {
            if let Some(clips) = chapter["clips"].as_array() {
                for clip in clips {
                    let source_id = clip["source_id"].as_str().unwrap_or_default().to_owned();
                    match grouped.last_mut() {
                        Some((id, pieces)) if id == &source_id => pieces.push(clip),
                        _ => grouped.push((source_id, vec![clip])),
                    }
                }
            }
        }
    }
    grouped
        .into_iter()
        .map(|(id, pieces)| {
            let primary = pieces
                .iter()
                .find(|piece| piece["method"].as_str() != Some("narration"))
                .unwrap_or(&pieces[0]);
            (
                id,
                primary["speaker"].as_str().unwrap_or_default().to_owned(),
                primary["text"].as_str().unwrap_or_default().to_owned(),
            )
        })
        .collect()
}

type PrimaryPieces = Vec<(String, String, String)>;

/// Side-by-side speaker comparison of successful runs against the first one.
fn build_side_by_side(runs: &[Value]) -> Vec<Value> {
    let Some(reference) = runs.iter().find(|run| run["ok"].as_bool() == Some(true)) else {
        return Vec::new();
    };
    let reference_pieces = primary_pieces(&reference["plan"]);
    let others: Vec<(&Value, PrimaryPieces)> = runs
        .iter()
        .filter(|run| run["ok"].as_bool() == Some(true))
        .map(|run| (run, primary_pieces(&run["plan"])))
        .collect();
    reference_pieces
        .into_iter()
        .map(|(clip, speaker, text)| {
            let mut providers = Vec::new();
            let mut agree = true;
            for (run, pieces) in &others {
                let other = pieces
                    .iter()
                    .find(|(id, _, _)| id == &clip)
                    .map(|(_, speaker, _)| speaker.clone())
                    .unwrap_or_default();
                if run["provider"].as_str() != reference["provider"].as_str()
                    || run["model"].as_str() != reference["model"].as_str()
                {
                    agree &= other == speaker;
                }
                providers.push(json!({
                    "provider": run["provider"],
                    "model": run["model"],
                    "speaker": other,
                }));
            }
            json!({
                "clip": clip,
                "text": text.chars().take(160).collect::<String>(),
                "reference_speaker": speaker,
                "providers": providers,
                "agree": agree,
            })
        })
        .collect()
}

/// Compare direction providers on selected chapters without saving anything.
pub(super) async fn compare(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(request): Json<CompareRequest>,
) -> ApiResult<Json<Value>> {
    if request.runs.is_empty() || request.runs.len() > 4 {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Choose between 1 and 4 providers to compare".into(),
        ));
    }
    let input = read_source(&app, &id, request.chapters.as_deref(), false, false)?;
    let input_value = serde_json::to_value(&input).context("Encoding book input")?;
    let mut runs = Vec::new();
    for spec in &request.runs {
        let started = std::time::Instant::now();
        let row = match run_provider(&app, &input_value, spec).await {
            Ok(plan_value) => match serde_json::from_value::<Plan>(plan_value.clone()) {
                Ok(plan) => json!({
                    "provider": spec.provider, "model": spec.model, "ok": true,
                    "wall_seconds": started.elapsed().as_secs_f64(),
                    "analyzer": plan.analyzer,
                    "dialogue_groups": plan.dialogue_groups,
                    "model_groups": plan.model_groups,
                    "plan": plan_value,
                }),
                Err(error) => {
                    json!({"provider": spec.provider, "model": spec.model, "ok": false, "error": format!("{error:#}")})
                }
            },
            Err(error) => {
                json!({"provider": spec.provider, "model": spec.model, "ok": false, "error": format!("{error:#}")})
            }
        };
        runs.push(row);
    }
    let mut fixture_name = None;
    if let Some(name) = &request.fixture {
        let fixture_path = resolve_fixture(&app.cfg.research, name)?;
        let script = app.cfg.research.join("src/benchmarks/score_direction.py");
        if !script.is_file() {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                format!("Scorer not found: {}", script.display()),
            ));
        }
        for run in &mut runs {
            if run["ok"].as_bool() != Some(true) {
                continue;
            }
            match score_run(&app, &script, &fixture_path, &run["plan"]).await {
                Ok(scores) => run["scores"] = scores,
                Err(error) => run["scores_error"] = json!(format!("{error:#}")),
            }
        }
        fixture_name = Some(name.clone());
    }
    let side_by_side = build_side_by_side(&runs);
    Ok(Json(json!({
        "runs": runs,
        "side_by_side": side_by_side,
        "fixture": fixture_name,
        "chapters": input.chapters.iter().map(|c| c.id.clone()).collect::<Vec<_>>(),
    })))
}

pub(super) async fn direct(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    request: Option<Json<DirectRequest>>,
) -> ApiResult<Json<Value>> {
    let request = request.map(|Json(request)| request).unwrap_or_default();
    let (book_default, global_default) = {
        let conn = app.db.lock()?;
        let book = conn
            .query_row(
                "SELECT default_provider,default_model FROM studio_production WHERE project_id=?1",
                [&id],
                |row| {
                    Ok((
                        row.get::<_, Option<String>>(0)?,
                        row.get::<_, Option<String>>(1)?,
                    ))
                },
            )
            .optional()
            .context("Reading book direction default")?
            .and_then(|(provider, model)| provider.map(|provider| (provider, model)));
        let global = conn
            .query_row(
                "SELECT value FROM settings WHERE key='direction_default'",
                [],
                |row| row.get::<_, String>(0),
            )
            .optional()
            .context("Reading global direction default")?
            .and_then(|raw| serde_json::from_str::<Value>(&raw).ok())
            .and_then(|value| {
                value["provider"].as_str().map(|provider| {
                    (
                        provider.to_string(),
                        value["model"].as_str().map(str::to_owned),
                    )
                })
            });
        (book, global)
    };
    let (provider, default_model) = resolve_direction(
        &request.provider,
        book_default,
        global_default,
        &app.cfg.direction_provider,
    );
    let model = request.model.clone().or(default_model);
    match provider.as_str() {
        "worker" => {
            crate::cluster::book_target(&app, "direction")
                .context("Connect a book-direction worker to analyze a book")?;
        }
        "mistral" if app.cfg.mistral_api_key.is_none() => {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                "TTS_MISTRAL_API_KEY is not configured on the coordinator".into(),
            ));
        }
        "rules" | "mistral" => {}
        other => {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                format!("Unknown direction provider: {other}"),
            ));
        }
    }
    let scope = request.chapters.clone();
    let force = request.force;
    if force {
        // Re-directing a rendered book is safe only when no render work is in
        // flight; queued/rendering segments would lose their jobs.
        let conn = app.db.lock()?;
        let active: bool = conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM studio_segments s JOIN studio_chapters c ON s.chapter_id=c.id WHERE c.project_id=?1 AND s.state IN ('queued','rendering'))",
                [&id],
                |row| row.get(0),
            )
            .context("Checking active render jobs")?;
        if active {
            return Err(conflict(
                "Project has active render jobs; wait for them to finish before re-directing",
            ));
        }
    }
    let input = read_source(
        &app,
        &id,
        scope.as_deref(),
        !force,
        scope.is_none() && !force,
    )?;
    {
        let conn = app.db.lock()?;
        conn.execute("INSERT INTO studio_production(project_id,analysis_state) VALUES(?1,'analyzing') ON CONFLICT(project_id) DO UPDATE SET analysis_state='analyzing',analysis_error=NULL,cast_warnings=NULL", [&id]).context("Starting analysis")?;
    }
    let mut input_value = serde_json::to_value(&input).context("Encoding book input")?;
    {
        let conn = app.db.lock()?;
        let overrides = load_overrides(&conn, &id)?;
        if !overrides.is_empty() {
            input_value["casting"] = casting_input(&overrides);
        }
    }
    let spec = RunSpec {
        provider: provider.clone(),
        model: model.clone(),
    };
    tokio::spawn(async move {
        let result = async {
            let plan_value = run_provider(&app, &input_value, &spec).await?;
            let plan: Plan =
                serde_json::from_value(plan_value).context("Parsing direction plan")?;
            save_plan(&app, &id, &input, plan)
        }
        .await;
        if let Err(error) = result {
            tracing::warn!(%error, "Studio book direction failed");
            if let Ok(conn) = app.db.lock() {
                let _ = conn.execute("UPDATE studio_production SET analysis_state='failed',analysis_error=?2 WHERE project_id=?1 AND analysis_state='analyzing'", params![id,error.to_string()]);
            }
        }
    });
    Ok(Json(
        json!({"analysis_state":"analyzing","provider":provider}),
    ))
}

fn compact(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}
fn valid_cue(ambient: &str, effect: &str, offset_ms: i64) -> bool {
    AMBIENCE.contains(&ambient) && EFFECTS.contains(&effect) && (0..=5000).contains(&offset_ms)
}
fn save_plan(app: &App, id: &str, input: &SourceBook, mut plan: Plan) -> Result<()> {
    if input.chapters.len() != plan.chapters.len() {
        bail!("Direction changed chapter count");
    }
    let available = crate::cluster::engines(app);
    let available_ids: Vec<String> = available.iter().map(|e| e.id.to_string()).collect();
    let default = crate::cluster::default_prefs(app);
    let fallback = crate::model::engine(&default.engine).context("No fallback voice")?;
    let mut assigned = HashMap::<String, Prefs>::new();
    for chapter in &mut plan.chapters {
        for clip in &mut chapter.clips {
            if !available.iter().any(|e| e.id == clip.prefs.engine) {
                let voice = assigned.len() % fallback.voices.len();
                let prefs = assigned.entry(clip.speaker.clone()).or_insert_with(|| {
                    let mut prefs = default.clone();
                    prefs.voice = fallback.voices[voice].into();
                    prefs
                });
                clip.prefs = prefs.clone();
            }
        }
    }
    // Manual cast overrides win over the plan. Request-scoped pins already
    // steered plan_book; this re-apply also carries speed and covers plans
    // produced before an override existed. Offline engines keep the plan
    // assignment and are reported as warnings.
    let overrides = {
        let conn = app.db.lock()?;
        load_overrides(&conn, id)?
    };
    let mut offline_pins: Vec<String> = Vec::new();
    for chapter in &mut plan.chapters {
        for clip in &mut chapter.clips {
            let (row, offline) = resolve_override(&overrides, &clip.speaker, &available_ids);
            if offline && !offline_pins.contains(&clip.speaker) {
                offline_pins.push(clip.speaker.clone());
            }
            if let Some(row) = row {
                let expressive = engine(&row.engine).is_some_and(|e| e.styles.len() > 1);
                clip.prefs = Prefs {
                    engine: row.engine.clone(),
                    voice: row.voice.clone(),
                    style: if expressive {
                        clip.emotion.clone()
                    } else {
                        "neutral".into()
                    },
                    speed: row.speed,
                    format: "wav".into(),
                };
            }
        }
    }
    let mut roles = HashMap::new();
    for (original, chapter) in input.chapters.iter().zip(&plan.chapters) {
        if original.id != chapter.id {
            bail!("Direction changed chapter order");
        }
        let mut offset = 0;
        for source in &original.clips {
            let start = offset;
            while chapter
                .clips
                .get(offset)
                .is_some_and(|c| c.source_id == source.id)
            {
                offset += 1;
            }
            let text = chapter.clips[start..offset]
                .iter()
                .map(|c| c.text.as_str())
                .collect::<Vec<_>>()
                .join(" ");
            if compact(&text) != compact(&source.text) {
                bail!("Direction changed the original book text");
            }
        }
        if offset != chapter.clips.len() {
            bail!("Direction added unexpected clips");
        }
        for clip in &chapter.clips {
            clip.prefs.validate()?;
            app.cfg.validate_engine(&clip.prefs.engine)?;
            if clip.text.is_empty()
                || clip.text.chars().count() > app.cfg.max_chars.min(1200)
                || clip.speaker.is_empty()
                || clip.speaker.chars().count() > 100
                || !STYLES.contains(&clip.emotion.as_str())
                || !valid_cue(&clip.ambient, &clip.effect, clip.offset_ms)
            {
                bail!("Invalid book direction");
            }
            let assignment = (&clip.prefs.engine, &clip.prefs.voice);
            if roles
                .insert(&clip.speaker, assignment)
                .is_some_and(|prior| prior != assignment)
            {
                bail!("Inconsistent cast voice");
            }
        }
    }
    let mut conn = app.db.lock()?;
    let tx = conn.transaction()?;
    let mut changed = false;
    for chapter in &plan.chapters {
        // Snapshot old rows for selective invalidation, then replace all of
        // them (force re-runs may target rendered books, not only drafts).
        let mut old_rows: HashMap<i64, OldSeg> = HashMap::new();
        {
            let mut query = tx.prepare("SELECT ordinal,speaker,engine,voice,text,state,duration,seconds,job_id,error FROM studio_segments WHERE chapter_id=?1")?;
            let rows = query.query_map([&chapter.id], |row| {
                Ok((
                    row.get::<_, i64>(0)?,
                    OldSeg {
                        speaker: row.get(1)?,
                        engine: row.get(2)?,
                        voice: row.get(3)?,
                        text: row.get(4)?,
                        state: row.get(5)?,
                        duration: row.get(6)?,
                        seconds: row.get(7)?,
                        job_id: row.get(8)?,
                        error: row.get(9)?,
                    },
                ))
            })?;
            for row in rows {
                let (ordinal, seg) = row?;
                old_rows.insert(ordinal, seg);
            }
        }
        if old_rows.len() != chapter.clips.len() {
            changed = true;
        }
        tx.execute(
            "DELETE FROM studio_segments WHERE chapter_id=?1",
            [&chapter.id],
        )?;
        for (ordinal, clip) in chapter.clips.iter().enumerate() {
            let new_id = uid();
            tx.execute("INSERT INTO studio_segments(id,chapter_id,ordinal,text,speaker,engine,voice,style,speed,emotion,direction_method,ambient,effect,offset_ms)
            VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14)",
            params![new_id,chapter.id,ordinal,clip.text,clip.speaker,clip.prefs.engine,clip.prefs.voice,clip.prefs.style,clip.prefs.speed,
                clip.emotion,clip.method,clip.ambient,clip.effect,clip.offset_ms])?;
            match old_rows.get(&(ordinal as i64)) {
                Some(old) => {
                    let same = render_tuple_matches(
                        (&old.speaker, &old.engine, &old.voice, &old.text),
                        &clip.speaker,
                        &clip.prefs.engine,
                        &clip.prefs.voice,
                        &clip.text,
                    );
                    if !same {
                        changed = true;
                    } else if keeps_audio(&old.state) {
                        // Unchanged clip keeps its rendered audio.
                        tx.execute(
                            "UPDATE studio_segments SET state=?2,duration=?3,seconds=?4,job_id=?5,error=?6 WHERE id=?1",
                            params![new_id, old.state, old.duration, old.seconds, old.job_id, old.error],
                        )?;
                    }
                }
                None => changed = true,
            }
        }
    }
    let warnings = if offline_pins.is_empty() {
        None
    } else {
        Some(serde_json::to_string(&offline_pins)?)
    };
    tx.execute("UPDATE studio_production SET analysis_state='ready',analysis_error=NULL,analyzer=?2,dialogue_groups=?3,model_groups=?4,enabled=1,cast_warnings=?5 WHERE project_id=?1",params![id,plan.analyzer,plan.dialogue_groups,plan.model_groups,warnings])?;
    if changed {
        invalidate(&tx, id)?;
    }
    tx.commit()?;
    Ok(())
}

#[derive(Deserialize)]
pub(super) struct CastEdit {
    speaker: String,
    engine: String,
    voice: String,
    speed: f64,
}
pub(super) async fn cast(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(request): Json<CastEdit>,
) -> ApiResult<Json<Value>> {
    let prefs = Prefs {
        engine: request.engine,
        voice: request.voice,
        speed: request.speed,
        style: "neutral".into(),
        format: "wav".into(),
    };
    prefs.validate()?;
    app.cfg.validate_engine(&prefs.engine)?;
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Editing cast")?;
    mutable(&tx, &id)?;
    let expressive = engine(&prefs.engine).unwrap().styles.len() > 1;
    let changed = tx.execute("UPDATE studio_segments SET engine=?3,voice=?4,speed=?5,style=CASE WHEN ?6 THEN emotion ELSE 'neutral' END,
        state='draft',job_id=NULL,duration=NULL,seconds=NULL,error=NULL
        WHERE chapter_id IN (SELECT id FROM studio_chapters WHERE project_id=?1) AND speaker=?2
        AND (engine<>?3 OR voice<>?4 OR speed<>?5 OR style<>CASE WHEN ?6 THEN emotion ELSE 'neutral' END)",
        params![id,request.speaker,prefs.engine,prefs.voice,prefs.speed,expressive]).context("Editing cast")?;
    upsert_override(&tx, &id, &request.speaker, &prefs).context("Saving cast override")?;
    if changed > 0 {
        invalidate(&tx, &id)?;
    }
    tx.commit().context("Saving cast")?;
    Ok(Json(json!({"updated":changed})))
}

pub(super) async fn sound(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(sound): Json<Sound>,
) -> ApiResult<Json<Value>> {
    if ![sound.music, sound.ambience, sound.effect]
        .iter()
        .all(|gain| (0.0..=1.0).contains(gain))
    {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Invalid sound gains".into(),
        ));
    }
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Editing soundtrack")?;
    mutable(&tx, &id)?;
    tx.execute("INSERT INTO studio_production(project_id,enabled,music,ambience,effect) VALUES(?1,?2,?3,?4,?5)
        ON CONFLICT(project_id) DO UPDATE SET enabled=excluded.enabled,music=excluded.music,ambience=excluded.ambience,effect=excluded.effect",
        params![id,sound.enabled,sound.music,sound.ambience,sound.effect]).context("Saving sound settings")?;
    invalidate(&tx, &id)?;
    tx.commit().context("Saving soundtrack")?;
    Ok(Json(json!({"ok":true})))
}

#[derive(Deserialize)]
pub(super) struct Cue {
    ambient: String,
    effect: String,
    offset_ms: i64,
}
pub(super) async fn cue(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(cue): Json<Cue>,
) -> ApiResult<Json<Value>> {
    if !valid_cue(&cue.ambient, &cue.effect, cue.offset_ms) {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Invalid sound cue".into(),
        ));
    }
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Editing sound cue")?;
    let project: String = tx.query_row("SELECT c.project_id FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE s.id=?1", [&id], |r|r.get(0)).optional().context("Finding clip")?.ok_or_else(missing)?;
    mutable(&tx, &project)?;
    tx.execute(
        "UPDATE studio_segments SET ambient=?2,effect=?3,offset_ms=?4 WHERE id=?1",
        params![id, cue.ambient, cue.effect, cue.offset_ms],
    )
    .context("Editing sound cue")?;
    invalidate(&tx, &project)?;
    tx.commit().context("Saving sound cue")?;
    Ok(Json(json!({"ok":true})))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn prefs(engine: &str, voice: &str, speed: f64) -> Prefs {
        Prefs {
            engine: engine.into(),
            voice: voice.into(),
            style: "neutral".into(),
            format: "wav".into(),
            speed,
        }
    }

    fn test_db() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        crate::studio::init(&conn).unwrap();
        for id in ["p1", "p2"] {
            conn.execute(
                "INSERT INTO studio_projects(id,title,author,created,updated) VALUES(?1,'t','a',1,1)",
                [id],
            )
            .unwrap();
        }
        conn
    }

    #[test]
    fn override_upsert_and_project_isolation() {
        let conn = test_db();
        upsert_override(
            &conn,
            "p1",
            "Олена",
            &prefs("holos-cuda", "female-mezzo-young-light", 1.0),
        )
        .unwrap();
        let rows = load_overrides(&conn, "p1").unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].speaker, "Олена");
        assert_eq!(rows[0].engine, "holos-cuda");
        assert_eq!(rows[0].voice, "female-mezzo-young-light");
        // Per-project isolation.
        assert!(load_overrides(&conn, "p2").unwrap().is_empty());
        // Re-upsert updates in place (primary key project+speaker).
        upsert_override(
            &conn,
            "p1",
            "Олена",
            &prefs("supertonic-rknn-v3", "F2", 0.9),
        )
        .unwrap();
        let rows = load_overrides(&conn, "p1").unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].voice, "F2");
        assert_eq!(rows[0].speed, 0.9);
    }

    #[test]
    fn casting_input_shape() {
        let rows = vec![OverrideRow {
            speaker: "Філіп".into(),
            engine: "holos-cuda".into(),
            voice: "male-bass-adult-ringing".into(),
            speed: 1.0,
        }];
        let value = casting_input(&rows);
        assert_eq!(
            value["overrides"]["characters"]["Філіп"]["engine"],
            json!("holos-cuda")
        );
        assert_eq!(
            value["overrides"]["characters"]["Філіп"]["voice"],
            json!("male-bass-adult-ringing")
        );
    }

    #[test]
    fn resolve_override_precedence() {
        let rows = vec![
            OverrideRow {
                speaker: "Олена".into(),
                engine: "holos-cuda".into(),
                voice: "f".into(),
                speed: 1.0,
            },
            OverrideRow {
                speaker: "Гість".into(),
                engine: "offline-engine".into(),
                voice: "v".into(),
                speed: 1.0,
            },
        ];
        let available = vec!["holos-cuda".to_string(), "liltts-gpu".to_string()];
        // Override wins for a known speaker with an online engine.
        let (row, offline) = resolve_override(&rows, "Олена", &available);
        assert!(row.is_some());
        assert!(!offline);
        assert_eq!(row.unwrap().voice, "f");
        // Unknown speaker: no override, no warning.
        let (row, offline) = resolve_override(&rows, "Незнайомець", &available);
        assert!(row.is_none());
        assert!(!offline);
        // Offline engine: plan assignment stands, warning flagged.
        let (row, offline) = resolve_override(&rows, "Гість", &available);
        assert!(row.is_none());
        assert!(offline);
    }

    #[test]
    fn render_tuple_matching() {
        let old = ("Олена", "holos-cuda", "f", "— Привіт!  — сказала Олена.");
        // Identical tuple (compact-normalized text) matches.
        assert!(render_tuple_matches(
            old,
            "Олена",
            "holos-cuda",
            "f",
            "— Привіт! — сказала Олена."
        ));
        // Changed speaker, engine, voice or text does not.
        assert!(!render_tuple_matches(
            old,
            "Філіп",
            "holos-cuda",
            "f",
            "— Привіт! — сказала Олена."
        ));
        assert!(!render_tuple_matches(
            old,
            "Олена",
            "liltts-gpu",
            "f",
            "— Привіт! — сказала Олена."
        ));
        assert!(!render_tuple_matches(
            old,
            "Олена",
            "holos-cuda",
            "F2",
            "— Привіт! — сказала Олена."
        ));
        assert!(!render_tuple_matches(
            old,
            "Олена",
            "holos-cuda",
            "f",
            "— Інший текст."
        ));
    }

    #[test]
    fn keeps_audio_only_for_finished_renders() {
        assert!(keeps_audio("completed"));
        assert!(!keeps_audio("draft"));
        assert!(!keeps_audio("failed"));
        assert!(!keeps_audio("cancelled"));
        assert!(!keeps_audio("queued"));
        assert!(!keeps_audio("rendering"));
    }

    #[test]
    fn direction_resolution_precedence() {
        let book = || Some(("mistral".to_string(), Some("mistral-5-0-flash".to_string())));
        let global = || Some(("rules".to_string(), None));
        // Explicit request wins over everything.
        let (provider, model) =
            resolve_direction(&Some("worker".to_string()), book(), global(), "rules");
        assert_eq!((provider.as_str(), model), ("worker", None));
        // Book default beats global and env.
        let (provider, model) = resolve_direction(&None, book(), global(), "worker");
        assert_eq!(
            (provider.as_str(), model.as_deref()),
            ("mistral", Some("mistral-5-0-flash"))
        );
        // Global beats env.
        let (provider, model) = resolve_direction(&None, None, global(), "worker");
        assert_eq!((provider.as_str(), model), ("rules", None));
        // Env is the fallback.
        let (provider, model) = resolve_direction(&None, None, None, "worker");
        assert_eq!((provider.as_str(), model), ("worker", None));
    }

    #[test]
    fn fixture_resolution_rejects_traversal() {
        let research = PathBuf::from("D:\\Projects\\My\\nv-jetson-tts");
        assert!(resolve_fixture(&research, "../secret.json").is_err());
        assert!(resolve_fixture(&research, "a/b.json").is_err());
        assert!(resolve_fixture(&research, "fixture.txt").is_err());
        assert!(resolve_fixture(&research, "").is_err());
        assert!(resolve_fixture(&research, "missing.json").is_err()); // not on disk
    }
}
