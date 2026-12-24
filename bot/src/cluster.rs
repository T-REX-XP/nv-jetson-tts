use crate::{
    db::ProgressSnapshot,
    model::{self, now, Engine, ENGINES},
    remote,
    web::{ApiError, ApiResult},
    App,
};
use anyhow::{Context, Result};
use axum::{
    extract::{ConnectInfo, Path, State},
    http::{header, HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use ring::hmac;
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashSet},
    net::{IpAddr, SocketAddr},
    sync::{atomic::Ordering, Arc, RwLock},
    time::Duration,
};
use subtle::ConstantTimeEq;
use tokio::{net::UdpSocket, task::JoinSet};
use uuid::Uuid;

const LEGACY: &str = "cm5";
const MASTER: &str = "jetson";
const ROLES: &[&str] = &["tts", "transcode", "storage"];
const DISCOVERY_VERSION: &str = "jetson-tts-discover-v1";

#[derive(Clone)]
pub struct Target {
    pub id: String,
    pub name: String,
    pub url: String,
    pub token: String,
    pub roles: Vec<String>,
    pub engines: Vec<String>,
    pub exporter_port: Option<u16>,
    pub updated: i64,
}

#[derive(Clone, Default)]
pub struct Health {
    pub online: bool,
    pub value: Value,
    /// Platform object from the health payload (the agent's
    /// detect_platform); Null while an agent predates the field.
    pub platform: Value,
    /// Engine ids the node's control helper can load/unload (the agent's
    /// managed_engines); empty while an agent predates the field.
    pub managed_engines: Vec<String>,
    pub seen: i64,
}

#[derive(Clone, Debug)]
pub struct SynthesisSlot {
    pub id: String,
    pub engines: Vec<String>,
}

#[derive(Default)]
pub struct Cluster {
    health: RwLock<BTreeMap<String, Health>>,
}

impl Cluster {
    fn health(&self, id: &str) -> Health {
        self.health
            .read()
            .ok()
            .and_then(|nodes| nodes.get(id).cloned())
            .unwrap_or_default()
    }

    fn record(&self, id: String, result: Result<Value>) {
        if let Ok(mut nodes) = self.health.write() {
            let current = nodes.entry(id).or_default();
            current.online = result.is_ok();
            if let Ok(value) = &result {
                current.value = value.clone();
                current.platform = value.get("platform").cloned().unwrap_or(Value::Null);
                current.managed_engines = value["managed_engines"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str)
                    .map(str::to_owned)
                    .collect();
                current.seen = now();
            }
        }
    }

    pub fn unavailable(&self, id: &str) {
        self.record(
            id.into(),
            Err(anyhow::anyhow!("Worker connection unavailable")),
        );
    }
}

// ---- Platform identity (openspec cluster-platform-visibility 1.2) ----

/// Platform identity of a cluster node, matching the agents' health payload
/// shape ({arch, soc, accelerator} from cluster_agent.py detect_platform).
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Platform {
    pub arch: String,
    pub soc: String,
    pub accelerator: String,
}

/// SoC identity: the last entry of /proc/device-tree/compatible names the
/// silicon (e.g. rockchip,rk3588); the soc0 machine/family attributes are
/// the fallback. `read` answers None for unreadable paths (non-Linux hosts)
/// so detection degrades to an empty soc instead of failing.
fn detect_soc(read: impl Fn(&str) -> Option<String>) -> String {
    let clean = |raw: Option<String>| {
        raw.map(|value| value.trim().trim_end_matches('\0').to_owned())
            .filter(|value| !value.is_empty())
    };
    let compatible = clean(read("/proc/device-tree/compatible")).unwrap_or_default();
    compatible
        .split('\0')
        .map(str::trim)
        .rev()
        .find(|entry| !entry.is_empty())
        .map(str::to_owned)
        .or_else(|| clean(read("/sys/devices/soc0/machine")))
        .or_else(|| clean(read("/sys/devices/soc0/family")))
        .unwrap_or_default()
}

/// Accelerator class: npu with the Rockchip RKNN device, gpu with NVIDIA
/// device nodes (desktop /dev/nvidia*, Tegra /dev/nvhost*) or nvidia-smi on
/// the path, else cpu. The npu check wins when both exist.
fn detect_accelerator(rknpu: bool, nvidia_devices: bool, smi_on_path: bool) -> String {
    if rknpu {
        "npu".into()
    } else if nvidia_devices || smi_on_path {
        "gpu".into()
    } else {
        "cpu".into()
    }
}

/// Any /dev entry of an NVIDIA or Tegra GPU device node.
fn nvidia_device_present() -> bool {
    std::fs::read_dir("/dev")
        .map(|entries| {
            entries.flatten().any(|entry| {
                let name = entry.file_name();
                let name = name.to_string_lossy();
                name.starts_with("nvidia") || name.starts_with("nvhost")
            })
        })
        .unwrap_or(false)
}

fn nvidia_smi_on_path() -> bool {
    let names: &[&str] = if cfg!(windows) {
        &["nvidia-smi.exe", "nvidia-smi.bat"]
    } else {
        &["nvidia-smi"]
    };
    std::env::var_os("PATH").is_some_and(|paths| {
        std::env::split_paths(&paths).any(|dir| names.iter().any(|name| dir.join(name).is_file()))
    })
}

/// The coordinator's own platform, same rules as the node agents. Runtime
/// checks only (like web::hardware): on non-Linux hosts the device probes
/// miss and this degrades to the build arch + cpu with an empty soc.
pub fn detect_platform() -> Platform {
    Platform {
        arch: std::env::consts::ARCH.into(),
        soc: detect_soc(|path| {
            std::fs::read(path)
                .ok()
                .map(|bytes| String::from_utf8_lossy(&bytes).to_string())
        }),
        accelerator: detect_accelerator(
            std::path::Path::new("/dev/rknpu").exists(),
            nvidia_device_present(),
            nvidia_smi_on_path(),
        ),
    }
}

// ---- Studio-facing engine union (openspec cluster-platform-visibility 4.1) ----

const VOICES_CATALOG: &str = include_str!("../../src/books/voices.catalog.json");

/// UI-facing engine description: the static registry entry for registered
/// engines, id-derived metadata for node-advertised engines the registry
/// does not know yet. Owned so unregistered engines can join the union.
/// `available_on` (openspec voice-lab-ui-consistency 1.1) lists the nodes
/// advertising the id — display metadata only; routing stays dispatchable.
/// `managed_on` (openspec model-load-unload 2.1) lists the nodes whose
/// control helper can load/unload the id, so the UI can offer the buttons.
/// `tuning` (openspec engine-tuning-ui 1.2) carries the engine's tunable keys
/// from the capabilities map, so `/api/state` lets the engines page render
/// the controls generically.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct EngineView {
    pub id: String,
    pub name: String,
    pub language: String,
    pub voices: Vec<String>,
    pub styles: Vec<String>,
    pub backend: String,
    pub speeds: Vec<f64>,
    pub available_on: Vec<String>,
    pub managed_on: Vec<String>,
    pub tuning: Vec<TuningSpec>,
}

/// One tunable key of an engine (openspec engine-tuning-ui 1.2): an entry of
/// the static capabilities map. `default` is the value the engines page shows
/// while the key is unset — the reference deployment's effective state; unset
/// keys still preserve each worker's environment-derived behavior.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct TuningSpec {
    pub key: &'static str,
    pub label: &'static str,
    /// Control kind: "bool" (checkbox) or "number" (milliseconds input).
    pub kind: &'static str,
    pub default: Value,
}

/// The tuning keys an engine supports (openspec engine-tuning-ui 1.2). lilTTS
/// engines expose the whole stress chain (neural stress, dictionary stress,
/// verbalizer) plus the inter-part pause; every other registered engine
/// exposes the pause alone (both workers apply it per request); unregistered
/// union ids are untunable and get an empty spec. The same map validates PUT
/// /api/studio/engines/config bodies.
pub fn tuning_spec(id: &str) -> Vec<TuningSpec> {
    let mut spec = Vec::new();
    if matches!(id, "liltts-gpu" | "liltts-cpu") {
        // Defaults mirror the reference deployment (TTS_STRESS_NEURAL=1,
        // dictionary fallback always on, no verbalizer model installed).
        spec.push(TuningSpec {
            key: "neural_stress",
            label: "Neural stress",
            kind: "bool",
            default: json!(true),
        });
        spec.push(TuningSpec {
            key: "dictionary_stress",
            label: "Dictionary stress",
            kind: "bool",
            default: json!(true),
        });
        spec.push(TuningSpec {
            key: "verbalizer",
            label: "Verbalizer",
            kind: "bool",
            default: json!(false),
        });
    }
    if model::engine(id).is_some() {
        spec.push(TuningSpec {
            key: "part_pause_ms",
            label: "Inter-part pause (ms)",
            kind: "number",
            // part_pause_ms() defaults: 0 for liltts (the reference inserts no
            // silence between utterances), 120 ms for the other engines.
            default: if id.starts_with("liltts-") {
                json!(0)
            } else {
                json!(120)
            },
        });
    }
    spec
}

impl From<&Engine> for EngineView {
    fn from(engine: &Engine) -> Self {
        Self {
            id: engine.id.into(),
            name: engine.name.into(),
            language: engine.language.into(),
            voices: engine
                .voices
                .iter()
                .map(|voice| voice.to_string())
                .collect(),
            styles: engine
                .styles
                .iter()
                .map(|style| style.to_string())
                .collect(),
            backend: engine.backend.into(),
            speeds: engine.speeds.to_vec(),
            available_on: Vec::new(),
            managed_on: Vec::new(),
            tuning: tuning_spec(engine.id),
        }
    }
}

/// Catalog voices offered for an engine id; empty when it has none.
fn catalog_voices(catalog: &Value, id: &str) -> Vec<String> {
    catalog["voices"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|voice| voice["engine"].as_str() == Some(id))
        .filter_map(|voice| voice["voice"].as_str().map(str::to_owned))
        .collect()
}

pub fn init(conn: &Connection) -> Result<()> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS cluster_nodes (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL, token TEXT NOT NULL,
            roles TEXT NOT NULL, engines TEXT NOT NULL DEFAULT '[]', exporter_port INTEGER,
            updated INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
         CREATE TABLE IF NOT EXISTS cluster_tickets (
            token TEXT PRIMARY KEY, roles TEXT NOT NULL, expires INTEGER NOT NULL,
            consumed INTEGER NOT NULL DEFAULT 0, joined_node TEXT);",
    )?;
    let has_joined_node: bool=conn.query_row("SELECT EXISTS(SELECT 1 FROM pragma_table_info('cluster_tickets') WHERE name='joined_node')",[],|row|row.get(0))?;
    if !has_joined_node {
        conn.execute(
            "ALTER TABLE cluster_tickets ADD COLUMN joined_node TEXT",
            [],
        )?;
    }
    Ok(())
}

fn row(r: &rusqlite::Row<'_>) -> rusqlite::Result<Target> {
    let roles: String = r.get(4)?;
    let engines: String = r.get(5)?;
    Ok(Target {
        id: r.get(0)?,
        name: r.get(1)?,
        url: r.get(2)?,
        token: r.get(3)?,
        roles: serde_json::from_str(&roles).unwrap_or_default(),
        engines: serde_json::from_str(&engines).unwrap_or_default(),
        exporter_port: r.get(6)?,
        updated: r.get(7)?,
    })
}

pub fn targets(app: &App) -> Result<Vec<Target>> {
    let conn = app.db.lock()?;
    let mut statement = conn.prepare(
        "SELECT id,name,url,token,roles,engines,exporter_port,updated FROM cluster_nodes WHERE revoked=0 ORDER BY name,id",
    )?;
    let mut nodes = statement
        .query_map([], row)?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    if let (Some(url), Some(token)) = (&app.cfg.cm5_url, &app.cfg.cm5_token) {
        nodes.insert(
            0,
            Target {
                id: LEGACY.into(),
                name: "Orange Pi CM5".into(),
                url: url.clone(),
                token: token.clone(),
                roles: vec!["tts".into()],
                engines: ENGINES
                    .iter()
                    .filter(|e| model::remote_engine(e.id))
                    .map(|e| e.id.into())
                    .collect(),
                exporter_port: None,
                updated: 0,
            },
        );
    }
    Ok(nodes)
}

pub fn pause_key(id: &str) -> String {
    match id {
        MASTER => model::node_pause_key(false).into(),
        LEGACY => model::node_pause_key(true).into(),
        _ => format!("node_paused:{id}"),
    }
}

pub fn paused(app: &App, id: &str) -> bool {
    app.db.setting(&pause_key(id)).ok().flatten().as_deref() == Some("1")
}

fn advertised(value: &Value) -> Vec<String> {
    value["engines"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|id| model::remote_engine(id) && model::engine(id).is_some())
        .map(str::to_owned)
        .collect()
}

/// Every engine id a live node advertises, without registry filtering:
/// unregistered ids pass through so the union widens without a bot update
/// (openspec cluster-platform-visibility 4.1). Routing keeps the filtered
/// `advertised`.
fn advertised_raw(value: &Value) -> Vec<String> {
    value["engines"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_owned)
        .collect()
}

fn target_engines(app: &App, node: &Target) -> Vec<String> {
    let status = app.cluster.health(&node.id);
    if status.seen > 0 {
        advertised(&status.value)
    } else {
        node.engines.clone()
    }
}

/// Studio-facing engine catalog (openspec voice-lab-ui-consistency 1.1): the
/// full implemented catalog — every registered engine, dropping the
/// remote_engine/validation display filter that used to hide implemented
/// models no node currently advertises — plus every tts node's advertised
/// engines, refreshed from health without a restart. Registered ids keep
/// their registry metadata; ids missing from the registry are synthesized
/// (name = id, voices from the voice catalog when it carries the engine,
/// else none — the engine is then listed but not voice-selectable). Studio
/// dropdowns and routing keep the registered subset (`registered_engines`).
pub fn engines(app: &App) -> Vec<EngineView> {
    let mut ids: Vec<String> = model::ENGINES.iter().map(|e| e.id.into()).collect();
    for node in targets(app).unwrap_or_default() {
        if node.roles.iter().any(|r| r == "tts") {
            let status = app.cluster.health(&node.id);
            let advertised = if status.seen > 0 {
                advertised_raw(&status.value)
            } else {
                node.engines.clone()
            };
            for id in advertised {
                if !ids.contains(&id) {
                    ids.push(id);
                }
            }
        }
    }
    let catalog: Value = serde_json::from_str(VOICES_CATALOG).unwrap_or(Value::Null);
    ids.into_iter()
        .map(|id| {
            let mut view = engine_view(&id, &catalog);
            view.available_on = available_on(app, &id);
            view.managed_on = managed_on(app, &id);
            view
        })
        .collect()
}

/// Nodes (registry display names) advertising an engine id through their live
/// health engines or stored engines, plus the coordinator's display name when
/// the engine is configured-and-valid locally — the display filter the union
/// dropped (openspec voice-lab-ui-consistency 1.1).
fn available_on(app: &App, id: &str) -> Vec<String> {
    let mut nodes: Vec<String> = Vec::new();
    for node in targets(app).unwrap_or_default() {
        let status = app.cluster.health(&node.id);
        let engines = if status.seen > 0 {
            advertised_raw(&status.value)
        } else {
            node.engines.clone()
        };
        if engines.iter().any(|engine| engine == id) {
            nodes.push(node.name.clone());
        }
    }
    if !model::remote_engine(id) && app.cfg.validate_engine(id).is_ok() {
        nodes.push(app.cfg.master_name.clone());
    }
    nodes
}

/// Nodes (registry display names) whose live health lists an engine id in
/// managed_engines — the control helper can load/unload it there. Only live
/// health counts: a node the coordinator never saw live offers no managed
/// list (there is no stored fallback for managed lists, unlike engines).
fn managed_on(app: &App, id: &str) -> Vec<String> {
    let mut nodes: Vec<String> = Vec::new();
    for node in targets(app).unwrap_or_default() {
        if app
            .cluster
            .health(&node.id)
            .managed_engines
            .iter()
            .any(|engine| engine == id)
        {
            nodes.push(node.name.clone());
        }
    }
    nodes
}

/// One union entry: registry metadata when registered, otherwise id-derived
/// metadata with the catalog's voices for that id (else none — the engine
/// is then listed but not voice-selectable).
fn engine_view(id: &str, catalog: &Value) -> EngineView {
    match model::engine(id) {
        Some(engine) => EngineView::from(engine),
        None => EngineView {
            id: id.into(),
            name: id.into(),
            language: String::new(),
            voices: catalog_voices(catalog, id),
            styles: Vec::new(),
            backend: String::new(),
            speeds: Vec::new(),
            available_on: Vec::new(),
            managed_on: Vec::new(),
            tuning: tuning_spec(id),
        },
    }
}

// ---- Per-engine tuning storage (openspec engine-tuning-ui 1.1) ----

/// Settings key holding the admin's per-engine tuning (JSON object: engine id
/// -> {tuning key: value}), stored like engine_ignorelist. The read/write
/// helpers live here rather than next to the ignorelist in studio::production
/// because the worker bridge and the remote dispatch read them too.
pub const ENGINE_TUNING_KEY: &str = "engine_tuning";

/// Stored tuning map; a missing or unparsable value reads as empty so one
/// broken entry never blocks rendering.
pub fn engine_tuning(conn: &Connection) -> Result<serde_json::Map<String, Value>> {
    let raw: Option<String> = conn
        .query_row(
            "SELECT value FROM settings WHERE key=?1",
            [ENGINE_TUNING_KEY],
            |row| row.get(0),
        )
        .optional()
        .context("Reading engine tuning")?;
    Ok(raw
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default())
}

/// Replace the whole tuning map (PUT handler); the caller validates first.
pub fn save_engine_tuning(
    conn: &Connection,
    tuning: &serde_json::Map<String, Value>,
) -> Result<()> {
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?1,?2) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        params![ENGINE_TUNING_KEY, serde_json::to_string(tuning)?],
    )
    .context("Saving engine tuning")?;
    Ok(())
}

/// The stored tuning object for one engine, for the render paths (worker
/// bridge and remote dispatch): None when the engine has no stored keys, so
/// workers keep their environment-derived behavior.
pub fn tuning_for(app: &App, engine: &str) -> Option<Value> {
    let conn = app.db.lock().ok()?;
    engine_tuning(&conn)
        .ok()?
        .get(engine)
        .cloned()
        .filter(|value| value.as_object().is_some_and(|object| !object.is_empty()))
}

/// Registry-backed subset of the union (direction input, plan fallback and
/// default preferences): unregistered union entries never enter routing, so
/// Prefs::validate keeps accepting every id these lists carry.
pub fn registered_engines(app: &App) -> Vec<&'static Engine> {
    engines(app)
        .iter()
        .filter_map(|view| model::engine(&view.id))
        .collect()
}

pub fn default_prefs(app: &App) -> model::Prefs {
    let engines = registered_engines(app);
    let fallback = [
        "liltts-gpu",
        "supertonic-rknn-v3",
        "holos-rknn-acoustic",
        "supertonic-cm5-v3",
        "grainspeech-cm5-native",
    ]
    .iter()
    .find_map(|id| engines.iter().find(|e| e.id == *id).copied())
    .or_else(|| engines.first().copied())
    .or_else(|| model::engine("supertonic-rknn-v3"))
    .expect("Default engine exists");
    let mut prefs = model::Prefs::default();
    let _ = prefs.set("engine", fallback.id);
    prefs
}

pub fn slots(app: &App) -> Vec<SynthesisSlot> {
    let mut slots = Vec::new();
    if app.cfg.local_worker && !paused(app, MASTER) {
        slots.push(SynthesisSlot {
            id: MASTER.into(),
            engines: app.cfg.engines().iter().map(|e| e.id.into()).collect(),
        });
    }
    for node in targets(app).unwrap_or_default() {
        if !paused(app, &node.id)
            && app.cluster.health(&node.id).online
            && node.roles.iter().any(|r| r == "tts")
        {
            let engines = target_engines(app, &node);
            if !engines.is_empty() {
                slots.push(SynthesisSlot {
                    id: node.id,
                    engines,
                });
            }
        }
    }
    slots
}

pub fn progress_snapshot(app: &App) -> Result<ProgressSnapshot> {
    let mut snapshot = app.db.progress_snapshot()?;
    snapshot.slots = slots(app);
    Ok(snapshot)
}

pub fn can_render(app: &App, engine: &str) -> bool {
    slots(app)
        .iter()
        .any(|slot| slot.engines.iter().any(|id| id == engine))
}

pub fn book_target(app: &App, capability: &str) -> Option<Target> {
    targets(app)
        .ok()?
        .into_iter()
        .filter(|node| {
            let status = app.cluster.health(&node.id);
            status.online
                && !paused(app, &node.id)
                && node.roles.iter().any(|r| r == "tts")
                && (if capability == "direction" {
                    node.id == LEGACY || status.value["book_direction"] == true
                } else {
                    status.value[capability] == true
                })
        })
        .min_by_key(|node| app.cluster.health(&node.id).value["busy"] == true)
}

pub fn transcode_targets(app: &App, format: &str) -> Vec<Target> {
    targets(app)
        .unwrap_or_default()
        .into_iter()
        .filter(|node| {
            let health = app.cluster.health(&node.id);
            health.online
                && !paused(app, &node.id)
                && node.roles.iter().any(|r| r == "transcode")
                && health.value["transcode_busy"] == false
                && health.value["formats"]
                    .as_array()
                    .is_some_and(|formats| formats.iter().any(|v| v.as_str() == Some(format)))
        })
        .collect()
}

pub async fn monitor(app: Arc<App>) {
    loop {
        let mut pending = JoinSet::new();
        for node in targets(&app).unwrap_or_default() {
            pending.spawn(async move {
                let result = remote::health(&node).await;
                (node, result)
            });
        }
        while let Some(Ok((node, result))) = pending.join_next().await {
            if node.id == LEGACY {
                app.cm5_online.store(result.is_ok(), Ordering::Relaxed);
                if let Ok(mut status) = app.cm5_status.lock() {
                    if let Ok(value) = &result {
                        *status = value.clone();
                    }
                }
            } else if let Ok(value) = &result {
                if let Ok(conn) = app.db.lock() {
                    let engines =
                        serde_json::to_string(&advertised(value)).unwrap_or_else(|_| "[]".into());
                    let _ = conn.execute(
                        "UPDATE cluster_nodes SET engines=?2,updated=?3 WHERE id=?1 AND revoked=0",
                        params![node.id, engines, now()],
                    );
                }
            }
            app.cluster.record(node.id, result);
        }
        app.wake.notify_waiters();
        tokio::time::sleep(Duration::from_secs(3)).await;
    }
}

pub async fn schedule(app: Arc<App>) {
    let mut active = HashSet::new();
    let mut work = JoinSet::new();
    loop {
        while let Some(result) = work.try_join_next() {
            if let Ok(id) = result {
                active.remove(&id);
            }
        }
        let mut nodes = targets(&app).unwrap_or_default();
        // Prefer specialized workers when several can run the same engine.
        nodes.sort_by_key(|node| target_engines(&app, node).len());
        for node in nodes {
            let health = app.cluster.health(&node.id);
            if active.contains(&node.id)
                || !health.online
                || health.value["busy"] != false
                || !node.roles.iter().any(|role| role == "tts")
                || paused(&app, &node.id)
            {
                continue;
            }
            let engines = target_engines(&app, &node);
            match app.db.claim(&node.id, &engines) {
                Ok(Some(job)) => {
                    active.insert(node.id.clone());
                    let app = app.clone();
                    work.spawn(async move {
                        remote::execute(&app, &node, &job).await;
                        node.id
                    });
                }
                Ok(None) => {}
                Err(error) => tracing::warn!(%error, node=%node.id, "Remote queue lookup failed"),
            }
        }
        tokio::select! {
            _ = app.wake.notified() => {},
            _ = tokio::time::sleep(Duration::from_millis(300)) => {},
            result = work.join_next(), if !work.is_empty() => {
                if let Some(Ok(id)) = result { active.remove(&id); }
            }
        }
    }
}

pub fn inventory(app: &App, hardware: Value) -> Result<Vec<Value>> {
    let local_engines: Vec<&str> = app.cfg.engines().iter().map(|e| e.id).collect();
    let conn = app.db.lock()?;
    let mut jobs = conn.prepare("SELECT node_id,COUNT(*) FROM jobs WHERE state='running' AND node_id IS NOT NULL GROUP BY node_id")?;
    let running: BTreeMap<String, i64> = jobs
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<_>>()?;
    drop(jobs);
    drop(conn);
    let mut nodes = vec![json!({
        "id": MASTER, "name": app.cfg.master_name, "coordinator": true, "online": true,
        "ready": app.cfg.local_worker && app.worker_ready.load(Ordering::Relaxed),
        "paused": paused(app, MASTER), "roles": if app.cfg.local_worker { vec!["coordinator","tts"] } else { vec!["coordinator"] },
        "engines":local_engines, "hardware":hardware, "active_jobs":running.get(MASTER).copied().unwrap_or(0),
        "last_seen":now(), "managed":false, "address":"local",
        "platform":detect_platform(), "version":model::VERSION,
    })];
    for node in targets(app)? {
        let health = app.cluster.health(&node.id);
        nodes.push(json!({
            "id":node.id, "name":node.name, "coordinator":false, "online":health.online,
            "ready":health.online && health.value["ready"] == true, "paused":paused(app,&node.id),
            "roles":node.roles, "engines":target_engines(app,&node), "hardware":health.value["hardware"],
            "storage":health.value["storage"], "formats":health.value["formats"], "hardware_encoders":health.value["hardware_encoders"],
            "tts_state":health.value["tts_state"], "tts_error":health.value["tts_error"],
            "transcode_busy":health.value["transcode_busy"], "active_jobs":running.get(&node.id).copied().unwrap_or(0),
            "last_seen":health.seen.max(node.updated), "managed":node.id != LEGACY, "address":node.url,
            "exporter_port":node.exporter_port,
            "platform":health.platform, "version":health.value["version"],
        }));
    }
    Ok(nodes)
}

pub fn known_node(app: &App, id: &str) -> bool {
    id == MASTER || targets(app).is_ok_and(|nodes| nodes.iter().any(|n| n.id == id))
}

#[derive(Deserialize)]
struct TicketRequest {
    roles: Vec<String>,
}

fn validate_roles(roles: &[String]) -> bool {
    !roles.is_empty()
        && roles.len() <= ROLES.len()
        && roles.iter().all(|role| ROLES.contains(&role.as_str()))
        && roles.iter().collect::<HashSet<_>>().len() == roles.len()
}

/// A wildcard ticket (stored `["*"]` or an empty list) approves whatever roles
/// the enrolling node self-detected; an explicit list keeps exact matching.
fn ticket_allows(ticket: &[String], requested: &[String]) -> bool {
    ticket.first().map(String::as_str) == Some("*")
        || ticket.is_empty()
        || requested.iter().all(|role| ticket.contains(role))
}

fn secret() -> String {
    format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple())
}
fn valid_secret(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|b| b.is_ascii_hexdigit())
}
fn equal(a: &str, b: &str) -> bool {
    bool::from(a.as_bytes().ct_eq(b.as_bytes()))
}
fn bearer(headers: &HeaderMap) -> &str {
    headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .unwrap_or("")
}

async fn ticket(
    State(app): State<Arc<App>>,
    Json(request): Json<TicketRequest>,
) -> ApiResult<Json<Value>> {
    let wildcard = request.roles.len() == 1 && request.roles[0] == "*";
    if !wildcard && !validate_roles(&request.roles) {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Choose at least one valid role".into(),
        ));
    }
    let token = secret();
    let expires = now() + 900;
    let conn = app.db.lock()?;
    conn.execute("DELETE FROM cluster_tickets WHERE expires<?1", [now()])
        .context("Cleaning enrollment tickets")?;
    conn.execute(
        "INSERT INTO cluster_tickets(token,roles,expires) VALUES(?1,?2,?3)",
        params![
            token,
            serde_json::to_string(&request.roles).context("Serializing roles")?,
            expires
        ],
    )
    .context("Creating enrollment ticket")?;
    Ok(Json(
        json!({"token":token,"roles":request.roles,"expires":expires,"discovery_port":app.cfg.discovery_port}),
    ))
}

#[derive(Deserialize)]
struct TicketStatusRequest {
    token: String,
}

async fn ticket_status(
    State(app): State<Arc<App>>,
    Json(request): Json<TicketStatusRequest>,
) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    let row: Option<(i64, Option<String>)> = conn
        .query_row(
            "SELECT expires,joined_node FROM cluster_tickets WHERE token=?1",
            [request.token],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .context("Reading invitation")?;
    let Some((expires, node)) = row else {
        return Ok(Json(json!({"state":"expired"})));
    };
    let state = if node.is_some() {
        "enrolled"
    } else if expires < now() {
        "expired"
    } else {
        "pending"
    };
    Ok(Json(
        json!({"state":state,"node_id":node,"expires":expires}),
    ))
}

#[derive(Deserialize)]
struct Registration {
    id: String,
    name: String,
    token: String,
    port: u16,
    roles: Vec<String>,
    exporter_port: Option<u16>,
}

fn private_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(ip) => ip.is_private() || ip.is_loopback() || ip.is_link_local(),
        IpAddr::V6(ip) => ip.is_loopback() || ip.is_unique_local() || ip.is_unicast_link_local(),
    }
}

async fn register(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Json(request): Json<Registration>,
) -> ApiResult<Json<Value>> {
    let credential = bearer(&headers);
    if !private_ip(peer.ip())
        || Uuid::parse_str(&request.id).is_err()
        || !valid_secret(&request.token)
        || !valid_secret(credential)
        || !(1024..=65535).contains(&request.port)
        || request.exporter_port.is_some_and(|port| port < 1024)
        || request.name.trim().is_empty()
        || request.name.chars().count() > 80
        || !validate_roles(&request.roles)
    {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Invalid node registration".into(),
        ));
    }
    let url = format!("http://{}", SocketAddr::new(peer.ip(), request.port));
    let mut conn = app.db.lock()?;
    let tx = conn.transaction().context("Starting enrollment")?;
    let duplicate: bool = tx
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM cluster_nodes WHERE url=?1 AND id<>?2 AND revoked=0)",
            params![url, request.id],
            |r| r.get(0),
        )
        .context("Checking node address")?;
    if duplicate || app.cfg.cm5_url.as_deref() == Some(url.as_str()) {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "This worker address is already registered".into(),
        ));
    }
    let existing: Option<(String, String, bool)> = tx
        .query_row(
            "SELECT token,roles,revoked FROM cluster_nodes WHERE id=?1",
            [&request.id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .context("Checking node identity")?;
    if let Some((token, roles, revoked)) = existing {
        let allowed: Vec<String> = serde_json::from_str(&roles).context("Reading node roles")?;
        if revoked
            || !equal(&token, credential)
            || !equal(&token, &request.token)
            || request.roles.iter().any(|r| !allowed.contains(r))
        {
            return Err(ApiError(
                StatusCode::FORBIDDEN,
                "Node credential or roles are not authorized".into(),
            ));
        }
        // Registry roles are the approved upper bound. Changing the IP is authenticated by the node's own token.
        tx.execute(
            "UPDATE cluster_nodes SET name=?2,url=?3,exporter_port=?4,updated=?5 WHERE id=?1",
            params![
                request.id,
                request.name.trim(),
                url,
                request.exporter_port,
                now()
            ],
        )
        .context("Refreshing node address")?;
    } else {
        let roles: Option<String> = tx
            .query_row(
                "SELECT roles FROM cluster_tickets WHERE token=?1 AND consumed=0 AND expires>=?2",
                params![credential, now()],
                |r| r.get(0),
            )
            .optional()
            .context("Checking enrollment ticket")?;
        let Some(roles) = roles else {
            return Err(ApiError(
                StatusCode::FORBIDDEN,
                "Enrollment ticket is invalid or expired".into(),
            ));
        };
        let allowed: Vec<String> =
            serde_json::from_str(&roles).context("Reading enrollment roles")?;
        if !ticket_allows(&allowed, &request.roles) {
            return Err(ApiError(
                StatusCode::FORBIDDEN,
                "Requested role was not approved".into(),
            ));
        }
        tx.execute("INSERT INTO cluster_nodes(id,name,url,token,roles,exporter_port,updated) VALUES(?1,?2,?3,?4,?5,?6,?7)",
            params![request.id,request.name.trim(),url,request.token,serde_json::to_string(&request.roles).context("Serializing roles")?,request.exporter_port,now()]).context("Registering node")?;
        tx.execute(
            "UPDATE cluster_tickets SET consumed=1,joined_node=?2 WHERE token=?1",
            params![credential, request.id],
        )
        .context("Consuming enrollment ticket")?;
    }
    tx.commit().context("Saving node registration")?;
    app.wake.notify_waiters();
    Ok(Json(json!({"id":request.id,"registered":true})))
}

async fn revoke(State(app): State<Arc<App>>, Path(id): Path<String>) -> ApiResult<Json<Value>> {
    let conn = app.db.lock()?;
    let busy: bool = conn.query_row("SELECT EXISTS(SELECT 1 FROM jobs WHERE state='running' AND (node_id=?1 OR encoding_node=?1))",
        [&id],|r|r.get(0)).context("Checking active jobs")?;
    if busy {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "Wait for active work before removing this node".into(),
        ));
    }
    let changed = conn
        .execute(
            "UPDATE cluster_nodes SET revoked=1 WHERE id=?1 AND revoked=0",
            [&id],
        )
        .context("Removing enrolled node")?;
    if changed == 0 {
        return Err(ApiError(
            StatusCode::NOT_FOUND,
            "Unknown enrolled node".into(),
        ));
    }
    app.wake.notify_waiters();
    Ok(Json(json!({"ok":true})))
}

/// Engine ids accepted for the forwarded control URL. The node agent owns
/// what it manages; this only keeps the forwarded path sane.
fn valid_engine_id(id: &str) -> bool {
    !id.is_empty()
        && id
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
}

/// POST /api/studio/nodes/{node}/engines/{engine}/load|unload (openspec
/// model-load-unload 2.2): forward the request to the node agent's control
/// helper with the node's stored credential. The node resolves by id — the
/// UI's usual input — or by display name, since managed_on and available_on
/// carry names. Admin-gated by the web auth middleware like every /api/studio
/// POST; unknown or revoked nodes answer 404, an unreachable node 502, and
/// the node's own status and JSON reply are proxied through otherwise.
async fn engine_control(app: &App, node: &str, engine: &str, action: &str) -> ApiResult<Response> {
    if !valid_engine_id(engine) {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "Engine ids use lowercase letters, digits and dashes".into(),
        ));
    }
    let target = targets(app)?
        .into_iter()
        .find(|candidate| candidate.id == node || candidate.name == node)
        .ok_or_else(|| ApiError(StatusCode::NOT_FOUND, "Unknown enrolled node".into()))?;
    match remote::model_control(&target, engine, action).await {
        Ok((status, value)) => Ok((status, Json(value)).into_response()),
        Err(error) => Err(ApiError(
            StatusCode::BAD_GATEWAY,
            format!("Model control on {} failed: {error}", target.name),
        )),
    }
}

async fn node_engine_load(
    State(app): State<Arc<App>>,
    Path((node, engine)): Path<(String, String)>,
) -> ApiResult<Response> {
    engine_control(&app, &node, &engine, "load").await
}

async fn node_engine_unload(
    State(app): State<Arc<App>>,
    Path((node, engine)): Path<(String, String)>,
) -> ApiResult<Response> {
    engine_control(&app, &node, &engine, "unload").await
}

pub fn admin_routes() -> Router<Arc<App>> {
    Router::new()
        .route("/api/cluster/tickets", post(ticket))
        .route("/api/cluster/ticket-status", post(ticket_status))
        .route("/api/cluster/nodes/{id}/revoke", post(revoke))
        .route(
            "/api/studio/nodes/{node_id}/engines/{engine_id}/load",
            post(node_engine_load),
        )
        .route(
            "/api/studio/nodes/{node_id}/engines/{engine_id}/unload",
            post(node_engine_unload),
        )
}

pub fn agent_routes() -> Router<Arc<App>> {
    Router::new()
        .route("/api/cluster/register", post(register))
        .route("/metrics", get(metrics))
        .route("/api/cluster/prometheus-targets", get(prometheus_targets))
}

fn metrics_authorized(app: &App, peer: SocketAddr, headers: &HeaderMap) -> bool {
    if peer.ip().is_loopback() {
        return true;
    }
    if app
        .cfg
        .metrics_token
        .as_ref()
        .is_some_and(|token| equal(token, bearer(headers)))
    {
        return true;
    }
    headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Basic "))
        .and_then(|v| STANDARD.decode(v).ok())
        .is_some_and(|v| {
            bool::from(
                v.as_slice()
                    .ct_eq(format!("admin:{}", app.cfg.admin_password).as_bytes()),
            )
        })
}

fn metric_label(value: &str) -> String {
    value
        .replace('\\', "\\\\")
        .replace('"', "\\\"")
        .replace('\n', "\\n")
        .replace('\r', "")
}

async fn metrics(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
) -> ApiResult<Response> {
    if !metrics_authorized(&app, peer, &headers) {
        return Err(ApiError(
            StatusCode::UNAUTHORIZED,
            "Metrics authorization required".into(),
        ));
    }
    let mut result = String::new();
    let counts = app.db.counts()?;
    for state in ["queued", "running", "completed", "failed", "cancelled"] {
        result.push_str(&format!(
            "tts_jobs{{state=\"{state}\"}} {}\n",
            counts[state].as_i64().unwrap_or(0)
        ));
    }
    result.push_str(&format!(
        "tts_audio_seconds {}\n",
        counts["audio_seconds"].as_f64().unwrap_or(0.0)
    ));
    for node in inventory(&app, crate::web::hardware())? {
        let label = format!(
            "node=\"{}\",name=\"{}\"",
            metric_label(node["id"].as_str().unwrap_or("")),
            metric_label(node["name"].as_str().unwrap_or(""))
        );
        for (name, value) in [
            (
                "online",
                node["online"].as_bool().map(|v| u8::from(v) as f64),
            ),
            (
                "paused",
                node["paused"].as_bool().map(|v| u8::from(v) as f64),
            ),
            ("active_jobs", node["active_jobs"].as_f64()),
            (
                "memory_total_mib",
                node["hardware"]["ram_total_mib"].as_f64(),
            ),
            ("memory_used_mib", node["hardware"]["ram_used_mib"].as_f64()),
            ("cpu_percent", node["hardware"]["cpu_percent"].as_f64()),
            ("gpu_percent", node["hardware"]["gpu_percent"].as_f64()),
            (
                "storage_total_bytes",
                node["storage"]["total_bytes"].as_f64(),
            ),
            ("storage_free_bytes", node["storage"]["free_bytes"].as_f64()),
            ("last_seen_timestamp_seconds", node["last_seen"].as_f64()),
        ] {
            if let Some(value) = value.filter(|v| v.is_finite()) {
                result.push_str(&format!("tts_node_{name}{{{label}}} {value}\n"));
            }
        }
        if let Some(cores) = node["hardware"]["npu_percent"].as_array() {
            for (core, value) in cores.iter().enumerate() {
                if let Some(value) = value.as_f64() {
                    result.push_str(&format!(
                        "tts_node_npu_percent{{{label},core=\"{core}\"}} {value}\n"
                    ));
                }
            }
        }
        if let Some(temperature) = node["hardware"]["cpu_temp_c"].as_f64() {
            result.push_str(&format!(
                "tts_node_temperature_celsius{{{label},sensor=\"cpu\"}} {temperature}\n"
            ));
        }
        if let Some(sensors) = node["hardware"]["temperatures_c"].as_object() {
            for (sensor, value) in sensors {
                if let Some(value) = value.as_f64() {
                    result.push_str(&format!(
                        "tts_node_temperature_celsius{{{label},sensor=\"{}\"}} {value}\n",
                        metric_label(sensor)
                    ));
                }
            }
        }
    }
    Ok((
        [(
            header::CONTENT_TYPE,
            "text/plain; version=0.0.4; charset=utf-8",
        )],
        result,
    )
        .into_response())
}

async fn prometheus_targets(
    State(app): State<Arc<App>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
) -> ApiResult<Json<Value>> {
    if !metrics_authorized(&app, peer, &headers) {
        return Err(ApiError(
            StatusCode::UNAUTHORIZED,
            "Metrics authorization required".into(),
        ));
    }
    let nodes: Vec<Value> = targets(&app)?
        .into_iter()
        .filter_map(|node| {
            let port = node.exporter_port?;
            let mut url = reqwest::Url::parse(&node.url).ok()?;
            url.set_port(Some(port)).ok()?;
            let target = format!("{}:{}", url.host_str()?, port);
            Some(json!({"targets":[target],"labels":{"node_id":node.id,"node_name":node.name}}))
        })
        .collect();
    Ok(Json(json!(nodes)))
}

#[derive(Deserialize)]
struct DiscoveryRequest {
    kind: String,
    nonce: String,
    proof: String,
    id: Option<String>,
}

fn proof(secret: &str, message: &str) -> String {
    let key = hmac::Key::new(hmac::HMAC_SHA256, secret.as_bytes());
    hmac::sign(&key, message.as_bytes())
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn discovery_secret(app: &App, request: &DiscoveryRequest) -> Result<Option<String>> {
    let conn = app.db.lock()?;
    let message = format!("discover:{}", request.nonce);
    if let Some(id) = &request.id {
        let token: Option<String> = conn
            .query_row(
                "SELECT token FROM cluster_nodes WHERE id=?1 AND revoked=0",
                [id],
                |r| r.get(0),
            )
            .optional()?;
        return Ok(token.filter(|token| equal(&proof(token, &message), &request.proof)));
    }
    let mut statement =
        conn.prepare("SELECT token FROM cluster_tickets WHERE consumed=0 AND expires>=?1")?;
    let tokens = statement.query_map([now()], |r| r.get::<_, String>(0))?;
    for token in tokens {
        let token = token?;
        if equal(&proof(&token, &message), &request.proof) {
            return Ok(Some(token));
        }
    }
    Ok(None)
}

pub async fn discover(app: Arc<App>) {
    if app.cfg.discovery_port == 0 {
        return;
    }
    let socket = match UdpSocket::bind(("0.0.0.0", app.cfg.discovery_port)).await {
        Ok(socket) => socket,
        Err(error) => {
            tracing::warn!(%error,"LAN discovery unavailable");
            return;
        }
    };
    let mut buffer = [0; 1024];
    loop {
        let Ok((length, peer)) = socket.recv_from(&mut buffer).await else {
            continue;
        };
        if !private_ip(peer.ip()) {
            continue;
        }
        let Ok(request) = serde_json::from_slice::<DiscoveryRequest>(&buffer[..length]) else {
            continue;
        };
        if request.kind != DISCOVERY_VERSION
            || request.nonce.len() != 32
            || !request.nonce.bytes().all(|b| b.is_ascii_hexdigit())
            || !valid_secret(&request.proof)
        {
            continue;
        }
        if let Ok(Some(token)) = discovery_secret(&app, &request) {
            let port = app.cfg.bind.port();
            let message = format!("coordinator:{}:{port}", request.nonce);
            let reply = json!({"kind":DISCOVERY_VERSION,"nonce":request.nonce,"port":port,"proof":proof(&token,&message)});
            let _ = socket.send_to(reply.to_string().as_bytes(), peer).await;
        }
    }
}

/// Test-only App backed by a throwaway sqlite under `dir` (Db::open runs the
/// migrations). Manual Config assembly: from_env needs deployment secrets.
#[cfg(test)]
pub(crate) fn test_app(dir: &std::path::Path, local_worker: bool) -> Arc<App> {
    let cfg = model::Config {
        data: dir.to_path_buf(),
        artifacts: dir.to_path_buf(),
        research: dir.to_path_buf(),
        python: "python".into(),
        worker: dir.join("tts_worker.py"),
        bind: "127.0.0.1:0".parse().unwrap(),
        admin_password: "unit-test-admin-password".into(),
        telegram_token: None,
        telegram_base: "https://api.telegram.org".into(),
        ffmpeg: "ffmpeg".into(),
        max_chars: 5000,
        daily_chars: 10000,
        queue_limit: 10,
        per_user_limit: 3,
        retention_hours: 24,
        prewarm: false,
        local_worker,
        master_name: "Test coordinator".into(),
        discovery_port: 0,
        metrics_token: None,
        cm5_url: None,
        cm5_token: None,
        direction_provider: "rules".into(),
        attribution_review_threshold: 0.5,
        mistral_api_key: None,
        mistral_model: None,
        mistral_base_url: "https://api.mistral.ai".into(),
    };
    let db = crate::db::Db::open(&dir.join("tts.sqlite3")).expect("test database");
    Arc::new(App {
        cfg,
        db,
        cluster: Cluster::default(),
        wake: tokio::sync::Notify::new(),
        delivery_wake: tokio::sync::Notify::new(),
        worker_ready: std::sync::atomic::AtomicBool::new(false),
        cm5_online: std::sync::atomic::AtomicBool::new(false),
        cm5_status: std::sync::Mutex::new(json!({})),
        telegram_online: std::sync::atomic::AtomicBool::new(false),
        started: now(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wildcard_tickets_accept_any_detected_roles() {
        let ticket = vec!["*".to_string()];
        assert!(ticket_allows(&ticket, &["tts".to_string()]));
        assert!(ticket_allows(
            &ticket,
            &["tts".to_string(), "storage".to_string()]
        ));
    }

    #[test]
    fn explicit_tickets_keep_exact_matching() {
        let ticket = vec!["tts".to_string()];
        assert!(ticket_allows(&ticket, &["tts".to_string()]));
        assert!(!ticket_allows(
            &ticket,
            &["tts".to_string(), "storage".to_string()]
        ));
        assert!(!ticket_allows(&ticket, &["transcode".to_string()]));
        // Role-less tickets defer to the node's own detection.
        assert!(ticket_allows(&[], &["tts".to_string()]));
    }

    #[test]
    fn detect_soc_prefers_last_compatible_entry() {
        let reads = |path: &str| match path {
            "/proc/device-tree/compatible" => {
                Some("rockchip,rk3588s-orangepi-5\0rockchip,rk3588s\0rockchip,rk3588\0".into())
            }
            _ => Some("fallback-not-used".into()),
        };
        assert_eq!(detect_soc(reads), "rockchip,rk3588");
    }

    #[test]
    fn detect_soc_falls_back_to_soc0_machine_then_family() {
        let reads = |path: &str| match path {
            "/sys/devices/soc0/machine" => Some("Orange Pi CM5\n".into()),
            "/sys/devices/soc0/family" => Some("RK3588S".into()),
            _ => None,
        };
        assert_eq!(detect_soc(reads), "Orange Pi CM5");
        let reads = |path: &str| match path {
            "/sys/devices/soc0/family" => Some("RK3588S".into()),
            _ => None,
        };
        assert_eq!(detect_soc(reads), "RK3588S");
        assert_eq!(detect_soc(|_| None), "");
    }

    #[test]
    fn detect_accelerator_ranks_npu_over_gpu() {
        assert_eq!(detect_accelerator(true, true, true), "npu");
        assert_eq!(detect_accelerator(false, true, false), "gpu");
        assert_eq!(detect_accelerator(false, false, true), "gpu");
        assert_eq!(detect_accelerator(false, false, false), "cpu");
    }

    #[test]
    fn health_records_the_platform_object() {
        let cluster = Cluster::default();
        cluster.record(
            "node-x".into(),
            Ok(json!({
                "ready": true, "engines": [],
                "platform": {"arch": "aarch64", "soc": "rockchip,rk3588", "accelerator": "npu"},
            })),
        );
        let health = cluster.health("node-x");
        assert_eq!(health.platform["arch"], json!("aarch64"));
        assert_eq!(health.platform["accelerator"], json!("npu"));
        // A payload without a platform object keeps the field null.
        cluster.record("node-y".into(), Ok(json!({"ready": true})));
        assert!(cluster.health("node-y").platform.is_null());
    }

    fn temp_dir(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "cluster-{name}-{}-{}",
            std::process::id(),
            Uuid::new_v4()
        ));
        std::fs::create_dir_all(&dir).expect("test directory");
        dir
    }

    fn enroll_node(app: &App, id: &str) {
        app.db
            .lock()
            .unwrap()
            .execute(
                "INSERT INTO cluster_nodes(id,name,url,token,roles,engines,updated)
                 VALUES(?1,'Future node','http://future:8099','t','[\"tts\"]','[]',1)",
                [id],
            )
            .unwrap();
    }

    #[test]
    fn unregistered_advertised_engine_widens_the_union() {
        let dir = temp_dir("union");
        let app = test_app(&dir, true);
        enroll_node(&app, "future");
        app.cluster.record(
            "future".into(),
            Ok(json!({"ready": true, "engines": ["future-engine"]})),
        );
        let union = engines(&app);
        let view = union
            .iter()
            .find(|engine| engine.id == "future-engine")
            .expect("advertised id missing from the registry joins the union");
        assert_eq!(view.name, "future-engine");
        assert!(view.voices.is_empty());
        // Node-advertised ids widen availability exactly as they widen the union.
        assert_eq!(view.available_on, ["Future node".to_string()]);
        // Registered advertised engines keep their registry metadata.
        app.cluster.record(
            "future".into(),
            Ok(json!({"ready": true, "engines": ["supertonic-rknn-v3"]})),
        );
        let union = engines(&app);
        let view = union
            .iter()
            .find(|engine| engine.id == "supertonic-rknn-v3")
            .expect("registered advertised engine present");
        assert_eq!(view.name, "Supertonic 3");
        assert!(view.voices.contains(&"M1".to_string()));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn full_catalog_lists_every_registered_engine_with_zero_nodes() {
        let dir = temp_dir("catalog");
        // local_worker off and no cm5: nothing advertises anything, yet every
        // registered engine stays listed (no remote_engine/validation filter).
        let app = test_app(&dir, false);
        let union = engines(&app);
        for engine in model::ENGINES {
            assert!(
                union.iter().any(|view| view.id == engine.id),
                "{} missing from the catalog",
                engine.id
            );
        }
        assert_eq!(union.len(), model::ENGINES.len());
        // Nothing is configured-and-valid anywhere, so no node claims any engine.
        assert!(union.iter().all(|view| view.available_on.is_empty()));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn engine_availability_lists_the_advertising_nodes() {
        let dir = temp_dir("availability");
        let app = test_app(&dir, true);
        // A node seen live advertises through its health payload.
        enroll_node(&app, "live");
        app.cluster.record(
            "live".into(),
            Ok(json!({"ready": true, "engines": ["mova-tts"]})),
        );
        // A node the coordinator never saw live falls back to stored engines.
        app.db
            .lock()
            .unwrap()
            .execute(
                "INSERT INTO cluster_nodes(id,name,url,token,roles,engines,updated)
             VALUES('stored','Stored node','http://stored:8099','t','[\"tts\"]',
                    '[\"piper-rknn-lada\"]',1)",
                [],
            )
            .unwrap();
        let union = engines(&app);
        let view = union
            .iter()
            .find(|engine| engine.id == "mova-tts")
            .expect("advertised engine present");
        assert_eq!(view.available_on, ["Future node".to_string()]);
        let view = union
            .iter()
            .find(|engine| engine.id == "piper-rknn-lada")
            .expect("stored engine present");
        assert_eq!(view.available_on, ["Stored node".to_string()]);
        // A configured-and-valid local engine counts the coordinator.
        let view = union
            .iter()
            .find(|engine| engine.id == "liltts-gpu")
            .expect("registered engine present");
        assert_eq!(view.available_on, ["Test coordinator".to_string()]);
        // A remote engine the local worker cannot run stays node-only.
        let view = union
            .iter()
            .find(|engine| engine.id == "supertonic-cm5-v3")
            .expect("registered engine present");
        assert!(view.available_on.is_empty());
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn union_engine_voices_come_from_the_catalog() {
        let catalog = json!({"voices": [
            {"engine": "future-engine", "voice": "nova"},
            {"engine": "other", "voice": "x"},
        ]});
        // An unregistered engine with catalog entries keeps voice selection.
        let view = engine_view("future-engine", &catalog);
        assert_eq!(view.id, "future-engine");
        assert_eq!(view.name, "future-engine");
        assert_eq!(view.voices, vec!["nova".to_string()]);
        // No catalog entries: the engine is listed, not voice-selectable.
        let view = engine_view("mystery-engine", &catalog);
        assert_eq!(view.name, "mystery-engine");
        assert!(view.voices.is_empty());
        // Registered engines keep registry metadata regardless of the catalog.
        let view = engine_view("liltts-gpu", &Value::Null);
        assert_eq!(view.name, "liltts");
        assert_eq!(view.voices, vec!["Siren".to_string(), "Boyd".to_string()]);
        assert_eq!(view.backend, "CUDA");
    }

    #[test]
    fn default_prefs_stays_on_registered_engines() {
        let dir = temp_dir("prefs");
        let app = test_app(&dir, false);
        enroll_node(&app, "future");
        app.cluster.record(
            "future".into(),
            Ok(json!({"ready": true, "engines": ["future-engine"]})),
        );
        // Unregistered union entries never enter routing: default prefs stay
        // on a registered engine (the registry subset holds liltts-gpu) even
        // when only an unregistered one advertises.
        let prefs = default_prefs(&app);
        assert_eq!(prefs.engine, "liltts-gpu");
        assert!(model::engine(&prefs.engine).is_some());
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn health_records_managed_engines() {
        let cluster = Cluster::default();
        cluster.record(
            "node-x".into(),
            Ok(json!({
                "ready": true, "engines": ["mova-tts"],
                "managed_engines": ["mova-tts"],
            })),
        );
        assert_eq!(
            cluster.health("node-x").managed_engines,
            ["mova-tts".to_string()]
        );
        // Absent field: an agent without a control helper manages nothing.
        cluster.record("node-y".into(), Ok(json!({"ready": true})));
        assert!(cluster.health("node-y").managed_engines.is_empty());
        // Non-string entries are skipped instead of failing the poll.
        cluster.record(
            "node-z".into(),
            Ok(json!({"managed_engines": [7, "mova-tts"]})),
        );
        assert_eq!(
            cluster.health("node-z").managed_engines,
            ["mova-tts".to_string()]
        );
    }

    #[test]
    fn managed_on_lists_live_reporters_only() {
        let dir = temp_dir("managed");
        let app = test_app(&dir, false);
        enroll_node(&app, "live");
        app.cluster.record(
            "live".into(),
            Ok(json!({
                "ready": true, "engines": ["mova-tts"],
                "managed_engines": ["mova-tts"],
            })),
        );
        // A node the coordinator never saw live falls back to stored engines
        // for availability — but there is no stored managed list.
        app.db
            .lock()
            .unwrap()
            .execute(
                "INSERT INTO cluster_nodes(id,name,url,token,roles,engines,updated)
             VALUES('stored','Stored node','http://stored:8099','t','[\"tts\"]',
                    '[\"mova-tts\"]',1)",
                [],
            )
            .unwrap();
        let union = engines(&app);
        let view = union
            .iter()
            .find(|engine| engine.id == "mova-tts")
            .expect("registered engine present");
        // Availability uses the stored fallback for never-seen nodes; the
        // managed list does not — only the live reporter offers the buttons.
        assert_eq!(
            view.available_on,
            ["Future node".to_string(), "Stored node".to_string()]
        );
        assert_eq!(view.managed_on, ["Future node".to_string()]);
        // Engines nobody manages carry an empty list.
        let view = union
            .iter()
            .find(|engine| engine.id == "liltts-gpu")
            .expect("registered engine present");
        assert!(view.managed_on.is_empty());
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn managed_but_unloaded_engine_stays_listed_for_loading() {
        let dir = temp_dir("unloaded");
        let app = test_app(&dir, false);
        enroll_node(&app, "live");
        // The helper is configured but the model is unloaded: the node
        // advertises nothing, yet mova-tts stays in the union (registered)
        // with managed_on set so the UI can offer Load.
        app.cluster.record(
            "live".into(),
            Ok(json!({
                "ready": true, "engines": [],
                "managed_engines": ["mova-tts"],
            })),
        );
        let union = engines(&app);
        let view = union
            .iter()
            .find(|engine| engine.id == "mova-tts")
            .expect("registered engine stays listed when unloaded");
        assert!(view.available_on.is_empty());
        assert_eq!(view.managed_on, ["Future node".to_string()]);
        std::fs::remove_dir_all(&dir).ok();
    }

    // ---- model load/unload proxy (openspec model-load-unload 2.2) ----

    fn enroll_node_at(app: &App, id: &str, name: &str, url: &str, token: &str) {
        app.db
            .lock()
            .unwrap()
            .execute(
                "INSERT INTO cluster_nodes(id,name,url,token,roles,engines,updated)
                 VALUES(?1,?2,?3,?4,'[\"tts\"]','[]',1)",
                params![id, name, url, token],
            )
            .unwrap();
    }

    async fn stub_model(
        Path((engine, action)): Path<(String, String)>,
        headers: HeaderMap,
    ) -> Response {
        let auth = headers
            .get(header::AUTHORIZATION)
            .and_then(|value| value.to_str().ok())
            .unwrap_or_default()
            .to_owned();
        if engine == "unknown-engine" {
            return (
                StatusCode::NOT_FOUND,
                Json(json!({"error": "Engine not managed"})),
            )
                .into_response();
        }
        (
            StatusCode::OK,
            Json(json!({"ok": true, "engine": engine, "action": action, "auth": auth})),
        )
            .into_response()
    }

    fn stub_node() -> Router {
        Router::new().route("/model/{engine}/{action}", post(stub_model))
    }

    async fn spawn_server(router: Router) -> String {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        tokio::spawn(async move {
            axum::serve(listener, router).await.expect("test server");
        });
        format!("http://{address}")
    }

    async fn spawn_coordinator(app: Arc<App>) -> String {
        spawn_server(crate::web::router(app)).await
    }

    async fn post_raw(
        base: &str,
        path: &str,
        basic: bool,
        admin_header: bool,
    ) -> reqwest::Response {
        let mut request = reqwest::Client::new().post(format!("{base}{path}"));
        if basic {
            request = request.basic_auth("admin", Some("unit-test-admin-password"));
        }
        if admin_header {
            request = request.header("x-tts-admin", "1");
        }
        request.json(&json!({})).send().await.unwrap()
    }

    #[tokio::test]
    async fn engine_control_forwards_to_the_node_with_its_credential() {
        let dir = temp_dir("proxy-happy");
        let app = test_app(&dir, false);
        let node_url = spawn_server(stub_node()).await;
        enroll_node_at(&app, "live", "Future node", &node_url, "node-token");
        let base = spawn_coordinator(app).await;
        let response = post_raw(
            &base,
            "/api/studio/nodes/live/engines/mova-tts/load",
            true,
            true,
        )
        .await;
        assert_eq!(response.status(), StatusCode::OK);
        let body: Value = response.json().await.unwrap();
        assert_eq!(body["ok"], json!(true));
        assert_eq!(body["engine"], json!("mova-tts"));
        assert_eq!(body["action"], json!("load"));
        // The node's stored credential authenticated the forwarded call.
        assert_eq!(body["auth"], json!("Bearer node-token"));
        // The display name resolves too: managed_on carries names.
        let response = post_raw(
            &base,
            "/api/studio/nodes/Future%20node/engines/mova-tts/unload",
            true,
            true,
        )
        .await;
        assert_eq!(response.status(), StatusCode::OK);
        let body: Value = response.json().await.unwrap();
        assert_eq!(body["action"], json!("unload"));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[tokio::test]
    async fn engine_control_proxies_the_node_error_status() {
        let dir = temp_dir("proxy-error");
        let app = test_app(&dir, false);
        let node_url = spawn_server(stub_node()).await;
        enroll_node_at(&app, "live", "Future node", &node_url, "node-token");
        let base = spawn_coordinator(app).await;
        let response = post_raw(
            &base,
            "/api/studio/nodes/live/engines/unknown-engine/load",
            true,
            true,
        )
        .await;
        // The node's status and error body pass through untouched instead of
        // being masked as a gateway failure.
        assert_eq!(response.status(), StatusCode::NOT_FOUND);
        let body: Value = response.json().await.unwrap();
        assert_eq!(body["error"], json!("Engine not managed"));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[tokio::test]
    async fn engine_control_answers_502_for_an_offline_node() {
        let dir = temp_dir("proxy-offline");
        let app = test_app(&dir, false);
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let dead = listener.local_addr().unwrap();
        drop(listener);
        enroll_node_at(
            &app,
            "gone",
            "Future node",
            &format!("http://{dead}"),
            "node-token",
        );
        let base = spawn_coordinator(app).await;
        let response = post_raw(
            &base,
            "/api/studio/nodes/gone/engines/mova-tts/unload",
            true,
            true,
        )
        .await;
        assert_eq!(response.status(), StatusCode::BAD_GATEWAY);
        let body: Value = response.json().await.unwrap();
        assert!(
            body["error"]
                .as_str()
                .unwrap()
                .contains("Model control on Future node failed"),
            "unexpected error: {:?}",
            body["error"]
        );
        std::fs::remove_dir_all(&dir).ok();
    }

    #[tokio::test]
    async fn engine_control_rejects_unknown_revoked_and_bad_engine_ids() {
        let dir = temp_dir("proxy-guard");
        let app = test_app(&dir, false);
        let node_url = spawn_server(stub_node()).await;
        enroll_node_at(&app, "live", "Future node", &node_url, "node-token");
        app.db
            .lock()
            .unwrap()
            .execute("UPDATE cluster_nodes SET revoked=1 WHERE id='live'", [])
            .unwrap();
        let base = spawn_coordinator(app).await;
        for node in ["nope", "live"] {
            let response = post_raw(
                &base,
                &format!("/api/studio/nodes/{node}/engines/mova-tts/load"),
                true,
                true,
            )
            .await;
            assert_eq!(
                response.status(),
                StatusCode::NOT_FOUND,
                "node {node} must answer 404"
            );
        }
        // Path-sanitizing engine id validation answers 400 before the lookup.
        let response = post_raw(
            &base,
            "/api/studio/nodes/nope/engines/Bad_Engine/load",
            true,
            true,
        )
        .await;
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        std::fs::remove_dir_all(&dir).ok();
    }

    #[tokio::test]
    async fn engine_control_requires_the_admin_header() {
        let dir = temp_dir("proxy-gate");
        let app = test_app(&dir, false);
        let node_url = spawn_server(stub_node()).await;
        enroll_node_at(&app, "live", "Future node", &node_url, "node-token");
        let base = spawn_coordinator(app).await;
        // Basic auth alone is not enough for a POST: the X-TTS-Admin gate
        // applies like on every other /api/studio POST.
        let response = post_raw(
            &base,
            "/api/studio/nodes/live/engines/mova-tts/load",
            true,
            false,
        )
        .await;
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
        // No credentials at all: unauthorized before the header check.
        let response = post_raw(
            &base,
            "/api/studio/nodes/live/engines/mova-tts/load",
            false,
            true,
        )
        .await;
        assert_eq!(response.status(), StatusCode::UNAUTHORIZED);
        std::fs::remove_dir_all(&dir).ok();
    }

    // ---- Per-engine tuning (openspec engine-tuning-ui 1.1/1.2) ----

    #[test]
    fn tuning_spec_covers_the_liltts_stress_chain() {
        for id in ["liltts-gpu", "liltts-cpu"] {
            let spec = tuning_spec(id);
            let keys: Vec<&str> = spec.iter().map(|entry| entry.key).collect();
            assert_eq!(
                keys,
                [
                    "neural_stress",
                    "dictionary_stress",
                    "verbalizer",
                    "part_pause_ms"
                ]
            );
            let neural = &spec[0];
            assert_eq!(neural.kind, "bool");
            assert_eq!(neural.default, json!(true));
            assert!(!neural.label.is_empty());
            assert_eq!(spec[1].default, json!(true));
            assert_eq!(spec[2].default, json!(false));
            let pause = &spec[3];
            assert_eq!(pause.kind, "number");
            assert_eq!(pause.default, json!(0));
        }
    }

    #[test]
    fn tuning_spec_is_pause_only_for_other_engines_and_empty_for_unknown_ids() {
        // Every other registered engine exposes the inter-part pause alone.
        let spec = tuning_spec("piper-lada");
        assert_eq!(spec.len(), 1);
        assert_eq!(spec[0].key, "part_pause_ms");
        assert_eq!(spec[0].default, json!(120));
        let spec = tuning_spec("supertonic-rknn-v3");
        assert_eq!(spec.len(), 1);
        assert_eq!(spec[0].key, "part_pause_ms");
        // Unregistered union ids are untunable.
        assert!(tuning_spec("future-engine").is_empty());
    }

    #[test]
    fn engine_view_carries_the_tuning_spec_into_api_state() {
        let dir = temp_dir("tuning-view");
        let app = test_app(&dir, true);
        let union = engines(&app);
        let liltts = union
            .iter()
            .find(|engine| engine.id == "liltts-gpu")
            .expect("liltts-gpu is registered");
        assert_eq!(liltts.tuning.len(), 4);
        // /api/state serializes the whole EngineView, tuning included.
        let payload = serde_json::to_value(liltts).unwrap();
        assert_eq!(payload["tuning"][0]["key"], json!("neural_stress"));
        assert_eq!(payload["tuning"][0]["default"], json!(true));
        assert_eq!(payload["tuning"][3]["key"], json!("part_pause_ms"));
        let piper = union
            .iter()
            .find(|engine| engine.id == "piper-lada")
            .expect("piper-lada is registered");
        assert_eq!(piper.tuning.len(), 1);
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn engine_tuning_round_trips_and_junk_reads_empty() {
        let dir = temp_dir("tuning-store");
        let app = test_app(&dir, true);
        {
            let conn = app.db.lock().unwrap();
            assert!(engine_tuning(&conn).unwrap().is_empty());
            let mut stored = serde_json::Map::new();
            stored.insert(
                "liltts-gpu".to_string(),
                json!({"neural_stress": false, "part_pause_ms": 250}),
            );
            save_engine_tuning(&conn, &stored).unwrap();
        }
        // The render paths read one engine's object back out of the settings.
        assert_eq!(
            tuning_for(&app, "liltts-gpu"),
            Some(json!({"neural_stress": false, "part_pause_ms": 250}))
        );
        assert_eq!(tuning_for(&app, "piper-lada"), None);
        // An empty engine object reads as unset (env-derived behavior).
        {
            let conn = app.db.lock().unwrap();
            let mut stored = serde_json::Map::new();
            stored.insert("liltts-gpu".to_string(), json!({}));
            save_engine_tuning(&conn, &stored).unwrap();
        }
        assert_eq!(tuning_for(&app, "liltts-gpu"), None);
        // A corrupted settings value reads as empty, never blocks rendering.
        app.db
            .lock()
            .unwrap()
            .execute(
                "UPDATE settings SET value='not-json' WHERE key='engine_tuning'",
                [],
            )
            .unwrap();
        assert_eq!(tuning_for(&app, "liltts-gpu"), None);
        assert!(engine_tuning(&app.db.lock().unwrap()).unwrap().is_empty());
        std::fs::remove_dir_all(&dir).ok();
    }
}
