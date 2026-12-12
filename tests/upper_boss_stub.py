"""受控的 boss-agent-cli 替身：只回答版本与会话诊断，不访问网络。"""

import json
import os
import sys
from pathlib import Path


def main():
    """按最后一次调用记录参数；doctor 返回 READY，其余命令一律不执行。"""
    log = Path(os.environ["UPPER_BOSS_STUB_LOG"])
    with log.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(sys.argv[1:], ensure_ascii=False) + chr(10))
    command = sys.argv[1:]
    if command == ["--version"]:
        sys.stdout.write("boss, version 4.0.0" + chr(10))
        return 0
    if command[-1:] == ["doctor"]:
        sys.stdout.write(json.dumps({
            "ok": True, "schema_version": "2.0", "command": "doctor",
            "data": {"summary": "healthy", "auth_state": "complete"},
            "pagination": None, "error": None, "hints": None,
        }, ensure_ascii=False))
        return 0
    # 暂停门禁正确时不会走到业务命令；走到即视为失败。
    sys.stderr.write("业务命令不应被调用" + chr(10))
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
