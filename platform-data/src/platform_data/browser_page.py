import json
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from .cdp import AttachedSession, Session
from .contracts import ContractError
from .redaction import endpoint_for_storage
from .session import browser as managed_chrome
from .session.registry import SessionRegistry


BOSS_ORIGINS = ("https://www.zhipin.com", "https://zhipin.com")
BOSS_SEARCH_PATH = "/web/geek/jobs"
BOSS_BLOCKED_PATHS = {"/web/common/security/verify", "/web/passport/zp/security.html"}


def register(groups):
    page = groups.add_parser("page", help="只读已打开的浏览器页面")
    actions = page.add_subparsers(dest="command", required=True)
    read = actions.add_parser("read", help="读取 BOSS 网页已加载的职位")
    read.add_argument("platform", choices=("boss",))
    read.add_argument("--query", help="只选择网址中关键词相符的标签页")
    read.add_argument("--city", help="只选择网址中城市编码相符的标签页")
    register_managed_options(read)
    return actions


def register_managed_options(parser):
    parser.add_argument("--account", default="default", help="专用 Chrome 的账号标识")
    parser.add_argument("--session-root", type=Path, help="专用 Chrome 的会话登记目录")
    parser.add_argument("--devtools-port-file", type=Path, help="核对该受管 Profile 的端点文件路径")


def security_page(address):
    url = urlsplit(address)
    if f"{url.scheme}://{url.netloc}" not in BOSS_ORIGINS:
        return False
    path = url.path.rstrip("/").lower()
    return (path in BOSS_BLOCKED_PATHS or path.endswith("/security.html")
            or "_security_check" in path or "_security_check" in parse_qs(url.query, keep_blank_values=True))


def choose_page(targets, query=None, city=None):
    candidates = []
    blocked = False
    for target in targets:
        if target.get("type") != "page":
            continue
        url = urlsplit(target["url"])
        if f"{url.scheme}://{url.netloc}" not in BOSS_ORIGINS:
            continue
        if security_page(target["url"]):
            blocked = True
            continue
        if url.path.rstrip("/") != BOSS_SEARCH_PATH:
            continue
        params = parse_qs(url.query, keep_blank_values=True)
        if (query is None or params.get("query") == [query]) and (city is None or params.get("city") == [city]):
            candidates.append((target, params))
    if not candidates:
        if blocked:
            raise ContractError("BOSS 浏览器标签页停在安全验证，请在官方页面处理")
        raise ContractError("没有找到匹配的 BOSS 职位搜索页，请先在 Chrome 打开结果")
    if len(candidates) != 1:
        raise ContractError("多个 BOSS 搜索标签页匹配，请指定 --query 和 --city 或仅保留一个匹配页")
    return candidates[0]


def read_jobs(session, query, city):
    target, params = choose_page(session.command("Target.getTargets")["targetInfos"], query, city)
    page = AttachedSession(session, target["targetId"])
    scope = {name: params.get(name, [None])[0] for name in ("query", "city")}
    data = snapshot(page.command, target["url"], scope)
    if data is None:
        raise ContractError("当前 BOSS 页面未加载可识别的职位结果，请核对页面状态")
    return data


def snapshot(command, url, scope):
    script = files("platform_data").joinpath("browser_pages", "boss_jobs.js").read_text(encoding="utf-8")
    arguments = ",".join(json.dumps(value) for value in (url, BOSS_ORIGINS))
    result = command("Runtime.evaluate", expression=f"({script})({arguments})", returnByValue=True)
    data = result.get("result", {}).get("value")
    if not isinstance(data, dict) or data.get("error"):
        return None
    jobs = data["jobs"]
    return {"source": "browser_page", "platform": "boss", "url": endpoint_for_storage(url),
            "query": scope["query"], "city": scope["city"],
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "count": len(jobs), "jobs": jobs, "selected_detail": data["selected_detail"]}


@contextmanager
def managed_session(session_root, account, port_file=None):
    registry = SessionRegistry(session_root)
    with registry.lock("boss", account):
        profile = registry.profile("boss", account)
        if port_file is not None and port_file.resolve() != profile / "DevToolsActivePort":
            raise ContractError("端点文件必须属于所选 BOSS 专用 Chrome 的受管 Profile")
        record = registry.read("boss", account)
        if not managed_chrome.owns_process(record):
            raise ContractError("BOSS 专用 Chrome 尚未启动，请先运行 platform-data session login boss")
        def resolve():
            return managed_chrome.await_endpoint(profile, record, 2)[1]

        yield resolve


@contextmanager
def managed_endpoint(session_root, account, port_file=None):
    with managed_session(session_root, account, port_file) as resolve:
        yield resolve()


@contextmanager
def connect_endpoint(endpoint):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    try:
        with connect(endpoint[1], proxy=None, open_timeout=5, close_timeout=1, ping_interval=None) as socket:
            yield Session(socket, monotonic() + 10)
    except TimeoutError as error:
        raise ContractError("等待专用 Chrome 调试连接或页面响应超时") from error
    except (OSError, WebSocketException) as error:
        raise ContractError("专用 Chrome 调试连接中断") from error


@contextmanager
def connect_browser(args):
    with (managed_endpoint(args.session_root, args.account, args.devtools_port_file) as endpoint,
          connect_endpoint(endpoint) as browser):
        yield browser


def execute(args):
    if args.cdp_endpoint is not None:
        raise ContractError("page read 使用已登记的 BOSS 专用 Chrome")
    with connect_browser(args) as browser:
        return read_jobs(browser, args.query, args.city)
