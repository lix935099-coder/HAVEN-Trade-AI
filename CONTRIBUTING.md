# 开发指南

先按 README 运行演示并安装开发依赖，再运行现有检查：

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/unit backend/tests/api -q
cd frontend
npm.cmd test
npm.cmd run build
```

数据库集成测试位于 `backend/tests/integration/`，只能对独立测试库执行。提交说明具体问题、行为变化和实际验证结果。

提交源码、测试、迁移和无凭据示例。密钥、数据库备份、口令、业务导出、运行环境与依赖不进入仓库。不要在 `NEXT_PUBLIC_` 变量存放秘密。

修改税费或利润时核对覆盖缺口、舍入、币种、版本和证据快照；演示与真实数据保持明确标识。
