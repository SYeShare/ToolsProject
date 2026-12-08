import hashlib
import os
import sqlite3
import shutil
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import json

OWNER = "local"
MOCK = "mock-default"
ACTIVE = ("queued", "running", "cancel_requested")
TERMINAL = ("completed", "failed", "cancelled", "interrupted")
DISK_RESERVE_BYTES = 64 * 1024 * 1024
WAL_RETAIN_BYTES = 16 * 1024 * 1024


def sqlite_primary(error):
    return getattr(error,"sqlite_errorcode",0) & 255


def uid():
    return str(uuid4())


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


SCHEMA = """
CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, checksum TEXT NOT NULL);
CREATE TABLE owners(id TEXT PRIMARY KEY, display_name TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE model_profiles(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id), label TEXT NOT NULL, provider TEXT NOT NULL CHECK(provider='mock'), model_name TEXT NOT NULL, context_tokens INTEGER NOT NULL, temperature REAL NOT NULL, max_output_tokens INTEGER NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL);
CREATE TABLE characters(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id), name TEXT NOT NULL, persona TEXT NOT NULL, style TEXT NOT NULL, background TEXT NOT NULL, boundaries TEXT NOT NULL, model_profile_id TEXT NOT NULL REFERENCES model_profiles(id), enabled INTEGER NOT NULL, archived_at TEXT, revision INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE conversations(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id), kind TEXT NOT NULL CHECK(kind='private'), title TEXT NOT NULL, created_at TEXT NOT NULL, archived_at TEXT, revision INTEGER NOT NULL);
CREATE TABLE members(conversation_id TEXT NOT NULL REFERENCES conversations(id), character_id TEXT NOT NULL REFERENCES characters(id), joined_at TEXT NOT NULL, history_from_seq INTEGER NOT NULL DEFAULT 1, left_at TEXT, PRIMARY KEY(conversation_id,character_id));
CREATE TABLE messages(id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id), seq INTEGER NOT NULL, sender_kind TEXT NOT NULL, character_id TEXT REFERENCES characters(id), display_name_snapshot TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL, client_message_id TEXT, run_id TEXT REFERENCES runs(id), created_at TEXT NOT NULL, UNIQUE(conversation_id,seq), UNIQUE(conversation_id,client_message_id));
CREATE TABLE runs(id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id), trigger_message_id TEXT NOT NULL REFERENCES messages(id), status TEXT NOT NULL, max_turns INTEGER NOT NULL DEFAULT 1, current_turn INTEGER NOT NULL DEFAULT 0, execution_token TEXT, error_code TEXT, created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT, retry_of TEXT REFERENCES runs(id), retry_key TEXT, UNIQUE(retry_of,retry_key));
CREATE UNIQUE INDEX one_active_run ON runs(conversation_id) WHERE status IN ('queued','running','cancel_requested');
CREATE TABLE turns(id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), turn_index INTEGER NOT NULL, character_id TEXT NOT NULL REFERENCES characters(id), character_revision INTEGER NOT NULL, model_snapshot_json TEXT NOT NULL, status TEXT NOT NULL, message_id TEXT REFERENCES messages(id), error_code TEXT, UNIQUE(run_id,turn_index));
CREATE TABLE usage(id TEXT PRIMARY KEY, turn_id TEXT NOT NULL REFERENCES turns(id), attempt_no INTEGER NOT NULL, input_tokens INTEGER, output_tokens INTEGER, estimated_cost REAL, currency TEXT, status TEXT NOT NULL, reserved_tokens INTEGER NOT NULL, created_at TEXT NOT NULL, UNIQUE(turn_id,attempt_no));
CREATE TABLE events(run_id TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL, name TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(run_id,seq));
"""


class Store:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(root / "cyberlife.sqlite3", isolation_level=None)
        self.root = root
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA journal_size_limit="+str(WAL_RETAIN_BYTES))
        self.conn.execute("PRAGMA wal_autocheckpoint=1000")
        try:
            self.migrate()
        except BaseException:
            self.conn.close()
            raise

    def migrate(self):
        c = self.conn
        version = c.execute("PRAGMA user_version").fetchone()[0]
        checksum = hashlib.sha256(SCHEMA.encode()).hexdigest()
        if version == 0:
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
                raise RuntimeError("Refusing to overwrite an unknown database")
            with self.tx():
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        c.execute(statement)
                c.execute("INSERT INTO schema_migrations VALUES(1,?,?)", (now(),checksum))
                c.execute("INSERT INTO owners VALUES(?,?,?)", (OWNER,"Local user",now()))
                c.execute("INSERT INTO model_profiles VALUES(?,?,?,?,?,?,?,?,?,?)",
                          (MOCK,OWNER,"本地 Mock","mock","mock-v1",32768,0.7,2048,1,1))
                c.execute("PRAGMA user_version=1")
            version = 1
        elif version not in (1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46) or self.one("SELECT checksum FROM schema_migrations WHERE version=1") != {"checksum": checksum}:
            raise RuntimeError("Unsupported or changed database schema; migration required")
        migration = """CREATE TABLE model_profiles_v2(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id), label TEXT NOT NULL, provider TEXT NOT NULL CHECK(provider IN ('mock','openai_compatible')), model_name TEXT NOT NULL, context_tokens INTEGER NOT NULL, temperature REAL NOT NULL, max_output_tokens INTEGER NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL, base_url TEXT NOT NULL DEFAULT '', secret_ref TEXT NOT NULL DEFAULT '')"""
        checksum2 = hashlib.sha256(migration.encode()).hexdigest()
        if version >= 2:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=2") != {"checksum":checksum2}:
                raise RuntimeError("Unsupported schema v2 checksum")
        else:
            self.migrate_v2(migration,checksum2)
        migration3 = "CREATE TABLE conversations_v3(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id), kind TEXT NOT NULL CHECK(kind IN ('private','group')), title TEXT NOT NULL, created_at TEXT NOT NULL, archived_at TEXT, revision INTEGER NOT NULL)"
        alter3 = "ALTER TABLE runs ADD COLUMN request_mention TEXT"
        member3 = "ALTER TABLE members ADD COLUMN position INTEGER NOT NULL DEFAULT 0"
        checksum3=hashlib.sha256((migration3+";"+alter3+";"+member3).encode()).hexdigest()
        if version>=3:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=3") != {"checksum":checksum3}:
                raise RuntimeError("Unsupported schema v3 checksum")
        else:
            self.migrate_v3(migration3,alter3,member3,checksum3)
        migration4 = "CREATE TABLE memories(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),character_id TEXT REFERENCES characters(id),content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 1000),status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),source_message_id TEXT REFERENCES messages(id),anchor_seq INTEGER NOT NULL,revision INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(conversation_id,source_message_id))"
        index4 = "CREATE INDEX memory_scope ON memories(conversation_id,status,anchor_seq)"
        checksum4=hashlib.sha256((migration4+";"+index4).encode()).hexdigest()
        if version>=4:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=4") != {"checksum":checksum4}:
                raise RuntimeError("Unsupported schema v4 checksum")
        else:
            self.migrate_v4(migration4,index4,checksum4)
        migration5 = (
            "CREATE TABLE relations(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),character_id TEXT NOT NULL REFERENCES characters(id),target TEXT NOT NULL,member_epoch TEXT NOT NULL,target_epoch TEXT NOT NULL,label TEXT NOT NULL,affinity INTEGER NOT NULL CHECK(affinity BETWEEN 0 AND 100),note TEXT NOT NULL,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),revision INTEGER NOT NULL,updated_at TEXT NOT NULL,UNIQUE(conversation_id,character_id,target,member_epoch,target_epoch))",
            "CREATE TABLE diaries(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),character_id TEXT NOT NULL REFERENCES characters(id),member_epoch TEXT NOT NULL,title TEXT NOT NULL,content TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),source_message_id TEXT REFERENCES messages(id),revision INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(conversation_id,character_id,source_message_id))",
            "CREATE INDEX diary_scope ON diaries(conversation_id,character_id,member_epoch,updated_at)"
        )
        checksum5=hashlib.sha256(";".join(migration5).encode()).hexdigest()
        if version>=5:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=5") != {"checksum":checksum5}:
                raise RuntimeError("Unsupported schema v5 checksum")
        else:
            self.migrate_v5(migration5,checksum5)
        migration6=(
            "ALTER TABLE model_profiles ADD COLUMN include_usage INTEGER NOT NULL DEFAULT 1 CHECK(include_usage IN (0,1))",
            "ALTER TABLE model_profiles ADD COLUMN secret_source TEXT NOT NULL DEFAULT 'env' CHECK(secret_source IN ('env','dpapi'))",
            "CREATE TABLE model_credentials(model_id TEXT PRIMARY KEY REFERENCES model_profiles(id),ciphertext BLOB NOT NULL)"
        )
        checksum6=hashlib.sha256(";".join(migration6).encode()).hexdigest()
        if version>=6:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=6") != {"checksum":checksum6}:
                raise RuntimeError("Unsupported schema v6 checksum")
        else:
            self.migrate_v6(migration6,checksum6)
        migration7="CREATE TABLE draft_jobs(run_id TEXT PRIMARY KEY REFERENCES runs(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),kind TEXT NOT NULL CHECK(kind IN ('memory','diary')),request_key TEXT NOT NULL,outcome TEXT,result_id TEXT,UNIQUE(conversation_id,request_key))"
        checksum7=hashlib.sha256(migration7.encode()).hexdigest()
        if version>=7:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=7") != {"checksum":checksum7}:
                raise RuntimeError("Unsupported schema v7 checksum")
        else:
            self.backup(6)
            with self.tx():
                c.execute(migration7)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(7,?,?)",(now(),checksum7))
                c.execute("PRAGMA user_version=7")
        migration8=(
            "CREATE TABLE scheduled_jobs(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),character_id TEXT NOT NULL REFERENCES characters(id),title TEXT NOT NULL,content TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('greeting','reminder')),frequency TEXT NOT NULL CHECK(frequency IN ('daily','once')),local_date TEXT,clock TEXT NOT NULL,offset_minutes INTEGER NOT NULL,quiet_start TEXT NOT NULL,quiet_end TEXT NOT NULL,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),next_due_at TEXT,revision INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,archived_at TEXT)",
            "CREATE TABLE scheduled_occurrences(job_id TEXT NOT NULL REFERENCES scheduled_jobs(id),scheduled_at TEXT NOT NULL,recorded_at TEXT NOT NULL,character_id TEXT NOT NULL REFERENCES characters(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),title TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('sent','skipped')),reason TEXT,message_id TEXT REFERENCES messages(id),PRIMARY KEY(job_id,scheduled_at))",
            "CREATE INDEX scheduled_due ON scheduled_jobs(enabled,next_due_at)",
            "CREATE INDEX scheduled_history ON scheduled_occurrences(recorded_at)",
            "CREATE TABLE scheduler_state(id INTEGER PRIMARY KEY CHECK(id=1),paused INTEGER NOT NULL CHECK(paused IN (0,1)))",
            "INSERT INTO scheduler_state VALUES(1,0)"
        )
        checksum8=hashlib.sha256(";".join(migration8).encode()).hexdigest()
        if version>=8:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=8") != {"checksum":checksum8}:
                raise RuntimeError("Unsupported schema v8 checksum")
        else:
            self.backup(7)
            with self.tx():
                for sql in migration8:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(8,?,?)",(now(),checksum8))
                c.execute("PRAGMA user_version=8")
        migration9=(
            "ALTER TABLE scheduled_jobs ADD COLUMN generation TEXT NOT NULL DEFAULT 'text' CHECK(generation IN ('text','ai'))",
            "ALTER TABLE scheduled_jobs ADD COLUMN window_end TEXT",
            "ALTER TABLE scheduled_jobs ADD COLUMN idle_minutes INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE scheduled_jobs ADD COLUMN turns INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE scheduled_jobs ADD COLUMN approval_json TEXT",
            "CREATE TABLE proactive_runs(run_id TEXT PRIMARY KEY REFERENCES runs(id),job_id TEXT NOT NULL REFERENCES scheduled_jobs(id),scheduled_at TEXT NOT NULL,job_revision INTEGER NOT NULL,UNIQUE(job_id,scheduled_at),FOREIGN KEY(job_id,scheduled_at) REFERENCES scheduled_occurrences(job_id,scheduled_at))"
        )
        checksum9=hashlib.sha256(";".join(migration9).encode()).hexdigest()
        if version>=9:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=9") != {"checksum":checksum9}:
                raise RuntimeError("Unsupported schema v9 checksum")
        else:
            self.backup(8)
            with self.tx():
                for sql in migration9:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(9,?,?)",(now(),checksum9))
                c.execute("PRAGMA user_version=9")
        migration10=(
            "CREATE TABLE channels(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),platform TEXT NOT NULL CHECK(platform IN ('qq','x','bilibili')),mode TEXT NOT NULL CHECK(mode IN ('mock','manual','x_api')),label TEXT NOT NULL,account_id TEXT NOT NULL,destination TEXT NOT NULL,enabled INTEGER NOT NULL,allow_read INTEGER NOT NULL,allow_write INTEGER NOT NULL,revision INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)",
            "CREATE TABLE inbound_events(id TEXT PRIMARY KEY,channel_id TEXT NOT NULL REFERENCES channels(id),external_id TEXT NOT NULL,actor_id TEXT NOT NULL,destination TEXT NOT NULL,content TEXT NOT NULL,source TEXT NOT NULL,received_at TEXT NOT NULL,channel_revision INTEGER NOT NULL,UNIQUE(channel_id,external_id))",
            "CREATE TABLE outbox(id TEXT PRIMARY KEY,channel_id TEXT NOT NULL REFERENCES channels(id),channel_revision INTEGER NOT NULL,platform TEXT NOT NULL,mode TEXT NOT NULL,account_id TEXT NOT NULL,destination TEXT NOT NULL,title TEXT NOT NULL,content TEXT NOT NULL,source_id TEXT REFERENCES inbound_events(id),status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','sending','sent','failed','unknown','confirmed_sent','confirmed_failed','manual_done')),revision INTEGER NOT NULL,approved_digest TEXT,approved_until TEXT,attempted_at TEXT,external_id TEXT,error_code TEXT,resolution_note TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)",
            "CREATE TABLE channel_reads(id TEXT PRIMARY KEY,channel_id TEXT NOT NULL REFERENCES channels(id),external_id TEXT NOT NULL,created_at TEXT NOT NULL)",
            "CREATE INDEX outbox_attempted ON outbox(attempted_at)"
        )
        checksum10=hashlib.sha256(";".join(migration10).encode()).hexdigest()
        if version>=10:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=10") != {"checksum":checksum10}:
                raise RuntimeError("Unsupported schema v10 checksum")
        else:
            self.backup(9)
            with self.tx():
                for sql in migration10:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(10,?,?)",(now(),checksum10))
                c.execute("PRAGMA user_version=10")
        migration11=(
            "CREATE TABLE memory_policy_defaults(owner_id TEXT PRIMARY KEY REFERENCES owners(id),mode TEXT NOT NULL CHECK(mode IN ('off','confirm','auto')))",
            "INSERT INTO memory_policy_defaults VALUES('"+OWNER+"','off')",
            "CREATE TABLE conversation_memory_policies(conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),mode TEXT NOT NULL CHECK(mode IN ('off','confirm','auto')),revision INTEGER NOT NULL,grant_json TEXT,updated_at TEXT NOT NULL)"
        )
        checksum11=hashlib.sha256(";".join(migration11).encode()).hexdigest()
        if version>=11:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=11") != {"checksum":checksum11}:
                raise RuntimeError("Unsupported schema v11 checksum")
        else:
            self.backup(10)
            with self.tx():
                for sql in migration11:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(11,?,?)",(now(),checksum11))
                c.execute("PRAGMA user_version=11")
        migration12=(
            "CREATE TABLE lan_settings(owner_id TEXT PRIMARY KEY REFERENCES owners(id),urls_json TEXT,revision INTEGER NOT NULL)",
            "INSERT INTO lan_settings VALUES('"+OWNER+"',NULL,0)",
            "CREATE TABLE model_prices(model_id TEXT PRIMARY KEY REFERENCES model_profiles(id),target_json TEXT NOT NULL,price_json TEXT NOT NULL,revision INTEGER NOT NULL,updated_at TEXT NOT NULL)",
            "CREATE TABLE money_budgets(currency TEXT PRIMARY KEY,daily_nanos INTEGER,monthly_nanos INTEGER,revision INTEGER NOT NULL)",
            "CREATE TABLE billing_entries(usage_id TEXT PRIMARY KEY REFERENCES usage(id),price_json TEXT NOT NULL,currency TEXT,reserved_nanos INTEGER,cost_nanos INTEGER,cached_tokens INTEGER,source TEXT NOT NULL CHECK(source IN ('live','backfill')))"
        )
        checksum12=hashlib.sha256(";".join(migration12).encode()).hexdigest()
        if version>=12:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=12") != {"checksum":checksum12}:
                raise RuntimeError("Unsupported schema v12 checksum")
        else:
            self.backup(11)
            with self.tx():
                for sql in migration12:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(12,?,?)",(now(),checksum12))
                c.execute("PRAGMA user_version=12")
        migration13=(
            "ALTER TABLE model_profiles ADD COLUMN archived_at TEXT",
            "CREATE TABLE diagnostic_runs(run_id TEXT PRIMARY KEY REFERENCES runs(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),character_id TEXT NOT NULL REFERENCES characters(id),detail TEXT)",
            "CREATE TABLE info_calls(id TEXT PRIMARY KEY,kind TEXT NOT NULL CHECK(kind IN ('weather','search')),created_at TEXT NOT NULL)"
        )
        checksum13=hashlib.sha256(";".join(migration13).encode()).hexdigest()
        if version>=13:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=13") != {"checksum":checksum13}:
                raise RuntimeError("Unsupported schema v13 checksum")
        else:
            self.backup(12)
            with self.tx():
                for sql in migration13:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(13,?,?)",(now(),checksum13))
                c.execute("PRAGMA user_version=13")
        migration14=(
            "CREATE TABLE info_network(id INTEGER PRIMARY KEY CHECK(id=1),mode TEXT NOT NULL CHECK(mode IN ('direct','system','manual')),proxy TEXT NOT NULL,revision INTEGER NOT NULL)",
            "INSERT INTO info_network VALUES(1,'direct','',0)"
        )
        checksum14=hashlib.sha256(";".join(migration14).encode()).hexdigest()
        if version>=14:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=14") != {"checksum":checksum14}:
                raise RuntimeError("Unsupported schema v14 checksum")
        else:
            self.backup(13)
            with self.tx():
                for sql in migration14:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(14,?,?)",(now(),checksum14))
                c.execute("PRAGMA user_version=14")
        migration15=(
            "CREATE TABLE info_policies(conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),mode TEXT NOT NULL CHECK(mode IN ('off','confirm','auto')),revision INTEGER NOT NULL,guard TEXT,expires_at TEXT)",
            "CREATE TABLE info_audit(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),kind TEXT NOT NULL,query TEXT NOT NULL,status TEXT NOT NULL,source TEXT,elapsed_ms INTEGER,error_code TEXT,created_at TEXT NOT NULL)",
            "CREATE INDEX info_audit_conv ON info_audit(conversation_id,created_at)"
        )
        checksum15=hashlib.sha256(";".join(migration15).encode()).hexdigest()
        if version>=15:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=15") != {"checksum":checksum15}:
                raise RuntimeError("Unsupported schema v15 checksum")
        else:
            self.backup(14)
            with self.tx():
                for sql in migration15:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(15,?,?)",(now(),checksum15))
                c.execute("PRAGMA user_version=15")
        migration16=(
            "ALTER TABLE scheduled_jobs ADD COLUMN include_memory INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE scheduled_jobs ADD COLUMN include_relation INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE scheduled_jobs ADD COLUMN cooldown_minutes INTEGER NOT NULL DEFAULT 0",
            "UPDATE info_policies SET mode='confirm',guard=NULL,expires_at=NULL,revision=revision+1 WHERE mode='auto'"
        )
        checksum16=hashlib.sha256(";".join(migration16).encode()).hexdigest()
        if version>=16:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=16") != {"checksum":checksum16}:
                raise RuntimeError("Unsupported schema v16 checksum")
        else:
            self.backup(15)
            with self.tx():
                for sql in migration16:
                    c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(16,?,?)",(now(),checksum16))
                c.execute("PRAGMA user_version=16")
        migration17=(
            "ALTER TABLE info_network ADD COLUMN search_provider TEXT CHECK(search_provider IN ('brave','tavily','deepseek','off'))",
            "ALTER TABLE info_network ADD COLUMN daily_search_limit INTEGER CHECK(daily_search_limit BETWEEN 0 AND 1000)",
            "ALTER TABLE info_network ADD COLUMN daily_weather_limit INTEGER CHECK(daily_weather_limit BETWEEN 0 AND 1000)",
            "ALTER TABLE info_network ADD COLUMN fetch_enabled INTEGER CHECK(fetch_enabled IN (0,1))",
            "ALTER TABLE info_network ADD COLUMN daily_native_limit INTEGER NOT NULL DEFAULT 0 CHECK(daily_native_limit BETWEEN 0 AND 100)",
            "CREATE TABLE native_tool_runs(run_id TEXT PRIMARY KEY REFERENCES runs(id),created_at TEXT NOT NULL)",
            "CREATE TABLE info_request_details(call_id TEXT PRIMARY KEY REFERENCES info_calls(id),provider TEXT NOT NULL,operation TEXT NOT NULL,status TEXT NOT NULL,elapsed_ms INTEGER,cost_mills INTEGER)",
            "UPDATE info_policies SET mode='confirm',guard=NULL,expires_at=NULL,revision=revision+1 WHERE mode='auto'"
        )
        checksum17=hashlib.sha256(";".join(migration17).encode()).hexdigest()
        if version>=17:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=17") != {"checksum":checksum17}:
                raise RuntimeError("Unsupported schema v17 checksum")
        else:
            self.backup(16)
            with self.tx():
                for sql in migration17:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(17,?,?)",(now(),checksum17))
                c.execute("PRAGMA user_version=17")
        migration18=(
            "CREATE TABLE media_settings(id INTEGER PRIMARY KEY CHECK(id=1),daily_stt_limit INTEGER NOT NULL CHECK(daily_stt_limit BETWEEN 0 AND 100),daily_tts_limit INTEGER NOT NULL CHECK(daily_tts_limit BETWEEN 0 AND 100),revision INTEGER NOT NULL)",
            "INSERT INTO media_settings VALUES(1,10,20,1)",
            "CREATE TABLE media_profiles(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),label TEXT NOT NULL,capability TEXT NOT NULL CHECK(capability IN ('stt','tts')),adapter TEXT NOT NULL CHECK(adapter='mock'),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),revision INTEGER NOT NULL,created_at TEXT NOT NULL,archived_at TEXT)",
            "INSERT INTO media_profiles VALUES('mock-stt','local','本地模拟 STT','stt','mock',0,1,'1970-01-01T00:00:00+00:00',NULL)",
            "INSERT INTO media_profiles VALUES('mock-tts','local','本地模拟 TTS','tts','mock',0,1,'1970-01-01T00:00:00+00:00',NULL)",
            "CREATE TABLE media_jobs(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),profile_id TEXT NOT NULL REFERENCES media_profiles(id),profile_label TEXT NOT NULL,profile_revision INTEGER NOT NULL,capability TEXT NOT NULL CHECK(capability IN ('stt','tts')),client_key TEXT NOT NULL,request_hash TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('running','completed','failed','unknown')),day_utc TEXT NOT NULL,created_at TEXT NOT NULL,ended_at TEXT,elapsed_ms INTEGER,error_code TEXT,result_json TEXT,UNIQUE(owner_id,client_key))",
            "CREATE INDEX media_jobs_day ON media_jobs(owner_id,capability,day_utc)",
            "CREATE TABLE media_usage(job_id TEXT PRIMARY KEY REFERENCES media_jobs(id),unit TEXT NOT NULL,quantity_actual INTEGER,status TEXT NOT NULL CHECK(status IN ('reserved','mock','mock_failed','unknown')))"
        )
        checksum18=hashlib.sha256(";".join(migration18).encode()).hexdigest()
        if version>=18:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=18") != {"checksum":checksum18}:
                raise RuntimeError("Unsupported schema v18 checksum")
        else:
            self.backup(17)
            with self.tx():
                for sql in migration18:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(18,?,?)",(now(),checksum18))
                c.execute("PRAGMA user_version=18")
        migration19=(
            "CREATE TABLE stt_settings(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),daily_calls INTEGER NOT NULL CHECK(daily_calls BETWEEN 0 AND 100),daily_seconds INTEGER NOT NULL CHECK(daily_seconds BETWEEN 0 AND 3600),daily_budget_micros INTEGER NOT NULL CHECK(daily_budget_micros BETWEEN 0 AND 1000000),revision INTEGER NOT NULL)",
            "INSERT INTO stt_settings VALUES(1,0,0,0,0,1)",
            "CREATE TABLE stt_requests(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),provider TEXT NOT NULL CHECK(provider IN ('mock','openai')),profile_id TEXT NOT NULL,client_key TEXT NOT NULL,request_hash TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('running','completed','failed','unknown')),day_utc TEXT NOT NULL,duration_ms INTEGER NOT NULL CHECK(duration_ms BETWEEN 1 AND 60000),estimated_micros INTEGER NOT NULL CHECK(estimated_micros>=0),created_at TEXT NOT NULL,ended_at TEXT,error_code TEXT,UNIQUE(owner_id,client_key))",
            "CREATE INDEX stt_requests_day ON stt_requests(owner_id,provider,day_utc)"
        )
        checksum19=hashlib.sha256(";".join(migration19).encode()).hexdigest()
        if version>=19:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=19") != {"checksum":checksum19}:
                raise RuntimeError("Unsupported schema v19 checksum")
        else:
            self.backup(18)
            with self.tx():
                for sql in migration19:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(19,?,?)",(now(),checksum19))
                c.execute("PRAGMA user_version=19")
        migration20=(
            "CREATE TABLE tts_settings(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),daily_calls INTEGER NOT NULL CHECK(daily_calls BETWEEN 0 AND 100),daily_characters INTEGER NOT NULL CHECK(daily_characters BETWEEN 0 AND 50000),revision INTEGER NOT NULL)",
            "INSERT INTO tts_settings VALUES(1,0,0,0,1)",
            "CREATE TABLE character_voice(character_id TEXT PRIMARY KEY REFERENCES characters(id),provider TEXT NOT NULL CHECK(provider IN ('off','mock','windows')),profile_id TEXT REFERENCES media_profiles(id),voice_id TEXT NOT NULL,rate INTEGER NOT NULL CHECK(rate BETWEEN -5 AND 5),revision INTEGER NOT NULL)",
            "CREATE TABLE tts_requests(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),conversation_id TEXT REFERENCES conversations(id),message_id TEXT REFERENCES messages(id),character_id TEXT NOT NULL REFERENCES characters(id),provider TEXT NOT NULL CHECK(provider IN ('mock','windows')),voice_id TEXT NOT NULL,rate INTEGER NOT NULL,characters INTEGER NOT NULL CHECK(characters BETWEEN 1 AND 500),client_key TEXT NOT NULL,request_hash TEXT NOT NULL,guard_hash TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('running','completed','failed','unknown')),day_utc TEXT NOT NULL,created_at TEXT NOT NULL,ended_at TEXT,error_code TEXT,UNIQUE(owner_id,client_key),CHECK((conversation_id IS NULL)=(message_id IS NULL)))",
            "CREATE INDEX tts_requests_day ON tts_requests(owner_id,provider,day_utc)",
            "CREATE INDEX tts_requests_message ON tts_requests(conversation_id,message_id,character_id)",
            "CREATE TABLE tts_audio(job_id TEXT PRIMARY KEY REFERENCES tts_requests(id),data BLOB NOT NULL,bytes INTEGER NOT NULL CHECK(bytes BETWEEN 46 AND 4194304 AND length(data)=bytes),duration_ms INTEGER NOT NULL CHECK(duration_ms BETWEEN 1 AND 60000),sha256 TEXT NOT NULL CHECK(length(sha256)=64))"
        )
        checksum20=hashlib.sha256(";".join(migration20).encode()).hexdigest()
        if version>=20:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=20") != {"checksum":checksum20}:
                raise RuntimeError("Unsupported schema v20 checksum")
        else:
            self.backup(19)
            with self.tx():
                for sql in migration20:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(20,?,?)",(now(),checksum20))
                c.execute("PRAGMA user_version=20")
        migration21=(
            "ALTER TABLE tts_requests ADD COLUMN auto_mode INTEGER NOT NULL DEFAULT 0 CHECK(auto_mode IN (0,1))",
            "CREATE UNIQUE INDEX tts_auto_message ON tts_requests(conversation_id,message_id) WHERE auto_mode=1",
            "CREATE INDEX tts_auto_day ON tts_requests(owner_id,conversation_id,day_utc) WHERE auto_mode=1"
        )
        checksum21=hashlib.sha256(";".join(migration21).encode()).hexdigest()
        if version>=21:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=21") != {"checksum":checksum21}:
                raise RuntimeError("Unsupported schema v21 checksum")
        else:
            self.backup(20)
            with self.tx():
                for sql in migration21:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(21,?,?)",(now(),checksum21))
                c.execute("PRAGMA user_version=21")
        migration22=(
            "CREATE TABLE audio_policy(id INTEGER PRIMARY KEY CHECK(id=1),capacity_mib INTEGER NOT NULL CHECK(capacity_mib BETWEEN 4 AND 64),retention_days INTEGER NOT NULL CHECK(retention_days BETWEEN 0 AND 365),auto_cleanup INTEGER NOT NULL CHECK(auto_cleanup IN (0,1)),revision INTEGER NOT NULL)",
            "INSERT INTO audio_policy VALUES(1,64,30,0,1)",
            "CREATE TABLE audio_cleanup_log(id TEXT PRIMARY KEY,mode TEXT NOT NULL CHECK(mode IN ('manual','single','auto')),count INTEGER NOT NULL CHECK(count>0),bytes INTEGER NOT NULL CHECK(bytes>0),created_at TEXT NOT NULL)",
            "CREATE TABLE audio_cache_hits(owner_id TEXT NOT NULL REFERENCES owners(id),client_key TEXT NOT NULL,request_hash TEXT NOT NULL,job_id TEXT NOT NULL REFERENCES tts_requests(id),day_utc TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(owner_id,client_key))"
        )
        checksum22=hashlib.sha256(";".join(migration22).encode()).hexdigest()
        if version>=22:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=22") != {"checksum":checksum22}:
                raise RuntimeError("Unsupported schema v22 checksum")
        else:
            self.backup(21)
            with self.tx():
                for sql in migration22:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(22,?,?)",(now(),checksum22))
                c.execute("PRAGMA user_version=22")
        migration23=(
            "CREATE TABLE avatar_assets(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),character_id TEXT NOT NULL UNIQUE REFERENCES characters(id),width INTEGER NOT NULL CHECK(width BETWEEN 1 AND 1024),height INTEGER NOT NULL CHECK(height BETWEEN 1 AND 1024),thumb_side INTEGER NOT NULL CHECK(thumb_side BETWEEN 1 AND 256),data BLOB NOT NULL,thumbnail BLOB NOT NULL,bytes INTEGER NOT NULL CHECK(bytes=length(data)+length(thumbnail) AND bytes<=6291456),sha256 TEXT NOT NULL CHECK(length(sha256)=64),thumbnail_sha256 TEXT NOT NULL CHECK(length(thumbnail_sha256)=64),created_at TEXT NOT NULL)"
        ,)
        checksum23=hashlib.sha256(";".join(migration23).encode()).hexdigest()
        if version>=23:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=23") != {"checksum":checksum23}:
                raise RuntimeError("Unsupported schema v23 checksum")
        else:
            self.backup(22)
            with self.tx():
                for sql in migration23:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(23,?,?)",(now(),checksum23))
                c.execute("PRAGMA user_version=23")
        migration24=(
            "CREATE TABLE image_resources(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),scope TEXT NOT NULL CHECK(scope IN ('library','role')),scope_id TEXT REFERENCES characters(id),width INTEGER NOT NULL CHECK(width BETWEEN 1 AND 1024),height INTEGER NOT NULL CHECK(height BETWEEN 1 AND 1024),thumb_side INTEGER NOT NULL CHECK(thumb_side BETWEEN 1 AND 256),data BLOB NOT NULL,thumbnail BLOB NOT NULL,bytes INTEGER NOT NULL CHECK(bytes=length(data)+length(thumbnail) AND bytes<=6291456),sha256 TEXT NOT NULL CHECK(length(sha256)=64),thumbnail_sha256 TEXT NOT NULL CHECK(length(thumbnail_sha256)=64),created_at TEXT NOT NULL,CHECK((scope='library' AND scope_id IS NULL) OR (scope='role' AND scope_id IS NOT NULL)))",
            "CREATE INDEX image_resources_owner ON image_resources(owner_id,created_at,id)",
            "CREATE TABLE role_avatars(character_id TEXT PRIMARY KEY REFERENCES characters(id),asset_id TEXT NOT NULL REFERENCES image_resources(id))",
            "CREATE INDEX role_avatars_asset ON role_avatars(asset_id)",
            "CREATE TABLE message_avatars(message_id TEXT PRIMARY KEY REFERENCES messages(id),asset_id TEXT NOT NULL REFERENCES image_resources(id))",
            "CREATE INDEX message_avatars_asset ON message_avatars(asset_id)",
            "INSERT INTO image_resources SELECT id,owner_id,'role',character_id,width,height,thumb_side,data,thumbnail,bytes,sha256,thumbnail_sha256,created_at FROM avatar_assets",
            "INSERT INTO role_avatars SELECT character_id,id FROM avatar_assets",
            "DROP TABLE avatar_assets",
            "CREATE TRIGGER snapshot_message_avatar AFTER INSERT ON messages WHEN NEW.sender_kind='character' AND NEW.status='committed' BEGIN INSERT INTO message_avatars(message_id,asset_id) SELECT NEW.id,asset_id FROM role_avatars WHERE character_id=NEW.character_id; END"
        )
        checksum24=hashlib.sha256(";".join(migration24).encode()).hexdigest()
        if version>=24:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=24") != {"checksum":checksum24}:
                raise RuntimeError("Unsupported schema v24 checksum")
        else:
            self.backup(23)
            with self.tx():
                for sql in migration24:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(24,?,?)",(now(),checksum24))
                c.execute("PRAGMA user_version=24")
        migration25=(
            "CREATE TABLE vision_capabilities(model_id TEXT PRIMARY KEY REFERENCES model_profiles(id),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),revision INTEGER NOT NULL,model_revision INTEGER NOT NULL)",
            "CREATE TABLE message_assets(message_id TEXT NOT NULL REFERENCES messages(id),position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 3),asset_id TEXT NOT NULL REFERENCES image_resources(id),PRIMARY KEY(message_id,position),UNIQUE(message_id,asset_id))",
            "CREATE INDEX message_assets_asset ON message_assets(asset_id)"
        )
        checksum25=hashlib.sha256(";".join(migration25).encode()).hexdigest()
        if version>=25:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=25") != {"checksum":checksum25}:
                raise RuntimeError("Unsupported schema v25 checksum")
        else:
            self.backup(24)
            with self.tx():
                for sql in migration25:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(25,?,?)",(now(),checksum25))
                c.execute("PRAGMA user_version=25")
        migration26=(
            "CREATE TABLE image_generation_settings(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 0 AND 20),revision INTEGER NOT NULL CHECK(revision>=1),CHECK(enabled=0 OR daily_limit>0))",
            "INSERT INTO image_generation_settings VALUES(1,0,5,1)",
            "CREATE TABLE image_generation_jobs(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),client_key TEXT NOT NULL,request_hash TEXT NOT NULL CHECK(length(request_hash)=64),size INTEGER NOT NULL CHECK(size IN (256,512)),prompt_chars INTEGER NOT NULL CHECK(prompt_chars BETWEEN 1 AND 2000),state TEXT NOT NULL CHECK(state IN ('running','completed','failed','unknown')),day_utc TEXT NOT NULL,created_at TEXT NOT NULL,ended_at TEXT,error_code TEXT,preview_png BLOB CHECK(length(preview_png)<=1056768),sha256 TEXT CHECK(length(sha256)=64),asset_id TEXT REFERENCES image_resources(id) ON DELETE SET NULL,saved_at TEXT,discarded_at TEXT,UNIQUE(owner_id,client_key),CHECK(saved_at IS NULL OR discarded_at IS NULL),CHECK(asset_id IS NULL OR saved_at IS NOT NULL),CHECK((state='completed' AND sha256 IS NOT NULL AND (preview_png IS NOT NULL OR saved_at IS NOT NULL OR discarded_at IS NOT NULL)) OR (state<>'completed' AND sha256 IS NULL AND preview_png IS NULL AND saved_at IS NULL AND discarded_at IS NULL)),CHECK(preview_png IS NULL OR (saved_at IS NULL AND discarded_at IS NULL AND asset_id IS NULL)))",
            "CREATE INDEX image_generation_day ON image_generation_jobs(owner_id,day_utc)",
            "CREATE INDEX image_generation_asset ON image_generation_jobs(asset_id)"
        )
        checksum26=hashlib.sha256(";".join(migration26).encode()).hexdigest()
        if version>=26:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=26") != {"checksum":checksum26}:
                raise RuntimeError("Unsupported schema v26 checksum")
        else:
            self.backup(25)
            with self.tx():
                for sql in migration26:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(26,?,?)",(now(),checksum26))
                c.execute("PRAGMA user_version=26")
        # Preserve prior migration hashes; expand the preview table atomically.
        generation27=migration26[2].replace("size IN (256,512)","size IN (256,512,1024)").replace("1056768","4202496").replace("UNIQUE(owner_id,client_key)", "provider TEXT NOT NULL DEFAULT 'mock' CHECK(provider IN ('mock','openai_compatible')),model TEXT NOT NULL DEFAULT 'mock-pattern-v1',estimated_micros INTEGER NOT NULL DEFAULT 0 CHECK(estimated_micros BETWEEN 0 AND 10000000),endpoint TEXT NOT NULL DEFAULT '',CHECK((provider='mock' AND size IN (256,512) AND estimated_micros=0 AND endpoint='') OR (provider='openai_compatible' AND size=1024 AND estimated_micros>0 AND endpoint<>'')),UNIQUE(owner_id,client_key)")
        migration27=(
            "ALTER TABLE image_generation_jobs RENAME TO image_generation_jobs_v26",
            generation27,
            "INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,ended_at,error_code,preview_png,sha256,asset_id,saved_at,discarded_at) SELECT id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,ended_at,error_code,preview_png,sha256,asset_id,saved_at,discarded_at FROM image_generation_jobs_v26",
            "DROP TABLE image_generation_jobs_v26",
            migration26[3],migration26[4],
            "CREATE TABLE image_generation_live(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),base_url TEXT NOT NULL,model TEXT NOT NULL,daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 0 AND 20),unit_micros INTEGER NOT NULL CHECK(unit_micros BETWEEN 0 AND 10000000),daily_micros INTEGER NOT NULL CHECK(daily_micros BETWEEN 0 AND 200000000),monthly_micros INTEGER NOT NULL CHECK(monthly_micros BETWEEN 0 AND 1000000000),revision INTEGER NOT NULL CHECK(revision>=1),CHECK(enabled=0 OR (daily_limit>0 AND unit_micros>0 AND daily_micros>=unit_micros AND monthly_micros>=unit_micros)))",
            "INSERT INTO image_generation_live VALUES(1,0,'','',5,0,0,0,1)"
        )
        checksum27=hashlib.sha256(";".join(migration27).encode()).hexdigest()
        if version>=27:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=27") != {"checksum":checksum27}:
                raise RuntimeError("Unsupported schema v27 checksum")
        else:
            self.backup(26)
            with self.tx():
                for sql in migration27:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(27,?,?)",(now(),checksum27))
                c.execute("PRAGMA user_version=27")
        generation28=generation27.replace("provider IN ('mock','openai_compatible')","provider IN ('mock','openai_compatible','comfyui')").replace("OR (provider='openai_compatible' AND size=1024 AND estimated_micros>0 AND endpoint<>''))","OR (provider='openai_compatible' AND size=1024 AND estimated_micros>0 AND endpoint<>'') OR (provider='comfyui' AND size=512 AND estimated_micros=0 AND endpoint<>''))").replace("endpoint TEXT NOT NULL DEFAULT '',CHECK(","endpoint TEXT NOT NULL DEFAULT '',remote_prompt_id TEXT,phase TEXT NOT NULL DEFAULT '' CHECK(phase IN ('','submitting','waiting','downloading')),CHECK(")
        migration28=(
            "ALTER TABLE image_generation_jobs RENAME TO image_generation_jobs_v27",
            generation28,
            "INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,ended_at,error_code,preview_png,sha256,asset_id,saved_at,discarded_at,provider,model,estimated_micros,endpoint) SELECT id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,ended_at,error_code,preview_png,sha256,asset_id,saved_at,discarded_at,provider,model,estimated_micros,endpoint FROM image_generation_jobs_v27",
            "DROP TABLE image_generation_jobs_v27",
            migration26[3],migration26[4],
            "CREATE TABLE image_generation_comfy(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),base_url TEXT NOT NULL,checkpoint TEXT NOT NULL,daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 0 AND 20),revision INTEGER NOT NULL CHECK(revision>=1),CHECK(enabled=0 OR (daily_limit>0 AND checkpoint<>'')))",
            "INSERT INTO image_generation_comfy VALUES(1,0,'http://127.0.0.1:8188','',5,1)"
        )
        checksum28=hashlib.sha256(";".join(migration28).encode()).hexdigest()
        if version>=28:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=28") != {"checksum":checksum28}:
                raise RuntimeError("Unsupported schema v28 checksum")
        else:
            self.backup(27)
            with self.tx():
                for sql in migration28:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(28,?,?)",(now(),checksum28))
                c.execute("PRAGMA user_version=28")
        migration29=(
            "CREATE TABLE image_policy(id INTEGER PRIMARY KEY CHECK(id=1),limit_bytes INTEGER NOT NULL CHECK(limit_bytes BETWEEN 4194304 AND 33554432),retention_days INTEGER NOT NULL CHECK(retention_days BETWEEN 0 AND 365),revision INTEGER NOT NULL CHECK(revision>=1))",
            "INSERT INTO image_policy VALUES(1,33554432,0,1)",
            "CREATE TABLE image_cleanup_log(id TEXT PRIMARY KEY,mode TEXT NOT NULL CHECK(mode IN ('single','manual')),count INTEGER NOT NULL CHECK(count>0),bytes INTEGER NOT NULL CHECK(bytes>=0),created_at TEXT NOT NULL)"
        )
        checksum29=hashlib.sha256(";".join(migration29).encode()).hexdigest()
        if version>=29:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=29") != {"checksum":checksum29}:
                raise RuntimeError("Unsupported schema v29 checksum")
        else:
            self.backup(28)
            with self.tx():
                for sql in migration29:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(29,?,?)",(now(),checksum29))
                c.execute("PRAGMA user_version=29")
        migration30=("CREATE TABLE file_assets(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 160),bytes INTEGER NOT NULL CHECK(bytes BETWEEN 1 AND 33554432),sha256 TEXT NOT NULL CHECK(length(sha256)=64),created_at TEXT NOT NULL)",)
        checksum30=hashlib.sha256(";".join(migration30).encode()).hexdigest()
        if version>=30:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=30") != {"checksum":checksum30}:
                raise RuntimeError("Unsupported schema v30 checksum")
        else:
            self.backup(29)
            with self.tx():
                for sql in migration30:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(30,?,?)",(now(),checksum30))
                c.execute("PRAGMA user_version=30")
        migration31=(
            "CREATE TABLE channel_accounts(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES owners(id),platform TEXT NOT NULL CHECK(platform IN ('qq','x','bilibili')),mode TEXT NOT NULL CHECK(mode IN ('mock','manual','x_api')),external_account_id TEXT NOT NULL,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),allow_read INTEGER NOT NULL CHECK(allow_read IN (0,1)),allow_write INTEGER NOT NULL CHECK(allow_write IN (0,1)),daily_read INTEGER NOT NULL CHECK(daily_read BETWEEN 0 AND 20),daily_write INTEGER NOT NULL CHECK(daily_write BETWEEN 0 AND 20),revision INTEGER NOT NULL CHECK(revision>=1),created_at TEXT NOT NULL,UNIQUE(owner_id,platform,mode,external_account_id),CHECK(mode<>'x_api' OR enabled=0))",
            "INSERT INTO channel_accounts SELECT lower(hex(randomblob(4)))||'-'||lower(hex(randomblob(2)))||'-4'||substr(lower(hex(randomblob(2))),2)||'-8'||substr(lower(hex(randomblob(2))),2)||'-'||lower(hex(randomblob(6))),owner_id,platform,mode,account_id,0,0,0,5,3,1,MIN(created_at) FROM channels GROUP BY owner_id,platform,mode,account_id",
            "CREATE TABLE channel_role_bindings(channel_id TEXT PRIMARY KEY REFERENCES channels(id),character_id TEXT NOT NULL REFERENCES characters(id),character_revision INTEGER NOT NULL CHECK(character_revision>=1))",
            "CREATE TABLE channel_account_calls(id TEXT PRIMARY KEY,account_id TEXT NOT NULL REFERENCES channel_accounts(id),channel_id TEXT NOT NULL REFERENCES channels(id),op TEXT NOT NULL CHECK(op IN ('read','write','manual')),reference_id TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(op,reference_id))",
            "CREATE INDEX channel_account_calls_day ON channel_account_calls(account_id,created_at,op)",
            "UPDATE channels SET enabled=0,revision=revision+1",
            "UPDATE outbox SET status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1 WHERE status='approved'"
        )
        checksum31=hashlib.sha256(";".join(migration31).encode()).hexdigest()
        if version>=31:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=31") != {"checksum":checksum31}:
                raise RuntimeError("Unsupported schema v31 checksum")
        else:
            self.backup(30)
            with self.tx():
                for sql in migration31:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(31,?,?)",(now(),checksum31))
                c.execute("PRAGMA user_version=31")
        migration32=(
            "CREATE TABLE qq_sandbox_events(inbound_id TEXT PRIMARY KEY REFERENCES inbound_events(id),account_id TEXT NOT NULL REFERENCES channel_accounts(id),message_id TEXT NOT NULL CHECK(length(message_id) BETWEEN 1 AND 256),event_type TEXT NOT NULL CHECK(event_type IN ('C2C_MESSAGE_CREATE','GROUP_AT_MESSAGE_CREATE')),event_at TEXT NOT NULL,expires_at TEXT NOT NULL,payload_digest TEXT NOT NULL CHECK(length(payload_digest)=64),UNIQUE(account_id,message_id))",
        )
        checksum32=hashlib.sha256(";".join(migration32).encode()).hexdigest()
        if version>=32:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=32") != {"checksum":checksum32}:
                raise RuntimeError("Unsupported schema v32 checksum")
        else:
            self.backup(31)
            with self.tx():
                for sql in migration32:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(32,?,?)",(now(),checksum32))
                c.execute("PRAGMA user_version=32")
        migration33=(
            "CREATE TABLE x_sandbox_policy(account_id TEXT PRIMARY KEY REFERENCES channel_accounts(id),enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),fixture_identity TEXT NOT NULL,users_read INTEGER NOT NULL CHECK(users_read IN(0,1)),tweet_read INTEGER NOT NULL CHECK(tweet_read IN(0,1)),tweet_write INTEGER NOT NULL CHECK(tweet_write IN(0,1)),identity_micros INTEGER NOT NULL CHECK(identity_micros BETWEEN 0 AND 10000000),read_micros INTEGER NOT NULL CHECK(read_micros BETWEEN 0 AND 10000000),write_micros INTEGER NOT NULL CHECK(write_micros BETWEEN 0 AND 10000000),daily_micros INTEGER NOT NULL CHECK(daily_micros BETWEEN 0 AND 200000000),monthly_micros INTEGER NOT NULL CHECK(monthly_micros BETWEEN 0 AND 1000000000),revision INTEGER NOT NULL CHECK(revision>=1))",
            "CREATE TABLE x_sandbox_attempts(id TEXT PRIMARY KEY,account_id TEXT NOT NULL REFERENCES channel_accounts(id),channel_id TEXT NOT NULL REFERENCES channels(id),op TEXT NOT NULL CHECK(op IN('read','write')),reference_id TEXT NOT NULL,estimated_micros INTEGER NOT NULL CHECK(estimated_micros BETWEEN 1 AND 20000000),state TEXT NOT NULL CHECK(state IN('reserved','completed','failed','unknown')),created_at TEXT NOT NULL,UNIQUE(channel_id,op,reference_id))",
            "CREATE INDEX x_sandbox_attempts_day ON x_sandbox_attempts(account_id,created_at)"
        )
        checksum33=hashlib.sha256(";".join(migration33).encode()).hexdigest()
        if version>=33:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=33") != {"checksum":checksum33}:
                raise RuntimeError("Unsupported schema v33 checksum")
        else:
            self.backup(32)
            with self.tx():
                for sql in migration33:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(33,?,?)",(now(),checksum33))
                c.execute("PRAGMA user_version=33")
        migration34=(
            "CREATE TABLE bilibili_article_params(outbox_id TEXT PRIMARY KEY REFERENCES outbox(id),category INTEGER NOT NULL CHECK(category BETWEEN 1 AND 2147483647),summary TEXT NOT NULL CHECK(length(summary) BETWEEN 200 AND 2000),tags TEXT NOT NULL CHECK(length(tags)<=209),original INTEGER NOT NULL CHECK(original IN(0,1)),close_reply INTEGER NOT NULL CHECK(close_reply IN(0,1)))",
            "CREATE TABLE bilibili_submissions(outbox_id TEXT PRIMARY KEY REFERENCES bilibili_article_params(outbox_id),account_id TEXT NOT NULL REFERENCES channel_accounts(id),article_id TEXT NOT NULL,approved_digest TEXT NOT NULL CHECK(length(approved_digest)=64),state TEXT NOT NULL CHECK(state IN('submitted','reviewing','published','rejected')),revision INTEGER NOT NULL CHECK(revision>=1),note TEXT NOT NULL CHECK(length(note) BETWEEN 1 AND 500),created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(account_id,article_id))"
        )
        checksum34=hashlib.sha256(";".join(migration34).encode()).hexdigest()
        if version>=34:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=34") != {"checksum":checksum34}:
                raise RuntimeError("Unsupported schema v34 checksum")
        else:
            self.backup(33)
            with self.tx():
                for sql in migration34:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(34,?,?)",(now(),checksum34))
                c.execute("PRAGMA user_version=34")
        migration35=(
            "CREATE TABLE channel_draft_policy(account_id TEXT PRIMARY KEY REFERENCES channel_accounts(id),enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 0 AND 20),revision INTEGER NOT NULL CHECK(revision>=1))",
            "CREATE TABLE channel_draft_generations(outbox_id TEXT PRIMARY KEY REFERENCES outbox(id),account_id TEXT NOT NULL REFERENCES channel_accounts(id),character_id TEXT NOT NULL REFERENCES characters(id),character_revision INTEGER NOT NULL,model_id TEXT NOT NULL REFERENCES model_profiles(id),model_revision INTEGER NOT NULL,policy_revision INTEGER NOT NULL,input_digest TEXT NOT NULL CHECK(length(input_digest)=64),created_at TEXT NOT NULL)",
            "CREATE INDEX channel_draft_generations_day ON channel_draft_generations(account_id,created_at)"
        )
        checksum35=hashlib.sha256(";".join(migration35).encode()).hexdigest()
        if version>=35:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=35") != {"checksum":checksum35}:
                raise RuntimeError("Unsupported schema v35 checksum")
        else:
            self.backup(34)
            with self.tx():
                for sql in migration35:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(35,?,?)",(now(),checksum35))
                c.execute("PRAGMA user_version=35")
        migration36=(
            "CREATE TABLE channel_model_policy(account_id TEXT PRIMARY KEY REFERENCES channel_accounts(id),enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),daily_calls INTEGER NOT NULL CHECK(daily_calls BETWEEN 0 AND 5),daily_tokens INTEGER NOT NULL CHECK(daily_tokens BETWEEN 0 AND 1000000),monthly_tokens INTEGER NOT NULL CHECK(monthly_tokens BETWEEN 0 AND 10000000),currency TEXT NOT NULL CHECK(currency IN ('USD','CNY','JPY','EUR','HKD')),daily_nanos INTEGER NOT NULL CHECK(daily_nanos BETWEEN 0 AND 1000000000000),monthly_nanos INTEGER NOT NULL CHECK(monthly_nanos BETWEEN 0 AND 10000000000000),revision INTEGER NOT NULL CHECK(revision>=1))",
            "CREATE TABLE channel_model_attempts(id TEXT PRIMARY KEY,channel_id TEXT NOT NULL REFERENCES channels(id),account_id TEXT NOT NULL REFERENCES channel_accounts(id),character_id TEXT NOT NULL REFERENCES characters(id),character_revision INTEGER NOT NULL,model_id TEXT NOT NULL REFERENCES model_profiles(id),model_revision INTEGER NOT NULL,policy_revision INTEGER NOT NULL,price_revision INTEGER NOT NULL,input_digest TEXT NOT NULL CHECK(length(input_digest)=64),currency TEXT NOT NULL CHECK(currency IN ('USD','CNY','JPY','EUR','HKD')),tokens INTEGER NOT NULL CHECK(tokens>0),nanos INTEGER NOT NULL CHECK(nanos>0),input_tokens INTEGER,output_tokens INTEGER,actual_nanos INTEGER,state TEXT NOT NULL CHECK(state IN ('reserved','completed','unknown')),created_at TEXT NOT NULL)",
            "CREATE INDEX channel_model_attempts_account ON channel_model_attempts(account_id,created_at)",
            "CREATE INDEX channel_model_attempts_time ON channel_model_attempts(created_at)"
        )
        checksum36=hashlib.sha256(";".join(migration36).encode()).hexdigest()
        if version>=36:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=36") != {"checksum":checksum36}:
                raise RuntimeError("Unsupported schema v36 checksum")
        else:
            self.backup(35)
            with self.tx():
                for sql in migration36:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(36,?,?)",(now(),checksum36))
                c.execute("PRAGMA user_version=36")
        migration37=(
            "CREATE TABLE channel_schedules(id TEXT PRIMARY KEY,channel_id TEXT NOT NULL REFERENCES channels(id),title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 80),topic TEXT NOT NULL CHECK(length(topic) BETWEEN 1 AND 500),frequency TEXT NOT NULL CHECK(frequency IN ('once','daily')),clock TEXT NOT NULL CHECK(length(clock)=5),offset_minutes INTEGER NOT NULL CHECK(offset_minutes BETWEEN -720 AND 840),local_date TEXT,enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),next_due_at TEXT,expires_at TEXT,guard_digest TEXT,updated_at TEXT NOT NULL,created_at TEXT NOT NULL,revision INTEGER NOT NULL CHECK(revision>=1),CHECK((frequency='once' AND local_date IS NOT NULL) OR (frequency='daily' AND local_date IS NULL)),CHECK((enabled=1 AND next_due_at IS NOT NULL AND expires_at IS NOT NULL AND length(guard_digest)=64 AND guard_digest IS NOT NULL) OR (enabled=0 AND next_due_at IS NULL AND expires_at IS NULL AND guard_digest IS NULL)))",
            "CREATE TABLE channel_schedule_occurrences(job_id TEXT NOT NULL REFERENCES channel_schedules(id),scheduled_at TEXT NOT NULL,recorded_at TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('generated','skipped')),reason TEXT,outbox_id TEXT UNIQUE REFERENCES channel_draft_generations(outbox_id),PRIMARY KEY(job_id,scheduled_at),CHECK((status='generated' AND reason IS NULL AND outbox_id IS NOT NULL) OR (status='skipped' AND reason IS NOT NULL AND outbox_id IS NULL)))",
            "CREATE INDEX channel_schedule_due ON channel_schedules(enabled,next_due_at)",
            "CREATE INDEX channel_schedule_history ON channel_schedule_occurrences(recorded_at)"
        )
        checksum37=hashlib.sha256(";".join(migration37).encode()).hexdigest()
        if version>=37:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=37") != {"checksum":checksum37}:
                raise RuntimeError("Unsupported schema v37 checksum")
        else:
            self.backup(36)
            with self.tx():
                for sql in migration37:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(37,?,?)",(now(),checksum37))
                c.execute("PRAGMA user_version=37")
        migration38=(
            "CREATE TABLE channel_redactions(event_id TEXT PRIMARY KEY REFERENCES inbound_events(id),redacted_at TEXT NOT NULL)",
            "CREATE TABLE channel_audit(id INTEGER PRIMARY KEY,channel_id TEXT NOT NULL REFERENCES channels(id),record_id TEXT NOT NULL,action TEXT NOT NULL,state TEXT NOT NULL,created_at TEXT NOT NULL)",
            "CREATE INDEX channel_audit_channel ON channel_audit(channel_id,created_at,id)",
            "CREATE INDEX inbound_channel_time ON inbound_events(channel_id,received_at,id)",
            "CREATE INDEX outbox_source ON outbox(source_id)",
            "CREATE TRIGGER channel_audit_draft_create AFTER INSERT ON outbox BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) VALUES(NEW.channel_id,NEW.id,'draft_created',NEW.status,NEW.created_at); END",
            "CREATE TRIGGER channel_audit_draft_change AFTER UPDATE ON outbox WHEN OLD.revision<>NEW.revision BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) VALUES(NEW.channel_id,NEW.id,'draft_changed',NEW.status,NEW.updated_at); END",
            "CREATE TRIGGER channel_audit_article_create AFTER INSERT ON bilibili_submissions BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) SELECT channel_id,NEW.outbox_id,'article_status',NEW.state,NEW.updated_at FROM outbox WHERE id=NEW.outbox_id; END",
            "CREATE TRIGGER channel_audit_article_change AFTER UPDATE ON bilibili_submissions WHEN OLD.state<>NEW.state BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) SELECT channel_id,NEW.outbox_id,'article_status',NEW.state,NEW.updated_at FROM outbox WHERE id=NEW.outbox_id; END",
            "CREATE TRIGGER channel_audit_config AFTER UPDATE ON channels WHEN OLD.revision<>NEW.revision BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) VALUES(NEW.id,NEW.id,'channel_changed',CASE WHEN NEW.enabled=1 THEN 'enabled' ELSE 'disabled' END,NEW.updated_at); UPDATE channel_schedules SET enabled=0,next_due_at=NULL,expires_at=NULL,guard_digest=NULL,revision=revision+1,updated_at=NEW.updated_at WHERE channel_id=NEW.id AND enabled=1; END",
            "CREATE TRIGGER channel_audit_account AFTER UPDATE ON channel_accounts WHEN OLD.revision<>NEW.revision BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) SELECT id,NEW.id,'account_changed',CASE WHEN NEW.enabled=0 THEN 'disabled' WHEN NEW.allow_write=0 THEN 'write_disabled' ELSE 'enabled' END,strftime('%Y-%m-%dT%H:%M:%f+00:00','now') FROM channels WHERE owner_id=NEW.owner_id AND platform=NEW.platform AND mode=NEW.mode AND account_id=NEW.external_account_id; END",
            "CREATE TRIGGER channel_audit_redact AFTER INSERT ON channel_redactions BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) SELECT channel_id,NEW.event_id,'event_redacted','redacted',NEW.redacted_at FROM inbound_events WHERE id=NEW.event_id; END"
        )
        checksum38=hashlib.sha256(";".join(migration38).encode()).hexdigest()
        if version>=38:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=38") != {"checksum":checksum38}:
                raise RuntimeError("Unsupported schema v38 checksum")
        else:
            self.backup(37)
            with self.tx():
                for sql in migration38:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(38,?,?)",(now(),checksum38))
                c.execute("PRAGMA user_version=38")
        migration39=(
            "CREATE TABLE channel_draft_redactions(outbox_id TEXT PRIMARY KEY REFERENCES outbox(id),redacted_at TEXT NOT NULL)",
            "CREATE TABLE channel_retention(channel_id TEXT PRIMARY KEY REFERENCES channels(id),days INTEGER NOT NULL CHECK(days BETWEEN 1 AND 365),enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),expires_at TEXT,last_run_day TEXT,revision INTEGER NOT NULL CHECK(revision>=1),CHECK((enabled=1 AND days>=30 AND expires_at IS NOT NULL) OR (enabled=0 AND expires_at IS NULL)))",
            "CREATE INDEX outbox_channel_update ON outbox(channel_id,updated_at,id)",
            "CREATE TRIGGER channel_draft_redact_audit AFTER INSERT ON channel_draft_redactions BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) SELECT channel_id,NEW.outbox_id,'draft_redacted','redacted',NEW.redacted_at FROM outbox WHERE id=NEW.outbox_id; END",
            "CREATE TRIGGER channel_retention_create AFTER INSERT ON channel_retention BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) VALUES(NEW.channel_id,NEW.channel_id,'retention_changed',CASE WHEN NEW.enabled=1 THEN 'enabled' ELSE 'disabled' END,strftime('%Y-%m-%dT%H:%M:%f+00:00','now')); END",
            "CREATE TRIGGER channel_retention_change AFTER UPDATE ON channel_retention WHEN OLD.revision<>NEW.revision BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) VALUES(NEW.channel_id,NEW.channel_id,'retention_changed',CASE WHEN NEW.enabled=1 THEN 'enabled' ELSE 'disabled' END,strftime('%Y-%m-%dT%H:%M:%f+00:00','now')); END",
            "CREATE TRIGGER channel_retention_revoke AFTER UPDATE ON channels WHEN OLD.revision<>NEW.revision BEGIN UPDATE channel_retention SET enabled=0,expires_at=NULL,revision=revision+1 WHERE channel_id=NEW.id AND enabled=1; END",
            "CREATE TRIGGER channel_schedule_audit AFTER INSERT ON channel_schedule_occurrences BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) SELECT channel_id,NEW.job_id,'schedule_occurrence',NEW.status,NEW.recorded_at FROM channel_schedules WHERE id=NEW.job_id; END",
            "CREATE TRIGGER channel_model_audit_create AFTER INSERT ON channel_model_attempts BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) VALUES(NEW.channel_id,NEW.id,'model_attempt',NEW.state,NEW.created_at); END",
            "CREATE TRIGGER channel_model_audit_change AFTER UPDATE ON channel_model_attempts WHEN OLD.state<>NEW.state BEGIN INSERT INTO channel_audit(channel_id,record_id,action,state,created_at) VALUES(NEW.channel_id,NEW.id,'model_attempt',NEW.state,strftime('%Y-%m-%dT%H:%M:%f+00:00','now')); END",
            "CREATE TRIGGER channel_redacted_draft_immutable BEFORE UPDATE ON outbox WHEN EXISTS(SELECT 1 FROM channel_draft_redactions WHERE outbox_id=OLD.id) BEGIN SELECT RAISE(ABORT,'Redacted draft is immutable'); END"
        )
        checksum39=hashlib.sha256(";".join(migration39).encode()).hexdigest()
        if version>=39:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=39") != {"checksum":checksum39}:
                raise RuntimeError("Unsupported schema v39 checksum")
        else:
            self.backup(38)
            with self.tx():
                for sql in migration39:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(39,?,?)",(now(),checksum39))
                c.execute("PRAGMA user_version=39")
        migration40=(
            "CREATE TABLE character_versions(id TEXT PRIMARY KEY,character_id TEXT NOT NULL REFERENCES characters(id),version_no INTEGER NOT NULL CHECK(version_no BETWEEN 1 AND 100),parent_id TEXT REFERENCES character_versions(id),snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),source_kind TEXT NOT NULL CHECK(source_kind IN ('baseline','manual','growth','rollback')),created_at TEXT NOT NULL,UNIQUE(character_id,version_no))",
            "CREATE TABLE character_growth_proposals(id TEXT PRIMARY KEY,character_id TEXT NOT NULL REFERENCES characters(id),base_revision INTEGER NOT NULL,patch_json TEXT NOT NULL CHECK(json_valid(patch_json)),reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','stale')),created_at TEXT NOT NULL,reviewed_at TEXT,revision INTEGER NOT NULL CHECK(revision>=1))",
            "CREATE INDEX character_growth_status ON character_growth_proposals(character_id,status,created_at)",
            "CREATE TRIGGER stale_growth_proposals AFTER UPDATE ON characters WHEN OLD.revision<>NEW.revision BEGIN UPDATE character_growth_proposals SET status='stale',revision=revision+1,reviewed_at=NEW.updated_at WHERE character_id=NEW.id AND status='pending'; END"
        )
        checksum40=hashlib.sha256(";".join(migration40).encode()).hexdigest()
        if version>=40:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=40") != {"checksum":checksum40}:
                raise RuntimeError("Unsupported schema v40 checksum")
        else:
            self.backup(39)
            with self.tx():
                for sql in migration40:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(40,?,?)",(now(),checksum40))
                c.execute("PRAGMA user_version=40")
        migration41=(
            "CREATE TABLE memory_metadata(memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,category TEXT NOT NULL CHECK(category IN ('uncategorized','preference','fact','event','plan','character_lore')),valid_from TEXT,valid_until TEXT,reviewed_at TEXT NOT NULL,CHECK(valid_from IS NULL OR valid_until IS NULL OR valid_from<valid_until))",
            "CREATE TABLE life_events(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),kind TEXT NOT NULL CHECK(kind IN ('plan','occurred','character_lore','anniversary')),title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 100),description TEXT NOT NULL CHECK(length(description)<=1000),event_date TEXT,valid_from TEXT,valid_until TEXT,source_message_id TEXT REFERENCES messages(id),status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),anchor_seq INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,owner_id TEXT NOT NULL REFERENCES owners(id),revision INTEGER NOT NULL CHECK(revision>=1),CHECK(valid_from IS NULL OR valid_until IS NULL OR valid_from<valid_until))",
            "CREATE INDEX life_events_conversation ON life_events(conversation_id,updated_at,id)"
        )
        checksum41=hashlib.sha256(";".join(migration41).encode()).hexdigest()
        if version>=41:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=41") != {"checksum":checksum41}:
                raise RuntimeError("Unsupported schema v41 checksum")
        else:
            self.backup(40)
            with self.tx():
                for sql in migration41:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(41,?,?)",(now(),checksum41))
                c.execute("PRAGMA user_version=41")
        migration42=(
            "CREATE TABLE memory_merges(source_id TEXT PRIMARY KEY,replacement_id TEXT REFERENCES memories(id) ON DELETE SET NULL,conversation_id TEXT NOT NULL REFERENCES conversations(id),source_revision INTEGER NOT NULL CHECK(source_revision>=1),created_at TEXT NOT NULL,reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 500))",
            "CREATE INDEX memory_merges_cid ON memory_merges(conversation_id,created_at)",
            "CREATE TABLE memory_shares(target_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,source_id TEXT NOT NULL,source_conversation_id TEXT NOT NULL REFERENCES conversations(id),target_conversation_id TEXT NOT NULL REFERENCES conversations(id),source_revision INTEGER NOT NULL CHECK(source_revision>=1),created_at TEXT NOT NULL,CHECK(source_id<>target_id AND source_conversation_id<>target_conversation_id),UNIQUE(source_id,target_conversation_id))",
            "CREATE INDEX memory_shares_source ON memory_shares(source_id)",
            "CREATE TABLE memory_audit(id INTEGER PRIMARY KEY AUTOINCREMENT,conversation_id TEXT NOT NULL REFERENCES conversations(id),memory_id TEXT NOT NULL,action TEXT NOT NULL CHECK(action IN ('create','update','delete')),revision INTEGER NOT NULL,created_at TEXT NOT NULL)",
            "CREATE INDEX memory_audit_cid ON memory_audit(conversation_id,id DESC)",
            "CREATE TRIGGER memory_audit_create AFTER INSERT ON memories BEGIN INSERT INTO memory_audit(conversation_id,memory_id,action,revision,created_at) VALUES(NEW.conversation_id,NEW.id,'create',NEW.revision,NEW.created_at); END",
            "CREATE TRIGGER memory_audit_update AFTER UPDATE ON memories WHEN NEW.revision<>OLD.revision BEGIN INSERT INTO memory_audit(conversation_id,memory_id,action,revision,created_at) VALUES(NEW.conversation_id,NEW.id,'update',NEW.revision,NEW.updated_at); END",
            "CREATE TRIGGER memory_audit_delete AFTER DELETE ON memories BEGIN INSERT INTO memory_audit(conversation_id,memory_id,action,revision,created_at) VALUES(OLD.conversation_id,OLD.id,'delete',OLD.revision,strftime('%Y-%m-%dT%H:%M:%f+00:00','now')); END",
            "CREATE TRIGGER memory_audit_limit AFTER INSERT ON memory_audit BEGIN DELETE FROM memory_audit WHERE conversation_id=NEW.conversation_id AND id<(SELECT id FROM memory_audit WHERE conversation_id=NEW.conversation_id ORDER BY id DESC LIMIT 1 OFFSET 999); END"
        )
        checksum42=hashlib.sha256(";".join(migration42).encode()).hexdigest()
        if version>=42:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=42") != {"checksum":checksum42}:
                raise RuntimeError("Unsupported schema v42 checksum")
        else:
            self.backup(41)
            with self.tx():
                for sql in migration42:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(42,?,?)",(now(),checksum42))
                c.execute("PRAGMA user_version=42")
        migration43=(
            "CREATE TABLE character_states(conversation_id TEXT NOT NULL REFERENCES conversations(id),character_id TEXT NOT NULL REFERENCES characters(id),member_epoch TEXT NOT NULL,mood TEXT NOT NULL CHECK(mood IN ('neutral','cheerful','quiet','busy')),energy INTEGER NOT NULL CHECK(energy BETWEEN 0 AND 100),activity TEXT NOT NULL CHECK(length(activity)<=200),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),locked INTEGER NOT NULL CHECK(locked IN (0,1)),as_of TEXT NOT NULL,expires_at TEXT,revision INTEGER NOT NULL CHECK(revision>=1),PRIMARY KEY(conversation_id,character_id,member_epoch),CHECK((enabled=0 AND expires_at IS NULL) OR (enabled=1 AND expires_at>as_of)))",
            "CREATE TABLE relation_events(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),character_id TEXT NOT NULL REFERENCES characters(id),member_epoch TEXT NOT NULL,target TEXT NOT NULL,target_epoch TEXT NOT NULL,relation_id TEXT NOT NULL,base_revision INTEGER NOT NULL,conversation_revision INTEGER NOT NULL,role_revision INTEGER NOT NULL,previous_label TEXT NOT NULL,previous_affinity INTEGER NOT NULL CHECK(previous_affinity BETWEEN 0 AND 100),proposed_label TEXT NOT NULL CHECK(length(proposed_label) BETWEEN 1 AND 64),proposed_affinity INTEGER NOT NULL CHECK(proposed_affinity BETWEEN 0 AND 100 AND abs(proposed_affinity-previous_affinity)<=5),reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','stale')),revision INTEGER NOT NULL CHECK(revision>=1),created_at TEXT NOT NULL,reviewed_at TEXT)",
            "CREATE INDEX relation_events_scope ON relation_events(conversation_id,character_id,member_epoch,created_at DESC)",
            "CREATE TRIGGER relation_events_changed AFTER UPDATE ON relations WHEN NEW.revision<>OLD.revision BEGIN UPDATE relation_events SET status='stale',revision=revision+1,reviewed_at=NEW.updated_at WHERE relation_id=NEW.id AND status='pending'; END",
            "CREATE TRIGGER relation_events_deleted AFTER DELETE ON relations BEGIN UPDATE relation_events SET status='stale',revision=revision+1 WHERE relation_id=OLD.id AND status='pending'; END",
            "CREATE TRIGGER relation_events_members_changed AFTER UPDATE ON conversations WHEN NEW.revision<>OLD.revision BEGIN UPDATE relation_events SET status='stale',revision=revision+1 WHERE conversation_id=NEW.id AND status='pending'; END",
            "CREATE TRIGGER relation_events_role_changed AFTER UPDATE ON characters WHEN NEW.revision<>OLD.revision BEGIN UPDATE relation_events SET status='stale',revision=revision+1 WHERE character_id=NEW.id AND status='pending'; END"
        )
        checksum43=hashlib.sha256(";".join(migration43).encode()).hexdigest()
        if version>=43:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=43") != {"checksum":checksum43}:
                raise RuntimeError("Unsupported schema v43 checksum")
        else:
            self.backup(42)
            with self.tx():
                for sql in migration43:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(43,?,?)",(now(),checksum43))
                c.execute("PRAGMA user_version=43")
        migration44=(
            "CREATE TABLE companion_policies(conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),allow_greeting INTEGER NOT NULL CHECK(allow_greeting IN (0,1)),allow_event INTEGER NOT NULL CHECK(allow_event IN (0,1)),quiet_start TEXT NOT NULL,quiet_end TEXT NOT NULL,offset_minutes INTEGER NOT NULL CHECK(offset_minutes BETWEEN -720 AND 840),cooldown_minutes INTEGER NOT NULL CHECK(cooldown_minutes BETWEEN 120 AND 10080),issued_at TEXT,expires_at TEXT,guard_json TEXT CHECK(guard_json IS NULL OR json_valid(guard_json)),revision INTEGER NOT NULL CHECK(revision>=1),CHECK(quiet_start<>quiet_end),CHECK((enabled=0 AND issued_at IS NULL AND expires_at IS NULL AND guard_json IS NULL) OR (enabled=1 AND (allow_greeting=1 OR allow_event=1) AND expires_at>issued_at AND guard_json IS NOT NULL)))",
            "CREATE TABLE companion_jobs(job_id TEXT PRIMARY KEY REFERENCES scheduled_jobs(id),conversation_id TEXT NOT NULL REFERENCES companion_policies(conversation_id),policy_revision INTEGER NOT NULL CHECK(policy_revision>=1),event_id TEXT,event_revision INTEGER,created_at TEXT NOT NULL,CHECK((event_id IS NULL AND event_revision IS NULL) OR (event_id IS NOT NULL AND event_revision>=1)))",
            "CREATE INDEX companion_jobs_scope ON companion_jobs(conversation_id,created_at)"
        )
        checksum44=hashlib.sha256(";".join(migration44).encode()).hexdigest()
        if version>=44:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=44") != {"checksum":checksum44}:
                raise RuntimeError("Unsupported schema v44 checksum")
        else:
            self.backup(43)
            with self.tx():
                for sql in migration44:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(44,?,?)",(now(),checksum44))
                c.execute("PRAGMA user_version=44")
        migration45=(
            "CREATE TABLE role_exchanges(run_id TEXT PRIMARY KEY REFERENCES runs(id),conversation_id TEXT NOT NULL REFERENCES conversations(id),request_id TEXT NOT NULL,request_json TEXT NOT NULL CHECK(json_valid(request_json)),material_digest TEXT NOT NULL CHECK(length(material_digest)=64),created_at TEXT NOT NULL,UNIQUE(conversation_id,request_id))",
        )
        checksum45=hashlib.sha256(";".join(migration45).encode()).hexdigest()
        if version>=45:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=45") != {"checksum":checksum45}:
                raise RuntimeError("Unsupported schema v45 checksum")
        else:
            self.backup(44)
            with self.tx():
                for sql in migration45:c.execute(sql)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(45,?,?)",(now(),checksum45))
                c.execute("PRAGMA user_version=45")
        migration46=(
            "CREATE TABLE privacy_audit(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),action TEXT NOT NULL CHECK(action IN ('delete','revoke','import')),counts_json TEXT NOT NULL CHECK(json_valid(counts_json)),created_at TEXT NOT NULL)",
            "CREATE INDEX privacy_audit_scope ON privacy_audit(conversation_id,created_at DESC)"
        )
        checksum46=hashlib.sha256(";".join(migration46).encode()).hexdigest()
        if version==46:
            if self.one("SELECT checksum FROM schema_migrations WHERE version=46") != {"checksum":checksum46}:
                raise RuntimeError("Unsupported schema v46 checksum")
            return
        self.backup(45)
        with self.tx():
            for sql in migration46:c.execute(sql)
            if c.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Migration foreign key check failed")
            c.execute("INSERT INTO schema_migrations VALUES(46,?,?)",(now(),checksum46))
            c.execute("PRAGMA user_version=46")

    def migrate_v6(self,migration6,checksum6):
        c=self.conn
        self.backup(5)
        with self.tx():
            for sql in migration6:
                c.execute(sql)
            if c.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Migration foreign key check failed")
            c.execute("INSERT INTO schema_migrations VALUES(6,?,?)",(now(),checksum6))
            c.execute("PRAGMA user_version=6")

    def migrate_v5(self,migration5,checksum5):
        c=self.conn
        self.backup(4)
        with self.tx():
            for sql in migration5:
                c.execute(sql)
            if c.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Migration foreign key check failed")
            c.execute("INSERT INTO schema_migrations VALUES(5,?,?)",(now(),checksum5))
            c.execute("PRAGMA user_version=5")

    def migrate_v4(self,migration4,index4,checksum4):
        c=self.conn
        self.backup(3)
        with self.tx():
            c.execute(migration4)
            c.execute(index4)
            if c.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Migration foreign key check failed")
            c.execute("INSERT INTO schema_migrations VALUES(4,?,?)",(now(),checksum4))
            c.execute("PRAGMA user_version=4")

    def migrate_v3(self,migration3,alter3,member3,checksum3):
        c=self.conn
        self.backup(2)
        c.execute("PRAGMA foreign_keys=OFF")
        try:
            with self.tx():
                c.execute(migration3)
                c.execute("INSERT INTO conversations_v3 SELECT * FROM conversations")
                c.execute("DROP TABLE conversations")
                c.execute("ALTER TABLE conversations_v3 RENAME TO conversations")
                c.execute(alter3)
                c.execute(member3)
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(3,?,?)",(now(),checksum3))
                c.execute("PRAGMA user_version=3")
        finally:
            c.execute("PRAGMA foreign_keys=ON")

    def backup(self,version):
        c=self.conn
        backup_dir = self.root.parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup = backup_dir / (f"schema-v{version}-" + uid() + ".sqlite3")
        from .file_assets import require_space
        require_space(backup_dir,c.execute("PRAGMA page_count").fetchone()[0]*c.execute("PRAGMA page_size").fetchone()[0])
        temp=backup.with_suffix(".tmp")
        try:
            with closing(sqlite3.connect(temp)) as target:
                c.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
                if target.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
                    raise RuntimeError("Migration backup integrity check failed")
            os.rename(temp,backup)
        finally:
            temp.unlink(missing_ok=True)

    def migrate_v2(self,migration,checksum2):
        c=self.conn
        self.backup(1)
        c.execute("PRAGMA foreign_keys=OFF")
        try:
            with self.tx():
                c.execute(migration)
                c.execute("INSERT INTO model_profiles_v2(id,owner_id,label,provider,model_name,context_tokens,temperature,max_output_tokens,enabled,revision) SELECT id,owner_id,label,provider,model_name,context_tokens,temperature,max_output_tokens,enabled,revision FROM model_profiles")
                c.execute("DROP TABLE model_profiles")
                c.execute("ALTER TABLE model_profiles_v2 RENAME TO model_profiles")
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Migration foreign key check failed")
                c.execute("INSERT INTO schema_migrations VALUES(2,?,?)",(now(),checksum2))
                c.execute("PRAGMA user_version=2")
        finally:
            c.execute("PRAGMA foreign_keys=ON")

    @contextmanager
    def tx(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.conn.execute("COMMIT")
        except BaseException:
            # SQLITE_FULL and certain IO errors can roll back automatically.
            # Preserve the original failure instead of masking it.
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def disk_status(self):
        try:
            free=shutil.disk_usage(self.root).free
        except OSError:
            free=None
        return {"free_bytes":free,"reserve_bytes":DISK_RESERVE_BYTES,
                "low":free is None or free<DISK_RESERVE_BYTES}

    def one(self, sql, args=()):
        row = self.conn.execute(sql,args).fetchone()
        return dict(row) if row else None

    def all(self, sql, args=()):
        return [dict(r) for r in self.conn.execute(sql,args)]

    def execute(self, sql, args=()):
        return self.conn.execute(sql,args)

    def event(self, run_id, name, **payload):
        seq = self.one("SELECT COALESCE(MAX(seq),0)+1 AS n FROM events WHERE run_id=?", (run_id,))["n"]
        payload.update(run_id=run_id,seq=seq)
        self.execute("INSERT INTO events VALUES(?,?,?,?)", (run_id,seq,name,encode(payload)))

    def recover(self):
        with self.tx():
            self.execute("UPDATE x_sandbox_attempts SET state='unknown' WHERE state='reserved'")
            self.execute("UPDATE channel_model_attempts SET state='unknown' WHERE state='reserved'")
            self.execute("UPDATE outbox SET status='unknown',error_code='INTERRUPTED',revision=revision+1,updated_at=? WHERE status='sending'",(now(),))
            self.execute("UPDATE info_audit SET status='failed',error_code='INTERRUPTED' WHERE status='started'")
            self.execute("UPDATE info_request_details SET status='unknown' WHERE status='started'")
            self.execute("UPDATE image_generation_jobs SET state='unknown',error_code='INTERRUPTED',ended_at=? WHERE state='running'",(now(),))
            self.execute("UPDATE tts_requests SET state='unknown',error_code='INTERRUPTED',ended_at=? WHERE state='running'",(now(),))
            self.execute("UPDATE stt_requests SET state='unknown',error_code='INTERRUPTED',ended_at=? WHERE state='running'",(now(),))
            self.execute("UPDATE media_usage SET status='unknown' WHERE status='reserved'")
            self.execute("UPDATE media_jobs SET state='unknown',error_code='INTERRUPTED',ended_at=? WHERE state='running'",(now(),))
            for row in self.all("SELECT id FROM runs WHERE status IN ('queued','running','cancel_requested')"):
                rid = row["id"]
                self.execute("UPDATE runs SET status='interrupted',error_code='INTERRUPTED',ended_at=? WHERE id=?", (now(),rid))
                self.execute("UPDATE turns SET status='failed',error_code='INTERRUPTED' WHERE run_id=? AND status NOT IN ('completed','failed','cancelled')", (rid,))
                self.execute("UPDATE usage SET status='unknown' WHERE status='reserved' AND turn_id IN (SELECT id FROM turns WHERE run_id=?)", (rid,))
                self.event(rid,"run.failed",error_code="INTERRUPTED",status="interrupted")
            self.execute("UPDATE conversations SET archived_at=COALESCE(archived_at,?) WHERE id IN (SELECT conversation_id FROM diagnostic_runs)",(now(),))
            self.execute("UPDATE characters SET archived_at=COALESCE(archived_at,?),enabled=0 WHERE id IN (SELECT character_id FROM diagnostic_runs)",(now(),))

    def close(self):
        self.conn.close()
