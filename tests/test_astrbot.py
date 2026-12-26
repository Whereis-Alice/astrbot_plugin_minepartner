"""Opt-in contract tests using the real AstrBot SDK. No bot lifecycle or network adapter."""

from __future__ import annotations

import importlib
import importlib.metadata
import json
import os
import sys
import tempfile
import unittest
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

    async def test_injection(self):
        event = self.event("我背包里有什么")
        p = self.m.Peer.of(event)
        svc = self.plugin.service
        svc.rooms.request(p)
        svc.rooms.approve(p.room)
        code = svc.rooms.issue(p, "Alex", "a" * 32)
        svc.rooms.confirm(p, code)
        engine = svc.engine
        engine.active = True
        engine.state = {"online": True, "name": "Scout", "pos": [0, 64, 0], "inventory": {"bread": 2}}
        req = self.m.ProviderRequest(prompt="看背包", system_prompt="原有人设")
        await self.plugin.extend_request(event, req)
        self.assertTrue(req.system_prompt.startswith("原有人设"))
        self.assertIn("Alex", req.system_prompt)
        self.assertIn("bread", req.system_prompt)
        tool = req.func_tool.get_tool("minepartner_action")
        self.assertIsNotNone(tool)
        self.assertIn("Scout", await tool.handler(event, action="status"))
        self.assertIn("失效", await tool.handler(self.event("伪造"), action="status"))
        await self.plugin.extend_request(event, req)
        self.assertEqual(len(req.func_tool.tools), 1)
        svc.engine.active = False

    async def test_view_bridge(self):
        from astrbot.api.web import PluginRequest, bind_request_context
        from starlette.requests import Request

        self.assertEqual(len(self.ctx.registered_web_apis), 3)
        resp = await self.plugin.get_state()
        data = json.loads(resp.body)["data"]
        self.assertFalse(data["state"]["online"])

        async def receive():
            payload = {"op": "save", "revision": data["revision"], "settings": {"alias": "方灯"}}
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
        self.assertEqual(json.loads(Path(self.cfg.config_path).read_text("utf-8-sig"))["alias"], "方灯")
        await self.plugin.terminate()
        self.assertFalse(self.ctx.registered_web_apis)
        self.assertFalse(self.plugin.service.engine.tasks)
