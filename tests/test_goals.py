"""Deterministic, per-owner scheduling and planner fallbacks with no external services."""

import asyncio
import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_core import GROUP, OTHER, PRIVATE, Context, FakeConfig, StubEngine, bind

from minepartner.dashboard import PANEL, Dashboard
from minepartner.engine import Engine
from minepartner.goals import Goals, parse_queue, unmet
from minepartner.service import Service
from minepartner.settings import Refused, Settings


class GoalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.ctx = Context()
        self.cfg = Settings(
            chat_provider="main",
            plan_provider="planner",
            build_provider="builder",
            goal_provider="strategy",
            replan_provider="repair",
            visitor_provider="visitor",
            scene_provider="scene",
            autonomy_provider="routine",
            autonomy_mode="survival",
            allow_storage=True,
            allow_commands=True,
        )
        self.send = AsyncMock(return_value=True)
        self.s = Service(self.ctx, self.cfg, self.home, self.send, StubEngine)
        self.addAsyncCleanup(self.s.shutdown)
        bind(self.s.rooms)
        bind(self.s.rooms, PRIVATE)
        self.eng = self.s.engine
        self.eng.state["inventory"] = {}
        self.board = self.s.goals
        self.panel = Dashboard(self.s, FakeConfig())

    async def command(self, text, peer=GROUP):
        return await self.s.handle(peer, text)

    async def control(self, kind, **args):
        return await self.panel.control(
            dict(
                op="goals",
                revision=self.panel.revision,
                goals_revision=self.board.revision,
                kind=kind,
                **args,
            )
        )

    async def finish(self, ok=True, detail="", cancelled=False):
        job = self.s.job
        if not detail:
            step = job.actions[-1]
            if step["op"] == "obtain":
                detail = f"已备齐 {step['item']} ×{step['count']}，目标 {step['count']}"
            else:
                detail = "已完成"
        data = {
            "id": job.id,
            "index": len(job.actions) - 1,
            "ok": ok,
            "detail": detail,
            "cancelled": cancelled,
        }
        for _ in range(2):
            await self.s.on_engine("result", data)
        await asyncio.gather(*tuple(self.s.tasks))

    async def test_queue_does_not_preempt_and_preserves_goals(self):
        await self.command("wait 12")
        first = self.s.job.id
        result = await self.command("待办 备齐一把石镐，然后备齐16根火把")
        self.assertIn("#2", result)
        await self.board.tick()
        self.assertEqual(self.s.job.id, first)
        await self.finish()
        await self.board.tick()
        self.assertEqual(self.s.job.actions, [{"op": "obtain", "item": "stone_pickaxe", "count": 1}])
        await self.command("优先待办 去找铁矿")
        self.assertEqual([r["id"] for r in self.board.rows], [1, 3, 2])
        await self.finish()
        await self.board.tick()
        self.assertEqual(self.s.job.actions, [{"op": "seek", "item": "iron_ore"}])
        await self.finish()
        await self.board.tick()
        self.assertEqual(self.s.job.actions[-1]["count"], 16)
        self.s.record_progress(
            {"id": self.s.job.id, "progress": {"done": 4, "total": 16, "note": "备齐 torch"}}
        )
        self.s.record_progress(
            {"id": self.s.job.id, "progress": {"done": 4, "total": 16, "note": "备齐 torch"}}
        )
        await self.finish()
        self.assertEqual([r["id"] for r in self.board.view()["recent"]], [2, 3, 1])
        self.assertEqual(self.send.await_count, 4)
        self.ctx.llm_generate.assert_not_awaited()
        events = await self.s.history.read({"goal": 2, "order": "asc"})
        kinds = [r["kind"] for r in events["items"]]
        self.assertEqual(kinds, ["control", "task", "task", "progress", "success", "receipt"])
        self.assertEqual(len({r["trace"] for r in events["items"]}), 1)

    async def test_pause_one_owner_keeps_other_person_ready(self):
        await self.command("待办 备齐一把石镐，然后备齐16根火把")
        await self.command("暂停待办")
        await self.command("忙完再找工作台", PRIVATE)
        await self.board.tick()
        self.assertEqual(self.s.job.peer, PRIVATE)
        self.assertNotIn("石镐", self.board.summary(PRIVATE))
        self.assertNotIn("工作台", self.board.summary(GROUP))
        self.assertEqual(self.board.rows[0]["status"], "active")
        with self.assertRaises(Refused):
            await self.command("取消待办 3")
        await self.finish()
        await self.command("继续待办 #1")
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 1)
        await self.finish()
        self.assertIsNone(self.board.ready())
        await self.command("继续待办")
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 2)

    async def test_retry_backoff_skips_only_its_owner_without_inviting_autonomy(self):
        await self.command("待办 备齐一把石镐，然后备齐16根火把")
        await self.board.tick()
        await self.finish(False, "遇到危险，已中断任务并避险", True)
        await self.board.tick()
        self.assertIsNone(self.s.job)
        self.assertIsNone(self.s.auto_goal())
        await self.command("忙完再找工作台", PRIVATE)
        await self.board.tick()
        self.assertIsNotNone(self.s.job)
        self.assertEqual(self.s.job.goal_id, 3)
        await self.finish()
        await self.board.tick()
        self.assertIsNone(self.s.job)
        self.board.rows[0]["retry_at"] = 0
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 1)

    async def test_current_controller_can_work_while_another_owner_waits_for_lease(self):
        await self.control("append", action="备齐一把石镐")
        await self.command("忙完再找工作台")
        self.s.owner, self.s.lease = GROUP, time.monotonic() + 12
        await self.board.tick()
        self.assertIsNotNone(self.s.job)
        self.assertEqual(self.s.job.goal_id, 2)
        await self.finish()
        self.assertIn("交接", self.board.view()["items"][0]["reason"])
        await self.board.tick()
        self.assertIsNone(self.s.job)
        self.s.lease = 0
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 1)

    async def test_automatic_dispatch_does_not_keep_renewing_a_manual_lease(self):
        await self.command("待办 备齐一把石镐")
        await self.control("append", action="备齐16根火把")
        await self.command("待办 去找工作台")
        await self.board.tick()
        await self.finish()
        self.assertEqual(self.board.view()["next_id"], 2)
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 2)
        await self.finish()
        self.assertEqual(self.board.view()["next_id"], 3)
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 3)

    async def test_panel_and_qq_explain_why_a_later_goal_cannot_run(self):
        await self.command("待办 备齐一把石镐，然后备齐16根火把")
        await self.board.tick()
        await self.finish(False, "遇到危险，已中断任务并避险", True)
        await self.command("忙完再找工作台", PRIVATE)
        self.assertEqual(self.board.view()["next_id"], 3)
        self.assertIsNone(self.board.view(GROUP)["next_id"])
        self.assertIn("秒后", self.board.summary(GROUP))
        self.assertIn("等待 #1", self.board.summary(GROUP))
        self.assertNotIn("等待 #1", self.board.summary(PRIVATE))
        await self.board.tick()
        await self.command("暂停待办", PRIVATE)
        self.assertTrue(self.board.view()["items"][0]["pause_after"])
        self.assertIn("完成后暂停", self.board.summary(PRIVATE))
        await self.command("继续待办", PRIVATE)
        self.assertFalse(self.board.view()["items"][0].get("pause_after"))

    async def test_qq_queue_commands_keep_personal_details_out_of_minecraft(self):
        self.s.quiet_say = AsyncMock()
        for i, body in enumerate(("待办 备齐一把石镐", "tasks", "现在做到哪了？", "暂停待办", "继续待办")):
            consumed, reply, mirror = await self.s.qq(GROUP, "/mp " + body, str(i))
            self.assertTrue(consumed and reply)
            self.assertFalse(mirror)
        self.s.quiet_say.assert_not_awaited()
        self.assertFalse(self.s.journal.recent(GROUP.room, 10, 30))

    async def test_fresh_planks_counts_only_wood_supported_by_the_engine(self):
        self.eng.state["inventory"] = {
            "oak_planks": 2,
            "pale_oak_planks": 4,
            "warped_planks": 12,
            "crimson_planks": 16,
            "bamboo_planks": 21,
        }
        await self.command("待办 做8块木板")
        await self.board.tick()
        self.assertEqual(self.s.job.actions[-1], {"op": "obtain", "item": "planks", "count": 14})

    def wire_engine(self):
        state = self.eng.state
        engine = self.eng = self.s.engine = Engine(self.cfg, self.home, self.s.on_engine)
        engine.state = {**state, "online": True}
        engine.active = engine.desired = True
        engine.on_reset = self.s.reset
        engine.on_task_event = self.s.task_event
        engine.submit_action = AsyncMock(return_value=True)
        engine.spawn(engine.events())
        return engine

    async def test_received_result_survives_immediate_death_and_duplicate_frames(self):
        engine = self.wire_engine()
        await self.command("待办 备齐16根火把，然后去找铁矿")
        await self.board.tick()
        job = self.s.job
        frame = {
            "event": "result",
            "data": {
                "id": job.id,
                "ok": True,
                "detail": "已备齐 torch ×16，目标 16",
                "proof": {"op": "obtain", "item": "torch", "held": 16, "target": 16},
            },
        }
        engine.handle(frame)
        engine.handle(frame)
        engine.handle({"event": "state", "data": {"online": False}})
        engine.handle({"event": "end", "data": {"reason": "连接断开"}})
        engine.session += 1
        await asyncio.sleep(0)
        await asyncio.gather(*tuple(self.s.tasks))
        self.assertEqual([r["id"] for r in self.board.view()["recent"]], [1])
        self.assertEqual([(r["id"], r["status"]) for r in self.board.rows], [(2, "paused")])
        self.assertEqual((await self.s.receipts(GROUP)).count("已完成"), 1)
        self.send.assert_awaited_once()
        self.assertIn("待办 #1", self.send.await_args.args[1])
        self.assertNotIn("待办 #1", await self.s.receipts(PRIVATE))

    async def test_early_result_survives_lost_rpc_ack_without_replaying_a_delivery(self):
        engine = self.wire_engine()

        async def instant(ticket, **kw):
            engine.handle(
                {
                    "event": "result",
                    "data": {
                        "id": kw["id"],
                        "ok": True,
                        "detail": "已向 Alex 抛出 iron_pickaxe ×1，看到 Alex 拾取了对应物品 ×1",
                    },
                }
            )
            engine.handle({"event": "end", "data": {"reason": "连接断开"}})
            raise Refused("游戏连接已断开")

        engine.submit_action.side_effect = instant
        await self.command("待办 给我一把铁镐")
        with self.assertRaises(Refused):
            await self.board.tick()
        await asyncio.sleep(0)
        await asyncio.gather(*tuple(self.s.tasks))
        self.assertEqual([r["id"] for r in self.board.view()["recent"]], [1])
        self.send.assert_awaited_once()
        self.assertEqual((await self.s.receipts(GROUP)).count("已完成"), 1)
        engine.submit_action.assert_awaited_once()

    async def test_result_precedes_an_ack_timeout_on_a_live_connection(self):
        engine = self.wire_engine()

        async def instant(ticket, **kw):
            engine.handle(
                {
                    "event": "result",
                    "data": {
                        "id": kw["id"],
                        "ok": True,
                        "detail": "已备齐 torch ×8，目标 8",
                    },
                }
            )
            raise Refused("等待接单超时")

        engine.submit_action.side_effect = instant
        await self.command("待办 备齐8根火把")
        await self.board.tick()
        await asyncio.gather(*tuple(self.s.tasks))
        self.assertFalse(self.board.rows)
        self.assertEqual(len(self.board.view()["recent"]), 1)
        self.send.assert_awaited_once()
        self.assertIsNone(self.s.job)
        self.assertIsNone(self.s.submitting)
        self.assertEqual((await self.s.receipts(GROUP)).count("已完成"), 1)

    async def test_queued_receipt_checks_binding_after_respawn_and_before_delivery(self):
        engine = self.wire_engine()
        await self.command("wait 1")
        engine.handle({"event": "result", "data": {"id": self.s.job.id, "ok": True, "detail": "等待结束"}})
        engine.handle({"event": "state", "data": {**engine.state, "dimension": "the_end"}})
        await self.s.unlink(GROUP.room, GROUP.uid)
        bind(self.s.rooms)
        await asyncio.gather(*tuple(self.s.tasks), return_exceptions=True)
        self.send.assert_not_awaited()

    async def test_disconnect_without_result_leaves_one_uncertain_receipt_and_review(self):
        engine = self.wire_engine()
        await self.command("待办 给我一把铁镐")
        await self.board.tick()
        engine.handle({"event": "end", "data": {"reason": "连接断开"}})
        await asyncio.sleep(0)
        self.assertEqual(self.board.rows[0]["status"], "review")
        reply = await self.s.receipts(GROUP)
        self.assertIn("未确认", reply)
        self.assertNotIn("已完成", reply)
        self.assertEqual(len(reply.splitlines()), 1)
        self.assertFalse(self.board.view()["recent"])

    async def test_manual_priorities_pause_append_reorder_clear(self):
        await self.control("append", action="备齐一把石镐 -> 备齐16根火把 -> 去找铁矿")
        await self.control("down", id=2)
        await self.control("top", id=2)
        self.assertEqual([r["id"] for r in self.board.rows], [2, 1, 3])
        old = self.board.revision
        await self.board.tick()
        await self.control("pause")
        await self.control("append", action="去找工作台")
        self.assertEqual(self.board.rows[-1]["status"], "paused")
        with self.assertRaises(Refused):
            await self.board.control(PANEL, {"kind": "clear", "revision": old})
        await self.control("clear")
        self.assertEqual(len(self.board.rows), 1)
        self.assertEqual(self.board.rows[0]["status"], "active")
        await self.finish()
        self.assertEqual(len(self.board.view()["recent"]), 1)

    async def test_stop_does_not_auto_resume_and_allows_explicit_restart(self):
        await self.command("待办 备齐一把石镐 -> 去找工作台")
        await self.board.tick()
        await self.s.stop()
        self.assertFalse(self.board.ready())
        self.assertIsNone(self.s.auto_goal())
        self.eng.state["suspended"] = True
        await self.board.tick()
        self.assertIsNone(self.s.job)
        await self.command("继续待办")
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 1)
        await self.command("取消待办 1")
        self.assertIsNone(self.s.job)
        self.assertEqual(self.board.rows[0]["status"], "paused")

    async def test_revocation_during_wait_and_rebind(self):
        await self.command("待办 做一把铁镐给我")
        await self.s.unlink(GROUP.room, GROUP.uid)
        await self.board.tick()
        self.assertFalse(self.s.job)
        self.assertEqual(self.board.rows[0]["status"], "paused")
        bind(self.s.rooms)
        with self.assertRaisesRegex(Refused, "原玩家"):
            await self.control("resume")
        with self.assertRaises(Refused):
            await self.command("继续待办", OTHER)
        await self.command("继续待办")
        await self.board.tick()
        self.assertEqual(self.s.job.goal_id, 1)

    async def test_world_and_dimension_pause_then_restart(self):
        await self.command("待办 备齐一把石镐 -> 去找铁矿")
        await self.board.tick()
        await self.finish()
        await self.board.flush()
        self.s.reset(self.eng.state)
        self.s.cfg = replace(self.cfg, host="different.example")
        self.assertFalse(self.board.rows)
        await self.control("append", action="备齐一把铁镐")
        self.assertEqual(len(self.board.rows), 1)
        self.s.cfg = self.cfg
        reopened = Goals(self.s, self.home)
        await reopened.load()
        self.assertFalse(reopened.corrupt)
        self.assertEqual(reopened.rows[0]["status"], "paused")
        self.assertEqual(reopened.view(GROUP)["recent"][0]["id"], 1)
        self.assertFalse(reopened.view(GROUP)["items"][0]["authorized"])
        self.eng.state["dimension"] = "nether"
        with self.assertRaisesRegex(Refused, "维度"):
            await reopened.control(GROUP, {"kind": "resume"})
        self.eng.state["dimension"] = "overworld"
        await reopened.control(GROUP, {"kind": "resume"})
        self.assertEqual(reopened.ready()["id"], 2)
        content = reopened.path.read_text("utf8")
        for word in [GROUP.umo, GROUP.uid, GROUP.name, "different.example", "Alex"]:
            self.assertNotIn(word, content)

    async def test_malformed_disk_never_executes_or_overwrites(self):
        await self.command("待办 备齐一把石镐")
        for bad in (
            {"step": {"op": "command", "text": "time set day"}},
            {"step": {"op": "build", "name": "camp", "pos": [1, 64, 2]}},
            {"attempt": -1},
            {"trace": "bad"},
            {"id": True},
            {"owner": None},
            {"status": "done"},
            {"step": {"op": "give", "item": "bread", "count": 1, "player": "Alex"}},
            {"step": {"op": "obtain", "item": "torch", "count": True}},
        ):
            d = json.loads(json.dumps({"serial": 1, "boards": self.board.boards}))
            next(iter(d["boards"].values()))["rows"][0].update(bad)
            path = self.board.path
            path.write_text(json.dumps(d), "utf8")
            reopened = Goals(self.s, self.home)
            await reopened.load()
            self.assertTrue(reopened.corrupt, bad)
            with self.assertRaises(Refused):
                await reopened.control(GROUP, parse_queue("待办 备齐一把铁镐"))
            await reopened.tick()
            self.assertIsNone(self.s.job)
            self.assertEqual(json.loads(path.read_text("utf8")), d)

    async def test_early_result_counts_once_and_partial_inventory_is_blocked(self):
        async def submit(ticket, **kw):
            data = {"id": kw["id"], "ok": True, "detail": "已备齐 torch ×1，目标 16"}
            await self.s.on_engine("result", data)
            await self.s.on_engine("result", data)

        self.eng.submit_action = AsyncMock(side_effect=submit)
        await self.command("待办 备齐16根火把")
        await self.board.tick()
        await asyncio.gather(*tuple(self.s.tasks))
        self.assertEqual(self.board.rows[0]["status"], "blocked")
        self.assertIn("未确认目标数量", self.board.rows[0]["reason"])
        self.assertEqual(self.send.await_count, 1)
        self.assertEqual(len(self.board.view()["recent"]), 0)
        self.assertIsNone(self.s.job)
        events = (await self.s.history.read({"goal": 1, "kind": "task", "order": "asc"}))["items"]
        self.assertIn("引擎已接单", events[1]["text"])
        self.assertIn("执行失败", events[2]["text"])

    async def test_auto_recovery_preserves_the_first_fresh_target(self):
        self.eng.state["inventory"] = {"torch": 7}
        await self.command("你忙完再做16根火把")
        await self.board.tick()
        self.assertEqual(self.s.job.actions[-1]["count"], 23)
        await self.finish(False, "正在防御，原任务已中断", True)
        self.eng.state["inventory"]["torch"] = 11
        await self.board.tick()
        self.assertIsNone(self.s.job)
        self.board.rows[0]["retry_at"] = 0
        await self.board.tick()
        self.assertEqual(self.s.job.actions[-1]["count"], 23)
        await self.finish()
        self.ctx.llm_generate.assert_not_awaited()

    async def test_handover_only_complete_on_matching_pickup(self):
        await self.command("待办 做一把铁镐给我")
        await self.board.tick()
        await self.finish()
        await self.board.tick()
        self.assertEqual(self.s.job.actions[-1]["player"], "Alex")
        await self.finish(True, "已向 Alex 抛出 iron_pickaxe ×1，有其他拾取者，未确认交给目标")
        self.assertEqual(self.board.rows[0]["status"], "review")
        with self.assertRaisesRegex(Refused, "待核对"):
            await self.command("继续待办")
        await self.command("跳过这项")
        await self.command("待办 给我一把铁镐")
        await self.board.tick()
        await self.finish(True, "已向 Alex 抛出 iron_pickaxe ×1，看到 Alex 拾取了对应物品 ×1")
        self.assertFalse(self.board.rows)

    async def test_crash_during_single_action_is_reviewed_not_replayed(self):
        await self.command("待办 做门安好")
        await self.board.tick()
        board = Goals(self.s, self.home)
        await board.load()
        self.assertFalse(board.corrupt)
        self.assertEqual(board.rows[0]["status"], "review")
        self.assertIsNone(board.ready())
        with self.assertRaises(Refused):
            await board.control(GROUP, {"kind": "resume"})

    async def test_failed_send_still_has_persistent_private_receipts(self):
        self.send.return_value = False
        await self.command("待办 备齐一把石镐")
        await self.board.tick()
        await self.finish()
        self.s.journal.drop(GROUP.room)
        one = await self.command("回执")
        self.assertIn("待办 #1", one)
        self.assertIn("stone_pickaxe", one)
        self.assertNotIn("stone_pickaxe", await self.command("回执", PRIVATE))
        self.assertTrue(any("发送未确认" in r["text"] for r in self.s.notes))

    async def test_complex_goal_uses_planner_and_never_hands_over_authority(self):
        self.ctx.respond(
            '{"actions":[{"op":"obtain","item":"stone_pickaxe","count":1},{"op":"obtain","item":"torch","count":12}]}'
        )
        await self.command("待办 准备一套下矿的装备")
        cfg = self.ctx.llm_generate.await_args.kwargs
        self.assertEqual(cfg["chat_provider_id"], "strategy")
        self.assertNotIn(self.ctx.prompt, cfg["system_prompt"])
        self.assertNotIn("max_tokens", cfg)
        self.assertEqual(len(self.board.rows), 2)
        for op in ["command", "give", "dig", "build", "stop", "autonomy", "door"]:
            self.ctx.respond(json.dumps({"actions": [{"op": op}]}))
            with self.assertRaises(Refused):
                await self.command("待办 准备一套下矿的装备")
            self.assertEqual(len(self.board.rows), 2)
        self.s.cfg = replace(self.cfg, goal_assist=False)
        self.ctx.llm_generate.reset_mock()
        with self.assertRaisesRegex(Refused, "拆解"):
            await self.command("待办 准备一套下矿的装备")
        await self.command("待办 去找工作台")
        self.ctx.llm_generate.assert_not_awaited()

    async def test_detour_rechecks_one_observation_and_never_replays_on_failure(self):
        await self.command("待办 去找工作台")
        await self.board.tick()
        await self.finish(False, "寻路超时")
        self.eng.rpc = AsyncMock(return_value={"explore": [[2, 64, 4]]})
        self.ctx.respond('{"actions":[{"op":"go","pos":[2,64,4]}]}')
        await self.board.tick()
        self.assertEqual(self.ctx.llm_generate.await_args.kwargs["chat_provider_id"], "repair")
        self.assertEqual(
            self.s.job.actions, [{"op": "go", "pos": [2, 64, 4]}, {"op": "seek", "item": "crafting_table"}]
        )
        await self.finish(False, "寻路超时")
        await self.board.tick()
        self.assertEqual(self.board.rows[0]["status"], "blocked")
        self.assertEqual(self.ctx.llm_generate.await_count, 1)

    async def test_detour_cannot_move_to_unseen_or_changed_point(self):
        await self.command("待办 去找工作台")
        await self.board.tick()
        await self.finish(False, "没有可用的安全路线")
        self.ctx.respond('{"actions":[{"op":"go","pos":[2,64,4]}]}')
        self.eng.rpc = AsyncMock(side_effect=[{"explore": [[2, 64, 4]]}, {"explore": []}])
        with self.assertRaisesRegex(Refused, "现场变化"):
            await self.board.tick()
        self.assertIsNone(self.s.job)
        self.assertEqual(self.board.rows[0]["status"], "blocked")

    async def test_queue_supersedes_pending_autonomy(self):
        async def model(**kw):
            await self.command("待办 备齐一把石镐")
            return SimpleNamespace(
                role="assistant", completion_text='{"actions":[{"op":"seek","item":"iron_ore"}]}'
            )

        self.ctx.llm_generate.side_effect = model
        with self.assertRaises(Refused):
            await self.s.autonomy_once()
        self.assertFalse(self.s.job)
        await self.board.tick()
        self.assertEqual(self.s.job.actions[-1]["item"], "stone_pickaxe")

    async def test_old_goal_model_and_recovery_must_yield_to_stop(self):
        async def model(**kw):
            await self.s.stop()
            return SimpleNamespace(
                role="assistant", completion_text='{"actions":[{"op":"obtain","item":"torch","count":8}]}'
            )

        self.ctx.llm_generate.side_effect = model
        with self.assertRaises(Refused):
            await self.command("待办 准备一套下矿的装备")
        self.assertFalse(self.board.rows)
        self.assertIsNone(self.s.job)

    async def test_local_progress_then_idle_deduplication(self):
        self.eng.rpc = AsyncMock(
            return_value={
                "equipment": {},
                "nextTool": {"item": "wooden_pickaxe"},
                "resources": [["birch_log", 2]],
            }
        )
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, [{"op": "obtain", "item": "wooden_pickaxe", "count": 1}])
        self.assertEqual(self.s.local_routines, 1)
        self.assertTrue(self.s.job.autonomous)
        self.ctx.llm_generate.assert_not_awaited()
        await self.finish(False, "没有更多可达的目标")
        self.ctx.respond('{"actions":[]}')
        for _ in range(3):
            self.s.last_autonomy = 0
            await self.s.autonomy_once()
        self.assertEqual(self.ctx.llm_generate.await_count, 1)
        self.assertEqual(self.s.idle_skips, 2)
        self.eng.state["hp"] = 17
        self.s.last_autonomy = 0
        await self.s.autonomy_once()
        self.assertEqual(self.ctx.llm_generate.await_count, 2)
        self.assertEqual(self.ctx.llm_generate.await_args.kwargs["chat_provider_id"], "routine")

    async def test_roles_cooldown_and_unavailable_default(self):
        brain = self.s.brain
        brain.cfg = replace(self.cfg, routine_fallback_provider="quick", fallback_provider="spare")
        calls = []

        async def request(**kw):
            calls.append(kw["chat_provider_id"])
            if calls[-1] == "visitor":
                raise TimeoutError
            return SimpleNamespace(role="assistant", completion_text="没问题")

        self.ctx.llm_generate.side_effect = request
        for _ in range(3):
            await brain.think(GROUP, {}, "你好", "visitor")
        self.assertEqual(calls, ["visitor", "quick", "visitor", "quick", "quick"])
        brain.cfg = replace(brain.cfg, chat_provider="")
        self.ctx.get_current_chat_provider_id.side_effect = RuntimeError
        await brain.think(GROUP, {}, "你好", "chat")
        self.assertEqual(calls[-1], "spare")
        brain.cfg = replace(brain.cfg, max_calls_hour=len(calls))
        with self.assertRaisesRegex(Refused, "额度"):
            await brain.think(GROUP, {}, "你好", "chat")
        self.assertEqual(brain.usage()["hour"], len(calls))
        self.assertEqual((await self.s.history.read({"role": "visitor"}))["counts"]["models"], 5)

    async def test_routine_backup_duplicate_uses_distinct_general_provider(self):
        self.s.brain.cfg = replace(self.cfg, routine_fallback_provider="visitor", fallback_provider="backup")
        self.ctx.llm_generate.side_effect = [
            TimeoutError,
            SimpleNamespace(role="assistant", completion_text="你好"),
        ]
        await self.s.brain.think(GROUP, {}, "嗨", "visitor")
        self.assertEqual(
            [c.kwargs["chat_provider_id"] for c in self.ctx.llm_generate.await_args_list],
            ["visitor", "backup"],
        )

    async def test_offline_goals_and_denied_actions(self):
        self.eng.active = False
        await self.control("append", action="备齐16根火把")
        self.assertEqual(self.board.rows[0]["status"], "paused")
        for line in [
            "待办 把你前面这个门拆了",
            "待办 dig 1 64 2",
            "待办 build cabin 1 64 2",
            "待办 give torch 1 Steve",
            "待办 command time set day",
        ]:
            with self.assertRaises(Refused, msg=line):
                await self.command(line)
        self.assertEqual(len(self.board.rows), 1)
        self.eng.active = True
        await self.control("resume")
        await self.board.tick()
        self.assertEqual(self.s.job.peer, PANEL)

    async def test_concurrent_enqueue_and_tick(self):
        await self.command("把做一把石镐加入待办")
        await asyncio.gather(self.board.tick(), self.board.tick(), self.command("待办 去找工作台"))
        self.assertEqual(sum(k == "action" for k, _ in self.eng.sent), 1)
        self.assertEqual(self.s.job.goal_id, 1)
        self.assertEqual(len(self.board.rows), 2)

    async def test_io_failure_prevents_dispatch(self):
        with patch.object(self.board, "_write", side_effect=OSError):
            with self.assertRaisesRegex(Refused, "未能保存"):
                await self.command("待办 备齐一把石镐")
            with self.assertRaisesRegex(Refused, "未能保存"):
                await self.board.tick()
        self.assertIsNone(self.s.job)
        await self.board.tick()
        self.assertEqual(self.board.rows, [])
        self.assertIsNone(self.s.job)
        board = Goals(self.s, self.home)
        await board.load()
        self.assertEqual(board.rows, [])

    async def test_failed_resume_and_late_write_do_not_launch_unconfirmed_work(self):
        await self.command("待办 去找工作台")
        await self.command("暂停待办")
        with patch.object(self.board, "_write", side_effect=OSError):
            with self.assertRaises(Refused):
                await self.command("继续待办")
        await self.board.tick()
        self.assertEqual(self.board.rows[0]["status"], "paused")
        self.assertIsNone(self.s.job)
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed():
            entered.set()
            await release.wait()
            raise Refused("模拟写盘失败")

        with patch.object(self.board, "flush", side_effect=delayed):
            command = asyncio.create_task(self.command("插队 去找铁矿"))
            await entered.wait()
            await self.board.tick()
            self.assertIsNone(self.s.job)
            release.set()
            with self.assertRaises(Refused):
                await command
        await self.board.tick()
        self.assertIsNone(self.s.job)
        self.assertEqual(len(self.board.rows), 1)

    def test_structured_proof_overrides_text(self):
        obtain = {"op": "obtain", "item": "torch", "count": 12}
        proof = {"op": "obtain", "item": "torch", "held": 13, "target": 12}
        self.assertFalse(unmet(obtain, {"proof": proof}, "任意语言"))
        for change in [{"op": "give"}, {"held": 11}, {"target": 2}, {"held": True}, {"item": "coal"}]:
            self.assertTrue(unmet(obtain, {"proof": {**proof, **change}}, "已备齐 torch ×12，目标 12"))
        supply = {"op": "supply", "name": "camp"}
        proof = {**supply, "stock": {"oak_log": 6, "oak_planks": 20, "cobblestone": 7}}
        self.assertFalse(unmet(supply, {"proof": proof}, ""))
        proof["stock"]["cobblestone"] -= 1
        self.assertTrue(unmet(supply, {"proof": proof}, "已备齐 camp 蓝图材料 ×33"))
        self.assertTrue(unmet(supply, {}, "已备齐 wall 蓝图材料 ×33"))
        give = {"op": "give", "item": "bread", "count": 2, "player": "Alex", "uuid": "a" * 32}
        self.assertFalse(unmet(give, {"proof": give}, ""))
        for change in [{"player": "Alice"}, {"uuid": "c" * 32}, {"item": "potato"}, {"count": 1}]:
            self.assertTrue(
                unmet(
                    give,
                    {"proof": {**give, **change}},
                    "已向 Alex 抛出 bread ×2，看到 Alex 拾取了对应物品 ×2",
                )
            )

    async def test_retry_only_on_explicit_adapter_rejection(self):
        self.send.side_effect = [False, True]
        await self.command("待办 备齐一把石镐")
        await self.board.tick()
        await self.finish()
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual(self.send.await_args_list[0], self.send.await_args_list[1])
        events = await self.s.history.read({"goal": 1, "kind": "receipt", "order": "asc"})
        self.assertEqual([r["level"] for r in events["items"]], ["warning", "info"])
        self.send.side_effect = TimeoutError
        await self.command("待办 备齐一把铁镐")
        await self.board.tick()
        await self.finish()
        self.assertEqual(self.send.await_count, 3)
        errors = await self.s.history.read({"goal": 2, "kind": "receipt", "level": "error"})
        self.assertEqual(errors["counts"]["total"], 1)

    async def test_blueprint_procurement_and_build_are_two_ordered_jobs(self):
        await self.command("待办 自己备料搭个营地")
        self.assertEqual(
            [r["step"] for r in self.board.rows],
            [{"op": "supply", "name": "camp"}, {"op": "build", "name": "camp"}],
        )
        await self.board.tick()
        self.assertEqual(self.s.job.actions[0]["op"], "supply")
        await self.finish(False, "没看到带匹配树冠的树干")
        self.assertTrue(self.board.rows[0]["detour"])
        self.assertEqual(self.board.rows[1]["status"], "waiting")
        await self.s.stop()
        self.assertEqual(self.board.rows[0]["status"], "paused")

    async def test_tool_and_route_activity_is_searchable_under_the_right_task(self):
        self.assertEqual(parse_queue("现在做到哪了？"), {"kind": "list"})
        await self.command("待办 先做一把铁镐，然后再给我")
        self.assertEqual([r["step"]["op"] for r in self.board.rows], ["obtain", "give"])
        await self.board.tick()
        for message in [
            "近战 zombie · diamond_sword · 亡灵杀手5",
            "采掘工具 diamond_ore · iron_pickaxe · 时运3、效率4",
            "寻路垫脚 · cobblestone",
            "寻路破障 · oak_leaves",
        ]:
            await self.s.on_engine("notice", {"id": self.s.job.id, "text": message})
        rows = (await self.s.history.read({"kind": "game", "goal": 1}))["items"]
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r["level"] == "info" and "隐去" not in r["text"] for r in rows))
        self.assertEqual(len({r["trace"] for r in rows}), 1)
