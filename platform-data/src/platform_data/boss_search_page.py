import json
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from . import browser_page, cdp
from .contracts import ContractError


RESULT_PATH = "/wapi/zpgeek/search/joblist.json"
RESPONSE_TIMEOUT = 25
PROBE_INTERVAL = 0.5
DOM_GRACE = 2
BLOCKED_DOM = "iframe[src*='/web/common/security/verify'], iframe[src*='/web/passport/zp/security.html']"
JOB_CARDS = ".job-list-container li.job-card-box"


class SearchPage:
    def __init__(self, session):
        self.session = session
        self.scroll_sent = False
        self.mark_request_started = None

    def capture(self, url, origin, parameters, interval, *, resume=False, allow_continuation=False):
        self.parameters = parameters
        self.interval = interval
        self.origin = cdp.origin(origin)
        self.resume = resume
        self.allow_continuation = allow_continuation
        self.scroll_sent = False
        self.requests = set()
        self.ready_since = None
        self.scroll_pending = parameters["page"] > 1 and not resume
        self.scroll_after = None
        self.document_url = url
        self.visited = self.scroll_pending or resume
        self.next_probe = monotonic()
        self.hard_deadline = self.next_probe + capture_limit(interval)
        self.set_deadline(self.next_probe + RESPONSE_TIMEOUT)
        try:
            self.session.command("Page.enable")
            frame = self.session.command("Page.getFrameTree")["frameTree"]["frame"]
            self.frame = frame["id"]
            if self.visited:
                self.document_url = frame["url"]
                require_search(self.document_url, self.origin, self.parameters)
            else:
                result = self.session.command("Page.navigate", url=url)
                if result.get("isDownload"):
                    raise ContractError("BOSS 搜索入口返回文件下载")
            return cdp.capture(
                self.session, {"url": origin + RESULT_PATH, "method": None}, {},
                include_retry_after=True, include_request=True, stop_on_access_status=True,
                form_fields=("query", "city", "page"), events=self.events(), accept_response=self.accept_response,
            )
        except _RenderedJobs as result:
            return result.snapshot
        except KeyboardInterrupt as error:
            raise ContractError("已取消 BOSS 搜索") from error

    def set_deadline(self, deadline):
        self.deadline = self.session.browser.deadline = min(self.hard_deadline, deadline)

    def matches_search(self, address):
        return matches_search(address, self.origin, self.parameters)

    def probe(self):
        result = self.session.command(
            "Runtime.evaluate", returnByValue=True,
            expression=f"""(() => {{
                const url = location.href;
                if (!{json.dumps(browser_page.BOSS_ORIGINS)}.includes(location.origin)) return {{url}};
                return {{url,
                    blocked: Boolean(document.querySelector({json.dumps(BLOCKED_DOM)})),
                    cards: Boolean(document.querySelector({json.dumps(JOB_CARDS)}))
                }};
            }})()""",
        )
        page = result.get("result", {}).get("value")
        if not page or page["url"] == "about:blank" and not self.visited:
            return None
        require_search(page["url"], self.origin, self.parameters)
        if page.get("blocked"):
            raise ManualHandoff("检测到 BOSS 安全验证")
        if not self.matches_search(self.document_url):
            return None
        return page

    def accept_response(self, status, observed):
        fields = request_fields(observed)
        if any(fields[key] != self.parameters[key] for key in ("query", "city") if key in fields):
            return False
        if self.probe() is None:
            return False
        page = str(fields.get("page", 1))
        if (self.resume and self.allow_continuation and not self.scroll_sent and self.parameters["page"] == 2
                and status == 200 and page == "1"):
            # 手工恢复首屏后重新确认了分页起点。等待完整间隔再消费这一轮续页机会。
            self.schedule_scroll()
        return page == str(self.parameters["page"])

    def schedule_scroll(self):
        self.scroll_after = monotonic() + self.interval
        self.set_deadline(max(self.deadline, self.scroll_after + RESPONSE_TIMEOUT))

    def observe_dom(self):
        page = self.probe()
        if page is None:
            self.ready_since = None
            return
        continue_scroll = self.scroll_after is not None and monotonic() >= self.scroll_after
        if page["cards"] and (continue_scroll or self.scroll_pending):
            if self.scroll(page["url"]):
                self.scroll_sent = True
                if self.mark_request_started is not None:
                    self.mark_request_started()
                self.scroll_pending = False
                self.scroll_after = None
                self.set_deadline(monotonic() + RESPONSE_TIMEOUT)
        if self.resume and self.parameters["page"] == 1:
            if self.ready_since is None:
                self.ready_since = monotonic()
            elif monotonic() - self.ready_since >= DOM_GRACE:
                snapshot = browser_page.snapshot(self.session.command, page["url"], self.parameters)
                if snapshot is not None:
                    raise _RenderedJobs(snapshot)

    def scroll(self, url):
        # URL 与 DOM 在滚动命令内再次校验，防止探测和执行之间发生跳转。
        outcome = self.session.command(
            "Runtime.evaluate", returnByValue=True,
            expression=f"""(() => {{
                if (location.href !== {json.dumps(url)} || document.querySelector({json.dumps(BLOCKED_DOM)})) return false;
                const last = Array.from(document.querySelectorAll({json.dumps(JOB_CARDS)})).pop();
                if (!last) return false;
                last.scrollIntoView({{block: 'end', behavior: 'instant'}});
                return true;
            }})()""",
        )
        return outcome.get("result", {}).get("value") is True

    def events(self):
        while True:
            now = monotonic()
            if now >= self.deadline:
                raise TimeoutError
            try:
                event = self.session.event(until=min(self.next_probe, self.deadline))
            except TimeoutError:
                if monotonic() < self.deadline:
                    self.observe_dom()
                    self.next_probe = monotonic() + PROBE_INTERVAL
                continue
            if self.observe_event(event):
                yield event

    def observe_event(self, event):
        method = event.get("method")
        details = event.get("params", {})
        frame = details.get("frame", {})
        main_frame = details.get("frameId") == self.frame
        document = details.get("type") == "Document"
        address = None
        if method == "Page.frameNavigated" and frame.get("id") == self.frame:
            address = frame["url"]
            self.ready_since = None
            self.requests.clear()
        elif method == "Page.navigatedWithinDocument" and main_frame:
            address = details["url"]
        elif method == "Network.requestWillBeSent" and document and main_frame:
            address = details["request"]["url"]
        if address is not None:
            self.document_url = address
            if self.visited or address != "about:blank":
                require_search(address, self.origin, self.parameters)
                self.visited = True
        if document and method == "Network.responseReceived":
            return main_frame
        if (method == "Network.responseReceived" and main_frame
                and details["response"]["status"] in {401, 403, 429}):
            return True
        identifier = details.get("requestId")
        if method == "Network.requestWillBeSent":
            self.requests.discard(identifier)
            request = details["request"]
            if (main_frame and not document and self.matches_search(self.document_url)
                    and self.matches_search(details.get("documentURL", ""))
                    and cdp.origin(request["url"]) == self.origin and urlsplit(request["url"]).path == RESULT_PATH):
                self.requests.add(identifier)
        return identifier in self.requests and method != "Network.loadingFailed"


def request_fields(observed):
    fields = dict(observed.get("form", {}))
    if isinstance(observed.get("body"), dict):
        fields.update({key: str(value) for key, value in observed["body"].items()})
    fields.update((pair["name"], pair["value"]) for pair in observed.get("query", ()))
    return fields


def capture_limit(interval):
    return RESPONSE_TIMEOUT * 2 + interval


def matches_search(address, origin, parameters):
    if browser_page.security_page(address) or cdp.origin(address) != origin:
        return False
    url = urlsplit(address)
    query = parse_qs(url.query, keep_blank_values=True)
    return (url.path.rstrip("/") == browser_page.BOSS_SEARCH_PATH
            and all(query.get(key) == [parameters[key]] for key in ("query", "city")))


def require_search(address, origin, parameters):
    if browser_page.security_page(address):
        raise ManualHandoff("检测到 BOSS 安全验证")
    if not matches_search(address, origin, parameters):
        raise ManualHandoff("BOSS 页面已跳出指定搜索范围")


class ManualHandoff(Exception):
    pass


class _RenderedJobs(Exception):
    def __init__(self, snapshot):
        self.snapshot = snapshot
