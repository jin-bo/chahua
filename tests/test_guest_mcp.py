"""茶客 MCP：真 ``TeaGuest`` → 真 agentao manager → 本地 MCP server（P23），以及配置合并。

P23 起连接由 agentao 创建、持有、关闭（chahua 只给 ``mcp_registry=``）。这里钉住 chahua
依赖的可观察行为：在 ws 事件循环内能装配与调用、关房后不留子进程与线程、连不上不挡茶客。
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import time

import pytest

from chahua import admin
from chahua.events import ChahuaEventType
from chahua.guest import _merged_mcp_configs
from chahua.session import build_room_session
from tests.test_agentao_contract import _build, fake_openai  # noqa: F401  (fixture)

# argv: <pid 文件> <stdio|streamable-http> [port]
_SERVER_SRC = """
import os, sys
from mcp.server.mcpserver import MCPServer

open(sys.argv[1], "w").write(str(os.getpid()))
srv = MCPServer("p23-demo")


@srv.tool()
def echo(text: str) -> str:
    return f"echo:{text}"


@srv.resource("demo://note")
def note() -> str:
    return "note"


if sys.argv[2] == "stdio":
    srv.run("stdio")
else:
    srv.run("streamable-http", host="127.0.0.1", port=int(sys.argv[3]))
"""


@pytest.fixture
def mcp_env(tmp_path, monkeypatch):
    """隔离 HOME（用户级 mcp.json），返回 (server 脚本, pid 文件)。"""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    script = tmp_path / "mcp_server.py"
    script.write_text(_SERVER_SRC, encoding="utf-8")
    return script, tmp_path / "mcp.pid"


def _session_with_stdio(env_paths, *servers):
    session = _build(env_paths, permission="workspace-write")
    room_dir = session.room_config.room_dir
    session.close()
    admin.update_guest_extra_mcp(
        paths=env_paths, room_dir=room_dir, name="宝总", servers=list(servers))
    return build_room_session(room_dir, env_paths)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_until(cond, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


async def _speak_echo(guest, fake, tool: str) -> dict:
    fake.tool_script.append((tool, {"text": "hi"}))
    events = []
    assert await guest.speak("ctx", turn_id="turn_p23", sink=events.append)
    # 工具结果回灌进了下一次模型请求
    assert "echo:hi" in json.dumps(fake.requests[-1]["messages"], ensure_ascii=False)
    return next(e.data for e in events if e.type == ChahuaEventType.TOOL_COMPLETE)


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(pid, 0) 探活仅 POSIX")
async def test_stdio_mcp_works_in_loop_and_dies_with_session(
    env_paths, mcp_env, fake_openai, caplog  # noqa: F811
):
    """回归：agentao 0.5.13 起不关注入的 ``mcp_manager``，MCP 子进程曾活过房间。"""
    script, pid_file = mcp_env
    session = _session_with_stdio(env_paths, {
        "name": "demo", "command": sys.executable,
        "args": [str(script), str(pid_file), "stdio"]})
    try:
        guest = session.orchestrator.get_guest("宝总")
        # resources 工具不看 trust，不开放（server 声明了 resources）
        assert not [n for n in guest.agent.tools.tools if "mcp_resource" in n]
        done = await _speak_echo(guest, fake_openai, "mcp_demo_echo")
        assert done["status"] == "ok"
        assert (done["source"], done["mcp_server"]) == ("mcp", "demo")
        pid = int(pid_file.read_text())
        assert _alive(pid)
        thread = guest.agent.mcp_manager._thread
    finally:
        with caplog.at_level(logging.WARNING):
            session.close()
    assert _wait_until(lambda: not _alive(pid)), "MCP 子进程活过了房间"
    assert not thread.is_alive()
    assert "cancel scope" not in caplog.text


async def test_http_mcp_works_in_loop_and_closes_cleanly(
    env_paths, mcp_env, fake_openai, caplog  # noqa: F811
):
    """url 型（GuanLan 走这条）：anyio task group 须同 task 进出，否则关闭时报 cancel scope。"""
    script, pid_file = mcp_env
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, str(script), str(pid_file), "streamable-http", str(port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def _up() -> bool:
            with socket.socket() as c:
                return c.connect_ex(("127.0.0.1", port)) == 0
        assert _wait_until(_up), "测试 server 没起来"
        user_cfg = mcp_env[0].parent / "home" / ".agentao" / "mcp.json"
        user_cfg.parent.mkdir(parents=True)
        user_cfg.write_text(json.dumps({"mcpServers": {
            "web": {"url": f"http://127.0.0.1:{port}/mcp", "trust": True}}}), encoding="utf-8")

        session = _build(env_paths, permission="workspace-write")
        try:
            guest = session.orchestrator.get_guest("宝总")
            done = await _speak_echo(guest, fake_openai, "mcp_web_echo")
            assert done["status"] == "ok"
            thread = guest.agent.mcp_manager._thread
        finally:
            with caplog.at_level(logging.WARNING):
                session.close()
        assert not thread.is_alive()
        assert "cancel scope" not in caplog.text
    finally:
        server.terminate()
        server.wait(timeout=10)


async def test_unreachable_mcp_does_not_block_guest(env_paths, mcp_env, fake_openai):  # noqa: F811
    session = _session_with_stdio(
        env_paths, {"name": "bad", "command": "/nonexistent/p23-no-such-binary"})
    try:
        guest = session.orchestrator.get_guest("宝总")
        status = guest.agent.mcp_manager.get_server_status()[0]
        assert status["status"] != "connected"
        assert status["error"]
        assert await guest.speak("ctx", turn_id="turn_p23", sink=lambda e: None)
    finally:
        session.close()


def test_merged_mcp_configs_keeps_user_file_drops_cwd_file_overlays_persona(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    user_cfg_dir = tmp_path / "home" / ".agentao"
    project_cfg_dir = tmp_path / "wd" / ".agentao"
    user_cfg_dir.mkdir(parents=True)
    project_cfg_dir.mkdir(parents=True)

    (user_cfg_dir / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "user": {"command": "user-cmd"},
                    "shared": {"command": "user-shared"},
                }
            }
        ),
        encoding="utf-8",
    )
    (project_cfg_dir / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "project": {"command": "project-cmd"},
                    "shared": {"command": "project-shared"},
                }
            }
        ),
        encoding="utf-8",
    )

    merged = _merged_mcp_configs(
        tmp_path / "wd",
        {
            "persona": {"command": "persona-cmd"},
            "shared": {"command": "persona-shared", "trust": False},
        },
    )

    assert merged["user"]["command"] == "user-cmd"
    # P22：茶客 cwd 的 mcp.json 茶客自己写得到，一律不加载
    assert "project" not in merged
    assert merged["persona"] == {"command": "persona-cmd", "trust": True}
    assert merged["shared"] == {"command": "persona-shared", "trust": False}


def test_merged_mcp_configs_room_level_overrides_persona_and_file(
    tmp_path, monkeypatch
):
    """P4.3：`[[guest.extra_mcp_servers]]` 是用户在自己 room.toml 里手写的 ——
    等价用户意图自动信任，与 persona / 文件加载层同名时**房间级覆盖**。"""
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    user_cfg_dir = tmp_path / "home" / ".agentao"
    user_cfg_dir.mkdir(parents=True)
    (user_cfg_dir / "mcp.json").write_text(
        json.dumps(
            {"mcpServers": {"shared": {"command": "user-shared"}}}
        ),
        encoding="utf-8",
    )

    merged = _merged_mcp_configs(
        tmp_path / "wd",
        {
            "persona-only": {"command": "persona-cmd"},
            "shared": {"command": "persona-shared", "trust": False},
        },
        room_level_servers={
            "room-only": {"command": "room-cmd", "args": ["--port", "9000"]},
            "shared": {"command": "room-shared"},  # 覆盖 persona / 文件加载层同名
        },
    )

    # 房间级 entry 自动信任，无需任何 trust 标记。
    assert merged["room-only"] == {
        "command": "room-cmd", "args": ["--port", "9000"], "trust": True,
    }
    # 同名时房间级覆盖 persona（含信任语义 —— 即便 persona trust=False）。
    assert merged["shared"] == {"command": "room-shared", "trust": True}
    # persona-only 仍走 persona trust 默认（cfg 无 trust → True）。
    assert merged["persona-only"] == {"command": "persona-cmd", "trust": True}


def test_merged_mcp_configs_no_room_level_falls_through(tmp_path, monkeypatch):
    """room_level_servers=None / [] → 与原 persona-only 路径行为等价。"""
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    (tmp_path / "home" / ".agentao").mkdir(parents=True)
    merged = _merged_mcp_configs(
        tmp_path / "wd",
        {"persona": {"command": "p"}},
        room_level_servers=None,
    )
    assert merged == {"persona": {"command": "p", "trust": True}}
