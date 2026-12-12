import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import time
from uuid import uuid4

from .contracts import AccessError, ContractError, SessionUnavailable


def brief(error, code):
    """给访问错误附加可判定的原因码，供调用方直接引用。"""
    error.reason_code = code
    return error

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
                raise brief(AccessError("平台仍在限流冷却期"), "cooldown")
            row = self.db.execute(
                "SELECT started, lease_until, paused_reason FROM access WHERE platform = ?",
                (platform,),
            ).fetchone()
            if row:
                started, lease_until, paused = row
                if paused:
                    raise brief(AccessError(f"平台已暂停：{paused}"), "paused_runtime")
                if lease_until > now:
                    raise brief(AccessError("平台已有采集请求运行"), "busy")
                if started + interval > now:
                    raise brief(AccessError("请求间隔尚未满足"), "rate_limit")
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
        """记录访问暂停；已有行直接更新。"""
        with self.db:
            self.db.execute("UPDATE access SET paused_reason = ? WHERE platform = ?", (reason, platform))

    def set_pause(self, platform, reason):
        """写入运行态暂停；没有调用记录时也建立一行，保证跨进程可见。"""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute(
                "INSERT OR IGNORE INTO access VALUES (?, 0, NULL, 0, NULL)", (platform,))
            self.db.execute("UPDATE access SET paused_reason = ? WHERE platform = ?",
                            (reason, platform))

    def clear_pause(self, platform):
        """清除运行态暂停，不改变调用时间、冷却或配置暂停。"""
        with self.db:
            self.db.execute("UPDATE access SET paused_reason = NULL WHERE platform = ?",
                            (platform,))

    def replace_artifact(self, identifier, artifact):
        """按标识整体替换已登记的 JSON 工件，用于批次状态推进。"""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            current = self.show(identifier)
            if artifact.get("id") != current.get("id"):
                raise ContractError("工件标识不一致")
            self._write_artifact(identifier, artifact)

    def cool_down(self, platform, seconds):
        until = time() + seconds
        with self.db:
            self.db.execute("INSERT INTO cooldown VALUES (?, ?) "
                            "ON CONFLICT(platform) DO UPDATE SET until=max(until, excluded.until)",
                            (platform, until))
        return until

    def _write_artifact(self, identifier, evidence):
        """在同一目录原子发布完整工件，读取者不会看到半份 JSON。"""
        temporary = self.root / f"{identifier}.{uuid4().hex}.tmp"
        destination = self.root / f"{identifier}.json"
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(evidence, stream, ensure_ascii=False)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def replace_pending_execution(self, evidence):
        """只更新已登记的未提交执行；保留既有证据索引与同一个引用。"""
        identifier = evidence["id"]
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.show(identifier)
            if previous.get("execution", {}).get("status") != "incomplete":
                raise ContractError("只能提交未完成的执行工件")
            prior_body = previous.get("response_body")
            if prior_body is not None and prior_body != evidence.get("response_body"):
                raise ContractError("不能覆盖已登记的原始证据")
            execution = evidence["execution"]
            if execution["status"] in {"completed", "partial"} and not isinstance(prior_body, str):
                linked = [ref for ref in execution["evidence"]
                          if ref["kind"] in {"origin_raw", "provider_raw"}]
                if not linked or any(not self._has_linked_body(identifier, ref["evidence_id"]) for ref in linked):
                    raise ContractError("必须先登记原始证据，才能提交完整执行")
            self._write_artifact(identifier, evidence)

    def _has_linked_body(self, execution_id, evidence_id):
        """核对已登记响应的归属与正文，拒绝提交悬空的证据引用。"""
        artifact = self.show(evidence_id)
        return artifact.get("execution_id") == execution_id and isinstance(artifact.get("response_body"), str)

    def save_catalog(self, platform, name, identifier, entries):
        """目录完成校验后才更新快照，引用早已登记的原始证据。"""
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO catalog VALUES (?, ?, ?, ?)",
                            (platform, name, identifier, json.dumps(entries)))

    def linked_evidence(self, platform, execution_id):
        """恢复未提交执行的已发布响应，不把尚未发布的占位记录算作证据。"""
        rows = self.db.execute("SELECT id FROM evidence WHERE platform=? AND operation<>'execution' ORDER BY rowid",
                               (platform,)).fetchall()
        for (identifier,) in rows:
            artifact = self.show(identifier)
            if artifact.get("execution_id") == execution_id and not artifact.get("checkpoint_pending"):
                yield artifact

    def save(self, evidence, catalog=None, *, batch_item=None, failure=None):
        """保存新证据，并在同一个索引事务内更新关联的运行状态。"""
        identifier = uuid4().hex
        evidence = {"version": 1, "id": identifier, **evidence}
        linked = "execution_id" in evidence
        if linked:
            # 索引先登记占位，再发布实际响应；进程中断不会留下无法追溯的正文。
            self._write_artifact(identifier, {**evidence, "response_body": None, "checkpoint_pending": True})
        else:
            self._write_artifact(identifier, evidence)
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
        if linked:
            self._write_artifact(identifier, evidence)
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
