import argparse
import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path


def export(database, sample):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        objects = db.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        sqlite = {"version": db.execute("PRAGMA user_version").fetchone()[0],
                  "objects": [dict(row) for row in objects]}
    evidence = json.loads(sample.read_text(encoding="utf-8"))
    shape = {name: type(value).__name__ for name, value in evidence.items()}
    structure = {"sqlite": sqlite, "evidence_example": {"version": evidence["version"], "shape": shape}}
    return (json.dumps(structure, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description="从采集索引及证据样本导出结构")
    parser.add_argument("database", type=Path)
    parser.add_argument("sample", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    content = export(args.database, args.sample)
    args.output.write_bytes(content)
    print(sha256(content).hexdigest())


if __name__ == "__main__":
    main()
