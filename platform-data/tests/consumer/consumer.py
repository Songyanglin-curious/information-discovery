"""独立消费程序：只通过 platform_data 的公开接口完成能力查询、执行和复核。

不导入 information-discovery，也不直接调用任何 Provider 的内部实现。
用法：python consumer.py <状态目录> <夹具路径>
"""

import json
import sys
from contextlib import closing


def query_capability(fixture_path):
    """查询来源与能力，不需要了解底层传输。"""
    from platform_data import api

    listed = {item["source"]: item["provider"] for item in api.sources()}
    described = api.describe("fixture", "jobs.list", path=fixture_path)
    return {"sources": sorted(listed), "providers": listed,
            "capability": described["capability"], "mode": described["mode"],
            "catalog_required": described["catalog_required"],
            "rules_revision": described["rules_revision"]}


def run_request(state_dir, fixture_path):
    """执行一次离线请求并报告治理状态。"""
    from platform_data import api

    store = api.open_store(state_dir)
    with closing(store.db):
        access = api.access(store, "fixture")
        session = api.session(store, "fixture", path=fixture_path)
        result = api.execute(store, {
            "version": "0.1", "request_id": "consumer-1",
            "source": "fixture-recruitment-board", "capability": "jobs.list",
            "parameters": {},
        }, source="fixture", path=fixture_path)
    return {"execution_id": result["execution_id"], "status": result["status"],
            "counts": result["counts"], "disposition": result["disposition"],
            "access_paused": access["configured_paused"], "session": session["state"],
            "evidence": [ref["kind"] for ref in result["evidence"]]}


def main():
    """输出一份 JSON 结果供调用方复核。"""
    state_dir, fixture_path = sys.argv[1], sys.argv[2]
    print(json.dumps({"capability": query_capability(fixture_path),
                      "execution": run_request(state_dir, fixture_path)},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
