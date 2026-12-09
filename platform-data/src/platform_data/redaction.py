import json
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit


SENSITIVE_KEYS = {
    "accesskey", "accesstoken", "apikey", "authentication", "authorization",
    "bearer", "clientsecret", "cookie", "cookies", "credential", "credentials",
    "csrftoken", "idtoken", "password", "refreshtoken", "secret", "session",
    "sessionid", "setcookie", "token", "xcsrftoken",
}


def sanitize(value):
    if isinstance(value, dict):
        return {
            key: "[已脱敏]" if re.sub(r"[^a-z0-9]", "", key.lower()) in SENSITIVE_KEYS
            else sanitize(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return value


def response_for_storage(body):
    try:
        original = json.loads(body)
    except ValueError:
        return None, "non_json_body_omitted"
    sanitized = sanitize(original)
    if sanitized == original:
        return body, None
    return json.dumps(sanitized, ensure_ascii=False), "credential_fields_redacted"


def endpoint_for_storage(url):
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, "", ""))


def observed_request(url, method, body=None):
    result = {
        "endpoint": endpoint_for_storage(url),
        "method": method,
        "query": [{"name": key, "value": sanitize({key: value})[key]}
                  for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True)],
    }
    if body is not None:
        try:
            result["body"] = sanitize(json.loads(body))
        except ValueError:
            result["body_omitted"] = "non_json_body"
    return result
