"""模拟招聘板的参数映射和判定；职位载荷只在此文件解释。"""

from pathlib import Path

from .acquire import parse_response
from .contracts import ContractError


SOURCE = "fixture-recruitment-board"
OPERATION = "jobs.list"


def _validation(kind, status, code):
    """返回带稳定原因码的单条判定。"""
    return {"kind": kind, "status": status, "code": code}


def _record(row, term):
    """先核验记录形状，再检查明确的标题包含条件。"""
    if not isinstance(row, dict):
        return None, _validation("data_quality", "invalid", "invalid_record")
    record_id, title = row.get("id"), row.get("title")
    if not isinstance(record_id, str) or not record_id.strip():
        return None, _validation("data_quality", "invalid", "invalid_record_id")
    record = {"id": record_id}
    if title is not None:
        if not isinstance(title, str) or not title.strip():
            return record, _validation("data_quality", "invalid", "invalid_title")
        record["title"] = title
    if term is None:
        return record, _validation("data_quality", "passed", "quality_passed")
    if title is None:
        return record, _validation("hard_condition", "unverified", "title_unverified")
    if term.casefold() not in title.casefold():
        return record, _validation("hard_condition", "mismatch", "title_mismatch")
    return record, _validation("hard_condition", "passed", "matched")


class RecruitmentFixture:
    """从单个本地文件模拟不支持服务端筛选的招聘板。"""

    def __init__(self, path):
        """接收测试端绑定的路径，不从获取请求读取路径。"""
        self.path = Path(path)

    def describe(self, capability=None):
        """声明无目录、无分页的模拟列表能力；能力参数只为统一签名。"""
        if capability not in (None, OPERATION):
            raise ContractError("模拟招聘板只提供 jobs.list")
        return {"source": SOURCE, "capability": OPERATION, "catalog_required": False,
                "rules_revision": "recruitment-fixture-1",
                "parameters": {"title_contains": {"type": "string", "required": False,
                                                   "evaluation": "local_casefold_substring"}}}

    def plan(self, parameters):
        """计算模拟采样和本地筛选的差异，不读取夹具。"""
        if parameters.keys() - {"title_contains"}:
            raise ContractError("此能力只支持 title_contains")
        term = parameters.get("title_contains")
        if "title_contains" in parameters and (not isinstance(term, str) or not term.strip()):
            raise ContractError("title_contains 必须是非空字符串")
        requested = {"source": SOURCE, "selection": dict(parameters)}
        effective = {"source": SOURCE, "selection": {}, "local_selection": dict(parameters), "window": "fixture"}
        deviations = []
        if term is not None:
            deviations.append({"code": "scope_widened", "effect": "widened",
                               "requested": dict(parameters), "applied": {},
                               "reason": "模拟招聘板只返回整份列表，标题条件改为本地核验"})
        return requested, effective, deviations

    def read_fixture(self):
        """读 UTF-8 本地夹具；拒绝 Windows 网络共享路径。"""
        if self.path.drive.startswith("\\\\"):
            raise OSError("夹具不能使用网络共享路径")
        return self.path.read_text(encoding="utf-8-sig")

    def observe(self, body, parameters):
        """解析窗口，为每条可定位的样本保留偏移位置和判定。"""
        rows = parse_response(body, ["jobs"])
        if not isinstance(rows, list):
            raise ContractError("夹具的 jobs 必须是列表")
        term = parameters.get("title_contains")
        for index, row in enumerate(rows):
            record, validation = _record(row, term)
            yield ["jobs", index], record, validation
