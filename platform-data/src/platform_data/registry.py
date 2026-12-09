import json
import re
from importlib.resources import files
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit

from .cdp import origin
from .contracts import Capability, ContractError, rate_scope


def validate_auth(config):
    if not isinstance(config, dict):
        raise ContractError("适配器认证规则需要 JSON 对象")
    origins = config.get("origins", [])
    if not isinstance(origins, list):
        raise ContractError("认证来源需要数组")
    for url in origins:
        if not isinstance(url, str):
            raise ContractError("认证来源需要 HTTPS 地址")
        address = urlsplit(url)
        if (address.scheme != "https" or not address.hostname or address.username is not None
                or address.path not in {"", "/"} or address.query or address.fragment):
            raise ContractError("认证来源需要无凭证的 HTTPS 源")
        origin(url)
    trusted = {origin(url) for url in origins}
    for field in ("login_url", "verify_url"):
        url = config.get(field)
        if url is not None and (
            not isinstance(url, str) or urlsplit(url).username is not None or origin(url) not in trusted
        ):
            raise ContractError(f"{field} 必须属于声明的认证来源")
    signals = config.get("signals", {})
    if not isinstance(signals, dict) or signals.keys() - {"logged_in", "logged_out", "challenge"}:
        raise ContractError("未知的登录判据")
    for rules in signals.values():
        if not isinstance(rules, list):
            raise ContractError("登录判据需要数组")
        for rule in rules:
            if not isinstance(rule, dict) or not rule or rule.keys() - {"paths", "selectors"}:
                raise ContractError("登录判据需声明页面路径或定位器")
            for key, values in rule.items():
                if (not isinstance(values, list) or not values
                        or any(not isinstance(value, str) or not value.strip()
                               or (key == "paths" and not value.startswith("/")) for value in values)):
                    raise ContractError("登录判据包含无效路径或定位器")


def load_adapter(source):
    adapter = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(adapter, dict):
        raise ContractError("适配器必须是 JSON 对象")
    if not isinstance(adapter.get("id"), str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", adapter["id"]):
        raise ContractError("适配器缺少有效的平台标识")
    if not isinstance(adapter.get("version"), str) or not adapter["version"]:
        raise ContractError("适配器缺少版本")
    validate_auth(adapter.get("auth", {}))
    access = adapter.get("access", {})
    if not isinstance(access, dict):
        raise ContractError("适配器访问策略需要 JSON 对象")
    interval = access.get("minimum_interval", 60)
    group = rate_scope(adapter)
    if type(interval) not in {int, float} or interval < 0 or not isfinite(interval):
        raise ContractError("最小请求间隔需为有限非负数")
    if not isinstance(group, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", group):
        raise ContractError("限频组标识无效")
    if "browser_search" in adapter:
        search = adapter["browser_search"]
        if (not isinstance(search, dict) or search.get("status") not in list(Capability)
                or (search["status"] == Capability.VERIFIED and (
                    type(search.get("verified_pages")) is not int or search["verified_pages"] < 1
                    or not isinstance(search.get("evidence_id"), str) or not search["evidence_id"]
                ))):
            raise ContractError("浏览器搜索能力缺少验证状态、页数或证据")
    for section in ("catalogs", "operations"):
        entries = adapter.get(section)
        if not isinstance(entries, dict):
            raise ContractError(f"适配器缺少 {section} 对象")
        for name, entry in entries.items():
            if not isinstance(entry, dict) or entry.get("status") not in list(Capability):
                raise ContractError(f"{section}/{name} 的验证状态无效")
            if entry.get("auth", "none") not in ("none", "optional", "required"):
                raise ContractError(f"{section}/{name} 的认证模式无效")
            if "allow_anonymous" in entry and type(entry["allow_anonymous"]) is not bool:
                raise ContractError(f"{section}/{name} 的匿名策略需要布尔值")
            parameters = entry.get("parameters", {})
            if not isinstance(parameters, dict):
                raise ContractError(f"{section}/{name} 的参数定义无效")
            for parameter, definition in parameters.items():
                if (not isinstance(definition, dict) or definition.get("status") not in list(Capability)
                        or definition.get("type") not in ("string", "integer", "boolean")):
                    raise ContractError(f"{section}/{name}/{parameter} 的参数定义无效")
                if "catalog" in definition and definition["catalog"] not in adapter.get("catalogs", {}):
                    raise ContractError(f"{section}/{name}/{parameter} 引用了未知目录")
    return adapter


def platforms(extra=()):
    directory = files("platform_data").joinpath("adapters")
    bundled = [entry for entry in directory.iterdir() if entry.name.endswith(".json")]
    registered = {}
    group_intervals = {}
    for entry in [*bundled, *map(Path, extra)]:
        adapter = load_adapter(entry)
        identifier = adapter["id"]
        if identifier in registered:
            raise ContractError(f"平台适配器标识重复：{identifier}")
        group = rate_scope(adapter)
        interval = adapter.get("access", {}).get("minimum_interval", 60)
        if group_intervals.setdefault(group, interval) != interval:
            raise ContractError(f"同一限频组需要相同的请求间隔：{group}")
        registered[identifier] = adapter
    return registered


def select(entries, identifier, kind):
    try:
        return entries[identifier]
    except KeyError:
        raise ContractError(f"未知{kind}：{identifier}") from None
