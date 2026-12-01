# 架构与来源

## 主流程

Next.js 工作台向 FastAPI 提交商品与日期，后端调用政策匹配、覆盖检查、税费、利润和情景服务。金额使用 Decimal 与分币舍入。证据包记录输入、规则版本、适用状态、公式和输出。

可选 PostgreSQL 支持商品版本、历史、角色权限、政策资料与 AI 队列，需要迁移、运行账号和后台进程。它与默认无数据库模拟模式有不同安装要求。

## 与 WeaveAI 2.0 的关系

项目保留 [WeaveAI 2.0](https://github.com/UnknowTT16/WeaveAI_2.0_MutilAgent) 的趋势、竞品、法规、社媒 Agent、Supervisor 编排、辩论、SSE 与报告相关实现。

HAVEN 的商品决策位于 `routers/v3/`、`domain/trade/` 和相关 `services/`；市场洞察对照位于 `routers/v2/` 与市场 Agent 模块。展示时应交代继承部分与扩展方向，不将保留的上游代码表述为全部独立原创。

## 接口

| 路径 | 用途 |
| --- | --- |
| `/health` | 进程存活 |
| `/capabilities` | 模式、数据来源与能力 |
| `/api/v3/trade/policies` | 适用政策 |
| `/api/v3/trade/calculate` | 商品测算 |
| `/api/v3/trade/scenarios` | 定价情景 |
| `/api/v3/trade/workspace/...` | 需配置的持久工作区 |
| `/api/v2/market-insight/...` | 市场洞察 |

字段以 `/docs` 和仓库 schema 为准。
