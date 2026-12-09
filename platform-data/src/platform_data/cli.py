import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import sleep, time

from . import acquire, batch, browser_page, browser_search, catalog, verification
from .contracts import AcquisitionError, AuthRequired, Capability, ContractError, rate_scope
from .registry import platforms, select
from .session import commands as session_commands
from .storage import Store


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ContractError(message)


def parser():
    cli = JsonArgumentParser(prog="platform-data")
    cli.add_argument("--state-dir", type=Path, default=Path.home() / ".platform-data")
    cli.add_argument("--cdp-endpoint")
    cli.add_argument("--adapter", action="append", type=Path, default=[])
    groups = cli.add_subparsers(dest="group", required=True)
    session_commands.register(groups)
    browser_search.register(browser_page.register(groups))
    for group in ("platform", "capability", "catalog"):
        commands = groups.add_parser(group).add_subparsers(dest="command", required=True)
        listing = commands.add_parser("list")
        show = commands.add_parser("show")
        show.add_argument("platform")
        if group != "platform":
            listing.add_argument("platform")
            show.add_argument("identifier")
        if group == "capability":
            commands.add_parser("audit").add_argument("platform")
            coverage = commands.add_parser("coverage")
            coverage.add_argument("platform")
            coverage.add_argument("identifier")
        if group == "catalog":
            for action in ("sync", "tree", "diff"):
                command = commands.add_parser(action)
                command.add_argument("platform")
                if action == "sync":
                    scope = command.add_mutually_exclusive_group(required=True)
                    scope.add_argument("identifier", nargs="?")
                    scope.add_argument("--all", action="store_true")
                else:
                    command.add_argument("identifier")
                if action == "diff":
                    command.add_argument("--before", required=True)
    fetch = groups.add_parser("fetch")
    fetch.add_argument("platform")
    fetch.add_argument("identifier")
    fetch.add_argument("--params-file", default="-")
    fetch.add_argument("--verify", action="store_true")
    fetch.add_argument("--account", default="default")
    fetch.add_argument("--session-root", type=Path)
    batches = groups.add_parser("batch").add_subparsers(dest="command", required=True)
    batches.add_parser("create").add_argument("manifest", type=Path)
    batches.add_parser("show").add_argument("identifier")
    run = batches.add_parser("run")
    run.add_argument("identifier")
    run.add_argument("--max-requests", type=int, required=True)
    run.add_argument("--wait-seconds", type=int, default=0)
    run.add_argument("--account", default="default")
    run.add_argument("--session-root", type=Path)
    resolve = batches.add_parser("resolve")
    resolve.add_argument("identifier")
    resolve.add_argument("ordinal", type=int)
    decision = resolve.add_mutually_exclusive_group(required=True)
    decision.add_argument("--retry", action="store_true")
    decision.add_argument("--skip", action="store_true")
    evidence = groups.add_parser("evidence").add_subparsers(dest="command", required=True)
    evidence_list = evidence.add_parser("list")
    evidence_list.add_argument("platform")
    evidence_list.add_argument("--operation")
    evidence_list.add_argument("--from", dest="since")
    evidence_list.add_argument("--before")
    evidence_list.add_argument("--parameters", default="{}")
    evidence.add_parser("show").add_argument("identifier")
    export = evidence.add_parser("export")
    export.add_argument("identifier")
    export.add_argument("--output", type=Path, required=True)
    diagnose = groups.add_parser("diagnose")
    diagnose.add_argument("platform")
    diagnose.add_argument("--operation")
    replay = groups.add_parser("replay")
    replay.add_argument("identifier")
    replay.add_argument("--fixture", action="store_true")
    replay.add_argument("--current-adapter", action="store_true")
    return cli


def execute(args):
    if args.group == "page":
        if args.command == "read":
            return browser_page.execute(args)
        adapter = select(platforms(args.adapter), args.platform, "平台")
        store = Store(args.state_dir)
        with closing(store.db):
            return browser_search.run(args, store, adapter)
    if args.group == "session":
        store = Store(args.state_dir)
        with closing(store.db):
            return session_commands.execute(args, platforms(args.adapter), store.access_status)
    if args.group == "replay" and args.fixture:
        evidence = json.loads(Path(args.identifier).read_text(encoding="utf-8"))
        return replay_for_command(args, evidence)
    if args.group in {"fetch", "batch", "evidence", "replay", "diagnose"} or (
        args.group == "catalog" and args.command != "list"
    ) or (
        args.group == "capability" and args.command in {"coverage", "audit"}
    ):
        store = Store(args.state_dir)
        with closing(store.db):
            return execute_with_store(args, store)
    registered = platforms(args.adapter)
    if args.group == "platform":
        if args.command == "list":
            return sorted(registered)
        return select(registered, args.platform, "平台")
    adapter = select(registered, args.platform, "平台")
    entries = adapter["operations" if args.group == "capability" else "catalogs"]
    if args.command == "list":
        return entries
    return select(entries, args.identifier, "条目")


def execute_with_store(args, store):
    if args.group == "batch":
        if args.command == "create":
            return batch.create(store, json.loads(args.manifest.read_text(encoding="utf-8")))
        if args.command == "show":
            return batch.show(store, args.identifier)
        if args.command == "resolve":
            return batch.resolve(store, args.identifier, args.ordinal, args.retry)
        return batch.run(store, args.identifier, platforms(args.adapter), args.max_requests,
                         args.cdp_endpoint, args.wait_seconds,
                         session_root=args.session_root, account=args.account)
    if args.group == "evidence":
        if args.command == "list":
            return list_evidence(args, store)
        evidence = store.show(args.identifier)
        if args.command == "export":
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(evidence, stream, ensure_ascii=False)
            return {"path": str(args.output)}
        return evidence
    if args.group == "replay":
        return replay_for_command(args, store.show(args.identifier))
    adapter = select(platforms(args.adapter), args.platform, "平台")
    if args.group == "capability":
        if args.command == "audit":
            return verification.audit(store, adapter)
        return operation_coverage(store, adapter, args.identifier)
    if args.group == "diagnose":
        operation = select(adapter["operations"], args.operation, "操作") if args.operation else None
        return {"platform": args.platform, "configured_access": adapter.get("access", {}),
                "rate_group": rate_scope(adapter),
                "runtime_access": store.access_status(rate_scope(adapter)), "operation": operation,
                "cached_catalogs": sorted(store.catalogs(args.platform)),
                **({"browser_search": adapter["browser_search"]} if "browser_search" in adapter else {})}
    if args.group == "catalog":
        return execute_catalog(args, store, adapter)
    definition = select(adapter["operations"], args.identifier, "操作")
    raw = sys.stdin.read() if args.params_file == "-" else Path(args.params_file).read_text(encoding="utf-8")
    params = json.loads(raw)
    if not isinstance(params, dict):
        raise ContractError("请求参数必须是 JSON 对象")
    return acquire.execute(store, adapter, args.identifier, definition, params,
                           cdp_endpoint=args.cdp_endpoint, verification_trial=args.verify,
                           session_root=args.session_root, account=args.account)


def execute_catalog(args, store, adapter):
    if args.command == "sync" and args.all:
        return sync_catalogs(args, store, adapter)
    definition = select(adapter["catalogs"], args.identifier, "目录")
    if args.command == "sync":
        return acquire.execute(store, adapter, args.identifier, definition, {},
                               catalog=True, cdp_endpoint=args.cdp_endpoint)
    snapshot = store.catalog_snapshot(args.platform, args.identifier)
    if args.command == "show":
        return {"definition": definition, "snapshot": snapshot}
    if snapshot is None:
        raise ContractError("目录尚未同步")
    if args.command == "tree":
        return {**snapshot, "entries": catalog.tree(snapshot["entries"])}
    previous = store.show(args.before)
    if previous["platform"] != args.platform or previous["operation"] != args.identifier:
        raise ContractError("历史证据不属于该平台目录")
    return catalog.diff(replay_evidence(previous), snapshot["entries"])


def sync_catalogs(args, store, adapter):
    access = adapter.get("access", {})
    if access.get("paused"):
        raise ContractError("平台已暂停")
    platform = adapter["id"]
    results = {}
    halted = False
    for name, definition in adapter["catalogs"].items():
        if definition["status"] != Capability.VERIFIED:
            results[name] = {"status": "skipped", "capability_status": definition["status"]}
            continue
        if halted:
            results[name] = {"status": "skipped", "reason": "本轮同步已停止"}
            continue
        runtime = store.access_status(rate_scope(adapter))
        if runtime.get("last_started") is not None and not (
            runtime.get("paused_reason") or runtime.get("in_progress")
        ):
            delay = runtime["last_started"] + access.get("minimum_interval", 60) - time()
            if delay > 0:
                sleep(delay)
        try:
            captured = acquire.execute(store, adapter, name, definition, {},
                                       catalog=True, cdp_endpoint=args.cdp_endpoint)
            results[name] = {"status": "ok", **captured}
        except ContractError as error:
            results[name] = {"status": "error", "reason": str(error)}
            if isinstance(error, AcquisitionError):
                results[name].update(code=error.code, evidence_id=error.evidence_id)
            halted = True
    return {"status": "partial" if halted else "ok", "catalogs": results}


def replay_evidence(evidence, definition=None):
    if not isinstance(evidence, dict) or evidence.get("version") != 1:
        raise ContractError("不支持的证据格式")
    if evidence.get("access_restriction"):
        raise ContractError("证据记录了平台访问限制")
    status = evidence.get("http_status")
    if type(status) is not int or not 200 <= status < 300:
        raise ContractError("证据中的接口请求未成功")
    body = evidence.get("response_body")
    path = evidence.get("response_path")
    if not isinstance(body, str) or not isinstance(path, list):
        raise ContractError("证据缺少可回放的响应")
    fields = evidence.get("response_fields")
    if definition is not None:
        path = definition.get("response_path", [])
        fields = definition.get("response_fields")
    return acquire.parse_response(body, path, fields)


def replay_for_command(args, evidence):
    if not args.current_adapter:
        return replay_evidence(evidence)
    if not isinstance(evidence, dict) or not evidence.get("platform") or not evidence.get("operation"):
        raise ContractError("证据缺少平台或操作标识")
    adapter = select(platforms(args.adapter), evidence["platform"], "平台")
    operations = {**adapter["operations"], **adapter["catalogs"]}
    definition = select(operations, evidence["operation"], "操作")
    return {"adapter_version": adapter["version"], "data": replay_evidence(evidence, definition)}


def timestamp(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ContractError("采集时间需包含时区")
    return moment.timestamp()


def list_evidence(args, store):
    since = timestamp(args.since) if args.since else None
    before = timestamp(args.before) if args.before else None
    parameters = json.loads(args.parameters)
    if not isinstance(parameters, dict):
        raise ContractError("证据筛选参数需要 JSON 对象")
    if since is not None and before is not None and since >= before:
        raise ContractError("证据时间范围为空或倒置")
    result = []
    for indexed in store.list(args.platform):
        if args.operation and indexed["operation"] != args.operation:
            continue
        evidence = store.show(indexed["id"])
        observed = evidence.get("observed_at")
        if since is not None or before is not None:
            if observed is None:
                continue
            at = timestamp(observed)
            if (since is not None and at < since) or (before is not None and at >= before):
                continue
        actual = evidence.get("request", {}).get("parameters", {})
        if any(key not in actual or type(actual[key]) is not type(value) or actual[key] != value
               for key, value in parameters.items()):
            continue
        result.append({**indexed, "observed_at": observed, "parameters": actual,
                       "status": observation_status(evidence)})
    return result


def observation_status(evidence):
    status = evidence.get("http_status")
    if evidence.get("access_restriction") or status in {401, 403, 429}:
        return "restricted"
    if evidence.get("failure_code"):
        return evidence["failure_code"]
    if type(status) is not int or not 200 <= status < 300:
        return "failed"
    try:
        data = replay_evidence(evidence)
    except ContractError:
        return "parse_failed"
    return "empty" if data == [] else "ok"


def operation_coverage(store, adapter, name):
    operation = select(adapter["operations"], name, "操作")
    platform = adapter["id"]
    catalogs = {}
    for parameter in operation.get("parameters", {}).values():
        catalog_name = parameter.get("catalog")
        if catalog_name is None or catalog_name in catalogs:
            continue
        definition = select(adapter["catalogs"], catalog_name, "目录")
        snapshot = store.catalog_snapshot(platform, catalog_name)
        catalogs[catalog_name] = {
            "status": definition["status"],
            "evidence_id": snapshot["evidence_id"] if snapshot else None,
        }
    observations = []
    for record in store.list(platform):
        if record["operation"] != name:
            continue
        evidence = store.show(record["id"])
        observations.append({
            "evidence_id": record["id"],
            "observed_at": evidence.get("observed_at"),
            "parameters": evidence.get("request", {}).get("parameters", {}),
            "status": observation_status(evidence),
        })
    return {"operation": operation, "catalogs": catalogs, "observations": observations}


def main(argv=None):
    try:
        args = parser().parse_args(argv)
        payload = execute(args)
        reports_partial = (args.group == "catalog" and args.command == "sync" and args.all
                           or args.group == "page" and args.command == "search")
        status = payload["status"] if reports_partial else "ok"
        result = {"version": 1, "status": status, "data": payload}
    except (ValueError, OSError, sqlite3.Error) as error:
        print(str(error), file=sys.stderr)
        result = {"version": 1, "status": "error", "reason": str(error)}
        if isinstance(error, AcquisitionError):
            result.update(code=error.code, evidence_id=error.evidence_id)
        elif isinstance(error, AuthRequired):
            result["code"] = error.code
        if result.get("code") == "auth_required" and args.group == "fetch":
            command = ["platform-data", "--state-dir", str(args.state_dir)]
            for adapter in args.adapter:
                command.extend(["--adapter", str(adapter)])
            command.append("session")
            if args.session_root is not None:
                command.extend(["--session-root", str(args.session_root)])
            result["login_command"] = [*command, "login", args.platform, "--account", args.account]
    print(json.dumps(result, ensure_ascii=True))
    return {"ok": 0, "partial": 1, "error": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
