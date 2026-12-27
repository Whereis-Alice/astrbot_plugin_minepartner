"""Validated settings. Only the AstrBot configuration contains operational settings."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

NAME = re.compile(r"[A-Za-z0-9_]{1,16}")
ITEM = re.compile(r"[a-z][a-z0-9_]{0,55}")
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
    chat_provider: str = ""
    scene_provider: str = ""
    companion_mode: str = "natural"
    scene_calls_hour: int = 4
    followup_seconds: int = 60
    followup_turns: int = 3
    plan_provider: str = ""
    build_provider: str = ""
    replan_provider: str = ""
    max_calls_hour: int = 36
    max_reply_tokens: int = 360
    history_lines: int = 8
    memory_minutes: int = 180
    allow_replan: bool = True
    native_tool: bool = True
    native_snapshot: bool = False
    official_push: bool = False
    legacy_chat: bool = False
    allow_dig: bool = True
    allow_build: bool = True
    allow_storage: bool = False
    allow_commands: bool = False
    command_types: str = "time,weather"
    auto_defend: bool = True
    auto_eat: bool = True
    retreat_hp: int = 7
    follow_distance: int = 3
    max_range: int = 160
    max_blocks: int = 160
    report_tasks: bool = True
    view_distance: str = "tiny"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Settings:
        fields = asdict(cls())
        for k, default in fields.items():
            val = data.get(k, default)
            if type(val) is not type(default):
                raise Refused(f"{k} 的类型不正确，请检查配置。")
            if isinstance(val, str):
                if len(val) > 256 or any(ord(c) < 32 for c in val):
                    raise Refused(f"{k} 过长或包含控制字符。")
                val = val.strip()
            fields[k] = val
        cfg = cls(**fields)
        if cfg.transport not in ("local", "connector"):
            raise Refused("请选择本地引擎或远端连接器。")
        if not valid_host(cfg.host):
            raise Refused("服务器地址请填域名或 IP，端口单独填写。")
        if not re.fullmatch(r"(?:\d{1,3}\.){1,3}\d{1,3}|", cfg.version):
            raise Refused("版本留空自动协商，或填写如 1.21.4。")
        if cfg.auth not in ("offline", "microsoft") or not NAME.fullmatch(cfg.username):
            raise Refused("请选择 offline 或 microsoft，游戏名或账号标记限 1–16 位字母、数字和下划线。")
        if cfg.alias and not re.fullmatch(r"[\w·-]{1,32}", cfg.alias):
            raise Refused("呼唤名可留空，或填写 1–32 个文字、数字、下划线、短横线或间隔号。")
        if cfg.companion_mode not in ("quiet", "natural", "lively"):
            raise Refused("请选择安静、自然或活跃。")
        if cfg.view_distance not in ("tiny", "short", "normal"):
            raise Refused("请选择有效视距。")
        for key, (lo, hi) in LIMITS.items():
            if not lo <= fields[key] <= hi:
                raise Refused(f"{key} 须在 {lo}–{hi} 之间。")
        if set(cfg.commands) - {
            "time",
            "weather",
            "tp",
            "give",
            "gamemode",
            "skin",
            "locate",
            "fill",
            "setblock",
        }:
            raise Refused("未知指令类型，请检查允许列表。")
        return cfg

    @property
    def commands(self) -> list[str]:
        return [v.strip() for v in self.command_types.split(",") if v.strip()]

    @property
    def world(self) -> str:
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
            "allow_storage",
            "auto_defend",
            "auto_eat",
            "retreat_hp",
            "follow_distance",
            "max_range",
            "max_blocks",
            "view_distance",
        )
        return {
            **{key: getattr(self, key) for key in keys},
            "commands": self.commands if self.allow_commands else [],
        }


LIMITS = {
    "relay_port": (1024, 65535),
    "port": (1, 65535),
    "max_calls_hour": (0, 600),
    "scene_calls_hour": (0, 30),
    "followup_seconds": (0, 180),
    "followup_turns": (0, 8),
    "max_reply_tokens": (96, 2048),
    "history_lines": (0, 32),
    "memory_minutes": (5, 1440),
    "retreat_hp": (2, 16),
    "follow_distance": (2, 8),
    "max_range": (8, 1024),
    "max_blocks": (8, 512),
}
