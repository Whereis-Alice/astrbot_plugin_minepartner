"""Room grants, identity verification and a bounded, private transcript per room."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .settings import NAME, PLATFORMS, Refused, clean, player_id


@dataclass(frozen=True)
class Peer:
    room: str
    umo: str
    platform: str
    uid: str
    name: str
    private: bool
    admin: bool = False
    public_call: bool = field(default=False, compare=False)

    @classmethod
    def of(cls, event: Any) -> Peer | None:
        platform = event.get_platform_name()
        uid = str(event.get_sender_id() or "")
        private = event.is_private_chat()
        target = uid if private else str(event.get_group_id() or "")
        if (
            platform not in PLATFORMS
            or not uid
            or not target
            or uid == str(event.get_self_id())
            or not event.get_platform_id()
        ):
            return None
        # Group members share the channel even with unique_session enabled. Preserve
        # the real UMO for provider/persona resolution and active delivery.
        room = json.dumps(
            [str(event.get_platform_id()), "dm" if private else "group", target],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return cls(
            room,
            str(event.unified_msg_origin),
            platform,
            uid,
            clean(event.get_sender_name(), 24) or "旅人",
            private,
            event.is_admin(),
        )


@dataclass
class Room:
    key: str
    umo: str
    platform: str
    private: bool
    relay: str = "prefix"
    control: str = "bound"
    enabled: bool = True

    @property
    def title(self) -> str:
        instance, _, target = json.loads(self.key)
        return f"{instance} · {'私聊' if self.private else '群聊'} {target}"


@dataclass
class Link:
    uid: str
    nickname: str
    player: str
    uuid: str
    umo: str


@dataclass
class PublicChannel:
    """A game-only conversation borrowing a live grant, never a QQ destination."""

    source: Room
    binding: Link
    room: Room
    link: Link
    marks: dict[str, dict] = field(default_factory=dict)


@dataclass
class Line:
    at: int
    source: str
    author: str
    text: str

    def show(self) -> str:
        clock = time.strftime("%H:%M", time.localtime(self.at))
        return f"{clock} [{self.source}] {self.author}：{self.text}"


class Journal:
    def __init__(self, history_lines: int = 0) -> None:
        self.lines: dict[str, deque[Line]] = {}
        self.capacity = max(100, history_lines)
        self.seen: dict[tuple, float] = {}
        self.rates: dict[tuple, deque] = {}

    def resize(self, history_lines: int) -> None:
        # Keep a small local log for /mp log and snapshots even with model history off.
        self.capacity = max(100, history_lines)
        for rows in self.lines.values():
            while len(rows) > self.capacity:
                rows.popleft()

    def remember(self, key: str, source: str, author: str, text: str) -> None:
        rows = self.lines.setdefault(key, deque())
        rows.append(Line(int(time.time()), source, clean(author, 48), clean(text, 420)))
        if len(rows) > self.capacity:
            rows.popleft()

    def recent(self, key: str, n: int, minutes: int) -> list[Line]:
        if n <= 0:
            return []
        cutoff = time.time() - minutes * 60
        result = []
        for row in reversed(self.lines.get(key, ())):
            if row.at < cutoff:
                continue
            result.append(row)
            if len(result) == n:
                break
        result.reverse()
        return result

    def prune(self, minutes: int) -> None:
        cutoff = time.time() - minutes * 60
        for key, rows in list(self.lines.items()):
            while rows and rows[0].at < cutoff:
                rows.popleft()
            if not rows:
                self.drop(key)
        now = time.monotonic()
        self.seen = {k: v for k, v in self.seen.items() if v > now}
        self.rates = {k: v for k, v in self.rates.items() if v and v[-1] > now - 120}

    def drop(self, key: str) -> None:
        self.lines.pop(key, None)

    def once(self, key: tuple, ttl: float = 90) -> bool:
        now = time.monotonic()
        if self.seen.get(key, 0) > now:
            return False
        if len(self.seen) >= 1024:
            self.seen = dict([(k, v) for k, v in self.seen.items() if v > now][-800:])
        self.seen[key] = now + ttl
        return True

    def allow(self, key: tuple, n: int, seconds: float) -> bool:
        now = time.monotonic()
        if len(self.rates) >= 1024 and key not in self.rates:
            self.rates.pop(next(iter(self.rates)))
        times = self.rates.setdefault(key, deque())
        while times and times[0] <= now - seconds:
            times.popleft()
        if len(times) >= n:
            return False
        times.append(now)
        return True


class Rooms:
    """A server switch changes the entire namespace, including approvals and marks."""

    def __init__(self, path: Path, world: str):
        self.path = path
        self.world = world
        self.rooms: dict[str, Room] = {}
        self.links: dict[str, dict[str, Link]] = {}
        self.marks: dict[str, dict[str, dict]] = {}
        self.public: dict[str, PublicChannel] = {}
        self.pending: dict[str, tuple[Room, float]] = {}
        self.challenges: dict[tuple[str, str], tuple[Link, str, float, int]] = {}
        self._db: dict[str, dict] = {}
        self._save = asyncio.Lock()

    async def load(self) -> None:
        if self.path.exists():
            self._db = json.loads(await asyncio.to_thread(self.path.read_text, encoding="utf-8"))
        self._restore()

    def switch(self, world: str) -> Rooms:
        # All server namespaces share one atomic writer, including any in-flight save.
        other = Rooms(self.path, world)
        other._db, other._save = self._db, self._save
        other._restore()
        return other

    def _restore(self) -> None:
        record = self._db.get(self.world, {})
        self.rooms = {r["key"]: Room(**r) for r in record.get("rooms", [])}
        self.links = {k: {d["uid"]: Link(**d) for d in v} for k, v in record.get("links", {}).items()}
        self.marks = record.get("marks", {})

    async def save(self) -> None:
        async with self._save:
            self._db[self.world] = {
                "rooms": [asdict(r) for r in self.rooms.values()],
                "links": {k: [asdict(link) for link in links.values()] for k, links in self.links.items()},
                "marks": self.marks,
            }
            payload = json.dumps(self._db, ensure_ascii=False, separators=(",", ":"))
            writer = asyncio.create_task(asyncio.to_thread(self._write, payload))
            try:
                await asyncio.shield(writer)
            except asyncio.CancelledError:
                await writer
                raise

    def _write(self, payload: str) -> None:
        path = self.path.with_suffix(".tmp")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as file:
            if os.name != "nt":
                os.chmod(path, 0o600)
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(path, self.path)

    def active(self, key: str) -> Room | None:
        if channel := self.public.get(key):
            source, binding = channel.source, channel.binding
            if (
                self.rooms.get(source.key) is source
                and source.enabled
                and source.private
                and source.relay != "off"
                and source.control in ("all", "bound")
                and self.links.get(source.key, {}).get(binding.uid) is binding
                and channel.link.uuid == binding.uuid
            ):
                return channel.room
            return None
        room = self.rooms.get(key)
        return room if room and room.enabled else None

    def public_channel(self, source: Room, binding: Link, player: str) -> tuple[Peer, Room, Link]:
        # The MC identity is safe to use with the default persona and a separate journal.
        # The QQ account, nickname, UMO and private landmarks stay on the source binding.
        key = "@mc-bound/" + binding.uuid
        channel = self.public.get(key)
        if not channel or channel.binding is not binding or channel.source is not source:
            channel = self.public[key] = PublicChannel(
                source,
                binding,
                Room(key, "", "minecraft", False),
                Link(binding.uuid, player, player, binding.uuid, ""),
            )
        channel.link.player = channel.link.nickname = player
        peer = Peer(key, "", "minecraft", binding.uuid, player, False, public_call=True)
        return peer, channel.room, channel.link

    def landmarks(self, key: str, *, create=False) -> dict[str, dict]:
        if channel := self.public.get(key):
            return channel.marks
        return self.marks.setdefault(key, {}) if create else self.marks.get(key, {})

    def request(self, peer: Peer) -> None:
        self.expire()
        if len(self.pending) >= 32 and peer.room not in self.pending:
            raise Refused("待审批会话已满，请联系管理员。")
        self.pending[peer.room] = (
            Room(peer.room, peer.umo, peer.platform, peer.private),
            time.monotonic() + 900,
        )

    def expire(self) -> None:
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[1] > now}
        self.challenges = {k: v for k, v in self.challenges.items() if v[2] > now}

    def approve(self, key: str) -> Room:
        self.expire()
        if key not in self.pending:
            raise Refused("申请已失效，请重新发送 /mp apply。")
        room = self.pending[key][0]
        if key in self.rooms:
            raise Refused("此会话已登记，请管理已有连接。")
        if len(self.rooms) >= 16:
            raise Refused("最多登记 16 个会话。")
        self._check_public(room)
        self.rooms[key] = room
        del self.pending[key]
        return room

    def _check_public(self, room: Room) -> None:
        if not room.private and any(
            x.enabled and not x.private and x.key != room.key for x in self.rooms.values()
        ):
            raise Refused("已有公开群聊。请先暂停原群，防止跨群转发。")

    def edit(self, key: str, relay: str, control: str, enabled: bool) -> None:
        room = self.rooms.get(key)
        if (
            not room
            or relay not in ("prefix", "all", "off")
            or control not in ("bound", "admin", "all")
            or type(enabled) is not bool
        ):
            raise Refused("会话或同步选项无效。")
        if enabled:
            self._check_public(room)
        room.relay, room.control, room.enabled = relay, control, enabled
        if not enabled:
            self.challenges = {k: v for k, v in self.challenges.items() if k[0] != key}

    def forget(self, key: str) -> None:
        self.rooms.pop(key, None)
        self.pending.pop(key, None)
        self.links.pop(key, None)
        self.marks.pop(key, None)
        self.challenges = {k: v for k, v in self.challenges.items() if k[0] != key}

    def link(self, peer: Peer) -> Link | None:
        if channel := self.public.get(peer.room):
            if peer.uid == channel.link.uuid and peer.platform == "minecraft" and self.active(peer.room):
                return channel.link
            return None
        return self.links.get(peer.room, {}).get(peer.uid)

    def by_uuid(self, key: str, uuid: str) -> Link | None:
        return next((v for v in self.links.get(key, {}).values() if v.uuid == player_id(uuid)), None)

    def can_control(self, peer: Peer) -> bool:
        room = self.active(peer.room)
        return bool(
            room and (peer.admin or room.control == "all" or (room.control == "bound" and self.link(peer)))
        )

    def issue(self, peer: Peer, player: str, uuid: str) -> str:
        self.expire()
        if not self.active(peer.room) or not NAME.fullmatch(player) or not player_id(uuid):
            raise Refused("请先接入会话，并确认该玩家已在线。")
        if len(self.challenges) >= 128:
            raise Refused("申请过多，稍后再试。")
        code = f"{secrets.randbelow(1000000):06d}"
        link = Link(peer.uid, peer.name, player, player_id(uuid), peer.umo)
        self.challenges[peer.room, peer.uid] = (link, code, time.monotonic() + 120, 0)
        return code

    def confirm(self, peer: Peer, code: str) -> Link:
        self.expire()
        key = (peer.room, peer.uid)
        if not self.active(peer.room) or key not in self.challenges:
            raise Refused("请先用 /mp bind 游戏名 申请验证码，有效期 2 分钟。")
        link, expected, until, tries = self.challenges.pop(key)
        if not code.isascii() or not secrets.compare_digest(code, expected):
            if tries < 3:
                self.challenges[key] = (link, expected, until, tries + 1)
            raise Refused("验证码不正确。")
        existing = self.by_uuid(peer.room, link.uuid)
        if existing and existing.uid != peer.uid:
            raise Refused("本会话中该玩家已绑定，请先解除原绑定。")
        if peer.private and any(
            r.private and r.key != peer.room and self.by_uuid(r.key, link.uuid) for r in self.rooms.values()
        ):
            raise Refused("该玩家已有专属私聊，请先解除原绑定。")
        if self.link(peer) and self.link(peer).uuid != link.uuid:
            raise Refused("更换玩家前请先 /mp unbind。")
        self.links.setdefault(peer.room, {})[peer.uid] = link
        return link

    def unlink(self, room: str, uid: str) -> None:
        self.challenges.pop((room, uid), None)
        self.links.get(room, {}).pop(uid, None)
