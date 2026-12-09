import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .browser_page import managed_endpoint
from .cdp import matches, origin
from .contracts import ContractError
from .redaction import endpoint_for_storage, observed_request, response_for_storage, sanitize


def access_page(browser, url):
    pages = [page for context in browser.contexts for page in context.pages if page.url == url]
    if len(pages) != 1:
        raise ContractError("需要且只允许一个地址完全匹配的已打开页面")
    return pages[0]


def trigger(page, recipe):
    if recipe.get("selector"):
        page.locator(recipe["selector"]).click(timeout=10_000)
    else:
        page.reload(timeout=10_000)


def capture_fixture(recipe, endpoint, *, discover=False, observe_seconds=None, session_root=None, account="default"):
    if recipe["platform"] in {"boss", "zhipin"}:
        from .registry import platforms

        if observe_seconds is None and platforms()["boss"]["access"]["paused"]:
            raise ContractError("BOSS 实时测绘已暂停")
        with managed_endpoint(session_root, account) as owned:
            if endpoint is not None and endpoint.rstrip("/") != owned[0]:
                raise ContractError("BOSS 测绘只连接已登记的专用 Chrome")
            return capture_from_endpoint(recipe, owned[0], discover, observe_seconds)
    return capture_from_endpoint(recipe, endpoint, discover, observe_seconds)


def capture_from_endpoint(recipe, endpoint, discover, observe_seconds):
    from playwright.sync_api import sync_playwright

    if not endpoint:
        raise ContractError("请用 --cdp-endpoint 指定本地调试端点")
    scheme, host, _ = origin(endpoint)
    if scheme != "http" or host not in {"localhost", "127.0.0.1", "::1"}:
        raise ContractError("测绘工具仅连接本地浏览器")
    if observe_seconds is not None and not 1 <= observe_seconds <= 180:
        raise ContractError("被动观察时长需在 1 到 180 秒之间")
    params = recipe.get("parameters", {})
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(endpoint, timeout=10_000)
        page = access_page(browser, recipe["page"])
        if discover:
            return discover_requests(page, recipe, observe_seconds=observe_seconds)
        rule = recipe["response"]
        if observe_seconds is not None and origin(rule["url"]) != origin(recipe["page"]):
            raise ContractError("被动样本仅记录与现有页面同源的指定响应")
        with page.expect_response(
            lambda response: matches(
                {"url": response.url, "method": response.request.method,
                 "postData": response.request.post_data}, rule, params
            ),
            timeout=observe_seconds * 1000 if observe_seconds is not None else 15_000,
        ) as matched:
            if observe_seconds is None:
                trigger(page, recipe)
        response = matched.value
        body, redaction = response_for_storage(response.text())
        request = observed_request(response.url, response.request.method, response.request.post_data)
        request["parameters"] = sanitize(params)
        return {
            "version": 1,
            "platform": recipe["platform"],
            "operation": recipe["operation"],
            "adapter_version": recipe["adapter_version"],
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "transport": "playwright_lab" if observe_seconds is None else "playwright_observed",
            "request": request,
            "http_status": response.status,
            "response_body": body,
            "redaction": redaction,
            "response_path": recipe.get("response_path", []),
            "response_fields": recipe.get("response_fields"),
        }


def discover_requests(page, recipe, *, observe_seconds=None):
    allowed_origins = {origin(url) for url in recipe.get("response_origins", [recipe["page"]])}
    responses = []
    documents = []
    seen = set()

    def inspect(response):
        if origin(response.url) not in allowed_origins:
            return
        resource_type = response.request.resource_type
        if observe_seconds is not None:
            key = (resource_type, endpoint_for_storage(response.url), response.request.method, response.status)
            if key in seen:
                return
            if resource_type in {"document", "xhr", "fetch"}:
                seen.add(key)
        if len(responses) < 50 and resource_type in {"xhr", "fetch"}:
            request = {"endpoint": endpoint_for_storage(response.url), "method": response.request.method}
            if observe_seconds is None:
                request = observed_request(response.url, response.request.method, response.request.post_data)
            responses.append({"request": request, "http_status": response.status})
        if observe_seconds is not None and len(documents) < 20 and resource_type == "document":
            documents.append({"endpoint": endpoint_for_storage(response.url), "http_status": response.status})

    page.on("response", inspect)
    try:
        if observe_seconds is None:
            trigger(page, recipe)
            page.wait_for_timeout(1000)
        else:
            page.wait_for_timeout(observe_seconds * 1000)
    finally:
        page.remove_listener("response", inspect)
    result = {"platform": recipe["platform"], "candidates": responses}
    if observe_seconds is not None:
        result["documents"] = documents
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="platform-data-lab")
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--cdp-endpoint")
    parser.add_argument("--session-root", type=Path)
    parser.add_argument("--account", default="default")
    parser.add_argument("--discover", action="store_true")
    parser.add_argument("--observe-seconds", type=int)
    args = parser.parse_args(argv)
    try:
        from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout
    except ImportError:
        print("请安装 platform-data 的 lab 可选依赖", file=sys.stderr)
        return 2
    try:
        recipe = json.loads(args.recipe.read_text(encoding="utf-8"))
        result = capture_fixture(recipe, args.cdp_endpoint, discover=args.discover,
                                 observe_seconds=args.observe_seconds, session_root=args.session_root, account=args.account)
        print(json.dumps(result, ensure_ascii=True))
    except PlaywrightTimeout:
        print("等待浏览器操作或匹配响应超时", file=sys.stderr)
        return 2
    except PlaywrightError:
        print("浏览器连接或页面操作失败，请检查本地调试端点和配方", file=sys.stderr)
        return 2
    except (ValueError, OSError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0
