"""Isolated QQ/MC routing, explicit grants, job ownership and cancellation."""

from __future__ import annotations

import asyncio
import contextlib
import re
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .brain import BUILD_WORDS, GAME_WORDS, Brain, StaleTurn, dump
from .companion import FINISH, GREETING, QUIET, Companion, Voice, addressed
from .diagnostics import (
    LABELS,
    SECRET,
    Diagnostics,
    describe,
    engine_detail,
    player_name,
    trace_id,
    traced,
    tracing,
)
from .engine import Engine
from .goals import (
    WOOD,
    Goals,
    login_task,
    parse_queue,
    personal_request,
    quantity,
    receipt_query,
    title,
    unmet,
)
from .history import History
from .intent import (
    ALIASES,
    MARK,
    QUERIES,
    TIMBER,
    autonomy_order,
    command,
    home_order,
    light_order,
    local,
    local_plan,
    material,
    mining_order,
    play_order,
    position,
    product_order,
    room_plan,
    scope_edits,
    scope_sites,
    validate,
)
from .rooms import Journal, Link, Peer, Room, Rooms
from .settings import NAME, Refused, Settings, clean, player_id
from .survival import Experience, immediate, redundant, situation
from .usage import Usage
from .visitors import Visitors
from .worldtree import LoreTurn

HELP = """方块旅伴 · /mp 帮助
申请接入 /mp apply，管理员审批后 /mp bind 游戏名，再 /mp confirm 六位码。解绑 /mp unbind
聊天 /mp say 你好 或 #mc 你好，记录 /mp log，补看自己的任务结果 /mp 回执
陪伴 /mp 陪伴 安静、自然、活跃、默认。地点 /mp recall 工作台、revisit 工作台
角色 /mp 台词 开启（调用一次对话模型），/mp 台词 关闭。源码 /mp source
行动 /mp 跟着我、保护我、来我这、停下、急停、挥手、睡觉、钓鱼、收庄稼
战斗 /mp threats、attack zombie、hunt cow 2、清怪、撤退。制作前可问 /mp needs 木镐 1
服务器 /mp servers、/mp server 生存服、/mp 切服 生存服、/mp play 生存服 优先做石镐
生存 /mp 自己去生存吧，先做石镐、/mp 智能同行、/mp 关闭自主
拆除 /mp focus、/mp dig target、/mp dig 12 64 8 14 66 8 glass
探索 /mp 找工作台、找铁矿、scan、find oak_log、recipe stick、go 12 64 8
采矿 /mp 去挖铁、挖八块铁矿石。Forge 可用 /mp 往地下挖，找铁
门 /mp 做门安好、把你前面这个门拆了、拆掉我指着的门
同行 /mp 跑过来、快跟上我、进屋、走出去、跟我出门、整理背包、跟着我进屋然后找床设重生点
制作 /mp collect oak_log 3、craft oak_planks 4、give bread 2、装备铁镐、整备
备料 /mp 备齐一把铁镐、/mp 做一把石镐给我。缺材料会自己找，按背包核对
待办 /mp 待办 备齐一把石镐，然后备齐16根火把。查看待办、暂停待办、继续待办、取消待办 2
建造 /mp 自己备料搭个营地、preview cabin、supplies cabin、prepare cabin、supply cabin、build cabin、mark 家、return 家
Forge 家园 /mp 保护这里 16 格、查看这里的保护、取消这里的保护
组合行动 /mp 先砍3根原木，然后合成8块木板，再跟着我
自然聊天时可直接说「你还有吃的吗？有的话分我两块。」由当前人设按需调用工具。
也可发 /mp plan 先去营地再搭个亭子。
管理员 /mp suggest 把时间调到白天。开启二次确认后按提示确认。只看指令用 /mp previewcmd。"""
COMMAND = re.compile(r"^/?(?:mp|方块旅伴)(?:\s+|$)(.*)$", re.IGNORECASE | re.DOTALL)
ECHO = re.compile(r"^(?:\[MC\]|【MC】|\[QQ\]|【QQ】|\[旅伴\])", re.IGNORECASE)


@dataclass
class Job:
    id: str
    peer: Peer
    text: str
    actions: list[dict]
    ticket: int
    retry: bool
    game: bool
    autonomous: bool = False
    lore: LoreTurn | None = field(default=None, repr=False)
    trace: str = field(default_factory=trace_id)
    goal_id: int = 0
    focus_revision: int = -1
    recoveries: int = 0
    situation: str = field(default="", repr=False)


@dataclass(repr=False)
class JobContext:
    job: Job
    session: int
    generation: int
    world: str
    dimension: str
    link: Link | None
    room: Room | None
    observed: bool = False
    last_seen: float = field(default_factory=time.monotonic)


@dataclass(repr=False)
class PendingReply:
    peer: Peer
    link: Link | None
    session: int
    generation: int
    cfg: Settings
    stop_ticket: int | None = None


def is_stop(text: str) -> bool:
    phrase = text.rstrip("。！!~～").strip()
    return ALIASES.get(phrase, phrase.lower()) == "stop"


def location_report(entry: dict) -> str:
    when = "当前可见" if entry.get("visible") else f"{entry['age']} 秒前见过，尚未复核"
    return f"{entry['name']} · {' '.join(map(str, entry['pos']))}（{when}）"


def craft_report(result: dict) -> str:
    missing = "、".join(f"{k} ×{v}" for k, v in result["missing"].items()) or "无"
    steps = " → ".join(f"{k} ×{n}" for k, n in result["summary"])
    station = "可在背包合成"
    if result["table"]:
        station = (
            ("附近工作台 " + " ".join(map(str, result["station"])))
            if result.get("station")
            else "16 格内没看到工作台"
        )
        if prior := result.get("previous"):
            station += "。" + location_report(prior) + "，可先回去确认"
        if option := result.get("bench"):
            costs = "、".join(f"{k} ×{v}" for k, v in option["missing"].items())
            if not option.get("site"):
                station += "。附近也未找到可放工作台的空地"
            elif costs:
                station += "。连工作台一起准备还缺 " + costs
            else:
                site = " ".join(map(str, option["site"]))
                how = "背包中的" if option["carried"] else "新制作的"
                station += f"。同意在附近放置{how}工作台时可用 make {result['item']} {result['count']} bench，目前候选位置 {site}"
    status = "材料和工作台条件符合" if result["ready"] else "暂时无法制作"
    plan = f"制作方案 {steps}。" if steps else ""
    lack = f"还缺 {missing}。" if result["missing"] else ""
    return f"{status}，未消耗材料。{lack}{station}。{plan}"


def short_state(state: dict) -> str:
    if not state.get("online"):
        return "尚未加入游戏。"
    escort = state.get("escort") or {}
    task = state.get("task") or {}
    op = task.get("op") or escort.get("mode", "")
    current = state.get("reflex") or ("急停中" if state.get("suspended") else LABELS.get(op, op) or "空闲")
    progress = task.get("progress") or {}
    if progress:
        current += f" {progress['done']}/{progress['total']}"
    if escort:
        current += " · " + escort["player"] + ("（暂时走散）" if escort.get("lost") else "")
    if state.get("sprinting"):
        current += " · 疾跑中"
    if state.get("indoors"):
        current += " · 有屋顶"
    if type(state.get("freeSlots")) is int:
        current += f" · 背包空位 {state['freeSlots']} 格"
    return (
        f"{state.get('name')} · {state.get('dimension')} {' '.join(map(str, state.get('pos', [])))}\n"
        f"生命 {state.get('hp')} · 饱食 {state.get('food')} · {state.get('time')} · {current}"
    )


def result_line(step: dict, ok: bool, detail: str, size: int) -> str:
    if not ok:
        return "这边没办成，" + detail.split("；")[-1][:110]
    if step["op"] == "give" and step.get("uuid"):
        if "有其他拾取者" in detail:
            return "好像被别的家伙捡走了，你看看背包？"
        if "拾取了对应物品" in detail and "未确认" not in detail:
            return "看到你捡到了！"
        return "扔到你那边了，捡到了吗？"
    if step["op"] == "give" and "未确认" in detail:
        return detail
    if size > 1:
        return (
            "刚才说的几件事都做完啦。"
            if step["op"] not in {"attack", "clear", "hunt", "contents"}
            else detail
        )
    if step["op"] in {"attack", "clear"}:
        match = re.search(r"交手 (\d+) 只，出手 \d+ 次，确认死亡 (\d+) 只", detail)
        if match:
            n, dead = map(int, match.groups())
            if dead == n:
                return "那只已经倒下了。" if dead == 1 else f"刚才那 {dead} 只都倒下了。"
            return f"看到 {dead} 只倒下了，剩下的看不见了。" if dead else "我跟丢了，没看清它们还在不在。"
    return {
        "build": "搭好了，你过来看看？",
        "design": "搭好了，你过来看看？",
        "prepare": "材料齐了，准备在哪儿搭？",
        "supply": "这张蓝图的材料已经齐了。",
        "go": "我到啦。",
        "come": "我到你身边啦。",
        "eat": "吃好了。",
        "disengage": "我收手了，先不追了。",
        "revisit": "我回去看过了，还在原来的位置。",
    }.get(step["op"], detail)


class Service:
    def __init__(self, ctx, cfg: Settings, home: Path, send, engine_class=Engine, *, logger=None):
        self.ctx, self.cfg, self.home = ctx, cfg, home
        self.send = send
        self.rooms = Rooms(home / "rooms.json", cfg.world)
        self.goals = Goals(self, home)
        self.journal = Journal(cfg.history_lines)
        self.ledger = Usage(home / "usage.sqlite3")
        self.brain = Brain(ctx, cfg, self.rooms, self.journal, self.ledger)
        self.engine = engine_class(cfg, home, self.on_engine)
        self.engine.on_reset = self.reset
        self.engine.on_progress = self.record_progress
        self.progress_stamp = None
        self.engine.on_chat = self.game_chat
        self.engine.on_task_event = self.task_event
        self.history = History(home, lambda: self.cfg)
        diagnostics = Diagnostics(logger, self.history.record)
        self.notes, self.note = diagnostics.events, diagnostics.record
        self.brain.on_event = self.note
        self.engine.on_event = self.note
        self.ticket = 0
        # Model turns and queued engine writes have different lifetimes.
        self.action_serial = 0
        self.auto_override: str | None = None
        self.priority = ""
        self.focus_steps: list[dict] = []
        self.auto_review: dict[tuple, str] = {}
        self.auto_revision = 0
        self.auto_paused = False
        self.player_plans = 0
        self.auto_results: deque[dict] = deque(maxlen=4)
        self.experience = Experience()
        self.idle_scene: tuple | None = None
        self.routine_miss: tuple | None = None
        self.local_routines = self.idle_skips = 0
        self.job: Job | None = None
        # A planning ticket can expire without an engine handover. Only an
        # accepted action may supersede the current job and its receipt.
        self.accepted_id = ""
        self.submitting: Job | None = None
        self.early_result: dict | None = None
        self.awaiting: JobContext | None = None
        self.recovery: JobContext | None = None
        self.owner: Peer | None = None
        self.active_peer: Peer | None = None
        self.servers = None
        self.routes: dict[str, str] = {}
        self.outbound: dict[asyncio.Task, str] = {}
        self.generation = 0
        self.replies: dict[asyncio.Task, tuple[PendingReply, Callable[[], bool]]] = {}
        self.interrupted: dict[str, PendingReply] = {}
        self.emergency_running = False
        self.housekeeping = None
        self.goal_task = None
        self.autonomy_task = None
        self.last_user_action = 0.0
        self.last_autonomy = 0.0
        self.lease = 0.0
        self.jobs_lock = asyncio.Lock()
        self.receipt_locks: dict[str, asyncio.Lock] = {}
        self.confirmed: set[asyncio.Task] = set()
        self.receipt_scopes: dict[str, object] = {}
        self.tasks: set[asyncio.Task] = set()
        self.alive = True
        self.resume: dict[str, tuple[str, list, str]] = {}
        self.proposals: dict[tuple[str, str], tuple[str, str, float, int]] = {}
        self.voices: dict[tuple[str, str], Voice] = {}
        self.native_calls: dict[str, int] = {}
        self.companion = Companion(self)
        self.visitors = Visitors(self)
        self.local_count = 0
        self.forwarded = 0
        self.skipped = 0

    @property
    def display_name(self) -> str:
        return clean(self.engine.state.get("name"), 16) or self.cfg.username

    def record_progress(self, task: dict) -> None:
        job = self.submitting if self.submitting and self.submitting.id == task.get("id") else self.job
        if self.awaiting and self.awaiting.job.id == task.get("id"):
            self.awaiting.last_seen = time.monotonic()
            self.awaiting.observed = True
            job = self.awaiting.job
        if not job or job.id != task.get("id"):
            return
        progress = task.get("progress")
        if not isinstance(progress, dict):
            return
        done, total = progress.get("done"), progress.get("total")
        if type(done) is not int or type(total) is not int or total <= 0 or done < 0:
            return
        note = clean(progress.get("note"), 64)
        if not re.fullmatch(
            r"(?:(?:寻找|备齐|烧炼|采集|制作|使用|放置) )?[a-z][a-z0-9_]{0,55}|等待|蓝图备料", note
        ):
            note = LABELS.get(task.get("op"), "执行")
        # Record a phase transition or visible progress, not every heartbeat.
        stamp = (job.id, task.get("step"), note, total, min(done, total) * 10 // total)
        if (
            task.get("op") == "prospect"
            and type(progress.get("advanced")) is int
            and type(progress.get("y")) is int
        ):
            stamp += (progress["advanced"] // 5,)
            note += f" · 推进 {progress['advanced']} 格 · 高度 {progress['y']}"
        if stamp == self.progress_stamp:
            return
        self.progress_stamp = stamp
        self.note("progress", f"{note} · {done}/{total}", trace=job.trace, goal=job.goal_id)

    async def initialize(self) -> None:
        await self.rooms.load()
        await self.goals.load()
        await self.ledger.load()
        await self.engine.initialize()
        self.housekeeping = asyncio.create_task(self.maintain())
        self.goal_task = asyncio.create_task(self.goals.loop())
        self.autonomy_task = asyncio.create_task(self.autonomy_loop())
        self.note(
            "connection",
            "旅伴已就绪 · "
            + {"forge": "Forge 服务端伙伴", "connector": "内网连接器", "local": "本地引擎"}[
                self.cfg.transport
            ]
            + " · 自主模式 "
            + self.autonomy_mode,
        )

    async def maintain(self) -> None:
        while self.alive:
            await asyncio.sleep(60)
            self.rooms.expire()
            self.ledger.maintain(retry=True)
            self.journal.prune(self.cfg.memory_minutes)
            self.visitors.prune()
            now = time.monotonic()
            self.proposals = {k: v for k, v in self.proposals.items() if v[2] > now}

    @property
    def autonomy_mode(self) -> str:
        return self.auto_override or self.cfg.autonomy_mode

    async def change_autonomy(self, mode: str | None) -> None:
        if self.awaiting and self.awaiting.job.autonomous:
            self.check_pending("自主模式已变化")
        self.auto_override = mode
        self.priority = ""
        self.focus_steps.clear()
        self.auto_review.clear()
        self.experience.clear()
        self.auto_revision += 1
        self.idle_scene = self.routine_miss = None
        job = self.job
        if job and job.autonomous and self.engine.online:
            # Only cancel the same autonomous job, never a replacement player's action.
            with contextlib.suppress(Refused):
                await self.engine.rpc("cancel_auto", id=job.id, _guard=lambda: self.job is job)
        self.note("config", "当前自主模式 · " + self.autonomy_mode)

    async def request_mode(self, peer: Peer, mode: str, goal: str = "") -> str:
        """An explicit play request may release standby or an existing escort."""
        self.ensure_control(peer)
        if mode not in ("survival", "assist", "off") or not isinstance(goal, str) or SECRET.search(goal):
            raise Refused("请选择自由生存、智能同行或关闭自主。")
        if mode == "off":
            await self.change_autonomy("off")
            return "本次已关闭自主决策，保留本地反应。"
        if not self.engine.online and not self.engine.desired:
            if mode != "survival":
                raise Refused("请先让我加入游戏，再开始同行。")
            cfg, ticket, link = self.cfg, self.ticket, self.rooms.link(peer)
            await self.engine.start(manual=True)
            if self.cfg is not cfg or self.ticket != ticket or self.rooms.link(peer) is not link:
                raise Refused("会话或配置已变更，请重新交代生存目标。")
            self.ensure_control(peer)
        ticket = self.reserve(peer) if self.engine.online else self.ticket
        session, generation = self.engine.session, self.generation

        def current():
            return (
                self.alive
                and self.ticket == ticket
                and self.engine.session == session
                and self.generation == generation
                and self.rooms.can_control(peer)
            )

        await self.change_autonomy(mode)
        if not current():
            raise Refused("请求已过期，请检查当前模式。")
        if self.engine.online and (
            self.auto_paused
            or self.engine.state.get("suspended")
            or (mode == "survival" and self.engine.state.get("escort"))
        ):
            await self.engine.rpc("resume_auto", solo=mode == "survival", _guard=current)
        if not current():
            raise Refused("请求已过期，请检查当前模式。")
        self.priority = clean(goal, 200)
        self.focus_steps = self.survival_steps(self.priority)
        self.auto_paused = False
        self.auto_results.clear()
        self.last_autonomy = self.last_user_action = 0
        message = (
            "本次已开启自由生存，我会自己观察、找资源和做装备。"
            if mode == "survival"
            else "本次已切换为智能同行，跟随或护卫时我会主动帮忙。"
        )
        if not self.engine.online:
            message = "已安排上线后开始自由生存。" if mode == "survival" else "已安排上线后开启智能同行。"
        return message + ("我会记着「" + self.priority + "」。" if self.priority else "")

    def auto_goal(self, pending: Job | None = None) -> tuple | None:
        state = self.engine.state
        if (
            not self.alive
            or self.autonomy_mode == "off"
            or not self.engine.online
            or self.job is not pending
            or self.submitting is not None
            or self.awaiting is not None
            or self.recovery is not None
            or self.auto_paused
            or self.emergency_running
            or self.goals.ready()
            or self.goals.driving
            or self.player_plans
            or self.companion.queues
            or state.get("suspended")
            or state.get("reflex")
            or state.get("task")
            or state.get("sleeping")
            or state.get("riding")
            or state.get("hp", 20) <= 0
        ):
            return None
        escort = state.get("escort") or {}
        following = escort.get("mode") in ("follow", "guard")
        if following:
            if (
                not escort.get("near")
                or escort.get("lost")
                or escort.get("searching")
                or not escort.get("player")
            ):
                return None
        elif self.autonomy_mode != "survival":
            return None
        return (
            self.ticket,
            self.generation,
            self.engine.session,
            self.auto_revision,
            self.autonomy_mode,
            state.get("dimension"),
            escort.get("mode"),
            escort.get("player"),
            escort.get("uuid"),
        )

    def survival_steps(self, text: str) -> list[dict]:
        """Keep one-shot priorities distinct from open-ended survival instructions."""
        text = re.sub(r"^(?:优先|先|首先|重点)(?:去)?", "", text).strip()
        if not text or re.search(r"一直|长期|随时|尽量|保持|每天|每次|经常", text):
            return []
        try:
            actions = local_plan(text) or [local(text)]
            if not all(
                a
                and a["op"] in ("seek", "make", "craft", "obtain", "gear", "supply", "build", "door", "equip")
                and not a.get("pos")
                for a in actions
            ):
                return []
            checked = validate(actions, self.cfg, self.engine.state)
        except Refused:
            return []
        for source, step in zip(actions, checked, strict=True):
            if step["op"] in ("make", "craft"):
                step["op"] = "obtain"
                if source.get("fresh"):
                    step["fresh"] = True
        return checked

    def advance_focus(self) -> None:
        done = self.focus_steps.pop(0)
        self.note("success", "已核对生存目标 · " + describe([done]))
        self.priority = " → ".join(title(step) for step in self.focus_steps)
        self.idle_scene = self.routine_miss = None

    def check_focus(self, state: dict) -> None:
        if not self.priority:
            self.focus_steps.clear()
            return
        if not self.focus_steps:
            self.focus_steps = self.survival_steps(self.priority)
        stock = state.get("inventory") or {}
        while self.focus_steps:
            step = self.focus_steps[0]
            if step["op"] != "obtain":
                break
            current = quantity(stock, step["item"])
            if step.get("fresh"):
                if current + step["count"] > 999999999:
                    raise Refused("额外制作数量超出可执行范围，请调整目标。")
                step["count"] += current
                step.pop("fresh")
                self.priority = " → ".join(title(s) for s in self.focus_steps)
            if current < step["count"]:
                break
            self.advance_focus()

    def routine(self, state: dict, following: bool) -> list[dict]:
        """Only advance concrete goals. Vague or conflicting priorities stay with the planner."""
        observed, stock = state.get("observed"), state.get("inventory") or {}
        if not isinstance(observed, dict) or not isinstance(observed.get("equipment"), dict):
            return []
        if task := immediate(state, following, self.cfg.auto_eat, self.cfg.allow_storage):
            return task
        if state.get("danger") or state.get("hp", 20) <= self.cfg.retreat_hp or state.get("food", 20) < 8:
            return []
        equipment = observed["equipment"]
        if observed.get("upgrades"):
            return [{"op": "gear"}]
        for suffix, slot in (
            ("_helmet", "head"),
            ("_chestplate", "torso"),
            ("_leggings", "legs"),
            ("_boots", "feet"),
            ("shield", "off-hand"),
        ):
            if (
                "upgrades" not in observed
                and not equipment.get(slot)
                and any(x.endswith(suffix) and n for x, n in stock.items())
            ):
                return [{"op": "gear"}]
        if following:
            return []
        if observed.get("freeSlots") == 0 and not self.priority:
            return []
        if self.priority:
            if not self.focus_steps:
                return []
            step = self.focus_steps[0]
            if step["op"] == "build":
                return [{**step, "op": "supply"}, step]
            if step["op"] == "door" and not observed.get("ownDoorway", observed.get("doorway")):
                return []
            return [step]
        tool = observed.get("nextTool") or {}
        visible = {t[0] for t in observed.get("resources", []) if isinstance(t, list) and t}
        logs = bool(visible.intersection(WOOD["logs"]) or quantity(stock, "logs"))
        item = tool.get("item")
        accessible = (
            (item == "wooden_pickaxe" and logs)
            or (
                item == "stone_pickaxe"
                and (logs or stock.get("stick"))
                and (
                    visible.intersection({"stone", "deepslate"})
                    or stock.get("cobblestone", 0)
                    + stock.get("cobbled_deepslate", 0)
                    + stock.get("blackstone", 0)
                    >= 3
                )
            )
            or (item in ("wooden_axe", "stone_axe") and (logs or quantity(stock, "planks")))
            or (item == "iron_pickaxe" and stock.get("iron_ingot", 0) >= 3)
        )
        if item and (tool.get("ready") or (accessible and self.cfg.allow_build and self.cfg.allow_dig)):
            fresh = tool.get("fresh") is True and self.cfg.transport == "forge" and stock.get(item, 0) > 0
            return [{"op": "obtain", "item": item, "count": 1, **({"fresh": True} if fresh else {})}]
        return []

    @staticmethod
    def work_key(step: dict) -> tuple | None:
        """A new site suggested by a planner must not duplicate an unconfirmed build."""
        op = step["op"]
        if op in ("build", "design"):
            return (op, step.get("name"))
        if op == "door" or (op == "place" and step["item"].endswith("_door")):
            return ("door",)
        if op in ("place", "dig", "activate"):
            return (op, tuple(step.get("pos") or ()))
        if op in ("make", "craft") or (op == "obtain" and step.get("fresh")):
            return ("extra", step["item"])
        return None

    def review_required(self, actions: list[dict]) -> bool:
        return bool(self.auto_review) and any(self.work_key(a) in self.auto_review for a in actions)

    def auto_supported(self, action: dict) -> bool:
        if self.cfg.transport == "forge":
            supported = getattr(self.engine, "forge_actions", ())
            return not supported or action["op"] in supported
        if self.cfg.transport == "connector" and action["op"] in ("exit", "organize"):
            return getattr(self.engine, "mobility_capable", False)
        return True

    async def autonomy_once(self) -> None:
        cfg = self.cfg
        now = time.monotonic()
        if now - max(self.last_autonomy, self.last_user_action) < cfg.autonomy_interval:
            return
        goal = self.auto_goal()
        if goal is None or (not cfg.local_survival and not self.brain.can_call()):
            return
        self.last_autonomy = now
        peer = Peer("@autonomy", "", "minecraft", "", self.display_name, False)
        following = goal[6] in ("follow", "guard")
        prompt = (
            "陪着队友，先保证跟得上。需要时帮忙防御、收集食物、制作或穿戴装备。"
            if following
            else "独立生存，按身边实际资源安排食物、工具、装备和庇护所。"
        )
        prompt += "不要操作他人角色、转移物资或发指令。无需行动时返回空数组。"
        if self.auto_review:
            prompt += "上次结果未确认，先安排其他生存活动，勿重复" + "、".join(self.auto_review.values())

        def valid(pending=None):
            return self.cfg is cfg and self.auto_goal(pending) == goal

        observed = await self.engine.rpc("query", op="observe", timeout=3, _guard=valid)
        if not valid():
            return
        if not following:
            self.check_focus(self.engine.state)
        state = {
            **self.engine.state,
            "observed": observed,
            "outcomes": list(self.auto_results),
            "priority": self.priority,
        }
        # The exploration ranking and memory ages change even while standing
        # still. They must not by themselves wake a planner that chose to wait.
        scene = (
            goal,
            self.priority,
            dump(
                {
                    k: state.get(k)
                    for k in (
                        "pos",
                        "hp",
                        "food",
                        "time",
                        "rain",
                        "inventory",
                        "danger",
                        "hand",
                        "home_protected",
                    )
                }
            ),
            dump(
                {k: observed.get(k) for k in ("resources", "entities", "equipment", "blocks", "ownDoorway")}
                if isinstance(observed, dict)
                else {}
            ),
        )
        facts = situation(state)
        raw = self.routine(state, following) if cfg.local_survival else []
        if raw and (self.review_required(raw) or not all(self.auto_supported(s) for s in raw)):
            raw = []
        retry_search = False
        if raw and (reason := self.experience.why(facts, raw[0])):
            prompt += "现场条件未变，先解决上次的阻碍或去新的观察点。" + reason
            retry_search = raw[0]["op"] in ("seek", "obtain", "supply", "collect", "revisit")
            raw = []
        # A health tick or a wandering mob cannot supply a missing ingredient.
        # Keep the short retry key separate from the richer idle-scene snapshot.
        routine_key = (
            goal,
            self.priority,
            dump(raw),
            dump(state.get("pos")),
            dump(state.get("inventory")),
            dump(
                {k: observed.get(k) for k in ("resources", "equipment", "blocks", "nextTool")}
                if isinstance(observed, dict)
                else {}
            ),
        )
        if raw and self.routine_miss and self.routine_miss[0] == routine_key and self.routine_miss[1] > now:
            raw = []
        local_move = bool(raw)
        if not raw and not self.brain.can_call():
            if retry_search and self.priority and observed.get("freeSlots") != 0:
                raw = self.experience.detour(state, facts, following)
                local_move = bool(raw)
            if not raw:
                return
        if not raw:
            if (
                cfg.local_survival
                and self.idle_scene
                and self.idle_scene[0] == scene
                and now < self.idle_scene[1]
            ):
                self.idle_skips += 1
                return
            _, raw = await self.brain.think(
                peer, state, prompt, "autonomy", guard=valid, spoken="智能同行" if following else "自主生存"
            )
            if valid():
                self.idle_scene = None if raw else (scene, now + min(180, 3 * cfg.autonomy_interval))
        if not raw or not valid():
            return
        # Autonomy has no user identity, room, land marks or command privileges.
        if not isinstance(raw, list) or any(not isinstance(a, dict) for a in raw):
            raise Refused("自主计划格式不正确。")
        actions = [a for a in raw if a.get("op") not in ("follow", "guard", "stay", "stop")]
        if not actions:
            self.idle_scene = (scene, now + min(180, 3 * cfg.autonomy_interval))
            self.note("control", "自主计划只含跟随或暂停，保持当前同行状态")
            return
        if any(
            a.get("op")
            in (
                "give",
                "store",
                "take",
                "disengage",
                "come",
                "ride",
                "dig",
                "command",
                "bedspawn",
                "activate",
                "use",
                "prospect",
            )
            or "player" in a
            for a in actions
        ):
            raise Refused("自主模式不改动队友关系、共享物资或载具。")
        survey = observed if isinstance(observed, dict) else {}
        reason = ""
        checked = validate(actions, cfg, self.engine.state, admin=False)
        if following and any(a["op"] in ("go", "enter", "exit", "revisit", "seek") for a in checked):
            reason = "保持同行，优先跟上队友"
        elif "explore" in survey and any(
            a["op"] == "go" and a["pos"] not in survey["explore"] for a in checked
        ):
            reason = "观察点不在当前可选范围内"
        if checked and not all(self.auto_supported(s) for s in checked):
            reason = "当前引擎不支持所选动作"
        if checked and not reason and not local_move:
            # Sorting and equipping cannot put food in an empty pack. Keep
            # prerequisite chains such as obtain bread -> eat intact.
            if survey.get("safeFood") == 0:
                for index, step in enumerate(checked):
                    if step["op"] not in {"gear", "organize", "equip"}:
                        if index and step["op"] == "eat":
                            checked = checked[:index]
                        break
            while checked and (skip := redundant(checked[0], state)):
                if len(checked) == 1 or checked[0]["op"] in ("collect", "craft", "make"):
                    reason = skip
                    break
                checked.pop(0)
            if not reason:
                reason = next((why for s in checked if (why := self.experience.why(facts, s))), "")
        if reason:
            self.note("control", "自主决策已调整 · " + reason)
            self.auto_results.append({"跳过": describe(checked), "原因": reason})
            # Reposition only for a failed search, not because a model requested
            # an unsupported operation or the pack can't hold anything else.
            recover = checked and self.experience.why(facts, checked[0])
            if (
                cfg.local_survival
                and recover
                and survey.get("freeSlots") != 0
                and checked[0]["op"] in ("seek", "go", "obtain", "collect", "revisit")
            ):
                checked = self.experience.detour(state, facts, following)
                local_move = True
            else:
                checked = []
            if not checked:
                self.idle_scene = (scene, now + min(180, 3 * cfg.autonomy_interval))
                return
            checked = validate(checked, cfg, self.engine.state)
        if not all(self.auto_supported(s) for s in checked):
            return
        if cfg.transport == "forge":
            scope_sites(checked)
        if self.review_required(checked):
            self.idle_scene = (scene, now + min(180, 3 * cfg.autonomy_interval))
            self.note("task", "上次自主行动待核对，跳过重复计划 · " + describe(checked), level="warning")
            return
        async with self.jobs_lock:
            if not valid():
                return
            job = Job(secrets.token_hex(6), peer, "自主决策", checked, self.ticket, False, True, True)
            job.situation = facts if isinstance(observed, dict) and "equipment" in observed else ""
            if checked[0]["op"] == "go" and state.get("pos"):
                self.experience.visits.append(tuple(state["pos"]))
            if not following and self.focus_steps:
                job.focus_revision = self.auto_revision
            if local_move:
                self.local_routines += 1
                self.routine_miss = (routine_key, now + max(120, 3 * cfg.autonomy_interval))
                job.text = "本地生存"
            self.job = job
            try:
                self.action_serial += 1
                await self.engine.submit_action(
                    self.action_serial,
                    id=job.id,
                    actions=checked,
                    autonomous=True,
                    admin=False,
                    handover=False,
                    _guard=lambda: valid(job),
                    escort=goal[7] if following else None,
                    escort_uuid=goal[8] if following else None,
                )
            except BaseException as exc:
                if self.job is job:
                    self.job = None
                    if self.engine.online and isinstance(exc, Exception):
                        pending = JobContext(job, goal[2], goal[1], cfg.world, goal[5] or "", None, None)
                        if self.await_result(pending, exc):
                            return
                elif isinstance(exc, Exception) and self.generation == goal[1] and self.ticket == job.ticket:
                    # A terminal event can arrive before the missing automatic ACK.
                    return
                raise
            if self.job is job:
                self.note(
                    "task",
                    ("本地生存" if local_move else "自主行动") + " · 引擎已接单 · " + describe(checked),
                )

    async def autonomy_loop(self) -> None:
        while self.alive:
            await asyncio.sleep(1)
            try:
                with tracing():
                    try:
                        await self.autonomy_once()
                    except Refused as exc:
                        if not isinstance(exc, StaleTurn):
                            self.note("task", "自主计划未执行 · " + str(exc), level="warning")
                        raise
            except StaleTurn:
                continue
            except Exception as exc:  # noqa: BLE001 - an invalid plan must not stop the next decision.
                reason = str(exc) if isinstance(exc, Refused) else type(exc).__name__
                if not isinstance(exc, Refused) and self.journal.once(("auto-error", reason), 60):
                    self.note("warning", "自主决策 · " + reason)
                self.auto_results.append({"完成": False, "原因": clean(reason, 120)})

    def route(self, key: str) -> str:
        if not self.rooms.active(key):
            return ""
        if key not in self.routes:
            self.routes[key] = secrets.token_hex(12)
        return self.routes[key]

    def revoke(self, key: str, *, game_only=False) -> str:
        if self.recovery and self.recovery.job.peer.room == key:
            self.recovery = None
        self.goals.detach("会话或绑定已变化，请重新确认", room=key)
        if self.awaiting and self.awaiting.job.peer.room == key:
            self.awaiting = None
        self.interrupted.pop(key, None)
        if not game_only:
            self.receipt_locks.pop(key, None)
            self.receipt_scopes.pop(key, None)
        self.companion.clear(key, forget=True)
        for task, room in list(self.outbound.items()):
            if game_only and task in self.confirmed:
                continue
            if room == key and task is not asyncio.current_task():
                task.cancel()
        self.proposals = {k: v for k, v in self.proposals.items() if k[0] != key}
        self.voices = {k: v for k, v in self.voices.items() if k[0] != key}
        return self.routes.pop(key, "")

    async def close_public_channels(self, source: str = "") -> None:
        """Retire derived routes on policy changes, unbind or revocation, even mid-request."""
        scopes = []
        keys = {key for key, c in self.rooms.public.items() if not source or c.source.key == source}
        for key in keys:
            scopes.append(self.revoke(key))
            self.rooms.public.pop(key, None)
            self.journal.drop(key)
            self.resume.pop(key, None)
        if not source:
            # A previous whisper-mode call may still be queued on the original private route.
            for room in self.rooms.rooms.values():
                if room.private:
                    scopes.append(self.revoke(room.key))
        if any(
            p and (p.room in keys or (not source and p.public_call)) for p in (self.owner, self.active_peer)
        ):
            with contextlib.suppress(Refused):
                await self.stop(hard=False)
        for scope in scopes:
            await self.flush_route(scope)

    async def flush_route(self, scope: str) -> None:
        if scope and self.engine.online:
            with contextlib.suppress(Refused):
                await self.engine.rpc("discard", scope=scope, timeout=2)

    def spawn(self, work, key: str = "", *, urgent: bool = False) -> asyncio.Task | None:
        if not self.alive or (not urgent and len(self.tasks) >= 48):
            self.skipped += 1
            work.close()
            return
        task = asyncio.create_task(work)
        self.tasks.add(task)
        if key:
            self.route(key)
            self.outbound[task] = key
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        self.confirmed.discard(task)
        self.outbound.pop(task, None)
        if not task.cancelled() and (exc := task.exception()):
            self.note("error", "后台操作失败 · " + type(exc).__name__)

    async def shutdown(self) -> None:
        self.alive = False
        self.awaiting = None
        self.ticket += 1
        self.engine.invalidate_actions(self.action_serial)
        tasks = list(self.tasks)
        if self.housekeeping:
            tasks.append(self.housekeeping)
        if self.goal_task:
            tasks.append(self.goal_task)
        if self.autonomy_task:
            tasks.append(self.autonomy_task)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            self.goals.detach("插件已重载，请确认后继续")
            with contextlib.suppress(Refused):
                await self.goals.flush()
            await self.engine.shutdown()
        finally:
            await self.ledger.close()
            await self.history.close()

    async def receipts(self, peer: Peer) -> str:
        self.ensure_control(peer)
        owner = self.goals.owner(peer)
        link = self.rooms.link(peer)
        if not link:
            raise Refused("请先绑定游戏角色。")
        rows = await self.history.receipts(owner)
        self.ensure_control(peer)
        if self.rooms.link(peer) is not link or self.goals.owner(peer) != owner:
            raise Refused("会话已变化，请重试。")
        return (
            "\n".join(
                time.strftime("%m-%d %H:%M", time.gmtime(row["time"] + 8 * 3600))
                + (f" 待办 #{row['goal']}" if row["goal"] else "")
                + " · "
                + row["text"][:105]
                for row in rows
            )
            or "本服还没有你的任务回执。"
        )

    def queue_receipt(self, peer: Peer, room: Room, text: str) -> None:
        """A factual QQ receipt belongs to the original binding, independent of game connectivity."""
        link, journal = self.rooms.link(peer), self.journal
        scope = self.receipt_scopes.setdefault(peer.room, object())

        def current():
            return (
                self.receipt_scopes.get(peer.room) is scope
                and self.journal is journal
                and self.rooms.active(peer.room) is room
                and self.rooms.link(peer) is link
                and self.rooms.can_control(peer)
            )

        if room.platform != "minecraft" and current() and self.cfg.report_tasks:
            if room.platform.startswith("qq_official") and not self.cfg.official_push:
                self.note("receipt", "官方 QQ 主动推送未开启，可用 /mp 回执 补看")
                return
            task = self.spawn(self.publish(room, text, force=True, guard=current), room.key, urgent=True)
            if task:
                self.confirmed.add(task)
                self.note("receipt", "任务回报已排队，等待提交 QQ 适配器")
                world = self.cfg.world

                def closed(work):
                    if work.cancelled() and self.alive and self.cfg.world == world:
                        self.note("receipt", "任务回报已中断，提交情况未确认", level="warning")

                task.add_done_callback(closed)
            else:
                self.note("receipt", "任务回报未能排队，可用 /mp 回执 补看", level="warning")

    async def publish(self, room: Room, text: str, *, force: bool = False, guard=None) -> None:
        if not self.alive or self.rooms.active(room.key) is not room or (not force and room.relay == "off"):
            return
        if room.platform == "minecraft":
            return  # The game channel has no QQ address. Mirror only what was actually said publicly.
        if room.platform.startswith("qq_official") and not self.cfg.official_push:
            return
        # Give queued receipts first use of an adapter window as it reopens.
        # User messages can keep arriving while a completed task is waiting.
        key = ("push", room.key)
        limit = 8 if room.platform == "aiocqhttp" else 2
        lock = self.receipt_locks.setdefault(room.key, asyncio.Lock())
        if not force:
            if lock.locked() or not self.journal.allow(key, limit, 12):
                self.skipped += 1
                return
            if not await self._deliver(room, text):
                self.skipped += 1
                self.note("warning", "QQ 消息发送未确认")
            return
        generation, journal = self.generation, self.journal

        def current():
            return guard() if guard else self.generation == generation

        async with lock:
            retried = False
            while (
                self.alive
                and current()
                and self.journal is journal
                and self.rooms.active(room.key) is room
                and self.cfg.report_tasks
                and (not room.platform.startswith("qq_official") or self.cfg.official_push)
            ):
                if not journal.allow(key, limit, 12):
                    await asyncio.sleep(0.5)
                    continue
                delivered = await self._deliver(room, text)
                if not current() or self.rooms.active(room.key) is not room:
                    return
                if delivered:
                    self.note(
                        "receipt", "任务回报已补交 QQ 适配器" if retried else "任务回报已提交 QQ 适配器"
                    )
                    return
                # An explicit rejection means the adapter didn't accept this message.
                # With an exception or timeout, delivery is unknown. Never duplicate it.
                if delivered is False and not retried:
                    retried = True
                    self.note("receipt", "QQ 适配器未接收，稍后补发一次", level="warning")
                    await asyncio.sleep(1.5)
                    continue
                self.skipped += 1
                self.note("receipt", "QQ 发送未确认，任务结果可用 /mp 回执 补看", level="error")
                return
            if self.alive and self.journal is journal:
                self.note("receipt", "会话或设置已变化，取消待提交的回报", level="warning")

    async def _deliver(self, room: Room, text: str) -> bool | None:
        try:
            async with asyncio.timeout(10):
                delivered = await self.send(room.umo, clean(text, 360))
                if delivered is False:
                    return False
                self.forwarded += 1
                return True
        except Exception:  # noqa: BLE001 - adapters can raise platform-specific exceptions.
            return None

    async def say(
        self, peer: Peer, text: str, *, player_said: bool = False, guard=None, check_player=False
    ) -> None:
        room = self.rooms.active(peer.room)
        if not room or room.relay == "off" or not self.engine.online:
            raise Refused("该会话未开启转发或游戏离线。")
        msg = clean(text, 160)
        if not msg or SECRET.search(msg):
            raise Refused("空消息或疑似敏感内容，未转发。")
        link = self.rooms.link(peer)
        args = {}
        if room.private:
            if not link:
                raise Refused("私聊需要先 /mp bind 游戏名，仅向绑定角色发送私信。")
            args = {"to": link.player, "uuid": link.uuid}
        elif check_player or peer.platform == "minecraft":
            if not link:
                raise Refused("玩家已解绑。")
            args = {"recipient": link.player, "uuid": link.uuid}
        if player_said:
            nick = (link.player if link else peer.name)[:20]
            msg = f"[QQ] {nick} · {msg}"
        scope = self.route(peer.room)
        await self.engine.rpc(
            "say",
            text=msg,
            scope=scope,
            _guard=lambda: self.route(peer.room) == scope and self.alive and (not guard or guard()),
            **args,
        )
        self.forwarded += 1
        if peer.platform == "minecraft" and self.route(peer.room) == scope and (not guard or guard()):
            self.mirror_public(msg)

    def author(self, peer: Peer) -> str:
        link = self.rooms.link(peer)
        return f"{link.nickname}（{link.player}）" if link else peer.name

    async def relay(self, peer: Peer, text: str) -> None:
        if not self.journal.allow(("relay", peer.room, peer.uid), 6, 10):
            raise Refused("转发过快，请稍后再试。")
        await self.say(peer, text, player_said=True)
        self.journal.remember(peer.room, "QQ", self.author(peer), text)

    def inspect(self, peer: Peer, query: dict) -> str | None:
        if query["op"] == "status":
            return short_state(self.engine.state)
        if query["op"] == "marks":
            marks = self.rooms.landmarks(peer.room)
            return (
                "\n".join(f"{k} · {v['dimension']} {' '.join(map(str, v['pos']))}" for k, v in marks.items())
                or "还没有地标。"
            )
        return None

    async def focus(self, peer: Peer) -> dict:
        link = self.rooms.link(peer)
        if not link:
            raise Refused("请先绑定角色，再对着目标方块告诉我。")
        result = await self.engine.rpc("query", op="focus", player=link.player, uuid=link.uuid)
        if self.rooms.link(peer) is not link:
            raise Refused("身份已变化，请重新指向目标。")
        return result

    async def site(self, query: dict) -> dict:
        step = validate([{**query, "op": "build"}], self.cfg, self.engine.state)[0]
        return await self.engine.rpc("query", op="site", name=step["name"], pos=step.get("pos"))

    async def query(self, peer: Peer, query: dict) -> str:
        if self.cfg.transport != "forge" and (
            query["op"] in {"mods", "backpacks"} or ":" in str(query.get("item", ""))
        ):
            raise Refused("模组查询需要 Forge 服务端伙伴。")
        if query["op"] == "backpacks" and not self.cfg.allow_storage:
            raise Refused("查看精妙背包需要在面板允许容器与物品交互。")
        if self.cfg.transport != "forge" and query["op"] == "search":
            query = {**query, "item": material(query["item"])}
            if ":" in query["item"]:
                raise Refused("模组查询需要 Forge 服务端伙伴。")
        simple = self.inspect(peer, query)
        if simple is not None:
            return simple
        if query.get("recent"):
            query = self.companion.recent_recipe(peer)
            if not query:
                return "想做哪件东西或哪座建筑？可以问我「做两把木镐还缺什么材料？」"
        epoch, order = self.companion.epoch(peer.room), next(self.companion.topic_order)

        def finish(result):
            if self.companion.epochs.get(peer.room) is not epoch or not self.alive:
                raise Refused("本次查询已失效，请按当前会话重新查询。")
            if result:
                self.companion.remember_recipe(peer, query, order)

        if query["op"] == "focus":
            target = await self.focus(peer)
            finish(target)
            return f"你指着 {target['name']} · {' '.join(map(str, target['pos']))}"
        if query["op"] == "site":
            result = await self.site(query)
            finish(result)
            missing = "、".join(f"{k} ×{n}" for k, n in result["missing"].items()) or "无"
            return (
                f"起点 {' '.join(map(str, result['origin']))}，还要放置 {result['remaining']}/{result['total']} 块，"
                f"底层待建位置中有 {result['grounded']} 格下方有支撑。缺料 {missing}。"
            )
        if query["op"] == "scan":
            observed = await self.engine.rpc("query", op="observe")
            summary = "\n".join(
                title
                + " · "
                + ("、".join(" ".join(map(str, row)) for row in observed.get(key, [])) or "未发现")
                for key, title in (
                    ("entities", "可见实体"),
                    ("blocks", "可见资源"),
                    ("resources", "可采候选"),
                    ("explore", "探索候选"),
                )
                if key in observed
            ) + "".join("\n" + location_report(x) for x in observed.get("remembered", []))
            if observed.get("doorway"):
                summary += "\n看见可用门洞，装门直接用 door"
            if observed.get("frontDoor"):
                summary += "\n正前方的门 · " + observed["frontDoor"]["name"]
            if observed.get("needsTool"):
                summary += "\n缺合适工具 · " + "、".join(observed["needsTool"])
            if observed.get("nextTool"):
                summary += "\n工具升级 · " + dump(observed["nextTool"])
            return summary
        if query["op"] == "block":
            query = {**query, "pos": position(query["pos"], self.cfg, self.engine.state)}
        result = await self.engine.rpc("query", **query)
        finish(result)
        if query["op"] == "mods":
            return "服务端模组 · " + "、".join(result)
        if self.cfg.transport == "forge" and isinstance(result, dict) and "guide" in result:
            return clean(result["guide"], 900)
        if query["op"] == "recall":
            return "\n".join(map(location_report, result)) or "这次联机在当前维度还没有相关地点记录。"
        if query["op"] == "needs":
            return f"{query['item']} ×{query.get('count', 1)} · " + craft_report(result)
        if query["op"] == "equipment":
            return "装备 · " + "，".join(f"{k}={v or '空'}" for k, v in result.items())
        if query["op"] == "threats":
            return "附近敌怪 · " + ("、".join(" ".join(map(str, row)) for row in result) or "暂未看到")
        if query["op"] == "search":
            return "物品 ID · " + ("、".join(result) or "本版本未找到")
        if not result:
            return "没有找到对应内容。"
        op = query["op"]
        if op == "players":
            return "在线玩家 · " + "，".join(result)
        if op == "inventory":
            return "背包 · " + "，".join(f"{k} ×{v}" for k, v in result.items())
        if op == "nearby":
            return "附近 · " + "；".join(" ".join(map(str, line)) for line in result)
        if op == "preview":
            return (
                "大小 "
                + "×".join(map(str, result["size"]))
                + "，需要 "
                + "、".join(f"{k} ×{v}" for k, v in result["totals"].items())
            )
        if op == "supplies":
            stages = "、".join(f"{k} ×{n}" for k, n in result["summary"]) or "无需合成"
            missing = "、".join(f"{k} ×{n}" for k, n in result["missing"].items()) or "无"
            return f"{query['item']} · 可用背包制作 {stages}（{'需要工作台' if result['table'] else '可手工'}），仍缺 {missing}。"
        if op == "recipe":
            return "\n".join(
                (
                    clean(r["station"], 80) + " "
                    if r.get("station")
                    else ("工作台 " if r["table"] else "手工 ")
                )
                + " + ".join(f"{k} ×{n}" for k, n in r["needs"])
                + f" → {r['makes']}"
                for r in result
            )
        return dump(result)[:600]

    def ensure_control(self, peer: Peer) -> None:
        if self.alive and peer.platform == "dashboard" and peer.room == "@panel" and peer.admin:
            return
        if not self.alive or not self.rooms.can_control(peer):
            raise Refused("此会话未授权控制，请先绑定身份或联系管理员。")
        if peer.private and not self.rooms.link(peer):
            raise Refused("私聊需先绑定游戏角色。")

    def same_controller(self, first: Peer, second: Peer) -> bool:
        if (first.room, first.uid) == (second.room, second.uid):
            return True
        left, right = self.rooms.link(first), self.rooms.link(second)
        return bool(left and right and left.uuid == right.uuid)

    def reserve(self, peer: Peer, *, queued=False) -> int:
        self.ensure_control(peer)
        if not self.engine.online:
            raise Refused("游戏尚未连接，请在管理页加入服务器。")
        if (
            self.owner
            and not self.same_controller(peer, self.owner)
            and not peer.admin
            and ((self.job and not self.job.autonomous) or (not self.job and self.lease > time.monotonic()))
        ):
            raise Refused("队友正在操作，稍后再试。紧急情况可直接停下。")
        self.last_user_action = time.monotonic()
        self.recovery = None
        self.ticket += 1
        self.engine.invalidate_actions(self.action_serial)
        # Protect the player's live turn, but never renew its lease just because
        # a background queue has more short steps for the same person.
        if not queued:
            self.lease = time.monotonic() + 12
        self.owner = peer
        return self.ticket

    @staticmethod
    def resume_step(step: dict, origin, wood) -> dict:
        restored = {**step, "pos": origin}
        if step["op"] == "build" and wood in TIMBER.values():
            restored.setdefault("wood", wood)
        return restored

    def checkpoint(self, state: dict) -> None:
        job = self.job
        task = state.get("task") or {}
        if not job or task.get("id") != job.id:
            return
        index, origin = task.get("step"), task.get("origin")
        if type(index) is not int or not 1 <= index <= len(job.actions) or not origin:
            return
        step = job.actions[index - 1]
        if step["op"] in ("build", "design") and (
            job.peer.room == "@panel" or self.rooms.can_control(job.peer)
        ):
            self.resume[job.peer.room] = (
                job.peer.uid,
                [self.resume_step(step, origin, task.get("wood"))],
                state.get("dimension", ""),
            )

    @contextlib.contextmanager
    def track_reply(self, peer: Peer, link: Link | None, valid: Callable[[], bool]):
        task = asyncio.current_task()
        turn = PendingReply(peer, link, self.engine.session, self.generation, self.cfg)
        self.replies[task] = turn, valid
        try:
            yield turn
        finally:
            self.replies.pop(task, None)

    def waiting_valid(self, pending: JobContext) -> bool:
        peer = pending.job.peer
        return (
            self.alive
            and pending.session == self.engine.session
            and pending.generation == self.generation
            and pending.world == self.cfg.world
            and pending.dimension == self.engine.state.get("dimension", "")
            and pending.room is self.rooms.active(peer.room)
            and pending.link is self.rooms.link(peer)
            and (pending.job.autonomous or peer.room == "@panel" or self.rooms.can_control(peer))
        )

    def await_result(self, pending: JobContext, exc: Exception) -> bool:
        job = pending.job
        pending.observed = (self.engine.state.get("task") or {}).get("id") == job.id
        if not (
            pending.observed
            or isinstance(exc, TimeoutError)
            or (isinstance(exc, Refused) and "超时" in str(exc))
        ):
            return False
        if not self.waiting_valid(pending):
            return False
        self.check_pending("新的请求正在等待核实")
        self.awaiting = pending
        if not job.autonomous:
            self.active_peer = job.peer
        status = "已看到任务在执行" if pending.observed else "尚未看到执行状态"
        self.note(
            "task",
            f"接单确认超时 · {status} · 等待结果核实，不重发",
            level="warning",
            trace=job.trace,
            goal=job.goal_id,
        )
        return True

    def remember_interruption(self, job: Job, text: str) -> bool:
        """Only single, restartable objectives qualify. Never replay an interrupted sequence."""
        if (
            job.autonomous
            or job.goal_id
            or len(job.actions) != 1
            or job.recoveries >= 2
            or job.ticket != self.ticket
            or self.submitting
            or self.awaiting
            or not self.engine.online
            or self.auto_paused
            or text not in ("正在防御，原任务已中断", "遇到危险，已中断任务并避险")
        ):
            return False
        step = job.actions[0]
        if (
            step["op"] not in {"come", "go", "seek", "obtain", "gear", "equip", "supply"}
            or step.get("fresh")
            or step.get("product")
            or (step["op"] == "come" and not step.get("uuid"))
        ):
            return False
        link = self.rooms.link(job.peer)
        if not link and job.peer.room != "@panel":
            return False
        self.recovery = JobContext(
            job,
            self.engine.session,
            self.generation,
            self.cfg.world,
            self.engine.state.get("dimension", ""),
            link,
            self.rooms.active(job.peer.room),
        )
        self.note("task", "避险中 · 安全后重新核对 " + describe(job.actions), trace=job.trace)
        return True

    async def recover_interruption(self) -> bool:
        saved = self.recovery
        if not saved:
            return False
        job = saved.job

        def valid():
            return (
                self.engine.online
                and not self.auto_paused
                and job.ticket == self.ticket
                and self.waiting_valid(saved)
                and not self.job
                and not self.awaiting
                and (not self.submitting or self.submitting.ticket == job.ticket)
            )

        if not valid():
            self.recovery = None
            return False
        age = time.monotonic() - saved.last_seen
        state = self.engine.state
        if age > 120:
            self.recovery = None
            self.unconfirmed(job, "避险后一直没有合适的恢复时机", notify=True)
            return False
        if (
            age < 6
            or self.jobs_lock.locked()
            or self.player_plans
            or self.emergency_running
            or state.get("hp", 20) <= self.cfg.retreat_hp
            or any(state.get(k) for k in ("suspended", "reflex", "task", "sleeping", "riding", "danger"))
        ):
            return True
        self.recovery = None
        with tracing(job.trace):
            try:
                self.note("task", "避险结束 · 复查后继续 " + describe(job.actions))
                await self.execute(
                    job.peer,
                    job.actions,
                    job.text,
                    job.ticket,
                    game=job.game,
                    guard=valid,
                    recoveries=job.recoveries + 1,
                )
            except Refused as exc:
                if valid():
                    self.unconfirmed(job, "避险后未能继续 · " + clean(str(exc), 100), notify=True)
        return True

    def check_pending(self, reason: str = "") -> None:
        """A running state refreshes the grace period. Never retransmit an uncertain job."""
        pending = self.awaiting
        if not pending:
            return
        valid = self.waiting_valid(pending)
        if not reason and valid and time.monotonic() - pending.last_seen < 30:
            return
        self.awaiting = None
        job = pending.job
        reason = reason or "接单超时后未收到执行结果"
        if job.goal_id and self.cfg.world == pending.world:
            self.goals.finish(job.goal_id, False, reason, cancelled=True)
        if valid:
            self.unconfirmed(job, reason, notify=True)

    def interrupt_jobs(self) -> None:
        self.check_pending("连接变化")
        # A result can precede its RPC acknowledgement. Commit it before detaching
        # the old world. With no terminal frame, never infer success or replay a job.
        for job in (self.job, self.submitting):
            if not job or job.autonomous:
                continue
            if job is self.submitting and self.early_result is not None:
                self.settle(job, self.early_result, ending=True)
                continue
            self.unconfirmed(job, "连接变化", notify=job is self.job)

    def unconfirmed(self, job: Job, reason: str, *, notify: bool) -> None:
        detail = reason + " · 完成情况未确认，请核对现场和背包 · " + describe(job.actions)
        if job.autonomous:
            for action in job.actions:
                if key := self.work_key(action):
                    self.auto_review[key] = describe([action])
            self.auto_results.append({"完成": False, "结果": detail})
        self.note(
            "task",
            detail,
            level="warning",
            trace=job.trace,
            goal=job.goal_id,
            recipient=self.goals.owner(job.peer) if not job.autonomous and self.rooms.link(job.peer) else "",
        )
        room = self.rooms.active(job.peer.room)
        if room and notify:
            with tracing(job.trace, goal=job.goal_id):
                self.queue_receipt(
                    job.peer,
                    room,
                    "[旅伴] " + (f"待办 #{job.goal_id} · " if job.goal_id else "") + detail,
                )

    def reset(self, state: dict, *, switching=False) -> None:
        self.recovery = None
        self.interrupt_jobs()
        self.goals.detach()
        self.experience.clear()
        self.idle_scene = self.routine_miss = None
        self.checkpoint(state)
        # Keep only delivery identities, never the cancelled reply, prompt or plan.
        waiting = [r for r, valid in self.replies.values() if valid()] if state.get("online") else []
        self.interrupted.clear()
        if not (state.get("online") and self.engine.desired):
            self.auto_override = None
            self.priority = ""
            self.focus_steps.clear()
            self.auto_review.clear()
        # A respawn, dimension change or automatic reconnect is not a new player order.
        self.auto_results.clear()
        self.companion.clear(forget=True)
        self.visitors.clear()
        self.ticket += 1
        self.engine.invalidate_actions(self.action_serial)
        self.owner = self.active_peer = self.job = None
        self.accepted_id = ""
        self.submitting = self.early_result = None
        self.generation += 1
        for key in set(self.routes) | set(self.outbound.values()):
            self.revoke(key, game_only=not switching)
        for reply in waiting:
            self.interrupted[reply.peer.room] = reply
        self.lease = 0
        self.rooms.challenges.clear()
        self.proposals.clear()

    async def resume_build(self, peer: Peer, *, game=False) -> str:
        self.ensure_control(peer)
        previous = self.resume.get(peer.room)
        if not previous or previous[0] != peer.uid:
            raise Refused("没有可续建的蓝图。")
        if previous[2] != self.engine.state.get("dimension"):
            raise Refused("请先回到原来施工的维度。")
        return await self.execute(peer, previous[1], "resume", self.reserve(peer), game=game)

    async def stop(self, hard: bool = True) -> str:
        self.recovery = None
        self.receipt_scopes.clear()
        self.awaiting = None
        self.goals.detach("已停止，请确认后继续")
        self.auto_paused = True
        self.priority = ""
        self.focus_steps.clear()
        self.auto_review.clear()
        self.interrupted.clear()
        self.auto_results.clear()
        self.checkpoint(self.engine.state)
        self.companion.clear()
        self.visitors.clear()
        self.ticket += 1
        self.engine.invalidate_actions(self.action_serial)
        self.owner = self.active_peer = self.job = None
        self.accepted_id = ""
        self.submitting = self.early_result = None
        self.generation += 1
        # Only the turn which requested this stop may still deliver its own words.
        # An unrelated stop, disconnect or newer order must still fence out old replies.
        owner = self.replies.get(asyncio.current_task())
        if owner and owner[0].generation == self.generation - 1:
            owner[0].generation = self.generation
            owner[0].stop_ticket = self.ticket
        self.lease = 0
        self.proposals.clear()
        if self.engine.online:
            await self.engine.rpc("stop", hard=hard)
        self.note("control", "已急停" if hard else "原地待命")
        return "已急停，新的行动请求可恢复。" if hard else "原地待命，保留本地防护。"

    @traced
    async def execute(
        self,
        peer: Peer,
        actions: list,
        text: str,
        ticket: int,
        *,
        retry: bool = False,
        game: bool = False,
        explicit_admin: bool = False,
        guard=None,
        lore: LoreTurn | None = None,
        goal_id: int = 0,
        recoveries: int = 0,
    ) -> str:
        async with self.jobs_lock:
            self.ensure_control(peer)
            if guard and not guard():
                raise Refused("本轮游戏授权已失效。")
            if ticket != self.ticket or not self.engine.online:
                raise Refused("计划已过期或连接中断，未执行。")
            link = self.rooms.link(peer)
            command_access = explicit_admin and peer.admin and not game
            checked = validate(
                actions,
                self.cfg,
                self.engine.state,
                link.player if link else "",
                command_access,
                self.rooms.landmarks(peer.room),
            )
            scope_edits(text, checked)
            if self.cfg.transport != "forge" and any(":" in step.get("item", "") for step in checked):
                raise Refused("模组物品需要 Forge 服务端伙伴。")
            if goal_id and (product := self.goals.product(goal_id)):
                checked[-1]["product"] = product
            for step in checked:
                if step.get("pos") == "relative":
                    relation = step.pop("relation")
                    who = {"player": link.player, "uuid": link.uuid} if link else {}
                    target = await self.engine.rpc(
                        "query", op="relative", relation=relation, item=step["item"], **who
                    )
                    if ticket != self.ticket or (guard and not guard()) or target.get("name") != step["item"]:
                        raise Refused("现场目标或本轮请求已变化，未拆除。")
                    step.update(pos=position(target["pos"], self.cfg, self.engine.state), relation=relation)
                    self.note("task", "现场定位 · " + step["item"] + " · " + relation)
                    continue
                if step.get("pos") != "front_door":
                    continue
                target = await self.engine.rpc("query", op="front_door", item=step.get("item"))
                if ticket != self.ticket or (guard and not guard()):
                    raise Refused("本轮请求已失效，未拆门。")
                if step.pop("woodenOnly", False) and re.search(r"iron_door|copper_door", target["name"]):
                    raise Refused("正前方不是木门。")
                if not target["name"].endswith("_door") or target["name"] != step.get("item", target["name"]):
                    raise Refused("正前方的门已经变化。")
                step.update(
                    pos=position(target["pos"], self.cfg, self.engine.state),
                    item=target["name"],
                    frontDoor=True,
                )
            if not link and any(step.get("pos") == "target" for step in checked):
                raise Refused("请先绑定角色，再对着目标方块告诉我。")
            if link:
                for step in checked:
                    if step.get("pos") == "target":
                        target = await self.focus(peer)
                        if ticket != self.ticket or (guard and not guard()):
                            raise Refused("本轮请求已失效，请重新指向目标。")
                        if step.pop("woodenOnly", False) and re.search(
                            r"iron_door|copper_door", target["name"]
                        ):
                            raise Refused("你指的不是木门。")
                        if step.pop("doorOnly", False) and not target["name"].endswith("_door"):
                            raise Refused("你指的不是门，请对准要拆的门。")
                        if step["op"] in ("enter", "exit") and not target["name"].endswith("_door"):
                            raise Refused("你指的不是门，请指向要通过的门。")
                        if step["op"] == "bedspawn" and not target["name"].endswith("_bed"):
                            raise Refused("你指的不是床，请指向床头或床尾。")
                        if step.get("item", target["name"]) != target["name"]:
                            raise Refused("指向的方块和要拆的材料不一致。")
                        step.update(
                            pos=position(target["pos"], self.cfg, self.engine.state), item=target["name"]
                        )
                    if step.get("player", "").lower() == link.player.lower():
                        step["uuid"] = link.uuid
            if checked[0]["op"] in ("stop", "stay"):
                return await self.stop(checked[0]["op"] == "stop")
            self.note("task", "动作检查通过 · " + describe(checked))
            job = Job(
                secrets.token_hex(6),
                peer,
                text,
                checked,
                ticket,
                retry,
                game,
                goal_id=goal_id,
                recoveries=recoveries,
            )
            if retry and checked[0]["op"] in ("go", "come", "sleep", "equip"):
                job.lore = lore
            self.checkpoint(self.engine.state)
            generation = self.generation
            session, world = self.engine.session, self.cfg.world
            dimension, room = self.engine.state.get("dimension", ""), self.rooms.active(peer.room)
            self.submitting, self.early_result = job, None
            try:
                handover = self.active_peer and not self.same_controller(peer, self.active_peer)
                self.action_serial += 1
                await self.engine.submit_action(
                    self.action_serial,
                    id=job.id,
                    actions=checked,
                    admin=command_access,
                    handover=bool(handover),
                    **({"_guard": guard} if guard else {}),
                )
            except BaseException as exc:
                if self.submitting is not job:
                    raise
                # The matching terminal frame is stronger evidence than a missing ACK.
                if self.early_result is None or not isinstance(exc, Exception):
                    self.submitting = self.early_result = None
                    if isinstance(exc, Exception) and self.engine.online:
                        pending = JobContext(job, session, generation, world, dimension, link, room)
                        if self.await_result(pending, exc):
                            return "接单确认超时，正在核实执行结果，请勿重复下达。"
                    if isinstance(exc, Exception):
                        self.note(
                            "task",
                            "引擎未接单 · " + (str(exc) if isinstance(exc, Refused) else type(exc).__name__),
                            level="warning",
                        )
                    raise
            if self.submitting is not job or generation != self.generation or not self.alive:
                raise Refused("操作已被停止或连接已变化。")
            early = self.early_result
            self.submitting = self.early_result = None
            self.check_pending("被新任务接替")
            if self.job and self.job.goal_id:
                self.goals.finish(self.job.goal_id, False, "被新任务接替", cancelled=True)
            self.job, self.accepted_id = job, job.id
            if handover:
                self.companion.clear()
            self.active_peer = peer
            self.auto_paused = False
            self.note("task", "引擎已接单 · " + describe(checked))
            if early is not None:
                await self.on_engine("result", early)
            if ticket != self.ticket:
                raise Refused("操作已被更新的请求取代。")
            for step in reversed(checked):
                if self.companion.remember_recipe(peer, step):
                    break
            desc = " → ".join(LABELS.get(s["op"], s["op"]) for s in checked)
            if len(checked) == 1 and checked[0]["op"] in ("follow", "guard") and checked[0].get("uuid"):
                voice = await self.current_voice(peer)
                if ticket != self.ticket:
                    return ""
                if voice and (line := voice.lines.get(checked[0]["op"])):
                    return line if game else line + "「" + desc + "」"
            if game:
                if len(checked) > 1:
                    return "好，我按这个顺序来。"
                return {
                    "follow": "好，我跟着你。",
                    "guard": "你走前面，我帮你看着。",
                    "come": "来啦。",
                    "build": "我先看看这块地能不能搭。",
                    "attack": "我去看看那只。",
                    "hunt": "我去找找，看看能不能带点吃的回来。",
                    "clear": "我来处理附近的怪。",
                    "retreat": "先撤！",
                    "wave": "嘿！",
                    "revisit": "我回去看看还在不在。",
                    "seek": "好，我去附近找找。",
                    "door": "我先去看看门洞和材料。",
                    "give": "我找找，等我一下。",
                    "craft": "我试着做一下。",
                    "make": "我先理理材料。",
                    "obtain": "我先看看背包，缺什么就去找。",
                    "supply": "我先清点建材，缺什么就去找。",
                }.get(checked[0]["op"], "好，我试试。")
            return "已安排「" + desc + "」"

    async def direct(self, peer: Peer, a: dict, text: str, *, game=False, explicit_admin=False) -> str:
        self.local_count += 1
        self.ensure_control(peer)
        if a["op"] in QUERIES:
            return await self.query(peer, a)
        if a["op"] in ("stop", "stay"):
            return await self.stop(a["op"] == "stop")
        if a["op"] == "command" and not (peer.admin and explicit_admin and not game):
            raise Refused("请由管理员明确发送 /mp cmd 指令。")
        ticket = self.reserve(peer)
        return await self.execute(peer, [a], text, ticket, game=game, explicit_admin=explicit_admin)

    async def think(
        self,
        peer: Peer,
        text: str,
        role: str,
        *,
        game: bool = False,
        failed: Job | None = None,
        issue: str = "",
        spoken: str = "",
    ) -> str:
        self.ensure_control(peer)
        if not self.engine.online:
            raise Refused("我还没进游戏。")
        if failed and self.ticket != failed.ticket:
            return ""
        if peer.room in self.brain.busy:
            raise Refused("上个计划还没想好，可以直接让我停下。")
        scope = self.route(peer.room)
        ticket = self.ticket if role in ("chat", "game") else self.reserve(peer)
        epoch = self.companion.epoch(peer.room) if game else None
        self.player_plans += 1
        try:
            snapshot = self.engine.state
            if role in ("plan", "build", "replan") and self.brain.can_call():
                with contextlib.suppress(Refused):
                    observed = await self.engine.rpc("query", op="observe", timeout=1.8)
                    if isinstance(observed, dict):
                        snapshot = {**self.engine.state, "observed": observed}

            def current():
                return (
                    ticket == self.ticket
                    and self.alive
                    and self.engine.online
                    and self.route(peer.room) == scope
                    and (not game or self.companion.epochs.get(peer.room) is epoch)
                )

            if not current():
                return ""
            self.ensure_control(peer)
            try:
                lore = failed.lore if failed else LoreTurn()
                say, actions = await self.brain.think(
                    peer, snapshot, text, role, issue, spoken=spoken, lore=lore, guard=current
                )
            except StaleTurn:
                self.note("control", "请求已被新操作、会话或状态变化取代，未执行")
                return ""
        finally:
            self.player_plans -= 1
        if not current():
            return ""
        self.ensure_control(peer)
        if SECRET.search(say):
            raise Refused("模型回复包含敏感信息，已拦截。")
        if actions:
            if role == "game":
                ticket = self.reserve(peer)
            if (
                len(actions) == 1
                and isinstance(actions[0], dict)
                and actions[0].get("op") == "autonomy"
                and not failed
            ):
                step = actions[0]
                return await self.request_mode(peer, step.get("mode"), step.get("goal", ""))
            if failed and dump(actions) == dump(failed.actions):
                return "没有找到新的可行方案，需要你帮忙。"
            if not failed:
                actions = product_order(text, actions)
            accepted = await self.execute(
                peer, actions, text, ticket, retry=not failed and self.cfg.allow_replan, game=game, lore=lore
            )
            return say or accepted
        return say or "我需要更具体的目标。"

    async def current_voice(self, peer: Peer) -> Voice | None:
        """Resolve the active host persona only when using an opt-in line, never per tick."""
        key = peer.room, peer.uid
        voice = self.voices.get(key)
        if not voice or not voice.lines:
            return None
        try:
            async with asyncio.timeout(0.7):
                current = await self.brain.selected_persona(peer)
        except Exception:  # noqa: BLE001 - omit the line if the host cannot resolve its owner.
            return None
        if self.voices.get(key) is not voice:
            return None
        if voice.persona != current or voice.worldtree != self.brain.worldtree.source(self.cfg, peer):
            self.voices.pop(key, None)
            return None
        return voice

    async def set_voice(self, peer: Peer, arg: str) -> str:
        key = peer.room, peer.uid
        if arg in ("off", "关闭"):
            self.voices.pop(key, None)
            return "本会话中你的角色台词已关闭。"
        current = await self.current_voice(peer)
        if arg not in ("on", "开启"):
            status = "已启用" if current else "未启用"
            return f"角色台词{status}。/mp 台词 开启 按人设生成六句本地台词，消耗一次对话模型调用。/mp 台词 关闭 可清除。"
        self.ensure_control(peer)
        link = self.rooms.link(peer)
        if not link or not self.engine.online:
            raise Refused("请先进入游戏并绑定身份。")
        if key in self.voices:
            return "台词已启用或正在准备。需要重新生成时请先关闭。"
        scope = self.route(peer.room)
        pending = Voice(("", ""), {})
        self.voices[key] = pending
        try:
            pending.persona = await self.brain.selected_persona(peer)
            pending.worldtree = self.brain.worldtree.source(self.cfg, peer)
            if self.voices.get(key) is not pending:
                return "会话已变化，未启用台词。"
            lines = await self.brain.lines(peer, pending.persona)
            if (
                not self.alive
                or not self.engine.online
                or self.route(peer.room) != scope
                or self.rooms.link(peer) is not link
                or self.voices.get(key) is not pending
            ):
                return "会话已变化，未启用台词。"
            self.ensure_control(peer)
            if any(SECRET.search(line) for line in lines.values()):
                raise Refused("台词含有敏感内容，未启用。")
            self.voices[key] = Voice(pending.persona, lines, pending.worldtree)
            return "已准备六句台词。跟随、护卫、走散、重逢、撤退和防御时本地使用，离线后清除。"
        finally:
            if self.voices.get(key) is pending:
                self.voices.pop(key)

    def reaction(self, data: dict) -> None:
        cue = {
            "lost": "暂时跟丢",
            "found": "重新跟上",
            "danger": "紧急避险",
            "defend": "开始防御",
            "rescue": "协助队友脱险",
        }.get(data.get("kind"))
        if cue:
            self.note(
                "task",
                cue + " · " + player_name(data.get("player")),
                level="warning" if data["kind"] == "lost" else "info",
            )
        self.companion.react(data)

    def propose(self, peer: Peer, text: str) -> str:
        self.ensure_control(peer)
        if not self.engine.online:
            raise Refused("请先加入游戏。")
        line = command(text, self.cfg, peer.admin)
        code = secrets.token_hex(3)
        self.proposals[peer.room, peer.uid] = (line, code, time.monotonic() + 45, self.ticket)
        return f"建议发送 /{line}，尚未执行。\n仅本人可在 45 秒内确认，发送 /mp approve {code}。"

    async def admin_command(self, peer: Peer, text: str, *, preview=False, confirmed=False) -> str:
        line = command(text, self.cfg, peer.admin)
        if SECRET.search(line):
            raise Refused("指令包含敏感信息。")
        if preview or (self.cfg.confirm_commands and not confirmed):
            return self.propose(peer, line)
        await self.direct(peer, {"op": "command", "text": line}, "cmd " + line, explicit_admin=True)
        return f"已提交 /{line}，结果以游戏服为准。"

    def binding_hint(self, room: Room, link: Link) -> str:
        if not room.private:
            return "游戏公屏按这个群的同步和控制设置处理。"
        if any(
            not r.private
            and r.enabled
            and r.relay != "off"
            and r.control != "admin"
            and self.rooms.by_uuid(r.key, link.uuid)
            for r in self.rooms.rooms.values()
        ):
            return "公屏优先使用群绑定，游戏私信仍只回本人。"
        if room.relay == "off" or room.control == "admin":
            return "当前私聊未开放游戏内指挥。"
        public = {
            "public": "公屏点名能指挥，公屏回复。",
            "whisper": "公屏点名能指挥，回复只发游戏私信。",
            "visitor": "公屏按访客处理，请用游戏私信指挥。",
        }[self.cfg.private_public_mode]
        return public + "游戏私信只回本人。可在「会话」调整。"

    @traced
    async def handle(self, peer: Peer, body: str, *, game=False, spoken: str = "") -> str:
        body = body.strip()
        head, _, tail = body.partition(" ")
        head, tail = head.lower(), tail.strip()
        channel = "这个 QQ 私聊" if peer.private else "这个 QQ 群"
        if not game and head in ("help", "帮助", ""):
            return HELP
        if not game and head in ("source", "源码"):
            return "方块旅伴 · AGPL-3.0-or-later\nhttps://github.com/Whereis-Alice/astrbot_plugin_minepartner"
        if not game and head in ("apply", "link", "接入"):
            if peer.room in self.rooms.rooms:
                return f"{channel}已登记，可在管理页更改同步设置。"
            self.rooms.request(peer)
            if not peer.admin:
                return f"已申请接入{channel}，请管理员在方块旅伴面板中审批，15 分钟内有效。"
            self.rooms.approve(peer.room)
            await self.rooms.save()
            return f"{channel}已接入，默认只转发 #mc 或 /mp say。请先 /mp bind 游戏名。"
        room = self.rooms.active(peer.room)
        if not room:
            raise Refused("会话未启用，先用 /mp apply 申请接入。")
        if head in ("陪伴", "companion") or body.rstrip("。！!~～") in QUIET | {"聊起来", "继续聊天"}:
            self.ensure_control(peer)
            if not self.rooms.link(peer):
                raise Refused("请先绑定游戏角色。")
            choice = (
                tail
                if head in ("陪伴", "companion")
                else "安静"
                if body.rstrip("。！!~～") in QUIET
                else "默认"
            )
            return self.companion.configure(peer, choice)
        if not game and head in ("台词", "lines"):
            return await self.set_voice(peer, tail.lower())
        if not game and head in ("suggest", "previewcmd", "approve", "建议指令", "执行指令", "预览指令"):
            if not self.cfg.allow_commands or not peer.admin:
                raise Refused("需要管理员启用游戏指令。")
            self.ensure_control(peer)
            if not self.engine.online:
                raise Refused("请先加入游戏。")
            key = (peer.room, peer.uid)
            if head in ("approve", "执行指令"):
                item = self.proposals.pop(key, None)
                if not item or item[1] != tail or item[2] <= time.monotonic() or item[3] != self.ticket:
                    raise Refused("确认码错误、超时或有更新的任务，请重新申请。")
                return await self.admin_command(peer, item[0], confirmed=True)
            if not tail or SECRET.search(tail):
                raise Refused("请说明想使用游戏指令实现的目标。")
            ticket = self.ticket
            scope = self.route(peer.room)
            _, steps = await self.brain.think(peer, self.engine.state, tail, "command", spoken=body)
            if (
                ticket != self.ticket
                or not self.engine.online
                or not self.alive
                or self.route(peer.room) != scope
            ):
                raise Refused("有更新的操作，请重新申请。")
            if len(steps) != 1 or not isinstance(steps[0], dict) or steps[0].get("op") != "command":
                raise Refused("模型未生成可用的指令。")
            return await self.admin_command(
                peer, steps[0].get("text"), preview=head in ("previewcmd", "预览指令")
            )
        if not game and head in ("bind", "绑定"):
            if not NAME.fullmatch(tail):
                raise Refused("用法 /mp bind 游戏名，绑定时请保持玩家在线。")
            if not self.journal.allow(("bind", peer.room, peer.uid), 3, 120) or not self.journal.allow(
                ("target", tail.lower()), 4, 120
            ):
                raise Refused("验证码请求过多，请稍后重试。")
            session, scope = self.engine.session, self.route(peer.room)
            p = await self.engine.rpc("query", op="locatePlayer", player=tail)
            if (
                session != self.engine.session
                or self.rooms.active(peer.room) is not room
                or not self.engine.online
                or self.route(peer.room) != scope
            ):
                raise Refused("会话已变化，请重新绑定。")
            code = self.rooms.issue(peer, p["name"], p["uuid"])
            try:
                await self.engine.rpc(
                    "say",
                    to=p["name"],
                    uuid=p["uuid"],
                    scope=scope,
                    _guard=lambda: self.route(peer.room) == scope,
                    text=f"[MinePartner] {peer.name} 申请绑定。仅本人操作时回原 QQ 会话发 /mp confirm {code}，2 分钟有效。",
                )
            except Refused:
                self.rooms.challenges.pop((peer.room, peer.uid), None)
                raise
            return f"请查看游戏私信，120 秒内在{channel}发送 /mp confirm 六位码。"
        if not game and head in ("confirm", "确认"):
            link = self.rooms.confirm(peer, tail)
            await self.rooms.save()
            return f"已在{channel}绑定，{link.nickname} 和 {link.player} 是同一人。{self.binding_hint(room, link)}"
        if not game and head in ("unbind", "解绑"):
            await self.unlink(peer.room, peer.uid)
            return "已解除本会话的游戏身份。"
        if peer.private and not self.rooms.link(peer):
            raise Refused("私聊请先用 /mp bind 游戏名 绑定。")
        if not game and self.servers and (play := play_order(body)):
            return await self.servers.travel(peer, play[0], join=True, goal=play[1])
        if not game and head == "play" and self.servers:
            name, _, goal = tail.partition(" ")
            if not name:
                raise Refused("请指定服务器，例如 /mp play 生存服 优先做石镐。")
            return await self.servers.travel(peer, name, join=True, goal=goal.strip())
        if (
            not game
            and head in ("servers", "服务器列表", "server", "切服", "换服", "加入服务器")
            and self.servers
        ):
            return await self.servers.travel(peer, tail, join=head in ("切服", "换服", "加入服务器"))
        if not game and head in ("whoami", "我是谁", "身份"):
            link = self.rooms.link(peer)
            if not link:
                return "还没绑定游戏角色，请发送 /mp bind 游戏名。"
            return f"你在{channel}绑定的游戏名为 {link.player}，QQ 称呼是{link.nickname}。{self.binding_hint(room, link)}"
        if not game and (head in ("receipts", "回执", "任务回执", "查看回执") or receipt_query(body)):
            return await self.receipts(peer)
        if not game and head in ("log", "记录"):
            rows = self.journal.recent(peer.room, 10, self.cfg.memory_minutes)
            return "\n".join(r.show() for r in rows)[-1400:] or "暂时没有同步记录。"
        if not game and head in ("say", "说"):
            await self.relay(peer, tail)
            return "已加入游戏消息队列。"
        if self.cfg.transport == "forge" and (order := home_order(body)) is not None:
            self.ensure_control(peer)
            if self.engine.mod_version == "0.1.0":
                raise Refused("家园保护需要 Forge 服务端伙伴 0.1.1 或更新版本。")
            link = self.rooms.link(peer)
            if not link or not self.engine.online:
                raise Refused("请先绑定游戏角色，并和伙伴一起上线。")
            mode, radius = order
            session = self.engine.session

            def current():
                return (
                    self.engine.session == session
                    and self.rooms.active(peer.room) is room
                    and self.rooms.link(peer) is link
                    and self.rooms.can_control(peer)
                )

            result = await self.engine.rpc(
                "home", mode=mode, radius=radius, player=link.player, uuid=link.uuid, _guard=current
            )
            if not current() or not isinstance(result, str) or not result:
                raise Refused("没有确认家园保护状态，请站在原处说「查看这里的保护」。")
            self.note("control", "已确认家园保护操作 · " + mode)
            return clean(result, 96)
        if head in ("mark", "标记"):
            self.ensure_control(peer)
            if not MARK.fullmatch(tail) or not self.engine.online:
                raise Refused("请在游戏在线后发送 /mp mark 地标名。")
            marks = self.rooms.landmarks(peer.room, create=True)
            if len(marks) >= 40 and tail not in marks:
                raise Refused("地标已满，请先 /mp unmark 地标名。")
            state = self.engine.state
            marks[tail] = {"pos": state["pos"], "dimension": state["dimension"]}
            await self.rooms.save()
            return "已标记我的位置为「" + tail + "」。"
        if head == "unmark":
            self.ensure_control(peer)
            self.rooms.landmarks(peer.room).pop(tail, None)
            await self.rooms.save()
            return "已移除地标。"
        if not game and (task := login_task(body)):
            return await self.goals.control(peer, task, joining=True)
        if queue := parse_queue(body):
            return await self.goals.control(peer, queue, game=game)
        if order := autonomy_order(body):
            return await self.request_mode(peer, *order)
        if head in ("resume", "继续施工"):
            return await self.resume_build(peer, game=game)
        if steps := local_plan(body):
            self.local_count += 1
            return await self.execute(peer, steps, body, self.reserve(peer), game=game)
        if a := local(body):
            if a["op"] == "make" and not body.lower().startswith("make "):
                a = {**a, "op": "obtain", "fresh": True}
            if a["op"] == "command" and not game and head in ("cmd", "command"):
                return await self.admin_command(peer, a["text"])
            return await self.direct(
                peer, a, body, game=game, explicit_admin=not game and head in ("cmd", "command")
            )
        if head in ("cmd", "command"):
            raise Refused("管理指令格式有误。")
        text = tail if head in ("chat", "plan", "设计", "design", "规划", "聊") else body
        if not text or SECRET.search(text):
            raise Refused("请给我一个具体的、不含秘密信息的目标。")
        role = (
            "chat"
            if head in ("chat", "聊") or (game and GREETING.fullmatch(body))
            else "build"
            if head in ("design", "设计") or BUILD_WORDS.search(text)
            else "plan"
            if head in ("plan", "规划") or GAME_WORDS.search(text) or not game
            else "game"
        )
        return await self.think(peer, text, role, game=game, spoken=spoken)

    async def unlink(self, room: str, uid: str) -> None:
        if not self.rooms.links.get(room, {}).get(uid) and (room, uid) not in self.rooms.challenges:
            return
        scope = self.revoke(room)
        self.rooms.unlink(room, uid)
        await self.close_public_channels(room)
        if any(p and (p.room, p.uid) == (room, uid) for p in (self.owner, self.active_peer)):
            with contextlib.suppress(Refused):
                await self.stop()
        if self.resume.get(room, (None,))[0] == uid:
            self.resume.pop(room, None)
        await self.flush_route(scope)
        if self.rooms.rooms.get(room) and self.rooms.rooms[room].private:
            self.journal.drop(room)
        await self.rooms.save()

    async def on_engine(self, event: str, data: dict) -> None:
        if not self.alive:
            return
        if event == "end":
            self.interrupted.clear()
            if not data.get("reset"):
                self.reset(self.engine.state)
            reason = engine_detail(data.get("reason"), "游戏连接已关闭")
            self.note(
                "connection",
                reason + (" · 等待重连" if self.engine.desired else ""),
                level="warning" if self.engine.desired else "info",
            )
        elif event == "spawned":
            self.note("connection", "游戏已连接 · " + player_name(self.display_name))
            for reply in list(self.interrupted.values()):
                self.spawn(self.acknowledge_interruption(reply))
        elif event == "reaction":
            self.reaction(data)
        elif event in ("notice", "result"):
            self.task_event(event, data)
        elif event == "chat":
            self.game_chat(data)

    def task_event(self, event: str, data: dict) -> None:
        if not self.alive:
            return
        if event == "notice":
            notice = engine_detail(data.get("text"), "引擎发出未分类提示，详情已隐去")
            job = next(
                (
                    j
                    for j in (self.job, self.submitting, self.awaiting and self.awaiting.job)
                    if j and j.id == data.get("id")
                ),
                None,
            )
            escort = self.engine.state.get("escort") or {}
            target = ""
            if not job and escort.get("mode") in ("follow", "guard"):
                target = LABELS[escort["mode"]] + " " + player_name(escort.get("player")) + " · "
            self.note(
                "game",
                target + notice,
                level="info"
                if notice.startswith(
                    (
                        "已加入",
                        "请在连接器",
                        "门已打开",
                        "寻路已排除",
                        "寻路破障",
                        "寻路垫脚",
                        "建筑保护 · ",
                        "图纸选材 · ",
                        "交付核对 · ",
                        "重新靠近 · ",
                        "护具升级 · ",
                        "附近找到 ",
                        "远射 ",
                        "战后恢复 · ",
                        "近战 ",
                        "采掘工具 ",
                        "已合成 ",
                        "指定拆除 ",
                    )
                )
                else "warning",
                trace=job.trace if job else "",
                goal=job.goal_id if job else 0,
            )
        elif event == "result":
            # A short step may finish before the JSON-RPC acknowledgment arrives.
            if self.submitting and data.get("id") == self.submitting.id:
                if self.early_result is None:
                    self.early_result = data
                return
            if self.awaiting and data.get("id") == self.awaiting.job.id:
                pending = self.awaiting
                if not self.waiting_valid(pending):
                    self.check_pending("会话已变化")
                    return
                self.awaiting = None
                job = pending.job
                if job.autonomous:
                    self.note("task", "收到自主行动的延迟结果 · 已按原任务编号核实", trace=job.trace)
                    self.settle(job, data)
                    return
                if self.job and self.job.goal_id:
                    self.goals.finish(self.job.goal_id, False, "被新任务接替", cancelled=True)
                self.job = None
                self.accepted_id = job.id
                self.active_peer = job.peer
                self.auto_paused = False
                self.note("task", "收到延迟结果 · 已按原任务编号核实", trace=job.trace, goal=job.goal_id)
                self.settle(job, data)
                return
            if not self.job or data.get("id") != self.job.id:
                return
            job, self.job = self.job, None
            self.settle(job, data)

    def settle(self, job: Job, data: dict, *, ending=False) -> None:
        text = clean(data.get("detail"), 300)
        if not ending and data.get("cancelled") and self.remember_interruption(job, text):
            return
        ok = data.get("ok") is True and not data.get("cancelled")
        goal_report = ""
        index = data.get("index", 0 if len(job.actions) == 1 else None)
        if (
            type(index) is not int
            or not 0 <= index < len(job.actions)
            or (ok and index != len(job.actions) - 1)
        ):
            if not job.goal_id:
                self.unconfirmed(job, "引擎未确认全部步骤", notify=not job.autonomous)
                return
            ok, text, index = False, "引擎未确认全部步骤，请核对现场", len(job.actions) - 1
        if ok and (
            job.goal_id or job.actions[index]["op"] in ("enter", "exit", "organize", "bedspawn", "prospect")
        ):
            if issue := unmet(job.actions[index], data, text):
                if not job.goal_id:
                    self.unconfirmed(job, issue, notify=not job.autonomous)
                    return
                ok, text = False, issue
        if job.goal_id:
            proof = data.get("proof")
            wood = proof.get("wood") if isinstance(proof, dict) else data.get("wood")
            goal_report = self.goals.finish(
                job.goal_id, ok, text, cancelled=bool(data.get("cancelled")), wood=wood
            )
        if job.autonomous:
            if not ok and not data.get("cancelled"):
                self.experience.failed(job.situation, job.actions[index], text)
            elif ok:
                self.routine_miss = None
            if ok and self.focus_steps and job.focus_revision == self.auto_revision:
                target = self.focus_steps[0]
                if target["op"] == "obtain":
                    self.check_focus(self.engine.state)
                elif any(all(a.get(k) == v for k, v in target.items()) for a in job.actions):
                    self.advance_focus()
            self.auto_results.append(
                {
                    "行动": [
                        {k: v for k, v in step.items() if k not in ("design", "uuid")} for step in job.actions
                    ],
                    "步骤": data.get("index", 0) + 1 if type(data.get("index")) is int else None,
                    "完成": ok,
                    "结果": clean(text, 180),
                }
            )
        step = job.actions[index]
        review = data.get("unconfirmed")
        if type(review) is not int or not 0 <= review <= index or job.actions[review]["op"] != "give":
            review = None
        if ok and step["op"] == "give" and not job.goal_id:
            proof = data.get("proof")
            # Direct orders may name a visible player other than the bound caller.
            expected = step
            if not step.get("uuid") and isinstance(proof, dict):
                expected = {**step, "uuid": player_id(proof.get("uuid"))}
            if unmet(expected, data, text):
                review = index
        if review is not None:
            detail = "有其他拾取者，未确认交给目标" if "有其他拾取者" in text else "未确认对方拾取"
            check = f"第 {review + 1} 步 · {describe([job.actions[review]])} · {detail}，请核对背包"
            text = check if ok or review == index else check + "；" + text
        if review is not None and ok:
            summary = "待核对 · " + text
        else:
            stage = "已完成" if ok else "已中断" if data.get("cancelled") else "执行失败"
            summary = f"{stage} · 第 {index + 1}/{len(job.actions)} 步 · {describe([step])}"
            if not text:
                text = summary
            detail = (
                engine_detail(text, "" if ok else "引擎未提供可公开的原因") if step["op"] != "command" else ""
            )
            if ok and step["op"] == "prospect":
                proof = data["proof"]
                detail = f"开矿道推进 {proof['steps']} 格，新增 {step['item']} ×{proof['gained']}"
            if ok and step["op"] == "organize":
                proof = data["proof"]
                detail = f"已整理背包，腾出 {proof['gained']} 格，剩余空位 {proof['free']} 格"
            if detail:
                summary += " · " + detail
        verified = ok and review is None
        self.note(
            "success" if verified else "task",
            summary,
            level="info" if verified else "warning",
            trace=job.trace,
            goal=job.goal_id,
            recipient=self.goals.owner(job.peer) if not job.autonomous and self.rooms.link(job.peer) else "",
        )
        if job.autonomous or (data.get("cancelled") and self.submitting):
            return
        room = self.rooms.active(job.peer.room)
        if job.peer.room != "@panel" and (not room or not self.rooms.can_control(job.peer)):
            return
        if any(action["op"] in ("build", "design") for action in job.actions[:index]):
            self.resume.pop(job.peer.room, None)
        if step["op"] in ("build", "design"):
            if ok:
                self.resume.pop(job.peer.room, None)
            elif data.get("origin"):
                self.resume[job.peer.room] = (
                    job.peer.uid,
                    [self.resume_step(step, data["origin"], data.get("wood"))],
                    self.engine.state.get("dimension", ""),
                )
                text += " · 修复后可 /mp resume 续建"
        if not room:
            return
        if goal_report:
            text = goal_report + (" · " + text if text else "")
        self.journal.remember(room.key, "任务", self.display_name, text)

        # A shared remark may replace the receipt, but a silent model or a timeout
        # should not leave the requester guessing whether the build succeeded.
        def receipt(allow_game=True):
            if (
                not self.cfg.report_tasks
                or self.rooms.active(job.peer.room) is not room
                or not self.rooms.can_control(job.peer)
                or (
                    ok
                    # Immediate lightweight actions already replied to the caller.
                    # For a queued escort the first reply only acknowledged enqueue.
                    and not job.goal_id
                    and len(job.actions) == 1
                    and step["op"] in ("follow", "guard", "wave", "look", "jump", "face")
                )
            ):
                return
            quiet = self.companion.mode(job.peer) == "quiet"
            if not job.game or not verified or not quiet:
                with tracing(job.trace, goal=job.goal_id):
                    self.queue_receipt(job.peer, room, "[旅伴] " + text)
            if (
                allow_game
                and not ending
                and (self.accepted_id == job.id or bool(job.goal_id))
                and job.game
                and room.relay != "off"
                and not quiet
                and not data.get("cancelled")
            ):
                line = result_line(
                    job.actions[review] if review is not None else step, ok, text, len(job.actions)
                )
                if line:
                    with tracing(job.trace, goal=job.goal_id):
                        self.spawn(self.task_reply(job, line), room.key, urgent=True)

        link = self.rooms.link(job.peer)
        if not (
            verified
            and not ending
            and link
            and self.accepted_id == job.id
            and self.active_peer == job.peer
            and not data.get("cancelled")
            and not job.goal_id
            and step["op"] in ("build", "design")
            and self.companion.react(
                {"kind": "built", "player": link.player, "uuid": link.uuid}, on_silent=receipt
            )
        ):
            receipt()
        # A partial craft consumes materials. Never retry it or replay a previous step.
        if (
            not ok
            and not ending
            and not data.get("cancelled")
            and job.retry
            and self.ticket == job.ticket
            and index == 0
            and step["op"] in ("go", "come", "sleep", "equip")
        ):
            self.spawn(self.recover(job, text), room.key)

    async def acknowledge_interruption(self, reply: PendingReply) -> None:
        """A respawn may interrupt speech. Never replay actions or cross a new login."""
        peer, link = reply.peer, reply.link
        key = peer.room

        def valid():
            if not (
                self.interrupted.get(key) is reply
                and self.alive
                and self.cfg is reply.cfg
                and self.engine.online
                and self.engine.session == reply.session
                and self.generation == reply.generation + 1
            ):
                return False
            if not link:
                return self.cfg.visitor_chat
            room = self.rooms.active(key)
            return bool(
                room
                and room.relay != "off"
                and self.rooms.link(peer) is link
                and self.rooms.can_control(peer)
            )

        try:
            if not valid():
                return
            line = "刚才没听清，能再说一遍吗？"
            if link:
                sent = await self.game_reply(peer, line, guard=valid, check_player=True)
            else:
                sent = await self.visitor_reply(peer, line, valid)
            if sent:
                self.companion.stats["respawn_replies"] += 1
                if link:
                    self.companion.open(peer, link.uuid)
                else:
                    self.visitors.reopen(peer)
        except Refused:
            self.note("warning", "重生后未能接回对话，玩家可能已离线。")
        finally:
            if self.interrupted.get(key) is reply:
                self.interrupted.pop(key, None)

    async def recover(self, job: Job, issue: str) -> None:
        try:
            reply = await self.think(job.peer, job.text, "replan", game=job.game, failed=job, issue=issue)
            if reply:
                await self.game_reply(job.peer, reply)
        except Refused as exc:
            self.note("warning", str(exc))

    async def task_reply(self, job: Job, line: str) -> None:
        generation = self.generation

        def current():
            return (
                self.generation == generation
                and (self.accepted_id == job.id or bool(job.goal_id))
                and self.active_peer == job.peer
                and self.rooms.can_control(job.peer)
                and self.companion.mode(job.peer) != "quiet"
            )

        # Allow the acceptance message to leave first even for an instant action.
        await asyncio.sleep(0.6)
        if current():
            try:
                await self.say(job.peer, line, guard=current)
                self.note("receipt", "任务回报已提交游戏频道")
            except Refused:
                self.note("receipt", "游戏频道未确认任务回报", level="warning")

    async def quiet_say(self, peer: Peer, text: str) -> None:
        with contextlib.suppress(Refused):
            await self.say(peer, text)

    async def game_reply(
        self, peer: Peer, text: str, *, guard=None, check_player=False, receipt=False
    ) -> bool:
        room = self.rooms.active(peer.room)
        if not room or not text or not self.alive or SECRET.search(text) or (guard and not guard()):
            return False
        if peer.private and not self.rooms.link(peer):
            return False
        try:
            await self.say(peer, text, guard=guard, check_player=check_player)
        except Refused:
            return False
        if (guard and not guard()) or self.rooms.active(peer.room) is not room:
            return False
        self.journal.remember(room.key, "旅伴", self.display_name, text)
        if room.platform != "minecraft":
            if receipt:
                self.queue_receipt(peer, room, f"[旅伴] {text}")
            else:
                self.spawn(self.publish(room, f"[旅伴] {text}"), room.key)
        self.companion.last_chat[peer.room] = time.monotonic()
        return True

    def record_game_line(self, room: Room, link: Link | None, player: str, uuid: str, text: str) -> None:
        self.companion.heard(room.key, uuid, game=True)
        if link and link.player != player:
            link.player = player
            self.spawn(self.rooms.save())
        label = f"{link.nickname}（{player}）" if link and room.platform != "minecraft" else player
        if not uuid:
            label += "（未验证）"
        self.journal.remember(room.key, "MC", label, text)
        if room.platform != "minecraft":
            self.spawn(self.publish(room, f"[MC] {label}：{text}"), room.key)

    def game_chat(self, data: dict) -> None:
        text = clean(data.get("text"), 300)
        player = str(data.get("player", ""))
        uuid = player_id(data.get("uuid", ""))
        private = data.get("private") is True
        if (
            not self.alive
            or not self.engine.online
            or not NAME.fullmatch(player)
            or not text
            or ECHO.match(text)
            or SECRET.search(text)
            or player.lower() == str(self.engine.state.get("name", "")).lower()
            or text.startswith("/")
            or not self.journal.once(("game", player, uuid, private, text), 1.5)
        ):
            return
        self.companion.stats["heard"] += 1
        if not private:
            self.visitors.heard(uuid)
            for key in self.rooms.public:
                self.companion.heard(key, uuid, game=True)
        self.interrupted.pop(self.visitors.key(uuid, private), None)
        controller = personal = None
        for room in list(self.rooms.rooms.values()):
            if not room.enabled or room.relay == "off" or (private and not room.private):
                continue
            link = self.rooms.by_uuid(room.key, uuid) if uuid else None
            if room.private and not link:
                continue
            # Relay by channel. A private binding never subscribes to the public feed.
            if room.private == private:
                self.record_game_line(room, link, player, uuid, text)
            # Formatted messages are for display only. Admin privileges never cross from QQ.
            if not link:
                continue
            peer = Peer(room.key, link.umo, room.platform, link.uid, link.nickname, room.private)
            if not self.rooms.can_control(peer):
                continue
            if room.private and not private:
                personal = peer, room, link
            elif controller is None or peer == self.active_peer:
                controller = peer, room, link
        if not controller and personal:
            peer, room, link = personal
            if self.cfg.private_public_mode == "public":
                if link.player != player:
                    link.player = player
                    self.spawn(self.rooms.save())
                controller = self.rooms.public_channel(room, link, player)
                self.record_game_line(controller[1], controller[2], player, uuid, text)
            elif self.cfg.private_public_mode == "whisper":
                controller = replace(peer, public_call=True), room, link
        if controller:
            peer, room, link = controller
            # In whisper mode import just the explicit request, never unrelated public speech.
            public_player = player if room.private and not private else ""
            if not public_player:
                self.interrupted.pop(room.key, None)
                self.visitors.cancel(uuid, private)
            body = addressed(text, self.cfg.alias, self.display_name)
            if text.lower().startswith("!mp "):
                body = text[4:].strip()
            if private and not body:
                body = text
            if body:
                self.companion.addressing.pop(room.key, None)
                self.dispatch_game(peer, body, room, link, spoken=text, public_player=public_player)
            elif not private:
                # Only resolve the active session for a plausible name. Reading the local
                # persona registry is cheap and avoids a DB lookup for every chat line.
                pm = getattr(self.ctx, "persona_manager", None)
                names = (
                    [self.cfg.persona]
                    if self.cfg.persona
                    else [p["name"] for p in getattr(pm, "personas_v3", ()) if p.get("name")]
                )
                candidate = self.companion.addressing.get(room.key)
                possible = addressed(text, *names) if names else None
                if candidate and candidate[0] == uuid and (not public_player or not names or possible):
                    # One lookup per speaker burst keeps repeated names in arrival order.
                    candidate[1].append(text)
                elif pm and (not names or possible):
                    batch = (uuid, [text])
                    self.companion.addressing[room.key] = batch
                    stop = is_stop(possible or text)
                    if not self.spawn(
                        self.persona_call(
                            peer,
                            names,
                            room,
                            link,
                            self.ticket,
                            self.engine.session,
                            self.generation,
                            batch,
                            public_player=public_player,
                        ),
                        room.key,
                        urgent=stop,
                    ):
                        self.companion.addressing.pop(room.key, None)
                elif public_player:
                    if self.cfg.visitor_chat:
                        self.visitors.receive(player, uuid, private, text)
                elif w := self.companion.take(peer, uuid, text):
                    self.dispatch_game(peer, text, room, link, followup=True, chat_only=w.implicit)

        elif uuid and self.cfg.visitor_chat:
            self.visitors.receive(player, uuid, private, text)

    async def visitor_reply(self, peer: Peer, line: str, guard, *, mention=False) -> bool:
        if (
            not line
            or not guard()
            or SECRET.search(line)
            or ECHO.match(line)
            or line.startswith(("/", "!", "#"))
        ):
            return False
        if mention and not peer.private and not line.casefold().startswith(peer.name.casefold()):
            line = clean(f"{peer.name}，{line}", 180)
        args = {"to": peer.name} if peer.private else {"recipient": peer.name}
        await self.engine.rpc("say", text=line, uuid=peer.uid, _guard=guard, **args)
        if not guard():
            return False
        if not peer.private:
            self.mirror_public(line)
        return True

    def mirror_public(self, line: str) -> None:
        for room in self.rooms.rooms.values():
            if room.enabled and not room.private and room.relay != "off":
                self.journal.remember(room.key, "旅伴", self.display_name, line)
                self.spawn(self.publish(room, f"[旅伴] {line}"), room.key)
                self.companion.last_chat[room.key] = time.monotonic()

    async def persona_call(
        self,
        peer: Peer,
        names: list[str],
        room: Room,
        link,
        ticket: int,
        session: int,
        generation: int,
        batch,
        *,
        public_player: str = "",
    ) -> None:
        try:
            name, _ = await self.brain.selected_persona(peer)
        finally:
            current = self.companion.addressing.get(room.key) is batch
            if current:
                self.companion.addressing.pop(room.key, None)
        if (
            self.engine.online
            and self.engine.session == session
            and self.generation == generation
            and self.rooms.active(peer.room) is room
            and self.rooms.link(peer) is link
            and room.relay != "off"
            and self.rooms.can_control(peer)
        ):
            # Another player may have interrupted the conversation during the host lookup.
            # Still honor an explicitly addressed stop, never replay the remaining actions.
            if stop := next((line for line in batch[1] if is_stop(addressed(line, name) or "")), None):
                self.dispatch_game(peer, "stop", room, link, spoken=stop, public_player=public_player)
                return
            if not current or self.ticket != ticket:
                return
            for fragment in batch[1]:
                body = addressed(fragment, name)
                if body:
                    self.dispatch_game(peer, body, room, link, spoken=fragment, public_player=public_player)
                elif public_player:
                    continue
                elif names and addressed(fragment, *names):
                    self.companion.windows.pop(peer.room, None)
                elif w := self.companion.take(peer, link.uuid, fragment):
                    self.dispatch_game(peer, fragment, room, link, followup=True, chat_only=w.implicit)
                if self.emergency_running:
                    break

    def dispatch_game(
        self,
        peer: Peer,
        body: str,
        room: Room,
        link,
        *,
        followup=False,
        chat_only=False,
        spoken="",
        public_player: str = "",
    ) -> None:
        if public_player:
            self.interrupted.pop(room.key, None)
            self.visitors.cancel(link.uuid, False)
            self.record_game_line(room, link, public_player, link.uuid, spoken)
        phrase = body.rstrip("。！!~～").strip()
        if phrase in FINISH:
            self.companion.clear(peer.room)
            return
        if not followup:
            self.companion.open(peer, link.uuid)
        if is_stop(phrase):
            if not self.emergency_running:
                self.emergency_running = True
                self.spawn(self.emergency(peer), urgent=True)
            return
        try:
            immediate = (
                phrase in QUIET | {"聊起来", "继续聊天"}
                or phrase.startswith(("陪伴", "companion "))
                or (
                    not chat_only
                    and (
                        phrase.startswith(("mark ", "unmark "))
                        or (self.cfg.transport == "forge" and home_order(phrase))
                        or parse_queue(body)
                        or autonomy_order(body)
                        or local(body)
                        or local_plan(body)
                    )
                )
            )
        except Refused:
            immediate = True
        if immediate:
            # Local control takes precedence over unfinished planning by the same speaker.
            for flag in (False, True):
                self.companion.queues.pop((room.key, link.uuid, flag), None)
            self.spawn(
                self.game_instruction(peer, body, room, self.engine.session, link, self.generation), room.key
            )
            return
        # Combine short bursts from the same verified speaker before asking a model.
        key = (room.key, link.uuid, chat_only)
        existing = self.companion.queues.get(key)
        if existing is not None:
            existing.append((body, spoken or body))
            self.companion.stats["merged"] += 1
            return
        batch = [(body, spoken or body)]
        session, generation, epoch = self.engine.session, self.generation, self.companion.epoch(room.key)
        self.companion.queues[key] = batch
        mutex = self.companion.serial.setdefault(room.key, asyncio.Lock())

        async def flush():
            await asyncio.sleep(0.42)
            async with mutex:
                if (
                    self.companion.queues.get(key) is not batch
                    or self.companion.epochs.get(room.key) is not epoch
                ):
                    return
                self.companion.queues.pop(key, None)
                await self.game_instruction(
                    peer,
                    "，".join(item[0] for item in batch),
                    room,
                    session,
                    link,
                    generation,
                    chat_only=chat_only,
                    spoken="，".join(item[1] for item in batch),
                )

        if not self.spawn(flush(), room.key):
            self.companion.queues.pop(key, None)

    @traced
    async def emergency(self, peer: Peer) -> None:
        try:
            if self.rooms.can_control(peer) and self.engine.online:
                self.note("control", "MC 收到已授权玩家急停")
                await self.stop()
                room = self.rooms.active(peer.room)
                if room:
                    self.journal.remember(peer.room, "旅伴", self.display_name, "已急停。")
                    self.spawn(self.quiet_say(peer, "已急停。"), peer.room)
        finally:
            self.emergency_running = False

    @traced
    async def game_instruction(
        self,
        peer: Peer,
        body: str,
        room: Room,
        session: int,
        link,
        generation: int | None = None,
        *,
        chat_only=False,
        spoken="",
    ) -> None:
        if generation is not None and generation != self.generation:
            return

        def current():
            return (
                self.alive
                and self.engine.online
                and self.engine.session == session
                and self.rooms.active(peer.room) is room
                and self.rooms.link(peer) is link
                and self.rooms.can_control(peer)
                and room.relay != "off"
                and self.generation == turn.generation
                and (turn.stop_ticket is None or self.ticket == turn.stop_ticket)
                and self.cfg is turn.cfg
            )

        with self.track_reply(peer, link, current) as turn:
            if not current():
                return
            source = "MC 私信" if peer.private and not peer.public_call else "MC 公屏"
            binding = "私聊绑定" if peer.private or peer.public_call else "群绑定"
            reply_to = "私信" if peer.private else "公屏"
            access = "只聊天" if chat_only else "可行动"
            self.note(
                "chat", f"{source} · {player_name(link.player)} · {binding} · {access} · 回复到{reply_to}"
            )
            try:
                result = (
                    await self.think(peer, body, "chat", game=True, spoken=spoken)
                    if chat_only
                    else await self.handle(peer, body, game=True, spoken=spoken)
                )
            except Refused as exc:
                self.note("warning", "游戏请求未完成 · " + str(exc))
                result = str(exc)
        if current() and result:
            if await self.game_reply(peer, result, guard=current):
                self.companion.stats["replies"] += 1
                self.note("chat", "回复已交给游戏引擎 · " + reply_to)
            elif current():
                self.note("warning", "游戏回复未发送，请检查连接和聊天权限。")

    @traced
    async def qq(
        self, peer: Peer, text: str, msg_id: str, *, wake=False, prefixed=False
    ) -> tuple[bool, str, bool]:
        """Return (consume event, direct reply, mirror native response)."""
        text = text.strip()
        match = COMMAND.fullmatch(text)
        room = self.rooms.active(peer.room)
        if not match and not room:
            return False, "", False
        if match and SECRET.search(text):
            raise Refused("消息包含敏感信息，已拦截。")
        if msg_id and not self.journal.once(("qq", peer.room, peer.uid, msg_id)):
            return bool(match), "", False
        if not text or ECHO.match(text):
            return False, "", False
        if room and self.engine.online and not SECRET.search(text):
            self.companion.heard(peer.room)
        if match:
            body = match.group(1).strip()
            public_action = (
                not play_order(body)
                and not personal_request(body)
                and not re.match(
                    r"^(?:apply|link|接入|help|帮助|陪伴|companion|安静|聊起来|台词|lines|source|源码|bind|绑定|confirm|确认|解绑|unbind|say|说|log|记录|receipts|任务回执|回执|查看回执|身份|我是谁|whoami|cmd|command|suggest|previewcmd|预览指令|approve|建议指令|执行指令|mark|标记|unmark|play|servers|server|切服|换服|加入服务器|服务器列表)(?:\s|$)",
                    body,
                    re.IGNORECASE,
                )
            )
            if public_action and self.cfg.transport == "forge" and home_order(body):
                public_action = False
            if public_action and body and room and self.rooms.can_control(peer) and not SECRET.search(body):
                self.journal.remember(peer.room, "QQ", self.author(peer), body)
            self.note("chat", ("QQ 私聊" if peer.private else "QQ 群聊") + " · 收到 /mp 请求")
            result = await self.handle(peer, body)
            if public_action and body and result and room and self.rooms.active(peer.room) is room:
                self.journal.remember(peer.room, "旅伴", self.display_name, result)
                if (
                    self.rooms.can_control(peer)
                    and (
                        local(body) is None
                        or (
                            self.voices.get((peer.room, peer.uid))
                            and local(body)["op"] in ("follow", "guard")
                        )
                    )
                    and not local_plan(body)
                    and room.relay != "off"
                ):
                    await self.quiet_say(peer, result)
            return True, result, False
        if not room:
            return False, "", False
        if text.lower().startswith("#mc "):
            await self.relay(peer, text[4:].strip())
            return True, "", False
        if not self.engine.online or text.startswith(("/", "!", "#")) or SECRET.search(text):
            return False, "", False
        if peer.private and not self.rooms.link(peer):
            return False, "", False
        # Let AstrBot decide whether to wake and which persona, provider and tools to use.
        # An unambiguous emergency stop must never wait for a model.
        body = addressed(text, self.cfg.alias, self.display_name) or (text if wake else "")
        if wake and self.rooms.can_control(peer) and body == text:
            # The host may leave the spoken name in the text after an @mention.
            # Resolve persona names only for exact local controls.
            pm = getattr(self.ctx, "persona_manager", None)
            names = [p["name"] for p in getattr(pm, "personas_v3", ()) if p.get("name")]
            possible = (addressed(text, *names) or "").rstrip("。！!~～")
            if (
                is_stop(possible)
                or possible in QUIET
                or room_plan(possible)
                or (
                    self.cfg.transport == "forge"
                    and (home_order(possible) or light_order(possible) or mining_order(possible))
                )
            ):
                with contextlib.suppress(Exception):
                    async with asyncio.timeout(0.7):
                        name, _ = await self.brain.selected_persona(peer)
                        body = addressed(text, name) or body
        phrase = body.rstrip("。！!~～").strip()
        if (
            (
                phrase in QUIET | {"聊起来", "继续聊天"}
                or room_plan(phrase)
                or (
                    self.cfg.transport == "forge"
                    and (home_order(phrase) or light_order(phrase) or mining_order(phrase))
                )
            )
            and self.rooms.can_control(peer)
            and self.rooms.link(peer)
        ):
            return True, await self.handle(peer, phrase), False
        if is_stop(phrase) and self.rooms.can_control(peer):
            result = await self.stop()
            self.journal.remember(peer.room, "旅伴", self.display_name, result)
            return True, result, False
        if prefixed:
            return False, "", False
        if room.relay == "all":
            if personal_request(text):
                return False, "", False
            self.journal.remember(peer.room, "QQ", self.author(peer), text)
            self.spawn(self.forward_text(peer, text), peer.room)
        return False, "", room.relay == "all" and wake

    async def forward_text(self, peer: Peer, text: str) -> None:
        if not self.journal.allow(("mirror", peer.room), 10, 10):
            self.skipped += 1
            return
        try:
            await self.say(peer, text, player_said=True)
        except Refused:
            self.skipped += 1
