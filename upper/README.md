---
description: "上层经 platform-data 公开 API 使用获取能力的最小接入边界，用 SourceHandle 绑定来源并追溯执行。"
kind: "module"
---
# 上层接入边界

## 摘要

本包把 information-discovery 与 platform-data 之间的调用收在一个最小对象上：打开状态目录、绑定来源、执行获取、按执行标识复核。它不实现访问控制、限频、预算或 Provider，只调用公开 API 并原样保留结果。

## 目录

- [能力说明](#能力说明)
- [使用方式](#使用方式)
- [行为契约](#行为契约)
- [职责边界](#职责边界)
- [内部设计](#内部设计)
- [延伸阅读](#延伸阅读)
- [已知限制与暂缓工作](#已知限制与暂缓工作)

## 能力说明

需要经 platform-data 获取数据、并保留可追溯的执行与证据引用时使用本包。它替代“直接调用 `platform_data.api`”的散乱写法，避免每个调用点各自记住来源构造参数与连接生命周期。

### 适用场景

同仓、同语言、无需远程调用时选它；需要跨语言或独立部署时改走子进程或服务，本包不提供这类通道。

## 使用方式

### 前置条件

仓库虚拟环境已按 `requirements.txt` 安装，其中 `-e ./platform-data` 把获取能力层以本地包形式装入。

### 最小可用示例

```python
from upper.handle import open_handle

with open_handle("data/upper-state", "fixture", path="examples/demo-search.fixture.json") as handle:
    handle.describe("jobs.list")
    handle.access()
    handle.session()
    result = handle.execute({"version": "0.1", "request_id": "demo-1",
                             "source": "fixture-recruitment-board",
                             "capability": "jobs.list", "parameters": {}})
    execution = handle.inspect(result["execution_id"])
```

成功时 `execution["status"]` 为 `completed`，`execution["evidence"]` 给出证据标识与类型；被治理阻断时返回 `not_executed` 与原样原因码。夹具路径与来源构造参数由调用方提供，本包不探测默认值。

运行本包测试：

```powershell
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p test_upper_contract.py
```

## 行为契约

- `open_handle` 退出时关闭状态目录的数据库连接；连接不跨上下文复用。
- 业务库位于 `data/business.sqlite3`，与 `data/discovery.sqlite3` 及 platform-data 状态目录相互独立；打开时校验 `user_version`，未知版本直接拒绝。
- `execute` 返回 platform-data 的结果字典，不重写状态、计数、原因码或证据引用。
- `inspect` 只依赖状态目录与执行标识，原调用进程结束后仍可复核。
- 来源构造参数在构造时保存，后续 `session` 等方法复用同一份配置。
- 不产生访问状态、限频记录或调用账本的副本。

## 职责边界

- 本包负责：来源绑定、连接生命周期、调用公开 API、原样传递结果。
- 本包不负责：访问放行、限频、预算、Provider 实现与证据存储（归 [platform-data](../platform-data/README.md)）；招聘业务模型与调查计划（后续阶段）。

## 内部设计

<details>
<summary>实现细节 — 点击展开</summary>

### 依赖关系

单向依赖 `platform_data.api`；不导入任何 Provider 模块，也不读取 platform-data 的状态目录。

### 源码导航

| 路径 | 职责 |
|---|---|
| `upper/handle.py` | 执行会话对象与上下文管理器 |
| `upper/execution_read.py` | 把执行结果读成上层记录：接受/拒收分离、范围与证据引用 |
| `upper/flexport.py` | Flexport 来源映射（`flexport-v1`）：normalized 记录转招聘岗位字段 |
| `upper/business.py` | 招聘业务库：结构与版本、导入事务、岗位快照读写 |
| `upper/business_schema.sql` | `job` / `job_observation` / `job_import` 的结构与索引 |
| `upper/conditions`.py | 招聘条件的三态判定：`MATCH` / `MISMATCH` / `UNVERIFIED` |
| `tests/test_upper_contract.py` | A-01 至 A-12 的接入边界验收 |
| `tests/test_upper_read.py` | B1 读取契约与真实执行样本验收 |
| `tests/test_upper_flexport.py` | B2 字段映射、异常数据与真实样本统计验收 |
| `tests/test_upper_business.py` | B3 结构、幂等、历史、事务与真实样本持久化验收 |
| `tests/test_upper_conditions.py` | B4 三态判定、组合、优先级与快照追溯验收 |

</details>

## 延伸阅读

- [迁移设计](../docs/research/information-discovery-upper-layer-migration.md)：阶段 A 范围、职责边界与后续阶段。
- [platform-data 模块说明](../platform-data/README.md)：公开接口、治理与证据语义。
- [架构](../docs/architecture.md)：三层职责与依赖方向。
- [任务、结果和数据契约](../docs/subsystems/信息发现.md)：上层编排层实现的任务与结果语义。

## 已知限制与暂缓工作

- 没有独立的证据内容读取接口：上层只能拿到证据标识，读取正文需经 `platform-data` 的存储句柄；本包不解释内部路径。
- 读取结果保留 Provider 的 normalized 形状（例如 Flexport 的 `id` 是整数、`location` 是对象、`content` 是转义 HTML），归一化留给业务映射。
- 映射模块复用旧 `discovery.greenhouse` 的 JD 清理与城市别名（纯函数、无网络依赖）；旧执行器退役时需要把这两个函数迁入 `upper/`，否则形成反向依赖。
- 判定模块复用旧 `discovery.filters` 的区间解析与层级比较，但三态结论由本模块给出：旧 `salary_matches` 的布尔“相交”会同时覆盖“完全满足”和“部分重叠”，不能直接当结论。
- 判定只接受 Observation 的历史快照，不读取 Job 当前字段；条件没有落库，判定结果按查询即时计算。
- 观测的 `evidence.path` 根随 Provider 不同（夹具为 `jobs`，BOSS 为 `data`），上层不得假定统一根。
- 招聘字段映射、业务入库与调查计划属于后续阶段，本包不包含。

### 开发备注

<details>
<summary>维护者的工作语境 — 点击展开</summary>

None.

</details>
