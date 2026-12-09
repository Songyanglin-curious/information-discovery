import re
from contextlib import contextmanager
from time import monotonic, sleep

from .. import cdp, http
from ..contracts import AuthRequired, ChallengeRequired, ContractError, SessionUnavailable
from . import browser
from .state import AuthState
from .verify import inspect_page, trusted_page_socket


@contextmanager
def authenticated_browser(registry, adapter, account, *, required):
    platform = adapter["id"]
    config = adapter.get("auth", {})
    last = registry.read(platform, account)
    reopen = (required and config.get("verify_url") and not browser.owns_process(last)
              and (last or {}).get("last_auth") == AuthState.READY
              and registry.profile(platform, account).is_dir())
    if reopen:
        browser.launch(registry, platform, account, config["verify_url"])
    with registry.lock(platform, account):
        record = registry.read(platform, account)
        if not browser.owns_process(record):
            error = AuthRequired if reopen else SessionUnavailable
            raise error("请在受管 Chrome 中登录后重试")
        _, endpoint = browser.await_endpoint(registry.profile(platform, account), record, 2)
        if required:
            if record.get("auth") == AuthState.EXPIRED:
                raise AuthRequired("服务器已拒绝当前登录，请重新打开官方登录入口")
            state = inspect_page(endpoint, record, config)
            deadline = monotonic() + 2
            while reopen and state == AuthState.UNKNOWN and monotonic() < deadline:
                sleep(0.1)
                state = inspect_page(endpoint, record, config)
            last = record.get("last_auth", AuthState.UNKNOWN) if state == AuthState.UNKNOWN else state
            record = {**record, "auth": state, "last_auth": last}
            registry.write(platform, account, record)
            if state != AuthState.READY:
                raise AuthRequired(f"受管会话需要确认登录，当前状态为 {state}")
        yield endpoint, record


def request_cdp(registry, adapter, account, contract, params, *, required):
    config = adapter.get("auth", {})
    origins = {cdp.origin(url) for url in config.get("origins", ())}
    challenge_pages = {(source, path) for source in origins
                       for signal in config.get("signals", {}).get("challenge", ())
                       if not signal.get("selectors") for path in signal.get("paths", ())}
    urls = [contract["page"], contract["response"]["url"]]
    if contract["trigger"]["kind"] == "navigate":
        urls.append(contract["trigger"]["url"])
    if any(cdp.origin(url) not in origins for url in urls):
        raise ContractError("受管 CDP 请求与适配器声明的来源不一致")
    with authenticated_browser(registry, adapter, account, required=required) as (endpoint, record):
        try:
            if contract["trigger"]["kind"] == "navigate":
                with background_page(endpoint[1]) as target:
                    response = cdp.request(contract, params, endpoint[0], target_id=target,
                                           include_retry_after=True, include_request=True,
                                           challenge_pages=challenge_pages)
            else:
                response = cdp.request(contract, params, endpoint[0], exact_path=True,
                                       include_retry_after=True, include_request=True,
                                       challenge_pages=challenge_pages)
        except ChallengeRequired:
            registry.write(adapter["id"], account, {**record, "auth": AuthState.CHALLENGE_REQUIRED})
            raise
        if response[0] == 401:
            mark_expired(registry, adapter, account, record)
        return response


@contextmanager
def background_page(socket_url):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    try:
        with connect(socket_url, proxy=None, open_timeout=2, close_timeout=1) as socket:
            session = cdp.Session(socket, monotonic() + 3)
            target = session.command("Target.createTarget", url="about:blank", background=True)["targetId"]
            try:
                yield target
            finally:
                if not socket.close_code:
                    session.deadline = monotonic() + 3
                    session.command("Target.closeTarget", targetId=target)
    except WebSocketException as error:
        raise ContractError("无法管理受管 Chrome 后台采集页") from error


def mark_expired(registry, adapter, account, record):
    registry.write(adapter["id"], account,
                   {**record, "auth": AuthState.EXPIRED, "last_auth": AuthState.EXPIRED})


def cookie_header(socket_url, url, names):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    try:
        with connect(socket_url, proxy=None, open_timeout=2, close_timeout=1) as socket:
            result = cdp.Session(socket, monotonic() + 3).command("Network.getCookies", urls=[url])
    except WebSocketException as error:
        raise ContractError("无法获取受管 HTTP 认证上下文") from error
    selected = {}
    for cookie in result.get("cookies", ()):
        name, value = cookie["name"], cookie["value"]
        if name not in names or cookie.get("partitionKey") or cookie.get("partitionKeyOpaque"):
            continue
        if name in selected or not re.fullmatch(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+", value):
            raise ContractError("受管 HTTP 认证上下文不明确")
        selected[name] = value
    if selected.keys() != set(names):
        raise AuthRequired("接口所需的受管 HTTP 认证上下文缺失")
    return "; ".join(f"{name}={selected[name]}" for name in names)


def request_http(registry, adapter, account, contract, params):
    outbound = http.build_request(contract, params)
    source = cdp.origin(outbound.full_url)
    origins = {cdp.origin(url) for url in adapter.get("auth", {}).get("origins", ())}
    names = contract.get("session_cookies")
    if (source[0] != "https" or source not in origins or not isinstance(names, list) or not names
            or not all(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in names)
            or len(set(names)) != len(names)):
        raise ContractError("受管 HTTP 需要受信任的 HTTPS 来源和明确的 Cookie 名称")
    with authenticated_browser(registry, adapter, account, required=True) as (endpoint, record):
        socket = trusted_page_socket(endpoint, record, {source})
        if socket is None:
            raise AuthRequired("受管 Chrome 中缺少同源认证页面")
        credential = cookie_header(socket, outbound.full_url, names)
        status, body, retry_after = http.send(outbound, cookie=credential)
        for pair in credential.split("; "):
            _, _, secret = pair.partition("=")
            if secret:
                body = body.replace(secret, "[REDACTED]")
        if status == 401:
            mark_expired(registry, adapter, account, record)
        return status, body, retry_after
