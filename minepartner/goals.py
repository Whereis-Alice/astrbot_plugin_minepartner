"""Inventory goals and ordered, owner-scoped work. No raw chat or model prompts on disk."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .brain import template_costs
from .diagnostics import LABELS, SECRET, engine_detail, trace_id, tracing
from .intent import (
    MATERIAL,
    SELECTION,
    STRUCTURES,
    TIMBER,
    autonomy_order,
    discussion,
    local,
    local_plan,
    login_order,
    validate,
)
from .rooms import Peer
from .settings import Refused, Settings, clean, player_id

# Delay only typed tasks. A look direction, demolition order or command is valid
# in its original turn only. Non-repeatable jobs are never retried on their own.
REPEATABLE = {"obtain", "supply", "seek", "equip", "gear", "come", "follow", "guard"}
ONCE = {
    "collect",
    "make",
    "craft",
    "prepare",
    "build",
    "door",
    "give",
    "eat",
    "sleep",
    "tend",
    "enter",
    "exit",
    "organize",
    "bedspawn",
}
# Match workshop.treeLogs. Bamboo, nether planks and stripped logs are separate items.
TREE_SPECIES = "oak birch spruce jungle acacia dark_oak cherry mangrove pale_oak".split()
WOOD = {"logs": tuple(x + "_log" for x in TREE_SPECIES), "planks": tuple(x + "_planks" for x in TREE_SPECIES)}


def quantity(stock: dict, item: str) -> int:
    return sum(stock.get(k, 0) for k in WOOD.get(item, (item,)))


DISPLAY = {v: k for k, v in {**MATERIAL, **STRUCTURES}.items()} | {
    "logs": "原木",
    "planks": "木板",
    "bed": "床",
    "door": "门",
    "water": "水源",
    "coal": "煤炭",
    "oak_log": "橡木原木",
    "cabin": "林间小屋",
    "camp": "营地",
}
STATES = {
    "waiting": "排队中",
    "active": "执行中",
    "paused": "已暂停",
    "blocked": "待处理",
    "review": "待核对",
}
COMMANDS = {
    "tasks": "list",
    "queue": "list",
    "待办": "list",
    "待办列表": "list",
    "任务队列": "list",
    "查看待办": "list",
    "我的待办还有什么": "list",
    "我的待办": "list",
    "还有哪些待办": "list",
    "还有哪些任务": "list",
    "待办做到哪了": "list",
    "看看待办": "list",
    "查待办": "list",
    "查看任务队列": "list",
    "现在做到哪了": "list",
    "还有什么任务": "list",
    "任务进度": "list",
    "待办进度": "list",
    "queue pause": "pause",
    "暂停一下待办": "pause",
    "暂停待办": "pause",
    "暂停队列": "pause",
    "先别做了": "pause",
    "queue resume": "resume",
    "继续待办": "resume",
    "继续队列": "resume",
    "恢复待办": "resume",
    "queue skip": "skip",
    "跳过当前任务": "skip",
    "跳过这项": "skip",
    "跳过当前待办": "skip",
    "queue clear": "clear",
    "清空待办": "clear",
    "清空队列": "clear",
}
PREFIX = re.compile(
    r"^(queue next |queue |优先待办|优先加入待办|插队|加入待办|添加待办|加个待办|排队|待办|忙完(?:以后|后)?再?|做完(?:这个|这件事|手头的事)?(?:以后|之后|后)?再)[：:，,、\s]*",
    re.I,
)


_QUEUE_VERBS = {
    "取消": "remove",
    "移除": "remove",
    "删除": "remove",
    "删掉": "remove",
    "置顶": "top",
    "暂停": "pause",
    "继续": "resume",
    "恢复": "resume",
}
_QVERB = "(?:" + "|".join(_QUEUE_VERBS) + ")"
_QNUMBER = r"(?:编号\s*)?#?([1-9]\d{0,11})(?:号)?"


def _queue_body(line: str) -> str:
    body = line.strip().rstrip("。!！").strip()
    if discussion(body):
        return ""
    if PREFIX.match(body):
        return body
    if addressed := re.fullmatch(r"([\w·-]{1,12})[，,]\s*(.+)", body):
        if not re.search(
            r"别|不|如果|假如|假设|怎么|能否|取消|先|做|要|问|说|请|给|帮|上号|待办|排队|举例|例如",
            addressed[1],
        ):
            return addressed[2]
    return body


def queue_control(line: str) -> dict | None:
    """Match a complete control request. A task number is not a list position."""
    body = _queue_body(line)
    body = re.sub(r"^(?:请你|请|麻烦你|你先|你)?(?:帮我)?", "", body).lower().strip()
    if COMMANDS.get(body.rstrip("？?")) == "list":
        return {"kind": "list"}
    if action := COMMANDS.get(body):
        return {"kind": action}
    if m := re.fullmatch(r"queue (drop|top|resume|pause)\s+#?([1-9]\d{0,11})", body):
        return {"kind": "remove" if m[1] == "drop" else m[1], "id": int(m[2])}
    bare = body.removesuffix("吧")
    if re.fullmatch(
        r"(?:(?:把|将)?(?:我的)?(?:待办(?:列表)?|任务队列|队列|排队的任务)(?:给我)?"
        r"(?:(?:全(?:部)?|都|统统|全部都)?(?:清空|清除干净)|(?:全(?:部)?|都|统统|全部都)(?:清|清掉|取消|删除|删掉|移除))"
        r"|(?:清空|清除全部|删除所有|全部取消|取消所有|取消全部)(?:我的)?(?:全部|所有)?(?:待办(?:列表)?|任务队列|队列))"
        r"(?:了|掉|一下)?",
        bare,
    ):
        return {"kind": "clear"}
    if m := re.fullmatch(rf"({_QVERB})(?:我的)?待办\s*{_QNUMBER}", bare):
        return {"kind": _QUEUE_VERBS[m[1]], "id": int(m[2])}
    if m := re.fullmatch(rf"(?:把|将)?(?:我的)?待办\s*{_QNUMBER}\s*({_QVERB})(?:了|一下)?", bare):
        return {"kind": _QUEUE_VERBS[m[2]], "id": int(m[1])}
    return None


def parse_queue(line: str) -> dict | None:
    if control := queue_control(line):
        return control
    body = _queue_body(line)
    body = re.sub(
        r"^(?:请你|请|麻烦你|你先|帮我|你)(?=加入待办|忙完|做完这个|把.+加入待办)",
        "",
        body,
    )
    if m := re.fullmatch(
        r"(?:把)?(.+?)(?:加入|放进|放到|加到)(?:我的)?(?:待办(?:列表)?|任务队列)(?:里)?", body
    ):
        body = "待办 " + m[1]
    if not (prefix := PREFIX.match(body)):
        return None
    text = body[prefix.end() :].strip()
    if not text or SECRET.search(text):
        raise Refused("请说明待办目标，例如「待办 备齐一把石镐，然后备齐16根火把」。")
    kind = "next" if prefix[1].lower().startswith(("优先", "插队", "queue next")) else "append"
    steps = local_plan(text) or [local(text)]
    if not all(steps):
        if re.search(r"拆|管理员|不要|取消|[？?]|指令|会不会|命令|\bdig\b|\bcmd\b|\bcommand\b", text, re.I):
            raise Refused("这不是明确的可排队目标，请单独说明。")
        return {"kind": kind, "plan": text}
    return {"kind": kind, "steps": steps}


def receipt_query(text: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:[\w·-]{1,12}[，,]\s*)?(?:请|帮我)?(?:查一下|看看|查看|查)?"
            r"(?:回执|任务回执|receipts|最近完成了什么任务|(?:我|我的)?(?:上次|上个|刚才的?|刚刚的?|之前的?)?"
            r"(?:任务|待办)(?:做完了?吗|完成了?吗|做完了?没|完成了?没|结果(?:如何|怎么样)?))"
            r"[？?！!。]*",
            text.strip(),
            re.I,
        )
    )


def personal_request(text: str) -> bool:
    """Classify before a QQ relay can publish the request or the host's reply."""
    if receipt_query(text) or re.search(
        r"(?:清空|取消|删除|移除|暂停|恢复|继续|置顶|加入|查看)(?:我的)?(?:待办|任务队列|队列)"
        r"|(?:待办|任务队列)\s*(?:#?[0-9]+|进度|结果)",
        text,
    ):
        return True
    try:
        return bool(parse_queue(text) or login_task(text))
    except Refused:
        # A malformed request should be explained in QQ, never sent to the game.
        return True


def login_task(line: str) -> dict | None:
    """Only carry over an explicit errand, never a query, a live target or queue management."""
    text = login_order(line)
    if not text or autonomy_order(text) or SECRET.search(text):
        return None
    text = re.sub(r"^(?:先|去)(?=帮我|给我|跟|保护|准备|备齐|做|找|收集)", "", text)
    request = parse_queue("queue " + text)
    if not request:
        return None
    if request.get("plan") and not re.match(
        r"^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:去|自己去)?(?:找|备|准备|凑|收集|做|制作|合成|弄|挖|采|砍|整备|穿|搭|建|盖)",
        text,
    ):
        return None
    if any(step["op"] not in REPEATABLE | ONCE or "pos" in step for step in request.get("steps", [])):
        return None
    return {**request, "kind": "next"}


def title(step: dict) -> str:
    op = step["op"]
    target = step.get("item") or step.get("name") or ""
    name = DISPLAY.get(target, target)
    if step.get("select"):
        name = SELECTION[step["select"]] + name
    count = f" ×{step['count']}" if step.get("count") else ""
    verb = "另外准备" if step.get("fresh") else "交给我" if op == "give" else LABELS.get(op, op)
    wood = next((label for label, key in TIMBER.items() if key == step.get("wood")), "")
    return (verb + (" " + wood + name if name else "") + count).strip()


def row_title(row: dict) -> str:
    step = row["step"]
    if "extra" in row:
        return title({**step, "count": row["extra"], "fresh": True})
    return title(step)


def prerequisite(new: list[dict], step: dict) -> dict | None:
    """Only link consumers to matching outputs in this request. Other errands stay movable."""
    if step.get("select"):
        return None
    for row in reversed(new):
        prior = row["step"]
        if step["op"] == "build" and prior["op"] in ("supply", "prepare") and step["name"] == prior["name"]:
            return row
        if step["op"] in ("give", "equip") and step["item"] == prior.get("item"):
            if prior["op"] in ("obtain", "collect", "make", "craft"):
                return row
            if prior["op"] == "give":
                break
    return None


def unmet(step: dict, data: dict, text: str) -> str:
    """Validate the last action independently of the human-readable message."""
    op = step["op"]
    if op not in ("give", "supply", "obtain", "enter", "exit", "organize", "bedspawn", "prospect"):
        return ""
    supplied = "proof" in data
    proof = data.get("proof")
    if not isinstance(proof, dict) or proof.get("op") != op:
        proof = {}
    if op == "bedspawn":
        return "" if proof.get("confirmed") is True else "未收到重生点确认，可能已设置或被服务器拒绝"
    if op == "prospect":
        valid = (
            proof.get("item") == step["item"]
            and type(proof.get("gained")) is int
            and proof["gained"] >= step["count"]
            and type(proof.get("steps")) is int
            and proof["steps"] >= 0
            and type(proof.get("mined")) is int
            and proof["mined"] > 0
        )
        return "" if valid else "未确认本次采矿产物入包"
    if op == "organize":
        free, gained = proof.get("free"), proof.get("gained")
        valid = type(free) is int and type(gained) is int and 0 <= gained <= free <= 36
        return "" if valid else "未确认背包整理结果"
    if op in ("enter", "exit"):
        at = proof.get("outside" if op == "exit" else "inside")
        if step.get("player") and str(proof.get("player", "")).lower() != str(step["player"]).lower():
            return "未确认已跟随指定玩家出屋" if op == "exit" else "未确认已跟随指定玩家进屋"
        return (
            ""
            if isinstance(at, list) and len(at) == 3 and all(type(v) is int for v in at)
            else ("未确认已到达室外" if op == "exit" else "未确认已进入屋内")
        )
    old = text.split("；")[-1]
    if op == "give":
        item, player, n = step["item"], step["player"], step["count"]
        if supplied:
            ok = (
                proof.get("item") == item
                and type(proof.get("count")) is int
                and proof["count"] == n
                and str(proof.get("player")).casefold() == player.casefold()
                and bool(step.get("uuid"))
                and player_id(proof.get("uuid")) == step["uuid"]
            )
        else:
            expected = f"已向 {player} 抛出 {item} ×{n}，看到 {player} 拾取了对应物品 ×{n}"
            ok = old.casefold() == expected.casefold()
        return "" if ok else "未确认对方拾取"
    if op == "supply":
        targets = template_costs()[step["name"]]
        if supplied:
            wood = proof.get("wood", "oak")
            if wood not in TIMBER.values() or wood != step.get("wood", wood):
                return "未确认蓝图材料，请先核对背包"
            targets = {wood + k[3:] if k.startswith("oak_") else k: n for k, n in targets.items()}
            stock = proof.get("stock")
            ok = proof.get("name") == step["name"] and (
                proof.get("creative") is True
                or (
                    isinstance(stock, dict)
                    and all(type(stock.get(k)) is int and stock[k] >= n for k, n in targets.items())
                )
            )
        else:
            ok = (
                step.get("wood", "oak") == "oak"
                and old == f"已备齐 {step['name']} 蓝图材料 ×{sum(targets.values())}"
            )
        return "" if ok else "未确认蓝图材料，请先核对背包"
    item, n = step["item"], step["count"]
    if supplied:
        ok = (
            proof.get("item") == item
            and type(proof.get("target")) is int
            and proof["target"] == n
            and type(proof.get("held")) is int
            and proof["held"] >= n
        )
    else:
        held = re.fullmatch(rf"已备齐 {re.escape(item)} ×([0-9]+)，目标 {n}", old)
        ok = held and int(held[1]) >= n
    return "" if ok else "未确认目标数量，请先核对背包"


def key(*values: str) -> str:
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


@dataclass
class Grant:
    peer: Peer
    link: Any


class Goals:
    def __init__(self, service, home: Path):
        self.s = service
        self.path = home / "goals.json"
        self.boards: dict[str, dict] = {}
        self.grants: dict[str, Grant] = {}
        self.serial = 0
        self.revision = secrets.token_hex(8)
        self.dirty = False
        self.writing = asyncio.Lock()
        self.editing = asyncio.Lock()
        self.driving = False
        self.corrupt = False

    @property
    def board(self) -> dict:
        return self.boards.setdefault(key(self.s.cfg.world), {"rows": [], "recent": []})

    @property
    def rows(self) -> list[dict]:
        return self.board["rows"]

    def owner(self, peer: Peer) -> str:
        link = self.s.rooms.link(peer)
        return key(self.s.cfg.world, peer.room, peer.uid, link.uuid if link else "")

    @staticmethod
    def panel(peer: Peer) -> bool:
        return peer.room == "@panel" and peer.platform == "dashboard" and peer.admin

    def changed(self):
        self.revision = secrets.token_hex(8)
        self.dirty = True

    def validate_row(self, row: dict, ids: set, *, completed: bool) -> None:
        step = row["step"]
        number = row["id"]
        if (
            not isinstance(step, dict)
            or step.get("op") not in REPEATABLE | ONCE
            or not isinstance(row["status"], str)
            or row["status"] not in ({"done"} if completed else STATES)
            or not re.fullmatch("[a-f0-9]{64}", row["owner"])
            or type(number) is not int
            or not 1 <= number <= self.serial
            or number in ids
            or ("requires" in row and (type(row["requires"]) is not int or row["requires"] not in ids))
            or (
                "extra" in row
                and (
                    step["op"] != "obtain"
                    or step.get("fresh")
                    or type(row["extra"]) is not int
                    or not 1 <= row["extra"] <= step["count"]
                )
            )
            or (
                "product" in row
                and (
                    not isinstance(row["product"], str)
                    or not re.fullmatch(r"[0-9a-f]{24}", row["product"])
                    or step["op"] not in ("obtain", "give", "make", "craft")
                )
            )
            or type(row["time"]) is not int
            or not 0 <= row["time"] <= 10**11
            or type(row["attempt"]) is not int
            or row["attempt"] < 0
            or row["source"] not in ("管理页", "游戏", "QQ")
            or not re.fullmatch(r"T[a-zA-Z0-9-]{1,32}", row["trace"])
            or any(
                not isinstance(row[k], str) or len(row[k]) > 128 or SECRET.search(row[k])
                for k in ("reason", "dimension")
            )
            or any(type(row.get(k, False)) is not bool for k in ("corrected", "detour", "pause_after"))
            or type(row.get("retry_at", 0)) not in (float, int)
            or not 0 <= row.get("retry_at", 0) < 10**11
            or set(step) & {"pos", "end", "ordered"}
            or (step.get("player") and step["player"] != "me")
        ):
            raise ValueError
        # Configuration and inventory are rechecked on dispatch. A later setting
        # change must not make the original goals file unreadable.
        checked = validate([step], Settings(allow_storage=True), {}, "me")[0]
        if step != checked or any(type(checked[k]) is not type(v) for k, v in step.items()):
            raise ValueError
        ids.add(number)

    async def load(self):
        if not self.path.exists():
            return
        try:
            stored = json.loads(await asyncio.to_thread(self.path.read_text, encoding="utf-8"))
            self.serial = stored["serial"]
            if type(self.serial) is not int or not 0 <= self.serial < 10**12:
                raise ValueError
            ids = set()
            for world, board in stored["boards"].items():
                if (
                    not re.fullmatch("[a-f0-9]{64}", world)
                    or not isinstance(board["rows"], list)
                    or not isinstance(board["recent"], list)
                ):
                    raise ValueError
                seen = {}
                for row in board["rows"]:
                    self.validate_row(row, ids, completed=False)
                    if "requires" in row:
                        parent = seen.get(row["requires"])
                        if (
                            not parent
                            or parent["owner"] != row["owner"]
                            or parent["trace"] != row["trace"]
                            or not prerequisite([parent], row["step"])
                        ):
                            raise ValueError
                    seen[row["id"]] = row
                    self._park(row, "插件已重载，请确认后继续")
                for row in board["recent"]:
                    self.validate_row(row, ids, completed=True)
            self.boards = stored["boards"]
        except (ValueError, KeyError, AttributeError, OSError, TypeError, OverflowError, RecursionError):
            self.corrupt = True
            self.s.note("warning", "待办文件无法读取，保留原文件。其他行动仍可使用。")

    def _write(self, payload: str):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as f:
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, self.path)

    async def flush(self):
        async with self.writing:
            if not self.dirty or self.corrupt:
                return
            rev = self.revision
            data = json.dumps({"serial": self.serial, "boards": self.boards}, ensure_ascii=False)
            writer = asyncio.create_task(asyncio.to_thread(self._write, data))
            try:
                await asyncio.shield(writer)
            except asyncio.CancelledError:
                await writer
                raise
            except OSError as exc:
                raise Refused("待办未能保存，请检查插件数据目录。") from exc
            if self.revision == rev:
                self.dirty = False

    def _park(self, row: dict, reason: str):
        if row["status"] in ("active", "waiting"):
            review = row["status"] == "active" and row["step"]["op"] in ONCE
            row.update(status="review" if review else "paused", reason=reason)
            self.changed()

    def detach(self, reason="连接已变化，请确认后继续", *, room=""):
        # Called synchronously on a world change, identity revocation, emergency
        # stop or shutdown. Never automatically grant a new session an old order.
        owners = {k for k, g in self.grants.items() if not room or g.peer.room == room}
        for board in self.boards.values():
            for row in board["rows"]:
                if row["owner"] in owners:
                    self._park(row, reason)
        for owner in owners:
            self.grants.pop(owner, None)

    def visible(self, peer: Peer | None, rows: list[dict]) -> list[dict]:
        if not peer or self.panel(peer):
            return list(rows)
        owner = self.owner(peer)
        return [row for row in rows if row["owner"] == owner]

    def delay(self, row: dict, now: float, clock: float) -> str:
        if not self.s.engine.online:
            return "等待本次上号完成" if self.s.engine.desired else "等待游戏连接"
        retry = row.get("retry_at", 0) - now
        if retry > 0:
            return f"避险后等待复查，{math.ceil(retry)} 秒后重试"
        grant = self.grants.get(row["owner"])
        s = self.s
        if s.owner and s.lease > clock and grant and not s.same_controller(grant.peer, s.owner):
            return f"等待当前玩家交接，约 {math.ceil(s.lease - clock)} 秒"
        return ""

    def view(self, peer: Peer | None = None) -> dict:
        now, clock = time.time(), time.monotonic()
        visible = self.visible(peer, self.rows)
        prior = {}

        def public(row):
            data = {
                k: row[k]
                for k in ("id", "status", "source", "reason", "time", "dimension", "trace", "requires")
                if k in row
            }
            if row.get("requires"):
                data["reason"] = f"等待前置任务 #{row['requires']} 完成"
            if row.get("product") and row["step"]["op"] == "give":
                data["fresh_delivery"] = True
            data["title"] = row_title(row)
            data["retryable"] = row["step"]["op"] in REPEATABLE
            data["authorized"] = row["owner"] in self.grants or row["source"] == "管理页"
            if row["status"] == "active" and row.get("pause_after"):
                data.update(pause_after=True, reason="当前项完成后暂停")
            if row["status"] == "waiting" and not row.get("requires"):
                if ahead := prior.get(row["owner"]):
                    data["reason"] = f"等待 #{ahead} 完成或移除"
                elif wait := self.delay(row, now, clock):
                    data["reason"] = wait
            prior.setdefault(row["owner"], row["id"])
            return data

        upcoming = self.ready(dispatch=True)
        return {
            "revision": self.revision,
            "next_id": upcoming["id"] if upcoming and upcoming in visible else None,
            "items": [public(row) for row in visible],
            "recent": [public(row) for row in self.visible(peer, self.board["recent"])[:8]],
            "error": "待办文件无法读取，已保留原文件" if self.corrupt else "",
        }

    def summary(self, peer: Peer) -> str:
        data = self.view(peer)
        result = []
        for row in data["items"][:12]:
            label = f"#{row['id']} {STATES[row['status']]} · {row['title']}"
            if row.get("reason"):
                label += " · " + row["reason"]
            if row["status"] == "active":
                progress = (self.s.engine.state.get("task") or {}).get("progress")
                if progress:
                    label += (
                        f" · {clean(progress.get('note'), 48)} {progress.get('done')}/{progress.get('total')}"
                    )
            result.append(label)
        if not result:
            result.append("目前没有待办。")
        if len(data["items"]) > 12:
            result.append(f"还有 {len(data['items']) - 12} 项，可在管理页查看。")
        if data["recent"]:
            result.append("最近完成 · " + "、".join(row["title"] for row in data["recent"][:3]))
        return "\n".join(result)

    def normalize(self, peer: Peer, steps: list[dict]) -> list[dict]:
        s = self.s
        link = s.rooms.link(peer)
        result = []
        for raw in steps:
            if not isinstance(raw, dict) or raw.get("op") not in REPEATABLE | ONCE:
                raise Refused(
                    "待办可排备料、寻找、合成、交付、整备和施工等目标。拆除、指令等请在现场单独下达。"
                )
            if raw.get("pos") is not None or raw.get("end") is not None:
                raise Refused("待办按目标自动选址。指定位置的操作请直接下达。")
            step = validate([raw], s.cfg, s.engine.state, link.player if link else "")[0]
            if step["op"] in ("give", "come", "follow", "guard") or (
                step["op"] in ("enter", "exit") and "player" in step
            ):
                if not link or step.get("player", "").lower() != link.player.lower():
                    raise Refused("延后交付、会合与护卫仅支持自己绑定的角色。")
                step["player"] = "me"
            if step["op"] == "make" and not step.get("bench"):
                step = {**step, "op": "obtain", "fresh": True}
            result.append(step)
        if not result:
            raise Refused("待办里还没有任务。")
        return result

    def pending(self, peer: Peer, number=None) -> list[dict]:
        return [
            row["step"]
            for row in self.visible(peer, self.rows)
            if row["status"] in ("paused", "blocked") and (number is None or row["id"] == number)
        ]

    def product(self, number: int) -> str:
        return next(
            (
                r["product"]
                for r in self.rows
                if r["id"] == number and r["status"] == "active" and r.get("product")
            ),
            "",
        )

    def including_dependents(self, selected: list[dict]) -> list[dict]:
        removed = {row["id"] for row in selected}
        for row in self.rows:
            if row.get("requires") in removed:
                removed.add(row["id"])
        return [r for r in self.rows if r["id"] in removed]

    async def plan(self, peer: Peer, command: dict, guard=None) -> dict:
        """Ask once for an ambiguous goal. Never let the planner administer the list."""
        if not command.get("plan"):
            return command
        s = self.s
        s.ensure_control(peer)
        if not s.cfg.goal_assist or not s.brain.can_call():
            raise Refused("这个目标需要模型拆解。也可以逐项填写，例如「备齐一把石镐」。")
        revision, session, cfg, ticket, link = (
            self.revision,
            s.engine.session,
            s.cfg,
            s.ticket,
            s.rooms.link(peer),
        )

        def valid():
            return (
                s.alive
                and self.revision == revision
                and s.engine.session == session
                and s.cfg is cfg
                and ticket == s.ticket
                and s.rooms.link(peer) is link
                and (self.panel(peer) or s.rooms.can_control(peer))
                and (not guard or guard())
            )

        if not valid() or (not self.panel(peer) and not link):
            raise Refused("请先在已绑定的会话添加待办。")
        state = {}
        s.player_plans += 1
        try:
            if s.engine.online:
                state = dict(s.engine.state)
                try:
                    state["observed"] = await s.engine.rpc("query", op="observe", timeout=3, _guard=valid)
                except Refused:
                    pass
            _, raw = await s.brain.think(peer, state, command["plan"], "goal", guard=valid)
        finally:
            s.player_plans -= 1
        if not valid():
            raise Refused("当前任务或会话已变化，未添加过期计划。")
        if (
            not isinstance(raw, list)
            or not raw
            or any(
                not isinstance(a, dict) or a.get("op") not in {"obtain", "seek", "gear", "equip", "supply"}
                for a in raw
            )
        ):
            raise Refused("没有得到可核验的待办步骤，未添加任务。请说出目标物品、数量或要找的设施。")
        if any(a.get("fresh") or a.get("count", 1) is None for a in raw):
            raise Refused("自动拆解只能补齐库存，额外制作请单独指定。")
        return {**command, "plan": "", "steps": self.normalize(peer, raw)}

    async def control(
        self, peer: Peer, command: dict, *, game=False, guard=None, joining=False, started=None
    ) -> str:
        s = self.s
        s.ensure_control(peer)
        if self.corrupt:
            raise Refused("待办文件无法读取，已保留原文件，请先检查数据目录。")
        kind = command.get("kind")
        if kind == "list":
            return self.summary(peer)
        if self.panel(peer) and command.get("revision") != self.revision:
            raise Refused("待办已变化，请刷新后重试。")
        command = await self.plan(peer, command, guard)
        cfg, identity, generation = s.cfg, self.owner(peer), s.generation
        if joining:
            link = s.rooms.link(peer)
            if not link or kind != "next":
                raise Refused("请先绑定当前世界的角色，再安排上号任务。")
            self.normalize(peer, command["steps"])
            if not s.engine.online and not s.engine.desired:
                ticket = s.ticket
                if guard and not guard():
                    raise Refused("本次上号请求已过期。")
                await s.engine.start(manual=True)
                if s.ticket != ticket or s.rooms.link(peer) is not link or generation != s.generation:
                    raise Refused("会话已变化，未继续安排上号任务。")
                if started:
                    started()
            if not s.engine.online and not s.engine.desired:
                raise Refused("未能发起连接，未添加上号任务。")
        async with self.editing:
            s.ensure_control(peer)
            if (
                cfg is not s.cfg
                or generation != s.generation
                or identity != self.owner(peer)
                or (guard and not guard())
            ):
                raise Refused("本次待办操作已过期。")
            if self.panel(peer) and command.get("revision") != self.revision:
                raise Refused("待办已变化，请刷新后重试。")
            return await self._change(peer, command, game, joining=joining)

    async def _change(self, peer: Peer, command: dict, game: bool, *, joining=False) -> str:
        s = self.s
        kind = command["kind"]
        rows = self.rows
        world, generation = s.cfg.world, s.generation
        scheduled = []
        # Keep the original row objects. A job already in the engine may finish
        # or be interrupted while we are awaiting the disk write.
        original = [(row, row.copy()) for row in rows]
        mine = self.visible(peer, rows)
        owner = self.owner(peer)
        grant = Grant(peer, s.rooms.link(peer))
        if kind in ("append", "next"):
            steps = self.normalize(peer, command["steps"])
            if not self.panel(peer) and not grant.link:
                raise Refused("请先绑定游戏角色，再添加待办。")
            phase = (
                "waiting"
                if joining or (s.engine.online and not s.auto_paused and not s.engine.state.get("suspended"))
                else "paused"
            )
            if kind != "next" and any(
                row["owner"] == owner and (row["status"] == "paused" or row.get("pause_after"))
                for row in mine
            ):
                phase = "paused"
            new = []
            request_id = trace_id()
            for step in steps:
                parent = prerequisite(new, step)
                self.serial += 1
                new.append(
                    {
                        "id": self.serial,
                        "owner": owner,
                        "step": step,
                        "status": phase,
                        "source": "管理页" if self.panel(peer) else "游戏" if game else "QQ",
                        "dimension": s.engine.state.get("dimension", "") if s.engine.online else "",
                        "reason": "" if phase == "waiting" else "等待继续待办",
                        "attempt": 0,
                        "time": int(time.time()),
                        "trace": request_id,
                    }
                )
                if parent:
                    new[-1]["requires"] = parent["id"]
                    source = parent["step"]
                    if step["op"] == "build":
                        if step.get("wood") and source.get("wood") and step["wood"] != source["wood"]:
                            raise Refused("备料和施工指定了不同木材，请分开安排。")
                        if step.get("wood"):
                            source["wood"] = step["wood"]
                        elif source.get("wood"):
                            step["wood"] = source["wood"]
                    if step["op"] == "give" and (source.get("fresh") or source["op"] in ("make", "craft")):
                        new[-1]["product"] = parent["product"] = secrets.token_hex(12)
            offset = (
                int(bool(self.rows and self.rows[0]["status"] == "active"))
                if kind == "next"
                else len(self.rows)
            )
            self.rows[offset:offset] = new
            if phase == "waiting":
                scheduled = new
            if owner not in self.grants or self.grants[owner].link is not grant.link:
                self.grants[owner] = grant
            reply = "已加入待办 · " + " → ".join(f"#{r['id']} {title(r['step'])}" for r in new)
            if joining and not s.engine.online:
                reply += "。正在等本次上号完成，连上后会自动开始。"
            elif phase == "paused":
                reply += "。上线并准备好后说「继续待办」。"
        else:
            if not mine:
                raise Refused("当前没有待办。")
            number = command.get("id")
            if number is not None and (type(number) is not int or number < 1):
                raise Refused("请选择有效的待办编号。")
            selected = mine if number is None else [r for r in mine if r["id"] == number]
            if not selected:
                raise Refused("没有这项待办，可能刚刚已完成。")
            if kind == "remove" and number is not None and selected[0]["status"] == "active":
                kind = "cancel"
            if kind == "pause":
                for row in selected:
                    if row["status"] == "waiting":
                        self._park(row, "已暂停")
                    elif row["status"] == "active":
                        row["pause_after"] = True
                reply = "已暂停排队，当前动作做完后停下。需要马上停请说「急停」。"
            elif kind == "resume":
                if not s.engine.online:
                    raise Refused("请先加入游戏，再继续待办。")
                targets = [r for r in selected if r["status"] in ("paused", "blocked")]
                if not targets and not any(r.get("pause_after") for r in selected):
                    raise Refused("没有可继续的待办。待核对的单次操作请先跳过，再按需重新下达。")
                for row in targets:
                    if row["owner"] != owner and row["owner"] not in self.grants:
                        raise Refused("有待办需要原玩家在原会话说「继续待办」，请单独继续其他项。")
                    if row["dimension"] and row["dimension"] != s.engine.state.get("dimension"):
                        raise Refused("请回到原来的维度再继续这项待办。")
                if owner not in self.grants or self.grants[owner].link is not grant.link:
                    self.grants[owner] = grant
                scheduled = targets
                for row in targets:
                    row.update(status="waiting", reason="", attempt=0)
                    row.pop("retry_at", None)
                for row in selected:
                    row.pop("pause_after", None)
                reply = f"已恢复 {len(targets)} 项待办。" if targets else "已取消完成后暂停。"
            elif kind == "cancel" and number is not None:
                row = selected[0]
                live_job = s.awaiting.job if s.awaiting and s.awaiting.job.goal_id == number else s.job
                if row["status"] != "active" or not live_job or live_job.goal_id != number:
                    raise Refused("当前行动已变化，请刷新后再试。")
                selected = self.including_dependents(selected)
                for dependent in selected:
                    self.rows.remove(dependent)
                self.changed()
                await s.stop()
                reply = "已取消当前项及关联步骤，余下待办已暂停。"
            elif kind in ("skip", "remove", "clear"):
                if kind == "remove" and number is None:
                    raise Refused("请选择要移除的待办。")
                if kind == "skip":
                    selected = selected[:1]
                if kind == "clear":
                    selected = [r for r in selected if r["status"] != "active"]
                if any(row["status"] == "active" for row in selected):
                    raise Refused("这项还在执行，想立刻取消请先急停，再移除。")
                selected = self.including_dependents(selected)
                for row in selected:
                    self.rows.remove(row)
                reply = f"已移除 {len(selected)} 项待办。" + (
                    "依赖它的后续步骤也已取消。" if kind != "clear" and len(selected) > 1 else ""
                )
            elif kind in ("top", "up", "down") and number is not None:
                row = selected[0]
                if row["status"] == "active":
                    raise Refused("执行中的待办不参与调序。")
                movable = [r for r in mine if r["status"] != "active"]
                index = movable.index(row)
                target = (
                    0
                    if kind == "top"
                    else max(0, index - 1)
                    if kind == "up"
                    else min(len(movable) - 1, index + 1)
                )
                positions = [self.rows.index(r) for r in movable]
                movable.insert(target, movable.pop(index))
                earlier = {r["id"] for r in mine if r["status"] == "active"}
                for entry in movable:
                    if entry.get("requires") and entry["requires"] not in earlier:
                        raise Refused(f"待办 #{entry['id']} 需要先完成前置任务 #{entry['requires']}。")
                    earlier.add(entry["id"])
                for pos, entry in zip(positions, movable, strict=True):
                    self.rows[pos] = entry
                reply = "待办顺序已更新。"
            else:
                raise Refused("未知待办操作。")
        self.changed()
        revision = self.revision
        try:
            await self.flush()
        except (Refused, asyncio.CancelledError):
            if kind in ("append", "next"):
                # A rejected enqueue must never run when storage comes back.
                rejected = {row["id"] for row in new}
                rows[:] = [row for row in rows if row["id"] not in rejected]
            elif kind != "cancel" and revision == self.revision:
                rows[:] = [row for row, _ in original]
                for row, previous in original:
                    row.clear()
                    row.update(previous)
            elif kind != "cancel":
                # Never resurrect a completed action or undo a concurrent stop.
                for row in rows:
                    self._park(row, "保存失败，请核对后继续")
            self.changed()
            raise
        # A disconnect, world switch or revocation can park rows during fsync.
        # Never attribute the old order (including its title) to a new world.
        if (
            s.cfg.world != world
            or s.rooms.link(peer) is not grant.link
            or not s.alive
            or (not self.panel(peer) and not s.rooms.can_control(peer))
        ):
            return "世界或控制关系已变化，请在原会话重新查看待办。"
        adding = kind in ("append", "next")
        paused = sum(row["status"] == "paused" for row in scheduled)
        interrupted = bool(paused) or ((adding or kind == "resume") and generation != s.generation)
        if interrupted:
            status = f"{paused} 项待办已暂停，" if paused else ""
            reply = f"保存期间连接或控制关系已变化，{status}请查看待办后再继续。"
        for row in new if adding else selected:
            detail = reply + f" · 待办 #{row['id']}"
            if adding and not interrupted:
                detail = "已加入待办 · " + title(row["step"])
            s.note("control", detail, trace=row["trace"], goal=row["id"])
        return reply

    def ready(self, *, dispatch=False) -> dict | None:
        """Only each owner's first row can run. Backoff still reserves time ahead of autonomy."""
        if any(row["status"] == "active" for row in self.rows):
            return None
        now, clock = time.time(), time.monotonic()
        prior = set()
        for row in self.rows:
            owner = row["owner"]
            if owner in prior:
                continue
            prior.add(owner)
            if row["status"] != "waiting" or row.get("requires"):
                continue
            if dispatch and self.delay(row, now, clock):
                continue
            return row
        return None

    def finish(self, number: int, ok: bool, detail: str, *, cancelled=False, wood=None):
        row = next((r for r in self.rows if r["id"] == number and r["status"] == "active"), None)
        if not row:
            return ""
        label = f"待办 #{number} · {row_title(row)}"
        if row.get("pause_after"):
            for later in self.rows:
                if later["owner"] == row["owner"] and later["status"] == "waiting":
                    self._park(later, f"按要求在 #{number} 后暂停")
        if ok:
            for later in self.rows:
                if later.get("requires") == number:
                    later.pop("requires")
                    if later["step"]["op"] == "build" and wood in TIMBER.values():
                        later["step"].setdefault("wood", wood)
            self.rows.remove(row)
            row.pop("pause_after", None)
            row.pop("product", None)
            row.update(status="done", reason="", time=int(time.time()))
            history = self.board["recent"]
            history.insert(0, row)
            del history[40:]
            note = "已完成"
        else:
            reason = engine_detail(detail, "请核对现场和背包")
            transient = cancelled and any(word in detail for word in ("防御", "避险", "进食"))
            row["attempt"] += 1
            if (
                transient
                and row["step"]["op"] in REPEATABLE
                and row["attempt"] <= 2
                and not row.get("pause_after")
            ):
                row.update(status="waiting", retry_at=time.time() + 6, reason="避险后会重新确认目标")
                note = row["reason"]
            elif (
                not cancelled
                and row["step"]["op"] in ("seek", "obtain", "supply")
                and not row.get("corrected")
                and not row.get("pause_after")
                and self.s.cfg.goal_assist
                and self.s.cfg.allow_replan
                and self.s.brain.can_call()
                and any(
                    t in detail
                    for t in (
                        "找了一圈",
                        "没有更多可达",
                        "没看到带匹配树冠",
                        "没有可用的安全路线",
                        "寻路超时",
                    )
                )
            ):
                # A single change of viewpoint. Do not replay a craft, dig command,
                # payment or handover. The original inventory target never changes.
                row.update(status="waiting", corrected=True, detour=True, reason=reason)
                note = "请纠错模型选择另一个观察点"
            else:
                state = "review" if row["step"]["op"] in ONCE else "blocked"
                row.update(status=state, reason=reason)
                note = "请核对后跳过或重新下达" if state == "review" else "已暂停，处理后可说「继续待办」"
        self.changed()
        if not ok:
            self.s.note("control", label + " · " + note, trace=row["trace"], goal=number)
        return label + " · " + note

    async def detour(self, peer: Peer, row: dict, guard) -> dict:
        s = self.s
        if not s.cfg.goal_assist or not s.cfg.allow_replan or not s.brain.can_call():
            raise Refused("当前无法请求纠错，可调整位置后继续。")
        observed = await s.engine.rpc("query", op="observe", timeout=3, _guard=guard)
        if not isinstance(observed, dict) or not observed.get("explore"):
            raise Refused("附近没有新的安全观察点。")
        _, steps = await s.brain.think(
            peer,
            {**s.engine.state, "observed": observed},
            title(row["step"]),
            "detour",
            row["reason"],
            guard=guard,
        )
        if len(steps) != 1 or steps[0].get("op") != "go" or steps[0].get("pos") not in observed["explore"]:
            raise Refused("没有找到其他安全的观察点。")
        # Only one of the engine's candidates may be used. Recheck before going.
        fresh = await s.engine.rpc("query", op="observe", timeout=3, _guard=guard)
        if not guard() or steps[0]["pos"] not in fresh.get("explore", []):
            raise Refused("现场变化，暂不移动。")
        return {"op": "go", "pos": steps[0]["pos"]}

    async def loop(self):
        while self.s.alive:
            await asyncio.sleep(1)
            try:
                await self.tick()
            except Exception as exc:  # noqa: BLE001 - a failed job cannot stop the queue.
                if self.s.journal.once(("goal-error", type(exc).__name__), 30):
                    self.s.note(
                        "warning",
                        "待办调度 · " + (str(exc) if isinstance(exc, Refused) else type(exc).__name__),
                    )

    async def tick(self):
        s = self.s
        if self.driving or self.editing.locked() or not s.alive:
            return
        s.check_pending()
        if await s.recover_interruption():
            return
        if self.dirty:
            await self.flush()
        row = self.ready(dispatch=True)
        if not row or self.driving or self.editing.locked():
            return
        with tracing(row["trace"], goal=row["id"]):
            await self._dispatch(row)

    async def _dispatch(self, row):
        s = self.s
        state = s.engine.state
        if (
            not s.engine.online
            or s.job
            or s.submitting
            or s.awaiting
            or s.player_plans
            or s.emergency_running
            or s.companion.queues
            or s.jobs_lock.locked()
            or state.get("task")
            or state.get("reflex")
            or state.get("sleeping")
            or state.get("riding")
            or state.get("hp", 20) <= 0
        ):
            return
        owner = row["owner"]
        grant = self.grants.get(owner)
        if (
            not grant
            or s.rooms.link(grant.peer) is not grant.link
            or (not self.panel(grant.peer) and not s.rooms.can_control(grant.peer))
        ):
            self._park(row, "控制关系已变化，请重新确认")
            return
        peer = grant.peer
        if row["dimension"] and row["dimension"] != state.get("dimension"):
            self._park(row, "请回到原维度后继续")
            return
        self.driving = True
        try:
            step = dict(row["step"])
            session, ticket, cfg = s.engine.session, s.ticket, s.cfg
            previous = row["reason"]
            correction = row.pop("detour", False)
            if step.pop("fresh", False):
                stock = state.get("inventory", {})
                count = quantity(stock, step["item"])
                if step["count"] + count > 999999999:
                    row.update(status="blocked", reason="额外制作数量超出可执行范围，请调整目标。")
                    self.changed()
                    return
                row["extra"] = step["count"]
                step["count"] += count
                row["step"] = step
            if self.rows[0] is not row:
                self.rows.remove(row)
                self.rows.insert(0, row)
            row.update(
                status="active", dimension=state.get("dimension", ""), reason=previous if correction else ""
            )
            self.changed()
            await self.flush()

            def valid():
                return (
                    s.alive
                    and s.engine.online
                    and s.cfg is cfg
                    and s.engine.session == session
                    and self.grants.get(owner) is grant
                    and row["status"] == "active"
                    and s.rooms.link(peer) is grant.link
                    and self.owner(peer) == owner
                    and row["dimension"] == s.engine.state.get("dimension")
                    and (self.panel(peer) or s.rooms.can_control(peer))
                )

            if not valid() or s.ticket != ticket or s.job or s.submitting or s.player_plans:
                if row["status"] == "active":
                    row.update(status="waiting", reason="")
                    if correction:
                        row["detour"] = True
                    self.changed()
                return
            actions = [step]
            if correction:

                def live():
                    return valid() and s.ticket == ticket and not s.job and not s.submitting

                actions.insert(0, await self.detour(peer, row, live))
                if not live():
                    raise Refused("当前行动已变化，暂不重试。")
            ticket = s.reserve(peer, queued=True)
            await s.execute(
                peer,
                actions,
                "待办 " + row_title(row),
                ticket,
                game=row["source"] == "游戏",
                guard=lambda: valid() and ticket == s.ticket,
                goal_id=row["id"],
            )
        except Exception as exc:
            if row["status"] == "active":
                reason = clean(str(exc), 80) if isinstance(exc, Refused) else "引擎暂未接单"
                self.finish(row["id"], False, reason, cancelled=True)
                if row["status"] != "waiting":
                    row["reason"] = reason
                    s.note(
                        "task",
                        f"待办 #{row['id']} 暂停 · " + row_title(row) + " · " + reason,
                        level="warning",
                        recipient=owner if not self.panel(peer) and s.rooms.link(peer) is grant.link else "",
                    )
                    if not self.panel(peer) and s.cfg.report_tasks and (room := s.rooms.active(peer.room)):
                        s.queue_receipt(peer, room, f"[旅伴] 待办 #{row['id']} 已暂停 · " + reason)
            raise
        finally:
            self.driving = False
