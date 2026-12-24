use super::*;
use crate::model::{engine, STYLES};
use std::collections::{BTreeMap, HashMap, HashSet};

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
        // Speech-tag metadata: tag spans never become segment rows, so the
        // plan's tag text rides on the spoken row, and the first row of each
        // source clip keeps the original clip text for re-runs.
        ("tag_text", "TEXT"),
        ("source_text", "TEXT"),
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
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS studio_casting_config (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at INTEGER NOT NULL
    );",
    )?;
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS studio_cast (
        project_id TEXT NOT NULL REFERENCES studio_projects(id),
        name TEXT NOT NULL,
        aliases TEXT NOT NULL DEFAULT '[]',
        gender TEXT NOT NULL DEFAULT 'unknown',
        age TEXT NOT NULL DEFAULT 'unknown',
        prominence TEXT NOT NULL DEFAULT 'minor',
        description TEXT NOT NULL DEFAULT '',
        sample_quote TEXT NOT NULL DEFAULT '',
        confidence REAL NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT '',
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (project_id, name)
    );
    CREATE TABLE IF NOT EXISTS studio_cast_meta (
        project_id TEXT PRIMARY KEY REFERENCES studio_projects(id),
        sample_hash TEXT NOT NULL,
        provider TEXT,
        model TEXT,
        extracted_at INTEGER NOT NULL
    );",
    )?;
    // Speaker review queue for low-confidence attributions. Keyed by
    // (chapter_id, source_id) — save_plan regenerates segment ids on every
    // re-run, so the segment id must never be used as a key.
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS studio_review (
        project_id TEXT NOT NULL REFERENCES studio_projects(id),
        chapter_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        suggested_speaker TEXT NOT NULL,
        corrected_speaker TEXT,
        confidence REAL NOT NULL,
        method TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        updated_at INTEGER NOT NULL,
        excerpt TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (project_id, chapter_id, source_id)
    );",
    )?;
    let prod_columns = {
        let mut query = conn.prepare("PRAGMA table_info(studio_production)")?;
        let rows = query.query_map([], |row| row.get::<_, String>(1))?;
        rows.collect::<rusqlite::Result<Vec<_>>>()?
    };
    for (name, spec) in [
        ("cast_warnings", "TEXT"),
        ("cast_summary", "TEXT"),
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

/// Merge the saved casting config and per-project character pins into a
/// direction input (`input.casting`), consumed by request_casting on both the
/// coordinator-local subprocess and the worker HTTP path. Returns false when
/// nothing is stored (legacy input, no `casting` key is added).
fn apply_casting(input: &mut Value, config: Option<&Value>, overrides: &[OverrideRow]) -> bool {
    if config.is_none() && overrides.is_empty() {
        return false;
    }
    let mut casting = config.cloned().unwrap_or_else(|| json!({}));
    // Project pins win over the saved characters per speaker; the saved
    // narrator pin and weights stay in effect.
    if !overrides.is_empty() {
        let mut characters = casting["overrides"]["characters"]
            .as_object()
            .cloned()
            .unwrap_or_default();
        for row in overrides {
            characters.insert(
                row.speaker.clone(),
                json!({"engine": row.engine, "voice": row.voice}),
            );
        }
        casting["overrides"]["characters"] = json!(characters);
    }
    input["casting"] = casting;
    true
}

// ---- Book-level cast table (extraction, manual editing, injection) ----

/// One character of the book-level cast table (`studio_cast`).
#[derive(Clone, Debug, PartialEq, Serialize)]
struct CastRow {
    name: String,
    aliases: Vec<String>,
    gender: String,
    age: String,
    prominence: String,
    description: String,
    sample_quote: String,
    confidence: f64,
    source: String,
}

/// Extraction provenance for a project's cast table (`studio_cast_meta`).
#[derive(Clone, Debug, PartialEq, Serialize)]
struct CastMeta {
    sample_hash: String,
    provider: Option<String>,
    model: Option<String>,
    extracted_at: i64,
}

const CAST_GENDERS: &[&str] = &["male", "female", "unknown"];
const CAST_AGES: &[&str] = &["child", "young", "adult", "mature", "unknown"];
const CAST_PROMINENCE: &[&str] = &["main", "secondary", "minor"];
const CAST_MAX_ROWS: usize = 500;
const CAST_MAX_NAME: usize = 100;
const CAST_MAX_TEXT: usize = 2000;

fn bad_request(message: impl Into<String>) -> ApiError {
    ApiError(StatusCode::BAD_REQUEST, message.into())
}
fn bad_gateway(message: impl Into<String>) -> ApiError {
    ApiError(StatusCode::BAD_GATEWAY, message.into())
}

/// Saved cast rows for a project, ordered by name for stable output.
fn load_cast(conn: &Connection, project: &str) -> Result<Vec<CastRow>> {
    let mut query = conn.prepare(
        "SELECT name,aliases,gender,age,prominence,description,sample_quote,confidence,source
         FROM studio_cast WHERE project_id=?1 ORDER BY name",
    )?;
    let rows = query
        .query_map([project], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
                row.get::<_, String>(5)?,
                row.get::<_, String>(6)?,
                row.get::<_, f64>(7)?,
                row.get::<_, String>(8)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    rows.into_iter()
        .map(
            |(
                name,
                aliases,
                gender,
                age,
                prominence,
                description,
                sample_quote,
                confidence,
                source,
            )| {
                Ok(CastRow {
                    aliases: serde_json::from_str(&aliases)
                        .context("Parsing stored cast aliases")?,
                    name,
                    gender,
                    age,
                    prominence,
                    description,
                    sample_quote,
                    confidence,
                    source,
                })
            },
        )
        .collect()
}

/// Saved extraction metadata for a project, or None when never extracted.
fn load_cast_meta(conn: &Connection, project: &str) -> Result<Option<CastMeta>> {
    conn.query_row(
        "SELECT sample_hash,provider,model,extracted_at FROM studio_cast_meta WHERE project_id=?1",
        [project],
        |row| {
            Ok(CastMeta {
                sample_hash: row.get(0)?,
                provider: row.get(1)?,
                model: row.get(2)?,
                extracted_at: row.get(3)?,
            })
        },
    )
    .optional()
    .context("Reading cast meta")
}

/// Replace the project's cast rows inside the caller's transaction.
fn replace_cast(conn: &Connection, project: &str, rows: &[CastRow]) -> Result<()> {
    conn.execute("DELETE FROM studio_cast WHERE project_id=?1", [project])?;
    for row in rows {
        conn.execute(
            "INSERT INTO studio_cast(project_id,name,aliases,gender,age,prominence,description,sample_quote,confidence,source,updated_at)
             VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
            params![
                project,
                row.name,
                serde_json::to_string(&row.aliases)?,
                row.gender,
                row.age,
                row.prominence,
                row.description,
                row.sample_quote,
                row.confidence,
                row.source,
                now()
            ],
        )?;
    }
    Ok(())
}

/// Upsert the extraction metadata for a project.
fn save_cast_meta(conn: &Connection, project: &str, meta: &CastMeta) -> Result<()> {
    conn.execute(
        "INSERT INTO studio_cast_meta(project_id,sample_hash,provider,model,extracted_at)
         VALUES(?1,?2,?3,?4,?5)
         ON CONFLICT(project_id) DO UPDATE SET sample_hash=excluded.sample_hash,
         provider=excluded.provider,model=excluded.model,extracted_at=excluded.extracted_at",
        params![
            project,
            meta.sample_hash,
            meta.provider,
            meta.model,
            meta.extracted_at
        ],
    )?;
    Ok(())
}

/// Validate one cast row shared by extraction output and manual PUTs:
/// non-empty name, known gender/age/prominence, string aliases, string
/// description/quote. Source and confidence are taken from the row when
/// present (extraction) and overridden by the caller (manual PUT).
fn parse_cast_row(row: &Value, label: &str) -> std::result::Result<CastRow, String> {
    let fail = |message: String| format!("{label} {message}");
    let object = row
        .as_object()
        .ok_or_else(|| fail("must be a JSON object".to_string()))?;
    let name = object
        .get("name")
        .and_then(Value::as_str)
        .map(str::trim)
        .unwrap_or_default();
    if name.is_empty() {
        return Err(fail("needs a non-empty name".into()));
    }
    if name.chars().count() > CAST_MAX_NAME {
        return Err(fail(format!("name exceeds {CAST_MAX_NAME} characters")));
    }
    let enum_field = |key: &str, allowed: &[&str]| -> std::result::Result<String, String> {
        let value = object
            .get(key)
            .and_then(Value::as_str)
            .ok_or_else(|| fail(format!("needs a {key} string")))?;
        if !allowed.contains(&value) {
            return Err(fail(format!(
                "has an unknown {key}: {value} (expected one of {})",
                allowed.join(", ")
            )));
        }
        Ok(value.to_owned())
    };
    let gender = enum_field("gender", CAST_GENDERS)?;
    let age = enum_field("age", CAST_AGES)?;
    let prominence = enum_field("prominence", CAST_PROMINENCE)?;
    let aliases = match object.get("aliases") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(items)) => {
            let mut aliases = Vec::with_capacity(items.len());
            for alias in items {
                let alias = alias
                    .as_str()
                    .ok_or_else(|| fail("has an alias that is not a string".into()))?;
                if alias.chars().count() > CAST_MAX_NAME {
                    return Err(fail(format!("alias exceeds {CAST_MAX_NAME} characters")));
                }
                aliases.push(alias.to_owned());
            }
            aliases
        }
        Some(_) => return Err(fail("aliases must be an array of strings".into())),
    };
    let text_field = |key: &str| -> std::result::Result<String, String> {
        match object.get(key) {
            None | Some(Value::Null) => Ok(String::new()),
            Some(Value::String(text)) => {
                if text.chars().count() > CAST_MAX_TEXT {
                    Err(fail(format!("{key} exceeds {CAST_MAX_TEXT} characters")))
                } else {
                    Ok(text.clone())
                }
            }
            Some(_) => Err(fail(format!("needs {key} to be a string"))),
        }
    };
    let description = text_field("description")?;
    let sample_quote = text_field("sample_quote")?;
    Ok(CastRow {
        name: name.to_owned(),
        aliases,
        gender,
        age,
        prominence,
        description,
        sample_quote,
        confidence: object
            .get("confidence")
            .and_then(Value::as_f64)
            .unwrap_or(0.0),
        source: object
            .get("source")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned(),
    })
}

/// Validate a PUT /cast body into rows to store: a rows array, each row
/// valid, unique names. Saved rows are marked manual with full confidence.
fn validate_cast_put(body: &Value) -> ApiResult<Vec<CastRow>> {
    let rows = body
        .as_object()
        .and_then(|object| object.get("rows"))
        .and_then(Value::as_array)
        .ok_or_else(|| bad_request("Cast body must carry a rows array"))?;
    if rows.len() > CAST_MAX_ROWS {
        return Err(bad_request(format!(
            "Cast table accepts at most {CAST_MAX_ROWS} rows"
        )));
    }
    let mut result: Vec<CastRow> = Vec::with_capacity(rows.len());
    for (index, row) in rows.iter().enumerate() {
        let mut cast_row =
            parse_cast_row(row, &format!("Cast row {}", index + 1)).map_err(bad_request)?;
        if result.iter().any(|existing| existing.name == cast_row.name) {
            return Err(bad_request(format!(
                "Cast row {} repeats the name {}",
                index + 1,
                cast_row.name
            )));
        }
        cast_row.source = "manual".into();
        cast_row.confidence = 1.0;
        result.push(cast_row);
    }
    Ok(result)
}

/// Parse a successful extraction CLI output ({rows, meta}) into storable
/// rows and meta. Provider/model fall back to the request values when the
/// script does not report them; extracted_at falls back to now.
fn parse_extraction_payload(
    payload: &Value,
    provider: &str,
    model: Option<&str>,
) -> ApiResult<(Vec<CastRow>, CastMeta)> {
    let fail = |message: String| bad_gateway(format!("Invalid cast extraction output: {message}"));
    let object = payload
        .as_object()
        .ok_or_else(|| fail("expected a JSON object".into()))?;
    let rows = object
        .get("rows")
        .and_then(Value::as_array)
        .ok_or_else(|| fail("rows array is missing".into()))?;
    if rows.len() > CAST_MAX_ROWS {
        return Err(fail(format!("carries more than {CAST_MAX_ROWS} rows")));
    }
    let mut result: Vec<CastRow> = Vec::with_capacity(rows.len());
    for (index, row) in rows.iter().enumerate() {
        let cast_row = parse_cast_row(row, &format!("Row {}", index + 1)).map_err(fail)?;
        if result.iter().any(|existing| existing.name == cast_row.name) {
            return Err(fail(format!("repeats the name {}", cast_row.name)));
        }
        result.push(cast_row);
    }
    let meta = object
        .get("meta")
        .ok_or_else(|| fail("meta object is missing".into()))?;
    let sample_hash = meta
        .get("sample_hash")
        .and_then(Value::as_str)
        .filter(|hash| !hash.is_empty())
        .or_else(|| object.get("sample_hash").and_then(Value::as_str))
        .filter(|hash| !hash.is_empty())
        .ok_or_else(|| fail("meta.sample_hash is missing".into()))?;
    let meta = CastMeta {
        sample_hash: sample_hash.to_owned(),
        provider: Some(
            meta.get("provider")
                .and_then(Value::as_str)
                .unwrap_or(provider)
                .to_owned(),
        ),
        model: meta
            .get("model")
            .and_then(Value::as_str)
            .map(str::to_owned)
            .or_else(|| model.map(str::to_owned)),
        extracted_at: meta
            .get("extracted_at")
            .and_then(Value::as_i64)
            .unwrap_or_else(now),
    };
    Ok((result, meta))
}

/// GET /cast staleness: saved meta AND a different current sample hash.
/// Without meta, or when the current hash cannot be computed (no --hash-only
/// support yet, missing script, locked book), report fresh (false).
fn cast_is_stale(stored: Option<&str>, current: Option<&str>) -> bool {
    match (stored, current) {
        (Some(stored), Some(current)) => stored != current,
        _ => false,
    }
}

/// Add the book cast table to a direction input (`input.cast`, consumed by
/// the Python direction code on both the coordinator-local subprocess and the
/// worker HTTP path). Returns false when the project has no cast rows (no
/// `cast` key is added).
fn apply_cast_rows(input: &mut Value, rows: &[CastRow]) -> bool {
    if rows.is_empty() {
        return false;
    }
    input["cast"] = json!(rows
        .iter()
        .map(|row| json!({
            "name": row.name,
            "aliases": row.aliases,
            "gender": row.gender,
            "age": row.age,
            "prominence": row.prominence,
        }))
        .collect::<Vec<_>>());
    true
}

/// Build the direction-shaped book input ({chapters, npu, supertonic, engines})
/// for the extraction CLI, exactly like direction runs do.
fn book_input(app: &App, id: &str) -> ApiResult<Value> {
    let input = read_source(app, id, None, false, false)?;
    Ok(serde_json::to_value(&input).context("Encoding book input")?)
}

/// Invoke src/books/cast_extraction.py: either the full extraction (writes
/// output.json) or a --hash-only probe (prints {"sample_hash": ...} JSON to
/// stdout). The 120s timeout matches the direction scorer; Mistral env
/// handling copies run_local_direction.
async fn run_cast_extraction(
    app: &App,
    input: &Value,
    provider: &str,
    model: Option<&str>,
    hash_only: bool,
) -> Result<Value> {
    let script = app.cfg.research.join("src/books/cast_extraction.py");
    if !script.is_file() {
        bail!("Cast extraction script not found: {}", script.display());
    }
    // Work inside the service data dir; the process temp dir may hold a
    // POSIX-style path on Windows (see run_local_direction).
    let work = app
        .cfg
        .data
        .join("cast-tmp")
        .join(Uuid::new_v4().to_string());
    std::fs::create_dir_all(&work).context("Creating cast extraction work directory")?;
    let input_path = work.join("input.json");
    std::fs::write(&input_path, serde_json::to_vec(input)?)
        .context("Writing cast extraction input")?;
    // Canonicalize so Windows accepts the interpreter path (CreateProcess
    // rejects forward slashes in the application name).
    let python = std::fs::canonicalize(&app.cfg.python).unwrap_or_else(|_| app.cfg.python.clone());
    let mut command = Command::new(&python);
    command
        .arg(&script)
        .arg("--input")
        .arg(&input_path)
        .arg("--provider")
        .arg(provider);
    if let Some(model) = model {
        command.arg("--model").arg(model);
    }
    if hash_only {
        command.arg("--hash-only");
    } else {
        command.arg("--output").arg(work.join("output.json"));
    }
    if let Some(key) = &app.cfg.mistral_api_key {
        command.env("TTS_MISTRAL_API_KEY", key);
    }
    command.env("TTS_MISTRAL_BASE_URL", &app.cfg.mistral_base_url);
    if let Some(default_model) = &app.cfg.mistral_model {
        command.env("TTS_MISTRAL_MODEL", default_model);
    }
    let result = timeout(Duration::from_secs(120), command.output()).await;
    let output = result
        .context("Cast extraction timed out")?
        .map_err(|error| anyhow::anyhow!("spawning {}: {error}", python.display()))?;
    let extracted = if hash_only {
        serde_json::from_slice(&output.stdout).context("Parsing cast extraction hash output")
    } else {
        std::fs::read(work.join("output.json"))
            .context("Cast extraction produced no output file")
            .and_then(|bytes| {
                serde_json::from_slice(&bytes).context("Parsing cast extraction output")
            })
    };
    let _ = std::fs::remove_dir_all(&work);
    if !output.status.success() {
        bail!(
            "Cast extraction failed: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    extracted
}

/// Last 400 characters of a subprocess error, for API error bodies.
fn truncate_excerpt(text: &str) -> String {
    let text = text.trim();
    let count = text.chars().count();
    if count <= 400 {
        text.to_owned()
    } else {
        text.chars().skip(count - 400).collect()
    }
}

/// Current sample hash for staleness: run the extraction CLI --hash-only over
/// the book. None = hash unavailable (flag not supported yet, missing script,
/// locked book) and the GET must report stale=false rather than guess.
async fn current_sample_hash(app: &App, id: &str) -> Option<String> {
    let input = book_input(app, id).ok()?;
    let payload = run_cast_extraction(app, &input, "rules", None, true)
        .await
        .ok()?;
    payload["sample_hash"].as_str().map(str::to_owned)
}

#[derive(Deserialize, Default)]
pub(super) struct CastExtractRequest {
    provider: Option<String>,
    model: Option<String>,
}

/// POST /api/studio/projects/{id}/cast/extract: run the cast extraction CLI
/// over the book and replace the project's cast rows with the result.
/// A failed or unparsable extraction stores nothing and answers 502.
pub(super) async fn extract_cast(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    request: Option<Json<CastExtractRequest>>,
) -> ApiResult<Json<Value>> {
    let request = request.map(|Json(request)| request).unwrap_or_default();
    let provider = request.provider.clone().unwrap_or_else(|| "rules".into());
    if !matches!(provider.as_str(), "rules" | "mistral") {
        return Err(bad_request(format!(
            "Unknown cast extraction provider: {provider}"
        )));
    }
    if provider == "mistral" && app.cfg.mistral_api_key.is_none() {
        return Err(bad_request(
            "TTS_MISTRAL_API_KEY is not configured on the coordinator",
        ));
    }
    let input = book_input(&app, &id)?;
    let payload = run_cast_extraction(&app, &input, &provider, request.model.as_deref(), false)
        .await
        .map_err(|error| bad_gateway(truncate_excerpt(&format!("{error:#}"))))?;
    let (rows, meta) = parse_extraction_payload(&payload, &provider, request.model.as_deref())?;
    {
        let mut conn = app.db.lock()?;
        let tx = conn.transaction().context("Saving extracted cast")?;
        replace_cast(&tx, &id, &rows)?;
        save_cast_meta(&tx, &id, &meta)?;
        tx.commit().context("Saving extracted cast")?;
    }
    Ok(Json(
        json!({"ok": true, "rows": rows, "meta": meta, "stale": false}),
    ))
}

/// GET /api/studio/projects/{id}/cast: saved rows, extraction meta and the
/// stale flag (meta present and the current book sample hash differs).
pub(super) async fn get_cast(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
) -> ApiResult<Json<Value>> {
    let (rows, meta) = {
        let conn = app.db.lock()?;
        let exists: bool = conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM studio_projects WHERE id=?1)",
                [&id],
                |row| row.get(0),
            )
            .context("Checking project")?;
        if !exists {
            return Err(missing());
        }
        (load_cast(&conn, &id)?, load_cast_meta(&conn, &id)?)
    };
    let stale = match &meta {
        None => false,
        Some(meta) => {
            let current = current_sample_hash(&app, &id).await;
            cast_is_stale(Some(&meta.sample_hash), current.as_deref())
        }
    };
    Ok(Json(json!({"rows": rows, "meta": meta, "stale": stale})))
}

/// PUT /api/studio/projects/{id}/cast: validate and replace the project's
/// cast rows with manually edited ones (source=manual, confidence=1.0;
/// extraction meta is left untouched). Nothing is written on invalid input.
pub(super) async fn put_cast(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(body): Json<Value>,
) -> ApiResult<Json<Value>> {
    let rows = validate_cast_put(&body)?;
    let mut conn = app.db.lock()?;
    let exists: bool = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM studio_projects WHERE id=?1)",
            [&id],
            |row| row.get(0),
        )
        .context("Checking project")?;
    if !exists {
        return Err(missing());
    }
    let tx = conn.transaction().context("Saving cast")?;
    replace_cast(&tx, &id, &rows)?;
    tx.commit().context("Saving cast")?;
    let saved = load_cast(&conn, &id)?;
    Ok(Json(json!({"ok": true, "rows": saved})))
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
    /// Attribution confidence (0..1) carried by spoken clips in the direction
    /// plan; missing on narration pieces or legacy plans, so it defaults to 0.
    #[serde(default)]
    confidence: f64,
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
    // Direction input and plan fallback are routing: registry-backed engines
    // only, so unregistered union entries and ignored ids never steer plans.
    let available_engines = crate::cluster::registered_engines(app);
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
        let mut query = tx.prepare("SELECT c.id,s.id,s.text,s.state,s.source_text FROM studio_chapters c JOIN studio_segments s ON s.chapter_id=c.id WHERE c.project_id=?1 ORDER BY c.ordinal,s.ordinal").context("Reading original text")?;
        let rows = query
            .query_map([&id], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, Option<String>>(4)?,
                ))
            })
            .context("Reading original text")?;
        for row in rows {
            let (chapter, clip, text, state, source_text) = row.context("Reading original text")?;
            if let Some(scope) = scope {
                if !scope.iter().any(|wanted| wanted == &chapter) {
                    continue;
                }
            }
            if require_draft && state != "draft" {
                return Err(conflict("Book direction requires draft clips"));
            }
            // A directed segment row carries the original clip text in
            // `source_text`; prefer it over the split piece text so a
            // re-run reads the clip whole, attribution tags intact.
            let text = source_text.unwrap_or(text);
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
            "coordinator_engines": engines_for_ui(&app).iter().map(|e| e.id.clone()).collect::<Vec<_>>(),
        },
    })))
}

/// Key holding the single casting document in `studio_casting_config`.
const CASTING_CONFIG_KEY: &str = "casting";

/// The curated voice catalog embedded from src/books/voices.catalog.json,
/// shared with src/books/voice_registry.py.
fn voice_catalog() -> Result<Value> {
    serde_json::from_str(include_str!("../../../src/books/voices.catalog.json"))
        .context("Parsing voice catalog")
}

/// Does the catalog contain this engine/voice pair?
fn catalog_has_pair(catalog: &Value, engine: &str, voice: &str) -> bool {
    catalog["voices"].as_array().is_some_and(|voices| {
        voices
            .iter()
            .any(|v| v["engine"].as_str() == Some(engine) && v["voice"].as_str() == Some(voice))
    })
}

/// Read the saved casting document (weights, overrides, narrator) or None.
fn load_casting_config(conn: &Connection) -> Result<Option<Value>> {
    let raw: Option<String> = conn
        .query_row(
            "SELECT value FROM studio_casting_config WHERE key=?1",
            [CASTING_CONFIG_KEY],
            |row| row.get(0),
        )
        .optional()?;
    raw.map(|text| serde_json::from_str(&text))
        .transpose()
        .context("Parsing saved casting config")
}

/// Persist the casting document after validation (PUT handler).
fn save_casting_config(conn: &Connection, document: &Value) -> Result<()> {
    conn.execute(
        "INSERT INTO studio_casting_config(key,value,updated_at) VALUES(?1,?2,?3)
         ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        params![CASTING_CONFIG_KEY, document.to_string(), now()],
    )
    .context("Saving casting config")?;
    Ok(())
}

/// Reject a weight entry: only tier/distinct/gender, numeric and non-negative.
fn validate_weight(key: &str, value: &Value) -> ApiResult<()> {
    if !matches!(key, "tier" | "distinct" | "gender") {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            format!("Unknown weight key: {key} (expected tier, distinct or gender)"),
        ));
    }
    let number = value.as_f64().ok_or_else(|| {
        ApiError(
            StatusCode::BAD_REQUEST,
            format!("Weight {key} must be a number"),
        )
    })?;
    if !number.is_finite() || number < 0.0 {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            format!("Weight {key} must be a non-negative number"),
        ));
    }
    Ok(())
}

/// Validate a character/narrator override entry against the catalog. Entries
/// either carry a gender hint, or pin both engine and voice to a catalog pair.
fn validate_pin(catalog: &Value, entry: &Value, label: &str) -> ApiResult<()> {
    let object = entry.as_object().ok_or_else(|| {
        ApiError(
            StatusCode::BAD_REQUEST,
            format!("Override for {label} must be an object"),
        )
    })?;
    // String fields, with a clear 400 when a pin is present but not a string.
    let string_field = |key: &str| -> ApiResult<Option<&str>> {
        match object.get(key) {
            None => Ok(None),
            Some(Value::String(text)) => Ok(Some(text.as_str())),
            Some(_) => Err(ApiError(
                StatusCode::BAD_REQUEST,
                format!("Override {key} for {label} must be a string"),
            )),
        }
    };
    match (string_field("engine")?, string_field("voice")?) {
        (Some(engine), Some(voice)) => {
            if !catalog_has_pair(catalog, engine, voice) {
                return Err(ApiError(
                    StatusCode::BAD_REQUEST,
                    format!("Unknown voice pair for {label}: {engine}:{voice}"),
                ));
            }
        }
        (Some(_), None) | (None, Some(_)) => {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                format!("Override for {label} must pin both engine and voice"),
            ));
        }
        (None, None) => {}
    }
    string_field("gender")?;
    Ok(())
}

/// Validate a PUT /api/studio/casting body and return the normalized document
/// to persist: weights numeric >= 0 with only known keys, character pins
/// referencing catalog engine/voice pairs, narrator null or a catalog pair.
fn validate_casting_document(body: &Value) -> ApiResult<Value> {
    let object = body.as_object().ok_or_else(|| {
        ApiError(
            StatusCode::BAD_REQUEST,
            "Casting config must be a JSON object".into(),
        )
    })?;
    let weights = match object.get("weights") {
        None | Some(Value::Null) => serde_json::Map::new(),
        Some(Value::Object(map)) => {
            for (key, value) in map {
                validate_weight(key, value)?;
            }
            map.clone()
        }
        Some(_) => {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                "Casting weights must be an object".into(),
            ))
        }
    };
    let catalog = voice_catalog()
        .map_err(|error| ApiError(StatusCode::INTERNAL_SERVER_ERROR, format!("{error:#}")))?;
    match object.get("overrides") {
        None | Some(Value::Null) | Some(Value::Object(_)) => {}
        Some(_) => {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                "Casting overrides must be an object".into(),
            ))
        }
    }
    let characters = match object.get("overrides").and_then(|o| o.get("characters")) {
        None | Some(Value::Null) => serde_json::Map::new(),
        Some(Value::Object(map)) => {
            for (speaker, entry) in map {
                validate_pin(&catalog, entry, speaker)?;
            }
            map.clone()
        }
        Some(_) => {
            return Err(ApiError(
                StatusCode::BAD_REQUEST,
                "Casting overrides.characters must be an object".into(),
            ))
        }
    };
    let mut overrides = serde_json::Map::new();
    if let Some(narrator) = object.get("overrides").and_then(|o| o.get("narrator")) {
        if !narrator.is_null() {
            validate_pin(&catalog, narrator, "narrator")?;
            overrides.insert("narrator".into(), narrator.clone());
        }
    }
    overrides.insert("characters".into(), json!(characters));
    let narrator = match object.get("narrator") {
        None | Some(Value::Null) => Value::Null,
        Some(narrator) => {
            validate_pin(&catalog, narrator, "narrator")?;
            let object = narrator.as_object().expect("validated as object");
            let engine = object
                .get("engine")
                .and_then(|value| value.as_str())
                .ok_or_else(|| {
                    ApiError(
                        StatusCode::BAD_REQUEST,
                        "Narrator pin must carry engine and voice".into(),
                    )
                })?;
            let voice = object
                .get("voice")
                .and_then(|value| value.as_str())
                .ok_or_else(|| {
                    ApiError(
                        StatusCode::BAD_REQUEST,
                        "Narrator pin must carry engine and voice".into(),
                    )
                })?;
            json!({"engine": engine, "voice": voice})
        }
    };
    Ok(json!({
        "weights": weights,
        "overrides": overrides,
        "narrator": narrator,
    }))
}

/// Most recent projects with a persisted cast summary (gender evidence from
/// the last direction run), newest first.
fn casting_evidence(conn: &Connection) -> Result<Vec<Value>> {
    let mut query = conn.prepare(
        "SELECT p.id,p.title,p.updated,pr.cast_summary FROM studio_projects p
         JOIN studio_production pr ON pr.project_id=p.id
         WHERE pr.cast_summary IS NOT NULL ORDER BY p.updated DESC LIMIT 10",
    )?;
    let rows = query
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, i64>(2)?,
                row.get::<_, String>(3)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut evidence = Vec::with_capacity(rows.len());
    for (project_id, title, updated_at, summary) in rows {
        let cast = serde_json::from_str::<Value>(&summary).context("Reading saved cast summary")?;
        evidence.push(json!({
            "project_id": project_id,
            "project_title": title,
            "updated_at": updated_at,
            "cast": cast,
        }));
    }
    Ok(evidence)
}

/// GET /api/studio/casting: saved config, catalog, live engines and recent
/// gender evidence for the casting console.
pub(super) async fn casting(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    // Scope the DB lock: engines_for_ui takes the same non-reentrant lock
    // internally (via cluster::engines), so it must run after the connection
    // is released.
    let (config, evidence) = {
        let conn = app.db.lock()?;
        (load_casting_config(&conn)?, casting_evidence(&conn)?)
    };
    let catalog = voice_catalog()?;
    let engines = engines_for_ui(&app)
        .iter()
        .map(|e| e.id.clone())
        .collect::<Vec<_>>();
    Ok(Json(json!({
        "config": config,
        "catalog": catalog,
        "engines": engines,
        "evidence": evidence,
    })))
}

/// PUT /api/studio/casting: validate then persist the casting document.
/// Nothing is written when validation fails.
pub(super) async fn save_casting(
    State(app): State<Arc<App>>,
    Json(body): Json<Value>,
) -> ApiResult<Json<Value>> {
    let document = validate_casting_document(&body)?;
    let conn = app.db.lock()?;
    save_casting_config(&conn, &document)?;
    Ok(Json(json!({"ok": true, "config": document})))
}

// ---- Engine ignore list (openspec cluster-platform-visibility 3.1) ----

/// Settings key holding the admin's ignored engine ids (JSON array), stored
/// like direction_default.
const ENGINE_IGNORELIST_KEY: &str = "engine_ignorelist";

/// Stored ignore list; a missing or unparsable value reads as empty so one
/// broken entry never hides every engine.
pub(crate) fn engine_ignorelist(conn: &Connection) -> Result<Vec<String>> {
    let raw: Option<String> = conn
        .query_row(
            "SELECT value FROM settings WHERE key=?1",
            [ENGINE_IGNORELIST_KEY],
            |row| row.get(0),
        )
        .optional()
        .context("Reading engine ignore list")?;
    Ok(raw
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default())
}

/// Replace the ignore list (PUT handler); the caller validates the ids.
pub(crate) fn save_engine_ignorelist(conn: &Connection, ids: &[String]) -> Result<()> {
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?1,?2) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        params![ENGINE_IGNORELIST_KEY, serde_json::to_string(ids)?],
    )
    .context("Saving engine ignore list")?;
    Ok(())
}

/// Validate a PUT /api/studio/engines/config body: an `ignorelist` array of
/// registry engine ids. Unknown ids answer 400 before anything is stored.
fn validate_ignorelist_put(body: &Value) -> ApiResult<Vec<String>> {
    let ids = body
        .as_object()
        .and_then(|object| object.get("ignorelist"))
        .and_then(Value::as_array)
        .ok_or_else(|| bad_request("Engine config must carry an ignorelist array"))?;
    let mut result = Vec::with_capacity(ids.len());
    for id in ids {
        let id = id
            .as_str()
            .ok_or_else(|| bad_request("Ignore list entries must be engine id strings"))?;
        if engine(id).is_none() {
            return Err(bad_request(format!("Unknown engine: {id}")));
        }
        if !result.iter().any(|known| known == id) {
            result.push(id.to_owned());
        }
    }
    Ok(result)
}

/// Catalog voice count for an engine id (0 when the catalog has none).
fn catalog_voice_count(catalog: &Value, id: &str) -> usize {
    catalog["voices"].as_array().map_or(0, |voices| {
        voices
            .iter()
            .filter(|voice| voice["engine"].as_str() == Some(id))
            .count()
    })
}

/// User-facing engine list: the cluster union minus the admin's ignored
/// engines (settings engine_ignorelist). Routing, dispatch and fallback
/// keep the full list; only dropdown and catalog population filter here.
pub(crate) fn engines_for_ui(app: &App) -> Vec<crate::cluster::EngineView> {
    let engines = crate::cluster::engines(app);
    let ignored = app
        .db
        .lock()
        .map(|conn| engine_ignorelist(&conn).unwrap_or_default())
        .unwrap_or_default();
    engines
        .into_iter()
        .filter(|engine| !ignored.contains(&engine.id))
        .collect()
}

/// GET /api/studio/engines/config: every union engine with its ignored flag
/// and catalog voice count, plus the stored ignore list and the stored
/// per-engine tuning map (openspec engine-tuning-ui 1.1).
pub(super) async fn engines_config(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    // cluster::engines() takes the db lock internally; release it before
    // reading the settings rows.
    let engines = crate::cluster::engines(&app);
    let catalog = voice_catalog()?;
    let (ignorelist, tuning) = {
        let conn = app.db.lock()?;
        (
            engine_ignorelist(&conn)?,
            crate::cluster::engine_tuning(&conn)?,
        )
    };
    let rows = engines
        .iter()
        .map(|engine| {
            json!({
                "id": engine.id,
                "name": engine.name,
                "ignored": ignorelist.iter().any(|id| id == &engine.id),
                "voices": catalog_voice_count(&catalog, &engine.id),
            })
        })
        .collect::<Vec<_>>();
    Ok(Json(
        json!({"engines": rows, "ignorelist": ignorelist, "tuning": tuning}),
    ))
}

/// Validate the `tuning` object of a PUT /api/studio/engines/config body:
/// engine id -> {key: value}. Unknown engines, unknown keys for the engine
/// (per the cluster::tuning_spec capabilities map) and type-mismatched values
/// answer 400 before anything is stored. Returns the validated per-engine
/// updates; an empty engine object clears that engine's stored entry.
fn validate_tuning_put(tuning: &Value) -> ApiResult<serde_json::Map<String, Value>> {
    let object = tuning
        .as_object()
        .ok_or_else(|| bad_request("Tuning must be an object of engine ids to key values"))?;
    let mut updates = serde_json::Map::new();
    for (id, values) in object {
        if crate::model::engine(id).is_none() {
            return Err(bad_request(format!("Unknown engine: {id}")));
        }
        let values = values.as_object().ok_or_else(|| {
            bad_request(format!("Tuning for {id} must be an object of key values"))
        })?;
        let spec = crate::cluster::tuning_spec(id);
        let mut validated = serde_json::Map::new();
        for (key, value) in values {
            let Some(entry) = spec.iter().find(|entry| entry.key == key) else {
                return Err(bad_request(format!("Unknown tuning key for {id}: {key}")));
            };
            let valid = match entry.kind {
                "bool" => value.is_boolean(),
                "number" => {
                    value.as_f64().is_some_and(f64::is_finite)
                        && (key != "part_pause_ms" || value.as_f64().is_some_and(|ms| ms >= 0.0))
                }
                _ => false,
            };
            if !valid {
                return Err(bad_request(format!(
                    "Invalid value for tuning key {id}.{key}"
                )));
            }
            validated.insert(key.clone(), value.clone());
        }
        updates.insert(id.clone(), Value::Object(validated));
    }
    Ok(updates)
}

/// Merge validated per-engine tuning updates into the stored map; an empty
/// engine object removes that engine's entry (back to env-derived defaults).
fn apply_tuning_updates(
    stored: &mut serde_json::Map<String, Value>,
    updates: serde_json::Map<String, Value>,
) {
    for (id, values) in updates {
        if values.as_object().is_some_and(|object| !object.is_empty()) {
            stored.insert(id, values);
        } else {
            stored.remove(&id);
        }
    }
}

/// PUT /api/studio/engines/config: replace the ignore list and/or merge
/// per-engine tuning updates; unknown engine ids, tuning keys or value types
/// answer 400 and leave the stored config untouched.
pub(super) async fn save_engines_config(
    State(app): State<Arc<App>>,
    Json(body): Json<Value>,
) -> ApiResult<Json<Value>> {
    let object = body
        .as_object()
        .ok_or_else(|| bad_request("Engine config must be a JSON object"))?;
    if !object.contains_key("ignorelist") && !object.contains_key("tuning") {
        return Err(bad_request(
            "Engine config must carry an ignorelist array or a tuning object",
        ));
    }
    // Validate everything before writing anything: a rejected field leaves
    // the whole stored config untouched.
    let ids = if object.contains_key("ignorelist") {
        Some(validate_ignorelist_put(&body)?)
    } else {
        None
    };
    let updates = match object.get("tuning") {
        Some(tuning) => Some(validate_tuning_put(tuning)?),
        None => None,
    };
    let conn = app.db.lock()?;
    let mut response = json!({"ok": true});
    match ids {
        Some(ids) => {
            save_engine_ignorelist(&conn, &ids)?;
            response["ignorelist"] = json!(ids);
        }
        None => response["ignorelist"] = json!(engine_ignorelist(&conn)?),
    }
    match updates {
        Some(updates) => {
            let mut stored = crate::cluster::engine_tuning(&conn)?;
            apply_tuning_updates(&mut stored, updates);
            crate::cluster::save_engine_tuning(&conn, &stored)?;
            response["tuning"] = json!(stored);
        }
        None => response["tuning"] = json!(crate::cluster::engine_tuning(&conn)?),
    }
    Ok(Json(response))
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
    let mut input_value = serde_json::to_value(&input).context("Encoding book input")?;
    {
        // Previews see the same saved casting config a real run would use.
        let conn = app.db.lock()?;
        let config = load_casting_config(&conn)?;
        let overrides = load_overrides(&conn, &id)?;
        apply_casting(&mut input_value, config.as_ref(), &overrides);
        let cast = load_cast(&conn, &id)?;
        apply_cast_rows(&mut input_value, &cast);
    }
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
        conn.execute("INSERT INTO studio_production(project_id,analysis_state) VALUES(?1,'analyzing') ON CONFLICT(project_id) DO UPDATE SET analysis_state='analyzing',analysis_error=NULL,cast_warnings=NULL,cast_summary=NULL", [&id]).context("Starting analysis")?;
    }
    let mut input_value = serde_json::to_value(&input).context("Encoding book input")?;
    {
        let conn = app.db.lock()?;
        let config = load_casting_config(&conn)?;
        let overrides = load_overrides(&conn, &id)?;
        apply_casting(&mut input_value, config.as_ref(), &overrides);
        let cast = load_cast(&conn, &id)?;
        apply_cast_rows(&mut input_value, &cast);
    }
    let spec = RunSpec {
        provider: provider.clone(),
        model: model.clone(),
    };
    tokio::spawn(async move {
        let result = async {
            let plan_value = run_provider(&app, &input_value, &spec).await?;
            let cast_summary = cast_summary_json(&plan_value);
            let plan: Plan =
                serde_json::from_value(plan_value).context("Parsing direction plan")?;
            save_plan(&app, &id, &input, plan, cast_summary)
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

/// Compact per-speaker gender evidence from a direction plan's `cast` output,
/// persisted alongside cast_warnings for the casting console's evidence list.
/// Accepts both the Python key names (gender_method/gender_confidence/
/// gender_conflict) and the short UI names.
fn cast_summary_json(plan: &Value) -> Option<Value> {
    let cast = plan.get("cast")?.as_array()?;
    if cast.is_empty() {
        return None;
    }
    let pick = |entry: &Value, short: &str, python: &str| -> Value {
        entry
            .get(short)
            .filter(|value| !value.is_null())
            .or_else(|| entry.get(python))
            .cloned()
            .unwrap_or(Value::Null)
    };
    let summary: Vec<Value> = cast
        .iter()
        .map(|entry| {
            json!({
                "name": entry["name"],
                "engine": entry["engine"],
                "voice": entry["voice"],
                "gender": entry["gender"],
                "method": pick(entry, "method", "gender_method"),
                "confidence": pick(entry, "confidence", "gender_confidence"),
                "conflict": pick(entry, "conflict", "gender_conflict"),
            })
        })
        .collect();
    Some(json!(summary))
}

// ---- Speaker review queue (low-confidence attribution review) ----

/// A stored speaker correction from `studio_review`: the plan clips whose
/// (chapter_id, source_id) match take the corrected speaker. Keyed by
/// (chapter_id, source_id) — save_plan regenerates segment ids on every
/// re-run, so the segment id must never be used as a key.
#[derive(Clone, Debug, PartialEq)]
struct ReviewCorrection {
    chapter_id: String,
    source_id: String,
    speaker: String,
}

/// One pending review-queue entry computed from a plan clip below threshold.
#[derive(Clone, Debug, PartialEq)]
struct ReviewQueueEntry {
    chapter_id: String,
    source_id: String,
    suggested_speaker: String,
    confidence: f64,
    method: String,
    excerpt: String,
}

/// Stored corrections for a project: rows with status='corrected' and a
/// corrected speaker.
fn load_review_corrections(conn: &Connection, project: &str) -> Result<Vec<ReviewCorrection>> {
    let mut query = conn.prepare(
        "SELECT chapter_id,source_id,corrected_speaker FROM studio_review
         WHERE project_id=?1 AND status='corrected' AND corrected_speaker IS NOT NULL",
    )?;
    let rows = query
        .query_map([project], |row| {
            Ok(ReviewCorrection {
                chapter_id: row.get(0)?,
                source_id: row.get(1)?,
                speaker: row.get(2)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(rows)
}

/// Apply stored review corrections to the plan before any segment is written:
/// every clip whose (chapter_id, source_id) was corrected takes the corrected
/// speaker with full confidence and a "review-corrected" method, so the
/// corrected speaker reaches studio_segments. Returns the corrected clip count.
fn apply_review_corrections(plan: &mut Plan, corrections: &[ReviewCorrection]) -> usize {
    let mut corrected = 0;
    for chapter in &mut plan.chapters {
        for clip in &mut chapter.clips {
            let Some(correction) = corrections.iter().find(|correction| {
                correction.chapter_id == chapter.id && correction.source_id == clip.source_id
            }) else {
                continue;
            };
            clip.speaker = correction.speaker.clone();
            clip.method = "review-corrected".into();
            clip.confidence = 1.0;
            corrected += 1;
        }
    }
    corrected
}

/// First ~160 characters of a text, for review-queue excerpts.
fn clip_excerpt(text: &str) -> String {
    text.chars().take(160).collect()
}

/// Queue entries for a plan: one per (chapter_id, source_id) whose spoken
/// clips (method != "narration") fall below the review threshold. The first
/// low-confidence clip of a source group provides the speaker, confidence and
/// method; the excerpt joins the group's texts.
fn review_queue_entries(plan: &Plan, threshold: f64) -> Vec<ReviewQueueEntry> {
    let mut entries = Vec::<ReviewQueueEntry>::new();
    for chapter in &plan.chapters {
        // Same-source pieces are contiguous; join their texts for the excerpt.
        let mut texts = HashMap::<&str, String>::new();
        for clip in &chapter.clips {
            texts
                .entry(clip.source_id.as_str())
                .and_modify(|text| {
                    text.push(' ');
                    text.push_str(&clip.text);
                })
                .or_insert_with(|| clip.text.clone());
        }
        let mut queued = HashSet::<&str>::new();
        for clip in &chapter.clips {
            if clip.method == "narration"
                || clip.method == TAG_METHOD
                || clip.confidence >= threshold
            {
                continue;
            }
            if !queued.insert(clip.source_id.as_str()) {
                continue;
            }
            let joined = texts
                .get(clip.source_id.as_str())
                .map(String::as_str)
                .unwrap_or_default();
            entries.push(ReviewQueueEntry {
                chapter_id: chapter.id.clone(),
                source_id: clip.source_id.clone(),
                suggested_speaker: clip.speaker.clone(),
                confidence: clip.confidence,
                method: clip.method.clone(),
                excerpt: clip_excerpt(joined),
            });
        }
    }
    entries
}

/// Rebuild the project's review queue inside save_plan's transaction. Pending
/// rows are replaced from the plan's low-confidence clips; confirmed and
/// corrected rows are never deleted or downgraded — when the new plan still
/// queues their clip, only their confidence, method and excerpt are refreshed.
fn rebuild_review_queue(
    conn: &Connection,
    project: &str,
    plan: &Plan,
    threshold: f64,
) -> Result<()> {
    conn.execute(
        "DELETE FROM studio_review WHERE project_id=?1 AND status='pending'",
        [project],
    )?;
    for entry in review_queue_entries(plan, threshold) {
        let refreshed = conn.execute(
            "UPDATE studio_review SET confidence=?4,method=?5,excerpt=?6,updated_at=?7
             WHERE project_id=?1 AND chapter_id=?2 AND source_id=?3
             AND status IN ('confirmed','corrected')",
            params![
                project,
                entry.chapter_id,
                entry.source_id,
                entry.confidence,
                entry.method,
                entry.excerpt,
                now()
            ],
        )?;
        if refreshed == 0 {
            conn.execute(
                "INSERT INTO studio_review(project_id,chapter_id,source_id,suggested_speaker,corrected_speaker,confidence,method,status,updated_at,excerpt)
                 VALUES(?1,?2,?3,?4,NULL,?5,?6,'pending',?7,?8)",
                params![
                    project,
                    entry.chapter_id,
                    entry.source_id,
                    entry.suggested_speaker,
                    entry.confidence,
                    entry.method,
                    now(),
                    entry.excerpt
                ],
            )?;
        }
    }
    Ok(())
}

/// GET /review payload: every review row of the project with an excerpt from
/// the current segment matching (chapter_id, source_id) when one still exists,
/// else the excerpt stored at rebuild time.
fn review_items(conn: &Connection, project: &str, threshold: f64) -> ApiResult<Value> {
    let exists: bool = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM studio_projects WHERE id=?1)",
            [project],
            |row| row.get(0),
        )
        .context("Checking project")?;
    if !exists {
        return Err(missing());
    }
    let mut query = conn
        .prepare(
            "SELECT r.chapter_id,r.source_id,r.suggested_speaker,r.corrected_speaker,r.confidence,
                r.method,r.status,r.excerpt,
         (SELECT s.text FROM studio_segments s WHERE s.chapter_id=r.chapter_id AND s.id=r.source_id)
         FROM studio_review r WHERE r.project_id=?1
         ORDER BY r.updated_at DESC,r.chapter_id,r.source_id",
        )
        .context("Reading review queue")?;
    let items = query
        .query_map([project], |row| {
            let current: Option<String> = row.get(8)?;
            let stored: String = row.get(7)?;
            Ok(json!({
                "chapter_id": row.get::<_, String>(0)?,
                "source_id": row.get::<_, String>(1)?,
                "suggested_speaker": row.get::<_, String>(2)?,
                "corrected_speaker": row.get::<_, Option<String>>(3)?,
                "confidence": row.get::<_, f64>(4)?,
                "method": row.get::<_, String>(5)?,
                "status": row.get::<_, String>(6)?,
                "excerpt": clip_excerpt(current.as_deref().unwrap_or(&stored)),
            }))
        })
        .context("Reading review queue")?
        .collect::<rusqlite::Result<Vec<_>>>()
        .context("Reading review queue")?;
    Ok(json!({"items": items, "threshold": threshold}))
}

/// Confirm a review row: accept the suggested speaker. 404 when no row.
fn confirm_review_row(
    conn: &Connection,
    project: &str,
    chapter_id: &str,
    source_id: &str,
) -> ApiResult<()> {
    let changed = conn
        .execute(
            "UPDATE studio_review SET status='confirmed',updated_at=?4
             WHERE project_id=?1 AND chapter_id=?2 AND source_id=?3",
            params![project, chapter_id, source_id, now()],
        )
        .context("Confirming review item")?;
    if changed == 0 {
        return Err(missing());
    }
    Ok(())
}

/// Correct a review row: store the admin's speaker (validated non-empty, at
/// most 100 characters). 400 on a bad speaker, 404 when no row.
fn correct_review_row(
    conn: &Connection,
    project: &str,
    chapter_id: &str,
    source_id: &str,
    speaker: &str,
) -> ApiResult<()> {
    let speaker = speaker.trim();
    if speaker.is_empty() || speaker.chars().count() > 100 {
        return Err(bad_request(
            "Enter a non-empty speaker of at most 100 characters",
        ));
    }
    let changed = conn
        .execute(
            "UPDATE studio_review SET status='corrected',corrected_speaker=?4,updated_at=?5
             WHERE project_id=?1 AND chapter_id=?2 AND source_id=?3",
            params![project, chapter_id, source_id, speaker, now()],
        )
        .context("Saving review correction")?;
    if changed == 0 {
        return Err(missing());
    }
    Ok(())
}

/// Method value carried by non-spoken tag spans in a direction plan; a tag
/// span never becomes a segment row — its text rides on the adjacent spoken
/// piece's row instead.
const TAG_METHOD: &str = "tag";

/// Segment rows a chapter's plan clips produce: spoken pieces only, in plan
/// order, each carrying the tag texts (space-joined, plan order) of the tag
/// spans that attach to it — a tag span joins the next spoken piece of its
/// own source clip, else the previous one.
fn spoken_rows(clips: &[DirectedClip]) -> Vec<(&DirectedClip, Option<String>)> {
    let mut tags: Vec<Vec<String>> = vec![Vec::new(); clips.len()];
    for (index, clip) in clips.iter().enumerate() {
        if clip.method != TAG_METHOD {
            continue;
        }
        let same_clip = |candidate: &DirectedClip| {
            candidate.source_id == clip.source_id && candidate.method != TAG_METHOD
        };
        let target = clips[index + 1..]
            .iter()
            .enumerate()
            .find(|(_, candidate)| same_clip(candidate))
            .map(|(offset, _)| index + 1 + offset)
            .or_else(|| {
                clips[..index]
                    .iter()
                    .enumerate()
                    .rev()
                    .find(|(_, candidate)| same_clip(candidate))
                    .map(|(offset, _)| offset)
            });
        if let Some(target) = target {
            tags[target].push(clip.text.clone());
        }
    }
    clips
        .iter()
        .zip(tags)
        .filter(|(clip, _)| clip.method != TAG_METHOD)
        .map(|(clip, texts)| {
            let joined = if texts.is_empty() {
                None
            } else {
                Some(texts.join(" "))
            };
            (clip, joined)
        })
        .collect()
}

fn save_plan(
    app: &App,
    id: &str,
    input: &SourceBook,
    mut plan: Plan,
    cast_summary: Option<Value>,
) -> Result<()> {
    if input.chapters.len() != plan.chapters.len() {
        bail!("Direction changed chapter count");
    }
    // Original clip text per plan clip source id: the first written row of
    // each source clip carries it so a re-run reads the original, not the
    // split pieces.
    let originals: HashMap<&str, &str> = input
        .chapters
        .iter()
        .flat_map(|chapter| {
            chapter
                .clips
                .iter()
                .map(|clip| (clip.id.as_str(), clip.text.as_str()))
        })
        .collect();
    // Plan fallback selection is routing: registry-backed engines only
    // (unregistered union entries and ignored ids never steer plans).
    let available = crate::cluster::registered_engines(app);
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
                    emotion_mix: None,
                    emotion_strength: None,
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
    // Review queue: stored corrections steer the plan before any segment is
    // written (corrected speakers replace the plan's attribution), then the
    // queue is rebuilt from the corrected plan. Confirmed and corrected rows
    // survive re-runs; only pending rows are rebuilt.
    let corrections = load_review_corrections(&tx, id)?;
    apply_review_corrections(&mut plan, &corrections);
    rebuild_review_queue(&tx, id, &plan, app.cfg.attribution_review_threshold)?;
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
        let rows = spoken_rows(&chapter.clips);
        if old_rows.len() != rows.len() {
            changed = true;
        }
        tx.execute(
            "DELETE FROM studio_segments WHERE chapter_id=?1",
            [&chapter.id],
        )?;
        let mut last_source: Option<&str> = None;
        for (ordinal, (clip, tag_text)) in rows.iter().enumerate() {
            let new_id = uid();
            // The first written row of each source clip carries the clip's
            // original text so a re-run reads it whole.
            let source_text = if last_source != Some(clip.source_id.as_str()) {
                originals.get(clip.source_id.as_str()).copied()
            } else {
                None
            };
            last_source = Some(clip.source_id.as_str());
            tx.execute("INSERT INTO studio_segments(id,chapter_id,ordinal,text,speaker,engine,voice,style,speed,emotion,direction_method,ambient,effect,offset_ms,tag_text,source_text)
            VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16)",
            params![new_id,chapter.id,ordinal as i64,clip.text,clip.speaker,clip.prefs.engine,clip.prefs.voice,clip.prefs.style,clip.prefs.speed,
                clip.emotion,clip.method,clip.ambient,clip.effect,clip.offset_ms,tag_text,source_text])?;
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
    let summary = cast_summary
        .map(|cast| serde_json::to_string(&cast))
        .transpose()?;
    tx.execute("UPDATE studio_production SET analysis_state='ready',analysis_error=NULL,analyzer=?2,dialogue_groups=?3,model_groups=?4,enabled=1,cast_warnings=?5,cast_summary=?6 WHERE project_id=?1",params![id,plan.analyzer,plan.dialogue_groups,plan.model_groups,warnings,summary])?;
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

#[derive(Deserialize)]
pub(super) struct ReviewCorrectRequest {
    speaker: String,
}

/// GET /api/studio/projects/{id}/review: the project's speaker review queue.
pub(super) async fn review(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    Ok(Json(review_items(
        &conn,
        &id,
        app.cfg.attribution_review_threshold,
    )?))
}

/// POST /api/studio/projects/{id}/review/{chapter_id}/{source_id}/confirm:
/// accept the suggested speaker for that clip.
pub(super) async fn confirm_review(
    State(app): State<Arc<App>>,
    Path((id, chapter_id, source_id)): Path<(String, String, String)>,
) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    confirm_review_row(&conn, &id, &chapter_id, &source_id)?;
    Ok(Json(json!({"ok": true})))
}

/// POST /api/studio/projects/{id}/review/{chapter_id}/{source_id}/correct:
/// store a corrected speaker; it replaces the plan's attribution on the next
/// direction run.
pub(super) async fn correct_review(
    State(app): State<Arc<App>>,
    Path((id, chapter_id, source_id)): Path<(String, String, String)>,
    Json(request): Json<ReviewCorrectRequest>,
) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    correct_review_row(&conn, &id, &chapter_id, &source_id, &request.speaker)?;
    Ok(Json(json!({"ok": true})))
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
        emotion_mix: None,
        emotion_strength: None,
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
            emotion_mix: None,
            emotion_strength: None,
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
        let mut value = json!({"chapters": []});
        assert!(apply_casting(&mut value, None, &rows));
        assert_eq!(
            value["casting"]["overrides"]["characters"]["Філіп"]["engine"],
            json!("holos-cuda")
        );
        assert_eq!(
            value["casting"]["overrides"]["characters"]["Філіп"]["voice"],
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

    #[test]
    fn casting_validation_rejects_bad_weights() {
        // Unknown weight key.
        let error = validate_casting_document(&json!({"weights": {"mystery": 2.0}})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Non-numeric weight.
        let error = validate_casting_document(&json!({"weights": {"tier": "heavy"}})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Negative weight.
        let error = validate_casting_document(&json!({"weights": {"gender": -1.0}})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Weights must be an object.
        let error = validate_casting_document(&json!({"weights": [1, 2]})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
    }

    #[test]
    fn casting_validation_rejects_unknown_voice_pair() {
        let catalog = voice_catalog().unwrap();
        let voices = catalog["voices"].as_array().unwrap();
        let known = &voices[0];
        // Pin a pair the catalog does not carry.
        let body = json!({
            "overrides": {"characters": {"Олена": {
                "engine": known["engine"], "voice": "no-such-voice"
            }}}
        });
        let error = validate_casting_document(&body).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Half pins (engine without voice, voice without engine) are rejected.
        let error = validate_casting_document(&json!({
            "overrides": {"characters": {"Олена": {"engine": known["engine"]}}}
        }))
        .unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // A known pair passes and keeps the narrator key absent-optional.
        let ok = validate_casting_document(&json!({
            "overrides": {"characters": {"Олена": {
                "engine": known["engine"], "voice": known["voice"]
            }}}
        }))
        .unwrap();
        assert_eq!(
            ok["overrides"]["characters"]["Олена"]["voice"],
            known["voice"]
        );
    }

    #[test]
    fn casting_validation_rejects_bad_narrator() {
        let catalog = voice_catalog().unwrap();
        let voices = catalog["voices"].as_array().unwrap();
        let known = &voices[0];
        let body = json!({"narrator": {"engine": known["engine"], "voice": known["voice"]}});
        let ok = validate_casting_document(&body).unwrap();
        assert_eq!(ok["narrator"]["engine"], known["engine"]);
        assert_eq!(ok["narrator"]["voice"], known["voice"]);
        // Narrator with a gender-only object is not a catalog pin.
        let error =
            validate_casting_document(&json!({"narrator": {"gender": "female"}})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Null narrator means "no pin" and stays valid.
        assert!(validate_casting_document(&json!({"narrator": null})).is_ok());
    }

    #[test]
    fn casting_config_persists_across_reload() {
        let path = std::env::temp_dir().join(format!(
            "casting-config-reload-{}-{}.sqlite",
            std::process::id(),
            Uuid::new_v4()
        ));
        let document = json!({
            "weights": {"tier": 2.0, "distinct": 3.0, "gender": 1.5},
            "overrides": {"narrator": null, "characters": {"Олена": {"engine": "liltts-gpu", "voice": "Siren"}}},
            "narrator": {"engine": "liltts-gpu", "voice": "Siren"},
        });
        let conn = Connection::open(&path).unwrap();
        crate::studio::init(&conn).unwrap();
        save_casting_config(&conn, &document).unwrap();
        // Reopen the store: the saved config must survive the reload.
        drop(conn);
        let reloaded = Connection::open(&path).unwrap();
        let stored = load_casting_config(&reloaded).unwrap().unwrap();
        assert_eq!(stored, document);
        std::fs::remove_file(&path).ok();
    }

    #[test]
    fn casting_config_injection_into_input() {
        let config = json!({
            "weights": {"tier": 2.0, "distinct": 3.0, "gender": 1.5},
            "overrides": {"narrator": null, "characters": {}},
            "narrator": null,
        });
        // Legacy: nothing stored, no project overrides -> no "casting" key.
        let mut input = json!({"chapters": []});
        assert!(!apply_casting(&mut input, None, &[]));
        assert!(input.get("casting").is_none());
        // Config stored -> injected; project pins win per speaker.
        let project_overrides = vec![OverrideRow {
            speaker: "Філіп".into(),
            engine: "holos-cuda".into(),
            voice: "male-bass-adult-ringing".into(),
            speed: 1.0,
        }];
        let mut input = json!({"chapters": []});
        assert!(apply_casting(&mut input, Some(&config), &project_overrides));
        assert_eq!(input["casting"]["weights"], config["weights"]);
        assert_eq!(
            input["casting"]["overrides"]["characters"]["Філіп"]["engine"],
            json!("holos-cuda")
        );
        // No config, only project overrides -> legacy overrides-only shape.
        let mut input = json!({"chapters": []});
        assert!(apply_casting(&mut input, None, &project_overrides));
        assert_eq!(
            input["casting"]["overrides"]["characters"]["Філіп"]["voice"],
            json!("male-bass-adult-ringing")
        );
    }

    #[test]
    fn cast_summary_extracts_gender_evidence() {
        let plan = json!({
            "chapters": [],
            "cast": [
                {"name": "Олена", "engine": "liltts-gpu", "voice": "Siren",
                 "gender": "female", "gender_method": "lexicon",
                 "gender_confidence": 0.9, "gender_conflict": false},
            ],
        });
        let summary = cast_summary_json(&plan).unwrap();
        assert_eq!(summary.as_array().unwrap().len(), 1);
        assert_eq!(summary[0]["gender"], json!("female"));
        assert_eq!(summary[0]["method"], json!("lexicon"));
        assert_eq!(summary[0]["confidence"], json!(0.9));
        assert_eq!(summary[0]["conflict"], json!(false));
        // Empty cast -> no summary to persist.
        assert!(cast_summary_json(&json!({"chapters": []})).is_none());
    }

    fn cast_row(name: &str, gender: &str) -> CastRow {
        CastRow {
            name: name.into(),
            aliases: vec![],
            gender: gender.into(),
            age: "adult".into(),
            prominence: "secondary".into(),
            description: String::new(),
            sample_quote: String::new(),
            confidence: 0.9,
            source: "mistral".into(),
        }
    }

    #[test]
    fn cast_rows_store_and_load() {
        let conn = test_db();
        let rows = vec![
            CastRow {
                aliases: vec!["Лена".into(), "Оленка".into()],
                ..cast_row("Олена", "female")
            },
            cast_row("Філіп", "male"),
        ];
        replace_cast(&conn, "p1", &rows).unwrap();
        save_cast_meta(
            &conn,
            "p1",
            &CastMeta {
                sample_hash: "abc".into(),
                provider: Some("mistral".into()),
                model: Some("mistral-5-0-flash".into()),
                extracted_at: 42,
            },
        )
        .unwrap();
        // Roundtrip keeps every field (aliases through the JSON column).
        let loaded = load_cast(&conn, "p1").unwrap();
        assert_eq!(loaded, rows);
        let meta = load_cast_meta(&conn, "p1").unwrap().unwrap();
        assert_eq!(meta.sample_hash, "abc");
        assert_eq!(meta.provider.as_deref(), Some("mistral"));
        assert_eq!(meta.model.as_deref(), Some("mistral-5-0-flash"));
        assert_eq!(meta.extracted_at, 42);
        // Per-project isolation.
        assert!(load_cast(&conn, "p2").unwrap().is_empty());
        assert!(load_cast_meta(&conn, "p2").unwrap().is_none());
        // A re-extraction replaces rows and refreshes meta.
        replace_cast(&conn, "p1", &[cast_row("Олена", "female")]).unwrap();
        save_cast_meta(
            &conn,
            "p1",
            &CastMeta {
                sample_hash: "def".into(),
                provider: Some("rules".into()),
                model: None,
                extracted_at: 43,
            },
        )
        .unwrap();
        let loaded = load_cast(&conn, "p1").unwrap();
        assert_eq!(loaded.len(), 1);
        assert_eq!(loaded[0].name, "Олена");
        let meta = load_cast_meta(&conn, "p1").unwrap().unwrap();
        assert_eq!(meta.sample_hash, "def");
        assert_eq!(meta.provider.as_deref(), Some("rules"));
        assert_eq!(meta.model, None);
    }

    #[test]
    fn cast_staleness_rules() {
        // Hash changed -> stale.
        assert!(cast_is_stale(Some("old"), Some("new")));
        // Same hash -> fresh.
        assert!(!cast_is_stale(Some("same"), Some("same")));
        // No meta -> fresh.
        assert!(!cast_is_stale(None, Some("new")));
        // Current hash unavailable (missing --hash-only support, missing
        // script, locked book) -> fresh fallback.
        assert!(!cast_is_stale(Some("old"), None));
        assert!(!cast_is_stale(None, None));
    }

    #[test]
    fn cast_put_validation_rejects_bad_rows() {
        let ok = json!({"rows": [
            {"name": "Олена", "gender": "female", "age": "young", "prominence": "main"}
        ]});
        let rows = validate_cast_put(&ok).unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].name, "Олена");
        // Missing aliases default to empty; manual rows are marked.
        assert!(rows[0].aliases.is_empty());
        assert_eq!(rows[0].source, "manual");
        assert_eq!(rows[0].confidence, 1.0);
        let rejects = [
            json!({}),           // rows missing
            json!({"rows": {}}), // rows not an array
            json!({"rows": [{"gender": "female", "age": "young", "prominence": "main"}]}), // no name
            json!({"rows": [{"name": "  ", "gender": "female", "age": "young", "prominence": "main"}]}), // blank name
            json!({"rows": [{"name": "Олена", "age": "young", "prominence": "main"}]}), // gender missing
            json!({"rows": [{"name": "Олена", "gender": "robot", "age": "young", "prominence": "main"}]}),
            json!({"rows": [{"name": "Олена", "gender": "female", "age": "ancient", "prominence": "main"}]}),
            json!({"rows": [{"name": "Олена", "gender": "female", "age": "young", "prominence": "lead"}]}),
            json!({"rows": [{"name": "Олена", "gender": "female", "age": "young", "prominence": "main", "aliases": "Лена"}]}),
            json!({"rows": [{"name": "Олена", "gender": "female", "age": "young", "prominence": "main", "aliases": [3]}]}),
            json!({"rows": [{"name": "Олена", "gender": "female", "age": "young", "prominence": "main", "description": 5}]}),
            // Duplicate names would violate the (project_id, name) key.
            json!({"rows": [
                {"name": "Олена", "gender": "female", "age": "young", "prominence": "main"},
                {"name": "Олена", "gender": "male", "age": "young", "prominence": "main"}
            ]}),
        ];
        for body in rejects {
            let error = validate_cast_put(&body).unwrap_err();
            assert_eq!(error.0, StatusCode::BAD_REQUEST);
        }
    }

    #[test]
    fn cast_put_replaces_rows_and_keeps_meta() {
        let conn = test_db();
        save_cast_meta(
            &conn,
            "p1",
            &CastMeta {
                sample_hash: "hash-1".into(),
                provider: Some("mistral".into()),
                model: Some("m".into()),
                extracted_at: 7,
            },
        )
        .unwrap();
        replace_cast(&conn, "p1", &[cast_row("Старе", "male")]).unwrap();
        let rows = validate_cast_put(&json!({"rows": [
            {"name": "Олена", "gender": "female", "age": "young", "prominence": "main",
             "aliases": ["Лена"], "description": "Головна героїня",
             "sample_quote": "Привіт!"}
        ]}))
        .unwrap();
        replace_cast(&conn, "p1", &rows).unwrap();
        let loaded = load_cast(&conn, "p1").unwrap();
        assert_eq!(loaded.len(), 1);
        assert_eq!(loaded[0].name, "Олена");
        assert_eq!(loaded[0].aliases, vec!["Лена".to_string()]);
        assert_eq!(loaded[0].description, "Головна героїня");
        assert_eq!(loaded[0].sample_quote, "Привіт!");
        assert_eq!(loaded[0].source, "manual");
        assert_eq!(loaded[0].confidence, 1.0);
        // Meta is untouched by manual edits.
        let meta = load_cast_meta(&conn, "p1").unwrap().unwrap();
        assert_eq!(meta.sample_hash, "hash-1");
        assert_eq!(meta.provider.as_deref(), Some("mistral"));
        assert_eq!(meta.extracted_at, 7);
    }

    #[test]
    fn extraction_payload_parses_rows_and_meta() {
        let payload = json!({
            "rows": [
                {"name": "Олена", "aliases": ["Лена"], "gender": "female", "age": "young",
                 "prominence": "main", "description": "Головна героїня",
                 "sample_quote": "Привіт!", "confidence": 0.92, "source": "mistral"},
            ],
            "meta": {"sample_hash": "abc", "provider": "mistral", "model": "flash"},
        });
        let (rows, meta) = parse_extraction_payload(&payload, "rules", None).unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].name, "Олена");
        assert_eq!(rows[0].confidence, 0.92);
        assert_eq!(rows[0].source, "mistral");
        assert_eq!(meta.sample_hash, "abc");
        assert_eq!(meta.provider.as_deref(), Some("mistral"));
        assert_eq!(meta.model.as_deref(), Some("flash"));
        // Missing meta fields fall back to the request values.
        let payload = json!({"rows": [], "meta": {"sample_hash": "h"}});
        let (rows, meta) =
            parse_extraction_payload(&payload, "mistral", Some("big-model")).unwrap();
        assert!(rows.is_empty());
        assert_eq!(meta.provider.as_deref(), Some("mistral"));
        assert_eq!(meta.model.as_deref(), Some("big-model"));
        assert!(meta.extracted_at > 0);
        // Contract violations must be 502s, never a partial store.
        let bad = [
            json!({}),
            json!({"rows": []}),                   // meta missing
            json!({"meta": {"sample_hash": "h"}}), // rows missing
            json!({"rows": [], "meta": {}}),       // sample_hash missing
            json!({"rows": [{"gender": "female", "age": "young", "prominence": "main"}], "meta": {"sample_hash": "h"}}), // nameless row
            json!({"rows": [{"name": "x", "gender": "robot", "age": "young", "prominence": "main"}], "meta": {"sample_hash": "h"}}),
        ];
        for payload in bad {
            let error = parse_extraction_payload(&payload, "rules", None).unwrap_err();
            assert_eq!(error.0, StatusCode::BAD_GATEWAY);
        }
    }

    #[test]
    fn cast_injection_only_when_rows_exist() {
        // No rows -> no "cast" key at all.
        let mut input = json!({"chapters": []});
        assert!(!apply_cast_rows(&mut input, &[]));
        assert!(input.get("cast").is_none());
        let rows = vec![CastRow {
            aliases: vec!["Лена".into()],
            ..cast_row("Олена", "female")
        }];
        assert!(apply_cast_rows(&mut input, &rows));
        let cast = input["cast"].as_array().unwrap();
        assert_eq!(cast.len(), 1);
        assert_eq!(cast[0]["name"], json!("Олена"));
        assert_eq!(cast[0]["aliases"], json!(["Лена"]));
        assert_eq!(cast[0]["gender"], json!("female"));
        assert_eq!(cast[0]["age"], json!("adult"));
        assert_eq!(cast[0]["prominence"], json!("secondary"));
        // Injection coexists with the casting document (direct + compare runs
        // apply both before dispatching to Python).
        let mut both = json!({"chapters": []});
        apply_casting(&mut both, Some(&json!({"weights": {}})), &[]);
        apply_cast_rows(&mut both, &rows);
        assert!(both.get("casting").is_some());
        assert!(both.get("cast").is_some());
    }

    // ---- Review queue (attribution-cast-context 3.1 / 3.3) ----

    fn plan_clip(
        source_id: &str,
        text: &str,
        speaker: &str,
        method: &str,
        confidence: f64,
    ) -> DirectedClip {
        DirectedClip {
            source_id: source_id.into(),
            text: text.into(),
            speaker: speaker.into(),
            emotion: "neutral".into(),
            method: method.into(),
            confidence,
            ambient: "none".into(),
            effect: "none".into(),
            offset_ms: 180,
            prefs: prefs("liltts-gpu", "Siren", 1.0),
        }
    }

    fn test_plan(chapter_id: &str, clips: Vec<DirectedClip>) -> Plan {
        Plan {
            chapters: vec![DirectedChapter {
                id: chapter_id.into(),
                clips,
            }],
            analyzer: "test".into(),
            dialogue_groups: 0,
            model_groups: 0,
        }
    }

    fn review_row(conn: &Connection, project: &str, source: &str) -> Value {
        let items = review_items(conn, project, 0.5).unwrap();
        items["items"]
            .as_array()
            .unwrap()
            .iter()
            .find(|item| item["source_id"] == json!(source))
            .unwrap()
            .clone()
    }

    #[test]
    fn review_queue_only_below_threshold() {
        let conn = test_db();
        let plan = test_plan(
            "ch1",
            vec![
                plan_clip("s1", "— Вітаю!", "Олена", "anchor", 0.95),
                plan_clip("s2", "— Хто це?", "Філіп", "model-cast", 0.9),
                plan_clip("s3", "— Це я.", "Гість", "model", 0.7),
                plan_clip("s4", "— Мабуть він.", "Гість", "rules-cue", 0.4),
                plan_clip("s5", "— Хтось.", "Narrator", "unknown", 0.0),
                // Narration pieces are never queued.
                plan_clip("s6", "Проза без слів.", "Narrator", "narration", 0.0),
            ],
        );
        let entries = review_queue_entries(&plan, 0.5);
        assert_eq!(
            entries
                .iter()
                .map(|entry| entry.source_id.as_str())
                .collect::<Vec<_>>(),
            vec!["s4", "s5"]
        );
        assert_eq!(entries[0].suggested_speaker, "Гість");
        assert_eq!(entries[0].method, "rules-cue");
        assert_eq!(entries[0].confidence, 0.4);
        // Entries land as pending rows with excerpts.
        rebuild_review_queue(&conn, "p1", &plan, 0.5).unwrap();
        let items = review_items(&conn, "p1", 0.5).unwrap();
        assert_eq!(items["threshold"], json!(0.5));
        let items = items["items"].as_array().unwrap();
        assert_eq!(items.len(), 2);
        let queued = |source: &str| {
            items
                .iter()
                .find(|item| item["source_id"] == json!(source))
                .unwrap()
                .clone()
        };
        let row = queued("s4");
        assert_eq!(row["status"], json!("pending"));
        assert_eq!(row["suggested_speaker"], json!("Гість"));
        assert_eq!(row["confidence"], json!(0.4));
        assert_eq!(row["method"], json!("rules-cue"));
        assert_eq!(row["corrected_speaker"], json!(null));
        assert_eq!(row["excerpt"], json!("— Мабуть він."));
        // A stricter threshold queues the "model" clip too; a looser one
        // queues only the "unknown" clip.
        let entries = review_queue_entries(&plan, 0.8);
        assert_eq!(
            entries
                .iter()
                .map(|entry| entry.source_id.as_str())
                .collect::<Vec<_>>(),
            vec!["s3", "s4", "s5"]
        );
        assert!(review_queue_entries(&plan, 0.0).is_empty());
    }

    #[test]
    fn review_excerpt_joins_source_group_and_truncates() {
        let long = "слово ".repeat(60);
        let plan = test_plan(
            "ch1",
            vec![
                plan_clip("s1", &long, "Гість", "rules-cue", 0.4),
                // Same source clip split into a second piece: the excerpt
                // joins the group's texts.
                plan_clip("s1", "Друга частина.", "Гість", "rules-cue", 0.3),
                plan_clip("s2", "Проза.", "Narrator", "narration", 0.0),
            ],
        );
        let entries = review_queue_entries(&plan, 0.5);
        assert_eq!(entries.len(), 1);
        let joined = format!("{long} Друга частина.");
        assert_eq!(entries[0].excerpt, clip_excerpt(&joined));
        assert_eq!(entries[0].excerpt.chars().count(), 160);
    }

    #[test]
    fn review_corrections_apply_to_plan_clips() {
        let mut plan = test_plan(
            "ch1",
            vec![
                plan_clip("s1", "— Привіт!", "Narrator", "rules-cue", 0.4),
                plan_clip("s2", "Проза.", "Narrator", "narration", 0.0),
            ],
        );
        let corrections = vec![ReviewCorrection {
            chapter_id: "ch1".into(),
            source_id: "s1".into(),
            speaker: "Олена".into(),
        }];
        assert_eq!(apply_review_corrections(&mut plan, &corrections), 1);
        let clip = &plan.chapters[0].clips[0];
        assert_eq!(clip.speaker, "Олена");
        assert_eq!(clip.method, "review-corrected");
        assert_eq!(clip.confidence, 1.0);
        // Unmatched clips keep the plan's attribution.
        let clip = &plan.chapters[0].clips[1];
        assert_eq!(clip.speaker, "Narrator");
        assert_eq!(clip.method, "narration");
        assert_eq!(clip.confidence, 0.0);
        // Corrections for another chapter or source do not apply.
        let mut plan = test_plan(
            "ch2",
            vec![plan_clip("s9", "Текст", "Narrator", "model", 0.7)],
        );
        assert_eq!(apply_review_corrections(&mut plan, &corrections), 0);
        assert_eq!(plan.chapters[0].clips[0].speaker, "Narrator");
    }

    #[test]
    fn review_confirmed_and_corrected_rows_survive_rerun() {
        let conn = test_db();
        let first = test_plan(
            "ch1",
            vec![
                plan_clip("s1", "— Хто це?", "Гість", "rules-cue", 0.4),
                plan_clip("s2", "— Це я.", "Невідомий", "unknown", 0.0),
                plan_clip("s3", "— І я.", "Хтось", "rules-cue", 0.4),
            ],
        );
        rebuild_review_queue(&conn, "p1", &first, 0.5).unwrap();
        confirm_review_row(&conn, "p1", "ch1", "s2").unwrap();
        correct_review_row(&conn, "p1", "ch1", "s1", "Олена").unwrap();
        // Re-run with a new plan: different speakers and confidences.
        let second = test_plan(
            "ch1",
            vec![
                plan_clip("s1", "— Хто це?", "Інший", "rules-cue", 0.3),
                plan_clip("s2", "— Це я.", "Хтось", "model-cast", 0.9),
                plan_clip("s3", "— І я.", "Хтось", "model", 0.7),
            ],
        );
        rebuild_review_queue(&conn, "p1", &second, 0.5).unwrap();
        // The corrected row survived with its speaker, and its confidence and
        // method were refreshed from the new plan.
        let corrected = review_row(&conn, "p1", "s1");
        assert_eq!(corrected["status"], json!("corrected"));
        assert_eq!(corrected["corrected_speaker"], json!("Олена"));
        assert_eq!(corrected["confidence"], json!(0.3));
        assert_eq!(corrected["method"], json!("rules-cue"));
        // The confirmed row survived even though the clip rose above the
        // threshold (never deleted or downgraded).
        let confirmed = review_row(&conn, "p1", "s2");
        assert_eq!(confirmed["status"], json!("confirmed"));
        assert_eq!(confirmed["confidence"], json!(0.0));
        // The pending row for s3 was dropped: its clip no longer queues.
        assert!(review_items(&conn, "p1", 0.5).unwrap()["items"]
            .as_array()
            .unwrap()
            .iter()
            .all(|item| item["source_id"] != json!("s3")));
    }

    #[test]
    fn review_confirm_and_correct_paths() {
        let conn = test_db();
        let plan = test_plan(
            "ch1",
            vec![plan_clip("s1", "— Хто це?", "Гість", "rules-cue", 0.4)],
        );
        rebuild_review_queue(&conn, "p1", &plan, 0.5).unwrap();
        // Unknown rows answer 404 (missing row, other project, other chapter).
        assert_eq!(
            confirm_review_row(&conn, "p1", "ch1", "nope")
                .unwrap_err()
                .0,
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            confirm_review_row(&conn, "p2", "ch1", "s1").unwrap_err().0,
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            correct_review_row(&conn, "p1", "ch1", "nope", "Хтось")
                .unwrap_err()
                .0,
            StatusCode::NOT_FOUND
        );
        // Invalid speakers answer 400 and leave the row untouched.
        assert_eq!(
            correct_review_row(&conn, "p1", "ch1", "s1", "   ")
                .unwrap_err()
                .0,
            StatusCode::BAD_REQUEST
        );
        assert_eq!(
            correct_review_row(&conn, "p1", "ch1", "s1", &"а".repeat(101))
                .unwrap_err()
                .0,
            StatusCode::BAD_REQUEST
        );
        assert_eq!(review_row(&conn, "p1", "s1")["status"], json!("pending"));
        // Confirm accepts the suggestion, then correct stores a trimmed
        // speaker and keeps the suggestion for the record.
        confirm_review_row(&conn, "p1", "ch1", "s1").unwrap();
        assert_eq!(review_row(&conn, "p1", "s1")["status"], json!("confirmed"));
        correct_review_row(&conn, "p1", "ch1", "s1", "  Олена  ").unwrap();
        let row = review_row(&conn, "p1", "s1");
        assert_eq!(row["status"], json!("corrected"));
        assert_eq!(row["corrected_speaker"], json!("Олена"));
        assert_eq!(row["suggested_speaker"], json!("Гість"));
    }

    #[test]
    fn review_excerpt_prefers_current_segment() {
        let conn = test_db();
        conn.execute(
            "INSERT INTO studio_chapters(id,project_id,ordinal,title) VALUES('ch1','p1',0,'t')",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO studio_review(project_id,chapter_id,source_id,suggested_speaker,corrected_speaker,confidence,method,status,updated_at,excerpt)
             VALUES('p1','ch1','seg9','Гість',NULL,0.4,'rules-cue','pending',1,'збережений уривок')",
            [],
        )
        .unwrap();
        // No matching current segment: the stored excerpt answers.
        assert_eq!(
            review_row(&conn, "p1", "seg9")["excerpt"],
            json!("збережений уривок")
        );
        // A current segment matching (chapter_id, source_id) wins.
        conn.execute(
            "INSERT INTO studio_segments(id,chapter_id,ordinal,text,engine,voice,style,speed)
             VALUES('seg9','ch1',0,'— Поточний текст кліпу.','liltts-gpu','Siren','neutral',1.0)",
            [],
        )
        .unwrap();
        assert_eq!(
            review_row(&conn, "p1", "seg9")["excerpt"],
            json!("— Поточний текст кліпу.")
        );
        // Unknown projects answer 404.
        assert_eq!(
            review_items(&conn, "missing", 0.5).unwrap_err().0,
            StatusCode::NOT_FOUND
        );
    }

    #[test]
    fn migration_adds_tag_metadata_columns() {
        let conn = test_db();
        let columns: Vec<String> = {
            let mut query = conn.prepare("PRAGMA table_info(studio_segments)").unwrap();
            query
                .query_map([], |row| row.get::<_, String>(1))
                .unwrap()
                .collect::<rusqlite::Result<Vec<_>>>()
                .unwrap()
        };
        assert!(columns.iter().any(|column| column == "tag_text"));
        assert!(columns.iter().any(|column| column == "source_text"));
    }

    #[test]
    fn spoken_rows_pair_tag_text_with_adjacent_spoken_piece() {
        let directed = vec![
            DirectedClip {
                source_id: "seg1".into(),
                text: "— Вітаю, друзі".into(),
                speaker: "Михайло".into(),
                emotion: "neutral".into(),
                method: TAG_METHOD.into(),
                confidence: 0.0,
                ambient: "none".into(),
                effect: "none".into(),
                offset_ms: 0,
                prefs: prefs("liltts-gpu", "Siren", 1.0),
            },
            DirectedClip {
                source_id: "seg1".into(),
                text: "— Привіт!".into(),
                speaker: "Михайло".into(),
                emotion: "neutral".into(),
                method: "rules".into(),
                confidence: 0.0,
                ambient: "none".into(),
                effect: "none".into(),
                offset_ms: 0,
                prefs: prefs("liltts-gpu", "Siren", 1.0),
            },
        ];
        let rows = spoken_rows(&directed);
        // Spoken piece carries the tag text; the tag piece itself never
        // becomes a row.
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].1.as_deref(), Some("— Вітаю, друзі"));
    }

    #[test]
    fn spoken_rows_skip_tag_pieces_as_rows() {
        let directed = vec![DirectedClip {
            source_id: "seg1".into(),
            text: "— Привіт!".into(),
            speaker: "Михайло".into(),
            emotion: "neutral".into(),
            method: TAG_METHOD.into(),
            confidence: 0.0,
            ambient: "none".into(),
            effect: "none".into(),
            offset_ms: 0,
            prefs: prefs("liltts-gpu", "Siren", 1.0),
        }];
        // Only spoken pieces survive into the rows; the tag text joins the
        // spoken piece's row (see spoken_rows pairing).
        assert!(spoken_rows(&directed).is_empty());
    }

    // ---- Engine ignore list (cluster-platform-visibility 3.1) ----

    fn temp_dir(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "studio-{name}-{}-{}",
            std::process::id(),
            Uuid::new_v4()
        ));
        std::fs::create_dir_all(&dir).expect("test directory");
        dir
    }

    #[test]
    fn ignorelist_put_validation_rejects_unknown_engines() {
        // Registry ids round-trip, duplicates collapse.
        let ok = validate_ignorelist_put(
            &json!({"ignorelist": ["liltts-gpu", "piper-lada", "liltts-gpu"]}),
        )
        .unwrap();
        assert_eq!(ok, vec!["liltts-gpu".to_string(), "piper-lada".to_string()]);
        // Unknown ids answer 400 (nothing stored — the handler writes only
        // after this passes).
        let error = validate_ignorelist_put(&json!({"ignorelist": ["future-engine"]})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Non-string entries and a missing/shapeless ignorelist are 400s too.
        let error = validate_ignorelist_put(&json!({"ignorelist": [7]})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        let error = validate_ignorelist_put(&json!({})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        let error = validate_ignorelist_put(&json!({"ignorelist": "liltts-gpu"})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
    }

    #[test]
    fn ignorelist_persists_across_reload() {
        let path = temp_dir("ignorelist").join("tts.sqlite3");
        // The settings table lives in Db::open's migration batch; create it
        // directly so the test exercises the raw storage path.
        let conn = Connection::open(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);",
        )
        .unwrap();
        assert!(engine_ignorelist(&conn).unwrap().is_empty());
        save_engine_ignorelist(&conn, &["liltts-cpu".to_string(), "piper-lada".to_string()])
            .unwrap();
        drop(conn);
        let reloaded = Connection::open(&path).unwrap();
        assert_eq!(
            engine_ignorelist(&reloaded).unwrap(),
            vec!["liltts-cpu".to_string(), "piper-lada".to_string()]
        );
        // A corrupted settings value reads as empty, never hides everything.
        reloaded
            .execute(
                "UPDATE settings SET value='not-json' WHERE key='engine_ignorelist'",
                [],
            )
            .unwrap();
        assert!(engine_ignorelist(&reloaded).unwrap().is_empty());
        std::fs::remove_file(&path).ok();
    }

    // ---- Engine tuning (openspec engine-tuning-ui 1.1) ----

    #[test]
    fn tuning_put_validation_rejects_unknown_engines_keys_and_types() {
        // Known engine + known keys with type-checked values pass.
        let ok = validate_tuning_put(
            &json!({"liltts-gpu": {"neural_stress": false, "part_pause_ms": 250}}),
        )
        .unwrap();
        assert_eq!(
            ok["liltts-gpu"],
            json!({"neural_stress": false, "part_pause_ms": 250})
        );
        // A non-liltts engine accepts its pause key.
        assert!(validate_tuning_put(&json!({"piper-lada": {"part_pause_ms": 300}})).is_ok());
        // Unknown engine answers 400.
        let error =
            validate_tuning_put(&json!({"future-engine": {"neural_stress": true}})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Unknown key for a known engine answers 400 (piper has no stress chain).
        let error =
            validate_tuning_put(&json!({"piper-lada": {"neural_stress": true}})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        let error = validate_tuning_put(&json!({"liltts-gpu": {"bogus": true}})).unwrap_err();
        assert_eq!(error.0, StatusCode::BAD_REQUEST);
        // Type mismatches and shapeless bodies answer 400 too.
        for body in [
            json!({"liltts-gpu": {"neural_stress": 1}}),
            json!({"liltts-gpu": {"neural_stress": "off"}}),
            json!({"liltts-gpu": {"part_pause_ms": "250"}}),
            json!({"liltts-gpu": {"part_pause_ms": true}}),
            json!({"liltts-gpu": {"part_pause_ms": -5}}),
            json!({"liltts-gpu": "not-an-object"}),
            json!("not-an-object"),
        ] {
            let error = validate_tuning_put(&body).unwrap_err();
            assert_eq!(
                error.0,
                StatusCode::BAD_REQUEST,
                "body {body} must be rejected"
            );
        }
    }

    #[test]
    fn tuning_updates_merge_and_clear_per_engine() {
        let mut stored = serde_json::Map::new();
        stored.insert("liltts-gpu".to_string(), json!({"neural_stress": false}));
        stored.insert("piper-lada".to_string(), json!({"part_pause_ms": 300}));
        // A sent engine replaces its entry; unsent engines are untouched.
        let updates = validate_tuning_put(&json!({"liltts-gpu": {"verbalizer": true}})).unwrap();
        apply_tuning_updates(&mut stored, updates);
        assert_eq!(stored["liltts-gpu"], json!({"verbalizer": true}));
        assert_eq!(stored["piper-lada"], json!({"part_pause_ms": 300}));
        // An empty engine object clears the entry (env-derived defaults return).
        let updates = validate_tuning_put(&json!({"liltts-gpu": {}})).unwrap();
        apply_tuning_updates(&mut stored, updates);
        assert!(!stored.contains_key("liltts-gpu"));
        assert!(stored.contains_key("piper-lada"));
    }

    #[test]
    fn tuning_persists_across_reload_and_junk_reads_empty() {
        let path = temp_dir("tuning").join("tts.sqlite3");
        // The settings table lives in Db::open's migration batch; create it
        // directly so the test exercises the raw storage path.
        let conn = Connection::open(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);",
        )
        .unwrap();
        assert!(crate::cluster::engine_tuning(&conn).unwrap().is_empty());
        let mut stored = serde_json::Map::new();
        stored.insert(
            "liltts-cpu".to_string(),
            json!({"dictionary_stress": false, "part_pause_ms": 100}),
        );
        crate::cluster::save_engine_tuning(&conn, &stored).unwrap();
        drop(conn);
        let reloaded = Connection::open(&path).unwrap();
        assert_eq!(
            crate::cluster::engine_tuning(&reloaded).unwrap()["liltts-cpu"],
            json!({"dictionary_stress": false, "part_pause_ms": 100})
        );
        // A corrupted settings value reads as empty.
        reloaded
            .execute(
                "UPDATE settings SET value='not-json' WHERE key='engine_tuning'",
                [],
            )
            .unwrap();
        assert!(crate::cluster::engine_tuning(&reloaded).unwrap().is_empty());
        std::fs::remove_file(&path).ok();
    }

    #[test]
    fn engines_for_ui_filters_ignored_engines() {
        let dir = temp_dir("filter");
        let app = crate::cluster::test_app(&dir, true);
        // The union itself keeps ignored engines (routing stays complete).
        assert!(crate::cluster::engines(&app)
            .iter()
            .any(|engine| engine.id == "liltts-cpu"));
        save_engine_ignorelist(&app.db.lock().unwrap(), &["liltts-cpu".to_string()]).unwrap();
        let ui = engines_for_ui(&app);
        assert!(!ui.iter().any(|engine| engine.id == "liltts-cpu"));
        assert!(ui.iter().any(|engine| engine.id == "liltts-gpu"));
        // Unregistered union entries are never ignore-listable but stay listed.
        assert!(ui.iter().all(|engine| engine.id != "future-engine"));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn catalog_voice_counts_union_engines() {
        let catalog = voice_catalog().unwrap();
        assert!(catalog_voice_count(&catalog, "liltts-gpu") >= 2);
        assert_eq!(catalog_voice_count(&Value::Null, "liltts-gpu"), 0);
        assert_eq!(catalog_voice_count(&catalog, "engine-not-in-catalog"), 0);
    }
}
