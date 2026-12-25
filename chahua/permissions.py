"""权限模式入口（设计文档 §3.4.1）。

agentao 的 read-only 有两个开关（``PermissionEngine`` 的 preset 与 ``ToolRunner`` 的
只读标志），只设其一不够。P23 起两者的同步由上游公开的 ``Agentao.set_permission_mode()``
负责；本模块只剩茶话室自己的白名单（不暴露 PLAN）。其他模块一律走
:func:`apply_permission_mode`，**禁止**单独调 ``permission_engine.set_mode``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Union

from agentao.permissions import PermissionMode

if TYPE_CHECKING:
    from agentao import Agentao

# PLAN 是 agentao 内部模式（read-only writes + safe shell），茶话室不暴露给用户。
# 其余从枚举派生，agentao 加新模式时这里自动跟上。
_HIDDEN: frozenset[PermissionMode] = frozenset({PermissionMode.PLAN})
_MODE_MAP: dict[str, PermissionMode] = {
    m.value: m for m in PermissionMode if m not in _HIDDEN
}

VALID_MODES: tuple[str, ...] = tuple(_MODE_MAP)

# 默认权限：read-only —— admin / config / server / 前端 picker 共用同一字面量。
DEFAULT_MODE: str = PermissionMode.READ_ONLY.value


def is_valid_mode(mode: str) -> bool:
    """字符串是否是茶话室暴露的合法权限模式。

    供 config 等模块做 toml-time 前置校验用；``apply_permission_mode`` 内部还会
    再校验一次，所以这里只是"早报错"而不是兜底。
    """
    return mode in _MODE_MAP


def apply_permission_mode(agent: "Agentao", mode: Union[str, PermissionMode]) -> None:
    """校验茶话室白名单后切换权限模式（两层只读拦截由 agentao 同步）。

    Args:
        agent: 已构造的 Agentao 实例。
        mode: 字符串（必须在 :data:`VALID_MODES` 内）或 :class:`PermissionMode`。

    Raises:
        ValueError: 字符串模式不在白名单内（包含 PLAN 被显式拒绝）。
    """
    if isinstance(mode, str):
        try:
            pm = _MODE_MAP[mode]
        except KeyError:
            raise ValueError(f"permission={mode!r} 不在 {VALID_MODES} 内") from None
    else:
        if mode in _HIDDEN:
            raise ValueError(f"PermissionMode.{mode.name} 不对茶话室暴露")
        pm = mode

    # 没有 permission_engine 时上游抛 ValueError，不会只切一半。
    agent.set_permission_mode(pm)
