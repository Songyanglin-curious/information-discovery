"""独立消费者验收：在仓库之外只用公开接口使用 platform-data。"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


CONSUMER = Path(__file__).with_name("consumer") / "consumer.py"
SOURCE_PATH = Path(__file__).resolve().parents[1] / "src"
FORBIDDEN = ("discovery", "mcp_jobs", "platform_data.boss_cli_execution",
             "platform_data.flexport_execution", "platform_data.acquire")


def run_consumer(working_directory, state_dir, fixture_path, code=None, extra=()):
    """在仓库之外启动消费进程，只用公开接口。"""
    script = code or str(CONSUMER)
    arguments = [sys.executable, "-B", "-X", "utf8"]
    arguments += ["-c", script] if code else [script]
    arguments += [str(state_dir), str(fixture_path), *map(str, extra)]
    return subprocess.run(
        arguments, cwd=str(working_directory), capture_output=True, encoding="utf-8",
        timeout=60, check=False,
        env={**os.environ, "PYTHONPATH": str(SOURCE_PATH)},
    )


class IndependentConsumerTests(unittest.TestCase):
    """证明外部程序不必了解传输细节即可使用能力层。"""

    def setUp(self):
        """在仓库之外准备隔离目录与夹具。"""
        self.outside = Path(self.enterContext(TemporaryDirectory()))
        self.state = self.outside / "state"
        self.fixture = self.outside / "fixture.json"
        self.fixture.write_text(json.dumps({"jobs": [
            {"id": "j1", "title": "Java 开发"},
            {"id": "j2", "title": "Go 开发"},
            {"title": "缺少标识的记录"},
        ]}, ensure_ascii=False), encoding="utf-8")

    def test_consumer_does_not_import_upper_layers(self):
        """消费程序只依赖公开模块，运行环境里没有旧上层。"""
        source = CONSUMER.read_text(encoding="utf-8")
        for name in ("import discovery", "from discovery", "mcp_jobs"):
            self.assertNotIn(name, source)
        completed = run_consumer(self.outside, self.state, self.fixture)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        summary = json.loads(completed.stdout)
        self.assertEqual(sorted(summary["capability"]["sources"]),
                         ["boss", "fixture", "greenhouse-flexport"])
        self.assertFalse(summary["capability"]["catalog_required"])
        self.assertEqual(summary["execution"]["status"], "completed")
        self.assertEqual(summary["execution"]["counts"], {"observed": 3, "accepted": 2, "rejected": 1})
        self.assertEqual(summary["execution"]["disposition"], "partially_accepted")

    def test_second_process_inspects_execution_and_evidence(self):
        """另一进程按执行标识复核摘要、路径与证据引用。"""
        completed = run_consumer(self.outside, self.state, self.fixture)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        execution_id = json.loads(completed.stdout)["execution"]["execution_id"]

        checker = """
import json, sys
from contextlib import closing
from pathlib import Path
from platform_data import api

store = api.open_store(sys.argv[1])
with closing(store.db):
    execution = api.inspect(store, sys.argv[3])
    report = {"status": execution["status"], "kinds": [], "rows": 0}
    for reference in execution["evidence"]:
        artifact = store.show(reference["evidence_id"])
        payload = artifact["response_body"]
        report["kinds"].append(reference["kind"])
        if reference["kind"] == "normalized":
            assert reference["derived_from"] == [execution["evidence"][0]["evidence_id"]]
            continue
        body = json.loads(payload)
        for observation in execution["observations"]:
            value = body
            for part in observation["evidence"]["path"]:
                value = value[part]
            if observation["record"] is not None:
                assert value["id"] == observation["record"]["id"]
            report["rows"] += 1
    print(json.dumps(report))
"""
        inspected = run_consumer(self.outside, self.state, self.fixture, code=checker,
                                 extra=(execution_id,))
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        report = json.loads(inspected.stdout)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["kinds"], ["provider_raw", "normalized"])
        self.assertEqual(report["rows"], 3)

    def test_consumer_environment_has_no_upper_layer(self):
        """仓库之外的运行目录不能解析旧上层模块。"""
        probe = ("import importlib.util as u, json; "
                 "print(json.dumps({name: bool(u.find_spec(name)) "
                 "for name in ('discovery', 'mcp_jobs')}))")
        completed = run_consumer(self.outside, self.state, self.fixture, code=probe)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), {"discovery": False, "mcp_jobs": False})
