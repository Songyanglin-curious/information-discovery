from enum import StrEnum


class Capability(StrEnum):
    UNKNOWN = "unknown"
    DISCOVERED = "discovered"
    VERIFIED = "verified"
    UNAVAILABLE = "temporarily_unavailable"
    UNSUPPORTED = "unsupported"


class ContractError(ValueError):
    pass


class AccessError(ContractError):
    pass


class AuthRequired(AccessError):
    code = "auth_required"


class SessionUnavailable(AuthRequired):
    """本地没有可用会话，且本次未打开浏览器或访问平台。"""


class ChallengeRequired(AccessError):
    def __init__(self, status, url):
        super().__init__("平台要求安全验证")
        self.status = status
        self.url = url


class AcquisitionError(ContractError):
    def __init__(self, message, *, code, evidence_id):
        super().__init__(message)
        self.code = code
        self.evidence_id = evidence_id


def rate_scope(adapter):
    return adapter.get("access", {}).get("rate_group", adapter["id"])


def resolve_catalog(value, entries):
    """原始编码优先，名称冲突时可使用以斜线分隔的完整路径。"""
    by_code = [row for row in entries if row["code"] == value]
    matches = by_code or [row for row in entries if row["name"] == value]
    if not matches and isinstance(value, str) and "/" in value:
        names = [segment.strip() for segment in value.split("/")]
        parent_codes = {None}
        if all(names):
            for name in names:
                matches = [row for row in entries if row.get("parent") in parent_codes
                           and row["name"] == name]
                parent_codes = {row["code"] for row in matches}
    if len(matches) != 1:
        raise ContractError(f"目录值无法唯一解析：{value}")
    return matches[0]["code"]


def resolve_params(operation, provided, catalogs, *, allow_discovered=False):
    definitions = operation.get("parameters", {})
    unexpected = set(provided) - definitions.keys()
    if unexpected:
        raise ContractError(f"未声明的参数：{', '.join(sorted(unexpected))}")

    resolved = {}
    allowed = {Capability.VERIFIED, Capability.DISCOVERED} if allow_discovered else {Capability.VERIFIED}
    for name, definition in definitions.items():
        if name in provided:
            value = provided[name]
        elif "default" in definition:
            value = definition["default"]
        elif definition.get("required"):
            raise ContractError(f"缺少必填参数：{name}")
        else:
            continue

        if definition.get("status") not in allowed:
            raise ContractError(f"参数尚未验证可用：{name}")
        expected = {"string": str, "integer": int, "boolean": bool}[definition["type"]]
        allowed_types = (str, int) if "catalog" in definition else (expected,)
        if type(value) not in allowed_types:
            raise ContractError(f"参数类型错误：{name}")
        if "catalog" in definition:
            catalog = definition["catalog"]
            if catalog not in catalogs:
                raise ContractError(f"目录尚未同步：{catalog}")
            value = resolve_catalog(value, catalogs[catalog])
        if type(value) is not expected:
            raise ContractError(f"解析后的参数类型错误：{name}")
        if "minimum" in definition and value < definition["minimum"]:
            raise ContractError(f"参数低于最小值：{name}")
        if "maximum" in definition and value > definition["maximum"]:
            raise ContractError(f"参数高于最大值：{name}")
        resolved[name] = value

    for name in resolved:
        missing = set(definitions[name].get("requires", [])) - resolved.keys()
        if missing:
            raise ContractError(f"参数 {name} 缺少依赖：{', '.join(sorted(missing))}")
    return resolved
