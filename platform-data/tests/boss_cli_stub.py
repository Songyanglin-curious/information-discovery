"""受控的 boss-agent-cli 替身：按脚本返回七键信封，并记录真实参数。"""

import json
import os
import sys
import time
from pathlib import Path


def main():
    """按控制文件返回响应；只模拟进程边界，不访问网络。"""
    control = json.loads(Path(os.environ["BOSS_STUB_CONTROL"]).read_text(encoding="utf-8"))
    log = Path(os.environ["BOSS_STUB_LOG"])
    argv = sys.argv[1:]
    with log.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(argv, ensure_ascii=False) + "\n")
        stream.flush()
    if argv == ["--version"]:
        sys.stdout.write(control.get("version", "boss, version 4.0.0\n"))
        return control.get("version_exit", 0)
    if argv[-1:] == ["doctor"]:
        # 会话探测不消耗按顺序编排的响应，也不计入业务调用。
        response = control.get("session") or {"stdout": json.dumps({
            "ok": True, "schema_version": "2.0", "command": "doctor",
            "data": {"summary": "healthy", "auth_state": "complete"},
            "pagination": None, "error": None, "hints": None})}
        sys.stdout.write(response.get("stdout", ""))
        sys.stderr.write(response.get("stderr", ""))
        return response.get("exit_code", 0)
    counter = Path(f"{log}.index")
    index = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
    responses = control["responses"]
    response = responses[min(index, len(responses) - 1)]
    counter.write_text(str(index + 1), encoding="utf-8")
    if response.get("sleep"):
        time.sleep(response["sleep"])
    sys.stdout.write(response.get("stdout", ""))
    sys.stdout.flush()
    sys.stderr.write(response.get("stderr", ""))
    sys.stderr.flush()
    return response.get("exit_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
