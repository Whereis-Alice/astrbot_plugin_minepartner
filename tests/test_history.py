"""Durability, privacy and stable navigation of the admin timeline."""

import asyncio
import json
import logging
import sqlite3
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from minepartner.diagnostics import Diagnostics, tracing
from minepartner.history import History, scope
from minepartner.settings import Refused, Settings


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.cfg = Settings()
        self.log = History(self.home, lambda: self.cfg)
        self.addAsyncCleanup(self.log.close)
        self.events = Diagnostics(logging.Logger("tests", logging.CRITICAL), self.log.record)

    async def test_trace_goal_model_and_private_receipts(self):
        owner = scope("example")
        with tracing("T89abcdef", goal=73):
            self.events.record("control", "开始规划")
            self.events.record("model", "待办拆解 · 备用模型 · 1.70 秒", model="Forest-Plus", role="goal")
            self.events.record("progress", "烧炼 iron_ingot · 2/3")
            self.events.record("task", "没有新路线", level="warning", recipient=owner)
        self.events.record("success", "完成", recipient=scope("another"))
        self.events.record("error", "未知故障")
        self.events.record("receipt", "已提交")
        rows = await self.log.read({"trace": "T89abcdef", "goal": "73", "order": "asc"})
        self.assertEqual([r["kind"] for r in rows["items"]], ["control", "model", "progress", "task"])
        self.assertEqual(rows["counts"], {"total": 4, "issues": 1, "models": 1, "successes": 0})
        self.assertEqual(rows["models"], ["Forest-Plus"])
        self.assertEqual(rows["items"][1]["model"], "Forest-Plus")
        self.assertNotIn(owner, json.dumps(rows))
        self.assertNotIn("recipient", str(self.events.events))
        receipts = await self.log.receipts(owner)
        self.assertEqual([r["kind"] for r in receipts], ["task"])
        for q, expected in [
            ({"kind": "action"}, 5),
            ({"level": "issue"}, 2),
            ({"kind": "model", "role": "goal"}, 1),
            ({"q": "IRON_INGOT"}, 1),
            ({"model": "Forest-Plus"}, 1),
            ({"kind": "receipt"}, 1),
            ({"q": "T89abcdef"}, 4),
            ({"kind": "system"}, 0),
            ({"q": "%"}, 0),
            ({"q": "' OR 1=1"}, 0),
            ({"level": "error"}, 1),
        ]:
            self.assertEqual((await self.log.read(q))["counts"]["total"], expected, q)
        with self.assertRaises(Refused):
            await self.log.receipts("")

    async def test_timeline_belongs_to_request_across_pages_and_respects_snapshot(self):
        owner = scope("owner")
        with tracing("Tplan", goal=30):
            self.events.record("control", "已加入待办 · 制作铁镐")
            self.events.record("game", "建筑保护 · 跳过 stone · 上方有建筑承重")
            self.events.record("success", "已完成", recipient=owner)
            self.events.record("receipt", "QQ 适配器未接收，稍后补发一次")
            self.events.record("receipt", "任务回报已补交 QQ 适配器")
        with tracing("Tplan", goal=31):
            self.events.record("task", "交付中")
        data = await self.log.read({"trace": "Tplan", "limit": 1, "order": "asc"})
        self.assertEqual(len(data["items"]), 1)
        a, b = data["timeline"]
        self.assertEqual((a["goal"], a["retries"], b["goal"]), (30, 1, 31))
        self.assertEqual(a["action"]["kind"], "success")
        self.assertIn("建筑保护", a["decision"]["text"])
        self.assertIn("补交", a["receipt"]["text"])
        self.assertNotIn(owner, json.dumps(data))
        with tracing("Tplan", goal=31):
            self.events.record("task", "未确认拾取", level="warning")
        older = await self.log.read({"trace": "Tplan", "ceiling": data["ceiling"], "before": data["next"]})
        self.assertEqual(data["timeline"], older["timeline"])
        one = await self.log.read({"goal": 31})
        self.assertEqual(one["timeline"][0]["action"]["level"], "warning")
        self.assertNotIn("timeline", await self.log.read({"trace": "Tplan", "rows_only": 1}))

    async def test_redaction_and_storage(self):
        private = [
            "abk_" + "W" * 30,
            "sk-" + "f" * 24,
            "https://server.test/hidden",
            "12345678",
            "bot:FriendMessage:mark",
            "private-pass",
            "github_pat_" + "s" * 30,
        ]
        self.events.record("warning", " · ".join(private[:5]) + " password=" + " ".join(private[5:]))
        self.events.record("model", "正常", model=private[-1], role="goal")
        rows = await self.log.read({})
        self.assertIn("已隐去", str(rows))
        for token in private:
            self.assertNotIn(token, str(rows))
            self.assertNotIn(token.encode(), self.log.path.read_bytes())
        self.assertNotIn(self.cfg.world.encode(), self.log.path.read_bytes())
        self.assertEqual(rows["models"], [])

    async def test_server_isolation_switch_reopen_and_empty(self):
        first = self.cfg
        a = (await self.log.read({}))["world"]
        self.events.record("task", "Server A")
        self.cfg = replace(self.cfg, host="other.test")
        self.events.record("task", "Server B")
        self.assertEqual([r["text"] for r in (await self.log.read({}))["items"]], ["Server B"])
        with self.assertRaisesRegex(Refused, "切换"):
            await self.log.read({"world": a})
        await self.log.close()
        self.cfg = first
        other = History(self.home, lambda: self.cfg)
        self.addAsyncCleanup(other.close)
        self.assertEqual([r["text"] for r in (await other.read({"world": a}))["items"]], ["Server A"])

    async def test_retention_and_local_date_bounds(self):
        now = int(time.time())
        for offset in (32, 6, 2, 0):
            self.log.record(
                {
                    "time": now - offset * 86400,
                    "text": "day " + str(offset),
                    "kind": "game",
                    "trace": "",
                    "level": "info",
                }
            )
        self.assertEqual((await self.log.read({}))["counts"]["total"], 3)
        self.assertEqual(
            (await self.log.read({"since": now - 2 * 86400, "until": now}))["items"][0]["text"], "day 2"
        )
        self.cfg = replace(self.cfg, log_days=4)
        self.assertEqual((await self.log.read({}))["counts"]["total"], 2)
        self.cfg = replace(self.cfg, log_days=10**40)
        self.assertEqual((await self.log.read({}))["counts"]["total"], 2)

    async def test_two_way_page_boundaries_with_interleaved_writes(self):
        for i in range(113):
            self.events.record("task", "位置 " + str(i))
        for order in ("desc", "asc"):
            args = {"limit": "11", "order": order}
            ids = []
            first = await self.log.read(args)
            data = first
            while True:
                ids.extend(r["id"] for r in data["items"])
                if not data["next"]:
                    break
                self.events.record("success", "新消息")
                data = await self.log.read(
                    {**args, "ceiling": first["ceiling"], "before": data["next"], "rows_only": "1"}
                )
                self.assertNotIn("counts", data)
            self.assertEqual(ids, sorted(range(1, first["ceiling"] + 1), reverse=order == "desc"))

    async def test_concurrent_query_batches_and_close(self):
        async def one(i):
            self.events.record("progress", f"进度 {i}")
            await asyncio.sleep(0)
            return await self.log.read({"limit": 3})

        await asyncio.gather(*(one(i) for i in range(22)))
        await self.log.close()
        with sqlite3.connect(self.log.path) as db:
            self.assertEqual(
                db.execute("select count(distinct text),count(*) from events").fetchone(), (22, 22)
            )
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        db.close()

    async def test_fail_then_retry_writes_once(self):
        self.events.record("progress", "一")
        with patch.object(self.log, "_save", side_effect=OSError("simulated")):
            await self.log.flush()
            self.assertTrue(self.log.error)
            self.assertEqual(len(self.log.pending), 1)
        self.events.record("progress", "二")
        saved = await self.log.read({})
        self.assertFalse(saved["error"])
        self.assertEqual([r["text"] for r in saved["items"]], ["二", "一"])

    async def test_background_recovers_without_new_activity(self):
        save = self.log._save
        calls = []

        def unreliable(*args):
            calls.append(True)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            save(*args)

        with patch.object(self.log, "_save", side_effect=unreliable):
            self.events.record("task", "等待写入")
            await asyncio.wait_for(self.log.writer, timeout=6)
        self.assertEqual(len(calls), 2)
        self.assertFalse(self.log.pending)
        self.assertFalse(self.log.error)
        self.assertEqual((await self.log.read({}))["counts"]["total"], 1)

    async def test_invalid_filters(self):
        for k, v in [
            ("kind", "bad"),
            ("level", "admin"),
            ("limit", "0"),
            ("limit", "501"),
            ("before", "-1"),
            ("trace", "test"),
            ("role", "billing"),
            ("since", "1e2"),
            ("goal", "?"),
            ("ceiling", "1.5"),
        ]:
            with self.assertRaises(Refused, msg=k):
                await self.log.read({k: v})
        with self.assertRaises(Refused):
            await self.log.read({"since": 12, "until": 12})
