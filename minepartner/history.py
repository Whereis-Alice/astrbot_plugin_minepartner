"""Bounded asynchronous log writes and keyset pagination for the private admin view."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import sqlite3
import time
from collections import deque
from pathlib import Path

from .diagnostics import CATEGORY, PURPOSE, sanitized
from .settings import Refused, clean

CREATE = """CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    world TEXT NOT NULL, time INTEGER NOT NULL, kind TEXT NOT NULL, level TEXT NOT NULL,
    trace TEXT NOT NULL, goal INTEGER NOT NULL, text TEXT NOT NULL, model TEXT NOT NULL, role TEXT NOT NULL, recipient TEXT NOT NULL
)"""
COLUMNS = "id, time, kind, level, trace, goal, text, model, role"
GROUPS = {
    "action": ("task", "control", "success", "tool", "progress", "receipt"),
    "system": ("config", "connection", "game"),
    "issue": ("warning", "error"),
}
HISTORY_ERROR = "日志存储暂不可用，营地仍可查看近期记录。"


def number(value, maximum: int) -> int:
    if not re.fullmatch(r"\d{1,16}", str(value)) or not 0 <= int(value) <= maximum:
        raise Refused("日志筛选参数无效。")
    return int(value)


def filters(query) -> tuple[str, list, int]:
    kind, level = query.get("kind", "all"), query.get("level", "all")
    if kind not in {"all", *CATEGORY, *GROUPS} or level not in ("all", "info", "issue", "warning", "error"):
        raise Refused("未知的日志分类或级别。")
    parts, params = [], []
    if kind != "all":
        if kind == "issue":
            level = "issue"
        else:
            kinds = GROUPS.get(kind, (kind,))
            parts.append("kind IN (" + ",".join("?" for _ in kinds) + ")")
            params.extend(kinds)
    if level == "issue":
        parts.append("level IN ('warning','error')")
    elif level != "all":
        parts.append("level=?")
        params.append(level)
    since = number(query.get("since", 0), 100_000_000_000)
    until = number(query.get("until", 0), 100_000_000_000)
    if until and since >= until:
        raise Refused("开始时间需要早于结束时间。")
    for sql, value in (
        ("time >= ?", since),
        ("time < ?", until),
        ("goal = ?", number(query.get("goal", 0), 10**12)),
    ):
        if value:
            parts.append(sql)
            params.append(value)
    if trace := query.get("trace"):
        if not re.fullmatch(r"T[a-zA-Z0-9-]{1,32}", trace):
            raise Refused("请使用记录中的请求编号。")
        parts.append("trace=?")
        params.append(trace)
    if model := clean(query.get("model"), 96):
        parts.append("model=?")
        params.append(model)
    if role := query.get("role"):
        if role not in PURPOSE:
            raise Refused("未知的模型用途。")
        parts.append("role=?")
        params.append(role)
    if search := clean(query.get("q"), 96):
        parts.append("(instr(lower(text),lower(?)) OR instr(lower(trace),lower(?)))")
        params.extend([search, search])
    limit = number(query.get("limit", 60), 500)
    if not limit:
        raise Refused("请选择有效的日志条数。")
    return "".join(" AND " + part for part in parts), params, limit


def scope(world: str) -> str:
    return hashlib.sha256(world.encode()).hexdigest()


class History:
    def __init__(self, home: Path, settings):
        self.path = home / "activity.sqlite3"
        self.settings = settings
        self.pending = deque()
        self.lock = asyncio.Lock()
        self.writer: asyncio.Task | None = None
        self.closed = False
        self.error = ""
        self.dropped = 0
        self.revision = 0
        self.last_clean = 0
        self.last_days = None

    def record(self, entry: dict):
        if self.closed:
            return
        self.revision += 1
        if len(self.pending) >= 5000:
            self.pending.popleft()
            self.dropped += 1
        self.pending.append(
            (
                scope(self.settings().world),
                entry["time"],
                entry["kind"],
                entry["level"],
                entry["trace"],
                entry.get("goal", 0),
                sanitized(entry["text"]),
                sanitized(entry.get("model", "")),
                entry.get("role", ""),
                entry.get("recipient", ""),
            )
        )
        if not self.writer or self.writer.done():
            with contextlib.suppress(RuntimeError):
                loop = asyncio.get_running_loop()
                self.writer = loop.create_task(self._later())

    async def _later(self):
        delay = 0.5
        while self.pending and not self.closed:
            await asyncio.sleep(delay)
            await self.flush()
            delay = min(60, delay * 2) if self.error else 0.5

    def _save(self, rows: list, days: int, prune: bool):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(self.path, timeout=2)) as con, con:
            self.path.chmod(0o600)
            con.execute(CREATE)
            con.execute("CREATE INDEX IF NOT EXISTS by_world ON events(world,id)")
            con.execute("CREATE INDEX IF NOT EXISTS by_time ON events(time)")
            con.execute("CREATE INDEX IF NOT EXISTS by_goal ON events(world,goal,id)")
            con.execute("CREATE INDEX IF NOT EXISTS by_trace ON events(world,trace,id)")
            con.execute("CREATE INDEX IF NOT EXISTS by_model ON events(world,model) WHERE model!=''")
            con.execute(
                "CREATE INDEX IF NOT EXISTS by_recipient ON events(world,recipient,id) WHERE recipient!=''"
            )
            con.executemany(
                "INSERT INTO events(world,time,kind,level,trace,goal,text,model,role,recipient) VALUES(?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            if prune and days > 0:
                con.execute("DELETE FROM events WHERE time < ?", (max(0, int(time.time()) - days * 86400),))

    async def flush(self):
        async with self.lock:
            days = self.settings().log_days
            prune = self.last_days != days or time.monotonic() - self.last_clean > 3600
            if not self.pending and not prune:
                return
            rows = list(self.pending)
            self.pending.clear()
            task = asyncio.create_task(asyncio.to_thread(self._save, rows, days, prune))
            cancelled = False
            try:
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    # The SQLite worker still owns this batch until it commits or
                    # fails. On shutdown keep failed rows for the final flush.
                    cancelled = True
                    await task
            except (OSError, sqlite3.Error):
                self.error = HISTORY_ERROR
                self.pending.extendleft(reversed(rows))
                while len(self.pending) > 5000:
                    self.pending.popleft()
                    self.dropped += 1
                if cancelled:
                    raise asyncio.CancelledError from None
                return
            self.error = ""
            if prune:
                self.last_days = days
                self.last_clean = time.monotonic()
            if cancelled:
                raise asyncio.CancelledError

    @staticmethod
    def _timeline(con, world, ceiling, trace, goal):
        """Include each step's latest evidence, even if the event list has several pages."""
        if not trace and not goal:
            return []
        column, value = ("trace", trace) if trace else ("goal", goal)
        rows = con.execute(
            "WITH steps AS ("
            "SELECT goal, min(id) first_id, min(time) started, max(time) updated, "
            "min(CASE WHEN kind='control' THEN id END) request_id, "
            "max(CASE WHEN kind IN ('task','success','progress','control') THEN id END) action_id, "
            "max(CASE WHEN kind='receipt' AND instr(text,'游戏频道')=0 THEN id END) receipt_id, "
            "max(CASE WHEN kind='receipt' AND instr(text,'游戏频道')>0 THEN id END) game_id, "
            "max(CASE WHEN kind='game' THEN id END) decision_id, "
            "sum(kind='receipt' AND text LIKE 'QQ 适配器未接收%') retries "
            f"FROM events WHERE world=? AND id<=? AND {column}=? GROUP BY goal) "
            "SELECT steps.*, e.id, e.kind, e.level, e.text FROM steps JOIN events e "
            "ON e.id IN (request_id,action_id,receipt_id,decision_id,game_id) "
            "ORDER BY first_id,e.id",
            (world, ceiling, value),
        )
        summary = {}
        for row in rows:
            part = summary.get(row["goal"])
            if part is None:
                part = {k: row[k] for k in ("goal", "started", "updated", "retries")}
                summary[row["goal"]] = part
            entry = {"text": sanitized(row["text"]), "level": row["level"], "kind": row["kind"]}
            for name in ("request", "action", "receipt", "decision", "game"):
                if row[name + "_id"] == row["id"]:
                    part[name] = entry
        return list(summary.values())

    def _read(self, world, condition, params, limit, before, ceiling, rows_only, ascending, trace="", goal=0):
        with contextlib.closing(sqlite3.connect(self.path, timeout=2)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            world = scope(world)
            if not ceiling:
                ceiling = con.execute(
                    "SELECT coalesce(max(id),0) FROM events WHERE world=?", (world,)
                ).fetchone()[0]
            base = " FROM events WHERE world=? AND id<=?" + condition
            args = (world, ceiling, *params)
            extra = {}
            if not rows_only:
                summary = con.execute(
                    "SELECT count(*) AS total, coalesce(sum(level!='info'),0) AS issues, "
                    "coalesce(sum(kind='success'),0) AS successes, coalesce(sum(role!=''),0) AS models"
                    + base,
                    args,
                ).fetchone()
                models = con.execute(
                    "SELECT DISTINCT model FROM events WHERE world=? AND model!='' ORDER BY model LIMIT 150",
                    (world,),
                )
                extra = {"counts": dict(summary), "models": [sanitized(row[0]) for row in models]}
                if trace or goal:
                    extra["timeline"] = self._timeline(con, world, ceiling, trace, goal)
            order = " AND id>? ORDER BY id ASC" if ascending else " AND id<? ORDER BY id DESC"
            cursor = before if ascending else before or ceiling + 1
            rows = con.execute(
                "SELECT " + COLUMNS + base + order + " LIMIT ?",
                (*args, cursor, limit + 1),
            ).fetchall()
            items = [{**dict(row), "text": sanitized(row["text"])} for row in rows[:limit]]
            return {
                "items": items,
                **extra,
                "ceiling": ceiling,
                "next": items[-1]["id"] if len(rows) > limit else 0,
            }

    async def read(self, query) -> dict:
        cfg = self.settings()
        condition, params, limit = filters(query)
        before = number(query.get("before", 0), 10**15)
        ceiling = number(query.get("ceiling", 0), 10**15)
        if query.get("world") and query["world"] != scope(cfg.world)[:16]:
            raise Refused("服务器已切换，请重新读取日志。")
        await self.flush()
        try:
            result = await asyncio.to_thread(
                self._read,
                cfg.world,
                condition,
                params,
                limit,
                before,
                ceiling,
                str(query.get("rows_only")) == "1",
                query.get("order") == "asc",
                query.get("trace"),
                number(query.get("goal", 0), 10**12),
            )
        except (sqlite3.Error, OSError) as exc:
            raise Refused(HISTORY_ERROR) from exc
        if self.settings().world != cfg.world:
            raise Refused("服务器已切换，请重新读取日志。")
        result.update(world=scope(cfg.world)[:16], days=cfg.log_days, error=self.error, dropped=self.dropped)
        return result

    async def receipts(self, recipient: str) -> list[dict]:
        """Last engine outcomes for one bound player in their original room only."""
        if not re.fullmatch("[a-f0-9]{64}", recipient):
            raise Refused("请在原会话查询任务回执。")
        world = self.settings().world
        await self.flush()
        try:
            result = await asyncio.to_thread(
                self._read, world, " AND recipient=? AND recipient!=''", [recipient], 10, 0, 0, True, False
            )
        except (OSError, sqlite3.Error) as exc:
            raise Refused(HISTORY_ERROR) from exc
        if world != self.settings().world or self.error:
            raise Refused("暂时无法读取当前服务器的任务回执。")
        return result["items"]

    async def close(self):
        self.closed = True
        if self.writer and not self.writer.done():
            self.writer.cancel()
            await asyncio.gather(self.writer, return_exceptions=True)
        await self.flush()
