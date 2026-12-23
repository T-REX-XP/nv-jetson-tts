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
use serde::Deserialize;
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
            if let Ok(value) = result {
                current.value = value;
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

fn target_engines(app: &App, node: &Target) -> Vec<String> {
    let status = app.cluster.health(&node.id);
    if status.seen > 0 {
        advertised(&status.value)
    } else {
        node.engines.clone()
    }
}

pub fn engines(app: &App) -> Vec<&'static Engine> {
    let mut ids: HashSet<String> = app.cfg.engines().iter().map(|e| e.id.into()).collect();
    for node in targets(app).unwrap_or_default() {
        if node.roles.iter().any(|r| r == "tts") {
            ids.extend(target_engines(app, &node));
        }
    }
    ENGINES.iter().filter(|e| ids.contains(e.id)).collect()
}

pub fn default_prefs(app: &App) -> model::Prefs {
    let engines = engines(app);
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

pub fn admin_routes() -> Router<Arc<App>> {
    Router::new()
        .route("/api/cluster/tickets", post(ticket))
        .route("/api/cluster/ticket-status", post(ticket_status))
        .route("/api/cluster/nodes/{id}/revoke", post(revoke))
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
}
