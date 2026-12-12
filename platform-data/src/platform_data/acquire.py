import json
from contextlib import nullcontext
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import partial
from http.client import HTTPException
from time import time
from urllib.error import URLError
from urllib.parse import parse_qsl, urlsplit

from . import cdp, http
from .catalog import tree as catalog_tree
from .contracts import AccessError, AcquisitionError, AuthRequired, Capability, ChallengeRequired, ContractError, rate_scope, resolve_params
from .redaction import endpoint_for_storage, response_for_storage, sanitize
from .session.acquisition import request_cdp, request_http
from .session.registry import SessionRegistry


def select_path(data, path):
    for component in path:
        data = data[component]
    return data


def parse_response(body, path, fields=None):
    try:
        data = select_path(json.loads(body), path)
        if fields is None:
            return data
        rows = data if isinstance(data, list) else [data]
        normalized = [
            {name: select_path(row, field_path) for name, field_path in fields.items()}
            for row in rows
        ]
        return normalized if isinstance(data, list) else normalized[0]
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise ContractError("响应不符合适配器声明的 JSON 结构") from error


def access_restriction(status, body, signals):
    if status in {401, 403, 429}:
        return f"HTTP {status}"
    for signal in signals:
        try:
            actual = parse_response(body, signal["path"])
        except ContractError:
            continue
        if type(actual) is type(signal["equals"]) and actual == signal["equals"]:
            return signal["reason"]
    return None


def retry_delay(header, interval):
    minimum = max(120, interval)
    if not header:
        return minimum
    try:
        delay = int(header) if header.isdecimal() else parsedate_to_datetime(header).timestamp() - time()
    except (TypeError, ValueError, OverflowError):
        return minimum
    return max(delay, interval) if delay > 0 else minimum


def optional_request(authenticated, anonymous):
    try:
        return (*authenticated(), True)
    except AuthRequired:
        return (*anonymous(), False)


def resolve_parameters(store, adapter, definition, provided, *, verification_trial=False):
    """使用一致的目录快照解析参数，并返回本次采用的证据 ID。"""
    snapshots = {}
    for name, parameter in definition.get("parameters", {}).items():
        catalog_name = parameter.get("catalog")
        if catalog_name and (name in provided or "default" in parameter) and catalog_name not in snapshots:
            snapshots[catalog_name] = store.catalog_snapshot(adapter["id"], catalog_name)
    entries = {key: snapshot["entries"] for key, snapshot in snapshots.items() if snapshot is not None}
    params = resolve_params(definition, provided, entries, allow_discovered=verification_trial)
    references = {key: snapshot["evidence_id"] for key, snapshot in snapshots.items() if snapshot is not None}
    return params, references


def execute(store, adapter, name, definition, provided, *, catalog=False, cdp_endpoint=None,
            batch_item=None, verification_trial=False, session_root=None, account="default",
            prepared=None, execution_id=None, reserved=False):
    """执行既有采集契约；统一执行传入 ID 时，在转换前保存可追溯响应。"""
    if adapter.get("access", {}).get("paused"):
        error_type = AccessError if execution_id is not None else ContractError
        raise error_type("平台已暂停")
    allowed = {Capability.VERIFIED, Capability.DISCOVERED} if verification_trial else {Capability.VERIFIED}
    if definition.get("status") not in allowed:
        raise ContractError("操作尚未验证可用")
    platform = adapter["id"]
    params, catalog_evidence = prepared if prepared is not None else resolve_parameters(
        store, adapter, definition, provided, verification_trial=verification_trial,
    )
    auth = definition.get("auth", "none")
    if auth not in {"none", "optional", "required"}:
        raise ContractError("操作的认证模式无效")
    contract = definition.get("http")
    managed = auth in {"required", "optional"}
    if managed and contract is not None and "session_cookies" in contract:
        transport = "http"
        outbound = http.build_request(contract, params)
        request = partial(request_http, SessionRegistry(session_root), adapter, account, contract, params)
    elif managed and "cdp" in definition:
        transport = "cdp"
        contract = definition["cdp"]["response"]
        request = partial(request_cdp, SessionRegistry(session_root), adapter, account,
                          definition["cdp"], params, required=True)
    elif auth == "required":
        raise ContractError("操作缺少受管认证传输契约")
    elif contract is not None:
        if auth == "optional" and not definition.get("allow_anonymous"):
            raise ContractError("可选登录操作缺少受管传输或匿名策略")
        managed = False
        transport = "http"
        outbound = http.build_request(contract, params)
        request = partial(http.request, contract, params)
    elif "cdp" in definition and cdp_endpoint:
        transport = "cdp"
        contract = definition["cdp"]["response"]
        request = partial(cdp.request, definition["cdp"], params, cdp_endpoint,
                          include_retry_after=True, include_request=True)
    else:
        raise ContractError("操作缺少可执行的契约或本地 CDP 端点")
    anonymous_fallback = auth == "optional" and managed and definition.get("allow_anonymous") and transport == "http"
    if anonymous_fallback:
        request = partial(optional_request, request, partial(http.request, contract, params))
    path = definition.get("response_path", [])
    fields = definition.get("response_fields")
    evidence = {
        "platform": platform,
        "operation": name,
        "adapter_version": adapter["version"],
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "transport": transport,
        "request": {"method": contract.get("method", "GET"),
                    "endpoint": endpoint_for_storage(contract.get("url", "")),
                    "parameters": sanitize(params)},
        "response_path": path,
        "response_fields": fields,
    }
    evidence["request"]["catalog_evidence"] = catalog_evidence
    if execution_id is not None:
        evidence["execution_id"] = execution_id
    if verification_trial:
        evidence["verification_trial"] = True
    if batch_item is not None:
        evidence["batch"] = {"id": batch_item[0], "ordinal": batch_item[1]}
    if transport == "http":
        evidence["request"]["endpoint"] = endpoint_for_storage(outbound.full_url)
        evidence["request"]["wire_fields"] = (
            sanitize(json.loads(outbound.data)) if outbound.data is not None
            else [{"name": key, "value": sanitize({key: value})[key]}
                  for key, value in parse_qsl(urlsplit(outbound.full_url).query, keep_blank_values=True)]
        )
    interval = adapter.get("access", {}).get("minimum_interval", 60)
    scope = rate_scope(adapter)
    cooldown_until = None
    # 统一执行服务已预约调用槽时，这里不能重复占用。
    slot = nullcontext() if reserved else store.reserve(scope, interval)
    with slot:
        try:
            if execution_id is not None:
                evidence["request"]["started_at"] = datetime.now(timezone.utc).isoformat()
            response = request()
            status, body = response[:2]
            if execution_id is not None:
                evidence["observed_at"] = datetime.now(timezone.utc).isoformat()
            if transport == "cdp" and len(response) > 3:
                evidence["request"]["observed"] = response[3]
        except ChallengeRequired as error:
            store.pause(scope, str(error))
            evidence.update(http_status=error.status, response_body=None, redaction=None,
                            access_restriction=str(error),
                            challenge_endpoint=endpoint_for_storage(error.url))
            identifier = store.save(evidence, batch_item=batch_item, failure="restricted")
            raise AcquisitionError(str(error), code="restricted", evidence_id=identifier) from error
        except AuthRequired:
            raise
        except (OSError, HTTPException, ContractError) as error:
            cause = error.reason if isinstance(error, URLError) else error
            code = "timeout" if isinstance(cause, TimeoutError) else "transport_failed"
            evidence.update(http_status=None, response_body=None, redaction=None, failure_code=code)
            identifier = store.save(evidence, batch_item=batch_item, failure=code)
            message = "等待平台响应超时" if code == "timeout" else "采集传输失败"
            raise AcquisitionError(message, code=code, evidence_id=identifier) from error
        authenticated = managed and (not anonymous_fallback or response[3])
        needs_login = authenticated and status == 401
        restriction = None if needs_login else access_restriction(status, body, definition.get("access_signals", []))
        if status == 429:
            header = response[2] if len(response) > 2 else None
            cooldown_until = store.cool_down(scope, retry_delay(header, interval))
        elif restriction:
            store.pause(scope, restriction)
    saved_body, redaction = response_for_storage(body)
    evidence.update(http_status=status, response_body=saved_body, redaction=redaction)
    if needs_login:
        identifier = store.save(evidence, batch_item=batch_item, failure="auth_required")
        raise AcquisitionError("受管会话需要重新登录", code="auth_required", evidence_id=identifier)
    if restriction:
        evidence["access_restriction"] = restriction
        if cooldown_until is not None:
            evidence["cooldown_until"] = cooldown_until
        identifier = store.save(evidence, batch_item=batch_item, failure="restricted")
        raise AcquisitionError(f"平台访问受限：{restriction}", code="restricted", evidence_id=identifier)
    if not 200 <= status < 300:
        identifier = store.save(evidence, batch_item=batch_item, failure="http_failed")
        raise AcquisitionError(f"接口返回 HTTP {status}", code="http_failed", evidence_id=identifier)
    # 统一执行即使在解析中退出，也能通过执行 ID 找到已登记的来源响应。
    identifier = store.save(evidence) if execution_id is not None else None
    try:
        if saved_body is None:
            raise ContractError("响应不是 JSON")
        data = parse_response(saved_body, path, fields)
        if catalog:
            catalog_tree(data)
    except ContractError as error:
        evidence["failure_code"] = "parse_failed"
        if identifier is None:
            identifier = store.save(evidence, batch_item=batch_item, failure="parse_failed")
        raise AcquisitionError(str(error), code="parse_failed", evidence_id=identifier) from error
    if identifier is None:
        identifier = store.save(evidence, (name, data) if catalog else None, batch_item=batch_item)
    elif catalog:
        store.save_catalog(platform, name, identifier, data)
    return {"evidence_id": identifier, "data": data}
