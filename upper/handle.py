"""上层使用 platform-data 获取能力的接入边界。

只调用 platform_data.api 的公开函数：不导入任何 Provider，不读取
platform-data 的状态目录，也不解释其内部证据路径。
"""

from contextlib import contextmanager


class SourceHandle:
    """一次构造、多次调用的最小会话对象。

    它只解决三件事：来源配置写一次、状态目录的连接有唯一所有者、
    上层代码里不出现执行服务的内部类型。放行与否由 platform-data 判定。
    """

    def __init__(self, store, source, **options):
        """绑定状态目录与来源；options 原样交给公开工厂。"""
        from platform_data import api

        self._store = store
        self._source = source
        # 公开工厂每次按来源重新构造绑定，因此配置必须留给每次调用复用。
        self._options = dict(options)
        self._service = api.open_service(store, source, **options)

    @property
    def source(self):
        """来源标识，用于记录与诊断。"""
        return self._source

    def describe(self, capability=None):
        """能力声明；不传能力时返回来源级描述。"""
        if capability is None:
            return self._service.describe()
        return self._service.describe(capability)

    def access(self):
        """访问状态；只用于展示与修订计划，不用于决定是否放行。"""
        from platform_data import api

        return api.access(self._store, self._source)

    def session(self, account=None):
        """统一会话状态；匿名来源返回 NOT_REQUIRED。"""
        from platform_data import api

        return api.session(self._store, self._source, account=account, **self._options)

    def catalogs(self):
        """已保存的目录快照，按来源返回。"""
        from platform_data import api

        return api.catalogs(self._store, self._source)

    def execute(self, request, *, budget=None):
        """执行一次获取；返回与原因码原样保留，不做转译。"""
        return self._service.execute(request, budget=budget)

    def inspect(self, execution_id):
        """按执行标识复核；不需要重新绑定来源。"""
        from platform_data import api

        return api.inspect(self._store, execution_id)


@contextmanager
def open_handle(store_path, source, **options):
    """打开状态目录并绑定来源，退出时关闭连接。"""
    from platform_data import api

    store = api.open_store(store_path)
    try:
        yield SourceHandle(store, source, **options)
    finally:
        store.db.close()
