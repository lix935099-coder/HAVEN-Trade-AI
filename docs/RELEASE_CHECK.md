# 源码发布验证

整理日期：2026-12-01。以下为本次独立发布目录中的实际检查结果。

| 检查 | 结果 |
| --- | --- |
| 干净 Python 环境依赖检查 | `pip check` 通过 |
| 后端单元、接口、演示验收与政策覆盖集成测试 | 504 项通过 |
| 前端 Vitest | 17 个测试文件，124 项通过 |
| Next.js 生产构建 | 通过 |
| 独立进程 HTTP 演示检查 | 美国、德国、HS 缺失、VAT 处理缺失与 ZIP 导出通过 |
| 前端后端地址配置 | 本机与容器服务地址重写检查通过 |
| 发布范围与凭据模式扫描 | 排除依赖、运行环境、数据库与秘密配置；未发现所检查的常见凭据模式 |
| Markdown 本地链接、Python 语法和 JSON | 检查通过 |
| Docker / Compose | 配置结构静态检查通过；本机无 Docker 引擎，未执行镜像构建与容器联调 |

本机验证使用 Windows、Python 3.14.6、Node.js 24.15.0。GitHub CI 配置使用 Python 3.11 与 Node.js 20；远端结果以 Actions 的实际运行记录为准。

## 后端验证命令

```text
python -m pytest backend/tests/unit backend/tests/api backend/tests/integration/test_haven_acceptance.py backend/tests/integration/test_policy_coverage_3a.py -q
python backend/scripts/smoke_haven.py
```

完整数据库集成测试、真实联网模型、正式政策规则、对外账号隔离、备份恢复与公网服务不在本次源码发布验收范围。通过固定模拟夹具的测试不代表真实政策准确率或真实业务效果。当前仍有上游库与 Pydantic 配置形式的弃用提示，未影响上述检查。

## 本次整理修正

补齐公开项目文档、配置示例和 CI；使用原 Windows 依赖中的独立方舟运行时；修正 Docker 模拟入口和容器内后端地址；把历史虚构证据夹具纳入测试目录；让演示检查通过能力接口核对数据来源，避免依赖浏览器加载后的提示出现在初始 HTML 中。
