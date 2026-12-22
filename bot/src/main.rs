mod article;
mod books;
mod cluster;
mod db;
mod model;
mod progress;
mod remote;
mod studio;
mod telegram;
mod web;
mod worker;

use anyhow::Result;
use db::Db;
use model::{now, Config};
use std::{
    sync::{atomic::AtomicBool, Arc},
    time::Duration,
};
use tokio::sync::Notify;

pub struct App {
    pub cfg: Config,
    pub db: Db,
    pub cluster: cluster::Cluster,
    pub wake: Notify,
    pub delivery_wake: Notify,
    pub worker_ready: AtomicBool,
    pub cm5_online: AtomicBool,
    pub cm5_status: std::sync::Mutex<serde_json::Value>,
    pub telegram_online: AtomicBool,
    pub started: i64,
}

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::from_default_env()
                .add_directive("jetson_tts_bot=info".parse()?),
        )
        .init();
    let cfg = Config::from_env()?;
    let db = Db::open(&cfg.data.join("tts.sqlite3"))?;
    let bind = cfg.bind;
    let app = Arc::new(App {
        cfg,
        db,
        cluster: cluster::Cluster::default(),
        wake: Notify::new(),
        delivery_wake: Notify::new(),
        worker_ready: AtomicBool::new(false),
        cm5_online: AtomicBool::new(false),
        cm5_status: std::sync::Mutex::new(serde_json::json!({})),
        telegram_online: AtomicBool::new(false),
        started: now(),
    });
    if app.cfg.local_worker {
        tokio::spawn(worker::run(app.clone()));
    }
    tokio::spawn(cluster::monitor(app.clone()));
    tokio::spawn(cluster::schedule(app.clone()));
    tokio::spawn(cluster::discover(app.clone()));
    tokio::spawn(studio::run(app.clone()));
    tokio::spawn(books::run(app.clone()));
    tokio::spawn(maintenance(app.clone()));
    if let Some(token) = app.cfg.telegram_token.clone() {
        let client = telegram::Telegram::new(&token, &app.cfg.telegram_base)?;
        tokio::spawn(telegram::poll(app.clone(), client.clone()));
        tokio::spawn(telegram::activity(app.clone(), client.clone()));
        tokio::spawn(telegram::progress_updates(app.clone(), client.clone()));
        tokio::spawn(telegram::deliver(app.clone(), client));
    } else {
        tracing::info!("Telegram token is unset; admin synthesis is available");
    }
    let listener = tokio::net::TcpListener::bind(bind).await?;
    tracing::info!(%bind, "Admin interface listening");
    axum::serve(
        listener,
        web::router(app).into_make_service_with_connect_info::<std::net::SocketAddr>(),
    )
    .with_graceful_shutdown(shutdown())
    .await?;
    Ok(())
}

async fn shutdown() {
    #[cfg(unix)]
    {
        let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
            .expect("signal handler");
        tokio::select! { _ = tokio::signal::ctrl_c() => {}, _ = term.recv() => {} }
    }
    #[cfg(not(unix))]
    let _ = tokio::signal::ctrl_c().await;
}

async fn maintenance(app: Arc<App>) {
    loop {
        let cutoff = now() - app.cfg.retention_hours * 3600;
        if let Ok(expired) = app.db.expired(cutoff) {
            for id in expired {
                if uuid::Uuid::parse_str(&id).is_err() {
                    continue;
                }
                if !app.db.begin_expire(&id, cutoff).unwrap_or(false) {
                    continue;
                }
                match tokio::fs::remove_dir_all(app.cfg.job_dir(&id)).await {
                    Ok(()) => {
                        let _ = app.db.expire(&id);
                    }
                    Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                        let _ = app.db.expire(&id);
                    }
                    Err(error) => tracing::warn!(%error, "Retention cleanup failed"),
                }
            }
        }
        tokio::time::sleep(Duration::from_secs(900)).await;
    }
}
