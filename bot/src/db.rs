use crate::model::{now, Config, Prefs};
use anyhow::{bail, Context, Result};
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::Serialize;
use std::{collections::HashMap, path::Path, sync::Mutex};
use uuid::Uuid;

#[derive(Debug, Clone, Serialize)]
pub struct User {
    pub id: i64,
    pub name: String,
    pub username: String,
    pub blocked: bool,
    pub prefs: Prefs,
    pub created: i64,
    pub seen: i64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Job {
    pub id: String,
    pub user_id: i64,
    pub chat_id: Option<i64>,
    #[serde(skip_serializing)]
    pub source_message_id: Option<i64>,
    #[serde(skip_serializing)]
    pub text: String,
    pub preview: String,
    pub chars: i64,
    pub prefs: Prefs,
    pub state: String,
    pub phase: String,
    pub completed: i64,
    pub total: i64,
    pub created: i64,
    pub started: Option<i64>,
    pub finished: Option<i64>,
    pub error: Option<String>,
    pub duration: Option<f64>,
    pub synthesis_seconds: Option<f64>,
    pub bytes: Option<i64>,
    pub delivery: String,
    pub delivery_error: Option<String>,
    pub delivery_attempts: i64,
    pub delivered_parts: i64,
    pub cancel_requested: bool,
    pub synthesis_attempts: i64,
    pub work_completed: i64,
    pub work_total: i64,
    pub rendered_seconds: f64,
    #[serde(skip_serializing)]
    pub status_message_id: Option<i64>,
    #[serde(skip_serializing)]
    pub status_text: String,
    #[serde(skip_serializing)]
    pub status_tracking: bool,
    pub next_attempt: i64,
    pub node_id: Option<String>,
    pub encoding_node: Option<String>,
}

const JOB_COLS: &str = "id,user_id,chat_id,text,chars,engine,voice,style,format,speed,state,phase,completed,total,created,started,finished,error,duration,synthesis_seconds,bytes,delivery,delivery_error,delivery_attempts,delivered_parts,cancel_requested,synthesis_attempts,work_completed,work_total,status_message_id,status_text,status_tracking,next_attempt,source_key,rendered_seconds,node_id,encoding_node,emotion_mix,emotion_strength";
const USER_COLS: &str = "id,name,username,blocked,engine,voice,style,format,speed,created,seen";

fn prefs(row: &Row, index: usize) -> rusqlite::Result<Prefs> {
    Ok(Prefs {
        engine: row.get(index)?,
        voice: row.get(index + 1)?,
        style: row.get(index + 2)?,
        format: row.get(index + 3)?,
        speed: row.get(index + 4)?,
        emotion_mix: None,
        emotion_strength: None,
    })
}
fn user(row: &Row) -> rusqlite::Result<User> {
    Ok(User {
        id: row.get(0)?,
        name: row.get(1)?,
        username: row.get(2)?,
        blocked: row.get(3)?,
        prefs: prefs(row, 4)?,
        created: row.get(9)?,
        seen: row.get(10)?,
    })
}
fn job(row: &Row) -> rusqlite::Result<Job> {
    let text: String = row.get(3)?;
    let preview = text.chars().take(105).collect();
    let chat_id: Option<i64> = row.get(2)?;
    let source_key: Option<String> = row.get(33)?;
    let source_message_id = source_key
        .as_deref()
        .and_then(|key| key.strip_prefix("tg:"))
        .and_then(|key| key.split_once(':'))
        .and_then(|(chat, message)| {
            let source_chat = chat.parse::<i64>().ok()?;
            let message_id = message.parse::<i64>().ok()?;
            (Some(source_chat) == chat_id && message_id > 0).then_some(message_id)
        });
    Ok(Job {
        id: row.get(0)?,
        user_id: row.get(1)?,
        chat_id,
        source_message_id,
        text,
        preview,
        chars: row.get(4)?,
        prefs: {
            let mut p = prefs(row, 5)?;
            p.emotion_mix = row
                .get::<_, Option<String>>("emotion_mix")?
                .and_then(|raw| serde_json::from_str(&raw).ok());
            p.emotion_strength = row.get::<_, Option<f64>>("emotion_strength")?;
            p
        },
        state: row.get(10)?,
        phase: row.get(11)?,
        completed: row.get(12)?,
        total: row.get(13)?,
        created: row.get(14)?,
        started: row.get(15)?,
        finished: row.get(16)?,
        error: row.get(17)?,
        duration: row.get(18)?,
        synthesis_seconds: row.get(19)?,
        bytes: row.get(20)?,
        delivery: row.get(21)?,
        delivery_error: row.get(22)?,
        delivery_attempts: row.get(23)?,
        delivered_parts: row.get(24)?,
        cancel_requested: row.get(25)?,
        synthesis_attempts: row.get(26)?,
        work_completed: row.get(27)?,
        work_total: row.get(28)?,
        rendered_seconds: row.get(34)?,
        status_message_id: row.get(29)?,
        status_text: row.get(30)?,
        status_tracking: row.get(31)?,
        next_attempt: row.get(32)?,
        node_id: row.get(35)?,
        encoding_node: row.get(36)?,
    })
}

pub struct Db(Mutex<Connection>);

pub struct ProgressSnapshot {
    pub jobs: Vec<Job>,
    pub paused: bool,
    pub engine_rates: HashMap<String, f64>,
    pub slots: Vec<crate::cluster::SynthesisSlot>,
}

impl Db {
    pub fn open(path: &Path) -> Result<Self> {
        let conn = Connection::open(path)?;
        conn.execute_batch("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL DEFAULT '', blocked INTEGER NOT NULL DEFAULT 0,
                engine TEXT NOT NULL DEFAULT 'liltts-gpu', voice TEXT NOT NULL DEFAULT 'Siren', style TEXT NOT NULL DEFAULT 'neutral',
                format TEXT NOT NULL DEFAULT 'mp3', speed REAL NOT NULL DEFAULT 1.0, created INTEGER NOT NULL, seen INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id),
                chat_id INTEGER, source_key TEXT UNIQUE, text TEXT NOT NULL, chars INTEGER NOT NULL,
                engine TEXT NOT NULL, voice TEXT NOT NULL, style TEXT NOT NULL, format TEXT NOT NULL, speed REAL NOT NULL,
                state TEXT NOT NULL DEFAULT 'queued', phase TEXT NOT NULL DEFAULT 'queued', completed INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, started INTEGER, finished INTEGER, error TEXT,
                duration REAL, synthesis_seconds REAL, bytes INTEGER, delivery TEXT NOT NULL DEFAULT 'waiting', delivery_error TEXT,
                delivery_attempts INTEGER NOT NULL DEFAULT 0, delivered_parts INTEGER NOT NULL DEFAULT 0,
                next_attempt INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0,
                synthesis_attempts INTEGER NOT NULL DEFAULT 0,
                work_completed INTEGER NOT NULL DEFAULT 0, work_total INTEGER NOT NULL DEFAULT 0, rendered_seconds REAL NOT NULL DEFAULT 0,
                status_message_id INTEGER, status_text TEXT NOT NULL DEFAULT '', status_tracking INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(state,seq);
            CREATE INDEX IF NOT EXISTS jobs_user ON jobs(user_id,created);
            CREATE INDEX IF NOT EXISTS jobs_delivery ON jobs(delivery,next_attempt);")?;
        let attempts_column: i64 = conn.query_row(
            "SELECT count(*) FROM pragma_table_info('jobs') WHERE name='synthesis_attempts'",
            [],
            |r| r.get(0),
        )?;
        if attempts_column == 0 {
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN synthesis_attempts INTEGER NOT NULL DEFAULT 0",
                [],
            )?;
        }
        let mut tracking_added = false;
        for (name, definition) in [
            ("work_completed", "INTEGER NOT NULL DEFAULT 0"),
            ("work_total", "INTEGER NOT NULL DEFAULT 0"),
            ("rendered_seconds", "REAL NOT NULL DEFAULT 0"),
            ("status_message_id", "INTEGER"),
            ("status_text", "TEXT NOT NULL DEFAULT ''"),
            ("status_tracking", "INTEGER NOT NULL DEFAULT 0"),
            ("node_id", "TEXT"),
            ("encoding_node", "TEXT"),
            ("emotion_mix", "TEXT"),
            ("emotion_strength", "REAL"),
        ] {
            let exists: i64 = conn.query_row(
                "SELECT count(*) FROM pragma_table_info('jobs') WHERE name=?1",
                [name],
                |row| row.get(0),
            )?;
            if exists == 0 {
                conn.execute(
                    &format!("ALTER TABLE jobs ADD COLUMN {name} {definition}"),
                    [],
                )?;
                tracking_added |= name == "status_tracking";
            }
        }
        // A service restart may interrupt either rendering or uploading. Recover tasks durably.
        conn.execute("UPDATE jobs SET state='cancelled',phase='cancelled',finished=?1 WHERE state='running' AND cancel_requested=1", [now()])?;
        conn.execute("UPDATE jobs SET state='queued',phase='queued',completed=0,total=0,work_completed=0,work_total=0,rendered_seconds=0,started=NULL,duration=NULL,synthesis_seconds=NULL,bytes=NULL,node_id=NULL,encoding_node=NULL WHERE state='running'", [])?;
        conn.execute(
            "UPDATE jobs SET delivery='pending' WHERE delivery='sending'",
            [],
        )?;
        conn.execute("INSERT OR IGNORE INTO users (id,name,created,seen) VALUES(0,'Local administrator',?1,?1)", [now()])?;
        if tracking_added {
            // Only jobs still in flight at upgrade need a new status message.
            conn.execute("UPDATE jobs SET status_tracking=1 WHERE chat_id IS NOT NULL AND (state IN ('queued','running') OR (state='completed' AND delivery='pending')) AND EXISTS (SELECT 1 FROM users WHERE id=user_id AND blocked=0)", [])?;
        }
        crate::studio::init(&conn)?;
        crate::books::init(&conn)?;
        crate::cluster::init(&conn)?;
        Ok(Self(Mutex::new(conn)))
    }

    pub(crate) fn lock(&self) -> Result<std::sync::MutexGuard<'_, Connection>> {
        self.0
            .lock()
            .map_err(|_| anyhow::anyhow!("Database lock unavailable"))
    }

    pub fn touch_user(&self, id: i64, name: &str, username: &str, prefs: &Prefs) -> Result<User> {
        let conn = self.lock()?;
        conn.execute("INSERT INTO users (id,name,username,created,seen,engine,voice,style,format,speed) VALUES(?1,?2,?3,?4,?4,?5,?6,?7,?8,?9)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name,username=excluded.username,seen=excluded.seen", params![id,name,username,now(),prefs.engine,prefs.voice,prefs.style,prefs.format,prefs.speed])?;
        Ok(conn.query_row(
            &format!("SELECT {USER_COLS} FROM users WHERE id=?1"),
            [id],
            user,
        )?)
    }

    pub fn get_user(&self, id: i64) -> Result<Option<User>> {
        Ok(self
            .lock()?
            .query_row(
                &format!("SELECT {USER_COLS} FROM users WHERE id=?1"),
                [id],
                user,
            )
            .optional()?)
    }

    pub fn set_prefs(&self, id: i64, prefs: &Prefs) -> Result<()> {
        prefs.validate()?;
        let changed = self.lock()?.execute("UPDATE users SET engine=?2,voice=?3,style=?4,format=?5,speed=?6 WHERE id=?1 AND blocked=0",
            params![id,prefs.engine,prefs.voice,prefs.style,prefs.format,prefs.speed])?;
        if changed != 1 {
            bail!("Account is unavailable");
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    pub fn enqueue(
        &self,
        id: i64,
        chat: Option<i64>,
        source: Option<&str>,
        status_message_id: Option<i64>,
        text: &str,
        pref: &Prefs,
        cfg: &Config,
    ) -> Result<String> {
        pref.validate()?;
        cfg.validate_engine(&pref.engine)?;
        let text = text.trim();
        let chars = text.chars().count();
        if chars == 0 {
            bail!("Please send nonempty text");
        }
        if chars > cfg.max_chars {
            bail!("Text exceeds the {} character limit", cfg.max_chars);
        }
        let mut conn = self.lock()?;
        let tx = conn.transaction()?;
        if let Some(key) = source {
            if let Some(existing) = tx
                .query_row("SELECT id FROM jobs WHERE source_key=?1", [key], |r| {
                    r.get::<_, String>(0)
                })
                .optional()?
            {
                return Ok(existing);
            }
        }
        let blocked: bool = tx
            .query_row("SELECT blocked FROM users WHERE id=?1", [id], |r| r.get(0))
            .context("Unknown user")?;
        if blocked {
            bail!("This account is blocked");
        }
        let active: i64 = tx.query_row(
            "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')",
            [],
            |r| r.get(0),
        )?;
        if active >= cfg.queue_limit {
            bail!("The queue is full. Please try again later.");
        }
        if id != 0 {
            let own: i64 = tx.query_row(
                "SELECT COUNT(*) FROM jobs WHERE user_id=?1 AND state IN ('queued','running')",
                [id],
                |r| r.get(0),
            )?;
            if own >= cfg.per_user_limit {
                bail!("You already have {} active jobs", cfg.per_user_limit);
            }
            let spent: i64 = tx.query_row(
                "SELECT COALESCE(SUM(chars),0) FROM jobs WHERE user_id=?1 AND created>?2",
                params![id, now() - 86400],
                |r| r.get(0),
            )?;
            if spent + chars as i64 > cfg.daily_chars as i64 {
                bail!("Your daily character allowance is exhausted. Please try tomorrow.");
            }
        }
        let job_id = Uuid::new_v4().simple().to_string();
        tx.execute("INSERT INTO jobs (id,user_id,chat_id,source_key,text,chars,engine,voice,style,format,speed,emotion_mix,emotion_strength,created,status_tracking,status_message_id)
            VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?3 IS NOT NULL,?15)",
            params![job_id,id,chat,source,text,chars as i64,pref.engine,pref.voice,pref.style,pref.format,pref.speed,
                pref.emotion_mix.as_ref().map(|m| serde_json::to_string(m).unwrap_or_default()),
                pref.emotion_strength,now(),status_message_id])?;
        tx.commit()?;
        Ok(job_id)
    }

    pub fn has_source(&self, source: &str) -> Result<bool> {
        Ok(self.lock()?.query_row(
            "SELECT EXISTS(SELECT 1 FROM jobs WHERE source_key=?1)",
            [source],
            |row| row.get(0),
        )?)
    }

    pub fn claim(&self, node: &str, engines: &[String]) -> Result<Option<Job>> {
        if engines.is_empty() {
            return Ok(None);
        }
        let mut conn = self.lock()?;
        let tx = conn.transaction()?;
        let paused: bool = tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM settings WHERE key IN ('paused',?1) AND value='1')",
            [crate::cluster::pause_key(node)],
            |r| r.get(0),
        )?;
        if paused {
            return Ok(None);
        }
        if node != "jetson" && node != "cm5" {
            let enabled: bool = tx.query_row(
                "SELECT EXISTS(SELECT 1 FROM cluster_nodes WHERE id=?1 AND revoked=0)",
                [node],
                |r| r.get(0),
            )?;
            if !enabled {
                return Ok(None);
            }
        }
        let busy: bool = tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM jobs WHERE state='running' AND node_id=?1)",
            [node],
            |r| r.get(0),
        )?;
        if busy {
            return Ok(None);
        }
        let next: Option<String> = tx
            .query_row(
                "SELECT id FROM jobs WHERE state='queued' AND engine IN (SELECT value FROM json_each(?1)) ORDER BY seq LIMIT 1",
                [serde_json::to_string(engines)?],
                |r| r.get(0),
            )
            .optional()?;
        let Some(id) = next else { return Ok(None) };
        tx.execute("UPDATE jobs SET state='running',phase='starting',started=?2,completed=0,total=0,work_completed=0,work_total=0,rendered_seconds=0,duration=NULL,synthesis_seconds=NULL,bytes=NULL,synthesis_attempts=synthesis_attempts+1,node_id=?3,encoding_node=NULL WHERE id=?1", params![id,now(),node])?;
        let item = tx.query_row(
            &format!("SELECT {JOB_COLS} FROM jobs WHERE id=?1"),
            [id],
            job,
        )?;
        tx.commit()?;
        Ok(Some(item))
    }

    pub fn get_job(&self, id: &str) -> Result<Option<Job>> {
        Ok(self
            .lock()?
            .query_row(
                &format!("SELECT {JOB_COLS} FROM jobs WHERE id=?1"),
                [id],
                job,
            )
            .optional()?)
    }
    pub fn jobs(&self, id: Option<i64>, limit: i64) -> Result<Vec<Job>> {
        let conn = self.lock()?;
        let mut stmt = conn.prepare(&format!("SELECT {JOB_COLS} FROM jobs WHERE (?1 IS NULL OR user_id=?1) ORDER BY seq DESC LIMIT ?2"))?;
        let rows = stmt
            .query_map(params![id, limit], job)?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(rows)
    }
    pub fn users(&self) -> Result<Vec<User>> {
        let conn = self.lock()?;
        let mut stmt = conn.prepare(&format!(
            "SELECT {USER_COLS} FROM users WHERE id<>0 ORDER BY seen DESC LIMIT 200"
        ))?;
        let rows = stmt
            .query_map([], user)?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(rows)
    }
    pub fn active_telegram_chats(&self) -> Result<Vec<i64>> {
        let conn = self.lock()?;
        let mut stmt = conn.prepare(
            "SELECT DISTINCT j.chat_id FROM jobs j JOIN users u ON u.id=j.user_id
             WHERE j.chat_id IS NOT NULL AND u.blocked=0
             AND ((j.state='running' AND j.cancel_requested=0)
                  OR (j.state='completed' AND j.delivery='sending'))",
        )?;
        let chats = stmt
            .query_map([], |row| row.get::<_, i64>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(chats)
    }
    pub fn position(&self, id: &str) -> Result<i64> {
        Ok(self.lock()?.query_row("SELECT COUNT(*) FROM jobs WHERE state='queued' AND seq<=(SELECT seq FROM jobs WHERE id=?1) AND (engine LIKE '%-rknn-%' OR engine LIKE '%-cm5-%')=(SELECT engine LIKE '%-rknn-%' OR engine LIKE '%-cm5-%' FROM jobs WHERE id=?1)", [id], |r| r.get(0))?)
    }
    pub fn progress_snapshot(&self) -> Result<ProgressSnapshot> {
        let conn = self.lock()?;
        let mut stmt = conn.prepare(&format!("SELECT {JOB_COLS} FROM jobs WHERE state IN ('queued','running') OR status_tracking=1 ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,seq"))?;
        let jobs = stmt
            .query_map([], job)?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let paused = conn
            .query_row("SELECT value FROM settings WHERE key='paused'", [], |row| {
                row.get::<_, String>(0)
            })
            .optional()?
            .as_deref()
            == Some("1");
        let mut rates = conn.prepare("SELECT engine, SUM(synthesis_seconds)/SUM(chars/speed) FROM (SELECT engine, synthesis_seconds, chars, speed FROM jobs WHERE state='completed' AND synthesis_seconds>0 AND chars>=250 AND speed>0 ORDER BY seq DESC LIMIT 200) GROUP BY engine")?;
        let engine_rates = rates
            .query_map([], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, f64>(1)?))
            })?
            .collect::<rusqlite::Result<HashMap<_, _>>>()?;
        Ok(ProgressSnapshot {
            jobs,
            paused,
            engine_rates,
            slots: Vec::new(),
        })
    }
    pub fn encoding_node(&self, id: &str, node: &str) -> Result<()> {
        self.lock()?.execute(
            "UPDATE jobs SET encoding_node=?2 WHERE id=?1 AND state='running'",
            params![id, node],
        )?;
        Ok(())
    }
    pub fn requeue_busy(&self, id: &str) -> Result<bool> {
        Ok(self.lock()?.execute("UPDATE jobs SET state='queued',phase='queued',started=NULL,node_id=NULL,synthesis_attempts=max(0,synthesis_attempts-1) WHERE id=?1 AND state='running' AND phase='starting' AND cancel_requested=0", [id])?==1)
    }
    pub fn requeue_unstarted(&self, id: &str) -> Result<bool> {
        Ok(self.lock()?.execute("UPDATE jobs SET state='queued',phase='queued',started=NULL,node_id=NULL WHERE id=?1 AND state='running' AND phase='starting' AND synthesis_attempts<3 AND cancel_requested=0",[id])?==1)
    }
    pub fn progress(
        &self,
        id: &str,
        completed: i64,
        total: i64,
        work_completed: i64,
        work_total: i64,
        rendered_seconds: f64,
    ) -> Result<()> {
        self.lock()?.execute(
            "UPDATE jobs SET phase='synthesizing',completed=?2,total=?3,work_completed=?4,work_total=?5,rendered_seconds=?6 WHERE id=?1 AND state='running'",
            params![id, completed, total, work_completed, work_total, rendered_seconds],
        )?;
        Ok(())
    }
    pub fn begin_encoding(&self, id: &str, duration: f64, seconds: f64) -> Result<()> {
        self.lock()?.execute("UPDATE jobs SET phase='encoding',completed=total,work_completed=work_total,rendered_seconds=?2,duration=?2,synthesis_seconds=?3 WHERE id=?1 AND state='running'", params![id,duration,seconds])?;
        Ok(())
    }
    pub fn record_status(
        &self,
        item: &Job,
        message_id: i64,
        text: &str,
        terminal: bool,
    ) -> Result<()> {
        self.lock()?.execute("UPDATE jobs SET status_message_id=?2,status_text=?3,status_tracking=CASE WHEN ?4 AND state=?5 AND delivery=?6 AND synthesis_attempts=?7 AND delivery_attempts=?8 THEN 0 ELSE status_tracking END WHERE id=?1 AND status_tracking=1",
            params![item.id,message_id,text,terminal,item.state,item.delivery,item.synthesis_attempts,item.delivery_attempts])?;
        Ok(())
    }
    pub fn disable_status(&self, id: &str) -> Result<()> {
        self.lock()?
            .execute("UPDATE jobs SET status_tracking=0 WHERE id=?1", [id])?;
        Ok(())
    }
    pub fn cancelled(&self, id: &str) -> Result<bool> {
        Ok(self
            .lock()?
            .query_row("SELECT cancel_requested FROM jobs WHERE id=?1", [id], |r| {
                r.get(0)
            })?)
    }
    pub fn finish(&self, id: &str, duration: f64, seconds: f64, bytes: i64) -> Result<bool> {
        let changed = self.lock()?.execute("UPDATE jobs SET state='completed',phase='completed',finished=?2,duration=?3,synthesis_seconds=?4,bytes=?5,
            delivery=CASE WHEN chat_id IS NULL THEN 'local' ELSE 'pending' END WHERE id=?1 AND state='running' AND cancel_requested=0",
            params![id,now(),duration,seconds,bytes])?;
        Ok(changed == 1)
    }
    pub fn fail(&self, id: &str, message: &str) -> Result<()> {
        self.lock()?.execute("UPDATE jobs SET state=CASE WHEN cancel_requested=1 THEN 'cancelled' ELSE 'failed' END,
            phase=CASE WHEN cancel_requested=1 THEN 'cancelled' ELSE 'failed' END,finished=?2,error=?3,
            delivery=CASE WHEN chat_id IS NULL THEN 'local' WHEN EXISTS(SELECT 1 FROM users WHERE id=user_id AND blocked=1) THEN 'failed' ELSE 'pending' END WHERE id=?1 AND state='running'", params![id,now(),message])?;
        Ok(())
    }
    pub fn cancel(&self, id: &str, owner: Option<i64>) -> Result<bool> {
        let changed = self.lock()?.execute("UPDATE jobs SET cancel_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
            phase=CASE WHEN state='queued' THEN 'cancelled' ELSE 'cancelling' END,finished=CASE WHEN state='queued' THEN ?3 ELSE finished END,
            delivery=CASE WHEN state='queued' THEN CASE WHEN chat_id IS NULL THEN 'local' ELSE 'pending' END ELSE delivery END
            WHERE id=?1 AND (?2 IS NULL OR user_id=?2) AND state IN ('queued','running')",params![id,owner,now()])?;
        Ok(changed == 1)
    }
    pub fn retry(&self, id: &str, owner: Option<i64>, cfg: &Config) -> Result<bool> {
        let mut conn = self.lock()?;
        let tx = conn.transaction()?;
        let active: i64 = tx.query_row(
            "SELECT COUNT(*) FROM jobs WHERE state IN ('running','queued')",
            [],
            |r| r.get(0),
        )?;
        if active >= cfg.queue_limit {
            bail!("The queue is full");
        }
        if let Some(uid) = owner {
            let own: i64 = tx.query_row(
                "SELECT COUNT(*) FROM jobs WHERE user_id=?1 AND state IN ('running','queued')",
                [uid],
                |r| r.get(0),
            )?;
            if own >= cfg.per_user_limit {
                bail!("Your active job limit is reached");
            }
        }
        let n = tx.execute("UPDATE jobs SET state='queued',phase='queued',started=NULL,finished=NULL,error=NULL,completed=0,total=0,work_completed=0,work_total=0,rendered_seconds=0,cancel_requested=0,duration=NULL,synthesis_seconds=NULL,bytes=NULL,node_id=NULL,encoding_node=NULL,
            delivery='waiting',delivery_error=NULL,delivery_attempts=0,delivered_parts=0,status_tracking=chat_id IS NOT NULL WHERE id=?1 AND (?2 IS NULL OR user_id=?2)
            AND state IN ('failed','cancelled') AND delivery NOT IN ('sending','expired') AND text<>'' AND synthesis_attempts<3 AND EXISTS(SELECT 1 FROM users WHERE id=user_id AND blocked=0)",params![id,owner])?;
        tx.commit()?;
        Ok(n == 1)
    }
    pub fn block(&self, id: i64, blocked: bool) -> Result<bool> {
        if id == 0 {
            return Ok(false);
        }
        let mut conn = self.lock()?;
        let tx = conn.transaction()?;
        let n = tx.execute(
            "UPDATE users SET blocked=?2 WHERE id=?1",
            params![id, blocked],
        )?;
        if blocked {
            tx.execute("UPDATE jobs SET status_tracking=0 WHERE user_id=?1", [id])?;
            tx.execute("UPDATE jobs SET cancel_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
                phase=CASE WHEN state='queued' THEN 'cancelled' ELSE 'cancelling' END,finished=CASE WHEN state='queued' THEN ?2 ELSE finished END
                WHERE user_id=?1 AND state IN ('queued','running')",params![id,now()])?;
            tx.execute("UPDATE jobs SET delivery='failed',delivery_error='Account blocked' WHERE user_id=?1 AND delivery='pending'",[id])?;
        }
        tx.commit()?;
        Ok(n == 1)
    }
    pub fn setting(&self, key: &str) -> Result<Option<String>> {
        Ok(self
            .lock()?
            .query_row("SELECT value FROM settings WHERE key=?1", [key], |r| {
                r.get(0)
            })
            .optional()?)
    }
    pub fn set_setting(&self, key: &str, value: &str) -> Result<()> {
        self.lock()?.execute("INSERT INTO settings(key,value) VALUES(?1,?2) ON CONFLICT(key) DO UPDATE SET value=excluded.value",params![key,value])?;
        Ok(())
    }
    pub fn counts(&self) -> Result<serde_json::Value> {
        let conn = self.lock()?;
        let mut map = serde_json::Map::new();
        for state in ["queued", "running", "completed", "failed", "cancelled"] {
            let count: i64 =
                conn.query_row("SELECT COUNT(*) FROM jobs WHERE state=?1", [state], |r| {
                    r.get(0)
                })?;
            map.insert(state.into(), count.into());
        }
        let users: i64 =
            conn.query_row("SELECT COUNT(*) FROM users WHERE id<>0", [], |r| r.get(0))?;
        let audio: f64 = conn.query_row(
            "SELECT COALESCE(SUM(duration),0.0) FROM jobs WHERE state='completed'",
            [],
            |r| r.get(0),
        )?;
        map.insert("users".into(), users.into());
        map.insert("audio_seconds".into(), audio.into());
        Ok(serde_json::Value::Object(map))
    }
    pub fn claim_delivery(&self) -> Result<Option<Job>> {
        let mut conn = self.lock()?;
        let tx = conn.transaction()?;
        let id:Option<String>=tx.query_row("SELECT id FROM jobs WHERE delivery='pending' AND next_attempt<=?1 AND NOT EXISTS(SELECT 1 FROM users WHERE id=user_id AND blocked=1) ORDER BY seq LIMIT 1",[now()],|r|r.get(0)).optional()?;
        let Some(id) = id else { return Ok(None) };
        tx.execute(
            "UPDATE jobs SET delivery='sending',delivery_attempts=delivery_attempts+1 WHERE id=?1",
            [&id],
        )?;
        let item = tx.query_row(
            &format!("SELECT {JOB_COLS} FROM jobs WHERE id=?1"),
            [id],
            job,
        )?;
        tx.commit()?;
        Ok(Some(item))
    }
    pub fn mark_part(&self, id: &str, part: i64) -> Result<()> {
        self.lock()?.execute(
            "UPDATE jobs SET delivered_parts=?2 WHERE id=?1 AND delivery='sending'",
            params![id, part],
        )?;
        Ok(())
    }
    pub fn delivery_done(&self, id: &str) -> Result<()> {
        self.lock()?.execute(
            "UPDATE jobs SET delivery='sent',delivery_error=NULL WHERE id=?1",
            [id],
        )?;
        Ok(())
    }
    pub fn delivery_failed(&self, id: &str, message: &str, attempts: i64) -> Result<()> {
        let state = if attempts >= 3 { "failed" } else { "pending" };
        self.lock()?.execute(
            "UPDATE jobs SET delivery=?2,delivery_error=?3,next_attempt=?4 WHERE id=?1",
            params![id, state, message, now() + attempts * 30],
        )?;
        Ok(())
    }
    pub fn resend(&self, id: &str, owner: Option<i64>) -> Result<bool> {
        Ok(self.lock()?.execute("UPDATE jobs SET delivery='pending',delivery_attempts=0,delivery_error=NULL,next_attempt=0,status_tracking=1 WHERE id=?1 AND (?2 IS NULL OR user_id=?2) AND state='completed' AND delivery='failed' AND bytes IS NOT NULL AND chat_id IS NOT NULL AND EXISTS(SELECT 1 FROM users WHERE id=user_id AND blocked=0)",params![id,owner])?==1)
    }
    pub fn expired(&self, cutoff: i64) -> Result<Vec<String>> {
        let conn = self.lock()?;
        let mut stmt=conn.prepare("SELECT id FROM jobs WHERE finished<?1 AND state IN ('completed','failed','cancelled') AND delivery<>'sending' AND (bytes IS NOT NULL OR text<>'') AND NOT EXISTS (SELECT 1 FROM studio_segments WHERE job_id=jobs.id AND state='rendering')")?;
        let result = stmt
            .query_map([cutoff], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(result)
    }
    pub fn begin_expire(&self, id: &str, cutoff: i64) -> Result<bool> {
        // Claim expiry before removing artifacts so a concurrent delivery or retry cannot start.
        Ok(self.lock()?.execute("UPDATE jobs SET delivery='expired' WHERE id=?1 AND finished<?2 AND state IN ('completed','failed','cancelled') AND delivery<>'sending' AND NOT EXISTS (SELECT 1 FROM studio_segments WHERE job_id=jobs.id AND state='rendering')",params![id,cutoff])? == 1)
    }
    pub fn expire(&self, id: &str) -> Result<()> {
        self.lock()?.execute(
            "UPDATE jobs SET bytes=NULL,text='' WHERE id=?1 AND delivery='expired'",
            [id],
        )?;
        Ok(())
    }
}
