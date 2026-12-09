import base64
import json
import re
from collections import deque
from time import monotonic, sleep
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, build_opener

from .contracts import ChallengeRequired, ContractError
from .redaction import observed_request


class Session:
    def __init__(self, socket, deadline):
        self.socket = socket
        self.deadline = deadline
        self.sequence = 0
        self.events = deque()

    def receive(self, *, until=None):
        remaining = self.deadline - monotonic()
        if until is not None:
            remaining = min(remaining, until - monotonic())
        if remaining <= 0:
            raise TimeoutError("等待 CDP 响应超时")
        return json.loads(self.socket.recv(timeout=remaining))

    def command(self, method, *, target_session=None, **params):
        self.sequence += 1
        command = {"id": self.sequence, "method": method, "params": params}
        if target_session is not None:
            command["sessionId"] = target_session
        self.socket.send(json.dumps(command))
        while True:
            message = self.receive()
            if message.get("id") == self.sequence:
                if "error" in message:
                    raise ContractError(f"浏览器命令失败：{method}")
                return message.get("result", {})
            if "method" in message:
                self.events.append(message)

    def event(self, *, until=None):
        return self.events.popleft() if self.events else self.receive(until=until)


class AttachedSession:
    def __init__(self, browser, target):
        self.browser = browser
        self.identifier = browser.command("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]

    def command(self, method, **params):
        return self.browser.command(method, target_session=self.identifier, **params)

    def event(self, *, until=None):
        while True:
            event = self.browser.event(until=until)
            if event.get("sessionId") == self.identifier:
                return event
            if (event.get("method") == "Target.detachedFromTarget"
                    and event.get("params", {}).get("sessionId") == self.identifier):
                raise ContractError("专用 Chrome 采集页已关闭或断开")


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port


def matches(request, rule, params):
    url = urlsplit(request["url"])
    expected = urlsplit(rule["url"])
    if origin(request["url"]) != origin(rule["url"]) or url.path != expected.path:
        return False
    method = rule.get("method", "GET")
    if method is not None and request["method"] != method:
        return False
    query = parse_qs(url.query, keep_blank_values=True)
    if not all(query.get(key) == [str(params[name])]
               for name, key in rule.get("query", {}).items() if name in params):
        return False
    fields = rule.get("json", {})
    if not fields:
        return True
    try:
        body = json.loads(request.get("postData", ""))
        for name, path in fields.items():
            if name not in params:
                continue
            actual = body
            for component in path:
                actual = actual[component]
            expected_value = params[name]
            if type(actual) is not type(expected_value) or actual != expected_value:
                return False
    except (ValueError, KeyError, IndexError, TypeError):
        return False
    return True


def capture_result(status, body, retry_after, observed, include_retry_after, include_request):
    result = (status, body)
    if include_retry_after:
        result += (retry_after,)
    if include_request:
        result += (observed,)
    return result


def capture(session, rule, params, *, include_retry_after=False, include_request=False,
            challenge_pages=frozenset(), stop_on_access_status=False,
            form_fields=(), events=None, accept_response=None):
    eligible = {}
    statuses = {}
    while True:
        event = session.event() if events is None else next(events)
        details = event.get("params", {})
        identifier = details.get("requestId")
        if event.get("method") == "Network.responseReceived" and (stop_on_access_status or details.get("type") == "Document"):
            response = details["response"]
            url = response.get("url", "")
            location = origin(url), urlsplit(url).path
            document = details.get("type") == "Document"
            if document and location in challenge_pages:
                raise ChallengeRequired(response["status"], url)
            if (stop_on_access_status and response["status"] in {401, 403, 429}
                    and location[0] == origin(rule["url"])
                    and (document or location[1] == urlsplit(rule["url"]).path)):
                headers = {key.lower(): value for key, value in response.get("headers", {}).items()}
                return capture_result(response["status"], "", headers.get("retry-after"),
                                      eligible.get(identifier, {}), include_retry_after, include_request)
        match event.get("method"):
            case "Network.requestWillBeSent":
                eligible.pop(identifier, None)
                statuses.pop(identifier, None)
                request = details["request"]
                if (rule.get("json") or include_request) and request.get("hasPostData") and "postData" not in request:
                    envelope_rule = {key: value for key, value in rule.items() if key != "json"}
                    if matches(request, envelope_rule, params):
                        try:
                            post = session.command("Network.getRequestPostData", requestId=identifier)
                        except ContractError:
                            if rule.get("json"):
                                continue
                        else:
                            request = {**request, "postData": post.get("postData", "")}
                if matches(request, rule, params):
                    observed = observed_request(request["url"], request["method"], request.get("postData"))
                    if form_fields and observed.get("body_omitted") == "non_json_body":
                        form = parse_qs(request["postData"], keep_blank_values=True)
                        observed["form"] = {key: form[key][0] for key in form_fields if len(form.get(key, ())) == 1}
                    eligible[identifier] = observed
            case "Network.responseReceived" if identifier in eligible:
                response = details["response"]
                headers = {key.lower(): value for key, value in response.get("headers", {}).items()}
                statuses[identifier] = response["status"], headers.get("retry-after")
            case "Network.loadingFailed" if identifier in eligible:
                raise ContractError("目标请求加载失败")
            case "Network.loadingFinished" if identifier in statuses:
                status, retry_after = statuses[identifier]
                if accept_response is not None and not accept_response(status, eligible[identifier]):
                    continue
                body = session.command("Network.getResponseBody", requestId=identifier)
                if body.get("base64Encoded"):
                    content = base64.b64decode(body["body"]).decode("utf-8")
                else:
                    content = body["body"]
                return capture_result(status, content, retry_after, eligible[identifier],
                                      include_retry_after, include_request)


def trigger(session, action, params):
    if action["kind"] == "navigate":
        url = action["url"]
        query = urlencode({key: params[name] for name, key in action.get("query", {}).items()
                           if name in params})
        if query:
            url += ("&" if urlsplit(url).query else "?") + query
        result = session.command("Page.navigate", url=url)
        if result.get("errorText"):
            raise ContractError("页面导航失败")
        return
    if action["kind"] != "click":
        raise ContractError("未知页面动作")
    selector = json.dumps(action["selector"])
    if action.get("selector_type", "css") == "xpath":
        locate = f"document.evaluate({selector}, document, null, 9, null).singleNodeValue"
    else:
        locate = f"document.querySelector({selector})"
    expression = (
        f"(() => {{ const node = {locate};"
        " if (!node) return false; node.click(); return true; })()"
    )
    while monotonic() < session.deadline:
        result = session.command("Runtime.evaluate", returnByValue=True, expression=expression)
        if result.get("result", {}).get("value") is True:
            return
        if result.get("exceptionDetails"):
            raise ContractError("页面定位规则执行失败")
        sleep(0.05)
    raise ContractError("页面触发元素不可用")


def page_socket(contract, endpoint, timeout, target_id, exact_path):
    parsed = urlsplit(endpoint)
    if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ContractError("CDP 端点必须使用本地回环地址")
    if target_id is not None:
        if not re.fullmatch(r"[a-fA-F0-9]+", target_id):
            raise ContractError("Chrome 页面标识无效")
        return f"ws://{parsed.netloc}/devtools/page/{target_id}"
    with build_opener(ProxyHandler({})).open(endpoint.rstrip("/") + "/json/list", timeout=timeout) as response:
        targets = json.load(response)
    expected = origin(contract["page"])
    expected_path = urlsplit(contract["page"]).path or "/"
    pages = [target for target in targets if target.get("type") == "page"
             and origin(target.get("url", "")) == expected and "webSocketDebuggerUrl" in target
             and (not exact_path or (urlsplit(target["url"]).path or "/") == expected_path)]
    if len(pages) != 1:
        raise ContractError("需要且只允许一个匹配平台的已打开页面")
    socket_url = pages[0]["webSocketDebuggerUrl"]
    socket_origin = origin(socket_url)
    if socket_origin[0] != "ws" or socket_origin[1:] != origin(endpoint)[1:]:
        raise ContractError("CDP 调试地址与本地端点不一致")
    return socket_url


def request(contract, params, endpoint, timeout=20, *, include_retry_after=False, include_request=False,
            target_id=None, exact_path=False, challenge_pages=frozenset()):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    deadline = monotonic() + timeout
    socket_url = page_socket(contract, endpoint, timeout, target_id, exact_path)
    try:
        with connect(socket_url, open_timeout=max(0.1, deadline - monotonic()),
                     close_timeout=1, proxy=None) as socket:
            session = Session(socket, deadline)
            session.command("Network.enable")
            trigger(session, contract["trigger"], params)
            return capture(session, contract["response"], params, include_retry_after=include_retry_after,
                           include_request=include_request, challenge_pages=challenge_pages)
    except WebSocketException as error:
        raise ContractError("浏览器调试连接中断") from error
