import json
import re
from collections import Counter, defaultdict

from . import feishu_browser, greenhouse, jobs, moka
from .mcp_jobs import unpack_response
from .model import city_name, encode
from .snapshots import iso_time, load_observations, source_scopes
from .store import get_result


def search_saved(db, run_ids, city, terms, *, browser_runs=(), title_any=(), skills=(), latest=False):
    city = city_name(city)
    terms = list(dict.fromkeys(" ".join(term.split()) for term in terms))
    titles = list(dict.fromkeys(" ".join(title.split()) for title in title_any))
    if not city or not terms or any(not term for term in terms) or any(not title for title in titles):
        raise ValueError("存量检索需要城市和关键词，标题条件传入时也需非空")
    if latest and run_ids:
        raise ValueError("--latest 与实时执行标识请选择一种")
    if set(run_ids) & set(browser_runs) or not (run_ids or browser_runs or latest):
        raise ValueError("请提供至少一项证据，每个执行标识只使用一种证据方式")
    skill_terms = defaultdict(list)
    skills_by_term = defaultdict(list)
    for name, alias in skills:
        name, alias = name.strip(), " ".join(alias.split())
        if not name or not alias:
            raise ValueError("能力名称和匹配短语需非空")
        if alias not in skill_terms[name]:
            skill_terms[name].append(alias)
            skills_by_term[alias].append(name)

    selected = None
    gaps = []
    if latest:
        selected, gaps = latest_scopes(db, city)
        run_ids = selected
    runs = []
    for run_id in dict.fromkeys((*run_ids, *browser_runs)):
        result = get_result(db, run_id)
        browser = run_id in browser_runs
        if result["mode"] != ("replay" if browser else "live"):
            raise ValueError(f"执行模式与检索输入不一致：{run_id}")
        if not browser and any("snapshotUsable" not in source for source in result["sources"]):
            result["sources"] = list(load_observations(db, run_id)["sources"].values())
        row = db.execute("SELECT search_key, search_json, completed_at FROM discovery_run WHERE id = ?", (run_id,)).fetchone()
        runs.append((row["completed_at"], run_id, row, result, browser))

    seen = set()
    matches = []
    inputs = []
    skipped = []
    for completed, run_id, row, result, browser in sorted(runs, reverse=True):
        detail_only = bool(json.loads(row["search_key"]).get("detailUrl"))
        this_run = list(saved_candidates(run_id, row, result, browser=browser))
        if not this_run:
            skipped.append(run_id)
        for source, candidates, stored in this_run:
            if selected is not None and not browser and source["id"] not in selected[run_id]:
                continue
            mode = "official_detail" if detail_only else "browser_snapshot" if browser else "live"
            stats = {"runId": run_id, "source": source["id"], "evidenceMode": mode,
                     "sourceName": source.get("name", source["id"]),
                     "candidates": len(candidates), "cityVerified": 0, "runCompletedAt": iso_time(completed)}
            if selected is not None and not browser:
                stats["scope"] = selected[run_id][source["id"]]
            if browser:
                stats["reportedPageTotal"] = json.loads(row["search_json"])["capture"]["pageTotal"]
            inputs.append(stats)
            for raw, location_field in candidates:
                url = jobs.canonical_url(jobs.text(raw, "jobDetail"), source)
                key = (source["id"], url)
                if not url or key in seen:
                    continue
                seen.add(key)
                if detail_only:
                    record = stored.get(key)
                    if record and record["city"] != city:
                        record = None
                    fields = {}
                else:
                    _, record, fields = jobs.normalize_job(raw, source, city, location_field)
                if record is None:
                    continue
                stats["cityVerified"] += 1
                if titles and not any(matching_term(title, record["title"]) for title in titles):
                    continue
                evidence = match_job(record, fields, stored.get(key, {}), terms)
                if evidence:
                    job = {"source": source["id"], "runId": run_id, "runCompletedAt": iso_time(completed),
                           "url": url, "title": record["title"], "city": city, "location": record["rawLocation"],
                           "company": record.get("company"), "evidenceMode": mode, "matches": evidence}
                    if skills_by_term:
                        found = match_job(record, fields, stored.get(key, {}), skills_by_term,
                                          value_fields=("requirements", "jd", "descriptionPreview"))
                        job["skills"] = [{**hit, "name": name} for hit in found for name in skills_by_term[hit["term"]]]
                    matches.append(job)
    counts = dict(Counter(row["source"] for row in matches))
    result = {"city": city, "terms": terms, "titleAny": titles, "inputs": inputs,
              "skippedRunIds": skipped, "matchesBySource": counts,
              "withoutTitleMatch": sum(all(e["field"] != "title" for e in job["matches"]) for job in matches),
              "jobs": matches}
    if skill_terms:
        result["skillMentions"] = summarize_skills(matches, skill_terms)
    if latest:
        result["selection"] = "latest_live_per_scope"
        result["moreRecentUnusableScopes"] = gaps
    return result


def latest_scopes(db, city):
    rows = db.execute(
        """SELECT id, search_key, search_json, result_json, completed_at FROM discovery_run
           WHERE mode = 'live' AND completed_at IS NOT NULL AND result_json IS NOT NULL
             AND json_extract(search_key, '$.city') = ?
           ORDER BY completed_at DESC, rowid DESC""", (city,),
    )
    covered = set()
    newest_unusable = {}
    selected = {}
    for row in rows:
        result = json.loads(row["result_json"])
        sources = result["sources"]
        if row["search_json"] and any("snapshotUsable" not in source for source in sources):
            sources = load_observations(db, row["id"])["sources"].values()
        scopes = source_scopes(row["search_key"])
        for source in sources:
            source_id = source["source"]
            scope = scopes[source_id]
            fingerprint = encode(scope)
            if fingerprint in covered:
                continue
            scope_fields = ("keyword", "page", "publicPage", "filters", "detailUrl")
            description = {field: scope[field] for field in scope_fields if scope.get(field)}
            if source.get("coverage") == "official_detail" and source["status"] == "no_match":
                covered.add(fingerprint)
                continue
            usable_detail = source.get("coverage") == "official_detail" and source["status"] == "success" and result["records"]
            if not usable_detail and (not row["search_json"] or not source.get("snapshotUsable")):
                newest_unusable.setdefault(fingerprint, {"source": source_id, "runId": row["id"], "scope": description,
                                                        "completedAt": iso_time(row["completed_at"]),
                                                        "status": source["status"], "reason": source.get("reason")})
                continue
            covered.add(fingerprint)
            selected.setdefault(row["id"], {})[source_id] = description
    return selected, list(newest_unusable.values())


def summarize_skills(jobs, skill_terms):
    summaries = []
    for name, aliases in skill_terms.items():
        postings = set()
        employers = set()
        counts = Counter()
        for job in jobs:
            fields = {evidence["field"] for evidence in job["skills"] if evidence["name"] == name}
            if fields:
                postings.add((job["source"], job["url"]))
                if job["company"]:
                    employers.add(job["company"])
                counts.update(fields)
        summaries.append({"name": name, "terms": list(aliases), "postings": len(postings),
                          "employers": sorted(employers), "postingsByField": dict(counts)})
    return summaries


def saved_candidates(run_id, row, result, *, browser=False):
    scopes = source_scopes(row["search_key"])
    stored = {(record["source"], record["url"]): record for record in result["records"]}
    if not browser and any(scope.get("detailUrl") for scope in scopes.values()):
        for source_id, scope in scopes.items():
            records = [({"jobDetail": url}, "") for owner, url in stored if owner == source_id]
            if records:
                yield scope["registry"]["source"], records, stored
        return
    if not row["search_json"]:
        return
    raw = json.loads(row["search_json"])
    if raw.get("isError") or raw.get("transportError"):
        return
    payload = unpack_response(raw)
    # 早期回放数据采用原生结果，实时 MCP 响应通常有结构化内容或文本信封。
    if "jobs" not in payload and isinstance(raw.get("jobs"), list):
        payload = raw
    for summary in result["sources"]:
        scope = scopes[summary["source"]]
        source = scope["registry"]["source"]
        if browser:
            if scope["registry"]["server"] != feishu_browser.REGISTRY["server"] or summary.get("coverage") != "browser_snapshot":
                raise ValueError(f"所选回放缺少已登记的浏览器采样证据：{run_id}")
            full = feishu_browser.to_fixture(raw.get("capture"), {"city": scope["city"], "keyword": ""})
            candidates = full["search"]["jobs"]
        elif not summary.get("snapshotUsable"):
            continue
        else:
            candidates = payload.get("jobs", [])
        if source.get("adapter") == "greenhouse":
            board_payload, board_raw = greenhouse.convert(source["board"], "", raw.get("response"))
            if board_raw.get("isError"):
                raise ValueError(f"招聘板原始结果无法重读：{run_id}")
            candidates = board_payload["jobs"]
        elif source.get("adapter") == "moka":
            page_payload, page_raw = moka.convert(source["board"], "", scope["page"], raw.get("response"))
            if page_raw.get("isError"):
                raise ValueError(f"Moka 列表原始结果无法重读：{run_id}")
            candidates = page_payload["jobs"]
        if not isinstance(candidates, list):
            continue
        yield source, [(job, summary["locationFilter"]) for job in candidates
                       if isinstance(job, dict) and job.get("source") == source["id"]], stored


def match_job(record, fields, stored, terms, *, value_fields=("title", "jd", "requirements", "descriptionPreview")):
    found = []
    for field in value_fields:
        value = record.get(field) or stored.get(field, "")
        normalized = " ".join(value.split())
        source = stored.get("fieldSources", {}).get(field, {"kind": "search", "field": fields.get(field)})
        for term in terms:
            hit = matching_term(term, normalized)
            if hit:
                start, end = max(0, hit.start() - 65), min(len(normalized), hit.end() + 65)
                excerpt = normalized[start:end].strip()
                excerpt = ("…" if start else "") + excerpt + ("…" if end < len(normalized) else "")
                found.append({"field": field, "term": term, "excerpt": excerpt, "source": source})
    return found


def matching_term(term, value):
    pattern = re.escape(term)
    if term[0].isascii() and term[0].isalnum():
        pattern = r"(?<![A-Za-z0-9])" + pattern
    if term[-1].isascii() and term[-1].isalnum():
        pattern += r"(?![A-Za-z0-9])"
    return re.search(pattern, value, re.IGNORECASE)
