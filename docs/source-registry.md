# 招聘数据源登记

默认来源读取[数据源登记](../contracts/job-sources.json)，应用通过 Codex 注册的 2.0.0 stdio 命令启动服务。显式腾讯招聘入口使用[企业官网适配器](../discovery/tencent.py)。

| 来源 | 角色 | 地点证据 | 详情与限制 |
|---|---|---|---|
| BOSS 直聘 | 主要 | 搜索 `cityName`，公开列表 `address` | 已验证关键词列表和 JD。 |
| 猎聘 | 主要 | `address` | 列表常缺公司名，详情的公司简介可作为文本证据。 |
| 智联招聘 | 补充 | 搜索 `workCity`，公开列表 `address` | 上海搜索曾返回大量外地职位，必须本地过滤。 |
| 腾讯招聘 | 已暂停实时访问 | 历史列表 `LocationName` | 官网服务协议限制未经授权的程序化访问与数据获取。历史采样仍可查询，实时请求待核实授权。 [官网服务协议](https://careers.tencent.com/m/zh-cn/termsservice.html) |
| 百度社招 | 雇主官网补充 | 列表 `workPlace` | 查询官网的关键词首屏，列表提供职责、任职要求和两种原站日期。详情链接按官网前端使用 `postId`，已核对职位编号。 [原站](https://talent.baidu.com/jobs/social-list) · [列表解析参考](https://github.com/TongyiDai/career-ops-zh/blob/main/scripts/scan-domestic-jobs.mjs) |
| 追觅招聘（北森） | 雇主官网补充 | 官网上海城市筛选与列表 `LocNames` | 社招每页最多 20 条，支持指定原站页码。列表提供职责、任职要求及日期。职位详情使用原响应的 `Id` 生成，经原站页面核对。 [原站职位入口](https://dreame.zhiye.com/jobs) · [适配器依据](https://github.com/simonlin1212/Hiring-Radar/blob/dae32964f9c3b7289a85eac8693225e5248e7c82/parsers/beisen.py) |
| 零跑汽车（北森） | 雇主官网补充 | 官网杭州、上海城市代码与列表 `LocNames` | 杭州首批已实测，列表返回职责及任职要求。 [原站核验样本](https://leapmotor.zhiye.com/social/detail?jobAdId=ae989537-c26c-4cbf-b755-e9582f953b13) |
| 传音控股（北森） | 雇主官网补充 | 官网上海城市代码与列表 `LocNames` | 从 job_radar 候选发现此源，上海 AI 产品经理查询首批收录 10 条，均带职责及任职要求。 [原站招聘入口](https://transsion.zhiye.com/social/jobs) |
| 国金证券（北森） | 雇主官网补充 | 官网上海城市代码与列表 `LocNames` | 用 job_radar 的变化线索定位后，上海 AI 产品经理查询收录 2 条，均带职责、任职要求和原站日期。 [原站招聘入口](https://gjzq.zhiye.com/social/jobs) |
| 合合信息（北森） | 雇主官网补充 | 官网上海城市代码与列表 `LocNames` | 复用 job_radar 的企业入口登记，上海关键词样本核实 AI 产品经理 J14357 的原站职责及任职要求。 [原站社招入口](https://intsig.zhiye.com/social/jobs) |
| 紫光展锐（Hotjob） | 官网详情核验 | 详情 `workPlaceStr` | 通过已知职位 ID 核对标题、地点、投递标记和正文。详情请求使用共享账本。 [开源适配器依据](https://github.com/lijiaqi-AI-Product-Manager/job_radar/blob/main/src/jobradar/adapters/hotjob.py) |
| 地平线（Hotjob） | 官网详情核验 | 详情 `workPlaceStr` | 社招 Agent 产品经理在两个入口返回相同的职位标识、编号、主体、地点和正文。已核验的别名归并至地平线社招门户。 [原站社招入口](https://wecruit.hotjob.cn/SU64819a4f2f9d2433ba8b043a/pb/social.html) |
| 华泰证券招聘门户（Hotjob） | 官网详情核验 | 详情 `workPlaceStr` | FICC AI 产品经理已核验。详情 `company` 原样保存，样本值为固定收益部。报告用已登记的门户名称标识来源。 [原站社招入口](https://wecruit.hotjob.cn/SU6013d14e5d83dc11e4a8ae4d/pb/social.html) |
| MiQ Digital、Flexport（Greenhouse） | 雇主官网补充 | 职位 `location.name` | 一次读取单个公开招聘板及描述，由项目按标题关键词和职位地点筛选。保留原始 `first_published` 与 `updated_at`。 [官方列表契约](https://docs.greenhouse.io/job-board.html#list-jobs) · [openroles 适配器](https://github.com/aranculleton/openroles/blob/83e874de10a69a5486d0bf3e368229c7f5ad4b07/src/openroles/providers/greenhouse.py) |
| 月之暗面、智谱（Moka） | 雇主官网补充 | `locations` 内的明确城市或直辖市 | 一次读取公开列表的一页，每页最多 20 条。按标题和地点本地筛选，职位描述保留为正文。部分刊登没有地点或正文。 [月之暗面官网](https://careers.kimi.com/social) · [智谱官网](https://www.zhipuai.cn/zh/joinus) · [AILabsWatch 实现](https://github.com/iFurySt/AILabsWatch/blob/main/scripts/collect_jobs.py) |
| 商汤科技（飞书招聘） | 公开浏览器采样 | 卡片地点原文 | 上海过滤后的首屏已实测。列表 HTTP 接口返回 405，当前入口为已保存卡片的离线回放。捕获文件记录 `portal`、`city`、`pageTotal` 和 `jobs`，每张卡片保留 `id`、`url`、`title`、`location` 和可选 `description`。 [原站社招入口](https://sensetime.jobs.feishu.cn/exp/m/position/list) |

上游默认关键词聚合搜索缺少平台参数。前程无忧不进入本项目的职位处理和报告，但上游单次聚合可能访问它。显式公开列表只向所选页面发起请求。任一启用来源触发限制且无法单独排除时，暂停后续聚合。来源隔离规则见[调用约束与恢复](subsystems/信息发现.md#调用约束与恢复)。
