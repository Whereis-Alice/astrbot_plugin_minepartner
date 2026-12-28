"""Optional integration tests using an installed AstrBot and a local WorldTree checkout.

Use unittest discover with MINEPARTNER_WORLDTREE_TEST=1 and place the directory
containing astrbot_plugin_worldtree_lore on PYTHONPATH. No network or live library.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from minepartner.brain import StaleTurn
from minepartner.rooms import Peer
from minepartner.service import Service
from minepartner.settings import Settings
from minepartner.worldtree import PLUGIN, LoreTurn, game_event

if __package__:
    from .test_core import GROUP, STATE, UUID, Context, StubEngine, bind
else:
    from test_core import GROUP, STATE, UUID, Context, StubEngine, bind


class TestEvent(unittest.TestCase):
    def test_server_player_and_channel_namespaces(self):
        cfg = Settings(host="server.invalid")
        events = [
            game_event(cfg, GROUP, None, "game", "hi"),
            game_event(cfg, GROUP, None, "visitor", "hi"),
            game_event(cfg, replace(GROUP, private=True), None, "visitor", "hi"),
            game_event(replace(cfg, port=30000), GROUP, None, "visitor", "hi"),
            game_event(cfg, replace(GROUP, uid="other"), None, "visitor", "hi"),
            game_event(cfg, GROUP, None, "autonomy", "hi"),
        ]
        self.assertEqual(len({e.unified_msg_origin for e in events}), len(events))
        for e in events:
            self.assertFalse(e.get_group_id() or e.is_admin())
            self.assertNotIn(cfg.host, e.unified_msg_origin)
            self.assertNotIn(GROUP.uid, e.unified_msg_origin)
        self.assertEqual(events[0].get_sender_name(), "")


@unittest.skipUnless(
    os.environ.get("MINEPARTNER_WORLDTREE_TEST") == "1", "requires WorldTree Lore and AstrBot"
)
class WorldTreeContract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from astrbot_plugin_worldtree_lore.main import WorldTreeLorePlugin

        class Config(dict):
            def save_config(self):
                pass

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Settings(alias="爱丽丝", chat_provider="actor", plan_provider="planner")
        self.ctx = ctx = Context()
        self.host = {"plugin_set": ["*"], "disabled_plugins": []}
        ctx.get_config = lambda umo: self.host
        ctx.get_provider_by_id = lambda name: (
            SimpleNamespace(text_chat=AsyncMock()) if name == "chosen" else None
        )
        ctx.register_web_api = Mock()
        self.tree = tree = WorldTreeLorePlugin(ctx, Config(enable_model_switch=True))
        self.meta = SimpleNamespace(activated=True, initialized=True, star_cls=tree, version="v1.8.0")
        ctx.get_registered_star = lambda name: self.meta if name == PLUGIN else None
        tree.library.create(
            {"template": "resident", "name": "背景", "content": "露营地-{user_name}-{user_id}"}
        )
        tree.library.create(
            {
                "name": "旅伴",
                "template": "character",
                "content": "森林歌手",
                "keywords": ["爱丽丝"],
                "provider": "chosen",
                "model": "story-model",
                "times": 1,
            }
        )
        tree.library.create(
            {"name": "抽签", "content": "萤火虫", "keywords": ["爱丽丝"], "probability": 0.5, "times": 1}
        )
        for i, scope in enumerate(["admin", "user:user1", "group:group1", "session:" + GROUP.umo]):
            tree.library.create(
                {"template": "resident", "name": f"私人{i}", "content": "禁止越界", "scope": [scope]}
            )
        ctx.respond("我在呀")
        self.s = Service(ctx, self.cfg, Path(folder.name), AsyncMock(), StubEngine)
        await self.s.initialize()
        self.addAsyncCleanup(self.s.shutdown)
        self.link = bind(self.s.rooms)
        self.brain = self.s.brain
        self.adapter = self.brain.worldtree

    def request(self):
        return self.ctx.llm_generate.await_args.kwargs

    @staticmethod
    def lore(req):
        return "\n".join(p.text for p in req.get("extra_user_content_parts", []))

    async def test_full_route_calls_hooks_once_preserves_original_and_native_channels(self):
        with patch("astrbot_plugin_worldtree_lore.worldtree.models.random.random", return_value=0.1) as roll:
            for text in ("爱丽丝，在吗", "现在呢"):
                self.s.game_chat({"player": "Alex", "uuid": UUID, "text": text})
            while self.s.tasks:
                await asyncio.gather(*list(self.s.tasks))
                await asyncio.sleep(0)
            roll.assert_called_once()
        self.ctx.llm_generate.assert_awaited_once()
        r = self.request()
        self.assertEqual(json.loads(r["prompt"])["当前请求"], "在吗，现在呢")
        self.assertIn("森林歌手", r["system_prompt"])
        self.assertTrue(r["system_prompt"].startswith(self.ctx.prompt))
        self.assertIn("露营地-Alex-mc_", self.lore(r))
        self.assertIn("萤火虫", self.lore(r))
        self.assertNotIn("禁止越界", str(r))
        self.assertNotIn(GROUP.uid, self.lore(r))
        self.assertNotIn(UUID.replace("-", ""), self.lore(r))
        self.assertEqual((r["chat_provider_id"], r.get("model")), ("chosen", "story-model"))
        self.assertEqual(self.s.ledger.report(1)["rows"][0]["model"], "story-model")
        self.assertEqual(self.adapter.overrides, 1)
        self.assertIn("我在呀", str(self.s.engine.sent))
        self.assertNotIn("森林歌手", str(self.s.journal.lines))
        await self.brain.think(GROUP, STATE, "接着聊", "chat")
        self.assertNotIn("森林歌手", self.request()["system_prompt"])
        self.assertNotIn("萤火虫", self.lore(self.request()))
        self.assertEqual(self.request()["chat_provider_id"], "actor")

    async def test_real_sdk_forwards_both_channels_and_model(self):
        from astrbot.core.star.context import Context as SDK
        from astrbot.core.star.context import Provider

        target = Mock(spec=Provider)
        target.text_chat = AsyncMock(return_value=SimpleNamespace(role="assistant", completion_text="在呢"))
        router = SimpleNamespace(get_provider_by_id=AsyncMock(return_value=target))
        self.ctx.provider_manager = router
        self.ctx.llm_generate = SDK.llm_generate.__get__(self.ctx)
        await self.brain.think(GROUP, STATE, "在吗", "chat", spoken="爱丽丝，在吗")
        router.get_provider_by_id.assert_awaited_once_with("chosen")
        kw = target.text_chat.await_args.kwargs
        self.assertIn("森林歌手", kw["system_prompt"])
        self.assertIn("露营地", self.lore(kw))
        self.assertEqual(kw["model"], "story-model")
        self.assertIsNone(kw["func_tool"])

    async def test_provider_disappears_between_hooks_keeps_lore_without_wrong_model(self):
        self.ctx.get_provider_by_id = Mock(side_effect=[SimpleNamespace(text_chat=AsyncMock()), None])
        await self.brain.think(GROUP, STATE, "爱丽丝", "chat")
        kw = self.request()
        self.assertEqual(kw["chat_provider_id"], "actor")
        self.assertNotIn("model", kw)
        self.assertIn("森林歌手", kw["system_prompt"])
        self.assertIn("露营地", self.lore(kw))

    async def test_context_only_visitor_and_no_shared_qq_or_player_scope(self):
        self.brain.cfg = replace(self.cfg, worldtree_mode="context")
        guest = Peer("@mc-chat/someone", "", "minecraft", "someone", "Maple", False)
        await self.brain.think(guest, STATE, "你好", "visitor", spoken="爱丽丝 你好")
        r = self.request()
        self.assertIn("森林歌手", r["system_prompt"])
        self.assertIn("Maple-mc_", self.lore(r))
        self.assertNotIn("禁止越界", str(r))
        self.assertNotIn("model", r)
        self.assertEqual(r["chat_provider_id"], "actor")
        self.brain.cfg = replace(self.cfg, worldtree_visitors=False)
        await self.brain.think(guest, STATE, "再试", "visitor", spoken="爱丽丝 再试")
        self.assertNotIn("extra_user_content_parts", self.request())
        self.assertEqual(self.adapter.turns, 1)
        self.assertEqual(self.adapter.overrides, 0)
        self.brain.cfg = replace(self.cfg, worldtree_mode="off")
        await self.brain.think(GROUP, STATE, "爱丽丝", "chat")
        self.assertNotIn("extra_user_content_parts", self.request())
        self.assertEqual(self.adapter.status(self.brain.cfg)["state"], "off")

    async def test_retry_is_one_activation_and_edit_or_reload_never_replays_cached_lore(self):
        turn = LoreTurn()
        for role in ("plan", "replan"):
            r = await self.adapter.prepare(self.cfg, GROUP, self.link, role, "爱丽丝，来我这", turn)
            self.assertIn("森林歌手", r.system)
        self.assertEqual((self.adapter.turns, self.adapter.reused), (1, 1))
        self.tree.library.create({"template": "resident", "name": "新条目", "content": "新正文"})
        stale = await self.adapter.prepare(self.cfg, GROUP, self.link, "replan", "爱丽丝", turn)
        self.assertFalse(stale.system or stale.parts or stale.provider)
        self.assertEqual(self.adapter.turns, 1)
        self.meta.activated = False
        self.assertEqual(self.adapter.status(self.cfg)["state"], "disabled")
        self.meta.activated = True
        self.host["plugin_set"] = []
        self.assertEqual(self.adapter.status(self.cfg)["state"], "excluded")
        self.host.update(plugin_set=["*"], disabled_plugins=[PLUGIN])
        self.assertEqual(self.adapter.status(self.cfg)["state"], "excluded")
        self.host.clear()
        self.meta.initialized = False
        self.assertEqual(self.adapter.status(self.cfg)["state"], "loading")
        self.meta = None
        self.assertEqual(self.adapter.status(self.cfg)["state"], "missing")

    async def test_fail_open_and_do_not_revive_obsolete_reply(self):
        with patch.object(self.tree, "on_llm_request", AsyncMock(side_effect=RuntimeError("PRIVATE"))):
            await self.brain.think(GROUP, STATE, "爱丽丝", "chat")
            self.assertNotIn("extra_user_content_parts", self.request())
            self.assertEqual(self.request()["chat_provider_id"], "actor")
            self.assertEqual(self.adapter.errors, 1)
            self.assertNotIn("PRIVATE", str(self.adapter.status(self.cfg)))

        async def reload(**kwargs):
            self.meta.activated = False
            return SimpleNamespace(role="assistant", completion_text="旧的回复")

        self.ctx.llm_generate.side_effect = reload
        with self.assertRaises(StaleTurn):
            await self.brain.think(GROUP, STATE, "测试", "chat")

    async def test_every_non_native_role_and_disabled_model_switch(self):
        self.tree._config["enable_model_switch"] = False
        for role in ("chat", "scene", "autonomy", "command", "lines", "build", "game", "plan", "replan"):
            with self.subTest(role=role):
                await self.brain._complete(GROUP, STATE, "" if role == "lines" else "爱丽丝", role)
                r = self.request()
                self.assertIn("露营地", self.lore(r))
                self.assertNotIn("禁止越界", str(r))
                self.assertNotIn("model", r)
                self.assertNotEqual(r["chat_provider_id"], "chosen")
        self.assertEqual(self.adapter.injected, 9)
