use crate::{
    article,
    db::{Job, User},
    model::{engine, extension, now, ENGINES, FORMATS},
    progress, App,
};
use anyhow::{bail, Context, Result};
use reqwest::{
    multipart::{Form, Part},
    Body, Client,
};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    path::{Path, PathBuf},
    sync::{atomic::Ordering, Arc},
    time::Duration,
};
use tokio::time::{interval, timeout, Instant, MissedTickBehavior};
use tokio_util::io::ReaderStream;

const MAX_UPLOAD: u64 = 49 * 1024 * 1024;

#[derive(Clone)]
pub struct Telegram {
    client: Client,
    token: String,
    base: String,
}

impl Telegram {
    pub fn new(token: &str, base: &str) -> Result<Self> {
        Ok(Self {
            client: Client::builder()
                .connect_timeout(Duration::from_secs(10))
                .timeout(Duration::from_secs(180))
                .build()?,
            token: token.into(),
            base: base.into(),
        })
    }
    fn url(&self, method: &str) -> String {
        format!("{}/bot{}/{}", self.base, self.token, method)
    }
    async fn result(response: reqwest::Response) -> Result<Value> {
        let value: Value = response.json().await.map_err(reqwest::Error::without_url)?;
        if value["ok"] != true {
            bail!(
                "Telegram API error: {}",
                value["description"].as_str().unwrap_or("Unknown response")
            );
        }
        Ok(value["result"].clone())
    }
    async fn call(&self, method: &str, params: Value) -> Result<Value> {
        let response = self
            .client
            .post(self.url(method))
            .json(&params)
            .send()
            .await
            .map_err(reqwest::Error::without_url)?;
        Self::result(response).await
    }
    async fn message(
        &self,
        chat: i64,
        text: &str,
        keyboard: Option<Vec<Vec<Value>>>,
    ) -> Result<()> {
        let mut params = json!({"chat_id":chat,"text":text});
        if let Some(rows) = keyboard {
            params["reply_markup"] = json!({"inline_keyboard":rows});
        }
        self.call("sendMessage", params).await?;
        Ok(())
    }
    async fn answer(&self, id: &str) -> Result<()> {
        self.call("answerCallbackQuery", json!({"callback_query_id":id}))
            .await?;
        Ok(())
    }
    async fn upload(
        &self,
        chat: i64,
        path: &Path,
        format: &str,
        filename: &str,
        caption: &str,
        source_message_id: Option<i64>,
    ) -> Result<()> {
        let file = tokio::fs::File::open(path).await?;
        let len = file.metadata().await?.len();
        if len > MAX_UPLOAD {
            bail!("Audio part exceeds Telegram upload limit");
        }
        let (method, field, mime) = match format {
            "mp3" => ("sendAudio", "audio", "audio/mpeg"),
            "opus" => ("sendVoice", "voice", "audio/ogg"),
            "m4b" => ("sendDocument", "document", "audio/mp4"),
            _ => ("sendDocument", "document", "audio/wav"),
        };
        let part = Part::stream_with_length(Body::wrap_stream(ReaderStream::new(file)), len)
            .file_name(filename.to_owned())
            .mime_str(mime)?;
        let form = Form::new()
            .text("chat_id", chat.to_string())
            .text("caption", caption.to_owned())
            .part(field, part);
        let form = if let Some(message_id) = source_message_id {
            form.text("reply_parameters", reply_parameters(message_id).to_string())
        } else {
            form
        };
        let form = if format == "mp3" {
            form.text("title", filename.to_owned())
                .text("performer", "Jetson TTS")
        } else {
            form
        };
        let response = self
            .client
            .post(self.url(method))
            .multipart(form)
            .send()
            .await
            .map_err(reqwest::Error::without_url)?;
        Self::result(response).await?;
        Ok(())
    }
    async fn document_text(&self, doc: &Value, max_chars: usize) -> Result<String> {
        let name = doc["file_name"].as_str().unwrap_or("").to_lowercase();
        let mime = doc["mime_type"].as_str().unwrap_or("");
        if !(name.ends_with(".txt") || name.ends_with(".md") || mime == "text/plain") {
            bail!("Upload a UTF-8 .txt or .md file");
        }
        let cap = (max_chars * 4 + 3).min(1_000_000);
        if doc["file_size"].as_u64().unwrap_or(0) > cap as u64 {
            bail!("Text file exceeds the input limit");
        }
        let id = doc["file_id"]
            .as_str()
            .context("Missing document file ID")?;
        let file = self.call("getFile", json!({"file_id":id})).await?;
        let path = file["file_path"]
            .as_str()
            .context("Telegram returned no file path")?;
        if path.starts_with('/') || path.split('/').any(|p| p == "..") {
            bail!("Invalid Telegram file path");
        }
        let mut response = self
            .client
            .get(format!("{}/file/bot{}/{}", self.base, self.token, path))
            .send()
            .await
            .map_err(reqwest::Error::without_url)?;
        if !response.status().is_success() {
            bail!("Could not download text file");
        }
        let mut bytes = Vec::new();
        while let Some(chunk) = response
            .chunk()
            .await
            .map_err(reqwest::Error::without_url)?
        {
            if bytes.len() + chunk.len() > cap {
                bail!("Text file exceeds the input limit");
            }
            bytes.extend_from_slice(&chunk);
        }
        Ok(String::from_utf8(bytes)
            .context("File must use UTF-8 text encoding")?
            .trim_start_matches('\u{feff}')
            .to_owned())
    }
}

fn button(text: &str, data: &str) -> Value {
    json!({"text":text,"callback_data":data})
}

fn reply_parameters(message_id: i64) -> Value {
    json!({"message_id": message_id, "allow_sending_without_reply": true})
}
fn menu(user: &User, welcome: bool) -> (String, Vec<Vec<Value>>) {
    let e = engine(&user.prefs.engine).unwrap_or(&ENGINES[0]);
    let p = &user.prefs;
    let intro = if welcome {
        "🎙 Jetson TTS\n\nПеретворюю текст на аудіо.\n\n💬 Текст і переслані повідомлення\n🌐 Статті за посиланням\n📄 Документи TXT та MD\n🎧 MP3, Opus, WAV та M4B\n⏳ Черга, живий прогрес і час генерації\n\nНадішліть текст або посилання, щоб почати.\n\n⚙️ Поточні налаштування"
    } else {
        "⚙️ Налаштування Jetson TTS"
    };
    let text = format!(
        "{intro}\nРушій — {} · {}\nГолос — {}\nЕмоція — {}\nФормат — {}\nШвидкість — {}×",
        e.name,
        e.backend,
        p.voice,
        p.style,
        p.format.to_uppercase(),
        p.speed
    );
    (
        text,
        vec![
            vec![
                button("🎛 Рушій", "menu:engine"),
                button("🎙 Голос", "menu:voice"),
            ],
            vec![
                button("🎭 Емоція", "menu:style"),
                button("🎧 Формат", "menu:format"),
            ],
            vec![
                button("⏩ Швидкість", "menu:speed"),
                button("📚 Мої завдання", "jobs"),
            ],
            vec![button("📖 Гайд", "guide")],
        ],
    )
}
async fn send_menu(tg: &Telegram, chat: i64, user: &User) -> Result<()> {
    let (text, keys) = menu(user, false);
    tg.message(chat, &text, Some(keys)).await
}

async fn send_start(tg: &Telegram, chat: i64, user: &User) -> Result<()> {
    let (text, keys) = menu(user, true);
    tg.message(chat, &text, Some(keys)).await
}

async fn send_guide(app: &App, tg: &Telegram, chat: i64) -> Result<()> {
    let text = format!("{}\n\n📏 Ліміти\n• {} символів за завдання\n• {} символів на добу\n• Активних завдань на користувача — до {}\n• Збереження готового аудіо — {} год.",
        include_str!("../guide.uk.txt").trim(), app.cfg.max_chars, app.cfg.daily_chars, app.cfg.per_user_limit, app.cfg.retention_hours);
    tg.message(
        chat,
        &text,
        Some(vec![
            vec![
                button("⚙️ Налаштування", "settings"),
                button("📚 Мої завдання", "jobs"),
            ],
            vec![button("🏠 Головне меню", "start")],
        ]),
    )
    .await
}

fn option_menu(app: &App, user: &User, field: &str) -> Result<Vec<Vec<Value>>> {
    let p = &user.prefs;
    let e = engine(&p.engine).context("Unknown engine")?;
    let choices: Vec<(String, String, bool)> = match field {
        "engine" => crate::cluster::engines(app)
            .iter()
            .map(|e| {
                (
                    format!("{} · {}", e.name, e.backend),
                    e.id.clone(),
                    e.id == p.engine,
                )
            })
            .collect(),
        "voice" => e
            .voices
            .iter()
            .map(|v| (v.to_string(), v.to_string(), *v == p.voice))
            .collect(),
        "style" => e
            .styles
            .iter()
            .map(|v| (v.to_string(), v.to_string(), *v == p.style))
            .collect(),
        "format" => FORMATS
            .iter()
            .map(|v| {
                (
                    if *v == "opus" {
                        "Telegram voice (Opus)".into()
                    } else {
                        v.to_uppercase()
                    },
                    v.to_string(),
                    *v == p.format,
                )
            })
            .collect(),
        "speed" => e
            .speeds
            .iter()
            .map(|v| (format!("{v}×"), v.to_string(), *v == p.speed))
            .collect(),
        _ => bail!("Unknown menu"),
    };
    let mut keys: Vec<Vec<Value>> = choices
        .chunks(if field == "engine" { 1 } else { 2 })
        .map(|row| {
            row.iter()
                .map(|(label, value, selected)| {
                    let name = if *selected {
                        format!("✓ {label}")
                    } else {
                        label.clone()
                    };
                    button(&name, &format!("set:{field}:{value}"))
                })
                .collect()
        })
        .collect();
    keys.push(vec![button("↩ Налаштування", "settings")]);
    Ok(keys)
}

fn identity(value: &Value) -> Option<(i64, String, String)> {
    if value["is_bot"] == true {
        return None;
    }
    let id = value["id"].as_i64()?;
    if id <= 0 {
        return None;
    }
    let first = value["first_name"].as_str().unwrap_or("Telegram user");
    let last = value["last_name"].as_str().unwrap_or("");
    Some((
        id,
        format!("{first} {last}").trim().chars().take(150).collect(),
        value["username"]
            .as_str()
            .unwrap_or("")
            .chars()
            .take(64)
            .collect(),
    ))
}

pub async fn poll(app: Arc<App>, tg: Telegram) {
    let commands = json!({"commands":[{"command":"start","description":"Start and choose a speech engine"},{"command":"settings","description":"Engine, voice, emotion, format and speed"},{"command":"url","description":"Read an article from a web link"},{"command":"jobs","description":"Your synthesis jobs"},{"command":"cancel","description":"Cancel an active job"},{"command":"help","description":"How to send text, article links and documents"}]});
    let mut configured = false;
    loop {
        if !configured {
            match tg.call("getMe", json!({})).await {
                Ok(_) => {
                    app.telegram_online.store(true, Ordering::Relaxed);
                    let _ = tg.call("setMyCommands", commands.clone()).await;
                    configured = true;
                }
                Err(error) => {
                    tracing::warn!(%error,"Telegram connection unavailable");
                    app.telegram_online.store(false, Ordering::Relaxed);
                    tokio::time::sleep(Duration::from_secs(10)).await;
                    continue;
                }
            }
        }
        let offset = app
            .db
            .setting("telegram_offset")
            .ok()
            .flatten()
            .and_then(|v| v.parse::<i64>().ok())
            .unwrap_or(0);
        match tg.call("getUpdates",json!({"offset":offset,"timeout":25,"allowed_updates":["message","callback_query"]})).await {
            Ok(updates)=>{
                app.telegram_online.store(true,Ordering::Relaxed);
                if let Some(updates)=updates.as_array(){for update in updates{
                    let Some(update_id)=update["update_id"].as_i64()else{continue};
                    if let Err(error)=handle(&app,&tg,update).await{tracing::warn!(%error,"Telegram update failed");}
                    if let Err(error)=app.db.set_setting("telegram_offset",&(update_id+1).to_string()){tracing::error!(%error,"Failed to save update offset");break;}
                }}
            }
            Err(error)=>{app.telegram_online.store(false,Ordering::Relaxed);tracing::warn!(%error,"Telegram polling failed");configured=false;tokio::time::sleep(Duration::from_secs(5)).await;}
        }
    }
}

/// Refresh Telegram's short-lived typing status while a user's audio is being made or uploaded.
pub async fn activity(app: Arc<App>, tg: Telegram) {
    let mut tick = interval(Duration::from_millis(500));
    tick.set_missed_tick_behavior(MissedTickBehavior::Skip);
    let mut last_attempt = HashMap::<i64, Instant>::new();
    loop {
        tick.tick().await;
        let chats = match app.db.active_telegram_chats() {
            Ok(chats) => chats,
            Err(error) => {
                tracing::debug!(%error, "Could not refresh chat activity");
                continue;
            }
        };
        last_attempt.retain(|chat, _| chats.contains(chat));
        for chat in chats {
            if last_attempt
                .get(&chat)
                .is_some_and(|last| last.elapsed() < Duration::from_secs(4))
            {
                continue;
            }
            last_attempt.insert(chat, Instant::now());
            // An indicator is best-effort; neither synthesis nor audio delivery waits for it.
            if let Ok(Err(error)) = timeout(
                Duration::from_secs(2),
                tg.call("sendChatAction", json!({"chat_id":chat,"action":"typing"})),
            )
            .await
            {
                tracing::debug!(%error, "Telegram typing indicator failed");
            }
        }
    }
}

/// A durable job message is edited in place, independently of synthesis and delivery.
pub async fn progress_updates(app: Arc<App>, tg: Telegram) {
    let mut tick = interval(Duration::from_secs(1));
    tick.set_missed_tick_behavior(MissedTickBehavior::Skip);
    let mut job_due = HashMap::<String, Instant>::new();
    let mut chat_due = HashMap::<i64, Instant>::new();
    loop {
        tick.tick().await;
        let snapshot = match crate::cluster::progress_snapshot(&app) {
            Ok(snapshot) => snapshot,
            Err(error) => {
                tracing::warn!(%error, "Progress snapshot unavailable");
                continue;
            }
        };
        let timestamp = now();
        let estimates = progress::estimates(&snapshot, timestamp);
        job_due.retain(|id, _| {
            snapshot
                .jobs
                .iter()
                .any(|job| &job.id == id && job.status_tracking)
        });
        chat_due.retain(|_, due| *due > Instant::now());
        let mut attempted = 0;
        for job in snapshot.jobs.iter().filter(|job| job.status_tracking) {
            let Some(chat) = job.chat_id else { continue };
            let Some(estimate) = estimates.get(&job.id) else {
                continue;
            };
            let text = progress::text(job, *estimate, timestamp);
            let terminal = progress::terminal(job);
            if let Some(id) = job.status_message_id.filter(|_| job.status_text == text) {
                if terminal {
                    let _ = app.db.record_status(job, id, &text, true);
                }
                continue;
            }
            let instant = Instant::now();
            if job_due.get(&job.id).is_some_and(|due| *due > instant)
                || chat_due.get(&chat).is_some_and(|due| *due > instant)
            {
                continue;
            }
            if attempted >= 10 {
                break;
            }
            attempted += 1;
            // Throttle at both job and chat level, leaving room for commands and audio delivery.
            chat_due.insert(chat, instant + Duration::from_secs(1));
            match timeout(Duration::from_secs(5), update_status(&tg, chat, job, &text)).await {
                Ok(Ok(message_id)) => {
                    job_due.insert(job.id.clone(), Instant::now() + Duration::from_secs(3));
                    if let Err(error) = app.db.record_status(job, message_id, &text, terminal) {
                        tracing::warn!(%error, "Failed to store progress message");
                    }
                }
                Ok(Err(error)) => {
                    let description = error.to_string().to_lowercase();
                    if description.contains("bot was blocked")
                        || description.contains("chat not found")
                        || description.contains("user is deactivated")
                    {
                        let _ = app.db.disable_status(&job.id);
                    } else {
                        job_due.insert(job.id.clone(), Instant::now() + Duration::from_secs(15));
                    }
                    tracing::debug!(%error, "Telegram progress update failed");
                }
                Err(_) => {
                    job_due.insert(job.id.clone(), Instant::now() + Duration::from_secs(15));
                    tracing::debug!("Telegram progress update timed out");
                }
            }
        }
    }
}

async fn update_status(tg: &Telegram, chat: i64, job: &Job, text: &str) -> Result<i64> {
    let keys = job_keyboard(job);
    if let Some(id) = job.status_message_id {
        match tg.call("editMessageText", json!({"chat_id":chat,"message_id":id,"text":text,"parse_mode":"HTML","reply_markup":{"inline_keyboard":keys}})).await {
            Ok(_) => return Ok(id),
            Err(error) => {
                let description = error.to_string().to_lowercase();
                if description.contains("message is not modified") { return Ok(id); }
                if !description.contains("message to edit not found") && !description.contains("message can't be edited") && !description.contains("message_id_invalid") { return Err(error); }
                // A user may delete the progress message; replace it once when editing fails permanently.
            }
        }
    }
    send_job_status(tg, chat, job, text).await?["message_id"]
        .as_i64()
        .context("Telegram returned no message ID")
}

async fn send_job_status(tg: &Telegram, chat: i64, job: &Job, text: &str) -> Result<Value> {
    let mut params = json!({"chat_id":chat,"text":text,"parse_mode":"HTML","reply_markup":{"inline_keyboard":job_keyboard(job)}});
    if let Some(message_id) = job.source_message_id {
        params["reply_parameters"] = reply_parameters(message_id);
    }
    tg.call("sendMessage", params).await
}

fn article_link(message: &Value, text: &str, explicit: bool) -> Option<String> {
    if explicit || article::looks_like_url(text) {
        return Some(text.to_owned());
    }
    // A Telegram text-link can hide its URL behind an article title. Only use it when the
    // whole message is the link so that normal forwarded paragraphs retain their text.
    let raw = message["text"].as_str()?;
    if raw.trim() != text {
        return None;
    }
    let length = raw.encode_utf16().count() as u64;
    message["entities"].as_array()?.iter().find_map(|entity| {
        if entity["offset"].as_u64() != Some(0) || entity["length"].as_u64() != Some(length) {
            return None;
        }
        match entity["type"].as_str()? {
            "text_link" => entity["url"].as_str().map(str::to_owned),
            "url" => Some(raw.to_owned()),
            _ => None,
        }
    })
}

async fn article_error(
    tg: &Telegram,
    chat: i64,
    source: i64,
    status: Option<i64>,
    error: &str,
) -> Result<()> {
    let text = format!("⚠️ Could not read the webpage.\n{error}");
    if let Some(message_id) = status {
        if tg
            .call(
                "editMessageText",
                json!({"chat_id":chat,"message_id":message_id,"text":text}),
            )
            .await
            .is_ok()
        {
            return Ok(());
        }
    }
    tg.call(
        "sendMessage",
        json!({"chat_id":chat,"text":text,"reply_parameters":reply_parameters(source)}),
    )
    .await?;
    Ok(())
}

async fn handle(app: &App, tg: &Telegram, update: &Value) -> Result<()> {
    if let Some(query) = update.get("callback_query") {
        let query_id = query["id"].as_str().context("Callback ID missing")?;
        let _ = tg.answer(query_id).await;
        let Some((id, name, username)) = identity(&query["from"]) else {
            return Ok(());
        };
        let chat = &query["message"]["chat"];
        if chat["type"] != "private" || chat["id"].as_i64() != Some(id) {
            return Ok(());
        }
        let mut user =
            app.db
                .touch_user(id, &name, &username, &crate::cluster::default_prefs(app))?;
        if user.blocked {
            return tg
                .message(id, "Your account is currently blocked.", None)
                .await;
        }
        let data = query["data"].as_str().unwrap_or("");
        if data == "settings" {
            return send_menu(tg, id, &user).await;
        }
        if data == "start" {
            return send_start(tg, id, &user).await;
        }
        if data == "guide" {
            return send_guide(app, tg, id).await;
        }
        if data == "jobs" {
            return show_jobs(app, tg, id).await;
        }
        if let Some(field) = data.strip_prefix("menu:") {
            return tg
                .message(
                    id,
                    &format!("Choose {field}:"),
                    Some(option_menu(app, &user, field)?),
                )
                .await;
        }
        if let Some(rest) = data.strip_prefix("set:") {
            if let Some((field, value)) = rest.split_once(':') {
                if let Err(error) = user.prefs.set(field, value) {
                    return tg.message(id, &error.to_string(), None).await;
                }
                app.db.set_prefs(id, &user.prefs)?;
                return send_menu(tg, id, &user).await;
            }
        }
        if let Some(job) = data.strip_prefix("job:") {
            return show_job(app, tg, id, job).await;
        }
        if let Some(job) = data.strip_prefix("cancel:") {
            let ok = app.db.cancel(job, Some(id))?;
            app.wake.notify_waiters();
            app.delivery_wake.notify_one();
            return tg
                .message(
                    id,
                    if ok {
                        "Cancellation requested."
                    } else {
                        "This job cannot be cancelled."
                    },
                    None,
                )
                .await;
        }
        if let Some(job) = data.strip_prefix("retry:") {
            let message = match app.db.retry(job, Some(id), &app.cfg) {
                Ok(true) => {
                    app.wake.notify_waiters();
                    "Job returned to the queue.".into()
                }
                Ok(false) => "This job cannot be retried.".into(),
                Err(e) => e.to_string(),
            };
            return tg.message(id, &message, None).await;
        }
        if let Some(job) = data.strip_prefix("resend:") {
            let ok = app.db.resend(job, Some(id))?;
            app.delivery_wake.notify_one();
            return tg
                .message(
                    id,
                    if ok {
                        "Audio will be sent again."
                    } else {
                        "Audio is unavailable for resend."
                    },
                    None,
                )
                .await;
        }
        return Ok(());
    }
    let Some(message) = update.get("message") else {
        return Ok(());
    };
    let Some((id, name, username)) = identity(&message["from"]) else {
        return Ok(());
    };
    let chat = &message["chat"];
    if chat["type"] != "private" || chat["id"].as_i64() != Some(id) {
        return Ok(());
    }
    let user = app
        .db
        .touch_user(id, &name, &username, &crate::cluster::default_prefs(app))?;
    if user.blocked {
        return tg
            .message(id, "Your account is currently blocked.", None)
            .await;
    }
    let mut text = message["text"].as_str().unwrap_or("").trim().to_owned();
    let mut explicit_link = false;
    // A forward's text belongs to the synthesis job, even when it contains a bot command.
    // Its outer message sender remains the job owner; forward_origin can identify anyone.
    let forwarded = !message["forward_origin"].is_null() || !message["forward_date"].is_null();
    if !forwarded && text.starts_with('/') {
        let (command, rest) = text.split_once(char::is_whitespace).unwrap_or((&text, ""));
        let command = command.split('@').next().unwrap_or(command);
        match command {
            "/start" => return send_start(tg, id, &user).await,
            "/settings" => return send_menu(tg, id, &user).await,
            "/help" => return send_guide(app, tg, id).await,
            "/jobs" | "/queue" | "/cancel" => return show_jobs(app, tg, id).await,
            "/read" => text = rest.trim().to_owned(),
            "/url" => {
                text = rest.trim().to_owned();
                explicit_link = true;
                if text.is_empty() {
                    return tg
                        .message(id, "Send /url followed by a public article link.", None)
                        .await;
                }
            }
            _ => {
                return tg
                    .message(
                        id,
                        "Use /settings to choose a voice, or send text directly.",
                        None,
                    )
                    .await
            }
        }
    } else if let Some(document) = message.get("document") {
        match tg.document_text(document, app.cfg.max_chars).await {
            Ok(value) => text = value,
            Err(error) => return tg.message(id, &error.to_string(), None).await,
        }
    }
    let message_id = message["message_id"]
        .as_i64()
        .context("Message ID missing")?;
    let source = format!("tg:{id}:{message_id}");
    let mut status = None;
    let link = if message.get("document").is_none() {
        article_link(message, &text, explicit_link)
    } else {
        None
    };
    if let Some(link) = link.as_ref() {
        if app.db.has_source(&source)? {
            return Ok(());
        }
        status = tg.call("sendMessage", json!({"chat_id":id,"text":"🌐 Extracting article text…","reply_parameters":reply_parameters(message_id)}))
            .await.ok().and_then(|result| result["message_id"].as_i64());
        match article::read(link).await {
            Ok(extracted) => text = extracted,
            Err(error) => {
                return article_error(tg, id, message_id, status, &error.to_string()).await
            }
        }
    }
    match app.db.enqueue(
        id,
        Some(id),
        Some(&source),
        status,
        &text,
        &user.prefs,
        &app.cfg,
    ) {
        Ok(_) => {
            app.wake.notify_waiters();
            // The progress loop creates (or updates) the single durable acknowledgement.
            Ok(())
        }
        Err(error) if link.is_some() => {
            article_error(tg, id, message_id, status, &error.to_string()).await
        }
        Err(error) => tg.message(id, &error.to_string(), None).await,
    }
}

async fn show_jobs(app: &App, tg: &Telegram, id: i64) -> Result<()> {
    let jobs = app.db.jobs(Some(id), 10)?;
    if jobs.is_empty() {
        return tg
            .message(
                id,
                "You do not have any synthesis jobs yet. Send text to start.",
                None,
            )
            .await;
    }
    let mut text = "Your recent jobs\n".to_owned();
    let mut keys = Vec::new();
    for job in jobs {
        text.push_str(&format!(
            "\n{} · {} · {}",
            &job.id[..8],
            job.state,
            job.prefs.format.to_uppercase()
        ));
        keys.push(vec![button(
            &format!("{} · {}", &job.id[..8], job.state),
            &format!("job:{}", job.id),
        )]);
    }
    keys.push(vec![button("Settings", "settings")]);
    tg.message(id, &text, Some(keys)).await
}
async fn show_job(app: &App, tg: &Telegram, id: i64, job_id: &str) -> Result<()> {
    let Some(job) = app.db.get_job(job_id)?.filter(|job| job.user_id == id) else {
        return tg.message(id, "Job not found.", None).await;
    };
    let snapshot = crate::cluster::progress_snapshot(app)?;
    let timestamp = now();
    let estimate = progress::estimates(&snapshot, timestamp)
        .get(job_id)
        .copied()
        .unwrap_or_else(|| progress::nonqueued_estimate(&job, timestamp));
    let text = progress::text(&job, estimate, timestamp);
    send_job_status(tg, id, &job, &text).await?;
    Ok(())
}

fn job_keyboard(job: &Job) -> Vec<Vec<Value>> {
    let mut keys = Vec::new();
    if ["queued", "running"].contains(&job.state.as_str()) {
        keys.push(vec![button("🛑 Cancel", &format!("cancel:{}", job.id))]);
    }
    if ["failed", "cancelled"].contains(&job.state.as_str())
        && job.delivery != "expired"
        && !job.text.is_empty()
        && job.synthesis_attempts < 3
    {
        keys.push(vec![button("🔁 Retry job", &format!("retry:{}", job.id))]);
    }
    if job.state == "completed" && job.delivery == "failed" {
        keys.push(vec![button(
            "📤 Resend audio",
            &format!("resend:{}", job.id),
        )]);
    }
    keys.push(vec![
        button("🔄 Refresh", &format!("job:{}", job.id)),
        button("📚 My jobs", "jobs"),
    ]);
    keys
}

pub async fn deliver(app: Arc<App>, tg: Telegram) {
    loop {
        let next = app.db.claim_delivery();
        match next {
            Ok(Some(job)) => {
                let id = job.id.clone();
                match deliver_job(&app, &tg, &job).await {
                    Ok(()) => {
                        let _ = app.db.delivery_done(&id);
                    }
                    Err(error) => {
                        tracing::warn!(%id,%error,"Telegram delivery failed");
                        let _ = app.db.delivery_failed(
                            &id,
                            &error.to_string().chars().take(500).collect::<String>(),
                            job.delivery_attempts,
                        );
                    }
                }
            }
            Ok(None) => {
                tokio::select! {_=app.delivery_wake.notified()=>{},_=tokio::time::sleep(Duration::from_secs(3))=>{}}
            }
            Err(error) => {
                tracing::warn!(%error,"Delivery queue unavailable");
                tokio::time::sleep(Duration::from_secs(3)).await;
            }
        }
    }
}

async fn deliver_job(app: &App, tg: &Telegram, job: &Job) -> Result<()> {
    let chat = job.chat_id.context("Job has no Telegram recipient")?;
    if app.db.get_user(job.user_id)?.is_some_and(|u| u.blocked) {
        bail!("Account blocked");
    }
    if job.state != "completed" {
        let detail = job.error.as_deref().unwrap_or("The job was stopped.");
        return tg
            .message(
                chat,
                &format!("Job {} · {}\n{}", &job.id[..8], job.state, detail),
                Some(vec![vec![button("View job", &format!("job:{}", job.id))]]),
            )
            .await;
    }
    let path = app.cfg.audio_path(&job.id, &job.prefs.format);
    let parts = telegram_parts(app, job, &path).await?;
    for (index, path) in parts.iter().enumerate() {
        if index < job.delivered_parts as usize {
            continue;
        }
        if app.db.get_user(job.user_id)?.is_some_and(|u| u.blocked) {
            bail!("Account blocked");
        }
        let filename = if parts.len() > 1 {
            format!(
                "jetson-{}-{:03}.{}",
                &job.id[..8],
                index + 1,
                extension(&job.prefs.format)
            )
        } else {
            format!("jetson-{}.{}", &job.id[..8], extension(&job.prefs.format))
        };
        let caption = progress::caption(job, index, parts.len());
        tg.upload(
            chat,
            path,
            &job.prefs.format,
            &filename,
            &caption,
            job.source_message_id,
        )
        .await?;
        app.db.mark_part(&job.id, (index + 1) as i64)?;
    }
    Ok(())
}

async fn telegram_parts(app: &App, job: &Job, path: &Path) -> Result<Vec<PathBuf>> {
    let size = tokio::fs::metadata(path).await?.len();
    if size <= MAX_UPLOAD {
        return Ok(vec![path.to_owned()]);
    }
    let folder = app.cfg.job_dir(&job.id).join("telegram-parts");
    let marker = folder.join("ready");
    if !marker.exists() {
        if folder.exists() {
            tokio::fs::remove_dir_all(&folder).await?;
        }
        tokio::fs::create_dir_all(&folder).await?;
        let duration = job.duration.context("Missing audio duration")?;
        let segment = (duration * MAX_UPLOAD as f64 / size as f64 * 0.8).max(1.0);
        let muxer = match job.prefs.format.as_str() {
            "mp3" => "mp3",
            "opus" => "ogg",
            "wav" => "wav",
            "m4b" => "mp4",
            _ => bail!("Unknown audio format"),
        };
        let pattern = folder.join(format!("part-%04d.{}", extension(&job.prefs.format)));
        let result = tokio::process::Command::new(&app.cfg.ffmpeg)
            .args(["-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i"])
            .arg(path)
            .args([
                "-map",
                "0:a:0",
                "-c",
                "copy",
                "-f",
                "segment",
                "-segment_time",
                &segment.to_string(),
                "-segment_format",
                muxer,
                "-reset_timestamps",
                "1",
            ])
            .arg(pattern)
            .kill_on_drop(true)
            .output()
            .await?;
        if !result.status.success() {
            bail!("Splitting audio for Telegram failed");
        }
    }
    let mut reader = tokio::fs::read_dir(&folder).await?;
    let mut files = Vec::new();
    while let Some(item) = reader.next_entry().await? {
        if item.file_name().to_string_lossy().starts_with("part-") {
            if item.metadata().await?.len() > MAX_UPLOAD {
                bail!("One audio segment is too large");
            }
            files.push(item.path());
        }
    }
    files.sort();
    if files.is_empty() {
        bail!("No audio segments were generated");
    }
    tokio::fs::write(marker, b"ok").await?;
    Ok(files)
}
