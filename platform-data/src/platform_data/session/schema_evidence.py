import argparse
import json
from hashlib import sha256
from pathlib import Path

from .registry import validate_record


def main():
    parser = argparse.ArgumentParser(description="从会话登记文件导出字段结构")
    parser.add_argument("record", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    record = validate_record(json.loads(args.record.read_text(encoding="utf-8")))
    structure = {"session_record_shape": {key: type(value).__name__ for key, value in record.items()}}
    content = (json.dumps(structure, sort_keys=True) + "\n").encode("utf-8")
    args.output.write_bytes(content)
    print(sha256(content).hexdigest())


if __name__ == "__main__":
    main()
