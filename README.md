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

需要 Python 3.11 或以上、Node.js 20 或以上；首次安装需要联网下载依赖。下面是 Windows PowerShell 的完整操作步骤。

### 1. 下载源码，在项目目录打开 PowerShell

1. 在仓库页面点击 **Code → Download ZIP**，下载后**完整解压**。
2. 打开解压后的项目文件夹，确认同一层能看到 `backend`、`frontend` 和 `README.md`。这层文件夹就是“源码根目录”。
3. 在该文件夹的文件管理器地址栏输入 `powershell`，按回车，打开**终端一**。
4. 先执行下面的目录检查，两项都应为 `True`：

```powershell
Get-Location
Test-Path .\backend\requirements.txt
Test-Path .\frontend\package.json
```

如果出现 `False`，先回到含有上述两个文件夹的目录再打开 PowerShell。目录检查通过后再执行安装。提示符显示 `PS C:\Users\你的用户名>` 时，需要先确认是否已经进入下载解压后的项目目录。

已有 PowerShell 窗口也可执行下面这条命令，按提示粘贴**自己电脑上**的源码根目录完整路径，再重新执行目录检查：

```powershell
Set-Location -LiteralPath (Read-Host '请输入包含 backend 和 frontend 的源码根目录完整路径')
```

### 2. 终端一：安装并启动模拟后端

保持当前位置在源码根目录，**逐条执行**；每条成功后再执行下一条：

```powershell
python --version
node --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.scripts.demo_haven:app --host 127.0.0.1 --port 8000
```

看到 `Application startup complete` 和 `Uvicorn running on http://127.0.0.1:8000` 后，保持终端一打开。安装失败时先处理报错，再启动后端；pip 的 `[notice] A new release of pip is available` 只是升级提示。

### 3. 终端二：安装并启动前端

**再次回到同一个源码根目录，在文件管理器地址栏输入 `powershell`，打开第二个窗口。** 第一个窗口继续运行后端。第二个窗口逐条执行：

```powershell
Test-Path .\frontend\package.json
Set-Location .\frontend
npm.cmd ci
if (-not (Test-Path .\.env.local)) { Copy-Item .\.env.example .\.env.local }
npm.cmd run dev -- --hostname 127.0.0.1 --port 3000
```

第一条应返回 `True`。看到前端 `Ready` 后，在**启动项目的这台电脑**打开 [商品工作台](http://127.0.0.1:3000)。后端文档位于 [本机 OpenAPI](http://127.0.0.1:8000/docs)。

`127.0.0.1` 指当前设备。演示期间保持前后端两个窗口运行；在手机、其他电脑或服务未启动时打开这个地址，不会打开这台电脑的工作台。

### 4. 演示前检查

可另开一个 PowerShell 执行以下只读检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/capabilities | Select-Object application_mode,policy_dataset
(Invoke-WebRequest http://127.0.0.1:3000 -UseBasicParsing).StatusCode
```

后端应返回 `status: healthy`，默认演示模式为 `demo`、数据来源为 `simulated`，前端应返回 `200`。随后按 [演示操作说明](docs/DEMO.md) 检查美国/德国样例和证据导出。

依赖已安装后，下次启动只需在源码根目录运行后端启动命令，再在另一个窗口进入 `frontend` 并运行前端启动命令。停止时在各自窗口按 `Ctrl+C`。

### 常见报错

| 报错或现象 | 处理 |
| --- | --- |
| `Could not open requirements file ... backend/requirements.txt` | 当前目录不对或源码尚未完整解压。返回步骤 1，确认两项路径检查均为 `True` |
| `No module named uvicorn` | 依赖尚未成功安装。回到源码根目录，用项目内的 `.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt` 安装后再启动 |
| 无法识别 `python` 或 `npm.cmd` | 确认 Python / Node.js 已安装并在新开的 PowerShell 中能输出版本 |
| 提示不能执行 `npm.ps1` | 按本页使用 `npm.cmd` |
| `address already in use` 或 `EADDRINUSE` | 检查是否已有项目窗口占用该端口，先在旧窗口按 `Ctrl+C`，再启动一次 |
| 网页打不开或后端离线 | 检查两个窗口是否仍在运行，并执行上面的演示前检查 |
| pip 显示升级 `[notice]` | 这是提示；是否成功应看有没有 `ERROR`，无需为此先升级 pip |

macOS / Linux 可将 `python -m venv .venv`、`.venv\Scripts\python.exe`、`npm.cmd` 和 `Copy-Item` 分别换为 `python3 -m venv .venv`、`.venv/bin/python`、`npm` 和 `cp`。完整配置与排错见 [安装说明](docs/INSTALLATION.md)。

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
