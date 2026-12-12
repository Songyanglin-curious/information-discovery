# 阶段 B：招聘业务垂直闭环设计

本文是阶段 B 的**方案设计交付**，不含代码实施。事实等级：【源码】当前代码确认；【测试】现有测试确认；【只读实证】用已保存的真实执行/响应核对；【历史】仅见交付记录；【未验证】资料不足；【建议】本方案提案。

阶段 A 的接入边界已验收（[阶段 A 实施记录](information-discovery-upper-layer-migration.md#阶段-a-实施记录)）。本文只设计 Flexport 单来源的业务闭环。

## 一、源码审计结论

### 1.1 获取层的公开契约

【源码】`ExecutionService.execute` 与 `inspect` 返回同一份执行摘要，观测项由 `_observations` 构造（[execution.py](../../platform-data/src/platform_data/execution.py)）：

| 字段 | 含义 |
|---|---|
| `row_index` | 本次窗口内的样本序号 |
| `record` | **该条样本的 normalized 记录**（Provider 特有字段集） |
| `validation` | `{kind, status, code}`，区分数据质量与硬条件 |
| `disposition` | `accepted` / `rejected` |
| `observed_at` | 平台处理时间，不是来源发布时间 |
| `evidence` | `{evidence_id, path}`，指回执行工件 |

顶层另有 `requested_scope`、`effective_scope`、`observed_scope`、`counts`、`disposition` 与 `evidence[]`（`kind` 为 `origin_raw` / `normalized`，`normalized` 带 `derived_from`）。

### 1.2 Flexport 的真实 normalized 形状

【只读实证】从已保存的真实执行 `9787518f78754e51b3df9ffce43c9143` 读到首条记录的字段（[flexport_execution.py](../../platform-data/src/platform_data/flexport_execution.py#L13) 的 `JOB_FIELDS`）：

| 字段 | 真实值示例 | 类型 |
|---|---|---|
| `id` | `8009198` | **整数** |
| `title` | `Account Executive`（尾部含空格） | 字符串 |
| `location` | `{"name": "Atlanta, Georgia, United States"}` | **对象** |
| `absolute_url` | `https://job-boards.greenhouse.io/flexport/jobs/8009198` | 字符串 |
| `content` | `&lt;div class=&quot;content-intro&quot;&gt;...` | 字符串（HTML 实体 + 标签） |
| `company_name` | `Flexport` | 字符串 |

同次执行的 `observed_scope` 为 `{window: "jobs.list", record_count: 226, complete: true, declared_total: 226}`，`disposition` 为 `all_accepted`。

【源码】Flexport 声明（[greenhouse-flexport.json](../../platform-data/src/platform_data/adapters/greenhouse-flexport.json)）：`jobs.list`、`jobs.detail`、`offices.jobs`、`job_board.get` 为 `verified`，`companies.search` 与 `cities` 为 `unsupported`，最小间隔 60 秒，`response_path` 为 `["jobs"]`。

### 1.3 旧上层的可复用资产

| 资产 | 位置 | 实际价值 | 结论 |
|---|---|---|---|
| Greenhouse 字段映射 | [jobs.py](../../discovery/jobs.py#L11-L23) `FIELD_NAMES["greenhouse"] = {company, jd}` | 已确认 greenhouse 只补公司名与 JD 两个字段 | 直接复用 |
| JD 去标签与实体还原 | [greenhouse.py](../../discovery/greenhouse.py#L50-L54) `description()` | 用 HTMLParser 还原为纯文本，逐段换行 | 直接复用 |
| 城市别名与拆分 | [greenhouse.py](../../discovery/greenhouse.py#L14-L15)、`city_names()` | `Shanghai → 上海` 等 8 个别名，"城市, 省, 国家" 取首段 | 复用规则，改为保留原文 |
| 薪资区间解析 | [filters.py](../../discovery/filters.py#L7-L11) | K/千/万/元、月薪、`·15薪` 保留 | 复用 |
| 学历层级 | [filters.py](../../discovery/filters.py#L12-L15) | 初中到博士 6 级 | 复用 |
| 经验区间 | [filters.py](../../discovery/filters.py#L16) | "3-5年""以上""不限" | 复用 |
| 标题词边界 | [filters.py](../../discovery/filters.py#L35-L46) | Java 不误配 JavaScript | 复用 |
| 三态判定 | [filters.py](../../discovery/filters.py#L111-L125) | `mismatch` 与 `unverified` 分开 | 复用语义 |
| 报告渲染 | [report.py](../../discovery/report.py#L58-L160) | Markdown 表格与统计 | 复用骨架，输入改为业务查询结果 |
| 重复刊登候选 | [report.py](../../discovery/report.py#L38-L56) | 同城 + 公司 + 标题 | 阶段 B 只保留同来源去重 |
| 快照比较 | [snapshots.py](../../discovery/snapshots.py#L18-L49) | 状态机与证据引用 | 阶段 C 再迁移 |
| 旧 SQLite | [schema.sql](../../discovery/schema.sql) | 5 表 + 3 索引，`user_version=1` | 只读保留，见第四节 |

## 二、首要技术决策：normalized 如何进入业务层

**结论：不需要扩展公开 API。**

【源码】业务映射所需的数据已经在 `inspect()` 的返回值里：`observations[i].record` 就是该条 normalized 记录，`observations[i].evidence.evidence_id` 与顶层 `evidence[]` 提供执行级关联，`observed_scope` 提供采样范围。阶段 A 已验证这些引用可跨进程追溯。

【源码】当前公开 API **没有**独立的证据正文读取器：`artifact_path` 只是工件内指针，观测的 `evidence.path` 根随 Provider 不同（夹具 `["jobs", i]`、BOSS `["data", i]`）。因此阶段 B 的读取契约明确为：

| 需要 | 公开途径 | 是否使用 |
|---|---|---|
| 业务字段 | `inspect()[ "observations" ][i]["record"]` | 使用 |
| 逐条判定 | 同项 `validation` / `disposition` | 使用 |
| 证据关联 | 同项 `evidence.evidence_id` + 顶层 `evidence[]` | 只存引用 |
| 采样范围 | 顶层 `observed_scope` / `counts` | 存快照 |
| 原始响应正文 | **无公开读取方式** | 不读、不存、不解释路径 |

【建议】若阶段 C 需要核对“这条记录确实来自该响应”，再评估最小扩展 `api.evidence(store, evidence_id)`（只读返回媒体类型与内容引用），**本轮不实施**。在此之前，上层不得使用存储句柄或 `artifact_path` 绕过。

## 三、最小招聘领域模型

| 实体 | 字段 | 说明 |
|---|---|---|
| **Job** | `job_id`、`source`、`source_job_id`、`title`、`company_name`、`location_text`、`city`、`url`、`jd_text`、`salary_raw`、`experience_raw`、`education_raw`、`mapping_version`、`first_seen_at` | 岗位实体；唯一键 `(source, source_job_id)` |
| **JobObservation** | `observation_id`、`job_id`、`source`、`execution_id`、`evidence_id`、`observed_at`、`record_index`、`scope_json`、`disposition`、`validation_code`、`field_map_json`、`mapping_version`、`snapshot_json` | 每次观测一条；不可覆盖；`snapshot_json` 保存当次观测的业务字段快照 |

```mermaid
erDiagram
    JOB ||--o{ JOB_OBSERVATION : "被多次观测"
    JOB {
        string job_id PK
        string source
        string source_job_id
        string title
        string company_name
        string city
        string url
        string mapping_version
    }
    JOB_OBSERVATION {
        string observation_id PK
        string job_id FK
        string execution_id
        string evidence_id
        string observed_at
        int record_index
        string disposition
    }
```

规则：

1. **实体与观测分离**：同一来源岗位重复出现时只更新 Job，不新建实体；每次执行各写一条 Observation。
2. **快照独立于当前值**：`snapshot_json` 保存这次观测映射出的全部业务字段（含空值）。历史查询与字段变化必须读快照，不能用 Job 的当前值反推——否则一次更新会改写全部历史。
3. **不凭空补齐**：Flexport 不提供薪资、经验、学历时，对应列为空并标 `unknown`，不用推断值填充。
4. **保留映射**：`field_map_json` 记录“业务字段取自哪个 normalized 键”，Job 与 Observation 都记录 `mapping_version`，用于判断某条记录是按哪版规则映射的。
5. **公司不做实体**：阶段 B 只保存 `company_name` 原文，跨来源归并留到阶段 C。

### 3.1 唯一性与幂等

| 对象 | 唯一键 | 重复导入行为 |
|---|---|---|
| Job | `(source, source_job_id)` | 已存在则更新可变字段与 `last_seen_at`，不新建 |
| JobObservation | `(source, execution_id, record_index)` | 同一执行重复导入时命中即跳过，不重复插入；只允许“幂等重放”，不允许覆盖已有观测 |
| 拒收观测 | 同上 | 同样按唯一键幂等，`disposition=rejected` 并带原因码 |

幂等的判据是“同一执行的同一条记录”，不是“同一岗位再次出现”。后者属于新的观测，必须新增一条。

### 3.2 原始响应不复制

上层只保存 `execution_id` 与 `evidence_id`，不保存 `response_body` 全文，也不解析 `artifact_path`。需要核对原文时按引用回到 platform-data 的公开接口；当前没有正文读取器，因此阶段 B 的结论以 `record` 与引用为准。

## 四、数据库演进方案

| 方案 | 做法 | 优点 | 问题 |
|---|---|---|---|
| A 增量扩展旧库 | 在 `discovery.sqlite3` 上加表/列 | 历史数据同库 | 旧 `job_observation.raw_json` 与新的 `execution_id` 语义冲突；旧表按 `run` 组织，没有执行/证据引用；迁移风险集中在生产库 |
| B 新建业务库 | 新增 `data/business.sqlite3`，旧库只读 | 语义干净、可回滚、旧数据不动 | 需要一次只读查询适配 |
| C 复用部分旧表 | 只保留 `job_record`，其余新建 | 折中 | 仍要把旧 `run/observation` 与新执行模型对接，双写风险 |

【建议】**采用 B**：新建 `data/business.sqlite3`（与旧库并列），旧 `discovery.sqlite3` 保持只读。理由：旧库以 `discovery_run` 为核心，新的观测以 platform-data 的 `execution_id` 为核心，两者不是同一标识体系；把旧库当历史资产只读查询，比为兼容它加一层映射更便宜，也满足“不删除历史、不做无必要全量迁移、不双写”。

## 五、Flexport 字段映射

映射版本 `flexport-v1`。

| normalized 键 | 业务字段 | 规则 |
|---|---|---|
| `id` | `source_job_id` | 整数转字符串；缺失则拒收（`invalid_record_id`） |
| `title` | `title` | 去首尾空白；空标题拒收 |
| `location.name` | `location_text` / `city` | 保留原文；`city` 取首个逗号前片段，命中 8 个别名表则转中文，否则保留原文并标 `city_unverified` |
| `absolute_url` | `url` | 只接受 `job-boards.greenhouse.io` / `boards.greenhouse.io` 的 https 链接 |
| `content` | `jd_text` | 先 HTML 实体还原再去标签（复用 `description()`），保留段落换行 |
| `company_name` | `company_name` | 原样 |
| 无 | `salary_raw` / `experience_raw` / `education_raw` | 恒为 `null`，标注来源未提供 |

【源码】当前 `jobs.list` 不返回薪资、经验、学历；这些字段在 Flexport 上属于“来源未提供”，不是“未匹配”。

## 六、数据流

```mermaid
flowchart TD
    T["获取任务（来源=greenhouse-flexport）"] --> H["SourceHandle.execute(request)"]
    H --> P["platform-data: Execution + Evidence"]
    P --> I["inspect(execution_id)"]
    I --> M["Flexport 映射 flexport-v1"]
    M --> J["Job 实体（唯一键 source+source_job_id）"]
    M --> O["JobObservation（每次执行一条）"]
    J --> Q["业务查询与三态判定"]
    O --> Q
    Q --> R["可追溯报告（含采样范围与证据引用）"]
```

## 七、筛选与三态判定

阶段 B 只实现确定性规则，且必须三态：

| 规则 | 输入 | 通过 | 明确不符合 | 证据不足 |
|---|---|---|---|---|
| 标题短语 | `title` + 词边界 | 命中 | 未命中 | 标题缺失 |
| 薪资区间 | `salary_raw` | 区间相交 | 无交集 | 无法解析或来源未提供 |
| 学历上限 | `education_raw` | 层级 ≤ 上限 | 超出 | 无法识别 |
| 经验年数 | `experience_raw` | 落在区间或不限 | 不在区间 | 无法识别 |

【源码】旧 `filters.rejection` 已区分 `filter_mismatch` 与 `filter_unverified`，直接迁移这两个语义。

【建议】AI 语义相关性**不进入**阶段 B 的筛选；报告中标注“本次未做语义相关性判断”。

## 八、去重与观测

1. **同来源去重**：`(source, source_job_id)` 唯一；同一次执行内重复 id 只保留一条并记 `duplicate` 计数。
2. **重复观测**：同 id 再次出现在新执行时新增 Observation，Job 只更新可变字段。
3. **字段变化**：阶段 B 只保存每次观测的字段快照；是否生成 ChangeEvent 留给阶段 C。
4. **拒收也要留痕**：`disposition=rejected` 的记录写入 Observation（带原因码），不计入 Job。

## 九、查询与报告

最小查询输入：来源、城市或办公室、时间范围、标题关键词、业务条件。

输出必须包含：岗位列表与关键字段、公司名、观测时间、来源、`execution_id`、`evidence_id`、实际采样范围（`observed_scope`）、完整性说明（窗口是否完整、计数、映射版本）。

【建议】报告开头固定一段完整性声明：来源、执行标识、采样窗口、声明总数与实际条数、是否完整、映射版本；禁止把单来源单次采样表述为市场总量。

## 十、任务分解

| 任务 | 目标 | 修改模块 | 复用 | 新增 | 依赖 | 验收 |
|---|---|---|---|---|---|---|
| **B1** 读取与证据关联 | 从 `inspect` 取 accepted 记录与证据引用 | 新增 `business/evidence.py`（或同级模块） | 阶段 A `SourceHandle` | 执行→记录投影、证据引用校验 | 阶段 A | 离线 + 集成：给定执行，输出规范化记录与证据引用；不读内部路径 |
| **B2** Flexport 映射 | 把 normalized 映射为 Job 字段 | 新增 `business/sources/flexport.py` | `description()`、`city_names()`、`FIELD_NAMES` | 映射版本、缺失字段标注 | B1 | 离线：真实样本 226 条全部映射；缺失字段为 null；异常记录拒收 |
| **B3** 领域模型与持久化 | 建 Job/JobObservation 与业务库 | 新增 `business/model.py`、`business/schema.sql` | — | 新库 `data/business.sqlite3` | B2 | 离线：重复 id 只建一实体；每次观测独立；旧库只读 |
| **B4** 三态判定 | 标题/薪资/学历/经验规则 | 新增 `business/filters.py` | 旧 `filters` 规则 | 三态输出 | B2/B3 | 离线：符合/不符合/证据不足各有用例 |
| **B5** 查询 | 按来源/城市/时间/关键词查询 | 新增 `business/query.py` | — | 最小查询接口 | B3 | 集成：返回岗位+观测+执行+证据 |
| **B6** 报告 | 生成可追溯 Markdown | 新增 `business/report.py` | 旧 `report` 渲染 | 完整性声明 | B5 | 离线快照比对 |
| **B7** 端到端验收 | 真实 Flexport 受控执行 | 验收脚本 | 全部 | 验收记录 | B1–B6 | 真实：数量、映射、重复观测、追溯、报告 |

依赖是串行的：B1→B2→B3→B4→B5→B6→B7。B1 独立可先验收。

## 十一、测试与验收矩阵

| 类型 | 用例 | 数据 | 判据 |
|---|---|---|---|
| 离线 | 字段映射 | 已保存真实响应导出的 normalized 样本 | 226 条全部映射，字段与样本一致 |
| 离线 | 缺失字段 | 构造缺少 `location`/`content` 的记录 | 对应业务字段为 null，不推断 |
| 离线 | 重复 id | 同 id 两条 | 一实体两观测 |
| 离线 | 三态 | 标题/薪资/学历/经验各构造 | 三态分别命中 |
| 离线 | 拒收留痕 | 缺 id 记录 | Observation 记录拒收与原因码 |
| 集成 | 执行关联 | platform-data fixture 执行 | Job/Observation 带正确 `execution_id`/`evidence_id` |
| 集成 | 存储隔离 | 源码扫描 | 不出现 platform-data 内部路径与表名 |
| 真实 | Flexport 受控 | 单次 `jobs.list`（≥60 秒间隔） | 数量、映射、观测、追溯、报告一致 |

真实请求只在验收阶段执行一次，不进入自动化回归。

## 十二、未解决问题与风险

| 问题 | 影响 | 现状 |
|---|---|---|
| 无证据正文读取接口 | 无法在上层复核记录与原始响应的一一对应 | 【源码】已登记；阶段 B 只存引用 |
| Flexport 无薪资/经验/学历 | 三态判定多数落“证据不足” | 【只读实证】`jobs.list` 不含这些字段；需等 `jobs.detail` 或换来源 |
| 旧库与新库并存 | 查询需要明确数据来源 | 【建议】B 阶段只读旧库，不双写 |
| 城市解析依赖 8 个别名 | 非别名城市保留原文 | 【源码】`CITY_ALIASES` 仅 8 项 |
| `content` 体量 | JD 全文入库会显著增大 | 【未验证】226 条样本的实际体积需在 B2 测量 |
| 采样完整性 | 单次窗口可能不完整 | 【源码】`observed_scope.complete` 已提供判据 |

## 十三、明确不做

BOSS 实时采集、其他平台接入、新 Provider、AI 自主探索、Investigation/Plan/Round 实现、持续监控、公司实体归并、跨平台实体合并、全量历史迁移、旧 MCP 兼容层、新治理系统、重写整个 information-discovery。

## 十四、B1 实施记录

B1 已按授权范围实施：只读解析执行结果，不建业务库、不建 Job 表、不改旧模块。

### 14.1 修改文件清单

| 文件 | 类型 | 内容 |
|---|---|---|
| [upper/execution_read.py](../../upper/execution_read.py) | 新增 | `read_execution(store, execution_id)`：经 `api.inspect` 读取，产出接受/拒收记录、范围、计数与证据引用 |
| [tests/test_upper_read.py](../../tests/test_upper_read.py) | 新增 | 7 项夹具契约用例 + 1 项真实执行用例 |
| [upper/README.md](../../upper/README.md) | 修改 | 源码导航与读取限制 |
| 本设计文档 | 修改 | 补观测快照、唯一性幂等、映射版本追溯、不复制原文四条约束 |

### 14.2 接口调用与数据流

```
read_execution(store, execution_id)
  -> api.inspect(store, execution_id)
     -> observations[i] {row_index, record, validation, disposition, observed_at, evidence.evidence_id}
     -> evidence[] {evidence_id, kind, provenance, derived_from}
     -> status / reason / counts / requested|effective|observed_scope
  -> {accepted, rejected, sample, scope, counts, evidence}
```

读取结果只做三件事：按 `disposition` 分离接受与拒收、按 `evidence_id` 关联顶层证据、按 `status` 与 `counts` 判定样本状态（`all_accepted` / `partially_accepted` / `all_rejected` / `empty` / `unavailable`）。不解析 `artifact_path`，不读取 `response_body`，不假设 JSON 路径根。

### 14.3 测试结果

```powershell
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p test_upper_read.py
```

8 项全部通过：接受/拒收分离、确认空样本、全部拒收、范围与计数保留、证据关联、治理阻断无业务记录、内部隔离、真实执行读取。

### 14.4 真实 Flexport 样本读取结果

用已保存的执行 `9787518f78754e51b3df9ffce43c9143` 只读核对，未重新发起请求：

| 项 | 结果 |
|---|---|
| 状态 | `completed`，模式 `live`，契约版本 `0.1` |
| 计数 | `observed=226`、`accepted=226`、`rejected=0` |
| 样本状态 | `all_accepted` |
| 采样范围 | `window=jobs.list`、`record_count=226`、`complete=true`、`declared_total=226` |
| normalized 字段 | `id`（整数 8009198）、`title`、`location`（对象 `{"name": ...}`）、`absolute_url`、`content`（转义 HTML）、`company_name` |
| 证据 | `origin_raw`（`source_http`）与 `normalized`（`derived`），后者 `derived_from` 指向前者 |

### 14.5 遗留问题

| 问题 | 影响 | 下一步 |
|---|---|---|
| 无证据正文读取接口 | 无法在上层复核记录与原始响应的一一对应 | 阶段 C 需要时评估最小扩展；B1 只存引用 |
| normalized 形状随 Provider 不同 | 业务映射必须逐来源处理 | B2 按 `flexport-v1` 映射，不假设通用形状 |
| `content` 为转义 HTML | 直接入库不可读 | B2 复用 `description()` 还原 |
| 真实执行样本依赖本机状态目录 | 用例在缺少样本时跳过 | 说明写在用例里，不伪造数据 |

## 十五、B2 实施记录

B2 已按授权范围实施：只做 Flexport 字段映射，未建业务库、未建 Job/JobObservation 表、未做查询与报告。

### 15.1 新增与修改文件

| 文件 | 类型 | 内容 |
|---|---|---|
| [upper/flexport.py](../../upper/flexport.py) | 新增 | `flexport-v1` 映射：`map_record` 单条映射、`map_execution` 整次汇总 |
| [tests/test_upper_flexport.py](../../tests/test_upper_flexport.py) | 新增 | 14 项离线用例 + 1 项真实样本统计用例 |
| [upper/README.md](../../upper/README.md) | 修改 | 源码导航与反向依赖说明 |
| 本设计文档 | 修改 | 本文 |

### 15.2 字段映射表（flexport-v1）

| normalized | 业务字段 | 规则 | 失败处理 |
|---|---|---|---|
| `id` | `source_job_id` | 整数转字符串；纯数字字符串原样；拒绝布尔与浮点 | 整条 `invalid_record_id` |
| `title` | `title` | 去首尾空白，不解析、不推断 | 空则整条 `invalid_title` |
| `location.name` | `location_text` | 保留原文 | 缺失记 `location_missing` / `location_name_missing` |
| `location.name` | `city` | 复用 `city_names()`：按分号与首个逗号切分，命中 8 个别名转中文 | 无法解析记 `city_unrecognized`，不丢岗位 |
| `absolute_url` | `job_url` | https + 主机白名单 + `/flexport/jobs/[0-9]+`，统一到 `job-boards.greenhouse.io` | 无效记 `job_url_invalid`，字段置 null |
| `content` | `jd_text` | 复用 `description()`：实体还原再去标签，保留段落换行 | 缺失 `jd_missing`、空白 `jd_empty` |
| `company_name` | `company_name` | 去首尾空白 | 缺失置 null |
| 未提供 | `salary` / `experience` / `education` | 恒为 null | 不推断 |

### 15.3 调用方式

```python
from platform_data import api
from upper.execution_read import read_execution
from upper.flexport import map_execution

store = api.open_store(state_path)
execution = read_execution(store, execution_id)
mapped = map_execution(execution)
mapped["records"][0]["job"]      # 业务字段
mapped["failures"]               # 整条无法映射的记录
mapped["stats"]                  # 汇总统计
```

`map_record` 服务单条记录，`map_execution` 只做遍历与统计，不引入注册表或仓储抽象。

### 15.4 复用的旧代码

| 复用项 | 位置 | 说明 |
|---|---|---|
| JD 去标签与实体还原 | [greenhouse.py](../../discovery/greenhouse.py#L40-L54) `description()` | 直接导入；纯函数，无网络副作用 |
| 城市别名与拆分 | [greenhouse.py](../../discovery/greenhouse.py#L14-L15)、`city_names()` | 直接导入 |
| 链接白名单规则 | [jobs.py](../../discovery/jobs.py#L60-L75) `canonical_url` 的 greenhouse 分支 | **未导入**：该模块会连带加载全部旧适配器与 `store`；在 `upper/flexport.py` 内按其规则实现同一判据 |

反向依赖已记入 [upper/README.md](../../upper/README.md#已知限制与暂缓工作)：旧执行器退役时需把这两个纯函数迁入 `upper/`。

### 15.5 真实样本映射统计

用 B1 已验证的执行 `9787518f78754e51b3df9ffce43c9143` 只读映射，未重新发起请求：

| 指标 | 结果 |
|---|---|
| 接受记录 | 226 |
| 成功映射 | 226 |
| 映射失败 | 0 |
| 唯一来源 ID | 226（重复 0） |
| 城市解析成功 | 226（其中别名转换 0，均为原文首段） |
| 城市无法解析 | 0 |
| 有效链接 | 226 |
| 无效链接 | 0 |
| 空 JD | 0 |
| 关键字段缺失 | 无 |
| 诊断 | 226 条 `city_not_in_alias_table` |

样例：`source_job_id="8009198"`、`title="Account Executive"`、`location_text="Atlanta, Georgia, United States"`、`city="Atlanta"`、`job_url="https://job-boards.greenhouse.io/flexport/jobs/8009198"`、JD 由 7801 字符还原为 5158 字符、33 行。

### 15.6 异常数据处理

| 情况 | 结果 |
|---|---|
| ID 缺失 / 布尔 / 浮点 / 非数字 | 整条 `invalid_record_id` |
| 标题空或非文本 | 整条 `invalid_title` |
| 记录不是对象 | 整条 `invalid_record` |
| 地点缺失 / 名称为空 / 形状异常 | 保留岗位，字段置 null 并记诊断 |
| 城市无法解析 | 保留岗位，`city=null` |
| 链接缺失 / 协议错 / 主机非白名单 / 路径不符 | 保留岗位，`job_url=null` 并记诊断 |
| JD 缺失 / 空白 | `jd_text` 为 `null` / 空串，其他字段不受影响 |
| 整次执行内重复 ID | 计入 `duplicate_ids`，不静默丢弃 |

### 15.7 自动化测试

```powershell
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p test_upper_flexport.py
```

15 项通过（14 项离线 + 1 项真实样本），无跳过。全量回归 `discover -s tests` 85 项通过；文档、任务、Note 门禁通过。

阶段 A 的 A-08/A-10/A-12 用例随本阶段调整：Provider 与治理隔离仍扫描全部 `upper/*.py`；“不引入业务模型”只扫描阶段 A 的 `handle.py` 与 `execution_read.py`，因为 `company_name` 等业务字段从 B2 起按设计出现在来源映射模块。

### 15.8 尚未解决

| 问题 | 影响 | 下一步 |
|---|---|---|
| 城市别名表只有 8 个中国城市 | 海外办公地点只能保留原文首段，全部带 `city_not_in_alias_table` | 需要城市目录时再扩展，不在 B2 猜测 |
| 复用 `discovery.greenhouse` 形成反向依赖 | 旧执行器退役会打断 `upper` | 退役时把纯函数迁入 `upper/` |
| 没有薪资、经验、学历 | 三态筛选多数会落“证据不足” | 需 `jobs.detail` 或换来源，属后续阶段 |
| JD 体量 | 226 条 JD 全文入库需评估体积 | B3 建表时测量 |

## 十六、B3 实施记录

B3 已按授权范围实施：建立独立业务库与三个领域表，实现单事务导入；未做查询、筛选、报告与实体归并。

### 16.1 新增与修改文件

| 文件 | 类型 | 内容 |
|---|---|---|
| [upper/business.py](../../upper/business.py) | 新增 | 库结构版本、`open_business`、`find_job`、`import_execution` |
| [upper/business_schema.sql](../../upper/business_schema.sql) | 新增 | 三张表与四个索引，`user_version = 1` |
| [tests/test_upper_business.py](../../tests/test_upper_business.py) | 新增 | 20 项离线用例 + 1 项真实样本用例 |
| [upper/README.md](../../upper/README.md) | 修改 | 业务库位置与源码导航 |
| 本设计文档 | 修改 | 本文 |

### 16.2 数据库结构

库文件 `data/business.sqlite3`，与 `data/discovery.sqlite3`、`~/.platform-data` 相互独立；打开时开启外键并校验 `user_version`，未知版本拒绝打开。

| 表 | 唯一约束 | 关键列 | 索引 |
|---|---|---|---|
| `job` | `(source, source_job_id)` | 当前字段快照、`mapping_version`、`current_observed_at`、`created_at`、`updated_at` | `(source, current_observed_at)` |
| `job_observation` | `(source, execution_id, record_index)` | `job_id` 外键、`evidence_id`、`observed_at`、`snapshot_json`、`diagnostics_json`、`imported_at` | `(job_id, observed_at)`、`(source, execution_id)` |
| `job_import` | `(source, execution_id)` | `execution_status`、`sample_status`、三种范围 JSON、`counts_json`、`mapping_issues_json` | `(source, imported_at)` |

JD 全文不建普通索引，也不截断；`salary` / `experience` / `education` 保留列但当前来源恒为 NULL。

### 16.3 导入流程与事务

```text
Execution ID -> read_execution() -> map_execution()
             -> BEGIN IMMEDIATE
                -> JobImport（已存在则直接返回 already_imported）
                -> 每条记录：Job 新建/更新 -> JobObservation 插入
             -> COMMIT（异常回滚）
```

- 一次执行只开一个事务，不做逐条提交后拼接。
- `job_import` 的唯一约束是幂等入口：先查后写，重复导入返回 `already_imported` 且不写任何行。
- 中途异常整体回滚；回滚后重新导入得到 `imported`。
- 映射失败的记录只进 `mapping_issues_json`，不产生岗位。

### 16.4 幂等与最新状态

| 场景 | 行为 |
|---|---|
| 同一 Execution 重复导入 | 返回 `already_imported`，不新增岗位、观测或导入记录 |
| 不同 Execution 同一岗位 | 复用 Job，新增 Observation |
| 同一 Execution 内重复岗位 ID | 只建一个 Job，每条记录各插一条 Observation，并记 `duplicate_in_execution` |
| 新观测更晚 | 整份快照覆盖 Job 当前字段，并更新 `current_observed_at` / `updated_at` |
| 新观测更早或同一时刻 | 只写历史 Observation，不覆盖 Job |
| 新快照缺字段 | 当前值置 NULL，保证 Job 始终等于某一次完整快照，不拼接不同时间 |

### 16.5 226 条真实样本验收

只读使用执行 `9787518f78754e51b3df9ffce43c9143`，未重新请求 Flexport：

| 项 | 结果 |
|---|---|
| 导入状态 | `imported` |
| Job / JobObservation / JobImport | 226 / 226 / 1 |
| 唯一来源岗位 ID | 226 |
| 映射失败 | 0 |
| 无 Evidence 引用的观测 | 0 |
| 快照可独立读取 | 通过（首条 `source_job_id=8009198`、`city=Atlanta`） |
| 第二次导入 | `already_imported`，观测数仍为 226 |

正文与体积统计：

| 指标 | 数值 |
|---|---|
| JD 最短 / 中位 / 平均 / 最长 | 4125 / 5817.5 / 6080 / 16617 字符 |
| JD 总字符 | 1,374,014 |
| 不同城市文本 | 55 |
| 空 JD | 0 |
| 业务库文件 | 3,407,872 字节（约 3.25 MiB） |

### 16.6 自动化测试

```powershell
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p test_upper_business.py
```

21 项通过（20 项离线 + 1 项真实样本），连续两次运行稳定。全量回归 106 项通过；文档、任务与 Note 门禁通过。

覆盖：结构与外键、长正文不截断、快照完整、三种幂等、新旧与同刻观测、历史不可变、缺失字段置空、全部拒收/确认空/映射失败、中途异常回滚与重试、证据可追溯。

阶段 A 的 A-07 用例随本阶段收窄：只有 `upper/business.py` 允许直连 SQLite（它写自己的业务库），其余模块仍禁止；同时断言业务库不指向 `.platform-data`。

### 16.7 遗留问题

| 问题 | 影响 | 下一步 |
|---|---|---|
| 无业务查询接口 | 目前只能直接读库 | B5 实现最小查询 |
| 观测只有 `record_index`，没有原始记录定位 | 已足够追到证据，但不含 `artifact_path` | 按设计不解析内部路径 |
| 城市为来源文本 | 55 个不同城市文本，未做标准化 | 需要城市目录时再评估 |
| JD 全文入库 | 226 条约 1.37M 字符 | 后续按需评估压缩或分表 |
| 旧 `discovery.sqlite3` 未迁移 | 两库并存、互不双写 | 按方案 B 只读保留 |

## 十七、B4 三态判定方案

阶段 B4 只做方案设计。目标是把“用户提出的招聘条件”变成可靠、可解释、可追溯的判定，采用 `MATCH` / `MISMATCH` / `UNVERIFIED` 三态，且**缺失证据不等于不符合**。

### 17.1 存量代码审计

| 位置 | 实际实现 | 结论 |
|---|---|---|
| [filters.py](../../discovery/filters.py#L69-L77) `salary_matches` | 区间相交：`minimum <= max` 且 `maximum >= min`；无法解析返回 `None` | 纯函数，直接复用 |
| [filters.py](../../discovery/filters.py#L80-L86) `education_matches` | 岗位要求等级 `<=` 用户可接受上限；不识别返回 `None` | 纯函数，直接复用（注意是“上限”语义） |
| [filters.py](../../discovery/filters.py#L89-L108) `experience_matches` | 区间 + “以上/以下/以内”“应届”特例；无法解析返回 `None` | 纯函数，直接复用 |
| [filters.py](../../discovery/filters.py#L35-L46) `title_matches` | 词边界：`Java` 不误配 `JavaScript` | 纯函数，直接复用；**入参为 None 会抛 TypeError**，新模块须先判空 |
| [filters.py](../../discovery/filters.py#L49-L66) `monthly_salary_range` | K/千/万/元换算与 `·15薪` 兼容，统一到千元 | 纯函数，直接复用 |
| [filters.py](../../discovery/filters.py#L111-L125) `rejection` | 汇总成 `filter_mismatch` / `filter_unverified` 字符串 | **只复用语义，不复用函数**：它丢弃逐条明细，无法回答“哪个字段、取什么值、为什么” |
| [jobs.py](../../discovery/jobs.py#L206-L212) 调用点 | 判定后直接丢弃 `normalized`，只留处置字符串 | 说明旧链路没有判定追溯能力 |
| [contracts/discovery-task.schema.json](../../contracts/discovery-task.schema.json#L68-L97) | 四个硬条件：`titleAny`、`monthlySalaryK`、`maxRequiredEducation`、`experienceYears` | 条件形状已有契约与测试，**沿用它**，不新造 DSL |
| [greenhouse.py](../../discovery/greenhouse.py#L57-L59) `city_names` | 从地点文本取城市并转中文别名 | B2 已复用为 `city_text`；B4 的城市条件只比较该字段 |
| [upper/business_schema.sql](../../upper/business_schema.sql) | `job_observation.snapshot_json` 保存每次观测的完整业务快照 | 判定输入的唯一来源 |

【源码】旧条件集合没有城市条件：城市在 `normalize_job` 阶段就以 `missing_city` / `other_city` 拒收。B4 的城市判定因此是**新增**的可选条件，只比较 B2 已提取的 `city_text`，不重新解析地点。

### 17.2 条件模型

| 类别 | 用途 | 是否拒绝岗位 | 归属阶段 |
|---|---|---|---|
| 搜索关键词 | 发现候选岗位（“Java 开发”） | 否 | B5 采集侧 |
| 硬条件 | 用户明确要求满足的条件 | 是（有证据时） | **B4** |
| 偏好 | 排序或提示，如公司规模 | 否 | B5/B6 |

【建议】B4 的输入只有硬条件，形状沿用旧契约，避免新 DSL：

```json
{
  "titleAny": ["java", "golang"],
  "monthlySalaryK": {"min": 20, "max": 40},
  "maxRequiredEducation": "本科",
  "experienceYears": 3,
  "cities": ["上海", "上海"]
}
```

- 各键可选，至少一个；未知键直接拒绝（不做静默忽略）。
- `monthlySalaryK` 单位千元，边界取“区间相交”。
- `maxRequiredEducation` 是**用户可接受的上限**，不是岗位最低要求。
- `cities` 为新增可选条件，按 `city_text` 归一比较（去空白、大小写不敏感、别名转中文）。

### 17.3 单项判定规则

| 条件 | 取值 | 单位与边界 | 缺失 | 异常 |
|---|---|---|---|---|
| `titleAny` | `title` | 词边界匹配任一短语 | 标题为空 → `UNVERIFIED` | 非字符串 → `UNVERIFIED` |
| `monthlySalaryK` | `salary` | 千元；闭区间相交 | 为 null → `UNVERIFIED` | 无法解析 → `UNVERIFIED` |
| `maxRequiredEducation` | `education` | 等级 0–5；“不限”视为满足 | 为 null → `UNVERIFIED` | 未登记学历 → `UNVERIFIED` |
| `experienceYears` | `experience` | 年；含边界；“应届”仅当 0 年 | 为 null → `UNVERIFIED` | 无法解析 → `UNVERIFIED` |
| `cities` | `city_text` | 归一后全等 | 为 null → `UNVERIFIED` | 非字符串 → `UNVERIFIED` |

【源码】Flexport 当前不提供薪资、学历、经验（B2 恒为 null），因此这三个条件对 226 条真实样本**全部**为 `UNVERIFIED`——这正是三态模型要表达的事实，不能降级为 `MISMATCH`。

### 17.4 三态与组合规则

| 场景 | 结果 | 理由码 |
|---|---|---|
| 任一条件 `MISMATCH` | `MISMATCH` | `condition_mismatch` |
| 无 `MISMATCH`，任一 `UNVERIFIED` | `UNVERIFIED` | `condition_unverified` |
| 全部 `MATCH` | `MATCH` | `all_matched` |
| 没有任何条件 | `UNVERIFIED` | `no_conditions` |

- 硬条件之间是 AND；`MISMATCH` 优先于 `UNVERIFIED`（旧 `rejection` 的 `False` 优先语义一致）。
- **OR 不在 B4 实现**：现有契约只有 AND；需要时以“条件组列表”扩展，属后续阶段。
- “无条件”返回 `UNVERIFIED` 而不是 `MATCH`，因为没有任何证据支持“符合”；B5 展示时必须标注“未筛选”。

### 17.5 历史快照与追溯

判定输入是 `job_observation.snapshot_json` 解析出的快照，**不是** `job` 的当前字段。理由：Job 会被更晚的观测覆盖，用当前值判定会把历史结论改写成今天的事实。

每条判定结果至少带：`observation_id`、`rules_version`、条件原文、逐条 `{field, expected, actual, state, reason}`、整体状态与理由码。历史字段变化后，同一 Observation 的判定输入不变，因此可复现。

### 17.6 判定结果是否落库

| 方案 | 复杂度 | 可追溯性 | 变化分析 |
|---|---|---|---|
| A 查询时即时计算 | 无 DDL，无新增表 | 由快照 + `rules_version` + 条件原文保证可复现 | 每次按当前规则重算 |
| B 保存判定结果 | 新增 `job_judgement` 表与 `user_version` 升级 | 保留历史判定与当时规则 | 可比较“条件变化后结果如何变化” |

【建议】**采用 A**，B4 不改 B3 的库结构。依据：B4 还没有需要历史判定的消费方；落库会产生无界增长；规则版本变化后旧判定反而需要迁移。可复现性由快照 + 规则版本 + 条件原文满足；若 B6 报告确实需要“判定历史”，再以**新增表**方式升级到 `user_version = 2`，不影响既有行。

### 17.7 模块接口建议

```python
# upper/conditions.py
RULES_VERSION = "conditions-v1"

def judge(snapshot, conditions, *, observation_id=None):
    """对一份业务快照按硬条件判定，返回三态结果与逐条依据。"""

def judge_observation(observation_row, conditions):
    """从 Observation 行读取 snapshot_json 后判定；B5 直接调用。"""
```

边界：不读 `job` 表、不访问 platform-data、不做报告与排序、不修改快照、不引入规则引擎。

### 17.8 测试矩阵

| 编号 | 用例 | 数据 |
|---|---|---|
| T1 | 三种单项结果 | 标题命中 / 不命中 / 缺失 |
| T2 | 字段缺失与异常类型 | `salary=None`、`title=123`、未知条件键 |
| T3 | 薪资边界 | `20-30K` 对 `{"min": 20}`、`30`、`31` |
| T4 | 学历边界 | 大专/本科/硕士 对 `"本科"`；未登记学历 |
| T5 | 经验边界 | `3-5年`、`3年以上`、`应届` 对 `3` / `0` |
| T6 | 多条件组合 | 命中 + 不符合、命中 + 无法验证、全部命中 |
| T7 | 关键词与硬条件区别 | 搜索词不参与判定 |
| T8 | 多来源字段缺失差异 | Flexport 三条条件恒 `UNVERIFIED` |
| T9 | 用历史快照而非当前值 | 两次观测标题不同，分别判定 |
| T10 | 可追溯与可复现 | 结果含 observation、条件、字段值、规则版本；重复调用一致 |

全部使用本地夹具与 B3 已有真实样本，不发起真实请求。

### 17.9 风险与未决

| 风险 | 影响 | 处理 |
|---|---|---|
| `title_matches(None)` 抛 `TypeError` | 缺标题时判定崩溃 | 新模块先判空，不直接透传 |
| 学历条件语义易误读 | 把“上限”当“最低要求” | 文档与理由码写明 |
| 规则版本变化 | 旧结论无法原样重算 | 结果带 `rules_version`；需要历史判定时再落库 |
| 城市条件无旧实现可依 | 归一规则需自定 | 只做全等比较，不做地理推断 |
| 无持久化 | 无法直接回答“上次为何不符合” | 记录条件原文；B6 需要时新增表 |

## 十八、B4 实施记录

B4 已按授权范围实施：只新增一个判定模块与一套测试，未改数据库、未改 B1–B3 契约、未进入 B5。

### 18.1 新增与修改文件

| 文件 | 类型 | 内容 |
|---|---|---|
| [upper/conditions.py](../../upper/conditions.py) | 新增 | `RULES_VERSION`、`judge`、`judge_observation` 与条件校验 |
| [tests/test_upper_conditions.py](../../tests/test_upper_conditions.py) | 新增 | T1–T10 与补充用例，共 26 项 |
| [upper/README.md](../../upper/README.md) | 修改 | 源码导航与复用说明 |
| 本设计文档 | 修改 | 本文 |

### 18.2 两个语义问题的处理依据

**薪资区间。** 旧 `salary_matches` 是布尔“相交”，会把“完全满足”和“部分重叠”算成同一结果，不能直接作为三态结论（[filters.py](../../discovery/filters.py#L69-L77)）。B4 只复用它的区间解析 `monthly_salary_range`，再按区间关系判定：

| 关系 | 状态 |
|---|---|
| 岗位区间完全落在要求区间内 | `MATCH` |
| 两区间完全不相交 | `MISMATCH` |
| 部分重叠 | `UNVERIFIED` |
| 缺失或无法解析 | `UNVERIFIED` |

实测：要求 `min=20` 时，`25-30K` → `MATCH`、`12-18K` → `MISMATCH`、`12-24K` → `UNVERIFIED`。结果保留原文与解析出的 `{minimum, maximum}`。

**经验方向。** 以下语义来自子系统页，不是推断（[信息发现.md](../../docs/subsystems/信息发现.md#调用约束与恢复) 第 32 行）：`experienceYears` 是**给定年数**，条件是“给定年数落在原文的经验区间内，或原文明确不限；应届标签按零年经验处理”。即“求职者经验是否满足岗位要求”，不是“岗位要求是否高于某条线”。

| 岗位原文 | `experienceYears=3` | 状态 |
|---|---|---|
| `3-5年` | 落在区间 | `MATCH` |
| `3-5年` | 低于下界/高于上界 | `MISMATCH` |
| `3年以上` | 3 满足 | `MATCH` |
| `经验不限` | 任意 | `MATCH` |
| `应届` | 0 → 符合；1 → 不符合 | 按零年处理 |
| 无法解析 | — | `UNVERIFIED` |

**残留歧义（需维护者确认）**：该语义是“求职者是否够格”，与“岗位是否至少要求 N 年”不是同一判断；例如岗位写 `5-7年`、用户 3 年，按现语义为 `MISMATCH`。B4 保持旧契约方向，未擅自改变；若业务要的是后者，需要新的条件键而不是改这个键的含义。

### 18.3 旧函数复用情况

| 旧函数 | 处理 | 说明 |
|---|---|---|
| `monthly_salary_range` | 直接复用 | 负责单位换算与区间解析 |
| `education_matches` | 直接复用 | 返回 `True/False/None`，可直接映射三态 |
| `experience_matches` | 直接复用 | 同上；“应届”“不限”等特例沿用旧实现 |
| `title_matches` | 复用并前置判空 | 旧实现对 `None` 抛 `TypeError`，新模块先判空再调用 |
| `salary_matches` | **不复用** | 布尔“相交”无法区分完全满足与部分重叠 |
| `rejection` | **不复用** | 只返回处置字符串，没有逐条依据 |
| `normalize_filters` | 复用 | 标题短语归一 |

未修改 `discovery/filters.py`。城市比较基于 B3 实际保存的快照字段 `city`（不是数据库列名 `city_text`），并用同一张 `CITY_ALIASES` 做别名归一。

### 18.4 判定语义

| 项 | 规则 |
|---|---|
| 单项结果 | `{field, condition, expected, actual, state, reason}` |
| 组合 | 硬条件 AND；任一 `MISMATCH` → 整体 `MISMATCH`；否则任一 `UNVERIFIED` → 整体 `UNVERIFIED`；全 `MATCH` → 整体 `MATCH` |
| 无条件 | `UNVERIFIED` + `no_conditions`（不是 `MATCH`） |
| 未知条件键 | 抛 `ValueError`，不静默忽略 |
| 异常参数 | 非列表、空元素、重复元素、非正数、`min > max`、布尔冒充数字、未登记学历、负年限均拒绝 |
| 空白值 | 按缺失处理 → `UNVERIFIED` |

### 18.5 追溯与可复现

判定只接受 `job_observation.snapshot_json`（经 `judge_observation`），不读 `job` 当前字段。结果含 `observation_id`、`rules_version = conditions-v1`、条件原文、逐条实际值与理由码。同一 Observation + 同一条件 + 同一规则版本，重复判定结果完全相同（测试用序列化比对）。

不新增表、不改 `business_schema.sql`、不升级 `user_version`、不写回 Job 或 Observation。

### 18.6 测试结果

```powershell
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p test_upper_conditions.py
```

26 项通过，覆盖 T1–T10 与补充用例：标题三态与词边界、薪资四态与单位/边界、学历层级、经验特例、城市别名、AND 组合、`MISMATCH` 优先、无条件、Flexport 三字段缺失、非法条件与参数、空白值、历史快照独立判定、同一观测换条件重算、可复现与追溯字段。

| 套件 | 结果 |
|---|---|
| 上层 `discover -s tests` | 132 项通过 |
| platform-data `discover -s platform-data/tests` | 152 项通过（5 跳过） |
| 文档 / 任务 / Note 门禁 | 全部退出 0 |

### 18.7 遗留问题

| 问题 | 影响 | 下一步 |
|---|---|---|
| 经验语义是“求职者是否够格” | 与“岗位至少要求 N 年”结果不同 | 需维护者确认；要后者应新增条件键 |
| 判定结果不落库 | 无法直接回答“上次为何不符合” | B6 需要时以新增表升级 `user_version = 2` |
| 只有 AND | 不支持“或”条件 | 需要时以条件组列表扩展 |
| 薪资单位依赖旧解析 | 周期不明的报价判为无法验证 | 保持旧语义，不新增猜测 |
| 城市只做文本全等 | 不做地理归属推断 | 需要城市目录时再评估 |

**B4 完成，等待验收。不进入 B5。**





