"""Validated settings. Only the AstrBot configuration contains operational settings."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

NAME = re.compile(r"[A-Za-z0-9_]{1,16}")
ITEM = re.compile(
    r"[a-z][a-z0-9_]{0,55}|[a-z0-9_][a-z0-9_.-]{0,47}:(?=.{1,96}\Z)[a-z0-9_][a-z0-9_.-]*(?:/[a-z0-9_][a-z0-9_.-]*)*"
)
UUID = re.compile(r"[0-9a-f]{32}")
PLATFORMS = {"aiocqhttp", "qq_official", "qq_official_webhook"}


class Refused(ValueError):
    """An actionable, safe-to-show reason for declining an operation."""


def player_id(value: str) -> str:
    key = str(value or "").replace("-", "").lower()
    return key if UUID.fullmatch(key) and key.strip("0") else ""


def clean(value: Any, limit: int = 200) -> str:
    s = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+", " ", str(value or ""))
    s = re.sub(r"§.", "", s).replace("[CQ:", "［CQ：").replace("@全体成员", "＠全体成员")
    return " ".join(s.split())[:limit].strip()


def valid_host(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return 0 < len(host) <= 253 and all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in host.split(".")
        )


@dataclass(frozen=True)
class Settings:
    transport: str = "local"
    forge_route: str = "reverse"
    relay_port: int = 28746
    paper_channel: bool = False
    host: str = "localhost"
    port: int = 25565
    version: str = ""
    auth: str = "offline"
    username: str = "MinePartner"
    auto_connect: bool = False
    reconnect: bool = True
    alias: str = ""
    persona: str = ""
    worldtree_mode: str = "follow"
    worldtree_visitors: bool = True
    chat_provider: str = ""
    visitor_provider: str = ""
    goal_provider: str = ""
    routine_fallback_provider: str = ""
    goal_assist: bool = True
    local_survival: bool = True
    visitor_chat: bool = True
    private_public_mode: str = "public"
    model_timeout: int = 0
    scene_timeout: int = 10
    fallback_provider: str = ""
    autonomy_provider: str = ""
    scene_provider: str = ""
    companion_mode: str = "natural"
    autonomy_mode: str = "assist"
    autonomy_interval: int = 35
    scene_interval: int = -1
    scene_calls_hour: int = -1
    followup_seconds: int = 60
    followup_turns: int = 3
    plan_provider: str = ""
    build_provider: str = ""
    replan_provider: str = ""
    max_calls_hour: int = -1
    max_reply_tokens: int = 0
    history_lines: int = 8
    memory_minutes: int = 180
    allow_replan: bool = True
    native_tool: bool = True
    native_snapshot: bool = False
    official_push: bool = False
    legacy_chat: bool = False
    allow_dig: bool = True
    allow_build: bool = True
    allow_path_dig: bool = True
    allow_path_build: bool = True
    allow_storage: bool = False
    allow_commands: bool = False
    confirm_commands: bool = False
    command_mode: str = "whitelist"
    command_types: str = ""
    auto_defend: bool = True
    auto_eat: bool = True
    retreat_hp: int = 7
    follow_distance: int = 3
    follow_memory: int = 90
    max_range: int = 160
    max_blocks: int = 160
    report_tasks: bool = True
    log_days: int = 30
    view_distance: str = "tiny"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, defer_login: bool = False) -> Settings:
        fields = asdict(cls())
        for k, default in fields.items():
            val = data.get(k, default)
            if type(val) is not type(default):
                raise Refused(f"{k} 的类型不正确，请检查配置。")
            if isinstance(val, str):
                if (k != "command_types" and len(val) > 256) or any(ord(c) < 32 for c in val):
                    raise Refused(f"{k} 过长或包含控制字符。")
                val = val.strip()
            fields[k] = val
        cfg = cls(**fields)
        if cfg.transport not in ("local", "connector", "forge"):
            raise Refused("请选择本地引擎、电脑连接器或 Forge 伙伴。")
        if cfg.forge_route not in ("reverse", "pc", "host"):
            raise Refused("请选择 Forge 本机直连、电脑中转或服端反向连接。")
        if not valid_host(cfg.host):
            raise Refused("服务器地址请填域名或 IP，端口单独填写。")
        if not re.fullmatch(r"(?:\d{1,3}\.){1,3}\d{1,3}|", cfg.version):
            raise Refused("版本留空自动协商，或填写如 1.21.4。")
        if not defer_login and cfg.login_error:
            raise Refused(cfg.login_error)
        if cfg.alias and not re.fullmatch(r"[\w·-]{1,32}", cfg.alias):
            raise Refused("呼唤名可留空，或填写 1–32 个文字、数字、下划线、短横线或间隔号。")
        if cfg.worldtree_mode not in ("follow", "context", "off"):
            raise Refused("世界树联动请选择 follow、context 或 off。")
        if cfg.private_public_mode not in ("public", "whisper", "visitor"):
            raise Refused("请为私聊绑定玩家选择公屏回复、游戏私信回复或公屏仅聊天。")
        if cfg.autonomy_mode not in ("off", "assist", "survival"):
            raise Refused("自主决策模式请选择 off、assist 或 survival。")
        if cfg.companion_mode not in ("quiet", "natural", "lively"):
            raise Refused("请选择安静、自然或活跃。")
        if cfg.view_distance not in ("tiny", "short", "normal"):
            raise Refused("请选择有效视距。")
        for key, minimum in MINIMUMS.items():
            if fields[key] < minimum:
                if key == "scene_interval":
                    raise Refused("主动搭话间隔可填 -1 跟随模式，0 不等待，或正整数秒数。")
                if minimum == -1:
                    raise Refused("次数请填 -1（不限）、0（关闭）或正整数。")
                raise Refused(f"{key} 须为不小于 {minimum} 的整数。")
        if cfg.port > 65535 or cfg.relay_port > 65535:
            raise Refused("网络端口不能超过 65535。")
        if cfg.command_mode not in ("whitelist", "blacklist"):
            raise Refused("指令过滤模式请选择 whitelist 或 blacklist。")
        if any(not re.fullmatch(r"(?:[a-zA-Z0-9_.-]+:)?[a-zA-Z0-9_.-]+", c) for c in cfg.commands):
            raise Refused("指令名单仅允许字母、数字、下划线、点、命名空间冒号和短横线，用逗号分隔。")
        return cfg

    @property
    def forge_host(self) -> bool:
        return self.transport == "forge" and self.forge_route == "host"

    @property
    def game_link(self) -> bool:
        return self.transport == "forge" and self.forge_route in ("host", "pc")

    @property
    def login_error(self) -> str:
        if self.transport == "forge" and (self.auth != "offline" or self.version not in ("", "1.20.1")):
            return "Forge 伙伴使用独立服内角色，请选择 offline 并将版本设为 1.20.1 或留空。"
        if self.auth not in ("offline", "microsoft"):
            return "登录方式请选择 offline（离线）或 microsoft（微软正版）。"
        if not NAME.fullmatch(self.username):
            return (
                "游戏登录名或账号标记请填 1–16 位英文字母、数字或下划线，如 MinePartner。"
                "中文名请填到「人设与模型 → 游戏内额外呼唤名」。"
            )
        return ""

    @property
    def commands(self) -> list[str]:
        return [v.strip() for v in self.command_types.split(",") if v.strip()]

    @property
    def world(self) -> str:
        if self.login_error:
            return "@invalid-login"
        return f"{self.transport}/{self.host.lower()}:{self.port}/{self.username.lower()}/{self.auth}"

    def engine(self) -> dict:
        keys = (
            "host",
            "port",
            "version",
            "auth",
            "username",
            "legacy_chat",
            "paper_channel",
            "allow_dig",
            "allow_build",
            "allow_path_dig",
            "allow_path_build",
            "allow_storage",
            "auto_defend",
            "auto_eat",
            "retreat_hp",
            "follow_distance",
            "follow_memory",
            "max_range",
            "max_blocks",
            "view_distance",
        )
        return {
            **{key: getattr(self, key) for key in keys},
            "allow_commands": self.allow_commands,
            "command_mode": self.command_mode,
            "commands": self.commands if self.allow_commands else [],
        }


MINIMUMS = {
    "log_days": 1,
    "model_timeout": 0,
    "scene_timeout": 0,
    "relay_port": 1024,
    "port": 1,
    "max_calls_hour": -1,
    "scene_interval": -1,
    "scene_calls_hour": -1,
    "followup_seconds": 0,
    "followup_turns": -1,
    "max_reply_tokens": 0,
    "history_lines": 0,
    "memory_minutes": 1,
    "retreat_hp": 1,
    "follow_distance": 1,
    "follow_memory": 0,
    "autonomy_interval": 1,
    "max_range": 1,
    "max_blocks": 1,
}
