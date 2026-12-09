import json
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .contracts import ContractError

class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def mapped_fields(contract, params):
    mapping = contract.get("mapping", {})
    missing = sorted(params.keys() - mapping.keys())
    if missing:
        raise ContractError(f"HTTP 参数缺少请求映射：{', '.join(missing)}")
    targets = [mapping[key] for key in params]
    if len(set(targets)) != len(targets):
        raise ContractError("多个 HTTP 参数映射到同一字段")
    return {mapping[key]: value for key, value in params.items()}


def build_request(contract, params):
    url = contract["url"]
    endpoint = urlsplit(url)
    if endpoint.scheme not in {"http", "https"} or endpoint.username or endpoint.password:
        raise ValueError("接口地址必须是无内嵌凭证的 HTTP 地址")
    path_params = contract.get("path_params", [])
    segments = endpoint.path.split("/")
    for name in path_params:
        marker = "{" + name + "}"
        if segments.count(marker) != 1 or name not in params:
            raise ContractError(f"缺少有效的 HTTP 路径参数：{name}")
        value = str(params[name])
        if not value or value in {".", ".."}:
            raise ContractError(f"HTTP 路径参数无效：{name}")
        segments[segments.index(marker)] = quote(value, safe="")
    path = "/".join(segments)
    if "{" in path or "}" in path:
        raise ContractError("HTTP 地址含未解析的路径参数")
    fields = mapped_fields(contract, {key: value for key, value in params.items() if key not in path_params})
    method = contract.get("method", "GET")
    if method not in {"GET", "POST"}:
        raise ValueError("仅支持 GET 和 POST")
    if method == "GET":
        query = "&".join(part for part in (endpoint.query, urlencode(fields)) if part)
        url = urlunsplit((endpoint.scheme, endpoint.netloc, path, query, ""))
        body = None
    else:
        url = urlunsplit((endpoint.scheme, endpoint.netloc, path, endpoint.query, ""))
        body = json.dumps(fields).encode()
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    return Request(url, data=body, headers=headers, method=method)


def request(contract, params, timeout=20):
    outbound = build_request(contract, params)
    return send(outbound, timeout)


def send(outbound, timeout=20, *, cookie=None):
    handlers = [RejectRedirects()]
    if cookie is not None:
        handlers.append(ProxyHandler({}))
        outbound.add_unredirected_header("Cookie", cookie)
    try:
        response = build_opener(*handlers).open(outbound, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        body = response.read().decode("utf-8", errors="replace")
        return response.status, body, response.headers.get("Retry-After")
