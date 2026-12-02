# HAVEN Trade AI

**面向跨境电商的政策证据、税费测算与商品利润情景工作台。**

HAVEN 把商品信息、版本化政策、税费计算和定价情景放在同一条可追溯流程中，帮助使用者回答：政策变化影响哪件商品、单件贡献利润如何变化、不同加价方案有什么差别。

当前为研究与演示阶段的 MVP。默认提供**无需模型密钥、无需数据库的模拟演示**；真实政策规则、模型效果和公网试用需分别验收。

[快速启动](#快速启动) · [演示操作说明](https://github.com/lix935099-coder/HAVEN-Trade-AI/blob/main/docs/DEMO.md) · [功能与边界](docs/STATUS.md) · [技术架构](docs/ARCHITECTURE.md) · [开发指南](CONTRIBUTING.md)

## 可以做什么

| 能力 | 用途 |
| --- | --- |
| 商品测算 | 输入售价、成本、物流、市场、日期及 HS 候选，逐项查看税费和单件贡献利润 |
| 政策覆盖检查 | 检查来源、有效期、规则冲突与缺口；信息不足时阻断完整测算 |
| 情景比较 | 比较新增税费全额加价、部分加价、卖家承担及维持原贡献利润 |
| 证据导出 | 导出同次测算的 JSON、HTML、ZIP，保留输入、规则版本与计算过程 |
| 持久工作区 | 配置 PostgreSQL 后保存商品版本、复核任务、分析历史与账号权限 |
| 市场洞察 | 多 Agent 采集、辩论与综合报告流程；调用模型需自行配置 |

目前商品测算主要覆盖中国原产、直邮至美国或德国的演示场景。其他市场、平台仓、海外仓与实时正式税费不应从演示样例外推。

## 工作流程

```mermaid
flowchart LR
    A[商品与成本输入] --> B[匹配日期与政策版本]
    B --> C{覆盖完整且规则可用?}
    C -->|是| D[确定性税费与贡献利润计算]
    C -->|否| E[显示缺口并提交人工复核]
    D --> F[比较定价情景]
    F --> G[导出同一快照的证据包]
```

AI 用于资料分析与解释；税费、金额舍入和利润由独立计算逻辑处理。正式规则的核查与发布保留人工环节。

## 快速启动

需要 Python 3.11 或以上、Node.js 20 或以上。先完成下面的目录准备，再执行启动命令。

**先下载源码并进入正确目录**

1. 在本仓库页面点击 **Code → Download ZIP**，下载后完整解压。
2. 打开解压后的项目目录，确认同一层能看到 `backend`、`frontend` 和 `README.md`。
3. 在这个目录的文件管理器地址栏输入 `powershell` 并回车，打开终端一。
4. 先执行下面两行，结果都应为 `True`；如果是 `False`，先进入包含上述两个文件夹的目录。

```powershell
Test-Path .\backend\requirements.txt
Test-Path .\frontend\package.json
```

以下后端命令在该源码根目录执行。

**终端一：安装并启动模拟后端**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.scripts.demo_haven:app --host 127.0.0.1 --port 8000
```

**终端二：安装并启动前端**

保持终端一运行，再从同一个源码根目录打开另一个 PowerShell 窗口，执行：

```powershell
cd frontend
npm.cmd ci
Copy-Item .env.example .env.local
npm.cmd run dev
```

打开 [商品工作台](http://127.0.0.1:3000)；后端文档位于 [本机 OpenAPI](http://127.0.0.1:8000/docs)。在各终端按 `Ctrl+C` 停止服务。

macOS / Linux 使用 `python3 -m venv .venv`、`.venv/bin/python`、`npm` 和 `cp .env.example .env.local` 替换相应命令。首次安装需要联网下载依赖。

### 复现样例

1. 选择美国或德国的**虚构样例**，保留基准日 `2026-11-16`。
2. 点击测算，检查模拟数据提示、税费明细和贡献利润。
3. 在情景实验室设置假设变化，比较方案并导出证据包。

默认美国样例单件贡献利润为 `45.50 USD`，德国样例为 `47.00 EUR`。这些数字来自固定测试数据，不能作为真实税率或经营结论。演示记录保存在内存中，服务重启后清空。

### Docker 本机演示

安装 Docker Engine / Docker Desktop 与 Compose v2 后，在根目录执行：

```powershell
docker compose up --build
```

同样访问 `http://127.0.0.1:3000`。此配置仅用于本机模拟演示，不包含 PostgreSQL、HTTPS、公网账号隔离或真实 AI 凭据。详见 [安装与配置](docs/INSTALLATION.md)。

## 项目结构

```text
backend/
  agents/           市场洞察与贸易分析 Agent
  domain/trade/     金额、商品与政策领域对象
  services/         政策匹配、税费、利润、情景与工作区
  routers/v3/       HAVEN 接口
  routers/v2/       市场洞察接口（v2）
  database/         数据库客户端与迁移
  tests/            单元、接口、集成测试与虚构夹具
frontend/           Next.js / React 工作台
docs/               启动、演示、架构与功能状态
.github/workflows/  自动化测试与构建
```

技术栈：Next.js、React、FastAPI、Pydantic、PostgreSQL（可选）、LangGraph 与火山方舟（AI 功能）。

## 个人 AI 与搜索配置

登录持久工作区后，可在 **偏好设置 → AI 与搜索配置** 选择方舟 / DeepSeek 模型与方舟 / Firecrawl 搜索，测试连接、保存个人密钥或恢复部署默认。密钥由后端按账号加密保存。

适用于商品与政策分析及政策资料搜索；市场洞察仍使用部署配置。默认无数据库模拟模式需先配置并登录持久工作区。详情见 [个人配置说明](docs/PERSONAL_PROVIDERS.md)。

## 验证与开发

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest backend/tests/unit backend/tests/api -q
cd frontend
npm.cmd test
npm.cmd run build
```

数据库集成测试需要独立测试数据库。CI 配置用于后续提交验证，执行结果以 GitHub Actions 为准。

## 可选数据库的基础迁移

以下为确定性测算基础表的历史安装步骤；完整持久工作区还需迁移 007–015、独立运行账号与初始化配置，见安装说明。默认模拟演示可跳过本节。

### 新建数据库初始化

准备独立测试数据库，用具备相应权限的迁移账号按顺序应用：

```text
001_initial_schema.sql
002_align_v2_schema.sql
003_update_views_and_functions.sql
004_phase3_evidence_memory.sql
005_phase4_tool_metrics.sql
006_haven_trade_ai.sql
```

文件位于 `backend/database/migrations/`。迁移 006 创建角色与受限表权限，需要有创建角色和管理表的权限。

### 已有 v2 数据库升级

核对迁移记录，只执行尚未应用的迁移。已完成 001–005 时，不要重跑已应用的 001–005。通过 PostgreSQL 的 `PGHOST`、`PGPORT`、`PGDATABASE` 和 `PGUSER` 配置独立目标库及迁移账号后，在根目录运行：

```powershell
psql -v ON_ERROR_STOP=1 -f backend/database/migrations/006_haven_trade_ai.sql
```

### 基础测算角色

由数据库管理员为独立的后端登录角色授予基础测算成员权限，以下 `backend_login` 是占位符：

```sql
GRANT haven_trade_app TO backend_login;
```

该授权只涵盖迁移 006 的基础测算能力，不包含完整工作区的运行权限配置。

## 研究与使用边界

源码上传不等于在线服务部署。真实完整政策测算、模型调用效果、公网访问、持久化和账号隔离均需单独验证。项目目前用于研究和演示，输出保留人工复核入口。
