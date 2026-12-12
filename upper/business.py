"""B3：招聘领域模型与持久化。

一次导入在一个事务边界内完成：读取结果 → 字段映射 → JobImport → Job → JobObservation。
只依赖 B1/B2 的输出，不访问 platform-data 的内部结构。
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from upper.flexport import map_execution

#: 业务库结构版本，与 `business_schema.sql` 的 `user_version` 一致。
SCHEMA_VERSION = 1

#: 结构文件与模块同级存放。
SCHEMA = Path(__file__).with_name("business_schema.sql")

#: Job 的可变当前字段；更新时整份快照覆盖，不逐字段拼接。
JOB_FIELDS = ("title", "company_name", "location_text", "city_text", "job_url",
              "jd_text", "salary", "experience", "education")


def timestamp():
    """返回 UTC 的 ISO 8601 时间戳，与 platform-data 的观测时间同格式。"""
    return datetime.now(timezone.utc).isoformat()


def open_business(path):
    """打开业务库并保证结构就绪；不存在的库按当前版本初始化。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        connection.executescript(SCHEMA.read_text(encoding="utf-8"))
    elif version != SCHEMA_VERSION:
        connection.close()
        raise ValueError(f"业务库结构版本不受支持：{version}")
    return connection


def find_job(connection, source, source_job_id):
    """按来源与来源岗位标识读取岗位当前快照。"""
    row = connection.execute(
        "SELECT * FROM job WHERE source = ? AND source_job_id = ?", (source, source_job_id),
    ).fetchone()
    return dict(row) if row is not None else None


def _dump(value):
    """把结构化字段序列化为稳定 JSON 文本。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _newer(observed_at, current):
    """判断新观测是否严格新于当前值；时间相同或缺失时不覆盖。"""
    if not isinstance(observed_at, str) or not isinstance(current, str):
        return False
    return observed_at > current


def _upsert_job(connection, job, observed_at, imported_at):
    """写入岗位实体，返回 `("created" | "updated" | "kept", job_id)`。"""
    existing = find_job(connection, job["source"], job["source_job_id"])
    if existing is None:
        cursor = connection.execute(
            "INSERT INTO job (source, source_job_id, title, company_name, location_text, city_text,"
            " job_url, jd_text, salary, experience, education, mapping_version,"
            " current_observed_at, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (job["source"], job["source_job_id"], job["title"], job["company_name"],
             job["location_text"], job["city"], job["job_url"], job["jd_text"], job["salary"],
             job["experience"], job["education"], job["mapping_version"], observed_at,
             imported_at, imported_at),
        )
        return "created", cursor.lastrowid
    if not _newer(observed_at, existing["current_observed_at"]):
        return "kept", existing["id"]
    connection.execute(
        "UPDATE job SET title = ?, company_name = ?, location_text = ?, city_text = ?, job_url = ?,"
        " jd_text = ?, salary = ?, experience = ?, education = ?, mapping_version = ?,"
        " current_observed_at = ?, updated_at = ? WHERE id = ?",
        (job["title"], job["company_name"], job["location_text"], job["city"], job["job_url"],
         job["jd_text"], job["salary"], job["experience"], job["education"],
         job["mapping_version"], observed_at, imported_at, existing["id"]),
    )
    return "updated", existing["id"]


def _import_record(connection, record, imported_at, seen):
    """导入一条映射记录；返回该条的处置结果。"""
    job = record["job"]
    observed_at = record["observed_at"]
    action, job_id = _upsert_job(connection, job, observed_at, imported_at)
    diagnostics = list(record["diagnostics"])
    if job["source_job_id"] in seen:
        diagnostics.append("duplicate_in_execution")
    seen.add(job["source_job_id"])
    connection.execute(
        "INSERT INTO job_observation (job_id, source, source_job_id, execution_id, evidence_id,"
        " record_index, observed_at, mapping_version, snapshot_json, diagnostics_json, imported_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (job_id, job["source"], job["source_job_id"], record["execution_id"],
         record["evidence_id"], record["row_index"], observed_at, job["mapping_version"],
         _dump(job), _dump(diagnostics) if diagnostics else None, imported_at),
    )
    return action, diagnostics


def _import_row(connection, execution, mapped, imported_at):
    """写入 JobImport 摘要。"""
    issues = {
        "failures": mapped["failures"],
        "diagnostics": mapped["stats"]["diagnostics"],
        "duplicate_ids": mapped["stats"]["duplicate_ids"],
    }
    cursor = connection.execute(
        "INSERT INTO job_import (source, execution_id, execution_status, sample_status,"
        " mapping_version, requested_scope_json, effective_scope_json, observed_scope_json,"
        " counts_json, mapping_issues_json, imported_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (mapped["source"], execution["execution_id"], execution["status"], execution["sample"],
         mapped["mapping_version"], _dump(execution["scope"]["requested"]),
         _dump(execution["scope"]["effective"]), _dump(execution["scope"]["observed"]),
         _dump(execution["counts"]), _dump(issues), imported_at),
    )
    return cursor.lastrowid


def import_execution(connection, execution, *, imported_at=None):
    """把一次执行结果导入业务库，整体在一个事务内完成。

    同一 `(source, execution_id)` 已导入时只返回 `already_imported`，不重复写入。
    """
    imported_at = imported_at or timestamp()
    mapped = map_execution(execution)
    source = mapped["source"]
    existing = connection.execute(
        "SELECT id FROM job_import WHERE source = ? AND execution_id = ?",
        (source, execution["execution_id"]),
    ).fetchone()
    if existing is not None:
        return {"status": "already_imported", "job_import_id": existing["id"], "source": source,
                "execution_id": execution["execution_id"], "jobs_created": 0, "jobs_updated": 0,
                "observations": 0, "duplicates": 0, "failures": len(mapped["failures"]),
                "sample_status": execution["sample"]}
    connection.execute("BEGIN IMMEDIATE")
    try:
        job_import_id = _import_row(connection, execution, mapped, imported_at)
        seen = set()
        created = updated = duplicates = 0
        for record in mapped["records"]:
            record = {**record, "execution_id": execution["execution_id"]}
            action, diagnostics = _import_record(connection, record, imported_at, seen)
            created += action == "created"
            updated += action == "updated"
            duplicates += "duplicate_in_execution" in diagnostics
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    return {"status": "imported", "job_import_id": job_import_id, "source": source,
            "execution_id": execution["execution_id"], "jobs_created": created,
            "jobs_updated": updated, "observations": len(mapped["records"]),
            "duplicates": duplicates, "failures": len(mapped["failures"]),
            "sample_status": execution["sample"]}
