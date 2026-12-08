from collections import Counter, defaultdict
from statistics import median
from urllib.parse import quote

from .filters import monthly_salary_range, title_text
from .requisitions import summarize as summarize_requisitions


EVIDENCE_FIELDS = {"title": "标题", "jd": "职位正文", "requirements": "任职要求", "descriptionPreview": "列表片段"}


def analyze(records):
    result = {
        "uniqueJobs": len(records),
        "bySource": dict(Counter(item["source"] for item in records)),
        "salaryAvailable": sum(bool(item.get("salary")) for item in records),
        "monthlySalaryK": monthly_salary_profile(records),
        "companyAvailable": sum(bool(item.get("company")) for item in records),
        "jdAvailable": sum(bool(item.get("jd")) for item in records),
        "experienceCounts": dict(Counter(item.get("experience") or "未提供" for item in records)),
        "educationCounts": dict(Counter(item.get("education") or "未提供" for item in records)),
        "duplicateCandidates": duplicate_candidates(records),
    }
    requisitions = summarize_requisitions(records)
    if requisitions["codedPostings"]:
        result["requisitions"] = requisitions
    return result


def monthly_salary_profile(records):
    salaries = [bounds for record in records if (bounds := monthly_salary_range(record.get("salary"))) is not None]
    if not salaries:
        return {"sampleCount": 0, "medianLower": None, "medianUpper": None}
    lower, upper = zip(*salaries)
    return {"sampleCount": len(salaries), "medianLower": format(median(lower), "f"), "medianUpper": format(median(upper), "f")}


def duplicate_candidates(records):
    groups = defaultdict(dict)
    for record in records:
        company = title_text(record.get("company") or "")
        if not company or company.startswith("某") or company in {"保密", "公司保密", "匿名公司"}:
            continue
        key = (record["city"], company, title_text(record["title"]))
        groups[key][record["source"], record["url"]] = record
    candidates = []
    for group in groups.values():
        if len(group) < 2:
            continue
        example = next(iter(group.values()))
        candidates.append({
            "city": example["city"], "company": example["company"], "title": example["title"],
            "postings": [{"source": source, "url": url} for source, url in group],
        })
    return candidates


def markdown(result):
    summary = result["analysis"]
    salary = summary.get("monthlySalaryK")
    if salary is None:
        salary = monthly_salary_profile(result["records"])
    lines = [
        "# 招聘信息发现", "",
        f"- 执行标识 `{result['runId']}`，模式 `{result['mode']}`，状态 `{result['status']}`。",
        f"- 收录 {summary['uniqueJobs']} 条，带薪资原文 {summary['salaryAvailable']} 条，"
        f"带公司名 {summary['companyAvailable']} 条，带 JD {summary['jdAvailable']} 条。",
        f"- 可核对月薪 {salary['sampleCount']} 条。",
        f"- 经验分布：{distribution(summary.get('experienceCounts', {}))}。",
        f"- 学历分布：{distribution(summary.get('educationCounts', {}))}。",
        "- 数量只反映本次采纳的页面样本。不同平台可能重复刊登同一个岗位。", "",
        "| 来源 | 状态 | 返回 | 采纳 | 拒收 | 重复 | 地点依据 | 说明 |",
        "|---|---|---:|---:|---:|---:|---|---|",
    ]
    for item in result["sources"]:
        values = [item.get(key, "") for key in (
            "source", "status", "received", "accepted", "rejected", "duplicates", "locationFilter", "reason",
        )]
        values[-1] = values[-1] or item.get("upstreamStatus", "")
        lines.append("| " + " | ".join(cell(value) for value in values) + " |")
    for item in result["sources"]:
        if item.get("coverage") == "public_page" and "scanned" in item:
            lines.extend(["", f"- {cell(item['source'])} 公开页解析出 {item['scanned']} 条有效链接，"
                                f"MCP 返回 {item['received']} 条供本地核验。"])
    if requisitions := summary.get("requisitions"):
        lines.extend(["", f"- {requisitions['codedPostings']} 条刊登可核对招聘编号，"
                          f"共 {requisitions['distinctCodes']} 个编号。"])
    lines.extend(["", "| 职位 | 来源 | 公司 | 薪资 | 实际地点 | 经验 | 学历 | JD |",
                  "|---|---|---|---|---|---|---|---|"])
    for job in result["records"]:
        title = cell(job["title"]).replace("[", "\\[").replace("]", "\\]")
        title = f"[{title}]({job['url']})"
        other = [cell(job.get(key, "—")) for key in ("source", "company", "salary", "rawLocation", "experience", "education")]
        description = "已保存" if job.get("jd") else "列表片段" if job.get("descriptionPreview") else "—"
        lines.append("| " + " | ".join([title, *other, description]) + " |")
    candidates = summary.get("duplicateCandidates", [])
    if candidates:
        lines.extend(["", "## 重复刊登候选", ""])
        for item in candidates:
            postings = "、".join(f"[{post['source']} 职位 {index}]({post['url']})"
                                for index, post in enumerate(item["postings"], start=1))
            lines.append(f"- {cell(item['company'])} · {cell(item['title'])} · {cell(item['city'])}。{postings}")
    if result["details"]:
        lines.extend(["", "## 详情调用", ""])
        for item in result["details"]:
            suffix = f"，{cell(item['reason'])}" if item.get("reason") else ""
            lines.append(f"- [职位详情]({item['url']})，`{item['status']}`{suffix}")
    return "\n".join(lines) + "\n"


def search_markdown(result):
    terms = "、".join(cell(term) for term in result["terms"])
    titles = "、".join(cell(term) for term in result["titleAny"])
    jobs = result["jobs"]
    companies = {job["company"] for job in jobs if job["company"]}
    lines = [f"# {cell(result['city'])}招聘发现简报", "", f"检索短语为 {terms}。"]
    if titles:
        lines.append(f"标题范围为 {titles}。")
    if result.get("selection") == "latest_live_per_scope":
        lines.append("实时存档按城市选择每个采样范围最近可用的一轮。")
    lines.append(f"在选定的 {len(result['inputs'])} 份来源样本中找到 {len(jobs)} 条刊登，涉及 {len(companies)} 家可辨识雇主。")
    if jobs:
        lines.extend(["", "## 职位线索", ""])
        for job in jobs:
            url = quote(job["url"], safe=":/?=#%&+@;,-._~")
            label = cell(job["title"]).replace("[", "\\[").replace("]", "\\]")
            company = job["company"] or job["source"]
            lines.append(f"- [{label}]({url}) · {cell(company)} · {cell(job['location'])}")
            excerpts = {}
            for hit in (job.get("skills") or job["matches"]):
                excerpts.setdefault(hit["field"], hit["excerpt"])
            for field, excerpt in excerpts.items():
                lines.append(f"  - {EVIDENCE_FIELDS[field]}提及「{cell(excerpt)}」。")
    if result.get("skillMentions"):
        lines.extend(["", "## 能力证据", "", "| 能力 | 命中刊登 | 雇主 | 证据出处 |", "|---|---:|---|---|"])
        for skill in result["skillMentions"]:
            fields = "、".join(f"{EVIDENCE_FIELDS[field]} {count} 条" for field, count in skill["postingsByField"].items())
            values = (skill["name"], skill["postings"], "、".join(skill["employers"]) or "—", fields or "本样本未命中")
            lines.append("| " + " | ".join(map(cell, values)) + " |")
    lines.extend(["", "## 样本范围", "", "| 来源 | 证据类型 | 重读刊登 | 同城核验 | 执行完成时间 | 执行标识 |",
                  "|---|---|---:|---:|---|---|"])
    for item in result["inputs"]:
        mode = {"live": "实时响应存档", "browser_snapshot": "浏览器采样", "official_detail": "官网详情核验"}[item["evidenceMode"]]
        if "reportedPageTotal" in item:
            mode += f"，原页显示 {item['reportedPageTotal']} 条"
        values = (item["sourceName"], mode, item["candidates"], item["cityVerified"], item["runCompletedAt"], f"`{item['runId']}`")
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    if result["skippedRunIds"]:
        skipped = "、".join(f"`{cell(run_id)}`" for run_id in result["skippedRunIds"])
        lines.extend(["", f"缺少可用样本的执行为 {skipped}。"])
    if gaps := result.get("moreRecentUnusableScopes"):
        lines.extend(["", f"有 {len(gaps)} 个范围的较新执行缺少可用样本，详细原因见 JSON 输出。"])
    return "\n".join(lines) + "\n"


def distribution(counts):
    return "，".join(f"{cell(label)} {count} 条" for label, count in counts.items()) or "无样本"


def cell(value):
    return " ".join(str(value).split()).replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")
