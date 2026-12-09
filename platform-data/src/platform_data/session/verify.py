import json
import re
from time import monotonic
from urllib.request import ProxyHandler, build_opener

from ..cdp import Session, origin
from ..contracts import ContractError
from . import browser
from .state import AuthState, PageSignals, detect_auth


def trusted_page_socket(endpoint, record, trusted):
    base, _ = endpoint
    with build_opener(ProxyHandler({})).open(base + "/json/list", timeout=2) as response:
        targets = json.load(response)
    candidates = [target for target in targets if target.get("type") == "page"
                  and origin(target.get("url", "")) in trusted]
    login_target = record.get("login_target")
    pages = [target for target in candidates if target["id"] == login_target] if login_target else candidates
    if len(pages) != 1:
        return None
    target_id = pages[0]["id"]
    if not re.fullmatch(r"[a-fA-F0-9]+", target_id):
        raise ContractError("Chrome 页面标识无效")
    return base.replace("http://", "ws://", 1) + "/devtools/page/" + target_id


def inspect_page(endpoint, record, config):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    rules = config.get("signals", {})
    trusted = {origin(url) for url in config.get("origins", ())}
    if not rules or not trusted:
        return AuthState.UNKNOWN
    address = trusted_page_socket(endpoint, record, trusted)
    if address is None:
        return AuthState.UNKNOWN
    selectors = sorted({selector for group in rules.values() for signal in group
                        for selector in signal.get("selectors", ())})
    expression = (
        "({url:location.href, selectors:" + json.dumps(selectors)
        + ".filter(selector => document.querySelector(selector) !== null)})"
    )
    try:
        with connect(address, proxy=None, open_timeout=2, close_timeout=1) as socket:
            result = Session(socket, monotonic() + 3).command(
                "Runtime.evaluate", expression=expression, returnByValue=True)
    except WebSocketException as error:
        raise ContractError("会话验证时浏览器连接中断") from error
    page = result.get("result", {}).get("value")
    if not page or origin(page["url"]) not in trusted:
        return AuthState.UNKNOWN
    return detect_auth(rules, PageSignals(page["url"], frozenset(page["selectors"])),
                       record.get("last_auth", AuthState.UNKNOWN))


def verify(registry, platform, account, config):
    with registry.lock(platform, account):
        record = registry.read(platform, account)
        if not browser.owns_process(record):
            return AuthState.UNKNOWN
        if record.get("auth") == AuthState.EXPIRED:
            return AuthState.EXPIRED
        _, endpoint = browser.await_endpoint(registry.profile(platform, account), record, 2)
        state = AuthState.UNKNOWN
        try:
            state = inspect_page(endpoint, record, config)
        finally:
            last = record.get("last_auth", AuthState.UNKNOWN) if state == AuthState.UNKNOWN else state
            registry.write(platform, account, {**record, "auth": state, "last_auth": last})
        return state
