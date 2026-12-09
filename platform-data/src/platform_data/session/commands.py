from pathlib import Path
from urllib.parse import urlsplit

from ..contracts import ContractError, rate_scope
from . import browser, windows
from .registry import SessionRegistry
from .state import AuthState, BrowserState, access_state
from .verify import verify


def register(groups):
    session = groups.add_parser("session")
    session.add_argument("--session-root", type=Path)
    commands = session.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    for action in ("open", "status", "show", "hide", "close", "login", "verify"):
        command = commands.add_parser(action)
        command.add_argument("platform")
        command.add_argument("--account", default="default")


def status(registry, platform, account, adapter, runtime):
    record = registry.read(platform, account)
    running = browser.owns_process(record)
    endpoint = running and browser.owned_endpoint(registry.profile(platform, account), record["pid"])
    state = BrowserState.RUNNING if endpoint else BrowserState.STARTING if running else BrowserState.STOPPED
    operations = adapter.get("operations", {})
    auth = record.get("auth", AuthState.UNKNOWN) if endpoint else AuthState.UNKNOWN
    return {"platform": platform, "account": account, "browser": state, "auth": auth,
            "operation_access": {
                name: access_state({**operation, "paused": bool(
                    adapter.get("access", {}).get("paused") or operation.get("paused"))}, runtime)
                for name, operation in operations.items()
            }}


def execute(args, adapters, access_status):
    registry = SessionRegistry(args.session_root)
    if args.command == "list":
        return [status(registry, platform, record.parent.name, adapter, access_status(rate_scope(adapter)))
                for platform, adapter in sorted(adapters.items())
                for record in sorted((registry.root / platform).glob("*/session.json"))]
    adapter = adapters.get(args.platform)
    if adapter is None:
        raise ContractError("未登记的会话平台")
    platform, account = args.platform, args.account
    window = {}
    if args.command == "open":
        browser.launch(registry, platform, account, adapter.get("auth", {}).get("verify_url", "about:blank"))
    elif args.command == "login":
        auth = adapter.get("auth", {})
        url = auth.get("login_url", "")
        address = urlsplit(url)
        if address.scheme != "https" or not address.hostname or address.username is not None:
            raise ContractError("适配器未声明有效的 HTTPS 登录入口")
        window = browser.open_login(registry, platform, account, url, trusted_origins=auth.get("origins", ()))
    elif args.command == "close":
        browser.close(registry, platform, account)
    elif args.command == "verify":
        verify(registry, platform, account, adapter.get("auth", {}))
    elif args.command in {"show", "hide"}:
        with registry.lock(platform, account):
            record = registry.read(platform, account)
            if not browser.owns_process(record):
                raise ContractError("专用 Chrome 尚未启动")
            window = windows.set_window_state(record["pid"], record["birth"], args.command == "show")
    return {**status(registry, platform, account, adapter, access_status(rate_scope(adapter))), **window}
