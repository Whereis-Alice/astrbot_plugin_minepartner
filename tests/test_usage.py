"""Anonymous daily usage, actual SDK shapes and offline replay. No provider or game."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from minepartner.usage import BUCKETS, Tokens, Usage, label, response_model


def envelope(kind, at=None, **fields):
    return NS(payload=NS(type=kind, **fields), created_at=at)


class CounterTests(unittest.TestCase):
    def test_reports_and_missing_fields(self):
        for data in (
            NS(input_other=50, input_cached=8, output=6),
            NS(input=58, input_other=50, input_cached=8, output=6, total=64),
            {"input_tokens": 58, "cached_input_tokens": 8, "output_tokens": 6},
            {"prompt_tokens": 58, "completion_tokens": 6, "prompt_tokens_details": {"cached_tokens": 8}},
        ):
            self.assertEqual(Tokens.read(data), Tokens(64, 58, 8, 6))
        for data in (None, {}, {"total": False}, {"input": -2}, {"total": 1.1}, {"total_tokens": "83"}):
            self.assertEqual(Tokens.read(data), Tokens())
        self.assertEqual(Tokens.read({"input": 4, "input_cached": 6}), Tokens(input=4))
        self.assertEqual(Tokens.read(NS(total=74)), Tokens(74))
        self.assertEqual(Tokens.read(NS(total=0)), Tokens(0))
        self.assertEqual(Tokens.read(NS(output=12)), Tokens(output=12))
        self.assertEqual(Tokens.read(NS(input=8, output=7, total=10)), Tokens(10))

    def test_labels(self):
        self.assertEqual(label("服务A/open-model:v1.3"), "服务A/open-model:v1.3")
        for bad in ("https://localhost", "sk-" + "a" * 17, "12345678", "a\nb", "=1+1", "a" * 200):
            self.assertFalse(label(bad))
        ctx = NS(get_provider_by_id=lambda _: NS(get_model=lambda: "model_A"))
        self.assertEqual(response_model(NS(raw_completion=NS(model="model_B")), ctx, "p"), "model_B")
        self.assertEqual(response_model(None, ctx, "p"), "model_A")
        self.assertEqual(response_model(None, NS(), "p"), "")


class UsageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "usage.sqlite3"
        self.today = date(2027, 1, 1)
        self.event = object()
        self.ledger = await self.open_ledger()

    async def open_ledger(self):
        ledger = Usage(self.path, lambda: self.today)
        await ledger.load()
        self.addAsyncCleanup(ledger.close)
        return ledger

    async def test_no_file_when_idle(self):
        for days in (1, 7, 30, 90):
            report = self.ledger.report(days)
            self.assertEqual(report["rows"], [])
            self.assertEqual(date.fromisoformat(report["start"]), self.today - timedelta(days=days - 1))
        with self.assertRaises(ValueError):
            self.ledger.report(31)
        await self.ledger.close()
        self.assertFalse(self.path.exists())

    async def test_restart_daily_sums_and_retention(self):
        first = self.ledger
        first.record("game", "a", "m", Tokens(12, 10, 2, 2))
        first.record("game", "a", "m", Tokens(0))
        first.record("game", "a", "m", Tokens(24))
        first.record("game", "a", "m", Tokens(), "failed")
        first.record("game", "a", "m", Tokens(input=8), "cancelled")
        (row,) = first.report(1)["rows"]
        self.assertEqual((row["records"], row["reported"], row["total_only"]), (5, 3, 2))
        self.assertEqual((row["input"], row["cached"], row["output"], row["total"]), (18, 2, 2, 36))
        self.assertEqual((row["failed"], row["cancelled"]), (1, 1))
        await first.close()
        reloaded = await self.open_ledger()
        self.assertEqual(reloaded.report(1)["rows"], [row])
        self.today += timedelta(days=6)
        reloaded.record("plan", "a", "m", Tokens(100))
        self.assertEqual(reloaded.overview()["total"], 100)
        self.assertEqual(reloaded.report(7)["total"], 136)
        self.assertEqual(reloaded.report(7)["records"], 6)
        self.assertEqual(len(reloaded.report(7)["rows"]), 2)
        self.today += timedelta(days=1)
        self.assertEqual(len(reloaded.report(7)["rows"]), 1)
        self.today += timedelta(days=82)
        self.assertEqual(len(reloaded.report(90)["rows"]), 2)
        self.assertEqual(len(reloaded.report(30)["rows"]), 0)
        self.today += timedelta(days=1)
        reloaded.maintain()
        await reloaded.close()
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT day, total FROM daily").fetchall(), [("2027-01-07", 100)])

    async def test_late_writes_and_overflow_buckets(self):
        for _batch in range(4):
            for _ in range(65):
                self.ledger.record("scene", "p", "a", Tokens(5))
            await asyncio.sleep(0.005)
        for i in range(BUCKETS + 25):
            self.ledger.record("plan", f"p{i}", f"m{i}", Tokens(2))
        self.ledger.record("game", "https://invalid", "sk-" + "A" * 22, Tokens(3))
        await self.ledger.close()
        copy = await self.open_ledger()
        self.assertEqual(copy.overview()["total"], 4 * 65 * 5 + (BUCKETS + 25) * 2 + 3)
        self.assertEqual(len(copy.report(1)["rows"]), BUCKETS + 2)
        self.assertNotIn(b"https://", self.path.read_bytes())
        self.assertNotIn(b"sk-", self.path.read_bytes())

    async def test_corrupt_file_preserved(self):
        self.path.write_bytes(b"invalid database")
        copy = await self.open_ledger()
        self.assertEqual(copy.overview()["error"], "read")
        copy.record("chat", "p", "m", Tokens(26))
        self.assertEqual(copy.overview()["total"], 26)
        await copy.close()
        self.assertEqual(self.path.read_bytes(), b"invalid database")

    async def test_write_retry_preserves_counts(self):
        with patch("minepartner.usage._store", side_effect=sqlite3.OperationalError()):
            self.ledger.record("build", "p", "m", Tokens(125))
            await self.ledger.writer
        self.assertEqual(self.ledger.overview()["error"], "write")
        self.ledger.record("build", "p", "m", Tokens(40))
        self.ledger.maintain(retry=True)
        await self.ledger.writer
        self.assertFalse(self.ledger.overview()["error"])
        self.assertEqual((await self.open_ledger()).overview()["total"], 165)

    async def replay(self, packets):
        async def events():
            for packet in packets:
                yield packet
            raise TimeoutError

        handle = NS(input=NS(event=self.event), events=events, session=NS(id="main"))
        ctx = NS(context=NS(_output_turn=handle, agent_session=NS(session_id="delegated")))
        response = NS(model="final", usage=NS(total=765), context_token_usage=987654)
        self.assertFalse(self.ledger.observe(self.event, ctx, response))
        ctx.context.agent_session.session_id = "main"
        self.assertFalse(self.ledger.observe(object(), ctx, response))
        self.assertTrue(self.ledger.observe(self.event, ctx, response))
        await self.ledger.close()
        return self.ledger.report(7)["rows"]

    async def test_streaming_multi_model_and_midnight(self):
        t = datetime(2026, 12, 31, 15, 59, tzinfo=UTC)
        start = envelope("request.started", request_id="r", provider_id="p", model="A")
        end = envelope("request.finished", t, request_id="r", usage=NS(total=28), status="completed")
        rows = await self.replay(
            [
                start,
                envelope("text.delta", text="never store this"),
                end,
                end,
                envelope("usage.updated", usage=NS(tokens=NS(total=28))),
                envelope("request.started", request_id="s", model="B", provider_id="q"),
                envelope(
                    "request.finished",
                    t + timedelta(minutes=1),
                    request_id="s",
                    usage=NS(total=32),
                    status="completed",
                ),
                envelope("request.started", request_id="t", model="B", provider_id="q"),
                envelope("request.finished", request_id="t", usage=None, status="cancelled"),
                envelope("turn.finished", result=NS(usage=NS(tokens=NS(total=60)))),
            ]
        )
        self.assertEqual(
            [(r["day"], r["model"], r["total"]) for r in rows],
            [("2026-12-31", "A", 28), ("2027-01-01", "B", 32)],
        )
        self.assertEqual(
            (rows[1]["turns"], rows[1]["records"], rows[1]["reported"], rows[1]["cancelled"]), (1, 2, 1, 1)
        )
        self.assertNotIn("never store this", json.dumps(rows))
        self.assertNotIn(b"never store this", self.path.read_bytes())

    async def test_summary_only_and_incomplete(self):
        (row,) = await self.replay(
            [
                envelope("turn.finished", result=NS(usage=NS(tokens=NS(total=65), complete=True))),
            ]
        )
        self.assertEqual((row["total"], row["summaries"], row["partial"], row["model"]), (65, 1, 0, ""))

    async def test_timeout_fallback(self):
        (row,) = await self.replay([])
        self.assertEqual((row["total"], row["turns"], row["partial"], row["model"]), (765, 1, 1, "final"))

    async def test_incomplete_stream_with_some_data(self):
        (row,) = await self.replay(
            [
                envelope("request.started", request_id="r", model="A"),
                envelope("request.finished", request_id="r", status="failed", usage=NS(total=44)),
                envelope("request.started", request_id="s", model="B"),
            ]
        )
        self.assertEqual((row["total"], row["partial"], row["failed"], row["model"]), (44, 1, 1, "A"))
