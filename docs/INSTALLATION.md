# 安装与配置

| 模式 | 数据库 | 模型密钥 | 数据 |
| --- | --- | --- | --- |
| 模拟演示，推荐首次运行 | 不需要 | 不需要 | 固定虚构政策与商品，重启清空记录 |
| 持久工作区 | PostgreSQL，需初始化与迁移 | 规则模式不需要；豆包模式需要 | 自行导入、核验并维护的数据 |
| 多 Agent 市场洞察 | 完整历史和导出能力需要 PostgreSQL | 需要方舟模型权限 | 用户请求与模型返回，来源需核验 |

## 模拟演示

先按 [README 的完整快速启动](../README.md#快速启动) 下载并完整解压源码，在含有 `backend`、`frontend` 的源码根目录打开 PowerShell，通过路径检查后再安装。后端使用 `backend.scripts.demo_haven:app`。前端从 `.env.example` 复制配置后使用 `http://127.0.0.1:8000` 作为浏览器访问的后端地址。

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/capabilities
```

`/health` 仅说明进程存活。数据来源、存储与 AI 配置查看 `/capabilities`，模型可用性以真实调用为准。前后端同时运行时，可以在根目录运行已有演示检查：

```powershell
.\.venv\Scripts\python.exe backend/scripts/smoke_haven.py
```

## 可选 AI

依赖使用独立的 [火山方舟运行时包](https://pypi.org/project/volcengine-ark-runtime/)，与源码包原有 Windows 依赖一致，避免安装不使用的全套云服务 SDK。它提供代码使用的 `volcenginesdkarkruntime` 导入。

将根目录 `.env.trade-ai.example` 复制为 `.env`，填写自己的 `ARK_API_KEY`。模型或推理接入点必须是账号已开通的配置；不要把密钥写入前端或 `NEXT_PUBLIC_` 变量。

完整贸易分析队列还需要数据库与后台进程 `python -m backend.scripts.run_trade_ai_worker`。单独配置密钥不会初始化账号、发布正式政策或自动完成效果验收。

## 持久工作区

源码不携带便携运行环境、本地管理员口令或原有数据库。`backend/scripts/setup_local_db.py` 与 `setup_workspace_runtime.py` 保留本机安装实现，使用前须阅读环境要求并准备独立本机数据库；不要直接用于共享或正式业务库。

迁移在 `backend/database/migrations/`。完整工作区依赖运行账号、复核账号、来源留档与后台进程配置。其本机代理还限定端口 `3017`，不能直接移作公网部署。默认模拟演示不要求安装该工作区。

## Docker

根目录 `compose.yaml` 构建模拟前后端。浏览器访问 `127.0.0.1:8000`，前端容器内部重写访问 `http://backend:8000`。服务仅绑定本机接口。

```powershell
docker compose config --quiet
docker compose up --build
docker compose down
```

公网部署需额外配置 HTTPS、认证、访问边界、调用限额、备份恢复并从外部验收。

## 排错

- `Could not open requirements file ... backend/requirements.txt`：先检查 `Get-Location`，并执行 `Test-Path .\backend\requirements.txt`。结果为 `False` 时，进入已解压源码的根目录再运行安装命令。
- `No module named uvicorn`：先让项目虚拟环境中的依赖安装成功，再启动后端。
- pip 的版本升级 `[notice]` 不是安装失败；判断失败应看 `ERROR`。
- 前后端需分别在两个 PowerShell 窗口运行；第二个窗口也须从源码根目录打开，再进入 `frontend`。

- 前端连接失败：检查端口、后端日志和 `frontend/.env.local`。修改前端配置后重启开发服务，生产模式需重新构建。
- 工作区未启用：模拟模式只提供商品样例、计算、情景和证据导出；持久面板另行配置。
- 找不到依赖目录：源码包需先安装依赖。
- 政策不是当天数据：演示固定使用测试基准日与虚构规则，用于复现计算链路。
