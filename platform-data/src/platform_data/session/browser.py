import json
import os
import re
import subprocess
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from ..cdp import Session, origin
from ..contracts import ContractError
from . import windows


_children = {}


def browser_binary():
    candidates = [Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
                  for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
                  if (base := os.environ.get(key))]
    for path in candidates:
        if path.is_file():
            return path
    raise ContractError("未找到已安装的 Chrome")


def owns_process(record):
    if not record or type(record.get("pid")) is not int or type(record.get("birth")) is not int:
        return False
    return windows.process_birth(record["pid"]) == record["birth"]


def owned_endpoint(profile, pid=None):
    port_file = profile / "DevToolsActivePort"
    if port_file.resolve() != port_file:
        raise ContractError("浏览器调试端点文件不能重定向")
    try:
        port, socket_path = port_file.read_text(encoding="ascii").splitlines()[:2]
        if not (port.isdecimal() and 1 <= int(port) <= 65535
                and re.fullmatch(r"/devtools/browser/[a-f0-9-]+", socket_path)):
            return None
        if pid is not None and not windows.owns_loopback_listener(pid, int(port)):
            return None
        address = f"127.0.0.1:{port}"
        with build_opener(ProxyHandler({})).open(f"http://{address}/json/version", timeout=0.5) as response:
            version = json.load(response)
        expected_socket = f"ws://{address}{socket_path}"
        if version.get("webSocketDebuggerUrl") == expected_socket:
            return f"http://{address}", expected_socket
    except (OSError, ValueError):
        return None
    return None


def launch(registry, platform, account, url, timeout=12):
    with registry.lock(platform, account):
        record, endpoint, _ = _start_or_reuse(registry, platform, account, url, timeout)
        return record, endpoint


def _start_or_reuse(registry, platform, account, url, timeout, *, foreground=False):
    if os.name != "nt":
        raise ContractError("专用 Chrome 后台启动当前支持 Windows")
    profile = registry.profile(platform, account)
    record = registry.read(platform, account)
    if owns_process(record):
        record, endpoint = await_endpoint(profile, record, timeout)
        return record, endpoint, False
    if owned_endpoint(profile):
        raise ContractError("Profile 已有未登记的调试实例")
    profile.mkdir(parents=True, exist_ok=True)
    arguments = [str(browser_binary()), f"--user-data-dir={profile}", "--remote-debugging-port=0",
                 "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check"]
    if not foreground:
        arguments.append("--start-minimized")
    child = subprocess.Popen([*arguments, url], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             startupinfo=None if foreground else windows.startup_info(),
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    for pid, process in list(_children.items()):
        if process.poll() is not None:
            del _children[pid]
    _children[child.pid] = child
    birth = windows.process_birth(child.pid)
    if birth is None:
        raise ContractError("专用 Chrome 启动后未取得进程身份")
    record = {"pid": child.pid, "birth": birth,
              "last_auth": (record or {}).get("last_auth", "UNKNOWN")}
    if record["last_auth"] == "EXPIRED":
        record["auth"] = "EXPIRED"
    registry.write(platform, account, record)
    record, endpoint = await_endpoint(profile, record, timeout)
    return record, endpoint, True


def await_endpoint(profile, record, timeout):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if not owns_process(record):
            raise ContractError("已登记 Chrome 提前退出")
        endpoint = owned_endpoint(profile, record["pid"])
        if endpoint:
            return record, endpoint
        sleep(0.1)
    raise ContractError("等待专用 Chrome 的本地调试端点超时")


def close(registry, platform, account):
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect

    with registry.lock(platform, account):
        record = registry.read(platform, account)
        if not owns_process(record):
            return False
        endpoint = owned_endpoint(registry.profile(platform, account), record["pid"])
        if endpoint is None:
            raise ContractError("无法确认 Chrome 调试端点，已保留其进程")
        try:
            with connect(endpoint[1], proxy=None, open_timeout=2, close_timeout=1) as socket:
                if not owns_process(record):
                    return False
                Session(socket, monotonic() + 3).command("Browser.close")
        except ConnectionClosed:
            pass
        deadline = monotonic() + 8
        while owns_process(record) and monotonic() < deadline:
            sleep(0.1)
        if owns_process(record):
            raise ContractError("Chrome 尚未退出")
        child = _children.pop(record["pid"], None)
        if child is not None:
            child.wait(timeout=1)
        return True


def _login_target(session, url, previous, started, trusted_origins):
    sources = {origin(address) for address in (url, *trusted_origins)}
    path = urlsplit(url).path
    while True:
        pages = [page for page in session.command("Target.getTargets")["targetInfos"] if page["type"] == "page"]
        for page in pages:
            if page["targetId"] == previous and (
                page["url"] in {"", "about:blank"} or origin(page["url"]) in sources
            ):
                return previous
        matching = [page for page in pages if origin(page["url"]) in sources]
        for page in matching:
            if urlsplit(page["url"]).path == path:
                return page["targetId"]
        if not started:
            return session.command("Target.createTarget", url=url, background=True)["targetId"]
        if len(pages) == 1 and (matching or pages[0]["url"] in {"", "about:blank"}):
            return pages[0]["targetId"]
        if monotonic() >= session.deadline:
            raise ContractError("无法定位新打开的登录标签页")
        sleep(0.05)


def _show_target(session, target, pid):
    window = session.command("Browser.getWindowForTarget", targetId=target)
    if window["bounds"]["windowState"] == "minimized":
        session.command("Browser.setWindowBounds", windowId=window["windowId"], bounds={"windowState": "normal"})
    session.command("Target.activateTarget", targetId=target)
    bounds = session.command("Browser.getWindowBounds", windowId=window["windowId"])["bounds"]
    if bounds["windowState"] == "minimized":
        raise ContractError("Chrome 登录窗口仍处于最小化状态")
    return {"minimized": False, "foreground": windows.is_foreground(pid)}


def open_login(registry, platform, account, url, *, trusted_origins=()):
    from websockets.sync.client import connect

    with registry.lock(platform, account):
        record, endpoint, started = _start_or_reuse(registry, platform, account, url, 12, foreground=True)
        with connect(endpoint[1], proxy=None, open_timeout=2, close_timeout=1) as socket:
            session = Session(socket, monotonic() + 5)
            target = _login_target(session, url, record.get("login_target"), started, trusted_origins)
            registry.write(platform, account, {**record, "auth": "WAITING_FOR_USER", "login_target": target})
            return _show_target(session, target, record["pid"])
