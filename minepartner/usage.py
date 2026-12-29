"""Daily, anonymous provider accounting. No prompt, identity or per-message log."""

from __future__ import annotations

import asyncio
import contextlib
import re
import secrets
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BEIJING = timezone(timedelta(hours=8))
DAYS = (1, 7, 30, 90)
BUCKETS = 128
ROLES = frozenset(
    "scene lines command chat game visitor autonomy plan build replan goal detour native".split()
)
FIELDS = (
    "records reported total input cached output input_reports cache_reports output_reports "
    "total_only failed cancelled turns partial summaries"
).split()
IDENT = re.compile(r"[\w .:/()+@[\]·-]{1,96}")
PRIVATE = re.compile(r"//|(?:sk-|abk_|gh[pousr]_|github_pat_|bearer +|[a-z\d_-]{52,})|^\d{5,}$", re.I)


def today() -> date:
    return datetime.now(BEIJING).date()


def label(value) -> str:
    """Only accept short model/provider identifiers. Never serialize arbitrary objects."""
    if isinstance(value, str) and IDENT.fullmatch(value) and not PRIVATE.search(value):
        return value.strip()
    return ""


def field(obj, name):
    try:
        return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
    except Exception:  # noqa: BLE001 - optional third-party usage properties.
        return None


def number(obj, *keys) -> int | None:
    for key in keys:
        n = field(obj, key)
        if type(n) is int and 0 <= n <= 10**10:
            return n
    return None


@dataclass(frozen=True, slots=True)
class Tokens:
    total: int | None = None
    input: int | None = None
    cached: int | None = None
    output: int | None = None

    @classmethod
    def read(cls, usage) -> Tokens:
        """AstrBot TokenUsage and RuntimeTokenUsage both include cache in input."""
        incoming = number(usage, "input", "input_tokens", "prompt_tokens")
        cached = number(usage, "input_cached", "cached_input_tokens")
        if cached is None:
            for key in ("prompt_tokens_details", "input_tokens_details"):
                cached = number(field(usage, key), "cached_tokens")
                if cached is not None:
                    break
        other = number(usage, "input_other")
        if incoming is None and other is not None and cached is not None:
            incoming = other + cached
        outgoing = number(usage, "output", "output_tokens", "completion_tokens")
        total = number(usage, "total", "total_tokens")
        if incoming is not None and outgoing is not None:
            if total is None:
                total = incoming + outgoing
            elif total < incoming + outgoing:
                # Retain an explicit total, but discard contradictory details.
                return cls(total)
        if total is not None and (incoming or 0) + (outgoing or 0) > total:
            return cls(total)
        if cached is not None and (incoming is None or cached > incoming):
            cached = None
        return cls(total, incoming, cached, outgoing)

    def counts(self, status: str) -> Counter:
        return Counter(
            records=1,
            reported=int(self.total is not None),
            total=self.total or 0,
            input=self.input or 0,
            cached=self.cached or 0,
            output=self.output or 0,
            input_reports=int(self.input is not None),
            cache_reports=int(self.cached is not None),
            output_reports=int(self.output is not None),
            total_only=int(self.total is not None and self.input is None and self.output is None),
            failed=int(status == "failed"),
            cancelled=int(status == "cancelled"),
        )


def response_model(response, ctx=None, provider=None, requested: str = "") -> str:
    raw = field(response, "raw_completion")
    model = (
        label(field(raw, "model"))
        or label(field(raw, "model_version"))
        or label(field(response, "model"))
        or label(requested)
    )
    if not model and ctx is not None and provider:
        # This is a local lookup in AstrBot. Never list remote models to fill the chart.
        with contextlib.suppress(Exception):
            model = label(ctx.get_provider_by_id(provider).get_model())
    return model


# Only constants become SQL column names. Identifiers and counts are bound values.
_CREATE = (
    "CREATE TABLE IF NOT EXISTS daily (day TEXT, role TEXT, provider TEXT, model TEXT, "
    + ", ".join(f"{k} INTEGER NOT NULL" for k in FIELDS)
    + ", PRIMARY KEY(day, role, provider, model)) WITHOUT ROWID"
)
_PUT = (
    "INSERT INTO daily (day, role, provider, model, "
    + ", ".join(FIELDS)
    + ") VALUES ("
    + ", ".join("?" for _ in range(4 + len(FIELDS)))
    + ") ON CONFLICT(day, role, provider, model) DO UPDATE SET "
    + ", ".join(f"{k} = {k} + excluded.{k}" for k in FIELDS)
)
_SELECT = "SELECT day, role, provider, model, " + ", ".join(FIELDS) + " FROM daily WHERE day BETWEEN ? AND ?"


def _store(path: Path, start: str, end: str, batch: dict | None = None) -> dict:
    """Load on startup, then write only deltas, including retention in the transaction."""
    with contextlib.closing(sqlite3.connect(path, timeout=1.0)) as db, db:
        db.execute(_CREATE)
        db.execute("DELETE FROM daily WHERE day < ?", (start,))
        if batch is not None:
            db.executemany(_PUT, [(*key, *(counts[k] for k in FIELDS)) for key, counts in batch.items()])
            return {}
        rows = {}
        for day, role, provider, model, *values in db.execute(_SELECT, (start, end)):
            if (
                date.fromisoformat(day).isoformat() != day
                or role not in ROLES
                or label(provider) != provider
                or label(model) != model
                or not all(type(v) is int and v >= 0 for v in values)
            ):
                raise ValueError("Invalid counters")
            rows[day, role, provider, model] = Counter(dict(zip(FIELDS, values, strict=True)))
        return rows


class Usage:
    """All mutable counters live on the event loop. SQLite I/O runs in a single worker at a time."""

    def __init__(self, path: Path, clock=today):
        self.path, self.clock = path, clock
        self.day = clock()
        self.rows: dict[tuple, Counter] = {}
        self.pending: dict[tuple, Counter] = {}
        self.observers: set[asyncio.Task] = set()
        self.writer: asyncio.Task | None = None
        self.revision = secrets.token_hex(8)
        self.error = ""
        self.closed = self.pruning = False

    @property
    def start(self):
        return (self.day - timedelta(days=max(DAYS) - 1)).isoformat()

    async def load(self):
        if self.path.exists():
            try:
                self.rows = await asyncio.to_thread(_store, self.path, self.start, self.day.isoformat())
            except (OSError, sqlite3.Error, ValueError, TypeError):
                self.error = "read"

    def maintain(self, *, retry=False):
        now = self.clock()
        if self.day != now:
            self.day = now
            self.revision = secrets.token_hex(8)
            start = self.start
            for key in list(self.rows):
                if key[0] < start:
                    self.rows.pop(key)
                    self.pending.pop(key, None)
                    self.pruning = True
        if (
            not self.closed
            and (self.pending or self.pruning)
            and (not self.writer or self.writer.done())
            and (not self.error or (retry and self.error == "write"))
        ):
            self.writer = asyncio.create_task(self._write())

    async def _write(self):
        while self.pending or self.pruning:
            batch, self.pending = self.pending, {}
            self.pruning = False
            try:
                await asyncio.to_thread(_store, self.path, self.start, self.day.isoformat(), batch)
            except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
                for key, counts in batch.items():
                    if key[0] >= self.start:
                        self.pending.setdefault(key, Counter()).update(counts)
                self.pruning = True
                self.error = "write"
                self.revision = secrets.token_hex(8)
                return
            if self.error:
                self.error = ""
                self.revision = secrets.token_hex(8)

    async def close(self):
        if self.closed:
            return
        if self.observers:
            await asyncio.gather(*list(self.observers), return_exceptions=True)
        self.maintain(retry=True)
        self.closed = True
        if self.writer:
            await self.writer

    def record(self, role, provider, model, tokens: Tokens, status="completed", *, day=None, **flags):
        if self.closed or role not in ROLES:
            return
        self.maintain()
        stamp = day or self.day.isoformat()
        if not self.start <= stamp <= self.day.isoformat():
            return
        key = (stamp, role, label(provider), label(model))
        if key not in self.rows and sum(k[0] == stamp for k in self.rows) >= BUCKETS:
            key = (stamp, role, "", "其他模型")
        counts = tokens.counts(status)
        counts.update(flags)
        self.rows.setdefault(key, Counter()).update(counts)
        self.pending.setdefault(key, Counter()).update(counts)
        self.revision = secrets.token_hex(8)
        self.maintain()

    def overview(self) -> dict:
        self.maintain()
        day = self.day.isoformat()
        counts = Counter()
        for key, row in self.rows.items():
            if key[0] == day:
                counts.update(row)
        return {
            "day": day,
            "revision": self.revision,
            "error": self.error,
            "records": counts["records"],
            "reported": counts["reported"],
            "total": counts["total"],
            "partial": counts["partial"],
        }

    def report(self, days: int) -> dict:
        if days not in DAYS:
            raise ValueError("Unsupported range")
        self.maintain()
        end = self.day.isoformat()
        start = (self.day - timedelta(days=days - 1)).isoformat()
        rows = []
        totals = Counter()
        for (day, role, provider, model), counts in sorted(self.rows.items()):
            if start <= day <= end:
                totals.update(counts)
                rows.append(
                    {
                        "day": day,
                        "role": role,
                        "provider": provider,
                        "model": model,
                        **{k: counts[k] for k in FIELDS},
                    }
                )
        return {
            "day": end,
            "revision": self.revision,
            "error": self.error,
            "start": start,
            "days": days,
            **{k: totals[k] for k in FIELDS},
            "rows": rows,
        }

    def observe(self, event, run_context, response) -> bool:
        """Queue exactly one observation after a real plugin tool call, off the reply path."""
        if self.closed:
            return False
        ctx = field(run_context, "context")
        handle = field(ctx, "_output_turn")
        if handle is not None:
            if field(field(handle, "input"), "event") is not event:
                return False
            session = field(field(ctx, "agent_session"), "session_id")
            if session and session != field(field(handle, "session"), "id"):
                return False
        reason = field(run_context, "run_end_reason")
        failed = reason == "error" or field(response, "role") == "err"
        status = "cancelled" if reason == "cancelled" else "failed" if failed else "completed"
        fallback = (response_model(response), Tokens.read(field(response, "usage")), status)
        stamp = self.clock().isoformat()
        if not callable(field(handle, "events")) or len(self.observers) >= 32:
            self._last(stamp, *fallback)
        else:
            task = asyncio.create_task(self._replay(handle, stamp, fallback))
            self.observers.add(task)
            task.add_done_callback(self.observers.discard)
        return True

    def _last(self, stamp, model, tokens, status):
        self.record("native", "", model, tokens, status, day=stamp, turns=1, partial=1)

    async def _replay(self, handle, stamp, fallback):
        # on_agent_done itself precedes turn.finished. Waiting in that hook would deadlock.
        started, finished = {}, {}
        terminal = None
        try:
            async with asyncio.timeout(6):
                async for envelope in handle.events():
                    payload = field(envelope, "payload")
                    kind = field(payload, "type")
                    if kind == "turn.finished":
                        terminal = field(payload, "result")
                        break
                    if kind not in ("request.started", "request.finished"):
                        continue  # Never sum usage.updated snapshots or streaming deltas.
                    key = field(payload, "request_id")
                    if not isinstance(key, str) or not key:
                        continue
                    if kind == "request.started":
                        started[key] = (label(field(payload, "provider_id")), label(field(payload, "model")))
                    elif key not in finished:
                        status = field(payload, "status")
                        timestamp = field(envelope, "created_at")
                        day = stamp
                        if isinstance(timestamp, datetime) and timestamp.tzinfo is not None:
                            day = timestamp.astimezone(BEIJING).date().isoformat()
                        finished[key] = (Tokens.read(field(payload, "usage")), status, day)
        except Exception:  # noqa: BLE001 - a missing or incompatible host event stream is non-fatal.
            terminal = None
        if not finished:
            usage = field(terminal, "usage")
            tokens = Tokens.read(field(usage, "tokens"))
            if tokens.total is not None:
                self.record(
                    "native",
                    "",
                    "",
                    tokens,
                    field(terminal, "status"),
                    day=stamp,
                    turns=1,
                    partial=int(not field(usage, "complete")),
                    summaries=1,
                )
            else:
                self._last(stamp, *fallback)
            return
        incomplete = terminal is None or started.keys() != finished.keys()
        last = next(reversed(finished))
        for key, (tokens, status, day) in finished.items():
            provider, model = started.get(key, ("", ""))
            self.record(
                "native",
                provider,
                model,
                tokens,
                status,
                day=day,
                turns=int(key == last),
                partial=int(key == last and incomplete),
            )
