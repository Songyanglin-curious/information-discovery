import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import time
from uuid import uuid4

from .contracts import AccessError, ContractError, SessionUnavailable

class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "index.sqlite3")
        try:
            self._initialize()
        except (sqlite3.Error, ContractError):
            self.db.close()
            raise

    def _initialize(self):
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in {0, 1, 2, 3}:
            raise ContractError("不支持的采集索引版本")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS evidence (
                id TEXT PRIMARY KEY, platform TEXT NOT NULL, operation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS catalog (
                platform TEXT NOT NULL, name TEXT NOT NULL, evidence_id TEXT NOT NULL,
                entries TEXT NOT NULL, PRIMARY KEY (platform, name)
            );
            CREATE TABLE IF NOT EXISTS access (
                platform TEXT PRIMARY KEY, started REAL NOT NULL, lease TEXT,
                lease_until REAL NOT NULL, paused_reason TEXT
            );
            CREATE TABLE IF NOT EXISTS batch (
                id TEXT PRIMARY KEY, created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cooldown (
                platform TEXT PRIMARY KEY, until REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS batch_item (
                batch_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
                platform TEXT NOT NULL, operation TEXT NOT NULL, parameters TEXT NOT NULL,
                status TEXT NOT NULL, evidence_id TEXT, reason TEXT,
                PRIMARY KEY (batch_id, ordinal)
            );
            CREATE TABLE IF NOT EXISTS batch_claim (
                batch_id TEXT NOT NULL, ordinal INTEGER NOT NULL, token TEXT NOT NULL,
                until REAL NOT NULL, PRIMARY KEY(batch_id, ordinal)
            );
            PRAGMA user_version = 3;
        """)

    @contextmanager
    def reserve(self, platform, interval, *, lease_seconds=120):
        now = time()
        token = uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            cooling = self.db.execute("SELECT until FROM cooldown WHERE platform=?", (platform,))
            deadline = cooling.fetchone()
            if deadline is not None and deadline[0] > now:
                raise AccessError("平台仍在限流冷却期")
            row = self.db.execute(
                "SELECT started, lease_until, paused_reason FROM access WHERE platform = ?",
                (platform,),
            ).fetchone()
            if row:
                started, lease_until, paused = row
                if paused:
                    raise AccessError(f"平台已暂停：{paused}")
                if lease_until > now:
                    raise AccessError("平台已有采集请求运行")
                if started + interval > now:
                    raise AccessError("请求间隔尚未满足")
            self.db.execute("INSERT OR REPLACE INTO access VALUES (?, ?, ?, ?, NULL)",
                            (platform, now, token, now + lease_seconds))
        recorded_start = now

        def mark_started():
            nonlocal recorded_start
            recorded_start = time()

        try:
            yield mark_started
        except SessionUnavailable:
            recorded_start = row[0] if row is not None else None
            raise
        finally:
            with self.db:
                if recorded_start is None:
                    self.db.execute("DELETE FROM access WHERE platform = ? AND lease = ?", (platform, token))
                else:
                    self.db.execute("UPDATE access SET started = ?, lease = NULL, lease_until = 0 "
                                    "WHERE platform = ? AND lease = ?", (recorded_start, platform, token))

    def pause(self, platform, reason):
        with self.db:
            self.db.execute("UPDATE access SET paused_reason = ? WHERE platform = ?", (reason, platform))

    def cool_down(self, platform, seconds):
        until = time() + seconds
        with self.db:
            self.db.execute("INSERT INTO cooldown VALUES (?, ?) "
                            "ON CONFLICT(platform) DO UPDATE SET until=max(until, excluded.until)",
                            (platform, until))
        return until

    def save(self, evidence, catalog=None, *, batch_item=None, failure=None):
        identifier = uuid4().hex
        evidence = {"version": 1, "id": identifier, **evidence}
        temporary = self.root / f"{identifier}.tmp"
        destination = self.root / f"{identifier}.json"
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(evidence, stream, ensure_ascii=False)
        os.replace(temporary, destination)
        with self.db:
            self.db.execute("INSERT INTO evidence VALUES (?, ?, ?)",
                            (identifier, evidence["platform"], evidence["operation"]))
            if catalog is not None:
                name, entries = catalog
                self.db.execute("INSERT OR REPLACE INTO catalog VALUES (?, ?, ?, ?)",
                                (evidence["platform"], name, identifier, json.dumps(entries)))
            if batch_item is not None:
                self.db.execute("UPDATE batch_item SET status=?, evidence_id=?, reason=? "
                                "WHERE batch_id=? AND ordinal=? AND status='running' AND EXISTS "
                                "(SELECT 1 FROM batch_claim WHERE batch_id=? AND ordinal=? AND token=?)",
                                (("pending" if failure == "auth_required" else "failed") if failure else "ok",
                                 identifier, failure,
                                 *batch_item[:2], *batch_item))
                self.db.execute("DELETE FROM batch_claim WHERE batch_id=? AND ordinal=? AND token=?",
                                batch_item)
        return identifier

    def list(self, platform):
        rows = self.db.execute("SELECT id, operation FROM evidence WHERE platform = ? ORDER BY rowid",
                               (platform,))
        return [{"id": identifier, "operation": operation} for identifier, operation in rows]

    def show(self, identifier):
        known = self.db.execute("SELECT 1 FROM evidence WHERE id = ?", (identifier,)).fetchone()
        if known is None:
            raise ValueError("证据不存在")
        return json.loads((self.root / f"{identifier}.json").read_text(encoding="utf-8"))

    def catalogs(self, platform):
        rows = self.db.execute("SELECT name, entries FROM catalog WHERE platform = ?", (platform,))
        return {name: json.loads(entries) for name, entries in rows}

    def catalog_snapshot(self, platform, name):
        row = self.db.execute("SELECT evidence_id, entries FROM catalog WHERE platform=? AND name=?",
                              (platform, name)).fetchone()
        if row is None:
            return None
        identifier, entries = row
        evidence = self.show(identifier)
        return {"evidence_id": identifier, "entries": json.loads(entries),
                "observed_at": evidence["observed_at"], "adapter_version": evidence["adapter_version"]}

    def access_status(self, platform):
        row = self.db.execute("SELECT started, lease_until, paused_reason FROM access WHERE platform=?",
                              (platform,)).fetchone()
        result = {} if row is None else {
            "last_started": row[0], "in_progress": row[1] > time(), "paused_reason": row[2],
        }
        cooling = self.db.execute("SELECT until FROM cooldown WHERE platform=?", (platform,)).fetchone()
        if cooling is not None and cooling[0] > time():
            result["cooldown_until"] = cooling[0]
        return result
