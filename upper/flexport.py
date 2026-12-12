"""Flexport 来源字段映射（`flexport-v1`）。

只消费 B1 的读取结果：不访问网络、不读 platform-data 存储、不解释内部路径。
JD 清理与城市解析复用旧 Greenhouse 实现，避免重复编写。
"""

import re
from collections import Counter
from urllib.parse import urlsplit

from discovery.greenhouse import CITY_ALIASES, HOSTS, city_names, description

#: 来源标识，与 platform-data 的登记名一致。
SOURCE = "greenhouse-flexport"

#: 映射规则版本；字段语义变化时必须同步升级。
MAPPING_VERSION = "flexport-v1"

#: 该来源的看板标识，用于校验职位链接路径。
BOARD = "flexport"

#: Greenhouse 的职位详情路径；与旧实现的 canonical_url 规则一致。
JOB_PATH = re.compile(rf"/{BOARD}/jobs/[0-9]+")


def _text(value):
    """把来源值收敛为去空白字符串；非字符串返回 None。"""
    return value.strip() if isinstance(value, str) else None


def _identifier(value):
    """把来源岗位标识转为稳定字符串；拒绝布尔与浮点以免丢精度。"""
    if isinstance(value, bool):
        return None, "invalid_record_id"
    if isinstance(value, int):
        return str(value), None
    if isinstance(value, str) and value.strip().isdigit():
        return value.strip(), None
    return None, "invalid_record_id"


def _location(value):
    """从地点对象取原文与城市；城市只沿用既有别名规则，不猜测。"""
    if value is None:
        return None, None, ["location_missing"]
    if isinstance(value, dict):
        text = _text(value.get("name"))
    elif isinstance(value, str):
        text = _text(value)
    else:
        return None, None, ["location_shape_unexpected"]
    if not text:
        return None, None, ["location_name_missing"]
    names = [name for name in city_names(text) if name]
    if not names:
        return text, None, ["city_unrecognized"]
    city = names[0]
    return text, city, ([] if city.casefold() in CITY_ALIASES else ["city_not_in_alias_table"])


def _job_url(value):
    """按旧 Greenhouse 白名单校验职位链接；无效链接不进入业务结果。"""
    if value is None:
        return None, ["job_url_missing"]
    if not isinstance(value, str):
        return None, ["job_url_invalid"]
    try:
        parts = urlsplit(value.strip())
        path = parts.path.rstrip("/")
        if parts.scheme != "https" or parts.netloc not in HOSTS or not JOB_PATH.fullmatch(path):
            return None, ["job_url_invalid"]
    except ValueError:
        return None, ["job_url_invalid"]
    return f"https://job-boards.greenhouse.io{path}", []


def _jd(value):
    """还原 JD 正文：先解实体再去标签，保留段落换行。"""
    if value is None:
        return None, ["jd_missing"]
    if not isinstance(value, str):
        return None, ["jd_invalid"]
    text = description(value)
    return text, ([] if text.strip() else ["jd_empty"])


def map_record(record):
    """把一条 normalized 记录映射为岗位字段。

    返回 `{"ok": True, "job": {...}, "diagnostics": [...]}`；
    整条无法映射时返回 `{"ok": False, "reason": {"code", "message"}}`。
    """
    if not isinstance(record, dict):
        return {"ok": False, "reason": {"code": "invalid_record", "message": "记录不是对象"}}
    identifier, failure = _identifier(record.get("id"))
    if identifier is None:
        return {"ok": False, "reason": {"code": failure, "message": "缺少可用的来源岗位标识"}}
    title = _text(record.get("title"))
    if not title:
        return {"ok": False, "reason": {"code": "invalid_title", "message": "标题为空或不是文本"}}
    location_text, city, diagnostics = _location(record.get("location"))
    job_url, url_diagnostics = _job_url(record.get("absolute_url"))
    jd_text, jd_diagnostics = _jd(record.get("content"))
    return {
        "ok": True,
        "job": {
            "source": SOURCE,
            "source_job_id": identifier,
            "mapping_version": MAPPING_VERSION,
            "title": title,
            "company_name": _text(record.get("company_name")),
            "location_text": location_text,
            "city": city,
            "job_url": job_url,
            "jd_text": jd_text,
            "salary": None,
            "experience": None,
            "education": None,
        },
        "diagnostics": diagnostics + url_diagnostics + jd_diagnostics,
    }


def map_execution(execution):
    """映射一次读取结果里的全部接受记录，并汇总统计。"""
    records, failures = [], []
    missing = Counter()
    diagnostics = Counter()
    alias_translated = 0
    for row in execution.get("accepted") or []:
        mapped = map_record(row.get("record"))
        if not mapped["ok"]:
            failures.append({**mapped["reason"], "row_index": row.get("row_index"),
                             "evidence_id": row.get("evidence_id")})
            continue
        job = mapped["job"]
        for field in ("company_name", "location_text", "city", "job_url", "jd_text"):
            if job[field] is None:
                missing[field] += 1
        diagnostics.update(mapped["diagnostics"])
        if "city_not_in_alias_table" not in mapped["diagnostics"] and job["city"] is not None:
            alias_translated += 1
        records.append({"job": job, "row_index": row.get("row_index"),
                        "evidence_id": row.get("evidence_id"),
                        "observed_at": row.get("observed_at"),
                        "diagnostics": mapped["diagnostics"]})
    identifiers = [record["job"]["source_job_id"] for record in records]
    return {
        "source": SOURCE,
        "mapping_version": MAPPING_VERSION,
        "execution_id": execution.get("execution_id"),
        "records": records,
        "failures": failures,
        "stats": {
            "total": len(records) + len(failures),
            "mapped": len(records),
            "failed": len(failures),
            "unique_ids": len(set(identifiers)),
            "duplicate_ids": len(identifiers) - len(set(identifiers)),
            "city_recognized": sum(1 for record in records if record["job"]["city"] is not None),
            "city_alias_translated": alias_translated,
            "city_unrecognized": diagnostics.get("city_unrecognized", 0),
            "job_url_valid": sum(1 for record in records if record["job"]["job_url"] is not None),
            "job_url_invalid": diagnostics.get("job_url_invalid", 0),
            "jd_empty": diagnostics.get("jd_empty", 0),
            "field_missing": dict(missing),
            "diagnostics": dict(diagnostics),
        },
    }
