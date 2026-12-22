# P22 Agentao 0.5.18 → 0.6.0 升级

> 状态：已合入 main（PR #64，2026-12-22）；未验项见 §5。不 bump `schema_version`。

## 1. 依赖

`agentao>=0.6.0,<0.7`。`uv.lock` 只有 agentao 一项变化，无连带升级。

## 2. 必须适配的两处上游变化

只改版本号时全量测试有 2 个真实失败，但漏掉了记忆丢失——此前没有用例走真 `TeaGuest` 覆盖它。

### 2.1 项目信任门（上游 0.5.27）

裸构 `Agentao(...)` 默认 `project_trust="untrusted"`：`<茶客 cwd>/.agentao/skills` 与 `.agentao/mcp.json` 不加载，只留一条 WARN。前者正是 persona `skills/` 的软链落点。

处理：**只对技能放行**。`guest.py::_workdir_skill_manager` 注入受信任的 `SkillManager`；`Agentao(...)` 与 `load_mcp_config(...)` 都显式 `untrusted`，茶客 cwd 的 `mcp.json` 不再加载。

不整体信任 cwd 的原因：workspace-write 茶客写得到 `.agentao/mcp.json`（上游规则是「询问」，而 `ChahuaTransport` 没有确认回调，自动批准），整体信任等于让茶客登记一条下次装配时自动执行的命令，之后改成 read-only 也拦不住。0.5.18 就有此问题。两处都要关：没有任何 MCP 配置时 chahua 不注入 manager，agentao 会自己去读该文件。

**不兼容**：手工编辑茶客 cwd 的 `.agentao/mcp.json` 不再有效，改写到 `room.toml` 的 `[[guest.extra_mcp_servers]]`（仅 stdio）；url 型写到 persona 的 `mcp.json` 或用户级 `~/.agentao/mcp.json`。这三处行为不变。

残留：茶客仍可能写自己的技能目录，但技能是提示文本，装配时不执行。

### 2.2 长期记忆改为 Markdown 文件（上游 0.6.0）

`save_memory` 工具与 SQLite 长期记忆删除；裸构不传 `memory_dir=` 时，记忆关闭、会话摘要只在内存。

处理：`memory_dir=<茶客 cwd>/.agentao/memory`，其下：

- `projects/<名>-<hash12>.md`、`user.md`：长期记忆，茶客用 `write_file` / `replace` 编辑，每个文件前 4 KB 进系统 prompt；
- `projects/<名>-<hash12>.sessions.jsonl`：压缩产生的会话摘要。

不用上游默认根 `~/.agentao/memory`：那里的 `user.md` 会被所有茶客共享。read-only 茶客能读不能写，与 0.5.x 的 `save_memory` 一致。

## 3. 旧数据

不自动导入 `memory.db`，也不删除它。2026-12-22 清点本机开发目录与已安装版共 44 个库，有效记忆 0 条。需要时可调上游 `agentao.memory.migration.import_legacy(db, "project", agent.memory_files.project_path)`。旧会话摘要无法导入。

## 4. 行为变化

- `<hash12>` 由茶客 cwd 绝对路径算出：搬动房间目录或切换 isolation 后，直接复制旧目录**不会**生效，需把旧 `.md` 内容并入新目录的 `.agentao/memory/user.md`（文件名固定）。界面提示已改。
- 默认上下文窗口 200K → 256K，自动压缩更晚触发；chahua 未设此值。
- `web_search` 只在配置了 DeepSeek / Tavily / Jina key 时注册。
- 模型请求卡在网络上时，取消能及时生效。
- 上游对 MCP 工具返回图片的支持（`"images": true`）在 `mcp_thread.py` shim 下不生效，行为同 0.5.18。

## 5. 验收

- 自动化：见 CHANGELOG。新增真栈用例：persona skills 可见、记忆跨清空与重建仍在且落在茶客目录内、read-only 不能写记忆、茶客自写的 `mcp.json` 重建后不执行。
- 人工（macOS，Electron 桌面壳开发模式 + 真实 LLM，由维护者执行）：茶客正常回复；有写权限的茶客记住的事重启后仍在；带技能的茶客 `/skills` 列出其技能。
- **未验**：`build:python` + `check:bundle` 出包、Windows。

回滚：恢复 `pyproject.toml` / `uv.lock` / `guest.py` 后重装。旧版重新读取原 `memory.db`，看不到 0.6.0 期间写的 Markdown 记忆。
