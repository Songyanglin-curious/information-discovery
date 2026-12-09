import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from ..contracts import ContractError
from .state import AuthState


def validate_record(record):
    if not isinstance(record, dict) or record.keys() - {"pid", "birth", "auth", "last_auth", "login_target"}:
        raise ContractError("会话登记文件包含未知字段")
    for key in ("pid", "birth"):
        if key in record and (type(record[key]) is not int or record[key] <= 0):
            raise ContractError("会话登记的进程身份无效")
    for key in ("auth", "last_auth"):
        if key in record and record[key] not in list(AuthState):
            raise ContractError("会话登记的认证状态无效")
    if "login_target" in record and (
        not isinstance(record["login_target"], str) or not re.fullmatch(r"[a-fA-F0-9]+", record["login_target"])
    ):
        raise ContractError("会话登记的页面身份无效")
    return record


def default_root():
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return local_app_data / "platform-data" / "sessions"


class SessionRegistry:
    def __init__(self, root=None):
        self.root = Path(root or default_root()).resolve()

    def directory(self, platform, account):
        for name in (platform, account):
            if not isinstance(name, str) or re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) is None:
                raise ContractError("会话平台或账号标识无效")
        directory = self.root / platform / account
        if directory.resolve() != directory:
            raise ContractError("会话目录不能重定向到其他位置")
        return directory

    def profile(self, platform, account):
        path = self.directory(platform, account) / "chrome-profile"
        if path.resolve() != path:
            raise ContractError("浏览器 Profile 不能重定向到其他位置")
        return path

    def read(self, platform, account):
        path = self.directory(platform, account) / "session.json"
        if path.resolve() != path:
            raise ContractError("会话登记文件不能重定向到其他位置")
        try:
            return validate_record(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None

    def write(self, platform, account, state):
        validate_record(state)
        directory = self.directory(platform, account)
        directory.mkdir(parents=True, exist_ok=True)
        temp = directory / f"{uuid4().hex}.tmp"
        try:
            with temp.open("x", encoding="utf-8") as stream:
                json.dump(state, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, directory / "session.json")
        finally:
            temp.unlink(missing_ok=True)

    @contextmanager
    def lock(self, platform, account):
        directory = self.directory(platform, account)
        directory.mkdir(parents=True, exist_ok=True)
        lock = directory / "session.lock"
        if lock.resolve() != lock:
            raise ContractError("会话锁不能重定向到其他位置")
        with lock.open("a+b") as stream:
            if stream.seek(0, os.SEEK_END) == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise ContractError("同一个 Profile 正在执行另一项会话操作") from error
            yield
