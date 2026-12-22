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
    let mut value = conn.query_row("SELECT analysis_state,analysis_error,analyzer,dialogue_groups,model_groups FROM studio_production WHERE project_id=?1", [id], |r|
        Ok(json!({"analysis_state":r.get::<_,String>(0)?,"error":r.get::<_,Option<String>>(1)?,"analyzer":r.get::<_,Option<String>>(2)?,
            "dialogue_groups":r.get::<_,i64>(3)?,"model_groups":r.get::<_,i64>(4)?}))).optional()?
        .unwrap_or_else(||json!({"analysis_state":"draft"}));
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

pub(super) async fn direct(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
) -> ApiResult<Json<Value>> {
    crate::cluster::book_target(&app, "direction")
        .context("Connect a book-direction worker to analyze a book")?;
    let available_engines = crate::cluster::engines(&app);
    let supertonic = available_engines
        .iter()
        .any(|e| e.id == "supertonic-rknn-v3");
    let npu = available_engines.iter().any(|e| e.id.contains("-rknn-"));
    let input = {
        let mut conn = app.db.lock()?;
        let tx = conn.transaction().context("Preparing book analysis")?;
        mutable(&tx, &id)?;
        let already_directed: bool = tx.query_row("SELECT EXISTS(SELECT 1 FROM studio_production WHERE project_id=?1 AND analysis_state='ready')", [&id], |r|r.get(0)).context("Checking existing direction")?;
        if already_directed {
            return Err(conflict(
                "This book is directed. Edit its cast and scene cues.",
            ));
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
                if state != "draft" {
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
        tx.execute("INSERT INTO studio_production(project_id,analysis_state) VALUES(?1,'analyzing') ON CONFLICT(project_id) DO UPDATE SET analysis_state='analyzing',analysis_error=NULL", [&id]).context("Starting analysis")?;
        tx.commit().context("Starting analysis")?;
        SourceBook {
            chapters,
            npu,
            supertonic,
        }
    };
    tokio::spawn(async move {
        let result = async {
            let plan: Plan =
                serde_json::from_value(crate::remote::direct_book(&app, &json!(input)).await?)?;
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
    Ok(Json(json!({"analysis_state":"analyzing"})))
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
    for chapter in &plan.chapters {
        tx.execute(
            "DELETE FROM studio_segments WHERE chapter_id=?1 AND state='draft'",
            [&chapter.id],
        )?;
        for (ordinal, clip) in chapter.clips.iter().enumerate() {
            tx.execute("INSERT INTO studio_segments(id,chapter_id,ordinal,text,speaker,engine,voice,style,speed,emotion,direction_method,ambient,effect,offset_ms)
            VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14)",
            params![uid(),chapter.id,ordinal,clip.text,clip.speaker,clip.prefs.engine,clip.prefs.voice,clip.prefs.style,clip.prefs.speed,
                clip.emotion,clip.method,clip.ambient,clip.effect,clip.offset_ms])?;
        }
    }
    tx.execute("UPDATE studio_production SET analysis_state='ready',analysis_error=NULL,analyzer=?2,dialogue_groups=?3,model_groups=?4,enabled=1 WHERE project_id=?1",params![id,plan.analyzer,plan.dialogue_groups,plan.model_groups])?;
    invalidate(&tx, id)?;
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
