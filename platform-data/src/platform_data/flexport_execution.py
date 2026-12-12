"""将 Flexport 公开招聘板 HTTP 契约接入应用层执行。"""

from copy import deepcopy

from . import acquire
from .contracts import AcquisitionError, ContractError
from .registry import platforms


SOURCE = "greenhouse-flexport"
CATALOGS = ("offices", "departments")
LISTINGS = ("jobs.list", "offices.jobs")
JOB_FIELDS = ("id", "title", "location", "absolute_url", "content", "company_name")


def _validation(kind, status, code):
    """构造可由上层识别的逐项判定。"""
    return {"kind": kind, "status": status, "code": code}


def _job(row, title_contains=None, requested_id=None):
    """核验职位标识与硬条件，将工作地保留为载荷而非办公室证明。"""
    if not isinstance(row, dict):
        return None, _validation("data_quality", "invalid", "invalid_record")
    record = {field: row[field] for field in JOB_FIELDS if field in row}
    identifier, title = row.get("id"), row.get("title")
    if type(identifier) is not int or identifier < 1:
        return record, _validation("data_quality", "invalid", "invalid_record_id")
    if requested_id is not None and identifier != requested_id:
        return record, _validation("hard_condition", "mismatch", "detail_id_mismatch")
    if title is not None and (not isinstance(title, str) or not title.strip()):
        return record, _validation("data_quality", "invalid", "invalid_title")
    if title_contains is None:
        return record, _validation("data_quality", "passed", "quality_passed")
    if title is None:
        return record, _validation("hard_condition", "unverified", "title_unverified")
    if title_contains.casefold() not in title.casefold():
        return record, _validation("hard_condition", "mismatch", "title_mismatch")
    return record, _validation("hard_condition", "passed", "matched")


def _office_jobs(payload, office):
    """从确认为所请求办公室的响应提取各部门直接返回的岗位。"""
    if not isinstance(payload, dict) or type(payload.get("id")) is not int or payload["id"] != office:
        raise ContractError("办公室响应标识与请求不一致")
    departments = payload.get("departments")
    if not isinstance(departments, list):
        raise ContractError("办公室响应缺少有效的部门列表")
    for department_index, department in enumerate(departments):
        if not isinstance(department, dict) or not isinstance(department.get("jobs", []), list):
            raise ContractError("办公室响应包含无效的部门职位列表")
        for job_index, row in enumerate(department.get("jobs", [])):
            yield ["departments", department_index, "jobs", job_index], row


def _map_rows(capability, data, params, local_selection, path):
    """为响应窗口生成带原响应路径的规范观测。"""
    if capability in CATALOGS:
        validation = _validation("data_quality", "passed", "quality_passed")
        return [([*path, index], entry, validation) for index, entry in enumerate(data)]
    if capability == "jobs.detail":
        if not isinstance(data, dict):
            raise ContractError("职位详情响应必须是对象")
        return [(path, *_job(data, requested_id=params["id"]))]
    if capability == "offices.jobs":
        entries = _office_jobs(data, params["office"])
    else:
        if not isinstance(data, list):
            raise ContractError("职位列表响应必须是列表")
        entries = (([*path, index], row) for index, row in enumerate(data))
    return [(row_path, *_job(row, title_contains=local_selection.get("title_contains")))
            for row_path, row in entries]


def _include_list_total(store, evidence_id, scope):
    """区分源方声明的总数和实际行数，不把不一致的窗口标成完整。"""
    evidence = store.show(evidence_id)
    payload = acquire.parse_response(evidence["response_body"], [])
    if "meta" not in payload:
        return
    meta = payload["meta"]
    if isinstance(meta, dict) and "total" not in meta:
        return
    total = meta.get("total") if isinstance(meta, dict) else None
    if type(total) is int and total >= 0:
        scope["declared_total"] = total
    scope["complete"] = scope.get("declared_total") == scope["record_count"]


class FlexportHTTP:
    """复用既有 Greenhouse 配置、HTTP 策略和目录缓存。"""

    mode = "live"
    #: 公开招聘板一次返回整份窗口，没有分页参数。
    paginates = False
    #: 匿名公开来源不需要会话，也不创建虚假 Session。
    session = {"kind": "anonymous", "required": False, "provider": "greenhouse-http",
               "account_scope": None, "capabilities": []}

    def __init__(self, adapter=None):
        """默认选择内置 Flexport 适配器；测试可注入回环端点。"""
        self.adapter = platforms()[SOURCE] if adapter is None else deepcopy(adapter)
        if self.adapter.get("id") != SOURCE:
            raise ContractError("绑定只支持 Flexport 招聘板")
        # 治理层需要读取访问配置（间隔、暂停、限频组）。
        self.declaration = self.adapter

    def _definition(self, capability):
        """只暴露本阶段明确映射的操作和目录。"""
        if capability in (*LISTINGS, "jobs.detail"):
            return self.adapter["operations"][capability]
        if capability in CATALOGS:
            return self.adapter["catalogs"][capability]
        raise ContractError("Flexport 绑定不支持所请求能力")

    def describe(self, capability="jobs.list"):
        """从已登记配置描述输入约束，不同步目录或访问平台。"""
        definition = self._definition(capability)
        parameters = deepcopy(definition.get("parameters", {}))
        catalog_required = any(parameter.get("catalog") and parameter.get("required")
                               for parameter in parameters.values())
        if capability in LISTINGS:
            parameters["title_contains"] = {"type": "string", "required": False,
                                            "evaluation": "local_casefold_substring"}
        return {"source": SOURCE, "capability": capability, "catalog_required": catalog_required,
                "adapter_version": self.adapter["version"], "rules_revision": "flexport-http-1",
                "parameters": parameters}

    def prepare(self, store, capability, parameters):
        """解析本地快照和参数，记录移到本地判定的标题条件。"""
        definition = self._definition(capability)
        provided = dict(parameters)
        local_selection, deviations = {}, []
        if capability in LISTINGS and "title_contains" in provided:
            term = provided.pop("title_contains")
            if not isinstance(term, str) or not term.strip():
                raise ContractError("title_contains 必须是非空字符串")
            local_selection["title_contains"] = term
            deviations.append({"code": "scope_widened", "effect": "widened",
                               "requested": dict(local_selection), "applied": {},
                               "reason": "招聘板未提供标题过滤，改为本地核验"})
        params, catalog_refs = acquire.resolve_parameters(store, self.adapter, definition, provided)
        requested = {"source": SOURCE, "selection": dict(parameters)}
        effective = {"source": SOURCE, "selection": params, "local_selection": local_selection,
                     "catalog_evidence": catalog_refs, "window": capability}
        return requested, effective, deviations, (params, catalog_refs, local_selection)

    def collect(self, store, capability, prepared, execution_id):
        """执行一条既有限频保护的 HTTP 请求，并把原始响应关联到观测。"""
        definition = self._definition(capability)
        params, catalog_refs, local_selection = prepared
        acquired = acquire.execute(store, self.adapter, capability, definition, params,
                                   catalog=capability in CATALOGS,
                                   prepared=(params, catalog_refs), execution_id=execution_id,
                                   reserved=True)
        evidence_id = acquired["evidence_id"]
        data = acquired["data"]
        try:
            records = _map_rows(capability, data, params, local_selection, definition.get("response_path", []))
        except ContractError as error:
            raise AcquisitionError(str(error), code="parse_failed", evidence_id=evidence_id) from error
        scope = {"window": capability, "record_count": len(records), "complete": True}
        if capability == "jobs.list":
            _include_list_total(store, evidence_id, scope)
        elif capability == "offices.jobs":
            scope["selection"] = {"office": data["id"]}
        elif capability == "jobs.detail" and type(data.get("id")) is int:
            scope["selection"] = {"id": data["id"]}
        yield evidence_id, records, scope

    def get_catalog(self, store, name):
        """只读取已保存的目录快照和证据引用。"""
        if name not in CATALOGS:
            raise ContractError("Flexport 绑定不支持所请求目录")
        return store.catalog_snapshot(SOURCE, name)
