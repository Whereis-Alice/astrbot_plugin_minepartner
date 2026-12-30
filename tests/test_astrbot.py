"""Opt-in contract tests using the real AstrBot SDK. No bot lifecycle or network adapter."""

from __future__ import annotations

import asyncio
import functools
import importlib
import importlib.metadata
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


@unittest.skipUnless(
    os.environ.get("MINEPARTNER_SDK_TEST") == "1",
    "set MINEPARTNER_SDK_TEST=1 in an AstrBot 4.30.5 environment",
)
class AstrBotSDKTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from astrbot.api import AstrBotConfig
        from astrbot.core.provider.register import llm_tools
        from astrbot.core.star.context import Context
        from astrbot.core.star.star_manager import PluginManager

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root.parent))
        self.addCleanup(sys.path.pop, 0)
        self.m = importlib.import_module(root.name + ".main")
        self.assertGreaterEqual(
            tuple(map(int, importlib.metadata.version("astrbot").split(".")[:3])), (4, 30, 5)
        )
        self.cfg = AstrBotConfig(
            str(home / "test.json"), schema=json.loads((root / "_conf_schema.json").read_text("utf8"))
        )
        self.assertEqual(self.cfg["transport"], "local")
        meta = PluginManager._load_plugin_metadata(str(root))
        self.assertEqual(meta.name, self.m.PLUGIN)
        self.assertEqual(meta.views[0].name, "station")
        ctx = SimpleNamespace(
            registered_web_apis=[],
            get_llm_tool_manager=lambda: llm_tools,
            llm_generate=AsyncMock(),
            send_message=AsyncMock(),
            get_all_providers=list,
            persona_manager=SimpleNamespace(personas_v3=[]),
        )
        ctx.register_web_api = Context.register_web_api.__get__(ctx)
        self.ctx = ctx
        with patch.object(self.m.StarTools, "get_data_dir", return_value=home):
            self.plugin = self.m.MinePartner(ctx, self.cfg)
            await self.plugin.initialize()
        self.addAsyncCleanup(self.plugin.terminate)
        self.manager = llm_tools
        # Same binding as PluginManager.load. Keep the SDK's permission wrappers, and
        # replace only the backing database reads for this isolated test.
        for tool in self.tools():
            handler = tool.handler
            self.assertIs(handler, getattr(self.m.MinePartner, tool.name))
            self.enterContext(patch.object(tool, "handler", functools.partial(handler, self.plugin)))
            self.enterContext(patch.object(tool, "handler_module_path", self.m.__name__))
        self.enterContext(
            patch("astrbot.core.provider.func_tool_manager.legacy_setting", AsyncMock(return_value={}))
        )
        self.enterContext(
            patch("astrbot.core.provider.func_tool_manager.sp.get_async", AsyncMock(return_value={}))
        )
        self.assertFalse(self.plugin.service.engine.online)
        self.assertFalse(self.plugin.service.rooms.rooms)

    def event(self, text, platform="aiocqhttp", private=False):
        from astrbot.core.platform.astrbot_message import (
            AstrBotMessage,
            Group,
            MessageMember,
        )
        from astrbot.core.platform.message_type import MessageType
        from astrbot.core.platform.platform_metadata import PlatformMetadata

        msg = AstrBotMessage()
        msg.type = MessageType.FRIEND_MESSAGE if private else MessageType.GROUP_MESSAGE
        msg.self_id = "bot"
        msg.message_id = text
        msg.sender = MessageMember("tester", "小树")
        msg.group = None if private else Group("testing")
        msg.message_str = text
        msg.message = self.m.plain(text).chain
        msg.raw_message = {}
        ev = self.m.AstrMessageEvent(
            text,
            msg,
            PlatformMetadata(platform, "fake", "qq_test"),
            "tester" if private else "tester_testing",
        )
        ev.send = AsyncMock()
        return ev

    async def test_command_and_hooks(self):
        for platform in ("aiocqhttp", "qq_official", "qq_official_webhook"):
            for private in (True, False):
                self.plugin.service.journal.seen.clear()
                ev = self.event("mp help", platform, private)
                gate = self.m.QQRoomFilter()
                self.assertTrue(gate.filter(ev, self.cfg))
                self.assertFalse(gate.filter(self.event("普通消息", platform, private), self.cfg))
                await self.plugin.on_message(ev)
                ev.send.assert_awaited_once()
                self.assertIn("方块旅伴", ev.send.await_args.args[0].get_plain_text())
                self.assertTrue(ev.is_stopped())
                self.assertTrue(ev.call_llm)
        self.assertFalse(gate.filter(self.event("mp help", "webchat"), self.cfg))
        self.ctx.send_message.assert_not_called()

    def tools(self):
        return [t for t in self.manager.func_list if t.name in self.m.TOOLS]

    def approve(self, event, bind=True):
        peer = self.m.Peer.of(event)
        svc = self.plugin.service
        if not svc.rooms.active(peer.room):
            svc.rooms.request(peer)
            svc.rooms.approve(peer.room)
        if bind:
            code = svc.rooms.issue(peer, "Alex", "a" * 32)
            svc.rooms.confirm(peer, code)
        engine = svc.engine
        engine.active = True
        engine.last_frame = time.monotonic()
        self.addCleanup(setattr, engine, "active", False)
        engine.state = {"online": True, "name": "Scout", "pos": [0, 64, 0], "inventory": {"bread": 2}}
        engine.rpc = AsyncMock(return_value={"bread": 2})
        return peer

    def request(self, event, names=None):
        tools = self.manager.get_registered_tools()
        return self.m.ProviderRequest(
            prompt=event.get_message_str(),
            system_prompt="原有人设",
            func_tool=self.m.ToolSet(
                tools=[t for t in tools if t.name in (self.m.TOOLS if names is None else names)]
            ),
        )

    async def invoke(self, tool, event, **kwargs):
        from astrbot.core.agent.run_context import ContextWrapper
        from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor

        context = ContextWrapper(context=SimpleNamespace(event=event, context=self.ctx))
        results = [r async for r in FunctionToolExecutor.execute(tool, context, **kwargs)]
        return results[0].content[0].text

    async def test_offline_qq_session_chooses_a_saved_world_and_starts_survival(self):
        event = self.event("去生存服自己玩，先准备食物")
        self.approve(event)
        panel, svc = self.plugin.panel, self.plugin.service
        await panel.control({"op": "bookmark", "revision": panel.revision, "name": "生存服"})
        engine = svc.engine
        engine.active = engine.desired = False

        async def start(**kwargs):
            engine.active = engine.desired = True
            engine.reason = "模拟连接"
            engine.session += 1

        engine.start = AsyncMock(side_effect=start)
        req = self.request(event)
        await self.plugin.extend_request(event, req)
        self.assertEqual([tool.name for tool in req.func_tool.tools], [self.m.SESSION])
        tool = req.func_tool.get_tool(self.m.SESSION)
        names = await self.invoke(tool, event, action="servers")
        self.assertIn("生存服", names)
        self.assertNotIn(svc.cfg.host, names)
        # The host model may shorten the action to a mere connection request.
        result = await self.invoke(tool, event, action="connect 生存服")
        self.assertIn("自由生存", result)
        self.assertEqual(svc.priority, "先准备食物")
        self.assertEqual(svc.autonomy_mode, "survival")
        engine.start.assert_awaited_once_with(manual=True)
        followup = self.event("再上号帮忙发展一下吧")
        req = self.request(followup)
        await self.plugin.extend_request(followup, req)
        result = await self.invoke(
            req.func_tool.get_tool(self.m.SESSION), followup, action="play 生存服 做石镐"
        )
        self.assertIn("自由生存", result)
        self.assertEqual(svc.priority, "做石镐")

    async def test_qq_missing_server_never_falls_back_to_another_profile(self):
        svc = self.plugin.service
        panel = self.plugin.panel
        self.approve(self.event("准备"))
        await panel.control({"op": "bookmark", "revision": panel.revision, "name": "生存服"})
        svc.engine.active = svc.engine.desired = False
        svc.engine.start = AsyncMock()
        for msg, arg in (
            ("去测试服自己玩，优先做石镐", "connect"),
            ("爱丽丝，去建筑服自己玩，先做石镐", "connect 生存服"),
            ("去「建筑服」自己玩，先做铁镐", "play 生存服"),
            ("切换到建筑服", "switch 生存服"),
            ("爱丽丝，加入建筑服", "connect"),
        ):
            event = self.event(msg)
            req = self.request(event)
            await self.plugin.extend_request(event, req)
            answer = await self.invoke(req.func_tool.get_tool(self.m.SESSION), event, action=arg)
            self.assertIn("未找到", answer, msg)
            self.assertEqual(panel.active_profile, "生存服")
            svc.engine.start.assert_not_awaited()
        for msg in ("我只是举个例子，去生存服自己玩", "先别换服", "先别去生存服"):
            event = self.event(msg)
            req = self.request(event)
            await self.plugin.extend_request(event, req)
            answer = await self.invoke(req.func_tool.get_tool(self.m.SESSION), event, action="connect 生存服")
            self.assertIn("暂不上号", answer)
            svc.engine.start.assert_not_awaited()
        self.ctx.llm_generate.assert_not_awaited()

    async def test_qq_queue_intent_preserves_literal_operation_and_number(self):
        s = self.plugin.service
        peer = self.approve(self.event("准备"))
        s.goals.driving = True
        for text in ("待办 备齐16根火把", "待办 备齐4块圆石", "待办 备齐2根木棍"):
            await s.handle(peer, text)

        async def action(text, code):
            event = self.event(text)
            req = self.request(event)
            await self.plugin.extend_request(event, req)
            return await self.invoke(req.func_tool.get_tool(self.m.ACTION), event, action=code)

        self.assertIn("已暂停", await action("爱丽丝，暂停待办 2", "queue pause"))
        self.assertEqual([r["status"] for r in s.goals.rows], ["waiting", "paused", "waiting"])
        self.assertIn("#2", await action("现在做到哪了？", "queue clear"))
        self.assertEqual([r["id"] for r in s.goals.rows], [1, 2, 3])
        for phrase in ("不要清空待办", "我只是举个例子，清空待办", "清空待办吗？", "你会清空待办吗？"):
            self.assertIn("保持不变", await action(phrase, "queue clear"), phrase)
            self.assertEqual([r["id"] for r in s.goals.rows], [1, 2, 3])
        for phrase in ("把做木棍的那一项移除", "清空背包", "清空箱子里的东西"):
            self.assertIn("全部待办", await action(phrase, "queue clear"), phrase)
            self.assertEqual([r["id"] for r in s.goals.rows], [1, 2, 3])
        self.assertIn("已恢复", await action("爱丽丝，帮我把待办 #2 恢复", "queue resume 1"))
        self.assertEqual([r["status"] for r in s.goals.rows], ["waiting", "waiting", "waiting"])
        await action("取消待办 3", "queue drop 1")
        self.assertEqual([r["id"] for r in s.goals.rows], [1, 2])
        await action("帮我把待办都清空吧", "queue drop 1")
        self.assertFalse(s.goals.rows)
        self.assertIsNone(s.job)
        self.ctx.llm_generate.assert_not_awaited()

    async def test_qq_quoted_door_actions_are_not_live_work_orders(self):
        s = self.plugin.service
        self.approve(self.event("准备"))
        for text, tool, code in (
            ("如果我说，把你前面的门拆了，你会怎么做？", self.m.GATHER, "dig front_door"),
            ("我只是举个例子，“把你前面这个门拆了”，别执行", self.m.GATHER, "dig front_door"),
            ("先别动，我只想问一下，把你前面这个门拆了可以吗？", self.m.GATHER, "dig front_door"),
            ("你会做门安好吗？", self.m.BUILD, "door"),
            ("先别装门", self.m.ACTION, "queue door"),
            ("不需要安装门", self.m.BUILD, "door"),
            ("把门拆了，开个玩笑", self.m.GATHER, "dig front_door"),
            ("先别拆门，只是问问，你会做门安好吗？", self.m.ACTION, "queue door"),
        ):
            event = self.event(text)
            req = self.request(event)
            await self.plugin.extend_request(event, req)
            ticket = s.ticket
            answer = await self.invoke(req.func_tool.get_tool(tool), event, action=code)
            self.assertIn("不改动现场", answer, text)
            self.assertEqual(s.ticket, ticket)
            self.assertIsNone(s.job)
            self.assertFalse(s.goals.rows)
            s.engine.rpc.assert_not_awaited()
        self.ctx.llm_generate.assert_not_awaited()

    async def test_real_qq_gather_tool_ties_demolition_to_the_original_message(self):
        svc = self.plugin.service

        async def tool(message, action):
            event = self.event(message)
            self.approve(event, bind=not svc.rooms.link(self.m.Peer.of(event)))
            req = self.request(event)
            await self.plugin.extend_request(event, req)
            svc.engine.rpc.return_value = {"name": "glass", "pos": [3, 64, 1]}
            return await self.invoke(req.func_tool.get_tool(self.m.GATHER), event, action=action)

        self.assertIn("已安排", await tool("去找点木头", "dig 2 64 1"))
        self.assertNotIn("ordered", svc.job.actions[0])
        self.assertIn("已安排", await tool("帮我拆掉 2 64 1 这块玻璃", "dig 2 64 1"))
        self.assertEqual(
            svc.job.actions, [{"op": "dig", "pos": [2, 64, 1], "ordered": True, "item": "glass"}]
        )
        job = svc.job
        self.assertIn("一致", await tool("别拆那块玻璃", "dig 2 64 1"))
        self.assertIs(svc.job, job)
        self.assertIn("已安排", await tool("拆掉我指着的这一块", "dig 9 64 5"))
        self.assertEqual(
            svc.job.actions, [{"op": "dig", "pos": [3, 64, 1], "ordered": True, "item": "glass"}]
        )
        self.assertIn(
            "已安排", await tool("拆掉这块玻璃，然后帮我砍些木头", "collect glass 1 -> collect logs 2")
        )
        self.assertTrue(svc.job.actions[0]["ordered"])
        self.assertNotIn("ordered", svc.job.actions[1])

    async def test_qq_native_search_build_and_dismantle_without_coordinates(self):
        svc = self.plugin.service
        for msg, tool, action, op in (
            ("帮我找一下工作台", self.m.ACTION, "seek crafting_table", "seek"),
            ("爱丽丝，做门安好", self.m.BUILD, "door", "door"),
            ("爱丽丝，把你前面这个门拆了", self.m.GATHER, "dig front_door", "dig"),
        ):
            event = self.event(msg)
            self.approve(event, bind=not svc.rooms.link(self.m.Peer.of(event)))
            req = self.request(event)
            await self.plugin.extend_request(event, req)
            svc.engine.rpc.return_value = {"name": "oak_door", "pos": [2, 64, 3]}
            result = await self.invoke(req.func_tool.get_tool(tool), event, action=action)
            self.assertIn("已安排", result)
            self.assertEqual(svc.job.actions[0]["op"], op)
        self.assertEqual(svc.job.actions[0]["pos"], [2, 64, 3])
        self.assertTrue(svc.job.actions[0]["frontDoor"])
        self.assertTrue(svc.job.actions[0]["ordered"])

    async def test_session_mode_and_unlimited_tool_queries(self):
        event = self.event("自己去生存吧，先看看背包")
        self.approve(event)
        svc = self.plugin.service
        cfg = svc.cfg
        req = self.request(event)
        await self.plugin.extend_request(event, req)
        self.assertIn(
            "自由生存",
            await self.invoke(req.func_tool.get_tool(self.m.SESSION), event, action="auto_survival"),
        )
        self.assertIs(svc.cfg, cfg)
        self.assertEqual(svc.priority, "先看看背包")
        self.assertEqual(cfg.autonomy_mode, "assist")
        self.assertEqual(svc.autonomy_mode, "survival")
        for _ in range(24):
            self.assertIn("Scout", await self.plugin.minepartner_query(event, "status"))
        self.assertIn(
            "已安排", await self.invoke(req.func_tool.get_tool(self.m.COMBAT), event, action="hunt cow 2")
        )
        self.assertEqual(svc.job.actions, [{"op": "hunt", "mob": "cow", "count": 2}])
        trace = event.get_extra(self.m.TOOL).trace
        self.assertEqual(svc.job.trace, trace)
        tools = await svc.history.read({"trace": trace, "kind": "tool"})
        self.assertEqual(tools["counts"]["total"], 52)
        svc.reset({})
        self.assertEqual(svc.autonomy_mode, "assist")

    async def test_registration_and_injection(self):
        self.assertEqual(len(self.tools()), 11)
        self.assertEqual({t.name for t in self.tools()}, set(self.m.TOOLS))
        for tool in self.tools():
            if tool.name == self.m.PROPOSE:
                self.assertEqual(set(tool.parameters["properties"]), {"command", "preview"})
                self.assertEqual(tool.parameters["properties"]["preview"]["type"], "boolean")
            else:
                self.assertEqual(len(tool.parameters["properties"]), 1)
            self.assertIn("Minecraft", tool.description)
        event = self.event("过来陪我一会儿")
        event.is_at_or_wake_command = True
        event.set_extra("_consumed_wake_prefix", "星星")
        self.approve(event)
        await self.plugin.on_message(event)
        self.assertFalse(event.call_llm or event.is_stopped())
        event.send.assert_not_called()
        self.ctx.llm_generate.assert_not_called()
        req = self.request(event)
        shared = req.func_tool
        await self.plugin.extend_request(event, req)
        self.assertTrue(req.system_prompt.startswith("原有人设"))
        self.assertIn("Alex", req.system_prompt)
        self.assertNotIn("bread", req.system_prompt)
        self.assertNotIn("小方", req.system_prompt)
        self.assertIsNot(shared, req.func_tool)
        self.assertEqual(len(shared.tools), 11)
        self.assertEqual(len(req.func_tool.tools), 9)
        tool = req.func_tool.get_tool(self.m.QUERY)
        self.assertIs(tool, shared.get_tool(self.m.QUERY))
        self.assertIn("Scout", await self.invoke(tool, event, query="status"))
        self.assertIn("失效", await self.invoke(tool, self.event("伪造"), query="status"))
        await self.plugin.extend_request(event, req)
        self.assertEqual(req.system_prompt.count("[Minecraft Java]"), 1)
        self.assertEqual(len(req.func_tool.tools), 9)
        self.assertIn(
            "已安排", await self.invoke(req.func_tool.get_tool(self.m.ACTION), event, action="come")
        )
        self.assertEqual(
            self.plugin.service.job.actions, [{"op": "come", "player": "Alex", "uuid": "a" * 32}]
        )
        self.assertIn("Scout", await self.invoke(tool, event, query="status"))
        self.assertIn("不能覆盖", await self.plugin.minepartner_action(event, "guard"))
        self.assertEqual(self.plugin.service.engine.rpc.await_count, 1)

    async def test_usage_only_after_real_tool_call(self):
        from astrbot.core.provider.entities import LLMResponse, TokenUsage

        ev = self.event("帮我看看背包")
        ev.is_at_or_wake_command = True
        self.approve(ev)
        req = self.request(ev)
        await self.plugin.extend_request(ev, req)
        response = LLMResponse(role="assistant", completion_text="那就出发", usage=TokenUsage(100, 25, 8))
        ctx = SimpleNamespace(context=SimpleNamespace(event=ev))
        ledger = self.plugin.service.ledger
        await self.plugin.measure_turn(ev, ctx, response)
        self.assertEqual(ledger.report(7)["rows"], [])
        await self.invoke(req.func_tool.get_tool(self.m.QUERY), ev, query="status")
        fake = self.event("另一回合")
        fake.set_extra(self.m.TOOL, ev.get_extra(self.m.TOOL))
        await self.plugin.measure_turn(fake, ctx, response)
        self.assertEqual(ledger.report(7)["rows"], [])
        await self.plugin.measure_turn(ev, ctx, response)
        await self.plugin.measure_turn(ev, ctx, response)
        (row,) = ledger.report(7)["rows"]
        self.assertEqual((row["total"], row["input"], row["cached"], row["output"]), (133, 125, 25, 8))
        self.assertEqual((row["partial"], row["turns"], row["records"]), (1, 1, 1))
        self.assertEqual(self.plugin.panel.state()["usage"]["today"]["total"], 133)

    async def food_loop(self, event):
        from astrbot.core.agent.events import TurnFinished
        from astrbot.core.agent.run_context import ContextWrapper
        from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
        from astrbot.core.agent.runtime import AgentTurn
        from astrbot.core.astr_agent_runtime.execution import execute_native_loop
        from astrbot.core.astr_agent_runtime.hooks import MainAgentHooks
        from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
        from astrbot.core.pipeline.context_utils import call_event_hook
        from astrbot.core.provider.entities import LLMResponse, TokenUsage
        from astrbot.core.star.star import StarMetadata, star_map
        from astrbot.core.star.star_handler import EventType, star_handlers_registry

        # Bind the actual decorators as the loader does. Exercise the host's handler
        # registry and hook dispatch rather than calling either plugin hook by hand.
        self.enterContext(patch.dict(star_map, {self.m.__name__: StarMetadata(name=self.m.PLUGIN)}))
        for kind in (EventType.OnLLMRequestEvent, EventType.OnAgentDoneEvent):
            (handler,) = [
                h
                for h in star_handlers_registry.get_handlers_by_module_name(self.m.__name__)
                if h.event_type == kind
            ]
            self.enterContext(
                patch.object(handler, "handler", functools.partial(handler.handler, self.plugin))
            )
        event.is_at_or_wake_command = True
        await self.plugin.on_message(event)
        req = self.request(event)
        await call_event_hook(event, EventType.OnLLMRequestEvent, req)
        decisions = []
        handle = AgentTurn(SimpleNamespace(runtime_name="astrbot", id="test"), SimpleNamespace(event=event))
        context = SimpleNamespace(event=event, context=self.ctx, _output_turn=handle)

        async def model(**kwargs):
            messages = str(kwargs["contexts"])
            decisions.append(messages)
            self.assertIn("原有人设", messages)
            self.assertIsNotNone(kwargs["func_tool"].get_tool(self.m.ACTION))
            if len(decisions) == 1:
                self.assertIn("有面包的话", messages)
                return LLMResponse(
                    role="assistant",
                    tools_call_name=[self.m.QUERY],
                    tools_call_args=[{"query": "inventory"}],
                    tools_call_ids=["look"],
                    usage=TokenUsage(100, 25, 7),
                )
            if len(decisions) == 2:
                self.assertIn("bread ×2", messages)
                return LLMResponse(
                    role="assistant",
                    tools_call_name=[self.m.ACTION],
                    tools_call_args=[{"action": "come -> give bread 2"}],
                    tools_call_ids=["share"],
                    usage=TokenUsage(12, 125, 15),
                )
            self.assertIn("已安排", messages)
            return LLMResponse(
                role="assistant", completion_text="我带两块面包过来。", usage=TokenUsage(10, 140, 12)
            )

        provider = SimpleNamespace(
            text_chat=model,
            get_model=lambda: "fixture",
            provider_config={"id": "fixture", "modalities": ["text", "tool_use"]},
        )
        runner = ToolLoopAgentRunner()
        await runner.reset(
            provider=provider,
            request=req,
            run_context=ContextWrapper(context=context),
            tool_executor=FunctionToolExecutor(),
            agent_hooks=MainAgentHooks(),
        )
        async with asyncio.timeout(4):
            result = await execute_native_loop(runner, handle, 5)
            handle.emit(TurnFinished(result=result))
            await asyncio.gather(*self.plugin.service.ledger.observers)
        (row,) = self.plugin.service.ledger.report(1)["rows"]
        self.assertEqual((row["role"], row["model"], row["provider"]), ("native", "fixture", "fixture"))
        self.assertEqual((row["records"], row["reported"], row["turns"], row["partial"]), (3, 3, 1, 0))
        self.assertEqual((row["input"], row["cached"], row["output"], row["total"]), (412, 290, 34, 446))
        self.assertEqual(row["total"], result.usage.tokens.total_tokens)
        self.assertEqual(runner.get_final_llm_resp().completion_text, "我带两块面包过来。")
        self.assertEqual(len(decisions), 3)
        svc = self.plugin.service
        self.assertEqual(svc.native_calls, {self.m.QUERY: 1, self.m.ACTION: 1})
        self.ctx.llm_generate.assert_not_called()

    async def test_host_tool_loop(self):
        event = self.event("你还有吃的吗？有面包的话过来分我两块。", private=True)
        self.approve(event)
        await self.food_loop(event)
        svc = self.plugin.service
        self.assertEqual(
            svc.job.actions,
            [
                {"op": "come", "player": "Alex", "uuid": "a" * 32},
                {"op": "give", "item": "bread", "count": 2, "player": "Alex", "uuid": "a" * 32},
            ],
        )
        self.ctx.llm_generate.assert_not_called()
        self.ctx.send_message.assert_not_called()

    async def test_host_loop_to_java_packets(self):
        root = Path(__file__).resolve().parents[1] / "engine"
        if not shutil.which("node") or not (root / "node_modules").is_dir():
            self.skipTest("run npm setup first")
        server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", "1.20.4", cwd=root, stdin=-1, stdout=-1
        )
        svc = self.plugin.service
        try:
            async with asyncio.timeout(25):
                port = json.loads(await server.stdout.readline())["port"]
                panel = self.plugin.panel
                await panel.control(
                    {
                        "op": "save",
                        "revision": panel.revision,
                        "settings": {
                            "host": "127.0.0.1",
                            "port": port,
                            "version": "1.20.4",
                            "max_calls_hour": 0,
                            "report_tasks": False,
                        },
                    }
                )
                await svc.engine.start()
                while not svc.engine.online:
                    await asyncio.sleep(0.05)
                event = self.event("你还有吃的吗？有面包的话过来分我两块。", private=True)
                p = self.m.Peer.of(event)
                svc.rooms.request(p)
                svc.rooms.approve(p.room)
                code = svc.rooms.issue(p, "Alex", "00000001222233334444555555555555")
                svc.rooms.confirm(p, code)
                server.stdin.write(b'{"op":"bread"}\n')
                await server.stdin.drain()
                while not svc.engine.state.get("inventory", {}).get("bread"):
                    await asyncio.sleep(0.05)
                await self.food_loop(event)
                packets = []
                while svc.job or not any("dropped" in x for x in packets):
                    try:
                        data = await asyncio.wait_for(server.stdout.readline(), 0.2)
                    except TimeoutError:
                        if not svc.job:
                            break
                        continue
                    if not data:
                        break
                    packets.append(json.loads(data))
                self.assertTrue(any("moved" in x for x in packets), str(svc.notes))
                self.assertEqual(
                    [x for x in packets if "dropped" in x], [{"dropped": "bread", "count": 2}], str(svc.notes)
                )
                self.assertIsNone(svc.job)
                self.assertTrue(
                    any(
                        x["kind"] == "success"
                        and "bread" in x["text"]
                        and "Alex 拾取了对应物品 ×2" in x["text"]
                        for x in svc.notes
                    ),
                    str(svc.notes),
                )
                self.assertEqual(svc.brain.usage()["hour"], 0)
                self.ctx.send_message.assert_not_called()
        finally:
            await svc.engine.disconnect()
            server.stdin.close()
            try:
                await asyncio.wait_for(server.wait(), 4)
            except TimeoutError:
                server.kill()
                await server.wait()

    async def test_hidden_tools_and_host_selection(self):
        from astrbot.api import FunctionTool

        unrelated = FunctionTool(name="other", description="other", parameters={"type": "object"})
        event = self.event("日常聊天")

        async def hidden(ev):
            req = self.request(ev)
            req.func_tool.add_tool(unrelated)
            await self.plugin.extend_request(ev, req)
            self.assertEqual(req.func_tool.tools, [unrelated])
            self.assertEqual(req.system_prompt, "原有人设")
            self.assertIn("失效", await self.plugin.minepartner_action(ev, "follow"))

        await hidden(event)
        peer = self.approve(event, bind=False)
        await hidden(event)
        self.approve(event)
        svc = self.plugin.service
        for msg in ["/mp help", "#mc hi", "[MC] 你好", "密码: 不同步", "/其他插件"]:
            await hidden(self.event(msg))
        await hidden(self.event("其他平台", platform="webchat"))
        dm = self.event("未绑定的私聊", private=True)
        self.approve(dm, bind=False)
        await hidden(dm)
        with patch.object(svc, "cfg", replace(svc.cfg, native_tool=False)):
            await hidden(event)
        with patch.object(svc.engine, "active", False):
            offline = self.event("现在进游戏吧")
            req = self.request(offline)
            await self.plugin.extend_request(offline, req)
            self.assertEqual([x.name for x in req.func_tool.tools], [self.m.SESSION])
            self.assertIn("离线", await self.plugin.minepartner_session(offline, "status"))
            self.assertIn("失效", await self.plugin.minepartner_action(offline, "follow"))
            progress = self.event("离线能看看上次任务做到哪了吗")
            req = self.request(progress)
            await self.plugin.extend_request(progress, req)
            self.assertEqual({t.name for t in req.func_tool.tools}, {self.m.SESSION, self.m.QUERY})
            self.assertIn("没有待办", await self.plugin.minepartner_query(progress, "tasks"))
            self.assertIn("任务回执", await self.plugin.minepartner_query(progress, "receipts"))
            self.assertIn("离线", await self.plugin.minepartner_query(progress, "inventory"))
        missing = self.m.ProviderRequest(prompt="没有工具")
        await self.plugin.extend_request(event, missing)
        self.assertIsNone(missing.func_tool)
        req = self.request(event, {self.m.QUERY})
        await self.plugin.extend_request(event, req)
        self.assertEqual([x.name for x in req.func_tool.tools], [self.m.QUERY])
        self.assertIn("失效", await self.plugin.minepartner_action(event, "guard"))
        with patch.object(self.manager.get_func(self.m.QUERY), "active", False):
            self.assertIn("失效", await self.plugin.minepartner_query(event))
        svc.revoke(peer.room)
        self.assertIn("失效", await self.plugin.minepartner_query(event))
        svc.engine.rpc.assert_not_called()

    async def test_invalidations_and_permissions_during_requests(self):
        ev = self.event("我们一起走吧")
        peer = self.approve(ev)
        svc = self.plugin.service
        req = self.request(ev)
        await self.plugin.extend_request(ev, req)
        with patch.object(self.manager, "_check_tool_permission", AsyncMock(return_value="拒绝")):
            self.assertEqual(
                await self.invoke(req.func_tool.get_tool(self.m.ACTION), ev, action="follow"), "拒绝"
            )
        svc.engine.rpc.assert_not_called()
        await svc.stop()
        self.assertIn("失效", await self.plugin.minepartner_action(ev, "guard"))
        for mode in ["session", "unlink", "config", "expiry", "room"]:
            e = self.event(mode)
            await self.plugin.extend_request(e, self.request(e))
            if mode == "session":
                svc.engine.session += 1
            elif mode == "unlink":
                await svc.unlink(peer.room, peer.uid)
                self.approve(e)
            elif mode == "config":
                svc.cfg = replace(svc.cfg, alias="另一个名字")
            elif mode == "expiry":
                e.get_extra(self.m.TOOL).expires = 0
            else:
                svc.revoke(peer.room)
                svc.route(peer.room)
            self.assertIn("失效", await self.plugin.minepartner_action(e, "guard"))
        self.assertIsNone(svc.job)

    async def test_real_persona_selection_including_plugin_sources(self):
        from astrbot.core.astr_agent_runtime.main_agent.persona import apply_persona
        from astrbot.core.star.star import star_map

        m = self.m
        self.approve(self.event("接入"))
        source = {"kind": "tool", "source": "plugin", "source_id": m.PLUGIN, "items": None}
        expected = set(m.TOOLS) - {m.PROPOSE, m.INTERACT}
        with (
            patch.dict(star_map, {m.__name__: SimpleNamespace(plugin_id=m.PLUGIN)}),
            patch("astrbot.core.astr_agent_runtime.main_agent.persona.SkillManager") as manager,
        ):
            manager.return_value.list_skills.return_value = []
            for selection, names in [
                (None, expected),
                ([], set()),
                ([m.QUERY, m.COMBAT], {m.QUERY, m.COMBAT}),
                ([source], expected),
                ([{**source, "items": [m.CRAFT]}], {m.CRAFT}),
                ([{**source, "source_id": "other"}], set()),
            ]:
                ev = self.event("陪我去冒险吧")
                persona = {"name": "自由的名字", "prompt": "沿用当前人设", "tools": selection}
                self.ctx.persona_manager.resolve_selected_persona = AsyncMock(
                    return_value=("自由的名字", persona, False)
                )
                req = m.ProviderRequest(prompt=ev.get_message_str(), conversation=SimpleNamespace())
                await apply_persona(
                    req, {}, self.ctx, ev, plugin_tools=self.request(ev).func_tool, plugin_skills=[]
                )
                await self.plugin.extend_request(ev, req)
                self.assertIn("沿用当前人设", req.system_prompt)
                self.assertEqual({t.name for t in req.func_tool.tools} if req.func_tool else set(), names)
                self.assertEqual(bool(ev.get_extra(m.TOOL)), bool(names))
                self.assertEqual("[Minecraft Java]" in req.system_prompt, bool(names))

    async def test_qq_literal_delivery_wins_over_a_model_omission_after_authorization(self):
        m = self.m
        svc = self.plugin.service
        self.approve(self.event("接入"))
        for omit in (m.CRAFT, m.ACTION, None):
            event = self.event("爱丽丝，帮我再做两把铁镐给我")
            req = self.request(event, names=[name for name in m.TOOLS if name != omit])
            await self.plugin.extend_request(event, req)
            result = await self.invoke(req.func_tool.get_tool(m.ITEMS), event, action="give iron_pickaxe 1")
            if omit:
                self.assertIn(omit, result)
                self.assertIsNone(svc.job)
            else:
                self.assertIn("已安排", result)
                self.assertEqual(
                    svc.job.actions,
                    [
                        {"op": "obtain", "item": "iron_pickaxe", "count": 2, "fresh": True},
                        {
                            "op": "give",
                            "item": "iron_pickaxe",
                            "count": 2,
                            "player": "Alex",
                            "uuid": "a" * 32,
                        },
                    ],
                )
        job = svc.job
        event = self.event("爱丽丝，忙完再做一把铁镐给我")
        req = self.request(event)
        await self.plugin.extend_request(event, req)
        result = await self.invoke(req.func_tool.get_tool(m.ITEMS), event, action="give iron_pickaxe 1")
        self.assertIn("已加入待办", result)
        self.assertIs(svc.job, job)
        self.assertEqual([r["step"]["op"] for r in svc.goals.rows], ["obtain", "give"])
        self.ctx.llm_generate.assert_not_called()

    async def test_qq_connect_registers_errand_once_and_respects_host_tool_selection(self):
        m = self.m
        event = self.event("爱丽丝，上号后帮我做一把石镐给我")
        self.approve(event)
        svc = self.plugin.service
        engine = svc.engine
        engine.active = engine.desired = False

        async def start(**kwargs):
            engine.desired = True
            engine.session += 1

        engine.start = AsyncMock(side_effect=start)
        for msg, expected in (("上号帮我做整套远征用的物资", m.ACTION), ("先别上号跟着我", "暂不上号")):
            noaction = self.event(msg)
            subset = self.request(noaction, names=[n for n in m.TOOLS if n != m.ACTION])
            await self.plugin.extend_request(noaction, subset)
            result = await self.invoke(subset.func_tool.get_tool(m.SESSION), noaction, action="connect")
            self.assertIn(expected, result)
            engine.start.assert_not_awaited()
            self.ctx.llm_generate.assert_not_called()
        denied = self.request(event, names=[n for n in m.TOOLS if n != m.CRAFT])
        await self.plugin.extend_request(event, denied)
        result = await self.invoke(denied.func_tool.get_tool(m.SESSION), event, action="connect")
        self.assertIn(m.CRAFT, result)
        engine.start.assert_not_awaited()
        event = self.event("爱丽丝，上号后帮我做一把石镐给我")
        req = self.request(event)
        await self.plugin.extend_request(event, req)
        tool = req.func_tool.get_tool(m.SESSION)
        self.assertIn("已加入待办", await self.invoke(tool, event, action="connect"))
        await self.invoke(tool, event, action="connect")
        engine.start.assert_awaited_once()
        self.assertEqual([r["step"]["op"] for r in svc.goals.rows], ["obtain", "give"])
        self.assertTrue(svc.goals.rows[0]["step"]["fresh"])
        self.ctx.llm_generate.assert_not_called()
        engine.desired = False

    async def test_qq_explicit_offline_queue_does_not_join_or_lose_the_player_target(self):
        m = self.m
        event = self.event("加入待办 备齐16根火把")
        self.approve(event)
        svc = self.plugin.service
        svc.engine.active = svc.engine.desired = False
        req = self.request(event)
        await self.plugin.extend_request(event, req)
        result = await self.invoke(req.func_tool.get_tool(m.ACTION), event, action="queue obtain torch 1")
        self.assertIn("已加入待办", result)
        self.assertFalse(svc.engine.desired)
        self.assertEqual(svc.goals.rows[0]["step"]["count"], 16)
        self.assertEqual(svc.goals.rows[0]["status"], "paused")

    async def test_qq_agent_queues_and_queries_without_replacing_work(self):
        m = self.m
        event = self.event("忙完帮我准备一把石镐，再弄16根火把")
        self.approve(event)
        service = self.plugin.service
        request = self.request(event)
        await self.plugin.extend_request(event, request)
        reply = await self.invoke(
            request.func_tool.get_tool(m.ACTION),
            event,
            action="queue obtain stone_pickaxe 1 -> obtain torch 16",
        )
        self.assertIn("已加入待办", reply)
        self.assertEqual([r["step"]["item"] for r in service.goals.rows], ["stone_pickaxe", "torch"])
        question = self.event("我的待办还有什么")
        req = self.request(question)
        await self.plugin.extend_request(question, req)
        view = await self.invoke(req.func_tool.get_tool(m.QUERY), question, query="tasks")
        self.assertIn("火把", view)
        self.assertIn("#2", view)
        self.assertIn("待办", req.system_prompt)
        self.assertIsNone(service.job)

    async def test_personal_tool_results_do_not_mirror_even_with_full_chat_relay(self):
        from astrbot.core.message.message_event_result import ResultContentType

        m = self.m
        service = self.plugin.service
        peer = self.approve(self.event("接入"))
        service.rooms.edit(peer.room, "all", "bound", True)
        service.quiet_say = AsyncMock()
        for tool, arg, text in (
            (m.ACTION, {"action": "queue obtain torch 8"}, "把八根火把加入待办"),
            (m.QUERY, {"query": "tasks"}, "还有哪些待办？"),
            (m.QUERY, {"query": "receipts"}, "最近完成了什么任务？"),
            (m.QUERY, {"query": "inventory"}, "身上有面包吗？"),
        ):
            event = self.event(text)
            req = self.request(event)
            await self.plugin.extend_request(event, req)
            event.set_extra(m.MIRROR, (peer.room, peer.uid, service.engine.session, service.route(peer.room)))
            reply = await self.invoke(req.func_tool.get_tool(tool), event, **arg)
            self.assertTrue(reply)
            event.set_result(
                event.plain_result("回答 " + text).set_result_content_type(ResultContentType.LLM_RESULT)
            )
            await self.plugin.after_reply(event)
            await asyncio.gather(*tuple(service.tasks))
        service.quiet_say.assert_awaited_once_with(peer, "回答 身上有面包吗？")

    async def test_each_part_of_composite_plans_is_authorized_before_submission(self):
        m = self.m
        svc = self.plugin.service
        self.approve(self.event("接入"))
        for handler, line, denied in [
            (m.ACTION, "come -> give bread 2", m.ITEMS),
            (m.ACTION, "jump -> guard", m.COMBAT),
            (m.ACTION, "queue obtain torch 12", m.GATHER),
            (m.ACTION, "queue make stick 4", m.BUILD),
            (m.ACTION, "queue obtain iron_ingot 2", m.CRAFT),
            (m.ACTION, "queue make stone_pickaxe 1 -> give stone_pickaxe 1", m.ITEMS),
            (m.ACTION, "collect oak_log 2 -> make stick 4", m.CRAFT),
            (m.GATHER, "tend", m.BUILD),
            (m.CRAFT, "make wooden_pickaxe 1 bench", m.BUILD),
            (m.BUILD, "prepare cabin", m.CRAFT),
            (m.BUILD, "supply camp -> build camp", m.GATHER),
        ]:
            for mode in ["hidden", "disabled", "refused", "changed"]:
                with self.subTest(line=line, denied=denied, mode=mode):
                    ev = self.event("一起去吧")
                    req = self.request(ev, set(m.TOOLS) - ({denied} if mode == "hidden" else set()))
                    await self.plugin.extend_request(ev, req)
                    called = []

                    async def allow(name, *args, deny=denied, policy=mode, records=called):
                        records.append(name)
                        if name == deny:
                            if policy == "changed":
                                await svc.stop()
                            if policy == "refused":
                                return "不可调用"
                        return None

                    with (
                        patch.object(self.manager, "_check_tool_permission", allow),
                        patch.object(self.manager.get_func(denied), "active", mode != "disabled"),
                    ):
                        reply = await self.invoke(req.func_tool.get_tool(handler), ev, action=line)
                    self.assertRegex(reply, "没有授权|已失效")
                    self.assertFalse(svc.job)
                    if mode in ("changed", "refused"):
                        self.assertIn(denied, called)
        self.assertFalse(any(call.args[0] == "action" for call in svc.engine.rpc.await_args_list))

    async def test_admin_tool_without_confirmation_respects_grant_preview_and_lists(self):
        svc = self.plugin.service
        svc.cfg = replace(svc.cfg, allow_commands=True, command_types="time,fill")
        self.assertFalse(svc.cfg.confirm_commands)
        name = self.m.PROPOSE
        for preview in (True, False):
            ev = self.event("请预览一下调白天的指令" if preview else "把时间调到白天")
            ev.role = "admin"
            self.approve(ev, bind=False)
            req = self.request(ev, {name})
            await self.plugin.extend_request(ev, req)
            tool = req.func_tool.get_tool(name)
            self.assertIn("白名单", await self.invoke(tool, ev, command="weather clear"))
            self.assertIn("没有授权", await self.invoke(tool, ev, command="fill 1 64 2 2 64 2 stone keep"))
            svc.engine.rpc.assert_not_called()
            kwargs = {"preview": True} if preview else {}
            result = await self.invoke(tool, ev, command="/time set day", **kwargs)
            if preview:
                self.assertIn("尚未执行", result)
                self.assertFalse(svc.job)
                svc.engine.rpc.assert_not_called()
            else:
                self.assertIn("已提交", result)
                self.assertEqual(svc.job.actions, [{"op": "command", "text": "time set day"}])
                self.assertTrue(svc.engine.rpc.await_args.kwargs["admin"])
                await self.invoke(tool, ev, command="time set night")
                svc.engine.rpc.assert_awaited_once()
        ev = self.event("请把时间调到白天")
        req = self.request(ev, {name})
        await self.plugin.extend_request(ev, req)
        self.assertTrue(not req.func_tool or not req.func_tool.get_tool(name))

    async def test_proposal_grammar_and_approval_remain_separate(self):
        m = self.m
        ev = self.event("请把天调亮")
        ev.role = "admin"
        self.approve(ev)
        svc = self.plugin.service
        svc.cfg = replace(svc.cfg, allow_commands=True, confirm_commands=True, command_types="time,fill")
        req = self.request(ev, {m.PROPOSE})
        await self.plugin.extend_request(ev, req)
        tool = req.func_tool.get_tool(m.PROPOSE)
        for line in ["/", "////", "  ", "cmd time set day"]:
            answer = await self.invoke(tool, ev, command=line)
            self.assertRegex(answer, "无效|为空|白名单")
            self.assertFalse(svc.proposals)
        self.assertIn("没有授权", await self.invoke(tool, ev, command="/fill 1 64 2 2 64 2 stone keep"))
        self.assertIn("尚未执行", await self.invoke(tool, ev, command="time set day"))
        self.assertTrue(svc.proposals)
        self.assertFalse(svc.job)
        svc.engine.rpc.assert_not_called()

    async def test_native_tool_recipe_followup_rechecks_and_does_not_create_a_job(self):
        event = self.event("我想做八块木板，还差什么？")
        peer = self.approve(event)
        svc = self.plugin.service
        svc.engine.rpc = AsyncMock(
            side_effect=[
                {"table": False, "missing": {"logs": 2}, "ready": False, "summary": []},
                {"table": False, "missing": {}, "ready": True, "summary": [["birch_planks", 8]]},
            ]
        )
        await self.plugin.extend_request(event, self.request(event))
        self.assertIn("logs ×2", await self.plugin.minepartner_query(event, "needs planks 8"))
        follow = self.event("现在呢，够了吗？")
        req = self.request(follow)
        await self.plugin.extend_request(follow, req)
        self.assertIn("needs planks 8", req.system_prompt)
        self.assertIn("birch_planks ×8", await self.plugin.minepartner_query(follow, "材料够了吗"))
        self.assertEqual(svc.engine.rpc.await_count, 2)
        self.assertEqual(svc.companion.recent_recipe(peer)["count"], 8)
        self.assertIsNone(svc.job)

    async def test_async_query_cannot_outlive_stop(self):
        ev = self.event("看看背包")
        self.approve(ev)
        svc = self.plugin.service
        gate = asyncio.Event()

        async def rpc(method, **kwargs):
            if method == "query":
                await gate.wait()
                return {"diamond": 3}

        svc.engine.rpc = rpc
        await self.plugin.extend_request(ev, self.request(ev))
        pending = asyncio.create_task(self.plugin.minepartner_query(ev, "inventory"))
        await asyncio.sleep(0)
        await svc.stop()
        gate.set()
        self.assertIn("失效", await pending)
        self.assertIn("失效", await self.plugin.minepartner_action(ev, "guard"))
        self.assertIsNone(svc.job)

    async def test_invalid_login_keeps_view_available_and_blocks_start_until_repaired(self):
        from astrbot.api import AstrBotConfig

        home = Path(self.cfg.config_path).parent / "recovery"
        home.mkdir()
        cfg = AstrBotConfig(str(home / "settings.json"), schema=self.cfg.schema)
        cfg.update({"username": "爱丽丝", "alias": "爱丽丝", "auto_connect": True})
        with patch.object(self.m.StarTools, "get_data_dir", return_value=home):
            bot = self.m.MinePartner(self.ctx, cfg)
            await bot.initialize()
        self.addAsyncCleanup(bot.terminate)
        panel = bot.panel
        self.assertIn("额外呼唤名", panel.state()["login_error"])
        self.assertFalse(panel.state()["desired"])
        with self.assertRaisesRegex(self.m.Refused, "额外呼唤名"):
            await panel.control({"op": "connect", "revision": panel.revision})
        self.assertIsNone(bot.service.engine.proc)
        await panel.control(
            {
                "op": "save",
                "revision": panel.revision,
                "settings": {"username": "Alice", "auto_connect": False},
            }
        )
        self.assertEqual(panel.settings()["settings"]["alias"], "爱丽丝")
        self.assertFalse(panel.state()["login_error"])
        self.assertFalse(panel.state()["desired"])
        self.ctx.llm_generate.assert_not_called()

    async def test_view_bridge(self):
        from astrbot.api.web import PluginRequest, bind_request_context
        from starlette.requests import Request

        self.assertEqual(len(self.ctx.registered_web_apis), 5)
        self.plugin.service.note("progress", "备齐 torch · 4/8", goal=18, trace="Tabcdef")
        for params, count in [
            (b"goal=18&trace=Tabcdef&kind=progress", 1),
            (b"goal=19", 0),
            (b"limit=0", None),
        ]:
            req = Request(
                {"type": "http", "method": "GET", "path": "/history", "headers": [], "query_string": params}
            )
            with bind_request_context(PluginRequest(req)):
                result = json.loads((await self.plugin.get_history()).body)
            if count is None:
                self.assertEqual(result["status"], "error")
            else:
                self.assertEqual(result["data"]["counts"]["total"], count)
        for params, expected in [(b"", 7), (b"days=90", 90), (b"days=0", 0), (b"days=-1", 0)]:
            req = Request(
                {"type": "http", "method": "GET", "path": "/usage", "headers": [], "query_string": params}
            )
            with bind_request_context(PluginRequest(req)):
                usage = json.loads((await self.plugin.get_usage()).body)
            if expected:
                self.assertEqual(usage["data"]["days"], expected)
                self.assertEqual(usage["data"]["rows"], [])
            else:
                self.assertEqual(usage["status"], "error")
        resp = await self.plugin.get_state()
        data = json.loads(resp.body)["data"]
        self.assertFalse(data["state"]["online"])

        settings = {
            "alias": "方灯",
            "max_calls_hour": -1,
            "scene_calls_hour": -1,
            "history_lines": 250,
            "max_reply_tokens": 16384,
            "memory_minutes": 10080,
            "followup_seconds": 900,
            "followup_turns": 99,
        }

        async def receive():
            payload = {"op": "save", "revision": data["revision"], "settings": settings}
            return {"type": "http.request", "body": json.dumps(payload).encode()}

        req = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/control",
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
            },
            receive,
        )
        with bind_request_context(PluginRequest(req)):
            response = await self.plugin.control()
        self.assertEqual(json.loads(response.body)["status"], "ok")
        saved = json.loads(Path(self.cfg.config_path).read_text("utf-8-sig"))
        self.assertEqual({k: saved[k] for k in settings}, settings)
        self.assertEqual(self.plugin.panel.state()["usage"]["limit"], -1)
        self.assertEqual(self.plugin.service.journal.capacity, 250)
        await self.plugin.terminate()
        self.assertFalse(self.ctx.registered_web_apis)
        self.assertFalse(self.plugin.service.engine.tasks)
