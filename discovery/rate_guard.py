import os
import time
from contextlib import contextmanager

LIMITS = {"search": (60, None), "detail": (15, 10)}


class GuardDenied(RuntimeError):
    pass


@contextmanager
def live_lock(db_path):
    """文件锁由系统在进程退出时释放，SQLite 调用记录独立提交。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    path = db_path.with_suffix(db_path.suffix + ".lock")
    with path.open("a+b") as lock:
        if path.stat().st_size == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise GuardDenied("已有实时任务占用本地采集锁") from error
        yield


def reserve(db, run_id, kind, source=None, now=None):
    now = time.time() if now is None else now
    interval, hourly = LIMITS[kind]
    db.execute("BEGIN IMMEDIATE")
    try:
        recent = db.execute(
            "SELECT started_at FROM tool_call WHERE kind = ? AND started_at > ? ORDER BY started_at DESC",
            (kind, now - 3600),
        ).fetchall()
        if hourly is not None and len(recent) >= hourly:
            raise GuardDenied(f"{kind} 达到滚动一小时上限 {hourly}")
        if recent and now - recent[0][0] < interval:
            raise GuardDenied(f"{kind} 调用间隔至少 {interval} 秒")
        cursor = db.execute(
            "INSERT INTO tool_call (run_id, kind, source, started_at) VALUES (?, ?, ?, ?)",
            (run_id, kind, source, now),
        )
        db.commit()
        return cursor.lastrowid
    except BaseException:
        db.rollback()
        raise


def finish_call(db, call_id, outcome):
    with db:
        db.execute("UPDATE tool_call SET outcome = ? WHERE id = ?", (outcome, call_id))


def set_source_state(db, source, blocked, reason, run_id=None):
    with db:
        db.execute(
            "INSERT INTO source_event (source, run_id, at, blocked, reason) VALUES (?, ?, ?, ?, ?)",
            (source, run_id, time.time(), blocked, reason),
        )


def blocked_sources(db):
    rows = db.execute(
        """SELECT source, reason FROM source_event
           WHERE blocked = 1 AND id IN (SELECT MAX(id) FROM source_event GROUP BY source)"""
    )
    return {row["source"]: row["reason"] for row in rows}
