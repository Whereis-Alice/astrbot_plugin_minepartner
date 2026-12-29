"""Conversation floor and event-triggered speech, scoped to a verified pairing."""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass
from itertools import count
from typing import TYPE_CHECKING

from .intent import BUILDS
from .rooms import Peer
from .settings import Refused, player_id

if TYPE_CHECKING:
    from .service import Service

# Conditions originate in the controller. Never forward an untrusted server string as a prompt.
MOMENTS = {
    "found": "刚刚和走散的同伴重新碰面。",
    "calm": "刚和敌怪交过手，现在附近暂时平静，同伴还在身边。不知道谁击杀了谁。",
    "diamond": "刚和同伴在一起时，我背包里的钻石增加了，来源不确定。",
    "built": "刚刚完成了同伴安排的建筑，所有计划中的方块均已核验。",
    "dusk": "和同伴在一起时天黑了。",
    "dawn": "和同伴在一起时天亮了。",
    "rain": "和同伴走在一起，刚开始下雨了。",
    "journey": "和同伴已一起走了一段很长的路，附近暂时平静。",
    "rescue": "我刚从危险中脱身，现在又回到了同伴身边。",
}
EXTRA = {"dawn", "rain", "journey"}
LOCAL = {"danger", "lost", "warning", "defend", "hurt", "hungry"}
MODE = {"安静": "quiet", "自然": "natural", "活跃": "lively", "默认": "default"}
MODE_NAME = {v: k for k, v in MODE.items()}
QUIET = {"安静", "安静点", "先安静一会儿", "先别说话", "先别聊天", "先安静一下"}
FINISH = {"先不聊了", "结束聊天", "回头聊", "不用回了", "先忙吧", "不用回复"}
# Match the complete utterance after burst merging. A greeting followed by a request
# ("在吗，帮我找铁") still needs the normal action planner.
GREETING = re.compile(
    r"(?:你?在(?:不在|吗|嘛|么|没|呢|呀|不)|你?还在(?:吗|嘛|么|不)|你?能听(?:见|到)(?:我说话|我)?吗|"
    r"你?听得(?:到|见)吗|你好[呀啊哇]?|嗨[呀啊]?|哈[喽啰罗]|早[呀啊]?|早上好|晚上好|hello|hi|hey)"
    r"[。.!！?？~～…]*",
    re.IGNORECASE,
)


def addressed(text: str, *names: str) -> str | None:
    for name in sorted(set(names) - {""}, key=len, reverse=True):
        match = re.match(
            r"^[@＠]?" + re.escape(name) + r"(?:[，,、：:\s!！?？。~～]+|(?=[\u4e00-\u9fff])|$)(.*)",
            text,
            re.IGNORECASE,
        )
        if match:
            return match.group(1).strip() or "你好"
    return None


@dataclass(repr=False)
class Voice:
    persona: tuple[str, str]
    lines: dict[str, str]
    worldtree: tuple | None = None


@dataclass
class Window:
    uuid: str
    until: float
    left: int
    implicit: bool = False


class Companion:
    def __init__(self, service: Service):
        self.s = service
        self.windows: dict[str, Window] = {}
        self.modes: dict[tuple[str, str], str] = {}
        self.last_chat: dict[str, float] = {}
        self.last_cue: dict[tuple[str, str], float] = {}
        self.last_scene = -1e9
        self.last_alert = -1e9
        self.repeat: deque[tuple[str, float, str]] = deque(maxlen=16)
        self.stats = Counter()
        self.pending: dict[str, asyncio.Task] = {}
        # Player and intent are both part of a queue key. Never combine a social
        # reply with actions, or fragments from two different players.
        self.queues: dict[tuple[str, str, bool], list[tuple[str, str]]] = {}
        self.serial: dict[str, asyncio.Lock] = {}
        self.epochs: dict[str, object] = {}
        self.addressing: dict[str, tuple[str, list[str]]] = {}
        # Never cache counts from the inventory. Only remember which recipe to check again.
        self.topic_order = count()
        self.topics: dict[tuple[str, str], tuple[float, dict, int]] = {}

    def remember_recipe(self, peer: Peer, step: dict, order: int | None = None) -> bool:
        op = step["op"]
        if op in ("needs", "recipe", "make", "craft", "obtain"):
            query = {"op": "needs", "item": step["item"], "count": step.get("count", 1)}
        elif op in ("build", "prepare", "supply", "preview", "supplies", "site"):
            query = {"op": "supplies", "item": step.get("item") or step["name"]}
            if query["item"] not in BUILDS:
                return False
        else:
            return False
        key = (peer.room, peer.uid)
        if order is None:
            order = next(self.topic_order)
        if key in self.topics and self.topics[key][2] > order:
            return False  # A slower answer must not replace a newer subject.
        self.topics.pop(key, None)
        if len(self.topics) >= 96:
            self.topics.pop(next(iter(self.topics)))
        self.topics[key] = (time.monotonic() + 120, query, order)
        return True

    def recent_recipe(self, peer: Peer) -> dict | None:
        key = (peer.room, peer.uid)
        entry = self.topics.get(key)
        if entry and time.monotonic() < entry[0]:
            return entry[1].copy()
        self.topics.pop(key, None)
        return None

    def epoch(self, room: str) -> object:
        return self.epochs.setdefault(room, object())

    def clear(self, room: str = "", *, forget: bool = False) -> None:
        self.topics = {k: v for k, v in self.topics.items() if room and k[0] != room}
        for key in list(self.queues):
            if not room or key[0] == room:
                self.queues.pop(key, None)
        for table in (self.windows, self.addressing, self.epochs, self.serial, self.last_chat):
            if room:
                table.pop(room, None)
            else:
                table.clear()
        for key in list(self.pending):
            if not room or room == key:
                self.cancel_scene(key)
        if forget:
            self.modes = {k: v for k, v in self.modes.items() if room and k[0] != room}
            self.last_cue = {k: v for k, v in self.last_cue.items() if room and k[0] != room}
            self.repeat = deque((v for v in self.repeat if room and v[0] != room), maxlen=16)

    def mode(self, peer: Peer) -> str:
        default = self.s.cfg.companion_mode
        if default == "quiet":
            return default
        return self.modes.get((peer.room, peer.uid), default)

    def configure(self, peer: Peer, choice: str) -> str:
        key = peer.room, peer.uid
        if choice:
            value = MODE.get(choice, choice)
            if value not in MODE_NAME:
                raise Refused("可选 安静、自然、活跃、默认。")
            if value == "default":
                self.modes.pop(key, None)
            else:
                self.modes[key] = value
            self.clear(peer.room)
        if self.mode(peer) == "quiet":
            return "好，先安静陪你玩。有事叫我。"
        return f"这次同行是{MODE_NAME[self.mode(peer)]}模式。想清静就说「先别说话」。"

    def cancel_scene(self, room: str) -> None:
        task = self.pending.pop(room, None)
        if task and task is not asyncio.current_task():
            task.cancel()

    def heard(self, room: str, uuid: str = "", *, game: bool = False) -> None:
        self.last_chat[room] = time.monotonic()
        self.cancel_scene(room)
        if game:
            candidate = self.addressing.get(room)
            if candidate and candidate[0] != uuid:
                self.addressing.pop(room, None)
            window = self.windows.get(room)
            if window and (window.uuid != uuid or time.monotonic() >= window.until):
                self.windows.pop(room, None)

    def open(self, peer: Peer, uuid: str, *, implicit=False) -> None:
        cfg = self.s.cfg
        if peer.private or self.mode(peer) == "quiet" or not cfg.followup_seconds or not cfg.followup_turns:
            return
        self.windows[peer.room] = Window(
            uuid, time.monotonic() + cfg.followup_seconds, cfg.followup_turns, implicit
        )

    def take(self, peer: Peer, uuid: str, text: str) -> Window | None:
        w = self.windows.get(peer.room)
        if not w or w.uuid != uuid or w.until <= time.monotonic() or self.mode(peer) == "quiet":
            return None
        other = any(
            re.match(r"^@?" + re.escape(n) + r"(?:[，,、：:\s!！]+|$)", text, re.I)
            for n in self.s.engine.state.get("players", [])
            if n
        )
        if other or text.startswith(("/", "!", "#", "@", "＠")):
            self.windows.pop(peer.room, None)
            return None
        if w.left > 0:
            w.left -= 1
        if w.left == 0:
            self.windows.pop(peer.room, None)
        else:
            w.until = time.monotonic() + self.s.cfg.followup_seconds
        self.stats["followup"] += 1
        return w

    def _line(self, kind: str, data: dict, voice: dict) -> str:
        if voice.get(kind):
            return voice[kind]
        if kind in ("warning", "danger"):
            if data.get("mob") == "creeper":
                return "苦力怕！先拉开！"
            if data.get("mob") == "warden":
                return "有监守者，先别靠近。"
            return {
                "water": "快没气了，我先上去换口气！",
                "heat": "烫烫烫，我先躲一下！",
                "health": "我血不多了，先退一下！",
            }.get(data.get("reason"), "小心，先拉开！")
        return {
            "lost": "我跟丢了，等我一下？",
            "hurt": "你还好吗？先往我这边走。",
            "hungry": "我快饿扁了，身上还有吃的吗？",
        }.get(kind, "")

    def fresh(self, room: str, text: str, now: float) -> bool:
        norm = re.sub(r"[\W_]+", "", text.casefold())
        return bool(norm) and not any(
            k == room and norm == line and now - t < 360 for k, t, line in self.repeat
        )

    def react(self, data: dict, *, on_silent: Callable[[bool], None] | None = None) -> bool:
        s = self.s
        kind, peer = data.get("kind"), s.active_peer
        if not peer or kind not in (LOCAL | MOMENTS.keys()) or self.mode(peer) == "quiet":
            return False
        link = s.rooms.link(peer)
        room = s.rooms.active(peer.room)
        if (
            not link
            or not room
            or link.uuid != player_id(data.get("uuid", ""))
            or link.player != data.get("player")
        ):
            return False
        cfg, generation, ticket, session, scope = (
            s.cfg,
            s.generation,
            s.ticket,
            s.engine.session,
            s.route(peer.room),
        )
        prepared = s.voices.get((peer.room, peer.uid))
        voice = prepared.lines if prepared else {}

        def valid():
            return (
                s.alive
                and s.generation == generation
                and s.engine.online
                and s.engine.session == session
                and s.ticket == ticket
                and s.cfg is cfg
                and s.active_peer == peer
                and s.rooms.link(peer) is link
                and s.rooms.active(peer.room) is room
                and room.relay != "off"
                and s.routes.get(peer.room) == scope
                and s.rooms.can_control(peer)
                and self.mode(peer) != "quiet"
                and (not voice or s.voices.get((peer.room, peer.uid)) is prepared)
            )

        if not valid():
            return False
        now = time.monotonic()
        local = kind in LOCAL or kind in voice

        def together():
            escort = s.engine.state.get("escort") or {}
            return (
                not s.engine.state.get("danger")
                and not s.engine.state.get("suspended")
                and not s.engine.state.get("reflex")
                and not escort.get("lost")
                and not escort.get("searching")
                and escort.get("near", True)
                and escort.get("player") == link.player
                and not s.job
            )

        if not local and not together():
            return False
        lively = self.mode(peer) == "lively"
        if kind in EXTRA and not lively:
            return False
        key = (peer.room, kind)
        # A custom interval replaces both scene timers. No polling when it is zero.
        scene_gap = repeat_gap = cfg.scene_interval
        if scene_gap < 0:
            scene_gap, repeat_gap = (50, 240) if lively else (105, 480)
        if now - self.last_cue.get(key, -1e9) < (70 if local else repeat_gap):
            return False
        phrase = self._line(kind, data, voice)
        if local:
            if (
                not phrase
                or not self.fresh(peer.room, phrase, now)
                or (kind not in ("danger", "warning") and now - self.last_alert < 9)
            ):
                return False
            if not s.journal.allow(("alerts", peer.room), 3, 60):
                return False
            self.cancel_scene(peer.room)
            self.last_alert = now
        else:
            if (
                peer.room in s.brain.busy
                or "scene" in s.brain.busy
                or self.pending
                or not s.brain.can_call(scene=True)
                or now - self.last_scene < scene_gap
                or now - self.last_alert < (10 if lively else 18)
                or now - self.last_chat.get(peer.room, -1e9) < (7 if lively else 15)
            ):
                return False
            self.last_scene = now
        self.last_cue[key] = now
        epoch = self.epoch(peer.room)
        delivered = False
        may_speak = False

        async def speak():
            nonlocal delivered
            task = asyncio.current_task()

            def current():
                if not valid() or self.epochs.get(peer.room) is not epoch:
                    return False
                if local:
                    return time.monotonic() - now < 5
                return self.pending.get(peer.room) is task and together()

            def silent():
                nonlocal may_speak
                self.stats["silent"] += 1
                may_speak = current()

            try:
                if not current():
                    return
                if kind in voice and await s.current_voice(peer) is not prepared:
                    return
                reply = phrase if local else await s.brain.scene(peer, s.engine.state, MOMENTS[kind], current)
                if not current() or not self.fresh(peer.room, reply, time.monotonic()):
                    silent()
                    return
                delivered = await s.game_reply(
                    peer, reply, guard=current, receipt=bool(on_silent and cfg.report_tasks)
                )
                if delivered:
                    self.stats["instant" if local else "spoken"] += 1
                    self.repeat.append((peer.room, time.monotonic(), re.sub(r"[\W_]+", "", reply.casefold())))
                    if (not local or kind in {"hungry", "found", "hurt"}) and current():
                        self.open(peer, link.uuid, implicit=True)
                else:
                    silent()
            except asyncio.CancelledError:
                self.stats["interrupted"] += 1
                raise
            except Refused:
                silent()
            finally:
                if self.pending.get(peer.room) is task:
                    self.pending.pop(peer.room, None)

        task = s.spawn(speak(), peer.room)
        if not local and task:
            self.pending[peer.room] = task
        if task and on_silent:
            receipt_scope = s.receipt_scopes.setdefault(peer.room, object())

            # A player can interrupt before speak() even starts. A completed build still
            # deserves one factual receipt, without speaking over the new conversation.
            def finish(_task):
                if (
                    not delivered
                    and s.alive
                    and s.receipt_scopes.get(peer.room) is receipt_scope
                    and s.rooms.active(peer.room) is room
                    and s.rooms.link(peer) is link
                    and s.rooms.can_control(peer)
                ):
                    on_silent(may_speak and valid() and together())

            task.add_done_callback(finish)
        return bool(task)
