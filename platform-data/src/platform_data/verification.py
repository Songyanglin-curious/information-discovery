from .acquire import parse_response
from .contracts import Capability, ContractError


def audit_entry(store, adapter, operation, definition, parameter=None):
    if definition["status"] != Capability.VERIFIED:
        return {"status": "not_claimed"}
    reference = definition.get("verification", {})
    identifier = reference.get("evidence_id")
    if not identifier:
        return {"status": "missing_reference"}
    try:
        evidence = store.show(identifier)
    except (OSError, ValueError):
        return {"status": "missing_sample", "evidence_id": identifier}
    expected = {"platform": adapter["id"], "operation": operation, "adapter_version": adapter["version"]}
    if any(evidence.get(key) != value for key, value in expected.items()):
        return {"status": "mismatch", "evidence_id": identifier}
    status = evidence.get("http_status")
    if (type(status) is not int or not 200 <= status < 300
            or evidence.get("access_restriction") or not isinstance(evidence.get("response_body"), str)):
        return {"status": "invalid_sample", "evidence_id": identifier}
    body = evidence["response_body"]
    try:
        parse_response(body, evidence.get("response_path", []), evidence.get("response_fields"))
        if parameter is not None:
            params = evidence.get("request", {}).get("parameters", {})
            path = reference.get("response_equals_parameter")
            if parameter not in params:
                return {"status": "parameter_absent", "evidence_id": identifier}
            if path is None:
                return {"status": "sample_contains_parameter", "evidence_id": identifier}
            actual = parse_response(body, path)
            if type(actual) is not type(params[parameter]) or actual != params[parameter]:
                return {"status": "parameter_mismatch", "evidence_id": identifier}
    except ContractError:
        return {"status": "invalid_sample", "evidence_id": identifier}
    return {"status": "confirmed", "evidence_id": identifier}


def audit(store, adapter):
    result = {"catalogs": {}, "operations": {}}
    for section, entries in result.items():
        for name, definition in adapter[section].items():
            entries[name] = audit_entry(store, adapter, name, definition)
            if definition.get("parameters"):
                entries[name]["parameters"] = {
                    key: audit_entry(store, adapter, name, value, parameter=key)
                    for key, value in definition["parameters"].items()
                }
    return result
