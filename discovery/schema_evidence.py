import argparse
from hashlib import sha256
from pathlib import Path

from .model import encode
from .store import open_store


def export_schema(db):
    objects = db.execute(
        """SELECT type, name, tbl_name, sql FROM sqlite_schema
           WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type, name"""
    )
    return {
        "version": db.execute("PRAGMA user_version").fetchone()[0],
        "objects": [dict(row) for row in objects],
    }


def main():
    parser = argparse.ArgumentParser(description="从实际 SQLite 导出结构证据")
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("需要现存的 SQLite 数据库")
    with open_store(args.database) as db:
        schema = export_schema(db)
    content = (encode(schema) + "\n").encode("utf-8")
    args.output.write_bytes(content)
    print(sha256(content).hexdigest())


if __name__ == "__main__":
    main()
