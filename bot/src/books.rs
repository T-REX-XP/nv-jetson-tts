//! Persistent UABooks library, resumable reader-page crawler and Studio import.
use crate::{
    model::now,
    studio::{add_book_in_tx, Book, ChapterInput, MAX_BOOK},
    web::{ApiError, ApiResult},
    App,
};
use anyhow::{bail, Context, Result};
use axum::{
    extract::{Path, Query, State},
    http::{header, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use dom_query::{Document, NodeRef, Selection};
use reqwest::{Client, Url};
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex, OnceLock},
    time::Duration,
};
use tokio::time::sleep;

const SITE: &str = "https://uabooks.net";
const MAX_PAGES: i64 = 1500;
const MAX_HTML: usize = 1024 * 1024;
const MAX_COVER: usize = 2 * 1024 * 1024;
const PAGE_DELAY: Duration = Duration::from_millis(350);

pub fn init(conn: &Connection) -> Result<()> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS library_books (
            id INTEGER PRIMARY KEY, source_url TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
            author TEXT NOT NULL DEFAULT '', year TEXT NOT NULL DEFAULT '', translator TEXT NOT NULL DEFAULT '',
            genre TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '', cover BLOB, cover_type TEXT,
            state TEXT NOT NULL DEFAULT 'queued', error TEXT, total_pages INTEGER NOT NULL DEFAULT 0,
            project_id TEXT REFERENCES studio_projects(id), created INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS library_pages (
            book_id INTEGER NOT NULL REFERENCES library_books(id), page INTEGER NOT NULL,
            blocks TEXT NOT NULL, headings TEXT NOT NULL, chars INTEGER NOT NULL,
            PRIMARY KEY(book_id,page)
        );
        UPDATE library_books SET state='queued' WHERE state='crawling';",
    )?;
    let archived_exists: bool = conn.query_row(
        "SELECT EXISTS(SELECT 1 FROM pragma_table_info('library_books') WHERE name='archived')",
        [],
        |r| r.get(0),
    )?;
    if !archived_exists {
        conn.execute_batch(
            "ALTER TABLE library_books ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
        )?;
    }
    Ok(())
}

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route(
            "/books",
            get(|| async {
                crate::web::page(
                    "Book library",
                    "books",
                    include_str!("../web/books.html"),
                    Some("/books.css"),
                    "/books.js",
                )
            }),
        )
        .route(
            "/books.css",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
                    include_str!("../web/books.css"),
                )
            }),
        )
        .route(
            "/books.js",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
                    include_str!("../web/books.js"),
                )
            }),
        )
        .route("/api/books", get(library).post(enqueue))
        .route("/api/books/catalog", get(catalog))
        .route("/api/books/catalog/poster/{id}", get(catalog_poster))
        .route("/api/books/{id}", get(detail).delete(remove))
        .route("/api/books/{id}/pages/{page}", get(reader_page))
        .route("/api/books/{id}/cover", get(cover))
        .route("/api/books/{id}/pause", post(pause))
        .route("/api/books/{id}/resume", post(resume))
        .route("/api/books/{id}/metadata", post(metadata))
        .route("/api/books/{id}/archive", post(archive))
        .route("/api/books/{id}/studio", post(create_project))
}

#[derive(Clone, Serialize)]
struct LibraryBook {
    id: i64,
    source_url: String,
    title: String,
    author: String,
    year: String,
    translator: String,
    genre: String,
    description: String,
    has_cover: bool,
    state: String,
    error: Option<String>,
    total_pages: i64,
    project_id: Option<String>,
    updated: i64,
    pages_done: i64,
    chars: i64,
    archived: bool,
}

const BOOK_SQL: &str =
    "SELECT b.id,b.source_url,b.title,b.author,b.year,b.translator,b.genre,b.description,
    b.cover IS NOT NULL,b.state,b.error,b.total_pages,b.project_id,b.updated,
    (SELECT COUNT(*) FROM library_pages p WHERE p.book_id=b.id),
    (SELECT COALESCE(SUM(chars),0) FROM library_pages p WHERE p.book_id=b.id), b.archived
    FROM library_books b";

fn book_row(row: &Row) -> rusqlite::Result<LibraryBook> {
    Ok(LibraryBook {
        id: row.get(0)?,
        source_url: row.get(1)?,
        title: row.get(2)?,
        author: row.get(3)?,
        year: row.get(4)?,
        translator: row.get(5)?,
        genre: row.get(6)?,
        description: row.get(7)?,
        has_cover: row.get(8)?,
        state: row.get(9)?,
        error: row.get(10)?,
        total_pages: row.get(11)?,
        project_id: row.get(12)?,
        updated: row.get(13)?,
        pages_done: row.get(14)?,
        chars: row.get(15)?,
        archived: row.get(16)?,
    })
}

fn find_book(conn: &Connection, id: i64) -> Result<LibraryBook> {
    conn.query_row(&format!("{BOOK_SQL} WHERE b.id=?1"), [id], book_row)
        .optional()?
        .context("Book not found")
}

async fn library(State(app): State<Arc<App>>) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    let mut statement = conn
        .prepare(&format!("{BOOK_SQL} ORDER BY b.created DESC,b.id DESC"))
        .context("Reading library")?;
    let books = statement
        .query_map([], book_row)
        .context("Reading library")?
        .collect::<rusqlite::Result<Vec<_>>>()
        .context("Reading library")?;
    Ok(Json(json!({"books":books})))
}

/// Accept only the site's public book detail or reader URLs. All subsequent requests
/// are constructed on the fixed HTTPS origin.
fn source(input: &str) -> Result<(i64, String)> {
    let url = Url::parse(input.trim()).context("Enter a UABooks book or reader URL")?;
    if url.scheme() != "https"
        || !matches!(url.host_str(), Some("uabooks.net" | "www.uabooks.net"))
        || !url.username().is_empty()
        || url.password().is_some()
        || url.port_or_known_default() != Some(443)
    {
        bail!("Use a public HTTPS book URL from uabooks.net");
    }
    let parts: Vec<_> = url.path().trim_matches('/').split('/').collect();
    let (book, path) = match parts.as_slice() {
        [file] if file.ends_with(".html") => {
            let (id, slug) = file
                .split_once('-')
                .context("Enter a UABooks book detail URL")?;
            if slug.len() <= 5 {
                bail!("Invalid book title in the URL");
            }
            (id, format!("/{file}"))
        }
        ["reader", id] | ["reader", id, "page", _] => (*id, format!("/reader/{id}/")),
        _ => bail!("Enter a UABooks book detail or reader URL"),
    };
    let id: i64 = book.parse().context("Invalid book ID")?;
    if !(1..=i32::MAX as i64).contains(&id) {
        bail!("Invalid book ID");
    }
    Ok((id, format!("{SITE}{path}")))
}

#[derive(Deserialize)]
struct CrawlInput {
    url: String,
}

async fn enqueue(
    State(app): State<Arc<App>>,
    Json(input): Json<CrawlInput>,
) -> ApiResult<Json<Value>> {
    let (id, url) = source(&input.url)?;
    let conn = app.db.lock()?;
    conn.execute(
        "INSERT INTO library_books(id,source_url,created,updated) VALUES(?1,?2,?3,?3)
        ON CONFLICT(id) DO NOTHING",
        params![id, url, now()],
    )
    .context("Adding book")?;
    Ok(Json(json!({"book":find_book(&conn,id)?})))
}

async fn change_state(app: &App, id: i64, resume: bool) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    let book = find_book(&conn, id)?;
    if resume && book.archived {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "Restore the book before resuming the download".into(),
        ));
    }
    let state = match (resume, book.state.as_str()) {
        (true, "paused" | "failed") => "queued",
        (false, "queued" | "crawling") => "paused",
        _ => return Ok(Json(json!({"book":book}))),
    };
    conn.execute(
        "UPDATE library_books SET state=?2,error=NULL,updated=?3 WHERE id=?1",
        params![id, state, now()],
    )
    .context("Updating crawl")?;
    Ok(Json(json!({"book":find_book(&conn,id)?})))
}

async fn pause(State(app): State<Arc<App>>, Path(id): Path<i64>) -> ApiResult<Json<Value>> {
    change_state(&app, id, false).await
}
async fn resume(State(app): State<Arc<App>>, Path(id): Path<i64>) -> ApiResult<Json<Value>> {
    change_state(&app, id, true).await
}

#[derive(Deserialize)]
struct LibraryMetadata {
    title: String,
    author: String,
}

async fn metadata(
    State(app): State<Arc<App>>,
    Path(id): Path<i64>,
    Json(input): Json<LibraryMetadata>,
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
    let book = find_book(&conn, id)?;
    if book.archived || matches!(book.state.as_str(), "queued" | "crawling") {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "Pause the download or restore the book before editing".into(),
        ));
    }
    conn.execute(
        "UPDATE library_books SET title=?2,author=?3,updated=?4 WHERE id=?1",
        params![id, title, author, now()],
    )
    .context("Updating book details")?;
    Ok(Json(json!({"book":find_book(&conn,id)?})))
}

#[derive(Deserialize)]
struct ArchiveInput {
    archived: bool,
}

async fn archive(
    State(app): State<Arc<App>>,
    Path(id): Path<i64>,
    Json(input): Json<ArchiveInput>,
) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    let _ = find_book(&conn, id)?;
    conn.execute("UPDATE library_books SET archived=?2,state=CASE WHEN ?2 AND state IN ('queued','crawling') THEN 'paused' ELSE state END,updated=?3 WHERE id=?1",params![id,input.archived,now()]).context("Updating book archive")?;
    Ok(Json(json!({"book":find_book(&conn,id)?})))
}

#[derive(Debug, PartialEq, Eq)]
enum RemoveOutcome {
    Removed,
    NotFound,
    LinkedProject,
}

/// Delete a book and its downloaded pages in one transaction. A book linked to
/// a Studio project (`project_id` set) is refused: the project holds rendered
/// work and must be removed from the Studio first.
fn remove_book(conn: &mut Connection, id: i64) -> Result<RemoveOutcome> {
    let tx = conn.transaction().context("Removing book")?;
    let project = tx
        .query_row(
            "SELECT project_id FROM library_books WHERE id=?1",
            [id],
            |r| r.get::<_, Option<String>>(0),
        )
        .optional()
        .context("Removing book")?;
    let Some(project) = project else {
        return Ok(RemoveOutcome::NotFound);
    };
    if project.is_some() {
        return Ok(RemoveOutcome::LinkedProject);
    }
    tx.execute("DELETE FROM library_pages WHERE book_id=?1", [id])
        .context("Removing book pages")?;
    tx.execute("DELETE FROM library_books WHERE id=?1", [id])
        .context("Removing book")?;
    tx.commit().context("Removing book")?;
    Ok(RemoveOutcome::Removed)
}

async fn remove(State(app): State<Arc<App>>, Path(id): Path<i64>) -> ApiResult<Json<Value>> {
    let mut conn = app.db.lock()?;
    match remove_book(&mut conn, id)? {
        RemoveOutcome::Removed => Ok(Json(json!({"ok":true,"id":id}))),
        RemoveOutcome::NotFound => Err(ApiError(StatusCode::NOT_FOUND, "Book not found".into())),
        RemoveOutcome::LinkedProject => Err(ApiError(
            StatusCode::CONFLICT,
            "Remove the linked Studio project before removing this book".into(),
        )),
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
struct Block {
    kind: String,
    text: String,
}

#[derive(Serialize, Deserialize)]
struct Heading {
    page: i64,
    block: usize,
    title: String,
}

fn tidy(value: &str) -> String {
    value.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn bounded(text: &str, max: usize) -> String {
    tidy(text).chars().take(max).collect()
}

/// Preserve visible paragraph order, keep chapter headings, and descend through
/// wrapper elements without counting their text a second time.
fn collect_blocks(node: &NodeRef<'_>, output: &mut Vec<Block>) {
    let name = node.node_name().map(|n| n.to_string()).unwrap_or_default();
    if matches!(
        name.as_str(),
        "script" | "style" | "noscript" | "iframe" | "nav" | "footer" | "br" | "hr" | "img" | "svg"
    ) || node.attr("hidden").is_some()
        || node.attr("aria-hidden").as_deref() == Some("true")
        || node.is_comment()
    {
        return;
    }
    let kind = match name.as_str() {
        "h1" | "h2" | "h3" => Some("heading"),
        "h4" | "h5" | "h6" => Some("subheading"),
        "p" | "blockquote" | "li" | "pre" => Some("paragraph"),
        _ if node.is_text() => Some("paragraph"),
        _ => None,
    };
    if let Some(kind) = kind {
        let text = node
            .formatted_text()
            .lines()
            .map(tidy)
            .filter(|line| !line.is_empty())
            .collect::<Vec<_>>()
            .join("\n");
        if !text.is_empty() {
            output.push(Block {
                kind: kind.into(),
                text,
            });
        }
    } else {
        for child in node.children() {
            collect_blocks(&child, output);
        }
    }
}

fn parse_reader(html: &str, id: i64, page: i64) -> Result<(i64, Vec<Block>)> {
    let doc = Document::from(html);
    let wrapper = doc.select_single(".book-ajax-content");
    if wrapper.attr("data-id").and_then(|v| v.parse::<i64>().ok()) != Some(id) {
        bail!("Reader did not return the requested book");
    }
    let content = wrapper.select_single(".book-content");
    if content
        .attr("data-page")
        .and_then(|v| v.parse::<i64>().ok())
        != Some(page)
    {
        bail!("Reader returned the wrong page (expected {page})");
    }
    let total = content
        .attr("data-totalpages")
        .and_then(|v| v.parse::<i64>().ok())
        .context("Reader page count is missing")?;
    if !(1..=MAX_PAGES).contains(&total) || page > total {
        bail!("Unsupported book page count");
    }
    content
        .select("script,style,noscript,iframe,[hidden],[aria-hidden='true']")
        .remove();
    let mut blocks = Vec::new();
    for node in content.nodes() {
        for child in node.children() {
            collect_blocks(&child, &mut blocks);
        }
    }
    if blocks.is_empty() {
        bail!("Reader page {page} contains no text");
    }
    Ok((total, blocks))
}

struct Metadata {
    title: String,
    author: String,
    year: String,
    translator: String,
    genre: String,
    description: String,
}

fn parse_metadata(html: &str, id: i64) -> Result<Metadata> {
    let doc = Document::from(html);
    let reader = doc
        .select_single(".book-open a")
        .attr("href")
        .context("Book reader link is missing")?;
    let (actual, _) = source(Url::parse(SITE)?.join(reader.as_ref())?.as_str())?;
    if actual != id {
        bail!("Book detail points to a different reader");
    }
    let title = bounded(doc.select_single(".inner-page__title").text().as_ref(), 300);
    let author = bounded(
        doc.select_single(".inner-page__author-line")
            .text()
            .as_ref(),
        300,
    );
    if title.is_empty() {
        bail!("Book title is missing");
    }
    let mut metadata = Metadata {
        title,
        author,
        year: String::new(),
        translator: String::new(),
        genre: String::new(),
        description: bounded(
            doc.select_single(".inner-page__desc .inner-page__text")
                .formatted_text()
                .as_ref(),
            3000,
        ),
    };
    for item in doc.select(".inner-page__meta-item").iter() {
        let label = tidy(
            item.select_single(".inner-page__meta-label")
                .text()
                .as_ref(),
        );
        let value = bounded(
            item.select_single(".inner-page__meta-value")
                .text()
                .as_ref(),
            300,
        );
        match label.as_str() {
            "Рік" => metadata.year = value,
            "Переклад" => metadata.translator = value,
            "Жанр" => metadata.genre = value,
            _ => {}
        }
    }
    Ok(metadata)
}

async fn site_client() -> Result<Client> {
    crate::article::client_for(&mut Url::parse(SITE)?).await
}

async fn fetch(client: &Client, url: &str, limit: usize) -> Result<(String, Vec<u8>)> {
    let mut response = client
        .get(url)
        .header(header::ACCEPT_ENCODING, "identity")
        .send()
        .await
        .map_err(reqwest::Error::without_url)
        .context("UABooks could not be reached")?;
    if !response.status().is_success() {
        bail!("UABooks returned HTTP {}", response.status().as_u16());
    }
    let content_type = response
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .split(';')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    if response
        .content_length()
        .is_some_and(|size| size > limit as u64)
    {
        bail!("UABooks response exceeds size limit");
    }
    let mut body = Vec::new();
    while let Some(chunk) = response
        .chunk()
        .await
        .map_err(reqwest::Error::without_url)?
    {
        if chunk.len() > limit - body.len() {
            bail!("UABooks response exceeds size limit");
        }
        body.extend_from_slice(&chunk);
    }
    Ok((content_type, body))
}

async fn html(client: &Client, url: &str) -> Result<String> {
    let (kind, body) = fetch(client, url, MAX_HTML).await?;
    if !matches!(kind.as_str(), "text/html" | "application/xhtml+xml") {
        bail!("UABooks returned unexpected content");
    }
    String::from_utf8(body).context("UABooks returned invalid UTF-8")
}

/// Accept an image only when its declared content type matches its magic
/// bytes; used for book covers and catalog posters alike.
fn sniffed_image(kind: &str, bytes: &[u8]) -> bool {
    match kind {
        "image/jpeg" => bytes.starts_with(&[0xff, 0xd8, 0xff]),
        "image/png" => bytes.starts_with(b"\x89PNG\r\n\x1a\n"),
        "image/webp" => bytes.starts_with(b"RIFF") && bytes.get(8..12) == Some(b"WEBP"),
        _ => false,
    }
}

async fn reader_html(client: &Client, id: i64, page: i64) -> Result<String> {
    let url = if page == 1 {
        format!("{SITE}/reader/{id}/")
    } else {
        format!("{SITE}/reader/{id}/page/{page}/")
    };
    let mut error = anyhow::anyhow!("Cannot read page {page}");
    for attempt in 0..3 {
        match html(client, &url).await {
            Ok(text) => return Ok(text),
            Err(e) => error = e,
        }
        if attempt < 2 {
            sleep(Duration::from_secs(1 + attempt)).await;
        }
    }
    Err(error.context(format!("Could not download page {page}")))
}

fn is_crawling(app: &App, id: i64) -> Result<bool> {
    Ok(find_book(&*app.db.lock()?, id)?.state == "crawling")
}

fn store_page(app: &App, id: i64, page: i64, total: i64, blocks: Vec<Block>) -> Result<bool> {
    let mut conn = app.db.lock()?;
    let tx = conn.transaction()?;
    let book = find_book(&tx, id)?;
    if book.state != "crawling" {
        return Ok(false);
    }
    if book.total_pages != 0 && book.total_pages != total {
        bail!("Reader page count changed during crawl");
    }
    let chars = blocks.iter().map(|b| b.text.chars().count()).sum::<usize>();
    let existing: Option<i64> = tx
        .query_row(
            "SELECT chars FROM library_pages WHERE book_id=?1 AND page=?2",
            params![id, page],
            |r| r.get(0),
        )
        .optional()?;
    if book.chars as usize - existing.unwrap_or(0) as usize + chars > MAX_BOOK {
        bail!("Book exceeds the Studio's 2,000,000-character limit");
    }
    let headings = blocks
        .iter()
        .enumerate()
        .filter(|(_, b)| b.kind == "heading")
        .map(|(index, b)| Heading {
            page,
            block: index,
            title: bounded(&b.text, 300),
        })
        .collect::<Vec<_>>();
    tx.execute("INSERT INTO library_pages(book_id,page,blocks,headings,chars) VALUES(?1,?2,?3,?4,?5)
        ON CONFLICT(book_id,page) DO UPDATE SET blocks=excluded.blocks,headings=excluded.headings,chars=excluded.chars",
        params![id,page,serde_json::to_string(&blocks)?,serde_json::to_string(&headings)?,chars])?;
    tx.execute(
        "UPDATE library_books SET total_pages=?2,updated=?3 WHERE id=?1",
        params![id, total, now()],
    )?;
    tx.commit()?;
    Ok(true)
}

async fn crawl(app: &App, id: i64) -> Result<()> {
    let client = site_client().await?;
    let book = find_book(&*app.db.lock()?, id)?;
    if book.title.is_empty() || book.total_pages == 0 {
        let first = reader_html(&client, id, 1).await?;
        let canonical = {
            let doc = Document::from(first.as_str());
            doc.select_single("link[rel='canonical']")
                .attr("href")
                .map(|v| v.to_string())
                .context("Reader canonical book URL is missing")?
        };
        let (actual, detail_url) = source(&canonical)?;
        if actual != id || !detail_url.ends_with(".html") {
            bail!("Reader canonical URL is invalid");
        }
        let metadata = parse_metadata(&html(&client, &detail_url).await?, id)?;
        let image = fetch(&client, &format!("{SITE}/posters/{id}.jpg"), MAX_COVER)
            .await
            .ok()
            .filter(|(kind, bytes)| sniffed_image(kind, bytes));
        let (total, blocks) = parse_reader(&first, id, 1)?;
        {
            let conn = app.db.lock()?;
            conn.execute("UPDATE library_books SET source_url=?2,title=?3,author=?4,year=?5,translator=?6,genre=?7,
                 description=?8,cover=?9,cover_type=?10,updated=?11 WHERE id=?1 AND state='crawling'",
                params![id,detail_url,metadata.title,metadata.author,metadata.year,metadata.translator,metadata.genre,
                    metadata.description,image.as_ref().map(|(_,b)|b),image.as_ref().map(|(kind,_)|kind),now()])?;
        }
        if !store_page(app, id, 1, total, blocks)? {
            return Ok(());
        }
    }
    let total = find_book(&*app.db.lock()?, id)?.total_pages;
    for page in 1..=total {
        if !is_crawling(app, id)? {
            return Ok(());
        }
        let exists = app.db.lock()?.query_row(
            "SELECT EXISTS(SELECT 1 FROM library_pages WHERE book_id=?1 AND page=?2)",
            params![id, page],
            |r| r.get::<_, bool>(0),
        )?;
        if exists {
            continue;
        }
        sleep(PAGE_DELAY).await;
        if !is_crawling(app, id)? {
            return Ok(());
        }
        let (actual, blocks) = parse_reader(&reader_html(&client, id, page).await?, id, page)?;
        if !store_page(app, id, page, actual, blocks)? {
            return Ok(());
        }
    }
    let conn = app.db.lock()?;
    let complete = find_book(&conn, id)?;
    if complete.pages_done != complete.total_pages {
        bail!("Book has missing reader pages");
    }
    conn.execute("UPDATE library_books SET state='ready',error=NULL,updated=?2 WHERE id=?1 AND state='crawling'",params![id,now()])?;
    Ok(())
}

fn claim(app: &App) -> Result<Option<i64>> {
    let conn = app.db.lock()?;
    let id = conn
        .query_row(
            "SELECT id FROM library_books WHERE state='queued' AND NOT archived ORDER BY created,id LIMIT 1",
            [],
            |r| r.get::<_, i64>(0),
        )
        .optional()?;
    if let Some(id) = id {
        conn.execute(
            "UPDATE library_books SET state='crawling',error=NULL,updated=?2 WHERE id=?1",
            params![id, now()],
        )?;
    }
    Ok(id)
}

pub async fn run(app: Arc<App>) {
    loop {
        match claim(&app) {
            Ok(Some(id)) => {
                if let Err(error) = crawl(&app, id).await {
                    tracing::warn!(book=id,%error,"Book crawl stopped");
                    if let Ok(conn) = app.db.lock() {
                        let _=conn.execute("UPDATE library_books SET state='failed',error=?2,updated=?3 WHERE id=?1 AND state='crawling'",
                            params![id,error.to_string(),now()]);
                    }
                }
            }
            Ok(None) => sleep(Duration::from_secs(1)).await,
            Err(error) => {
                tracing::warn!(%error,"Book crawler database unavailable");
                sleep(Duration::from_secs(3)).await;
            }
        }
    }
}

async fn detail(State(app): State<Arc<App>>, Path(id): Path<i64>) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    let book = find_book(&conn, id)?;
    let mut stmt = conn
        .prepare(
            "SELECT headings FROM library_pages WHERE book_id=?1 AND headings!='[]' ORDER BY page",
        )
        .context("Reading chapter index")?;
    let rows = stmt
        .query_map([id], |r| r.get::<_, String>(0))
        .context("Reading chapter index")?
        .collect::<rusqlite::Result<Vec<_>>>()
        .context("Reading chapter index")?;
    let mut headings = Vec::<Heading>::new();
    for row in rows {
        headings
            .extend(serde_json::from_str::<Vec<Heading>>(&row).context("Reading chapter index")?);
    }
    Ok(Json(json!({"book":book,"headings":headings})))
}

async fn reader_page(
    State(app): State<Arc<App>>,
    Path((id, page)): Path<(i64, i64)>,
) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    let book = find_book(&conn, id)?;
    let raw: Option<String> = conn
        .query_row(
            "SELECT blocks FROM library_pages WHERE book_id=?1 AND page=?2",
            params![id, page],
            |r| r.get(0),
        )
        .optional()
        .context("Reading book page")?;
    let blocks: Vec<Block> = serde_json::from_str(&raw.ok_or_else(|| {
        ApiError(
            StatusCode::NOT_FOUND,
            "Page has not been downloaded yet".into(),
        )
    })?)
    .context("Reading book page")?;
    Ok(Json(
        json!({"book_id":id,"page":page,"total_pages":book.total_pages,"pages_done":book.pages_done,"blocks":blocks}),
    ))
}

async fn cover(State(app): State<Arc<App>>, Path(id): Path<i64>) -> ApiResult<Response> {
    let conn = app.db.lock()?;
    let image = conn
        .query_row(
            "SELECT cover_type,cover FROM library_books WHERE id=?1 AND cover IS NOT NULL",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, Vec<u8>>(1)?)),
        )
        .optional()
        .context("Reading cover")?;
    match image {
        Some((kind, bytes)) => Ok(([(header::CONTENT_TYPE, kind)], bytes).into_response()),
        None => Err(ApiError(StatusCode::NOT_FOUND, "Cover unavailable".into())),
    }
}

/// Bounded cache for proxied catalog posters: every console response carries
/// `Cache-Control: no-store` and the catalog re-renders often, so without a
/// cache each row render would refetch the remote image. Cleared wholesale
/// when either bound is reached.
const POSTER_CACHE_ITEMS: usize = 200;
const POSTER_CACHE_BYTES: usize = 32 * 1024 * 1024;

type PosterCache = HashMap<i64, (String, Vec<u8>)>;

static POSTER_CACHE: OnceLock<Mutex<PosterCache>> = OnceLock::new();

fn poster_cache() -> &'static Mutex<PosterCache> {
    POSTER_CACHE.get_or_init(Default::default)
}

/// Same-origin proxy for catalog posters. The console CSP is `img-src 'self'`,
/// so the remote poster URLs cannot be hotlinked; this route fetches only the
/// validated `{SITE}/posters/{id}.jpg` pattern (the same one `crawl` uses for
/// covers) from the fixed origin and re-serves it to the admin UI.
async fn catalog_poster(Path(id): Path<i64>) -> ApiResult<Response> {
    if !(1..=i32::MAX as i64).contains(&id) {
        return Err(ApiError(StatusCode::NOT_FOUND, "Poster unavailable".into()));
    }
    if let Some((kind, bytes)) = poster_cache()
        .lock()
        .ok()
        .and_then(|cache| cache.get(&id).cloned())
    {
        return Ok(([(header::CONTENT_TYPE, kind)], bytes).into_response());
    }
    let client = site_client().await?;
    let (kind, bytes) = fetch(&client, &format!("{SITE}/posters/{id}.jpg"), MAX_COVER).await?;
    if !sniffed_image(&kind, &bytes) {
        return Err(ApiError(StatusCode::NOT_FOUND, "Poster unavailable".into()));
    }
    if let Ok(mut cache) = poster_cache().lock() {
        let buffered: usize = cache.values().map(|(_, bytes)| bytes.len()).sum();
        if cache.len() >= POSTER_CACHE_ITEMS || buffered + bytes.len() > POSTER_CACHE_BYTES {
            cache.clear();
        }
        cache.insert(id, (kind.clone(), bytes.clone()));
    }
    Ok(([(header::CONTENT_TYPE, kind)], bytes).into_response())
}

fn chapters(pages: impl IntoIterator<Item = Vec<Block>>) -> Vec<ChapterInput> {
    let mut chapters = Vec::new();
    let mut title = "Початок".to_string();
    let mut paragraphs = Vec::new();
    for page in pages {
        for block in page {
            // h1-h3 ("heading") and h4-h6 ("subheading") both start a new
            // chapter. The heading text is structural: it becomes the chapter
            // title and is never pushed into the chapter text, so headings are
            // not synthesized as narrator clips.
            if block.kind == "heading" || block.kind == "subheading" {
                if !paragraphs.is_empty() {
                    chapters.push(ChapterInput {
                        title,
                        text: paragraphs.join("\n\n"),
                    });
                    paragraphs.clear();
                }
                title = if block.text.chars().all(|c| c.is_ascii_digit()) {
                    format!("Розділ {}", block.text)
                } else {
                    bounded(&block.text, 300)
                };
                continue;
            }
            paragraphs.push(block.text);
        }
    }
    if !paragraphs.is_empty() {
        chapters.push(ChapterInput {
            title,
            text: paragraphs.join("\n\n"),
        });
    }
    chapters
}

async fn create_project(
    State(app): State<Arc<App>>,
    Path(id): Path<i64>,
) -> ApiResult<Json<Value>> {
    let prefs = crate::cluster::default_prefs(&app);
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Creating audiobook project")?;
    let book = find_book(&tx, id)?;
    if let Some(project) = book.project_id {
        return Ok(Json(json!({"id":project,"existing":true})));
    }
    if book.archived || book.state != "ready" || book.pages_done != book.total_pages {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "Finish downloading the book before creating its audiobook".into(),
        ));
    }
    let pages = {
        let mut stmt = tx
            .prepare("SELECT blocks FROM library_pages WHERE book_id=?1 ORDER BY page")
            .context("Reading book pages")?;
        let raws = stmt
            .query_map([id], |r| r.get::<_, String>(0))
            .context("Reading book pages")?
            .collect::<rusqlite::Result<Vec<_>>>()
            .context("Reading book pages")?;
        raws.iter()
            .map(|raw| serde_json::from_str::<Vec<Block>>(raw))
            .collect::<serde_json::Result<Vec<_>>>()
            .context("Reading book pages")?
    };
    let project = add_book_in_tx(
        &tx,
        Book {
            title: book.title,
            author: book.author,
            chapters: chapters(pages),
        },
        app.cfg.max_chars,
        &prefs,
    )?;
    tx.execute(
        "UPDATE library_books SET project_id=?2,updated=?3 WHERE id=?1",
        params![id, project, now()],
    )
    .context("Linking audiobook project")?;
    tx.commit().context("Creating audiobook project")?;
    Ok(Json(json!({"id":project,"existing":false})))
}

#[derive(Deserialize)]
struct CatalogQuery {
    page: Option<i64>,
}

/// Poster URL for a catalog card. Cards embed their poster as
/// `<img src="/posters/{id}.jpg">` inside `.movie-item__img` (verified against
/// the live catalog HTML) — the same URL pattern `crawl` fetches for book
/// covers. Because the console CSP is `img-src 'self'`, remote images may not
/// be hotlinked, so instead of the remote URL the payload carries the
/// same-origin proxy route `/api/books/catalog/poster/{id}`, which fetches
/// only that validated pattern from the fixed SITE origin. Cards whose img is
/// missing or points at a different poster get no URL and the UI renders a
/// placeholder.
fn poster_proxy_url(card: &Selection<'_>, id: i64) -> Option<String> {
    let expected = format!("/posters/{id}.jpg");
    card.select_single(".movie-item__img img")
        .attr("src")
        .filter(|src| src.as_ref() == expected.as_str())
        .map(|_| format!("/api/books/catalog/poster/{id}"))
}

async fn catalog(
    State(app): State<Arc<App>>,
    Query(query): Query<CatalogQuery>,
) -> ApiResult<Json<Value>> {
    let page = query.page.unwrap_or(1);
    if !(1..=1000).contains(&page) {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Invalid catalog page".into(),
        ));
    }
    let client = site_client().await?;
    let url = if page == 1 {
        format!("{SITE}/")
    } else {
        format!("{SITE}/page/{page}/")
    };
    let source_html = html(&client, &url).await?;
    let doc = Document::from(source_html.as_str());
    let conn = app.db.lock()?;
    let mut items = Vec::new();
    for card in doc.select(".movie-item").iter() {
        let Some(link) = card.select_single("a.movie-item__link").attr("href") else {
            continue;
        };
        let Ok(url) = Url::parse(SITE).and_then(|u| u.join(link.as_ref())) else {
            continue;
        };
        let Ok((id, validated)) = source(url.as_str()) else {
            continue;
        };
        let title = bounded(
            card.select_single(".movie-item__title").text().as_ref(),
            300,
        );
        if title.is_empty() {
            continue;
        }
        let author = bounded(card.select_single(".movie-item__meta").text().as_ref(), 300);
        let saved = conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM library_books WHERE id=?1)",
                [id],
                |r| r.get::<_, bool>(0),
            )
            .context("Reading library")?;
        items.push(json!({"id":id,"url":validated,"title":title,"author":author,"saved":saved,"poster":poster_proxy_url(&card,id)}));
    }
    let next = doc
        .select(&format!(
            "a[href='{SITE}/page/{}/'],a[href='/page/{}/']",
            page + 1,
            page + 1
        ))
        .exists();
    Ok(Json(json!({"items":items,"page":page,"has_next":next})))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn public_book_urls_and_chapter_boundaries() {
        assert_eq!(
            source("https://uabooks.net/550-sad-kistok.html").unwrap().0,
            550
        );
        assert_eq!(
            source("https://uabooks.net/reader/550/page/2/").unwrap().0,
            550
        );
        assert!(source("https://uabooks.net.evil.example/550-book.html").is_err());
        assert!(source("https://uabooks.net:8080/550-book.html").is_err());
        let page1 = r#"<div class="book-ajax-content" data-id="550"><div class="book-content"
            data-totalPages="2" data-page="1"><p>Передмова <em>автора.</em></p><h1>1</h1><h5>Вечір</h5><p>Перший абзац.</p></div></div>"#;
        let page2 = r#"<div class="book-ajax-content" data-id="550"><div class="book-content"
            data-totalPages="2" data-page="2"><p>Продовження.</p><h1>2</h1><p>Фінал.</p></div></div>"#;
        let (total, one) = parse_reader(page1, 550, 1).unwrap();
        let (_, two) = parse_reader(page2, 550, 2).unwrap();
        assert_eq!(total, 2);
        assert!(parse_reader(page2, 550, 1).is_err());
        let result = chapters([one, two]);
        assert_eq!(result.len(), 3);
        assert_eq!(result[0].title, "Початок");
        assert_eq!(result[0].text, "Передмова автора.");
        // The h5 subheading starts its own chapter; the empty "Розділ 1"
        // chapter (no paragraphs between the h1 and the h5) is dropped.
        assert_eq!(result[1].title, "Вечір");
        assert!(result[1].text.contains("Перший абзац."));
        assert!(result[1].text.contains("Продовження."));
        assert!(!result[1].text.contains("Вечір"));
        assert_eq!(result[2].title, "Розділ 2");
        // Heading text (including the digit "2") is never synthesized.
        assert_eq!(result[2].text, "Фінал.");
    }

    #[test]
    fn subheadings_start_chapters_and_headings_are_never_synthesized() {
        let page = r#"<div class="book-ajax-content" data-id="550"><div class="book-content"
            data-totalPages="1" data-page="1"><p>Присвята.</p><h4>ЩОДЕННИК РОУЗ</h4><p>Перший запис.</p><h6>ФЕРН</h6><p>Другий запис.</p></div></div>"#;
        let (_, blocks) = parse_reader(page, 550, 1).unwrap();
        let result = chapters([blocks]);
        assert_eq!(result.len(), 3);
        assert_eq!(result[0].title, "Початок");
        assert_eq!(result[0].text, "Присвята.");
        assert_eq!(result[1].title, "ЩОДЕННИК РОУЗ");
        assert_eq!(result[1].text, "Перший запис.");
        assert_eq!(result[2].title, "ФЕРН");
        assert_eq!(result[2].text, "Другий запис.");
        for chapter in &result {
            assert!(!chapter.text.contains("ЩОДЕННИК"));
            assert!(!chapter.text.contains("ФЕРН"));
        }
    }

    #[test]
    fn consecutive_headings_drop_the_empty_chapter() {
        let page = r#"<div class="book-ajax-content" data-id="550"><div class="book-content"
            data-totalPages="1" data-page="1"><h2>Частина I</h2><h3>Розділ 1</h3><p>Текст.</p></div></div>"#;
        let (_, blocks) = parse_reader(page, 550, 1).unwrap();
        let result = chapters([blocks]);
        assert_eq!(result.len(), 1);
        assert_eq!(result[0].title, "Розділ 1");
        assert_eq!(result[0].text, "Текст.");
    }

    fn book_db() -> Connection {
        let conn = Connection::open_in_memory().expect("in-memory database");
        // Match the production connection (db.rs): foreign keys enforced, and
        // the Studio schema present because library_books.project_id
        // references studio_projects(id).
        conn.execute_batch("PRAGMA foreign_keys=ON")
            .expect("foreign keys");
        init(&conn).expect("books schema");
        crate::studio::init(&conn).expect("studio schema");
        conn
    }

    fn insert_library_book(conn: &Connection, id: i64, project_id: Option<&str>) {
        if let Some(project) = project_id {
            conn.execute(
                "INSERT INTO studio_projects(id,title,author,created,updated)
                 VALUES(?1,'Title','Author',1,1)",
                [project],
            )
            .expect("studio project");
        }
        conn.execute(
            "INSERT INTO library_books(id,source_url,project_id,created,updated)
             VALUES(?1,'https://uabooks.net/550-sad-kistok.html',?2,1,1)",
            params![id, project_id],
        )
        .expect("library book");
    }

    fn insert_library_page(conn: &Connection, book_id: i64, page: i64) {
        conn.execute(
            "INSERT INTO library_pages(book_id,page,blocks,headings,chars)
             VALUES(?1,?2,'[]','[]',0)",
            params![book_id, page],
        )
        .expect("library page");
    }

    fn row_count(conn: &Connection, sql: &str) -> i64 {
        conn.query_row(sql, [], |r| r.get(0)).expect("row count")
    }

    #[test]
    fn remove_book_deletes_the_book_and_its_pages() {
        let mut conn = book_db();
        insert_library_book(&conn, 550, None);
        insert_library_page(&conn, 550, 1);
        insert_library_page(&conn, 550, 2);
        assert_eq!(
            remove_book(&mut conn, 550).expect("remove book"),
            RemoveOutcome::Removed
        );
        assert_eq!(
            row_count(&conn, "SELECT COUNT(*) FROM library_books WHERE id=550"),
            0
        );
        assert_eq!(
            row_count(
                &conn,
                "SELECT COUNT(*) FROM library_pages WHERE book_id=550"
            ),
            0
        );
    }

    #[test]
    fn remove_book_reports_unknown_ids() {
        let mut conn = book_db();
        assert_eq!(
            remove_book(&mut conn, 550).expect("remove book"),
            RemoveOutcome::NotFound
        );
    }

    #[test]
    fn remove_book_refuses_linked_projects_without_deleting() {
        let mut conn = book_db();
        insert_library_book(&conn, 550, Some("project-1"));
        insert_library_page(&conn, 550, 1);
        assert_eq!(
            remove_book(&mut conn, 550).expect("remove book"),
            RemoveOutcome::LinkedProject
        );
        assert_eq!(
            row_count(&conn, "SELECT COUNT(*) FROM library_books WHERE id=550"),
            1
        );
        assert_eq!(
            row_count(
                &conn,
                "SELECT COUNT(*) FROM library_pages WHERE book_id=550"
            ),
            1
        );
    }

    /// Building the router registers every route; axum panics on conflicting
    /// path patterns, so this guards the route table (including the catalog
    /// poster proxy next to the `{id}` parameter routes).
    #[test]
    fn routes_register_without_conflicts() {
        let _ = routes();
    }

    #[test]
    fn catalog_posters_use_the_same_origin_proxy() {
        let doc = Document::from(
            r#"<div class="movie-item"><a class="movie-item__link" href="https://uabooks.net/550-sad-kistok.html"><div class="movie-item__img"><img src="/posters/550.jpg" alt=""></div></a></div>"#,
        );
        let card = doc.select_single(".movie-item");
        assert_eq!(
            poster_proxy_url(&card, 550).as_deref(),
            Some("/api/books/catalog/poster/550")
        );
        // An img pointing at a different poster than the card's book id is
        // refused, as is a card without any img.
        assert!(poster_proxy_url(&card, 551).is_none());
        let bare = Document::from(
            r#"<div class="movie-item"><a class="movie-item__link" href="https://uabooks.net/550-sad-kistok.html"></a></div>"#,
        );
        assert!(poster_proxy_url(&bare.select_single(".movie-item"), 550).is_none());
    }
}
