import re


HOST = "sensetime.jobs.feishu.cn"
PORTAL = f"https://{HOST}/exp/position/list"
LINK_PATTERN = r"/exp/position/([0-9]+)/detail"
REGISTRY = {
    "server": "feishu-sensetime-browser", "version": "1", "searchTool": "feishu_browser_list",
    "sources": [{"id": "feishu-sensetime", "name": "商汤科技", "role": "supplementary",
                 "hosts": [HOST], "cityField": "location"}],
}


def to_fixture(capture, request):
    if not isinstance(capture, dict) or capture.get("portal") != PORTAL or capture.get("city") != request.get("city"):
        raise ValueError("需要与任务城市一致的商汤官网公开列表采样")
    rows = capture.get("jobs")
    total = capture.get("pageTotal")
    if not isinstance(rows, list) or type(total) is not int or total < len(rows):
        raise ValueError("商汤列表采样缺少可核对的卡片或显示数量")
    keyword = request["keyword"].casefold()
    jobs = []
    for raw in rows:
        if not isinstance(raw, dict):
            raise ValueError("商汤卡片必须是对象")
        title, location, description = (raw.get(key, "") for key in ("title", "location", "description"))
        link = raw.get("url", "")
        if not all(isinstance(value, str) for value in (title, location, description, link)):
            raise ValueError("商汤卡片字段格式不符")
        matched = re.fullmatch(rf"https://{re.escape(HOST)}{LINK_PATTERN}", link)
        if not matched or matched[1] != raw.get("id") or not title.strip():
            raise ValueError("商汤卡片缺少可核对的官方职位标识")
        if keyword in title.casefold() or keyword in description.casefold():
            jobs.append({**raw, "source": "feishu-sensetime", "company": "商汤科技", "jobDetail": link})
    summary = {"source": "feishu-sensetime", "status": "ok", "coverage": "browser_snapshot",
               "count": len(jobs), "partial": True,
               "note": f"原页显示 {total} 条，本次保存 {len(rows)} 张卡片"}
    payload = {"jobs": jobs, "metadata": {"sources": [summary]}, "capture": capture}
    return {"searchArguments": request, "search": payload}
