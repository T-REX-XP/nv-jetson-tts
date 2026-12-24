use crate::{
    model::{now, Prefs, SPEEDS},
    web::{ApiError, ApiResult},
    App,
};
use anyhow::{bail, Context, Result};
use axum::{
    body::{to_bytes, Body},
    extract::{Path, Query, Request, State},
    http::{header, HeaderMap, StatusCode},
    response::Response,
    routing::{get, post},
    Json, Router,
};
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{path::PathBuf, sync::Arc, time::Duration};
use tokio::{
    fs,
    io::{AsyncReadExt, AsyncSeekExt},
    process::Command,
    time::timeout,
};
use tokio_util::io::ReaderStream;
use uuid::Uuid;
mod production;
pub(crate) use production::engines_for_ui;

pub(crate) const MAX_BOOK: usize = 2_000_000;
const MAX_UPLOAD: usize = 16 * 1024 * 1024;
const SEGMENT_COLS: &str = "s.id,s.chapter_id,s.ordinal,s.text,s.speaker,s.engine,s.voice,s.style,s.speed,s.state,s.duration,s.seconds,s.error,s.job_id,s.emotion,s.direction_method,s.ambient,s.effect,s.offset_ms,s.tag_text";

pub fn init(conn: &Connection) -> Result<()> {
    conn.execute_batch("CREATE TABLE IF NOT EXISTS studio_projects (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL, created INTEGER NOT NULL,
        export_state TEXT NOT NULL DEFAULT 'draft', export_error TEXT, updated INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS studio_chapters (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES studio_projects(id),
        ordinal INTEGER NOT NULL, title TEXT NOT NULL, UNIQUE(project_id,ordinal)
    );
    CREATE TABLE IF NOT EXISTS studio_segments (
        id TEXT PRIMARY KEY, chapter_id TEXT NOT NULL REFERENCES studio_chapters(id),
        ordinal INTEGER NOT NULL, text TEXT NOT NULL, speaker TEXT NOT NULL DEFAULT 'Narrator',
        engine TEXT NOT NULL, voice TEXT NOT NULL, style TEXT NOT NULL, speed REAL NOT NULL,
        state TEXT NOT NULL DEFAULT 'draft', job_id TEXT UNIQUE, duration REAL, seconds REAL, error TEXT,
        UNIQUE(chapter_id,ordinal)
    );
    CREATE INDEX IF NOT EXISTS studio_segment_queue ON studio_segments(state);
    UPDATE studio_projects SET export_state='queued' WHERE export_state='exporting';")?;
    let has_duration = {
        let mut query = conn.prepare("PRAGMA table_info(studio_projects)")?;
        let names = query
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        names.iter().any(|name| name == "export_duration")
    };
    if !has_duration {
        conn.execute_batch("ALTER TABLE studio_projects ADD COLUMN export_duration REAL")?;
    }
    let archived_exists: bool = conn.query_row(
        "SELECT EXISTS(SELECT 1 FROM pragma_table_info('studio_projects') WHERE name='archived')",
        [],
        |r| r.get(0),
    )?;
    if !archived_exists {
        conn.execute_batch(
            "ALTER TABLE studio_projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
        )?;
    }
    production::init(conn)?;
    Ok(())
}

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route(
            "/studio",
            get(|| async {
                crate::web::page(
                    "Audiobook Studio",
                    "studio",
                    include_str!("../web/studio.html"),
                    Some("/studio.css"),
                    "/studio.js",
                )
            }),
        )
        .route(
            "/studio.css",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
                    include_str!("../web/studio.css"),
                )
            }),
        )
        .route(
            "/studio.js",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
                    include_str!("../web/studio.js"),
                )
            }),
        )
        .route("/api/studio/projects", get(library).post(create))
        .route("/api/studio/import", post(import))
        .route("/api/studio/projects/{id}", get(project))
        .route("/api/studio/projects/{id}/pipeline", get(pipeline))
        .route("/api/studio/projects/{id}/metadata", post(edit_metadata))
        .route("/api/studio/projects/{id}/archive", post(archive))
        .route("/api/studio/segments/{id}", post(edit))
        .route("/api/studio/projects/{id}/render", post(render))
        .route("/api/studio/projects/{id}/suggest", post(suggest))
        .route("/api/studio/projects/{id}/direct", post(production::direct))
        .route(
            "/api/studio/direction/providers",
            get(production::providers),
        )
        .route("/api/studio/voices", get(production::voices))
        .route(
            "/api/studio/engines/config",
            get(production::engines_config).put(production::save_engines_config),
        )
        .route(
            "/api/studio/casting",
            get(production::casting).put(production::save_casting),
        )
        .route("/api/studio/direction/fixtures", get(production::fixtures))
        .route(
            "/api/studio/projects/{id}/direction/promote",
            post(production::promote),
        )
        .route(
            "/api/studio/projects/{id}/direction/compare",
            post(production::compare),
        )
        .route(
            "/api/studio/projects/{id}/cast",
            post(production::cast)
                .get(production::get_cast)
                .put(production::put_cast),
        )
        .route(
            "/api/studio/projects/{id}/cast/extract",
            post(production::extract_cast),
        )
        .route("/api/studio/projects/{id}/review", get(production::review))
        .route(
            "/api/studio/projects/{id}/review/{chapter_id}/{source_id}/confirm",
            post(production::confirm_review),
        )
        .route(
            "/api/studio/projects/{id}/review/{chapter_id}/{source_id}/correct",
            post(production::correct_review),
        )
        .route("/api/studio/projects/{id}/sound", post(production::sound))
        .route("/api/studio/segments/{id}/cue", post(production::cue))
        .route("/api/studio/projects/{id}/cancel", post(cancel))
        .route("/api/studio/projects/{id}/export", post(export))
        .route("/api/studio/projects/{id}/audio", get(book_audio))
        .route("/api/studio/segments/{id}/audio", get(segment_audio))
}

#[derive(Deserialize)]
pub(crate) struct Book {
    pub title: String,
    #[serde(default)]
    pub author: String,
    pub chapters: Vec<ChapterInput>,
}
#[derive(Deserialize)]
pub(crate) struct ChapterInput {
    pub title: String,
    pub text: String,
}

#[derive(Serialize)]
struct Segment {
    id: String,
    chapter_id: String,
    ordinal: i64,
    text: String,
    speaker: String,
    prefs: Prefs,
    state: String,
    duration: Option<f64>,
    seconds: Option<f64>,
    error: Option<String>,
    job_id: Option<String>,
    emotion: String,
    direction_method: String,
    ambient: String,
    effect: String,
    offset_ms: i64,
    tag_text: Option<String>,
}

fn segment(row: &Row) -> rusqlite::Result<Segment> {
    Ok(Segment {
        id: row.get(0)?,
        chapter_id: row.get(1)?,
        ordinal: row.get(2)?,
        text: row.get(3)?,
        speaker: row.get(4)?,
        prefs: Prefs {
            engine: row.get(5)?,
            voice: row.get(6)?,
            style: row.get(7)?,
            speed: row.get(8)?,
            format: "wav".into(),
            emotion_mix: None,
            emotion_strength: None,
        },
        state: row.get(9)?,
        duration: row.get(10)?,
        seconds: row.get(11)?,
        error: row.get(12)?,
        job_id: row.get(13)?,
        emotion: row.get(14)?,
        direction_method: row.get(15)?,
        ambient: row.get(16)?,
        effect: row.get(17)?,
        offset_ms: row.get(18)?,
        tag_text: row.get(19)?,
    })
}

fn uid() -> String {
    Uuid::new_v4().simple().to_string()
}
fn folder(app: &App, id: &str) -> PathBuf {
    app.cfg.artifacts.join("studio").join(id)
}
fn missing() -> ApiError {
    ApiError(StatusCode::NOT_FOUND, "Studio item not found".into())
}
fn conflict(message: &str) -> ApiError {
    ApiError(StatusCode::CONFLICT, message.into())
}

// Sentence-aware import splitting (openspec: sentence-aware-clip-splitting):
// clips are packed from whole sentences so imported prose never tears a
// sentence mid-way; dialogue lines keep speech and speech tag together.

/// Hard clip cap in characters; the import caps `max_chars` by it.
const MAX_CLIP_CHARS: usize = 600;
/// A trailing fragment shorter than this many characters merges into the previous clip.
const MERGE_THRESHOLD: usize = 120;
/// Merging may push a clip past the cap by at most this many characters.
const MERGE_OVERAGE: usize = 200;
/// Lines opening with a Ukrainian dialogue dash keep speech and tag together.
const DIALOGUE_DASHES: [char; 2] = ['—', '–'];
/// Ukrainian abbreviations whose trailing dot never ends a sentence.
const ABBREVIATIONS: [&str; 13] = [
    "т", "р", "ім", "пр", "вул", "м", "о", "с", "ст", "зв", "ін", "проф", "акад",
];

/// Result of splitting imported chapter text into clips.
struct Split {
    /// Clips in the original order; every clip holds whole sentences unless `forced`.
    clips: Vec<String>,
    /// True when a sentence longer than the cap had to be force-split at word boundaries.
    forced: bool,
}

/// Split chapter text into clips at sentence boundaries.
///
/// Whole sentences are packed greedily up to `limit` characters; a sentence
/// longer than the cap is force-split at word boundaries (`Split::forced`).
/// A trailing fragment shorter than `MERGE_THRESHOLD` merges into the previous
/// clip while the combined length stays within `limit + MERGE_OVERAGE`. Clips
/// never span lines, so paragraphs and dialogue turns keep their own clips.
fn split(text: &str, limit: usize) -> Split {
    let limit = limit.max(1);
    let mut clips: Vec<String> = Vec::new();
    let mut cut: Vec<bool> = Vec::new();
    let mut forced = false;
    for line in text.lines().map(str::trim).filter(|line| !line.is_empty()) {
        let line_start = clips.len();
        if is_dialogue_line(line) && line.chars().count() <= limit {
            // Speech + speech tag on one dialogue line travel as a single clip.
            clips.push(line.to_owned());
            cut.push(false);
            continue;
        }
        let (packed, packed_cut) = pack_units(&tokenize_line(line), limit, &mut forced);
        clips.extend(packed);
        cut.extend(packed_cut);
        merge_trailing_fragment(&mut clips, &mut cut, line_start, limit);
    }
    Split { clips, forced }
}

/// A line opening with a dialogue dash («— Хто там?»).
fn is_dialogue_line(line: &str) -> bool {
    line.starts_with(DIALOGUE_DASHES)
}

/// Greedily pack whole sentence units into clips no longer than `limit`.
/// Returns the clips and, parallel to them, whether the clip ends mid-sentence
/// (true for every force-split piece except the one that ends the sentence).
fn pack_units(units: &[String], limit: usize, forced: &mut bool) -> (Vec<String>, Vec<bool>) {
    let mut clips: Vec<String> = Vec::new();
    let mut cut: Vec<bool> = Vec::new();
    for unit in units {
        if unit.chars().count() > limit {
            *forced = true;
            let pieces = force_split(unit, limit);
            let count = pieces.len();
            for (index, piece) in pieces.into_iter().enumerate() {
                clips.push(piece);
                cut.push(index + 1 < count);
            }
            continue;
        }
        let fits = clips
            .last()
            .is_some_and(|clip| clip.chars().count() + 1 + unit.chars().count() <= limit);
        if fits {
            if let Some(clip) = clips.last_mut() {
                clip.push(' ');
                clip.push_str(unit);
            }
        } else {
            clips.push(unit.clone());
            cut.push(false);
        }
    }
    (clips, cut)
}

/// Split a sentence longer than the cap at word boundaries; a single word
/// longer than the cap falls back to fixed-size character chunks.
fn force_split(sentence: &str, limit: usize) -> Vec<String> {
    let mut pieces: Vec<String> = Vec::new();
    let mut current = String::new();
    let mut count = 0;
    for word in sentence.split_whitespace() {
        let chars = word.chars().count();
        if chars > limit {
            if !current.is_empty() {
                pieces.push(std::mem::take(&mut current));
                count = 0;
            }
            for chunk in word.chars().collect::<Vec<_>>().chunks(limit) {
                pieces.push(chunk.iter().collect());
            }
            continue;
        }
        if count > 0 && count + 1 + chars > limit {
            pieces.push(std::mem::take(&mut current));
            count = 0;
        }
        if !current.is_empty() {
            current.push(' ');
            count += 1;
        }
        current.push_str(word);
        count += chars;
    }
    if !current.is_empty() {
        pieces.push(current);
    }
    pieces
}

/// Merge the line's trailing fragment into the previous clip when it is short
/// and the combined length stays within the overage allowance. A clip that
/// already ends mid-sentence (a forced-split head) is never rejoined with its
/// remainder. Returns whether the merge happened.
fn merge_trailing_fragment(
    clips: &mut Vec<String>,
    cut: &mut Vec<bool>,
    line_start: usize,
    limit: usize,
) -> bool {
    if clips.len().saturating_sub(line_start) < 2 {
        return false;
    }
    let last = clips.len() - 1;
    if cut[last - 1] || clips[last].chars().count() >= MERGE_THRESHOLD {
        return false;
    }
    let combined = clips[last - 1].chars().count() + 1 + clips[last].chars().count();
    if combined > limit + MERGE_OVERAGE {
        return false;
    }
    let Some(fragment) = clips.pop() else {
        return false;
    };
    cut.pop();
    if let Some(clip) = clips.last_mut() {
        clip.push(' ');
        clip.push_str(&fragment);
    }
    true
}

/// Tokenize one line into whole sentences on Ukrainian terminal punctuation
/// (".", "!", "?", "…" and their combinations), keeping abbreviations
/// (т., р., вул., …), single-letter initials (О., Т. Г.) and decimal numbers
/// (2.5) inside their sentence.
fn tokenize_line(line: &str) -> Vec<String> {
    let chars: Vec<char> = line.chars().collect();
    let mut sentences = Vec::new();
    let mut start = 0;
    let mut index = 0;
    while index < chars.len() {
        let end = match chars[index] {
            '.' => sentence_end_at_dot(&chars, index),
            '!' | '?' | '…' => Some(terminal_run_end(&chars, index)),
            _ => None,
        };
        if let Some(end) = end {
            let end = closing_end(&chars, end);
            push_sentence(&mut sentences, &chars[start..end]);
            start = end;
            index = end;
        } else {
            index += 1;
        }
    }
    if start < chars.len() {
        push_sentence(&mut sentences, &chars[start..]);
    }
    sentences
}

fn push_sentence(sentences: &mut Vec<String>, chars: &[char]) {
    let text: String = chars.iter().collect();
    let trimmed = text.trim();
    if !trimmed.is_empty() {
        sentences.push(trimmed.to_owned());
    }
}

/// Consume a run of terminal punctuation starting at `index`.
fn terminal_run_end(chars: &[char], mut index: usize) -> usize {
    while matches!(chars.get(index).copied(), Some('.' | '!' | '?' | '…')) {
        index += 1;
    }
    index
}

/// Extend a sentence end over closing quotes and brackets.
fn closing_end(chars: &[char], mut index: usize) -> usize {
    while matches!(
        chars.get(index).copied(),
        Some('»' | '"' | '”' | '\'' | ')' | ']' | '}')
    ) {
        index += 1;
    }
    index
}

/// Decide whether the dot at `index` ends the sentence, returning the index
/// after the terminal run when it does.
fn sentence_end_at_dot(chars: &[char], index: usize) -> Option<usize> {
    if matches!(chars.get(index + 1).copied(), Some('.' | '…')) {
        return Some(terminal_run_end(chars, index));
    }
    if is_abbreviation_dot(chars, index)
        || is_initial_dot(chars, index)
        || is_decimal_dot(chars, index)
    {
        return None;
    }
    Some(terminal_run_end(chars, index))
}

/// A dot right after a known Ukrainian abbreviation (т., р., вул., …) belongs
/// to it and never ends the sentence.
fn is_abbreviation_dot(chars: &[char], index: usize) -> bool {
    let mut start = index;
    while start > 0 && chars[start - 1].is_alphabetic() {
        start -= 1;
    }
    let word: String = chars[start..index].iter().collect();
    ABBREVIATIONS.contains(&word.to_lowercase().as_str())
}

/// A single-letter initial ("О.", "Т. Г.") keeps the sentence going while a
/// capitalized word follows it.
fn is_initial_dot(chars: &[char], index: usize) -> bool {
    let single = index > 0
        && chars[index - 1].is_alphabetic()
        && (index < 2 || !chars[index - 2].is_alphabetic());
    if !single {
        return false;
    }
    let mut next = index + 1;
    while chars.get(next).copied() == Some(' ') {
        next += 1;
    }
    chars.get(next).is_some_and(|c| c.is_uppercase())
}

/// A dot between digits ("2.5", "12.03.2020") is part of the number.
fn is_decimal_dot(chars: &[char], index: usize) -> bool {
    index > 0
        && chars[index - 1].is_ascii_digit()
        && matches!(chars.get(index + 1), Some(c) if c.is_ascii_digit())
}

fn character_name(value: &str) -> bool {
    let mut words = value.split_whitespace();
    let Some(first) = words.next() else {
        return false;
    };
    first.chars().next().is_some_and(char::is_uppercase)
        && value.chars().count() <= 45
        && value
            .chars()
            .all(|c| c.is_alphabetic() || matches!(c, ' ' | '-' | '\'' | '’'))
        && words.count() <= 2
}

fn suggest_direction(text: &str) -> (String, &'static str, &'static str) {
    let mut speaker = "Narrator".to_owned();
    if let Some((name, _)) = text.split_once(':') {
        if character_name(name.trim()) {
            speaker = name.trim().to_owned();
        }
    }
    if speaker == "Narrator" && text.starts_with(['—', '–', '«', '"', '“']) {
        speaker = "Dialogue".to_owned();
        let tokens: Vec<_> = text
            .split_whitespace()
            .map(|word| word.trim_matches(|c: char| !c.is_alphabetic() && c != '\'' && c != '’'))
            .collect();
        for (index, word) in tokens.iter().enumerate() {
            if matches!(
                word.to_lowercase().as_str(),
                "сказав"
                    | "сказала"
                    | "запитав"
                    | "запитала"
                    | "відповів"
                    | "відповіла"
                    | "прошепотів"
                    | "прошепотіла"
                    | "said"
                    | "asked"
                    | "replied"
                    | "whispered"
            ) {
                if let Some(name) = tokens
                    .get(index + 1)
                    .filter(|name| character_name(name))
                    .or_else(|| {
                        index
                            .checked_sub(1)
                            .and_then(|i| tokens.get(i))
                            .filter(|name| character_name(name))
                    })
                {
                    speaker = (*name).to_owned();
                    break;
                }
            }
        }
    }
    let lower = text.to_lowercase();
    let style = if speaker == "Narrator" {
        "neutral"
    } else if ["прошепот", "пошепки", "whisper"]
        .iter()
        .any(|cue| lower.contains(cue))
    {
        "whispers"
    } else if ["закрич", "крикнув", "shouted", "screamed"]
        .iter()
        .any(|cue| lower.contains(cue))
    {
        "shouting"
    } else if ["сердито", "angrily"].iter().any(|cue| lower.contains(cue)) {
        "angry"
    } else if ["сумно", "sadly"].iter().any(|cue| lower.contains(cue)) {
        "sad"
    } else if ["засмія", "розсмія", "laughed"]
        .iter()
        .any(|cue| lower.contains(cue))
    {
        "laughing"
    } else if text.contains('?') {
        "curious"
    } else if text.contains('!') {
        "excited"
    } else {
        "neutral"
    };
    let voice = if speaker == "Narrator" {
        "Siren"
    } else if speaker == "Dialogue" || speaker.chars().map(|c| c as u32).sum::<u32>() % 2 == 0 {
        "Boyd"
    } else {
        "Siren"
    };
    (speaker, voice, style)
}

async fn suggest(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Suggesting voice direction")?;
    production::ensure_unlocked(&tx, &id)?;
    let locked: bool = tx
        .query_row(
            "SELECT export_state IN ('queued','exporting') FROM studio_projects WHERE id=?1",
            [&id],
            |row| row.get(0),
        )
        .optional()
        .context("Reading project")?
        .ok_or_else(missing)?;
    if locked {
        return Err(conflict("Wait for the book export"));
    }
    let clips = {
        let mut query = tx.prepare("SELECT s.id,s.text FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE c.project_id=?1 AND s.state='draft' AND s.engine='liltts-gpu' AND s.speaker='Narrator' AND s.voice='Siren' AND s.style='neutral'").context("Reading undirected clips")?;
        let rows = query
            .query_map([&id], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
            })
            .context("Reading undirected clips")?
            .collect::<rusqlite::Result<Vec<_>>>()
            .context("Reading undirected clips")?;
        rows
    };
    let mut changed = 0;
    for (clip, text) in clips {
        let (speaker, voice, style) = suggest_direction(&text);
        if speaker != "Narrator" {
            changed += tx
                .execute(
                    "UPDATE studio_segments SET speaker=?2,voice=?3,style=?4 WHERE id=?1",
                    params![clip, speaker, voice, style],
                )
                .context("Saving suggested direction")?;
        }
    }
    tx.commit().context("Saving suggested direction")?;
    Ok(Json(json!({"suggested":changed})))
}

fn add_book(app: &App, book: Book) -> Result<String> {
    let prefs = crate::cluster::default_prefs(app);
    let mut conn = app.db.lock()?;
    let tx = conn.transaction()?;
    let id = add_book_in_tx(&tx, book, app.cfg.max_chars, &prefs)?;
    tx.commit()?;
    Ok(id)
}

pub(crate) fn add_book_in_tx(
    tx: &rusqlite::Transaction<'_>,
    book: Book,
    max_chars: usize,
    prefs: &Prefs,
) -> Result<String> {
    if book.title.trim().is_empty()
        || book.title.chars().count() > 300
        || book.author.chars().count() > 300
    {
        bail!("Enter a title and author of at most 300 characters");
    }
    let size: usize = book
        .chapters
        .iter()
        .map(|chapter| chapter.text.chars().count())
        .sum();
    if size == 0 || size > MAX_BOOK || book.chapters.is_empty() || book.chapters.len() > 1000 {
        bail!("A book must contain text with at most 2,000,000 characters and 1,000 chapters");
    }
    let id = uid();
    tx.execute(
        "INSERT INTO studio_projects(id,title,author,created,updated) VALUES(?1,?2,?3,?4,?4)",
        params![id, book.title.trim(), book.author.trim(), now()],
    )?;
    let mut count = 0;
    for (ordinal, chapter) in book.chapters.into_iter().enumerate() {
        let Split {
            clips: segments,
            forced,
        } = split(&chapter.text, max_chars.min(MAX_CLIP_CHARS));
        if forced {
            tracing::info!(
                chapter = ordinal,
                "Import force-split a sentence that exceeds the clip cap at word boundaries"
            );
        }
        if segments.is_empty() {
            continue;
        }
        let chapter_id = uid();
        let title: String = chapter.title.trim().chars().take(300).collect();
        tx.execute(
            "INSERT INTO studio_chapters(id,project_id,ordinal,title) VALUES(?1,?2,?3,?4)",
            params![chapter_id, id, ordinal, title],
        )?;
        for (index, text) in segments.into_iter().enumerate() {
            count += 1;
            if count > 25000 {
                bail!("Book exceeds 25,000 clips");
            }
            tx.execute("INSERT INTO studio_segments(id,chapter_id,ordinal,text,engine,voice,style,speed) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
                params![uid(),chapter_id,index,text,prefs.engine,prefs.voice,prefs.style,prefs.speed])?;
        }
    }
    if count == 0 {
        bail!("Book contains no readable text");
    }
    Ok(id)
}

async fn create(State(app): State<Arc<App>>, Json(book): Json<Book>) -> ApiResult<Json<Value>> {
    Ok(Json(json!({"id":add_book(&app,book)?})))
}

#[derive(Deserialize)]
struct Filename {
    filename: String,
}
async fn import(
    State(app): State<Arc<App>>,
    Query(query): Query<Filename>,
    request: Request,
) -> ApiResult<Json<Value>> {
    let bytes = to_bytes(request.into_body(), MAX_UPLOAD)
        .await
        .map_err(|_| ApiError(StatusCode::PAYLOAD_TOO_LARGE, "File exceeds 16 MiB".into()))?;
    let dir = app.cfg.artifacts.join("studio");
    fs::create_dir_all(&dir)
        .await
        .context("Creating Studio storage")?;
    let path = dir.join(format!("import-{}", uid()));
    fs::write(&path, bytes).await.context("Saving upload")?;
    let script = app
        .cfg
        .worker
        .parent()
        .context("Worker directory unavailable")?
        .join("studio_import.py");
    let result = timeout(
        Duration::from_secs(40),
        Command::new(&app.cfg.python)
            .arg(script)
            .arg(&path)
            .arg(&query.filename)
            .kill_on_drop(true)
            .output(),
    )
    .await;
    let _ = fs::remove_file(&path).await;
    let output = result
        .context("Book parsing timed out")?
        .context("Starting book parser")?;
    if !output.status.success() {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            String::from_utf8_lossy(&output.stderr)
                .lines()
                .last()
                .unwrap_or("Cannot read book")
                .chars()
                .take(250)
                .collect(),
        ));
    }
    let book: Book = serde_json::from_slice(&output.stdout).context("Reading parsed book")?;
    Ok(Json(json!({"id":add_book(&app,book)?})))
}

fn library_projects(conn: &Connection) -> Result<Vec<Value>> {
    let mut query = conn.prepare("SELECT p.id,p.title,p.author,p.export_state,COUNT(s.id),SUM(s.state='completed'),CASE WHEN p.export_state='ready' AND p.export_duration IS NOT NULL THEN p.export_duration ELSE COALESCE(SUM(s.duration),0) END,SUM(s.state IN ('queued','rendering')),p.archived,lb.id,lb.cover IS NOT NULL
        FROM studio_projects p JOIN studio_chapters c ON c.project_id=p.id JOIN studio_segments s ON s.chapter_id=c.id LEFT JOIN library_books lb ON lb.project_id=p.id GROUP BY p.id ORDER BY p.updated DESC").context("Library query")?;
    let projects = query.query_map([], |r| Ok(json!({"id":r.get::<_,String>(0)?,"title":r.get::<_,String>(1)?,
        "author":r.get::<_,String>(2)?,"export_state":r.get::<_,String>(3)?,"total":r.get::<_,i64>(4)?,"completed":r.get::<_,i64>(5)?,"duration":r.get::<_,f64>(6)?,"queued":r.get::<_,i64>(7)?,"archived":r.get::<_,bool>(8)?,
        "book_id":r.get::<_,Option<i64>>(9)?,"has_cover":r.get::<_,bool>(10)?})))
        .context("Reading library")?.collect::<rusqlite::Result<Vec<_>>>().context("Reading projects")?;
    Ok(projects)
}

async fn library(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    let engines = production::engines_for_ui(&app);
    let direction_online = crate::cluster::book_target(&app, "direction").is_some();
    let conn = app.db.lock()?;
    let projects = library_projects(&conn)?;
    Ok(Json(
        json!({"projects":projects,"engines":engines,"speeds":SPEEDS,
            "cm5_online":direction_online}),
    ))
}

#[derive(Deserialize)]
struct ProjectMetadata {
    title: String,
    author: String,
}

#[derive(Deserialize)]
struct ProjectArchive {
    archived: bool,
}

fn project_busy(conn: &Connection, id: &str) -> ApiResult<bool> {
    conn.query_row("SELECT export_state IN ('queued','exporting') OR EXISTS(
        SELECT 1 FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE c.project_id=p.id AND s.state IN ('queued','rendering'))
        OR EXISTS(SELECT 1 FROM studio_production WHERE project_id=p.id AND analysis_state='analyzing')
        FROM studio_projects p WHERE id=?1", [id], |r|r.get(0))
        .optional().context("Checking project activity")?.ok_or_else(missing)
}

async fn edit_metadata(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(input): Json<ProjectMetadata>,
) -> ApiResult<Json<Value>> {
    let title = input.title.trim();
    let author = input.author.trim();
    if title.is_empty() || title.chars().count() > 300 || author.chars().count() > 300 {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Enter a title and author of at most 300 characters".into(),
        ));
    }
    let conn = app.db.lock()?;
    production::ensure_unlocked(&conn, &id)?;
    if project_busy(&conn, &id)? {
        return Err(conflict(
            "Wait for active work before editing project details",
        ));
    }
    conn.execute("UPDATE studio_projects SET title=?2,author=?3,export_state='draft',export_error=NULL,updated=?4 WHERE id=?1 AND (title!=?2 OR author!=?3)",params![id,title,author,now()]).context("Updating project details")?;
    Ok(Json(json!({"ok":true})))
}

async fn archive(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(input): Json<ProjectArchive>,
) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    if project_busy(&conn, &id)? {
        return Err(conflict(
            "Wait for active work before archiving the project",
        ));
    }
    conn.execute(
        "UPDATE studio_projects SET archived=?2,updated=?3 WHERE id=?1",
        params![id, input.archived, now()],
    )
    .context("Updating project archive")?;
    Ok(Json(json!({"ok":true})))
}

fn project_row(conn: &Connection, id: &str) -> Result<Option<Value>> {
    conn.query_row("SELECT p.title,p.author,p.export_state,p.export_error,p.export_duration,p.archived,lb.id,lb.cover IS NOT NULL FROM studio_projects p LEFT JOIN library_books lb ON lb.project_id=p.id WHERE p.id=?1", [id], |r|
        Ok(json!({"id":id,"title":r.get::<_,String>(0)?,"author":r.get::<_,String>(1)?,"export_state":r.get::<_,String>(2)?,"export_error":r.get::<_,Option<String>>(3)?,"export_duration":r.get::<_,Option<f64>>(4)?,"archived":r.get::<_,bool>(5)?,"book_id":r.get::<_,Option<i64>>(6)?,"has_cover":r.get::<_,bool>(7)?})))
        .optional()
        .context("Reading project")
}

async fn project(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let (mut value, segments) = {
        let conn = app.db.lock()?;
        let p = project_row(&conn, &id)?.ok_or_else(missing)?;
        let mut chapters = conn
            .prepare(
                "SELECT id,title,ordinal FROM studio_chapters WHERE project_id=?1 ORDER BY ordinal",
            )
            .context("Reading chapters")?;
        let list = chapters.query_map([&id], |r| Ok(json!({"id":r.get::<_,String>(0)?,"title":r.get::<_,String>(1)?,"ordinal":r.get::<_,i64>(2)?})))
            .context("Reading chapters")?.collect::<rusqlite::Result<Vec<_>>>().context("Reading chapters")?;
        let mut query = conn.prepare(&format!("SELECT {SEGMENT_COLS} FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE c.project_id=?1 ORDER BY c.ordinal,s.ordinal")).context("Reading clips")?;
        let segments = query
            .query_map([&id], segment)
            .context("Reading clips")?
            .collect::<rusqlite::Result<Vec<_>>>()
            .context("Reading clips")?;
        let mut value = p;
        value["chapters"] = json!(list);
        value["production"] = production::details(&conn, &id)?;
        value["cast_mapping"] = json!(cast_mapping(&conn, &id)?);
        (value, segments)
    };
    let snapshot = crate::cluster::progress_snapshot(&app)?;
    let mut loads = crate::progress::queue_loads(&snapshot, now());
    let estimates = crate::progress::estimates(&snapshot, now());
    let mut remaining = 0.0_f64;
    let mut queued = 0;
    let mut waiting = false;
    let mut clips = Vec::with_capacity(segments.len());
    for clip in segments {
        let mut item = json!(clip);
        if clip.state == "queued" {
            queued += 1;
            let duration = crate::progress::estimate_synthesis(
                &clip.prefs,
                clip.text.chars().count(),
                &snapshot.engine_rates,
            ) + 1.5;
            if let Some(finish) =
                crate::progress::reserve(&snapshot, &mut loads, &clip.prefs.engine, duration)
            {
                remaining = remaining.max(finish);
            } else {
                waiting = true;
            }
        }
        if clip.state == "rendering" {
            queued += 1;
            if let Some(job) = clip
                .job_id
                .as_deref()
                .map(|job_id| app.db.get_job(job_id))
                .transpose()?
                .flatten()
            {
                item["progress"] = json!(if job.work_total > 0 {
                    100 * job.work_completed / job.work_total
                } else {
                    0
                });
                item["phase"] = json!(job.phase);
                item["node_id"] = json!(job.node_id);
                if matches!(job.state.as_str(), "queued" | "running") {
                    if let Some(finish) = estimates.get(&job.id).and_then(|item| item.remaining) {
                        remaining = remaining.max(finish);
                    } else {
                        waiting = true;
                    }
                }
            }
        }
        clips.push(item);
    }
    value["paused"] = json!(snapshot.paused);
    value["cm5_waiting"] = json!(waiting);
    value["eta_seconds"] = json!((queued > 0 && !snapshot.paused && !waiting).then_some(remaining));
    value["segments"] = json!(clips);
    Ok(Json(value))
}

/// Per-character voice mapping for the pipeline's Map voices step: every
/// extracted cast row joined with its saved override (null fields and
/// `mapped: false` when the character has no engine+voice yet). Read-only
/// over the production tables (openspec studio-directing-pipeline).
fn cast_mapping(conn: &Connection, id: &str) -> Result<Vec<Value>> {
    let mut query = conn
        .prepare(
            "SELECT c.name,o.engine,o.voice,o.speed FROM studio_cast c
             LEFT JOIN studio_cast_overrides o ON o.project_id=c.project_id AND o.speaker=c.name
             WHERE c.project_id=?1 ORDER BY c.name",
        )
        .context("Reading cast mapping")?;
    let rows = query
        .query_map([id], |row| {
            let engine: Option<String> = row.get(1)?;
            Ok(json!({
                "name": row.get::<_, String>(0)?,
                "engine": engine,
                "voice": row.get::<_, Option<String>>(2)?,
                "speed": row.get::<_, Option<f64>>(3)?,
                "mapped": engine.is_some(),
            }))
        })
        .context("Reading cast mapping")?
        .collect::<rusqlite::Result<Vec<_>>>()
        .context("Reading cast mapping")?;
    Ok(rows)
}

/// Pipeline step ids in order; the client maps them to step panels.
const PIPELINE_STEPS: [(&str, &str); 7] = [
    ("book", "Book & chapters"),
    ("cast", "Extract cast"),
    ("voices", "Map voices"),
    ("direction", "Direct"),
    ("review", "Review"),
    ("sound", "Sound design"),
    ("render", "Render & export"),
];

/// Server-computed directing-pipeline status (openspec
/// studio-directing-pipeline). Every gate reads existing tables only — no
/// schema changes. Status is positional: steps before the first incomplete
/// gate are `done`, that step is `current`, and later steps are `blocked`
/// carrying the hint of the first incomplete step, so the client never
/// re-derives gates from scattered payloads.
fn pipeline_steps(conn: &Connection, id: &str) -> ApiResult<Value> {
    let exists: bool = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM studio_projects WHERE id=?1)",
            [id],
            |row| row.get(0),
        )
        .context("Checking project")?;
    if !exists {
        return Err(missing());
    }
    let chapters: bool = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM studio_chapters WHERE project_id=?1)",
            [id],
            |row| row.get(0),
        )
        .context("Reading chapters")?;
    let cast: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM studio_cast WHERE project_id=?1",
            [id],
            |row| row.get(0),
        )
        .context("Reading cast")?;
    let unmapped: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM studio_cast c WHERE c.project_id=?1 AND NOT EXISTS(
                SELECT 1 FROM studio_cast_overrides o
                WHERE o.project_id=c.project_id AND o.speaker=c.name)",
            [id],
            |row| row.get(0),
        )
        .context("Reading voice mapping")?;
    let (analysis_state, analysis_error): (Option<String>, Option<String>) = conn
        .query_row(
            "SELECT analysis_state,analysis_error FROM studio_production WHERE project_id=?1",
            [id],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .context("Reading direction state")?
        .unwrap_or((None, None));
    let pending: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM studio_review WHERE project_id=?1 AND status='pending'",
            [id],
            |row| row.get(0),
        )
        .context("Reading review queue")?;
    let incomplete: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id
             WHERE c.project_id=?1 AND s.state<>'completed'",
            [id],
            |row| row.get(0),
        )
        .context("Reading render state")?;
    let export_ready: bool = conn
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM studio_projects WHERE id=?1 AND export_state='ready')",
            [id],
            |row| row.get(0),
        )
        .context("Reading export state")?;
    let directed = analysis_state.as_deref() == Some("ready");
    // Gate inputs, one per step, in pipeline order. Sound design is optional
    // and always passable; render is done when every clip is rendered and the
    // audiobook export is ready.
    let gates = [
        chapters,
        cast > 0,
        cast > 0 && unmapped == 0,
        directed,
        pending == 0,
        true,
        incomplete == 0 && export_ready,
    ];
    let hint_for = |index: usize| -> String {
        match index {
            0 => "Import a book or add chapters with clips to start directing.".into(),
            1 => {
                "Extract the cast (rules offline or Mistral cloud) to unlock voice mapping.".into()
            }
            2 if unmapped > 0 => format!(
                "Assign an engine and voice to every character — {unmapped} still unmapped."
            ),
            2 => "Assign an engine and voice to every extracted character.".into(),
            3 if analysis_state.as_deref() == Some("analyzing") => {
                "Book direction is running — refresh in a moment.".into()
            }
            3 if analysis_state.as_deref() == Some("failed") => format!(
                "Direction failed: {}",
                analysis_error
                    .as_deref()
                    .unwrap_or("unknown error")
                    .chars()
                    .take(200)
                    .collect::<String>()
            ),
            3 => "Run book direction to attribute lines and unlock review.".into(),
            4 if pending > 0 => format!(
                "Confirm or correct the flagged clips in the review queue ({pending} waiting)."
            ),
            4 => "Review the directed clips.".into(),
            5 => "Optional step — add ambience and effects, or skip ahead to render.".into(),
            _ if incomplete > 0 => format!(
                "Render the remaining clips ({incomplete} left), then export the audiobook."
            ),
            _ => "Export the finished audiobook.".into(),
        }
    };
    let first_incomplete = gates.iter().position(|gate| !*gate);
    let steps = PIPELINE_STEPS
        .iter()
        .enumerate()
        .map(|(index, (step_id, title))| {
            let status = match first_incomplete {
                Some(first) if index < first => "done",
                Some(first) if index == first => "current",
                Some(_) => "blocked",
                None => "done",
            };
            let hint = match status {
                "done" => String::new(),
                "current" => hint_for(index),
                _ => first_incomplete.map(&hint_for).unwrap_or_default(),
            };
            json!({"id": step_id, "title": title, "status": status, "hint": hint})
        })
        .collect::<Vec<_>>();
    Ok(json!({"steps": steps}))
}

/// GET /api/studio/projects/{id}/pipeline: per-step status + hint computed
/// from DB state. 404 for an unknown project.
async fn pipeline(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    Ok(Json(pipeline_steps(&conn, &id)?))
}

#[derive(Deserialize)]
struct Edit {
    text: String,
    speaker: String,
    prefs: Prefs,
}
async fn edit(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(mut request): Json<Edit>,
) -> ApiResult<Json<Value>> {
    request.prefs.format = "wav".into();
    request.prefs.validate()?;
    app.cfg.validate_engine(&request.prefs.engine)?;
    if request.text.trim().is_empty()
        || request.text.chars().count() > app.cfg.max_chars.min(1200)
        || request.speaker.chars().count() > 100
    {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Invalid clip text or speaker label".into(),
        ));
    }
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Editing clip")?;
    let project: String = tx.query_row("SELECT c.project_id FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE s.id=?1", [&id], |r| r.get(0)).optional().context("Reading clip")?.ok_or_else(missing)?;
    production::ensure_unlocked(&tx, &project)?;
    let locked: bool = tx
        .query_row(
            "SELECT export_state IN ('queued','exporting') FROM studio_projects WHERE id=?1",
            [&project],
            |r| r.get(0),
        )
        .context("Checking export")?;
    if locked {
        return Err(conflict("Wait for the book export"));
    }
    let changed = tx.execute("UPDATE studio_segments SET text=?2,speaker=?3,engine=?4,voice=?5,style=?6,speed=?7,direction_method='manual review',state='draft',duration=NULL,seconds=NULL,error=NULL,job_id=NULL
        WHERE id=?1 AND state NOT IN ('queued','rendering')",
        params![id,request.text.trim(),request.speaker.trim(),request.prefs.engine,request.prefs.voice,request.prefs.style,request.prefs.speed]).context("Updating clip")?;
    if changed == 0 {
        return Err(conflict("Cancel a queued or rendering clip before editing"));
    }
    tx.execute(
        "UPDATE studio_projects SET export_state='draft',export_error=NULL,updated=?2 WHERE id=?1",
        params![project, now()],
    )
    .context("Invalidating export")?;
    tx.commit().context("Saving clip")?;
    Ok(Json(json!({"ok":true})))
}

#[derive(Deserialize)]
struct Scope {
    chapter_id: Option<String>,
    segment_id: Option<String>,
}
async fn render(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    Json(scope): Json<Scope>,
) -> ApiResult<Json<Value>> {
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Queueing clips")?;
    production::ensure_unlocked(&tx, &id)?;
    let state: String = tx
        .query_row(
            "SELECT export_state FROM studio_projects WHERE id=?1",
            [&id],
            |r| r.get(0),
        )
        .optional()
        .context("Reading project")?
        .ok_or_else(missing)?;
    if state == "exporting" || state == "queued" {
        return Err(conflict("Wait for the book export"));
    }
    let changed = tx.execute("UPDATE studio_segments SET state='queued',job_id=NULL,error=NULL
        WHERE chapter_id IN (SELECT id FROM studio_chapters WHERE project_id=?1 AND (?2 IS NULL OR id=?2))
        AND (?3 IS NULL OR id=?3) AND state IN ('draft','failed','cancelled')",
        params![id,scope.chapter_id,scope.segment_id]).context("Queueing clips")?;
    if changed > 0 {
        tx.execute("UPDATE studio_projects SET export_state='draft',export_error=NULL,updated=?2 WHERE id=?1",params![id,now()]).context("Updating project")?;
    }
    tx.commit().context("Saving queue")?;
    Ok(Json(json!({"queued":changed})))
}

async fn cancel(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Cancelling clips")?;
    tx.execute("UPDATE jobs SET cancel_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
        phase=CASE WHEN state='queued' THEN 'cancelled' ELSE 'cancelling' END,finished=CASE WHEN state='queued' THEN ?2 ELSE finished END
        WHERE state IN ('queued','running') AND id IN (SELECT s.job_id FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE c.project_id=?1 AND s.state='rendering')",params![id,now()]).context("Cancelling active job")?;
    tx.execute("UPDATE studio_segments SET state='cancelled',job_id=NULL WHERE state IN ('queued','rendering')
        AND chapter_id IN (SELECT id FROM studio_chapters WHERE project_id=?1)",[&id]).context("Cancelling remaining clips")?;
    tx.execute("UPDATE studio_projects SET export_state='draft' WHERE id=?1 AND export_state IN ('queued','exporting')",[&id]).context("Cancelling export")?;
    tx.commit().context("Saving cancellation")?;
    Ok(Json(json!({"ok":true})))
}

async fn export(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    production::ensure_unlocked(&conn, &id)?;
    let changed = conn.execute("UPDATE studio_projects SET export_state='queued',export_error=NULL WHERE id=?1 AND export_state IN ('draft','failed') AND
        NOT EXISTS(SELECT 1 FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE c.project_id=?1 AND s.state<>'completed')",[&id]).context("Queueing export")?;
    if changed == 0 {
        return Err(conflict("Complete every clip before exporting"));
    }
    Ok(Json(json!({"ok":true})))
}

async fn stream_file(
    path: PathBuf,
    mime: &'static str,
    filename: &'static str,
    headers: &HeaderMap,
) -> ApiResult<Response> {
    let mut file = fs::File::open(path).await.map_err(|_| missing())?;
    let len = file.metadata().await.context("Reading audio")?.len();
    let response = Response::builder()
        .header(header::CONTENT_TYPE, mime)
        .header(header::CONTENT_DISPOSITION, filename)
        .header(header::ACCEPT_RANGES, "bytes");
    if let Some(value) = headers.get(header::RANGE) {
        let range = value.to_str().ok().and_then(|value| byte_range(value, len));
        let Some((start, end)) = range else {
            return Ok(response
                .status(StatusCode::RANGE_NOT_SATISFIABLE)
                .header(header::CONTENT_RANGE, format!("bytes */{len}"))
                .body(Body::empty())
                .context("Invalid audio range")?);
        };
        file.seek(std::io::SeekFrom::Start(start))
            .await
            .context("Seeking audio")?;
        let count = end - start + 1;
        return Ok(response
            .status(StatusCode::PARTIAL_CONTENT)
            .header(header::CONTENT_LENGTH, count.to_string())
            .header(header::CONTENT_RANGE, format!("bytes {start}-{end}/{len}"))
            .body(Body::from_stream(ReaderStream::new(file.take(count))))
            .context("Streaming audio range")?);
    }
    Ok(response
        .header(header::CONTENT_LENGTH, len.to_string())
        .body(Body::from_stream(ReaderStream::new(file)))
        .context("Streaming audio")?)
}

fn byte_range(value: &str, len: u64) -> Option<(u64, u64)> {
    if len == 0 {
        return None;
    }
    let (start, end) = value.strip_prefix("bytes=")?.split_once('-')?;
    if start.is_empty() {
        let count = end.parse::<u64>().ok()?.min(len);
        return (count > 0).then(|| (len - count, len - 1));
    }
    let start = start.parse::<u64>().ok()?;
    let end = if end.is_empty() {
        len - 1
    } else {
        end.parse::<u64>().ok()?.min(len - 1)
    };
    (start <= end).then_some((start, end))
}

async fn segment_audio(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    headers: HeaderMap,
) -> ApiResult<Response> {
    let project: String = app.db.lock()?.query_row("SELECT c.project_id FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id WHERE s.id=?1 AND s.state='completed'", [&id], |r| r.get(0)).optional().context("Reading clip")?.ok_or_else(missing)?;
    stream_file(
        folder(&app, &project).join(format!("{id}.wav")),
        "audio/wav",
        "inline",
        &headers,
    )
    .await
}
async fn book_audio(
    State(app): State<Arc<App>>,
    Path(id): Path<String>,
    headers: HeaderMap,
) -> ApiResult<Response> {
    let exists: bool = app
        .db
        .lock()?
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM studio_projects WHERE id=?1 AND export_state='ready')",
            [&id],
            |r| r.get(0),
        )
        .context("Reading export")?;
    if !exists {
        return Err(missing());
    }
    stream_file(
        folder(&app, &id).join("book.m4b"),
        "audio/mp4",
        "inline; filename=audiobook.m4b",
        &headers,
    )
    .await
}

fn dispatch(app: &App) -> Result<bool> {
    let mut slots = crate::cluster::slots(app);
    if slots.is_empty() {
        return Ok(false);
    }
    let mut conn = app.db.lock()?;
    let tx = conn.transaction()?;
    let paused: bool = tx.query_row(
        "SELECT EXISTS(SELECT 1 FROM settings WHERE key='paused' AND value='1')",
        [],
        |r| r.get(0),
    )?;
    if paused {
        return Ok(false);
    }
    {
        let mut jobs=tx.prepare("SELECT state,node_id,engine FROM jobs WHERE state IN ('queued','running') ORDER BY CASE state WHEN 'running' THEN 0 ELSE 1 END,seq")?;
        slots.sort_by_key(|slot| slot.engines.len());
        for job in jobs.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?,
                r.get::<_, String>(2)?,
            ))
        })? {
            let (state, node, engine) = job?;
            let index = if state == "running" {
                slots
                    .iter()
                    .position(|slot| node.as_deref() == Some(&slot.id))
            } else {
                slots.iter().position(|slot| slot.engines.contains(&engine))
            };
            if let Some(i) = index {
                slots.remove(i);
            }
        }
    }
    let eligible = slots
        .iter()
        .flat_map(|slot| slot.engines.iter().cloned())
        .collect::<Vec<_>>();
    if eligible.is_empty() {
        return Ok(false);
    }
    let next = tx.query_row(&format!("SELECT {SEGMENT_COLS} FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id
        JOIN studio_projects p ON p.id=c.project_id WHERE s.state='queued' AND NOT p.archived AND s.engine IN (SELECT value FROM json_each(?1)) ORDER BY p.created,c.ordinal,s.ordinal LIMIT 1"),[serde_json::to_string(&eligible)?],segment).optional()?;
    let Some(clip) = next else { return Ok(false) };
    let id = uid();
    tx.execute("INSERT INTO jobs(id,user_id,source_key,text,chars,engine,voice,style,format,speed,created) VALUES(?1,0,?2,?3,?4,?5,?6,?7,'wav',?8,?9)",
        params![id,format!("studio:{}:{id}",clip.id),clip.text,clip.text.chars().count(),clip.prefs.engine,clip.prefs.voice,clip.prefs.style,clip.prefs.speed,now()])?;
    tx.execute(
        "UPDATE studio_segments SET state='rendering',job_id=?2 WHERE id=?1",
        params![clip.id, id],
    )?;
    tx.commit()?;
    Ok(true)
}

async fn ffmpeg(command: &mut Command, seconds: u64) -> Result<()> {
    let output = timeout(
        Duration::from_secs(seconds),
        command.kill_on_drop(true).output(),
    )
    .await??;
    if !output.status.success() {
        bail!(
            "{}",
            String::from_utf8_lossy(&output.stderr)
                .chars()
                .take(350)
                .collect::<String>()
        );
    }
    Ok(())
}

async fn collect(app: &App) -> Result<()> {
    let pending = {
        let conn = app.db.lock()?;
        conn.query_row("SELECT s.id,c.project_id,s.job_id FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id JOIN jobs j ON j.id=s.job_id WHERE s.state='rendering' AND j.state NOT IN ('queued','running') LIMIT 1",[], |r|
            Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?,r.get::<_,String>(2)?))).optional()?
    };
    let Some((id, project, job_id)) = pending else {
        return Ok(());
    };
    let job = app.db.get_job(&job_id)?.context("Studio job missing")?;
    if job.state == "queued" || job.state == "running" {
        return Ok(());
    }
    let mut state = job.state.clone();
    let mut error = job.error.clone();
    if state == "completed" {
        let dir = folder(app, &project);
        let copied = async {
            fs::create_dir_all(&dir).await?;
            let tmp = dir.join(format!("{id}.tmp.wav"));
            ffmpeg(
                Command::new(&app.cfg.ffmpeg)
                    .args(["-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i"])
                    .arg(app.cfg.audio_path(&job.id, "wav"))
                    .args(["-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le"])
                    .arg(&tmp),
                120,
            )
            .await?;
            fs::rename(tmp, dir.join(format!("{id}.wav"))).await?;
            Ok::<(), anyhow::Error>(())
        }
        .await;
        if let Err(e) = copied {
            state = "failed".into();
            error = Some(e.to_string());
        }
    } else if state != "cancelled" && state != "failed" {
        state = "failed".into();
        error = Some("Rendered audio is unavailable".into());
    }
    app.db.lock()?.execute("UPDATE studio_segments SET state=?3,duration=?4,seconds=?5,error=?6 WHERE id=?1 AND job_id=?2 AND state='rendering'",
        params![id,job_id,state,job.duration,job.synthesis_seconds,error])?;
    Ok(())
}

fn metadata(value: &str) -> String {
    value
        .replace('\\', "\\\\")
        .replace('=', "\\=")
        .replace(';', "\\;")
        .replace('#', "\\#")
        .replace(['\r', '\n'], " ")
}

async fn assemble(app: &App, id: &str) -> Result<f64> {
    let (title, author, clips, sound) = {
        let conn = app.db.lock()?;
        let (title, author) = conn.query_row(
            "SELECT title,author FROM studio_projects WHERE id=?1",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )?;
        let mut query = conn.prepare("SELECT s.id,c.id,c.title,s.duration,s.text,s.speaker,s.ambient,s.effect,s.offset_ms FROM studio_segments s JOIN studio_chapters c ON c.id=s.chapter_id
            WHERE c.project_id=?1 AND s.state='completed' ORDER BY c.ordinal,s.ordinal")?;
        let clips = query
            .query_map([id], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, f64>(3)?,
                    json!({"id":r.get::<_,String>(0)?,"text":r.get::<_,String>(4)?,"speaker":r.get::<_,String>(5)?,
                        "ambient":r.get::<_,String>(6)?,"effect":r.get::<_,String>(7)?,"offset_ms":r.get::<_,i64>(8)?}),
                ))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        (title, author, clips, production::settings(&conn, id)?)
    };
    if clips.is_empty() {
        bail!("No completed clips");
    }
    let dir = folder(app, id);
    let mut tracks = Vec::new();
    if sound.enabled {
        let mut index = 0;
        while index < clips.len() {
            let first = index;
            let mut size = 0;
            while index < clips.len() && clips[index].1 == clips[first].1 && index - first < 1000 {
                let bytes = fs::metadata(dir.join(format!("{}.wav", clips[index].0)))
                    .await?
                    .len();
                if index > first && size + bytes > 40 * 1024 * 1024 {
                    break;
                }
                size += bytes;
                index += 1;
            }
            let manifest = dir.join("mix-manifest.json");
            let archive = dir.join("mix-clips.zip");
            let mixed = format!("mixed-{first}");
            let path = dir.join(format!("{mixed}.wav"));
            let values = clips[first..index]
                .iter()
                .map(|clip| &clip.4)
                .collect::<Vec<_>>();
            fs::write(
                &manifest,
                serde_json::to_vec(&json!({"sound":sound,"clips":values}))?,
            )
            .await?;
            let script = app
                .cfg
                .worker
                .parent()
                .context("Worker directory unavailable")?
                .join("studio_mix_pack.py");
            ffmpeg(
                Command::new(&app.cfg.python)
                    .arg(script)
                    .arg(&manifest)
                    .arg(&dir)
                    .arg(&archive),
                120,
            )
            .await?;
            let result = crate::remote::mix_book(app, &archive, &path).await;
            let _ = fs::remove_file(&archive).await;
            let _ = fs::remove_file(&manifest).await;
            tracks.push((
                mixed,
                clips[first].1.clone(),
                clips[first].2.clone(),
                result?,
            ));
        }
    } else {
        tracks.extend(
            clips
                .into_iter()
                .map(|(clip, chapter, title, duration, _)| (clip, chapter, title, duration)),
        );
    }
    let mut list = String::new();
    let mut tags = format!(
        ";FFMETADATA1\ntitle={}\nartist={}\n",
        metadata(&title),
        metadata(&author)
    );
    let mut elapsed = 0.0;
    let mut start = 0.0;
    let mut chapter = (&tracks[0].1, &tracks[0].2);
    for (clip, chapter_id, name, seconds) in &tracks {
        if chapter.0 != chapter_id {
            tags.push_str(&format!(
                "[CHAPTER]\nTIMEBASE=1/1000\nSTART={}\nEND={}\ntitle={}\n",
                (start * 1000.0_f64).round() as u64,
                (elapsed * 1000.0_f64).round() as u64,
                metadata(chapter.1)
            ));
            chapter = (chapter_id, name);
            start = elapsed;
        }
        list.push_str(&format!("file '{clip}.wav'\n"));
        elapsed += seconds;
    }
    tags.push_str(&format!(
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART={}\nEND={}\ntitle={}\n",
        (start * 1000.0_f64).round() as u64,
        (elapsed * 1000.0_f64).round() as u64,
        metadata(chapter.1)
    ));
    fs::write(dir.join("concat.txt"), list).await?;
    fs::write(dir.join("chapters.txt"), tags).await?;
    ffmpeg(
        Command::new(&app.cfg.ffmpeg).current_dir(&dir).args([
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            "concat.txt",
            "-f",
            "ffmetadata",
            "-i",
            "chapters.txt",
            "-map",
            "0:a",
            "-map_metadata",
            "1",
            "-map_chapters",
            "1",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            "book.tmp.mp4",
        ]),
        3600,
    )
    .await?;
    fs::rename(dir.join("book.tmp.mp4"), dir.join("book.m4b")).await?;
    Ok(elapsed)
}

async fn next_export(app: &App) -> Result<()> {
    let id = {
        let conn = app.db.lock()?;
        let id: Option<String> = conn.query_row("SELECT id FROM studio_projects WHERE export_state='queued' AND NOT EXISTS(SELECT 1 FROM jobs WHERE state IN ('queued','running')) ORDER BY updated LIMIT 1",[],|r|r.get(0)).optional()?;
        if let Some(id) = &id {
            conn.execute(
                "UPDATE studio_projects SET export_state='exporting' WHERE id=?1",
                [id],
            )?;
        }
        id
    };
    if let Some(id) = id {
        let result = assemble(app, &id).await;
        let (state, error, duration) = match result {
            Ok(duration) => ("ready", None, Some(duration)),
            Err(error) => ("failed", Some(error.to_string()), None),
        };
        app.db.lock()?.execute("UPDATE studio_projects SET export_state=?2,export_error=?3,export_duration=?4 WHERE id=?1 AND export_state='exporting'",params![id,state,error,duration])?;
    }
    Ok(())
}

pub async fn run(app: Arc<App>) {
    loop {
        if let Err(error) = collect(&app).await {
            tracing::warn!(%error,"Studio clip collection failed");
        }
        let mut dispatched = false;
        let capacity = crate::cluster::slots(&app).len();
        for _ in 0..capacity {
            match dispatch(&app) {
                Ok(true) => {
                    app.wake.notify_waiters();
                    dispatched = true;
                }
                Ok(false) => break,
                Err(error) => tracing::warn!(%error,"Studio dispatch failed"),
            }
        }
        if !dispatched {
            if let Err(error) = next_export(&app).await {
                tracing::warn!(%error,"Studio export failed");
            }
        }
        tokio::time::sleep(Duration::from_millis(400)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sentences_stay_whole_when_packing() {
        let sentence = format!("{}.", "сонячний ".repeat(15).trim());
        assert_eq!(sentence.chars().count(), 135);
        let text = [sentence.as_str(); 6].join(" ");
        let result = split(&text, 600);
        // Four sentences fill the first clip; the fifth starts clip two whole
        // instead of being torn at the cap like the old word wrap.
        assert_eq!(result.clips.len(), 2);
        assert_eq!(result.clips[0], [sentence.as_str(); 4].join(" "));
        assert_eq!(result.clips[1], [sentence.as_str(); 2].join(" "));
        assert!(result.clips.iter().all(|clip| clip.ends_with('.')));
        assert!(!result.forced);
    }

    #[test]
    fn sentence_over_hard_cap_is_force_split_and_flagged() {
        let sentence = format!("{}кінця.", "слово ".repeat(150));
        assert_eq!(sentence.chars().count(), 906);
        let result = split(&sentence, 600);
        assert!(result.forced);
        assert_eq!(result.clips.len(), 2);
        assert!(result.clips.iter().all(|clip| clip.chars().count() <= 600));
        assert_eq!(result.clips.join(" "), sentence);
    }

    #[test]
    fn short_tail_fragment_merges_into_previous_clip() {
        let long_a = format!("{}.", "абрикосовий ".repeat(25).trim());
        let long_b = format!("{}.", "багряний ".repeat(33).trim());
        let text = format!("{long_a} {long_b} Кінець.");
        let result = split(&text, 600);
        // 300 + 1 + 297 = 598 chars; the 7-char tail overflows the cap and
        // merges back within the 200-character overage allowance.
        assert_eq!(result.clips.len(), 1);
        assert_eq!(result.clips[0], text);
        assert_eq!(result.clips[0].chars().count(), 606);
        assert!(result.clips[0].chars().count() <= 600 + MERGE_OVERAGE);
        assert!(!result.forced);
    }

    #[test]
    fn tail_merge_refuses_overage_and_forced_heads() {
        // 750 + 101 = 851 > 600 + 200: the overage allowance refuses the merge.
        // (Unreachable through packing, where the fragment stays under 120 and
        // the previous clip under the cap; exercised directly on the guard.)
        let mut clips = vec!["а".repeat(750), "б".repeat(100)];
        let mut cut = vec![false, false];
        assert!(!merge_trailing_fragment(&mut clips, &mut cut, 0, 600));
        assert_eq!(clips.len(), 2);
        assert_eq!(clips[0].chars().count(), 750);
        // A forced head already ends mid-sentence; its remainder is never rejoined.
        let mut clips = vec!["а".repeat(590), "б".repeat(10)];
        let mut cut = vec![true, false];
        assert!(!merge_trailing_fragment(&mut clips, &mut cut, 0, 600));
        assert_eq!(clips.len(), 2);
    }

    #[test]
    fn dialogue_line_with_tag_stays_whole() {
        let line = "— Привіт! — сказала Олена. Як справи?";
        let text = format!("Вступ до розмови.\n{line}");
        let result = split(&text, 600);
        assert_eq!(result.clips.len(), 2);
        assert_eq!(result.clips[0], "Вступ до розмови.");
        assert_eq!(result.clips[1], line);
        assert!(!result.forced);
    }

    #[test]
    fn over_cap_dialogue_splits_at_sentence_boundaries() {
        let line = format!("— {}", "Довге речення діалогу. ".repeat(60).trim());
        assert!(line.chars().count() > 600);
        let result = split(&line, 600);
        assert_eq!(result.clips.len(), 3);
        assert!(result.clips.iter().all(|clip| clip.chars().count() <= 600));
        assert_eq!(result.clips.join(" "), line);
        assert!(!result.forced);
    }

    #[test]
    fn tricky_ukrainian_punctuation_splits_cleanly() {
        let text = concat!(
            "Народився він у 1900 р. у м. Львові, на вул. Шевченка, за 2.5 км від центру.\n",
            "«Це цитата… — сказала О. Кобилянська. — Продовжимо.»\n",
            "Твори Т. Г. Шевченка видано у трьох т. видавництвом ім. Франка."
        );
        let result = split(text, 600);
        assert_eq!(result.clips.len(), 3);
        assert_eq!(
            result.clips[0],
            "Народився він у 1900 р. у м. Львові, на вул. Шевченка, за 2.5 км від центру."
        );
        assert_eq!(
            result.clips[1],
            "«Це цитата… — сказала О. Кобилянська. — Продовжимо.»"
        );
        assert_eq!(
            result.clips[2],
            "Твори Т. Г. Шевченка видано у трьох т. видавництвом ім. Франка."
        );
        assert!(!result.forced);
    }

    #[test]
    fn multiline_text_keeps_paragraph_and_dialogue_boundaries() {
        let text = concat!(
            "Абзац перший із двома реченнями. Друге речення тут.\n",
            "— Репліка героя. — відповів друг.\n",
            "Абзац третій."
        );
        let result = split(text, 600);
        assert_eq!(result.clips.len(), 3);
        assert_eq!(
            result.clips[0],
            "Абзац перший із двома реченнями. Друге речення тут."
        );
        assert_eq!(result.clips[1], "— Репліка героя. — відповів друг.");
        // A tiny final paragraph stays its own clip: the merge never spans lines.
        assert_eq!(result.clips[2], "Абзац третій.");
        assert!(!result.forced);
    }

    #[test]
    fn blank_input_yields_no_clips() {
        let result = split("  \n\t\n  ", 600);
        assert!(result.clips.is_empty());
        assert!(!result.forced);
    }

    #[test]
    fn oversized_word_is_chunked_and_flagged() {
        let word = "а".repeat(1500);
        let result = split(&word, 600);
        assert!(result.forced);
        assert!(result.clips.iter().all(|clip| clip.chars().count() <= 600));
        assert_eq!(result.clips.concat(), word);
    }

    fn studio_db() -> Connection {
        let conn = Connection::open_in_memory().expect("in-memory database");
        crate::books::init(&conn).expect("books schema");
        init(&conn).expect("studio schema");
        conn
    }

    fn insert_project(conn: &Connection, id: &str) {
        conn.execute(
            "INSERT INTO studio_projects(id,title,author,created,updated) VALUES(?1,'Title','Author',1,1)",
            [id],
        )
        .expect("project");
        conn.execute(
            "INSERT INTO studio_chapters(id,project_id,ordinal,title) VALUES(?1,?2,0,'Chapter')",
            params![format!("{id}-chapter"), id],
        )
        .expect("chapter");
        conn.execute(
            "INSERT INTO studio_segments(id,chapter_id,ordinal,text,engine,voice,style,speed) VALUES(?1,?2,0,'Text','engine','voice','style',1.0)",
            params![format!("{id}-segment"), format!("{id}-chapter")],
        )
        .expect("segment");
    }

    fn insert_book(conn: &Connection, id: i64, project_id: Option<&str>, cover: Option<&[u8]>) {
        conn.execute(
            "INSERT INTO library_books(id,source_url,cover,cover_type,project_id,created,updated) VALUES(?1,'https://example.invalid/book',?2,'image/jpeg',?3,1,1)",
            params![id, cover, project_id],
        )
        .expect("book");
    }

    #[test]
    fn projects_payload_shows_cover_for_linked_book() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_book(&conn, 7, Some("p1"), Some(&[0xFF, 0xD8, 0xFF]));
        let projects = library_projects(&conn).expect("library projects");
        assert_eq!(projects.len(), 1);
        assert_eq!(projects[0]["book_id"], json!(7));
        assert_eq!(projects[0]["has_cover"], json!(true));
        let row = project_row(&conn, "p1")
            .expect("project row")
            .expect("project");
        assert_eq!(row["book_id"], json!(7));
        assert_eq!(row["has_cover"], json!(true));
    }

    #[test]
    fn projects_payload_marks_unlinked_project() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        let projects = library_projects(&conn).expect("library projects");
        assert_eq!(projects.len(), 1);
        assert_eq!(projects[0]["book_id"], Value::Null);
        assert_eq!(projects[0]["has_cover"], json!(false));
        let row = project_row(&conn, "p1")
            .expect("project row")
            .expect("project");
        assert_eq!(row["book_id"], Value::Null);
        assert_eq!(row["has_cover"], json!(false));
    }

    #[test]
    fn projects_payload_marks_coverless_linked_book() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_book(&conn, 7, Some("p1"), None);
        let projects = library_projects(&conn).expect("library projects");
        assert_eq!(projects.len(), 1);
        assert_eq!(projects[0]["book_id"], json!(7));
        assert_eq!(projects[0]["has_cover"], json!(false));
        let row = project_row(&conn, "p1")
            .expect("project row")
            .expect("project");
        assert_eq!(row["book_id"], json!(7));
        assert_eq!(row["has_cover"], json!(false));
    }

    fn insert_cast_row(conn: &Connection, project: &str, name: &str) {
        conn.execute(
            "INSERT INTO studio_cast(project_id,name,updated_at) VALUES(?1,?2,1)",
            params![project, name],
        )
        .expect("cast row");
    }

    fn map_voice(conn: &Connection, project: &str, speaker: &str) {
        conn.execute(
            "INSERT INTO studio_cast_overrides(project_id,speaker,engine,voice,speed,updated)
             VALUES(?1,?2,'engine','voice',1.0,1)",
            params![project, speaker],
        )
        .expect("voice mapping");
    }

    fn mark_directed(conn: &Connection, project: &str, state: &str) {
        conn.execute(
            "INSERT INTO studio_production(project_id,analysis_state) VALUES(?1,?2)",
            params![project, state],
        )
        .expect("direction state");
    }

    fn queue_review(conn: &Connection, project: &str, chapter: &str, source: &str) {
        conn.execute(
            "INSERT INTO studio_review(project_id,chapter_id,source_id,suggested_speaker,confidence,method,status,updated_at)
             VALUES(?1,?2,?3,'Speaker',0.4,'rules','pending',1)",
            params![project, chapter, source],
        )
        .expect("review row");
    }

    fn statuses(body: &Value) -> Vec<String> {
        body["steps"]
            .as_array()
            .expect("steps array")
            .iter()
            .map(|step| step["status"].as_str().expect("status").to_owned())
            .collect()
    }

    #[test]
    fn pipeline_fresh_project_gates_on_cast_extraction() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        let body = pipeline_steps(&conn, "p1").expect("pipeline");
        let steps = body["steps"].as_array().expect("steps");
        assert_eq!(steps.len(), 7);
        assert_eq!(steps[0]["id"], json!("book"));
        assert_eq!(steps[0]["title"], json!("Book & chapters"));
        assert_eq!(
            statuses(&body),
            vec!["done", "current", "blocked", "blocked", "blocked", "blocked", "blocked"]
        );
        assert!(steps[1]["hint"].as_str().expect("hint").contains("cast"));
        // Blocked steps carry the hint of the first incomplete step.
        assert_eq!(steps[2]["hint"], steps[1]["hint"]);
        assert_eq!(steps[0]["hint"], json!(""));
    }

    #[test]
    fn pipeline_unmapped_cast_blocks_voice_mapping_with_hint() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_cast_row(&conn, "p1", "Olena");
        insert_cast_row(&conn, "p1", "Taras");
        let body = pipeline_steps(&conn, "p1").expect("pipeline");
        let steps = body["steps"].as_array().expect("steps");
        assert_eq!(
            statuses(&body),
            vec!["done", "done", "current", "blocked", "blocked", "blocked", "blocked"]
        );
        let hint = steps[2]["hint"].as_str().expect("hint");
        assert!(hint.contains("2 still unmapped"), "hint: {hint}");
        assert_eq!(steps[3]["hint"], steps[2]["hint"]);
    }

    #[test]
    fn pipeline_review_queue_blocks_the_render_step() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_cast_row(&conn, "p1", "Olena");
        map_voice(&conn, "p1", "Olena");
        mark_directed(&conn, "p1", "ready");
        queue_review(&conn, "p1", "p1-chapter", "p1-segment");
        let body = pipeline_steps(&conn, "p1").expect("pipeline");
        let steps = body["steps"].as_array().expect("steps");
        assert_eq!(
            statuses(&body),
            vec!["done", "done", "done", "done", "current", "blocked", "blocked"]
        );
        assert!(steps[4]["hint"]
            .as_str()
            .expect("hint")
            .contains("1 waiting"));
    }

    #[test]
    fn pipeline_fully_prepared_project_reaches_render_step() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_cast_row(&conn, "p1", "Olena");
        map_voice(&conn, "p1", "Olena");
        mark_directed(&conn, "p1", "ready");
        let body = pipeline_steps(&conn, "p1").expect("pipeline");
        let steps = body["steps"].as_array().expect("steps");
        assert_eq!(
            statuses(&body),
            vec!["done", "done", "done", "done", "done", "done", "current"]
        );
        assert_eq!(steps[6]["id"], json!("render"));
        assert!(steps[6]["hint"].as_str().expect("hint").contains("1 left"));
    }

    #[test]
    fn pipeline_rendered_and_exported_project_completes_every_step() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_cast_row(&conn, "p1", "Olena");
        map_voice(&conn, "p1", "Olena");
        mark_directed(&conn, "p1", "ready");
        conn.execute("UPDATE studio_segments SET state='completed'", [])
            .expect("rendered clips");
        conn.execute(
            "UPDATE studio_projects SET export_state='ready' WHERE id='p1'",
            [],
        )
        .expect("exported book");
        let body = pipeline_steps(&conn, "p1").expect("pipeline");
        assert_eq!(statuses(&body), vec!["done"; 7]);
        let steps = body["steps"].as_array().expect("steps");
        assert!(steps.iter().all(|step| step["hint"] == json!("")));
    }

    #[test]
    fn pipeline_running_direction_shows_progress_hint() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_cast_row(&conn, "p1", "Olena");
        map_voice(&conn, "p1", "Olena");
        mark_directed(&conn, "p1", "analyzing");
        let body = pipeline_steps(&conn, "p1").expect("pipeline");
        let steps = body["steps"].as_array().expect("steps");
        assert_eq!(steps[3]["status"], json!("current"));
        assert!(steps[3]["hint"].as_str().expect("hint").contains("running"));
    }

    #[test]
    fn pipeline_unknown_project_answers_404() {
        let conn = studio_db();
        let error = pipeline_steps(&conn, "missing").expect_err("unknown project");
        assert_eq!(error.0, StatusCode::NOT_FOUND);
    }

    #[test]
    fn cast_mapping_payload_reflects_saved_overrides() {
        let conn = studio_db();
        insert_project(&conn, "p1");
        insert_cast_row(&conn, "p1", "Olena");
        insert_cast_row(&conn, "p1", "Taras");
        map_voice(&conn, "p1", "Olena");
        let mapping = cast_mapping(&conn, "p1").expect("cast mapping");
        assert_eq!(mapping.len(), 2);
        // Ordered by name: Olena before Taras.
        assert_eq!(mapping[0]["name"], json!("Olena"));
        assert_eq!(mapping[0]["mapped"], json!(true));
        assert_eq!(mapping[0]["engine"], json!("engine"));
        assert_eq!(mapping[0]["voice"], json!("voice"));
        assert_eq!(mapping[1]["name"], json!("Taras"));
        assert_eq!(mapping[1]["mapped"], json!(false));
        assert_eq!(mapping[1]["engine"], Value::Null);
        assert_eq!(mapping[1]["voice"], Value::Null);
    }
}
