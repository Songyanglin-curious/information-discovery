"""platform-data 的公开应用层入口。

独立使用方只需要这一层：列出来源、查询能力与目录、执行请求、复核执行和批次。
HTTP、CDP、外部 CLI 等传输细节不在这里出现。
"""

from .batch_execution import BatchRunner
from .boss_cli_execution import BossCLI
from .contracts import ContractError
from .execution import CONTRACT_VERSION, ExecutionService
from .fixture_execution import RecruitmentFixture
from .flexport_execution import FlexportHTTP
from .governance import access_snapshot, session_status
from .registry import platforms
from .storage import Store

#: 可直接使用的来源；synthetic 来源自带声明，不依赖内置适配器文件。
SOURCES = {
    "greenhouse-flexport": {"provider": "http", "factory": FlexportHTTP},
    "boss": {"provider": "external-cli", "factory": BossCLI},
    "fixture": {
        "provider": "fixture",
        "factory": RecruitmentFixture,
        "declaration": {
            "id": "fixture",
            "operations": {"jobs.list": {"status": "discovered"}},
            "catalogs": {},
            "access": {"paused": False, "minimum_interval": 0},
        },
    },
}


def open_store(path):
    """打开状态目录；调用方负责关闭返回对象的数据库连接。"""
    return Store(path)


def sources():
    """列出来源、Provider 类型与静态声明，不访问平台。"""
    return [{"source": name, "provider": entry["provider"], **_declaration(name)}
            for name, entry in SOURCES.items()]


def _declaration(source):
    """取来源声明：内置适配器优先，合成来源用自带声明。"""
    entry = SOURCES[source]
    declaration = entry.get("declaration") or platforms()[source]
    return {
        "id": source,
        "operations": {name: {"status": item.get("status")}
                       for name, item in declaration.get("operations", {}).items()},
        "catalogs": {name: {"status": item.get("status")}
                     for name, item in declaration.get("catalogs", {}).items()},
        "access": dict(declaration.get("access", {})),
    }


def open_source(source, **options):
    """按名称构造 Provider 绑定；调用方不需要知道传输方式。"""
    if source not in SOURCES:
        raise ContractError(f"未登记的数据源：{source}")
    return SOURCES[source]["factory"](**options)


def open_service(store, source, **options):
    """把来源绑定到状态目录，返回统一执行服务。"""
    return ExecutionService(store, open_source(source, **options))


def describe(source, capability=None, **options):
    """查询来源能力；指定能力时补充参数、限制与目录要求。"""
    if capability is None:
        return {"source": source, "provider": SOURCES[source]["provider"],
                **_declaration(source)}
    binding = open_source(source, **options)
    return {**binding.describe(capability), "source": source,
            "mode": getattr(binding, "mode", "fixture"),
            "contract_version": CONTRACT_VERSION}


def access(store, source):
    """报告静态暂停、运行态暂停、冷却与占用。"""
    return access_snapshot(store, _declaration(source))


def session(store, source, *, account=None, **options):
    """报告统一会话状态；匿名来源返回 NOT_REQUIRED。"""
    return session_status(store, open_source(source, **options), account=account)


def catalogs(store, source):
    """读取已保存的目录快照；没有快照时返回空字典。"""
    return store.catalogs(source)


def execute(store, request, *, budget=None, source=None, **options):
    """按请求里的来源执行一次获取。"""
    name = source or request.get("source")
    return open_service(store, name, **options).execute(request, budget=budget)


def inspect(store, execution_id):
    """按执行标识读取摘要，不需要重新构造 Provider。"""
    return ExecutionService(store).inspect(execution_id)


def batch(store, source=None, **options):
    """返回批次执行器；批次内请求必须来自同一来源。"""
    service = open_service(store, source, **options) if source else None
    return BatchRunner(store, service)


__all__ = [
    "SOURCES", "access", "batch", "catalogs", "describe", "execute", "inspect",
    "open_service", "open_source", "open_store", "session", "sources",
]
