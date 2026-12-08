import json
import sqlite3
import time
from contextlib import contextmanager

from .model import encode, ROOT


@contextmanager
def open_store(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            objects = db.execute("SELECT name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'").fetchone()
            if objects:
                raise ValueError("SQLite 文件不是信息发现数据库")
            for statement in (ROOT / "discovery/schema.sql").read_text(encoding="utf-8").split(";"):
                if statement.strip():
                    db.execute(statement)
        elif version != 1:
            raise ValueError(f"不支持的 SQLite 结构版本 {version}")
        db.commit()
        yield db
    finally:
        db.close()


def begin_run(db, run_id, task, search_key, mode):
    with db:
        db.execute(
            "INSERT INTO discovery_run (id, task_json, search_key, started_at, mode) VALUES (?, ?, ?, ?, ?)",
            (run_id, encode(task), search_key, time.time(), mode),
        )


def save_search(db, run_id, raw):
    with db:
        db.execute("UPDATE discovery_run SET search_json = ? WHERE id = ?", (encode(raw), run_id))


def finish_run(db, result):
    with db:
        if result["mode"] != "reuse":
            for record in result["records"]:
                db.execute(
                    """UPDATE job_record SET latest_json = ?, latest_run_id = ?
                       WHERE id = ? AND (latest_run_id IS NULL OR ? = 'live'
                       OR (SELECT mode FROM discovery_run WHERE id = latest_run_id) = 'replay')""",
                    (encode(record), result["runId"], record["id"], result["mode"]),
                )
        db.execute(
            "UPDATE discovery_run SET completed_at = ?, result_json = ? WHERE id = ?",
            (time.time(), encode(result), result["runId"]),
        )


def reusable_run(db, search_key, now):
    rows = db.execute(
        """SELECT result_json FROM discovery_run
           WHERE search_key = ? AND completed_at BETWEEN ? AND ? AND mode = 'live'
           ORDER BY completed_at DESC""",
        (search_key, now - 86400, now),
    )
    for row in rows:
        result = json.loads(row["result_json"])
        if result["status"] in {"success", "partial", "no_match"}:
            return result
    return None


def record_observation(db, run_id, source, kind, raw, disposition, normalized=None, job_id=None):
    with db:
        if normalized and job_id is None:
            key = (source, normalized["url"])
            db.execute("INSERT OR IGNORE INTO job_record (source, url) VALUES (?, ?)", key)
            job_id = db.execute(
                "SELECT id FROM job_record WHERE source = ? AND url = ?", key,
            ).fetchone()[0]
        cursor = db.execute(
            """INSERT INTO job_observation
               (run_id, job_id, source, kind, observed_at, raw_json, disposition, normalized_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, job_id, source, kind, time.time(), encode(raw), disposition,
             encode(normalized) if normalized else None),
        )
        return job_id, cursor.lastrowid


def get_result(db, run_id):
    row = db.execute("SELECT result_json FROM discovery_run WHERE id = ?", (run_id,)).fetchone()
    if not row or not row["result_json"]:
        raise ValueError("未找到已完成的执行")
    return json.loads(row["result_json"])


def observations(db, run_id, observation_id=None, include_raw=False):
    result = get_result(db, run_id)
    evidence_run_id = result.get("reusedFrom", run_id)
    rows = db.execute(
        """SELECT * FROM job_observation WHERE run_id = ? AND (? IS NULL OR id = ?) ORDER BY id""",
        (evidence_run_id, observation_id, observation_id),
    )
    for row in rows:
        item = dict(row)
        raw = item.pop("raw_json")
        normalized = item.pop("normalized_json")
        if include_raw:
            item["raw"] = json.loads(raw)
        if normalized:
            item["normalized"] = json.loads(normalized)
        yield item
