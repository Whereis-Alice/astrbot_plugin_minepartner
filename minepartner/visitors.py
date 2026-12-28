"""Conversation for Minecraft players without a control grant. No QQ history or tools."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .companion import FINISH, QUIET, addressed
from .diagnostics import player_name, traced
from .rooms import Journal, Peer
from .settings import Refused

if TYPE_CHECKING:
    from .service import Service

PUBLIC = "@mc-public"


def called(text: str, *names: str) -> str | None:
    """Accept a closing vocative for conversation, never for game commands."""
    if body := addressed(text, *names):
        return body
    for name in names:
        if name and (
            m := re.fullmatch(r"(.+?)[，,、\s]+[@＠]?" + re.escape(name) + r"[~～!！?？。]*", text, re.I)
        ):
            return m[1].strip()
    return None


@dataclass
class Conversation:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: list[tuple[str, str]] = field(default_factory=list)
    touched: float = field(default_factory=time.monotonic)
    candidate: str = ""
    explicit: bool = False
    mention: bool = False


class Visitors:
    def __init__(self, service: Service):
        self.s = service
        self.history = Journal(service.cfg.history_lines)
        self.channels: dict[str, Conversation] = {}
        self.speaker = ""
        self.floor = object()

    def clear(self):
        self.channels.clear()
        self.history = Journal(self.s.cfg.history_lines)
        self.s.companion.windows.pop(PUBLIC, None)
        self.speaker = ""
        self.floor = object()

    def prune(self):
        minutes = self.s.cfg.memory_minutes
        self.history.prune(minutes)
        for key, turn in list(self.channels.items()):
            if not turn.lock.locked() and time.monotonic() - turn.touched > minutes * 60:
                self.channels.pop(key, None)

    @staticmethod
    def key(uuid: str, private: bool) -> str:
        return ("@mc-dm/" if private else "@mc-chat/") + uuid

    def cancel(self, uuid: str, private: bool):
        key = self.key(uuid, private)
        self.channels.pop(key, None)
        self.history.drop(key)
        if not private and self.speaker == uuid:
            self.s.companion.windows.pop(PUBLIC, None)

    def heard(self, uuid: str):
        if self.speaker != uuid:
            self.floor = object()
            self.speaker = uuid
        self.s.companion.heard(PUBLIC, uuid, game=True)

    def reopen(self, peer: Peer):
        self.s.companion.open(replace(peer, room=PUBLIC), peer.uid, implicit=True)

    def receive(self, player: str, uuid: str, private: bool, text: str):
        s, cfg = self.s, self.s.cfg
        key = self.key(uuid, private)
        peer = Peer(key, "", "minecraft", uuid, player, private)
        public = replace(peer, room=PUBLIC)
        body = called(text, cfg.alias, s.display_name, cfg.persona)
        possible = ""
        if not body and not private and not cfg.persona:
            # Only look up the global default when the line plausibly calls a persona.
            pm = getattr(s.ctx, "persona_manager", None)
            names = (item["name"] for item in getattr(pm, "personas_v3", ()) if item.get("name"))
            if called(text, *names):
                possible = text
        explicit = bool(body or private or possible)
        if key in self.channels and (body or text).rstrip("。！!~～").strip() in FINISH | QUIET:
            self.cancel(uuid, private)
            return
        if not explicit and not s.companion.take(public, uuid, text):
            return
        body = body or text
        if body.rstrip("。！!~～").strip() in FINISH | QUIET:
            self.cancel(uuid, private)
            return
        if body.startswith(("/", "!", "#")) or not s.brain.can_call():
            return
        turn = self.channels.setdefault(key, Conversation())
        if explicit and not private:
            s.companion.open(public, uuid, implicit=True)
            # If two people ask at the same time, make both public replies unambiguous.
            for other_key, other in self.channels.items():
                if (
                    other is not turn
                    and other_key.startswith("@mc-chat/")
                    and (other.pending or other.lock.locked())
                ):
                    other.mention = turn.mention = True
        turn.touched = time.monotonic()
        turn.explicit |= explicit
        if possible:
            turn.candidate = possible
        turn.pending.append((body, text))
        if len(turn.pending) > 1:
            s.companion.stats["merged"] += 1
            return
        if not s.spawn(self.flush(peer, turn, cfg, s.engine.session, s.generation, self.floor)):
            self.cancel(uuid, private)

    @traced
    async def flush(self, peer, turn, cfg, session, generation, floor):
        s, key = self.s, peer.room
        await asyncio.sleep(0.35)
        async with turn.lock:
            messages, turn.pending = turn.pending, []
            batch = [body for body, _ in messages]
            spoken = "，".join(raw for _, raw in messages)
            explicit, turn.explicit = turn.explicit, False
            candidate, turn.candidate = turn.candidate, ""

            def valid():
                return (
                    s.alive
                    and s.cfg is cfg
                    and cfg.visitor_chat
                    and s.engine.online
                    and s.engine.session == session
                    and s.generation == generation
                    and self.channels.get(key) is turn
                    and (explicit or self.floor is floor)
                )

            if not valid():
                return
            try:
                if candidate:
                    name, _ = await s.brain.selected_persona(peer)
                    if not valid():
                        return
                    if not called(candidate, name):
                        self.cancel(peer.uid, peer.private)
                        return
                    batch = [called(line, name) or line for line in batch]
                text = "，".join(batch)
                if any(line.rstrip("。！!~～") in FINISH | QUIET for line in batch):
                    self.cancel(peer.uid, peer.private)
                    return
                history = self.history.recent(key, cfg.history_lines, cfg.memory_minutes)
                state = {k: s.engine.state[k] for k in ("time", "rain", "dimension") if k in s.engine.state}
                state["dialogue"] = [f"{r.author}：{r.text}" for r in history]
                channel = "MC 私信" if peer.private else "MC 公屏"
                s.note("chat", f"{channel} · {player_name(peer.name)} · 访客模式，仅聊天，不执行动作")
                with s.track_reply(peer, None, valid):
                    line, _ = await s.brain.think(peer, state, text, "visitor", guard=valid, spoken=spoken)
                mention, turn.mention = turn.mention, False
                if valid() and await s.visitor_reply(peer, line, valid, mention=mention):
                    self.history.resize(cfg.history_lines)
                    self.history.remember(key, "MC", peer.name, text)
                    self.history.remember(key, "旅伴", s.display_name, line)
                    s.companion.stats["visitors"] += 1
                    s.note("chat", "访客回复已交给游戏引擎 · " + channel)
            except Refused as exc:
                if valid() and s.journal.once(("visitor-error", str(exc)), 30):
                    s.note("warning", "游戏访客对话未发送 · " + str(exc))
