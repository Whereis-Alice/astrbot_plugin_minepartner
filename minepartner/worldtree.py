"""Optional WorldTree Lore hooks for MinePartner's direct provider calls only."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from .rooms import Link, Peer
from .settings import Settings

PLUGIN = "astrbot_plugin_worldtree_lore"


@dataclass(repr=False)
class GameEvent:
    """Only the input surface WorldTree needs. Never dispatch a synthetic QQ message."""

    message_str: str
    unified_msg_origin: str
    sender_id: str
    name: str
    extras: dict[str, Any] = field(default_factory=dict)

    def get_sender_id(self) -> str:
        return self.sender_id

    def get_sender_name(self) -> str:
        return self.name

    def get_group_id(self) -> str:
        return ""

    def is_admin(self) -> bool:
        return False

    def get_extra(self, key: str, default=None):
        return self.extras.get(key, default)

    def set_extra(self, key: str, value: Any) -> None:
        self.extras[key] = value


def game_event(cfg: Settings, peer: Peer, link: Link | None, role: str, text: str) -> GameEvent:
    # Never let a placeholder, an entry scope or a WorldTree diagnostic reveal a QQ
    # account, server address or raw UUID. A bound player and a visitor have separate sessions.
    if role == "visitor":
        identity, name = ["visitor", peer.uid], peer.name
    elif role == "autonomy":
        identity, name = ["autonomy"], ""
    else:
        identity = ["player", peer.room, peer.uid, link.uuid if link else ""]
        name = link.player if link else ""
    if role == "lines":
        # Resident entries also need nonempty input. Do not send transcript or player names.
        text, name = "准备游戏台词", ""
    raw = json.dumps([cfg.world, *identity], ensure_ascii=False).encode()
    sender = "mc_" + hashlib.sha256(raw).hexdigest()[:24]
    channel = "dm" if peer.private else "public"
    return GameEvent(text, f"minepartner:{channel}:{sender}", sender, name)


@dataclass(repr=False)
class LoreTurn:
    """One player request, including any recovery of its failed first action. RAM only."""

    prepared: bool = False
    source: tuple | None = None
    session: str = ""
    system: str = ""
    parts: tuple = ()
    provider: str = ""
    model: str = ""

    def options(self) -> dict:
        options = {}
        if self.model:
            options["model"] = self.model
        if self.parts:
            options["extra_user_content_parts"] = list(self.parts)
        return options


def _request(event: GameEvent):
    # Keep the engine, offline tests and non-AstrBot tools independent of the SDK.
    from astrbot.api.provider import ProviderRequest

    return ProviderRequest(prompt=event.message_str, session_id=event.unified_msg_origin)


class WorldTree:
    def __init__(self, ctx):
        self.ctx = ctx
        self.turns = self.injected = self.overrides = self.errors = self.reused = 0

    def _resolve(self, cfg: Settings, umo: str = "") -> tuple[str, str, Any]:
        if cfg.worldtree_mode == "off":
            return "off", "", None
        try:
            lookup = getattr(self.ctx, "get_registered_star", None)
            meta = lookup(PLUGIN) if lookup else None
            if not meta:
                return "missing", "", None
            version = str(getattr(meta, "version", "") or "")
            if not meta.activated:
                return "disabled", version, None
            if not getattr(meta, "initialized", True) or not meta.star_cls:
                return "loading", version, None
            config = self.ctx.get_config(umo or None)
            allowed = config.get("plugin_set", ["*"])
            if PLUGIN in config.get("disabled_plugins", []) or ("*" not in allowed and PLUGIN not in allowed):
                return "excluded", version, None
            plugin = meta.star_cls
            if not callable(getattr(plugin, "on_llm_request", None)):
                return "unsupported", version, None
            return "ready", version, plugin
        except Exception:  # noqa: BLE001 - optional plugin may be reloading.
            return "unavailable", "", None

    def status(self, cfg: Settings) -> dict:
        state, version, _ = self._resolve(cfg)
        return {
            "state": state,
            "version": version,
            "turns": self.turns,
            "injected": self.injected,
            "overrides": self.overrides,
            "errors": self.errors,
            "reused": self.reused,
        }

    @staticmethod
    def _stamp(plugin, cfg: Settings) -> tuple | None:
        if plugin is None:
            return None
        revision = getattr(getattr(plugin, "library", None), "revision", None)
        return id(plugin), revision, cfg.worldtree_mode, cfg.world

    def source(self, cfg: Settings, peer: Peer) -> tuple | None:
        return self._stamp(self._resolve(cfg, peer.umo)[2], cfg)

    async def prepare(
        self, cfg: Settings, peer: Peer, link: Link | None, role: str, text: str, turn: LoreTurn
    ) -> LoreTurn:
        if role == "visitor" and not cfg.worldtree_visitors:
            return LoreTurn()
        _, _, plugin = self._resolve(cfg, peer.umo)
        if plugin is None:
            turn.prepared = True
            return LoreTurn()
        try:
            event = game_event(cfg, peer, link, role, text)
            source = self._stamp(plugin, cfg)
            if turn.prepared:
                if turn.source == source and turn.session == event.unified_msg_origin:
                    self.reused += 1
                    return turn
                # Never replay old lore after a reload, a library edit or an identity change.
                return LoreTurn()
            turn.prepared = True
            req = _request(event)
            waiting = getattr(plugin, "on_waiting_llm_request", None)
            # Keep both callbacks on one event. WorldTree marks activation, rolls chance
            # once and consumes the entries it actually rendered in the second hook.
            async with asyncio.timeout(2):
                if waiting:
                    await waiting(event)
                await plugin.on_llm_request(event, req)
            if self.source(cfg, peer) != source:
                return LoreTurn()
            provider = event.get_extra("selected_provider")
            if cfg.worldtree_mode == "follow":
                if isinstance(provider, str) and provider:
                    try:
                        target = self.ctx.get_provider_by_id(provider)
                    except Exception:  # noqa: BLE001 - provider may disappear during a reload.
                        target = None
                    if callable(getattr(target, "text_chat", None)):
                        turn.provider = provider
                    else:
                        self.errors += 1
                # Model-only entries are valid. Keep lore if a selected backend disappears.
                if (not provider or turn.provider) and isinstance(req.model, str):
                    turn.model = req.model
            # Forward only the two supported text channels, never tools or history.
            turn.system = req.system_prompt or ""
            turn.parts = tuple(req.extra_user_content_parts)
            turn.session = event.unified_msg_origin
            turn.source = source
            self.turns += 1
            self.injected += int(bool(turn.system or turn.parts))
            self.overrides += int(bool(turn.provider or turn.model))
            return turn
        except Exception:  # noqa: BLE001 - fail open to the base persona without logging private entries.
            self.errors += 1
            return LoreTurn()
