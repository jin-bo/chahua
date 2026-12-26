# P23 Agentao 0.6.0 → 0.6.2 升级与公开接口迁移

> 状态：代码与自动化测试完成（2026-12-25）；未验项见 §5。不 bump `schema_version`。

## 1. 依赖

`agentao>=0.6.2,<0.7`。`uv.lock` 只有 agentao 一项变化。

0.7.0 已公告删除的是 `plan_session=` / `PlanSession` 与 `MemoryStore` 的长期记忆方法，chahua 都没用到。本次迁移到公开接口是为了少依赖内部结构，并修掉 §3 的残留；不是 0.7.0 的硬性前提。

## 2. 接口迁移

| 原写法 | 现写法 | 行为差异 |
|---|---|---|
| `permission_engine.set_mode` + `tool_runner.set_readonly_mode` | `agent.set_permission_mode()` | 无可见差异；多发的模式变更事件被 `ChahuaTransport` 丢弃。chahua 的白名单（不暴露 PLAN）保留 |
| `agent.tools.register()` ×10 | `agent.add_tool()` | 重名报错，不再静默覆盖 |
| `ThreadedMcpClientManager` + `mcp_manager=` | `mcp_registry=InMemoryMCPRegistry(...)` | 见 §3、§4 |

`memory_dir=` 在 P22 已经传入，无需改动。

## 3. 修复：关房后 MCP 进程残留

agentao 0.5.13（#449）起，`close()` 只释放自己创建的 manager，注入的归调用方。chahua 一直注入自建 manager，却只在连接失败时关它，于是升到 0.5.18 后，每次关房、切房、重建都会留下 MCP 子进程和连接线程。v0.1.13、v0.1.14 受影响。

升级前实测：`session.close()` 后 MCP 子进程仍存活，`chahua-mcp` 线程仍在。改为由 agentao 持有后，两者都退出。

## 4. 退役 `mcp_thread.py`

它存在的两个理由上游都已解决：manager 自带事件循环线程，可在 ws 事件循环内调用；`McpClient` 自己保证同一 task 进出连接栈。stdio 与 Streamable HTTP 都用真 `TeaGuest` 验过连接、调用、关闭。

随真 manager 而来的变化：

- 取消发言会一并取消进行中的 MCP 调用（此前要等它返回）。
- `"images"`、`"skills"`、`"refresh_tools"` 配置开始生效，默认都关闭。
- 上游会为声明了 resources 的 server 注册三个通用读取工具。它们恒为只读、不看 server `trust`，会绕过 P17 对 read-only 茶客的限制，故用 `disable_tools` 关闭，与升级前一致。

## 5. 验收

- 自动化：全量 1668 通过（`-W error::DeprecationWarning:agentao`）。
- 出包（macOS arm64，v0.1.15）：`check:bundle` 通过；包内 Python 跑 MCP / 契约 / 技能用例通过；`.app` 在全新数据目录启动并正常退出，无残留进程。
- 桌面实测（成品 `.app`、真实 LLM、真实 GuanLan，2026-12-25）：HTTP 与 stdio 两种 MCP 调用均 `ok`；切房后 stdio 子进程退出，切回重连可用；退出 App 无残留进程。
- **未验**：Windows。

回滚：整体还原本次提交后 `uv sync --locked`。MCP 残留会随之恢复。
