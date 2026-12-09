import json
import sys
from contextlib import ExitStack, nullcontext, suppress
from datetime import datetime, timezone
from time import monotonic, sleep, time
from urllib.parse import urlencode

from websockets.exceptions import WebSocketException

from . import acquire, browser_page, cdp
from .boss_search_page import RESULT_PATH, ManualHandoff, SearchPage, capture_limit, request_fields, require_search
from .contracts import AccessError, AcquisitionError, ContractError, rate_scope
from .session.registry import SessionRegistry


OPERATION = "jobs.search.browser"


def register(actions):
    search = actions.add_parser("search", help="通过 Chrome 搜索 BOSS 并读取结果页")
    search.add_argument("platform", choices=("boss",))
    search.add_argument("--query", required=True, type=str.strip, help="职位关键词")
    search.add_argument("--city", required=True, help="BOSS 城市编码")
    search.add_argument("--pages", type=int, default=1, help="最多请求的页数")
    search.add_argument("--refresh", action="store_true", help="重新搜索，仍经过调用间隔和暂停检查")
    browser_page.register_managed_options(search)


def summarize(pages, *, cached=False, failure=None):
    jobs = {job["id"]: job for page in pages for job in page["jobs"]}
    return {"status": "partial" if failure else "ok", "source": "browser_response", "cached": cached,
            "page_count": len(pages), "count": len(jobs), "jobs": list(jobs.values()),
            "pages": [{key: page[key] for key in ("page", "evidence_id", "has_more")} for page in pages],
            "failure": failure}


def recent_pages(store, query, city, maximum):
    lower_bound = datetime.fromtimestamp(time() - 86400, timezone.utc)
    latest = {}
    for item in store.list("boss"):
        if item["operation"] != OPERATION:
            continue
        evidence = store.show(item["id"])
        params = evidence["request"]["parameters"]
        if (params["query"], params["city"]) != (query, city) or evidence.get("failure_code"):
            continue
        if datetime.fromisoformat(evidence["observed_at"]) < lower_bound:
            continue
        if params["page"] == 1:
            latest.clear()
        latest[params["page"]] = {**json.loads(evidence["response_body"]), "evidence_id": item["id"]}
    pages = []
    for number in range(1, maximum + 1):
        if number not in latest:
            break
        pages.append(latest[number])
        if not pages[-1]["has_more"]:
            break
    return pages


def parse_page(body, observed, query, city, page):
    try:
        response = json.loads(body)
    except ValueError as error:
        raise ContractError("BOSS 返回无法读取的列表响应") from error
    if not isinstance(response, dict) or "code" not in response:
        raise ContractError("BOSS 列表响应缺少状态")
    if type(response["code"]) not in {int, str} or response["code"] not in (0, "0"):
        raise AccessError("BOSS 列表返回非成功状态，已停止继续搜索")
    params = request_fields(observed)
    for name, expected in (("query", query), ("city", city), ("page", str(page))):
        if name in params and params[name] != expected:
            raise ContractError("BOSS 实际返回的请求范围与指定搜索不一致")
    if page > 1 and params.get("page") != str(page):
        raise ContractError("无法验证 BOSS 已请求指定的下一页")
    payload = response.get("zpData")
    if (not isinstance(payload, dict) or not isinstance(payload.get("jobList"), list)
            or type(payload.get("hasMore")) is not bool):
        raise ContractError("BOSS 列表或分页字段发生变化")
    jobs = {}
    for job in payload["jobList"]:
        if not isinstance(job, dict) or not all(isinstance(job.get(key), str) and job[key]
                                               for key in ("encryptJobId", "jobName")):
            raise ContractError("BOSS 职位缺少可验证的标识或标题")
        identifier = job["encryptJobId"]
        jobs[identifier] = {"id": identifier, "title": job["jobName"], "company": job.get("brandName"),
                            "salary": job.get("salaryDesc"), "city": job.get("cityName"),
                            "district": job.get("areaDistrict"), "location": job.get("businessDistrict"),
                            "experience": job.get("jobExperience"), "degree": job.get("jobDegree")}
    return {"page": page, "has_more": payload["hasMore"], "jobs": list(jobs.values())}


def page_evidence(origin, parameters, adapter_version, verification):
    evidence = {"platform": "boss", "operation": OPERATION, "adapter_version": adapter_version,
                "transport": "browser_response", "observed_at": datetime.now(timezone.utc).isoformat(),
                "request": {"endpoint": origin + RESULT_PATH, "method": None, "parameters": parameters},
                "response_body": None, "response_path": [], "response_fields": None, "http_status": None}
    if verification:
        evidence["verification_trial"] = True
    return evidence


def record_failure(store, scope, evidence, error):
    reason = str(error)
    code = "request_failed"
    if isinstance(error, TimeoutError):
        code = "timeout"
        reason = "等待 BOSS 目标列表响应超时"
    if isinstance(error, WebSocketException):
        reason = "读取 BOSS 列表时 Chrome 调试连接中断"
    if isinstance(error, AccessError):
        code = "restricted"
        if evidence["http_status"] != 429:
            store.pause(scope, reason)
        evidence["access_restriction"] = reason
    evidence["failure_code"] = code
    return AcquisitionError(reason, code=code, evidence_id=store.save(evidence))


def collect_page(store, search, origin, parameters, interval, scope, evidence, *, resume=False, allow_continuation=False):
    url = origin + browser_page.BOSS_SEARCH_PATH + "?" + urlencode({
        "query": parameters["query"], "city": parameters["city"],
    })
    capture_options = {"resume": True, "allow_continuation": allow_continuation} if resume else {}
    reservation = nullcontext()
    if not resume or allow_continuation:
        # 恢复期间的新滚动由搜索页从新观测到的首屏起重新计时。
        reservation = store.reserve(scope, 0 if resume else interval, lease_seconds=capture_limit(interval) + 15)
    with reservation as mark_started:
        search.mark_request_started = mark_started
        try:
            captured = search.capture(url, origin, parameters, interval, **capture_options)
            if isinstance(captured, dict):
                return captured
            status, body, retry_after, observed = captured
            evidence["http_status"] = status
            evidence["request"]["method"] = observed.get("method")
            if status == 429:
                store.cool_down(scope, acquire.retry_delay(retry_after, interval))
                raise AccessError("BOSS 返回 HTTP 429，已进入冷却")
            if status in {401, 403}:
                raise AccessError(f"BOSS 返回 HTTP {status}，访问已暂停")
            if status != 200:
                raise ContractError(f"BOSS 列表返回 HTTP {status}")
            page = parse_page(body, observed, parameters["query"], parameters["city"], parameters["page"])
        except (OSError, ContractError, WebSocketException) as error:
            raise record_failure(store, scope, evidence, error) from error
        evidence["response_body"] = json.dumps(page, ensure_ascii=False)
        return {**page, "evidence_id": store.save(evidence)}


def activate_window(browser, target):
    window = browser.command("Browser.getWindowForTarget", targetId=target)
    if window["bounds"]["windowState"] == "minimized":
        browser.command("Browser.setWindowBounds", windowId=window["windowId"], bounds={"windowState": "normal"})
    browser.command("Target.activateTarget", targetId=target)


def reconnect_after_confirmation(connection, connect, target, origin, parameters, blocker, store, scope):
    while True:
        print(f"{blocker}，已断开浏览器控制。请在专用 Chrome 中手动完成验证并恢复指定搜索。"
              "完成后在此终端按【回车键】恢复连接，按 Ctrl+C 取消。", file=sys.stderr, flush=True)
        try:
            input()
        except (EOFError, KeyboardInterrupt) as error:
            raise AccessError("人工恢复已取消或终端输入已关闭，已保留专用窗口") from error
        try:
            check_access(store, scope)
        except AccessError as error:
            raise ContractError(str(error)) from error
        browser = connection.enter_context(connect())
        try:
            info = browser.command("Target.getTargetInfo", targetId=target)["targetInfo"]
        except ContractError as error:
            raise ContractError("原 BOSS 搜索标签页已关闭或无法定位") from error
        try:
            require_search(info["url"], cdp.origin(origin), parameters)
        except ManualHandoff as error:
            connection.close()
            blocker = error
        else:
            return browser


def search_pages(connect, store, args, adapter, *, verification):
    with ExitStack() as connection:
        return search_connected(connection, connect, store, args, adapter, verification=verification)


def search_connected(connection, connect, store, args, adapter, *, verification):
    scope = rate_scope(adapter)
    interval = adapter.get("access", {}).get("minimum_interval", 60)
    origin = browser_page.BOSS_ORIGINS[0]
    browser = connection.enter_context(connect())
    # 后台标签页有时不派发滚动事件，且安全验证需要用户操作可见窗口。
    target = browser.command("Target.createTarget", url="about:blank", newWindow=True)["targetId"]
    pages = []
    next_page_at = None
    handed_off = False
    try:
        activate_window(browser, target)
        session = cdp.AttachedSession(browser, target)
        search = SearchPage(session)
        for number in range(1, args.pages + 1):
            if next_page_at is not None:
                sleep(max(0, next_page_at - monotonic()))
            params = {"query": args.query, "city": args.city, "page": number}
            evidence = page_evidence(origin, params, adapter["version"], verification)
            resume = False
            continuation_used = False
            try:
                while True:
                    browser.deadline = monotonic() + 25
                    session.command("Network.enable")
                    try:
                        page = collect_page(store, search, origin, params, interval, scope, evidence,
                                            resume=resume, allow_continuation=resume and number == 2 and not continuation_used)
                    except ManualHandoff as blocker:
                        handed_off = True
                        continuation_used = continuation_used or (resume and search.scroll_sent)
                        connection.close()
                        try:
                            browser = reconnect_after_confirmation(connection, connect, target, origin, params,
                                                                   blocker, store, scope)
                        except (OSError, ContractError, WebSocketException) as error:
                            raise record_failure(store, scope, evidence, error) from error
                        if number == 2 and not continuation_used:
                            activate_window(browser, target)
                        session = cdp.AttachedSession(browser, target)
                        search = SearchPage(session)
                        resume = True
                    else:
                        break
            except ContractError as error:
                if not pages:
                    raise
                failure = {"reason": str(error), "code": getattr(error, "code", "access_unavailable"),
                           "evidence_id": getattr(error, "evidence_id", None)}
                return summarize(pages, failure=failure)
            if page.get("source") == "browser_page":
                failure = None
                if args.pages > 1:
                    failure = {"code": "page_response_unavailable", "reason": "只有首屏页面快照，无法核验后续页码"}
                return {**page, "status": "partial" if failure else "ok", "page_count": 1,
                        "cached": False, "pages": [], "failure": failure}
            pages.append(page)
            if not page["has_more"]:
                break
            if number < args.pages:
                next_page_at = monotonic() + interval
                session.command("Network.disable")
                browser.events.clear()
        return summarize(pages)
    finally:
        if not handed_off:
            with suppress(ContractError, OSError, WebSocketException):
                browser.deadline = monotonic() + 3
                browser.command("Target.closeTarget", targetId=target)


def run(args, store, adapter, *, verification=False):
    if not args.query.strip() or not args.city.isascii() or not args.city.isdecimal() or args.pages < 1:
        raise ContractError("请提供关键词、城市编码和大于零的页数")
    if args.cdp_endpoint is not None:
        raise ContractError("page search 使用已登记的 BOSS 专用 Chrome")
    if not verification:
        capability = adapter.get("browser_search", {})
        if capability.get("status") != "verified":
            raise ContractError("BOSS 浏览器搜索仍在验证或暂停")
        if args.pages > capability["verified_pages"]:
            raise ContractError(f"BOSS 浏览器搜索当前只验收了 {capability['verified_pages']} 页")
    if verification and args.pages > 2:
        raise ContractError("本次恢复复测最多两页")
    locks = SessionRegistry(store.root / "browser-search-locks")
    with locks.lock("boss", "search"):
        return read_or_search(args, store, adapter, verification)


def read_or_search(args, store, adapter, verification):
    if not args.refresh:
        cached = recent_pages(store, args.query, args.city, args.pages)
        if cached:
            if len(cached) < args.pages and cached[-1]["has_more"]:
                reason = "近期证据页数不足，需明确使用 --refresh 才能从第一页重新搜索"
                return summarize(cached, cached=True, failure={"reason": reason, "code": "cache_incomplete"})
            return summarize(cached, cached=True)
    check_access(store, rate_scope(adapter))
    with browser_page.managed_session(args.session_root, args.account, args.devtools_port_file) as resolve:
        return search_pages(lambda: browser_page.connect_endpoint(resolve()), store, args, adapter,
                            verification=verification)


def check_access(store, scope):
    runtime = store.access_status(scope)
    if runtime.get("paused_reason"):
        raise AccessError(f"平台已暂停：{runtime['paused_reason']}")
    if runtime.get("cooldown_until"):
        raise AccessError("平台仍在限流冷却期")
    if runtime.get("in_progress"):
        raise AccessError("平台已有采集请求运行")
