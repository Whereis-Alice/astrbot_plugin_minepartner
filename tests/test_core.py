"""Model, identity and permission boundaries. No platform or external API traffic."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from minepartner.brain import Brain
from minepartner.dashboard import Dashboard
from minepartner.engine import Engine
from minepartner.intent import command, decode, design, local, validate
from minepartner.rooms import Journal, Peer, Rooms
from minepartner.service import Service
from minepartner.settings import Refused, Settings, clean

UUID = "abcdeabc-1234-1234-abcd-123456789abc"
GROUP = Peer('["bot","group","group1"]', "bot:GroupMessage:group1", "aiocqhttp", "user1", "小树", False)
OTHER = replace(GROUP, uid="user2", name="小荷")
PRIVATE = Peer('["bot","dm","user1"]', "bot:FriendMessage:user1", "aiocqhttp", "user1", "小树", True)
ADMIN = replace(GROUP, admin=True)
STATE = {
    "name": "Scout",
    "online": True,
    "pos": [1, 64, 2],
    "players": ["Alex"],
    "dimension": "overworld",
    "hp": 20,
    "food": 19,
    "time": "白天",
}


class Context:
    def __init__(self):
        self.prompt = "你是和玩家一起长大的小树精。"
        persona = {"name": "树精", "prompt": self.prompt}
        self.persona_manager = SimpleNamespace(
            resolve_selected_persona=AsyncMock(return_value=("树精", persona, False)),
            get_persona_v3_by_id=lambda x: persona if x == "树精" else None,
            personas_v3=[persona],
        )
        self.get_current_chat_provider_id = AsyncMock(return_value="default-provider")
        self.get_all_providers = lambda: [
            SimpleNamespace(meta=lambda: SimpleNamespace(id="planner", key="secret"))
        ]
        self.respond('{"say":"跟上啦","actions":[{"op":"follow"}]}')

    def respond(self, text):
        self.llm_generate = AsyncMock(
            return_value=SimpleNamespace(
                role="assistant", completion_text=text, usage=SimpleNamespace(total=73)
            )
        )


class StubEngine:
    def __init__(self, cfg, home, receive):
        self.cfg, self.home, self.receive = cfg, home, receive
        self.state = dict(STATE)
        self.active = self.desired = True
        self.connecting = False
        self.session = 1
        self.runner = None
        self.relay_secret = ""
        self.sent = []
        self.action_fence = 0
        self.action_latest = 0

    @property
    def online(self):
        return self.active and self.state["online"]

    async def initialize(self, **kwargs):
        pass

    async def shutdown(self):
        self.active = self.desired = False

    async def disconnect(self):
        await self.shutdown()
        await self.receive("end", {})

    def status(self):
        return {"state": self.state}

    async def rpc(self, method, *, timeout=6, _guard=None, **kw):
        if _guard and not _guard():
            raise Refused("revoked")
        self.sent.append((method, kw))
        if method == "query":
            if kw["op"] == "locatePlayer":
                return {"name": "Alex", "uuid": UUID}
            if kw["op"] == "inventory":
                return {"bread": 2}
        if method == "action":
            return {"accepted": kw["id"]}
        return True

    def invalidate_actions(self, ticket):
        self.action_fence = max(self.action_fence, ticket)

    async def submit_action(self, ticket, **kw):
        if ticket <= max(self.action_fence, self.action_latest):
            raise Refused("stale")
        self.action_latest = ticket
        self.sent.append(("action", kw))
        return True


class FakeConfig(dict):
    async def save_config_async(self, replace_config):
        self.update(replace_config)
        return True


def bind(rooms, peer=GROUP):
    if peer.room not in rooms.rooms:
        rooms.request(peer)
        rooms.approve(peer.room)
    code = rooms.issue(peer, "Alex", UUID)
    return rooms.confirm(peer, code)


class ConfigTests(unittest.TestCase):
    def test_schema_covers_all_defaults(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "_conf_schema.json").read_text("utf8"))
        self.assertEqual({k: v["default"] for k, v in schema.items()}, asdict(Settings()))
        self.assertFalse(Settings().auto_connect)
        self.assertEqual(Settings().engine()["commands"], [])

    def test_settings(self):
        for host in ["home.lan", "127.0.0.1", "::1", "my.private-server.example"]:
            self.assertEqual(Settings.from_dict({"host": host}).host, host)
        for field, val in [
            ("port", 0),
            ("port", True),
            ("host", "https://example.org:12"),
            ("username", "bad/name"),
            ("auth", "none"),
            ("version", "foo"),
            ("max_calls_hour", 900),
            ("command_types", "stop"),
            ("alias", " "),
            ("transport", "custom"),
        ]:
            with self.subTest(field=field), self.assertRaises(Refused):
                Settings.from_dict({field: val})

    def test_invalid_plans(self):
        for actions in [
            [],
            [None],
            [{"op": []}],
            [{"op": "command", "text": "op x"}],
            [{"op": "stay"}] * 2,
            [{"op": "follow", "player": "Scout"}],
            [{"op": "go", "pos": [999, 64, 2]}],
            [{"op": "take", "item": "torch"}],
            [{"op": "craft", "item": "stick", "count": True}],
            [{"op": "return", "name": "home"}],
            [{"op": "build", "name": "bad"}],
            [{"op": "mine;"}],
            [{"op": "wave"}] * 9,
        ]:
            with self.subTest(actions=actions), self.assertRaises(Refused):
                validate(actions, Settings(), STATE, "Alex")
        with self.assertRaises(Refused):
            validate([local("挖3块石头")], Settings(allow_dig=False), STATE)
        with self.assertRaises(Refused):
            validate([local("盖房子")], Settings(allow_build=False), STATE)
        for value in ["null", '{"actions":"go"}', '{"say":[]}', "not json"]:
            with self.assertRaises(Refused):
                decode(value)

    def test_parser(self):
        for text, op in [
            ("跟着我", "follow"),
            ("别跟了！", "stop"),
            ("保护我", "guard"),
            ("来我这", "come"),
            ("采集 3 块原木", "collect"),
            ("合成 4 根木棍", "craft"),
            ("前往 5 64 -12", "go"),
            ("回家", "return"),
            ("放置不了", ""),
            ("别挖石头", ""),
            ("别跟我走", ""),
        ]:
            self.assertEqual((local(text) or {}).get("op", ""), op)
        self.assertEqual(
            validate([local("给我2个苹果")], Settings(), STATE, "Alex")[0],
            {"op": "give", "item": "apple", "player": "Alex", "count": 2},
        )
        self.assertEqual(
            validate([local("回家")], Settings(), STATE, marks={"家": STATE})[0]["pos"], [1, 64, 2]
        )

    def test_safe_template(self):
        c = Settings(allow_commands=True)
        self.assertEqual(command("/time set day", c, True), "time set day")
        for text, admin in [
            ("time set day", False),
            ("weather clear\nop x", True),
            ("tp @s Alex", True),
            ("execute run time set day", True),
            ("time set day;stop", True),
        ]:
            with self.assertRaises(Refused):
                command(text, c, admin)
        build = Settings(allow_commands=True, command_types="fill,setblock")
        line = "fill -2 65 1 3 65 4 oak_planks keep"
        self.assertEqual(command("/" + line, build, True), line)
        for text in [
            "fill -2 64 1 3 65 100 oak_log keep",
            "setblock 1 65 2 stone",
            "setblock 1 65 2 tnt keep",
            "op Alex",
            "",
        ]:
            with self.assertRaises(Refused):
                command(text, build, True)
        with self.assertRaises(Refused):
            command(line, build, False)
        with self.assertRaises(Refused):
            command(line, replace(build, allow_build=False), True)
        self.assertNotIn("[CQ:", clean("[CQ:at,qq=all]\nhello"))

    def test_blueprint(self):
        bp = {"palette": {"A": "橡木"}, "layers": [["AA", "A."]]}
        self.assertEqual(design(bp, 4)["palette"]["A"], "oak_log")
        for layers in [[["AA", "A"]], [["X"]], [["A"]] * 7, [["..."]], [["AAAAA"]]]:
            with self.assertRaises(Refused):
                design({**bp, "layers": layers}, 4)

    def test_platforms(self):
        for plat in ("aiocqhttp", "qq_official", "qq_official_webhook", "webchat"):
            event = SimpleNamespace(
                get_platform_name=lambda p=plat: p,
                get_sender_id=lambda: "uid",
                get_group_id=lambda: "gid",
                is_private_chat=lambda: False,
                get_self_id=lambda: "bot",
                get_sender_name=lambda: "nick",
                get_platform_id=lambda: "one",
                is_admin=lambda: False,
                unified_msg_origin="one:GroupMessage:uid_gid",
            )
            peer = Peer.of(event)
            if plat == "webchat":
                self.assertIsNone(peer)
            else:
                self.assertEqual(json.loads(peer.room), ["one", "group", "gid"])
                self.assertTrue(peer.umo.endswith("uid_gid"))


class RoomTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "rooms.json"
        self.r = Rooms(self.path, "A")
        await self.r.load()
        bind(self.r)

    async def test_immutable_identity(self):
        code = self.r.issue(OTHER, "Alex", UUID)
        with self.assertRaises(Refused):
            self.r.confirm(OTHER, code)
        self.assertEqual(self.r.by_uuid(GROUP.room, UUID).uid, GROUP.uid)
        code = self.r.issue(OTHER, "Lily", "f" * 32)
        for _ in range(4):
            with self.assertRaises(Refused):
                self.r.confirm(OTHER, "wrong")
        with self.assertRaises(Refused):
            self.r.confirm(OTHER, code)
        self.r.issue(OTHER, "Lily", "f" * 32)
        link, code, _, tries = self.r.challenges[OTHER.room, OTHER.uid]
        self.r.challenges[OTHER.room, OTHER.uid] = (link, code, time.monotonic() - 1, tries)
        with self.assertRaises(Refused):
            self.r.confirm(OTHER, code)

    async def test_room_namespace(self):
        bind(self.r, PRIVATE)
        await self.r.save()
        other = Rooms(self.path, "B")
        await other.load()
        self.assertFalse(other.rooms)
        await other.save()
        same = Rooms(self.path, "A")
        await same.load()
        self.assertEqual(same.link(GROUP).player, "Alex")
        self.assertEqual(same.link(PRIVATE).player, "Alex")
        other = replace(GROUP, room='["bot","group","group2"]')
        self.r.request(other)
        with self.assertRaises(Refused):
            self.r.approve(other.room)
        self.r.edit(GROUP.room, "prefix", "admin", False)
        self.r.approve(other.room)
        with self.assertRaises(Refused):
            self.r.edit(GROUP.room, "all", "all", True)

    async def test_private_exclusivity(self):
        bind(self.r, PRIVATE)
        with self.assertRaises(Refused):
            bind(self.r, replace(PRIVATE, room='["bot2","dm","different"]', uid="different"))

    async def test_bounded_journal(self):
        j = Journal()
        for i in range(120):
            j.remember("x", "MC", "Alex", str(i))
        self.assertEqual(len(j.recent("x", 200, 5)), 100)
        self.assertEqual(j.recent("x", 0, 5), [])
        self.assertEqual(j.recent("y", 1, 5), [])
        self.assertTrue(j.once(("a",)))
        self.assertFalse(j.once(("a",)))
        self.assertTrue(j.allow(("x",), 1, 5))
        self.assertFalse(j.allow(("x",), 1, 5))


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.ctx = Context()
        self.send = AsyncMock(return_value=True)
        self.cfg = Settings(
            plan_provider="planner",
            chat_provider="actor",
            build_provider="builder",
            replan_provider="repair",
            allow_commands=True,
        )
        self.s = Service(self.ctx, self.cfg, self.home, self.send, StubEngine)
        await self.s.initialize()
        self.addAsyncCleanup(self.s.shutdown)
        bind(self.s.rooms)

    async def drain(self):
        for _ in range(10):
            if not self.s.tasks:
                return
            await asyncio.gather(*list(self.s.tasks))
        self.fail("unbounded background task")

    async def test_persona_lines_are_opt_in_scoped_and_offline(self):
        lines = {
            "follow": "小树跟上啦",
            "guard": "我会守护你",
            "danger": "快躲开",
            "defend": "当心",
            "lost": "我在这等你",
            "found": "找到你了",
        }
        self.ctx.respond(json.dumps(lines))
        self.s.journal.remember(GROUP.room, "MC", "Alex", "绝不发送的聊天内容")
        result = await self.s.qq(GROUP, "/mp 台词 开启", "start")
        self.assertIn("已准备", result[1])
        call = self.ctx.llm_generate.await_args.kwargs
        self.assertIn(self.ctx.prompt, call["system_prompt"])
        self.assertEqual(call["chat_provider_id"], "actor")
        self.assertNotIn("绝不发送", call["prompt"])
        self.assertNotIn("Alex", call["prompt"])
        self.assertFalse(self.s.engine.sent)
        await self.s.qq(GROUP, "/mp lines on", "again")
        result = await self.s.qq(GROUP, "/mp 跟着我", "follow")
        self.assertIn(lines["follow"], result[1])
        self.assertEqual(self.s.engine.sent[-1][1]["text"], result[1])
        self.assertNotIn("to", self.s.engine.sent[-1][1])
        event = {"kind": "lost", "uuid": UUID, "player": "Alex"}
        await self.s.on_engine("reaction", {**event, "uuid": "b" * 32})
        await self.drain()
        self.send.assert_not_awaited()
        await self.s.on_engine("reaction", event)
        await self.s.on_engine("reaction", event)
        await self.drain()
        self.send.assert_awaited_once_with(GROUP.umo, "[旅伴] " + lines["lost"])
        bind(self.s.rooms, PRIVATE)
        await self.s.stop()
        result = await self.s.qq(PRIVATE, "/mp 跟着我", "other")
        self.assertNotIn(lines["follow"], result[1])
        await self.s.on_engine("reaction", {**event, "kind": "found"})
        await self.drain()
        self.send.assert_awaited_once()
        self.ctx.llm_generate.assert_awaited_once()
        self.assertEqual(self.s.brain.usage()["calls"], {"lines": 1})
        await self.s.qq(GROUP, "/mp 台词 关闭", "off")
        self.assertFalse(self.s.voices)
        self.ctx.respond(json.dumps({**lines, "found": "/op Fake"}))
        with self.assertRaises(Refused):
            await self.s.qq(GROUP, "/mp 台词 开启", "unsafe")
        self.assertFalse(self.s.voices)
        self.ctx.respond(json.dumps(lines))
        await self.s.qq(GROUP, "/mp 台词 开启", "ok")
        self.s.reset(self.s.engine.state)
        self.assertFalse(self.s.voices)

    async def test_local_ignores_llm(self):
        ok, reply, mirror = await self.s.qq(GROUP, "/mp 跟着我", "f")
        self.assertTrue(ok and not mirror and "跟随" in reply)
        self.assertEqual(
            self.s.engine.sent[-1][1]["actions"],
            [{"op": "follow", "player": "Alex", "uuid": UUID.replace("-", "")}],
        )
        await self.s.qq(GROUP, "小方，停下！", "g")
        self.assertIn(("stop", {"hard": True}), self.s.engine.sent)
        self.assertIsNone(self.s.job)
        self.assertEqual(await self.s.qq(GROUP, "mp 跟着我", "f"), (True, "", False))
        self.ctx.llm_generate.assert_not_called()

    async def test_local_sequence_no_llm_and_no_partial_execution(self):
        await self.s.qq(GROUP, "小方，先砍3根原木，然后合成8块木板，再跟着我", "sequence")
        self.assertEqual([s["op"] for s in self.s.job.actions], ["collect", "craft", "follow"])
        self.assertEqual(self.s.job.actions[-1]["player"], "Alex")
        self.assertIn("Alex", await self.s.handle(GROUP, "whoami"))
        for line in ("砍3根原木 -> cmd time set day", "保护 Alex → 急停", "先装备木镐再存入2块石头"):
            with self.subTest(line), self.assertRaises(Refused):
                await self.s.handle(GROUP, line)
        self.assertEqual([k for k, _ in self.s.engine.sent], ["action", "say"])
        self.ctx.llm_generate.assert_not_called()

    async def test_explicit_bind(self):
        self.s.rooms.unlink(GROUP.room, GROUP.uid)
        await self.s.qq(GROUP, "/mp bind Alex", "1")
        method, args = self.s.engine.sent[-1]
        self.assertEqual((method, args["to"]), ("say", "Alex"))
        code = self.s.rooms.challenges[GROUP.room, GROUP.uid][1]
        await self.s.qq(GROUP, "/mp confirm " + code, "2")
        self.assertEqual(self.s.rooms.link(GROUP).nickname, "小树")
        self.assertEqual(self.s.journal.recent(GROUP.room, 10, 5), [])

    async def test_origin_and_direct_messages(self):
        bind(self.s.rooms, PRIVATE)
        self.s.game_chat({"player": "Alex", "uuid": UUID, "text": "森林里有狼"})
        await self.drain()
        self.send.assert_awaited_once_with(GROUP.umo, "[MC] 小树（Alex）：森林里有狼")
        self.send.reset_mock()
        self.s.game_chat({"player": "Lily", "uuid": "e" * 32, "text": "隐私", "private": True})
        self.s.game_chat({"player": "Alex", "uuid": UUID, "text": "跟着我", "private": True})
        await self.drain()
        self.assertTrue(all(c.args[0] == PRIVATE.umo for c in self.send.await_args_list))
        self.assertEqual(self.s.engine.sent[-1][1]["to"], "Alex")
        self.assertFalse(
            any("隐私" in a.text or "跟着我" in a.text for a in self.s.journal.recent(GROUP.room, 20, 5))
        )
        self.s.rooms.edit(PRIVATE.room, "all", "bound", True)
        await self.s.qq(PRIVATE, "我拿到苹果啦", "3")
        await self.drain()
        self.assertEqual(self.s.engine.sent[-1][1]["to"], "Alex")
        self.assertEqual(self.s.engine.sent[-1][1]["uuid"], UUID.replace("-", ""))

    async def test_untrusted_messages(self):
        for line in ["[QQ] hello", "/login hello", "密码: 空白", "[旅伴] foo"]:
            self.s.game_chat({"player": "Alex", "uuid": UUID, "text": line})
        self.s.game_chat({"player": "Alex", "uuid": "", "text": "小方，跟着我"})
        await self.drain()
        self.assertEqual(self.send.await_count, 1)
        self.assertFalse(self.s.engine.sent)
        for line in ("/login a", "/other", "password: private"):
            await self.s.qq(GROUP, line, line)
        self.assertFalse(self.s.engine.sent)
        self.s.game_chat({"player": "Alex", "uuid": UUID, "text": "!mp cmd time set day"})
        await self.drain()
        self.assertNotIn("action", [k for k, _ in self.s.engine.sent])

    async def test_native_tool_and_ownership(self):
        self.assertFalse(self.s.native_context(OTHER, "帮忙采集"))
        self.assertFalse(self.s.native_context(GROUP, "你好吗"))
        self.assertIn("Alex", self.s.native_context(GROUP, "你在矿洞吗"))
        await self.s.native_call(GROUP, "guard", self.s.ticket)
        with self.assertRaises(Refused):
            await self.s.native_call(GROUP, "wave", 0)
        self.s.rooms.edit(GROUP.room, "prefix", "all", True)
        with self.assertRaises(Refused):
            await self.s.handle(OTHER, "go 2 64 2")
        await self.s.handle(OTHER, "stop")
        self.assertIsNone(self.s.owner)

    async def test_resource_scan_and_equipment_are_local_and_authorized(self):
        with self.assertRaises(Refused):
            await self.s.qq(OTHER, "/mp inventory", "unbound")
        with self.assertRaises(Refused):
            await self.s.native_call(GROUP, "dig 2 64 2", self.s.ticket)
        self.s.engine.rpc = AsyncMock(return_value={"blocks": [["oak_log", 2, 64, 5]], "entities": []})
        _, text, _ = await self.s.qq(GROUP, "/mp 侦察", "scan")
        self.assertIn("oak_log 2 64 5", text)
        await self.s.qq(GROUP, "/mp 先整备，再保护我", "gear")
        self.assertEqual([s["op"] for s in self.s.job.actions], ["gear", "guard"])
        self.ctx.llm_generate.assert_not_called()

    async def test_official_pull_fallback(self):
        self.s.rooms.rooms[GROUP.room].platform = "qq_official"
        self.s.game_chat({"player": "Alex", "uuid": UUID, "text": "大家好"})
        await self.drain()
        self.send.assert_not_awaited()
        self.assertIn("大家好", await self.s.handle(GROUP, "log"))

    async def test_llm_split_and_context(self):
        for role, provider in [
            ("chat", "actor"),
            ("plan", "planner"),
            ("replan", "repair"),
            ("build", "builder"),
        ]:
            await self.s.brain.think(GROUP, STATE, "请帮忙", role)
            req = self.ctx.llm_generate.await_args.kwargs
            self.assertEqual(req["chat_provider_id"], provider)
            self.assertIn(self.ctx.prompt, req["system_prompt"])
            self.assertIn("Alex", req["prompt"])
            self.assertNotIn(GROUP.uid, req["prompt"])
            self.assertNotIn(UUID, req["prompt"])
        self.assertEqual(self.s.brain.usage()["tokens"], 4 * 73)
        brain = Brain(self.ctx, replace(self.cfg, max_calls_hour=0), self.s.rooms, self.s.journal)
        with self.assertRaises(Refused):
            await brain.think(GROUP, STATE, "hello", "chat")

    async def test_late_model_cannot_reverse_stop(self):
        started = asyncio.Event()
        done = asyncio.Event()

        async def slow(**kwargs):
            started.set()
            await done.wait()
            return SimpleNamespace(completion_text='{"say":"go","actions":[{"op":"guard"}]}')

        self.ctx.llm_generate = slow
        plan = asyncio.create_task(self.s.handle(GROUP, "plan 请带上装备保护我"))
        await started.wait()
        await self.s.handle(GROUP, "停下")
        done.set()
        self.assertEqual(await plan, "")
        self.assertEqual([p for p in self.s.engine.sent if p[0] != "query"], [("stop", {"hard": True})])

    async def test_action_submission_is_fenced_behind_emergency_stop(self):
        async def receive(event, data):
            pass

        engine = Engine(self.cfg, self.home, receive)
        engine.active = True
        engine.state = {"online": True}
        engine.session = 1

        class Socket:
            def __init__(self):
                self.sent = []

            async def send_str(inner, payload):
                inner.sent.append(json.loads(payload))
                engine.handle({"id": inner.sent[-1]["id"], "result": True})

        socket = engine.socket = Socket()
        await engine.write_lock.acquire()
        stale = asyncio.create_task(
            engine.submit_action(1, id="old", actions=[{"op": "follow"}], admin=False)
        )
        await asyncio.sleep(0)
        engine.invalidate_actions(2)
        engine.write_lock.release()
        with self.assertRaises(Refused):
            await stale
        self.assertEqual(socket.sent, [])
        await engine.submit_action(3, id="new", actions=[{"op": "follow"}], admin=False)
        self.assertEqual(socket.sent[0]["args"]["id"], "new")
        self.assertEqual(engine.waiting, {})

    async def test_commands(self):
        self.ctx.respond('{"actions":[{"op":"command","text":"time set day"}]}')
        with self.assertRaises(Refused):
            await self.s.handle(GROUP, "cmd time set day")
        with self.assertRaises(Refused):
            await self.s.handle(ADMIN, "plan 调成白天")
        text = await self.s.handle(ADMIN, "suggest 调成白天")
        self.assertIn("/time set day", text)
        code = self.s.proposals[GROUP.room, GROUP.uid][1]
        with self.assertRaises(Refused):
            await self.s.handle(GROUP, "approve " + code)
        self.assertEqual([k for k, _ in self.s.engine.sent], ["query"])
        await self.s.handle(ADMIN, "approve " + code)
        self.assertTrue(self.s.engine.sent[-1][1]["admin"])
        with self.assertRaises(Refused):
            await self.s.handle(ADMIN, "approve " + code)

    async def test_resume_and_old_result(self):
        await self.s.handle(GROUP, "build cabin")
        job = self.s.job
        await self.s.on_engine("result", {"id": "unrelated", "detail": "late", "index": 0, "ok": True})
        self.assertIs(self.s.job, job)
        await self.s.on_engine(
            "result", {"id": job.id, "index": 0, "detail": "缺材料", "ok": False, "origin": [2, 64, 3]}
        )
        await self.s.handle(GROUP, "resume")
        self.assertEqual(self.s.job.actions[0]["pos"], [2, 64, 3])

    async def test_rapid_reconnect_and_manual_stop_retain_construction_origin(self):
        for how in ("emergency", "lost"):
            await self.s.handle(GROUP, "build cabin")
            job = self.s.job
            self.s.engine.state["task"] = {"id": job.id, "step": 1, "op": "build", "origin": [8, 64, 9]}
            before = self.s.ticket
            if how == "lost":
                self.s.engine.on_reset(self.s.engine.state)
                self.s.engine.session += 1
            else:
                await self.s.stop()
            self.assertGreater(self.s.ticket, before)
            self.assertIsNone(self.s.job)
            self.s.engine.state["dimension"] = "the_end"
            with self.assertRaises(Refused):
                await self.s.handle(GROUP, "resume")
            self.s.engine.state["dimension"] = "overworld"
            await self.s.handle(GROUP, "resume")
            self.assertEqual(self.s.job.actions, [{"op": "build", "name": "cabin", "pos": [8, 64, 9]}])

    async def test_switch_does_not_send_or_reuse_old_messages(self):
        prior = self.s.rooms
        await prior.save()
        old = prior.active(GROUP.room)
        self.s.journal.remember(GROUP.room, "MC", "Alex", "old")
        panel = Dashboard(self.s, FakeConfig())
        await panel.control({"op": "disconnect"})
        for host in ["new.example", "localhost"]:
            await panel.control({"op": "save", "revision": panel.revision, "settings": {"host": host}})
            if host == "new.example":
                self.assertFalse(self.s.rooms.active(GROUP.room))
                self.assertFalse(self.s.journal.lines)
                bind(self.s.rooms, OTHER)
                await self.s.rooms.save()
        self.assertIsNotNone(self.s.rooms.link(GROUP))
        self.assertIsNone(self.s.rooms.link(OTHER))
        await self.s.publish(old, "late")
        self.send.assert_not_called()
        self.s.engine.active = True
        await self.s.game_instruction(GROUP, "跟着我", old, self.s.engine.session, prior.link(GROUP))
        self.assertFalse(self.s.engine.sent)

    async def test_make_and_supplies(self):
        for name in ("cabin", "bridge"):
            self.assertEqual(local("supplies " + name), {"op": "supplies", "item": name})
            self.assertEqual(
                validate([local("prepare " + name)], self.cfg, STATE)[0], {"op": "prepare", "name": name}
            )
        self.assertEqual(
            validate([local("make wooden_pickaxe 1")], self.cfg, STATE)[0],
            {"op": "make", "item": "wooden_pickaxe", "count": 1},
        )
        self.ctx.respond('{"say":"先准备材料", "actions":[]}')
        await self.s.handle(GROUP, "design 盖个城堡")
        self.assertEqual(self.s.engine.sent[0][1]["op"], "observe")
        self.assertIn("内置图纸材料", self.ctx.llm_generate.await_args.kwargs["prompt"])

    async def test_verified_game_stop_bypasses_saturated_chat(self):
        await self.s.handle(GROUP, "follow")
        stalled = asyncio.Event()
        for _ in range(48):
            self.s.spawn(stalled.wait())
        self.s.engine.on_chat({"player": "Alex", "uuid": UUID, "text": "小方，急停！"})
        await asyncio.sleep(0)
        self.assertIn(("stop", {"hard": True}), self.s.engine.sent)
        self.assertIsNone(self.s.job)
        self.ctx.llm_generate.assert_not_called()
        stalled.set()
        await self.drain()

    async def test_revoke_cancels_pending_delivery_and_drops_queued_scope(self):
        bind(self.s.rooms, PRIVATE)
        self.s.rooms.edit(PRIVATE.room, "all", "bound", True)
        await self.s.qq(PRIVATE, "给你的私信", "old")
        scope = self.s.route(PRIVATE.room)
        await self.s.unlink(PRIVATE.room, PRIVATE.uid)
        await self.drain()
        self.assertEqual(self.s.engine.sent, [("discard", {"scope": scope})])
        self.assertNotEqual(scope, self.s.route(PRIVATE.room))
        self.assertFalse(self.s.journal.lines.get(PRIVATE.room))

    async def test_late_permission_change_blocks_even_after_reapproval(self):
        begin = asyncio.Event()
        done = asyncio.Event()

        async def slow(**kwargs):
            begin.set()
            await done.wait()
            return SimpleNamespace(completion_text='{"say":"late","actions":[{"op":"guard"}]}')

        self.ctx.llm_generate = slow
        pending = asyncio.create_task(self.s.handle(GROUP, "plan 保护我一下"))
        await begin.wait()
        panel = Dashboard(self.s, FakeConfig())
        for enabled in (False, True):
            await panel.control(
                {
                    "op": "edit",
                    "key": GROUP.room,
                    "relay": "prefix",
                    "enabled": enabled,
                    "control": "bound",
                    "revision": panel.revision,
                }
            )
        done.set()
        self.assertEqual(await pending, "")
        self.assertFalse(any(k == "action" for k, _ in self.s.engine.sent))
        self.assertFalse(self.s.brain.busy)

    async def test_late_private_model_cannot_cross_an_unbind(self):
        bind(self.s.rooms, PRIVATE)
        begin = asyncio.Event()
        done = asyncio.Event()

        async def slow(**kwargs):
            begin.set()
            await done.wait()
            return SimpleNamespace(completion_text="不要转发这条")

        self.ctx.llm_generate = slow
        pending = asyncio.create_task(self.s.handle(PRIVATE, "chat 看过来"))
        await begin.wait()
        await self.s.unlink(PRIVATE.room, PRIVATE.uid)
        bind(self.s.rooms, PRIVATE)
        done.set()
        self.assertEqual(await pending, "")
        self.assertFalse(any(k == "say" for k, _ in self.s.engine.sent))

    async def test_history_expiry_and_budget_on_provider_failure(self):
        self.s.journal.remember("x", "MC", "Alex", "只保留一会儿")
        self.s.journal.lines["x"][0].at -= 400
        self.s.journal.prune(5)
        self.assertNotIn("x", self.s.journal.lines)
        self.ctx.llm_generate.side_effect = RuntimeError("not displayed")
        with self.assertRaisesRegex(Refused, "模型或人设"):
            await self.s.handle(GROUP, "plan 来和我玩吧")
        self.assertFalse(self.s.brain.busy)
        self.assertEqual(self.s.brain.usage()["hour"], 1)
        self.assertFalse(any(k == "action" for k, _ in self.s.engine.sent))
        await self.s.handle(GROUP, "guard")
        self.assertTrue(self.s.job)

    async def test_dashboard_checkpoint(self):
        panel = Dashboard(self.s, FakeConfig())
        msg = {"revision": panel.revision}
        await panel.control({**msg, "op": "action", "action": "build bridge 6 64 8"})
        self.s.engine.state["task"] = {"id": self.s.job.id, "step": 1, "origin": [6, 64, 8]}
        await panel.control({"op": "stop"})
        self.assertEqual(panel.state()["checkpoint"]["name"], "bridge")
        with self.assertRaises(Refused):
            await self.s.handle(GROUP, "resume")
        await panel.control({**msg, "op": "resume"})
        self.assertEqual(self.s.job.actions[0]["pos"], [6, 64, 8])
        await self.s.on_engine("result", {"id": self.s.job.id, "index": 0, "ok": True})
        self.assertIsNone(panel.state()["checkpoint"])
        self.send.assert_not_called()

    async def test_dashboard(self):
        panel = Dashboard(self.s, FakeConfig())
        request = {"revision": panel.revision}
        self.assertNotIn("secret", json.dumps(panel.settings()))
        self.assertEqual(panel.settings()["providers"], ["planner"])
        self.assertEqual(panel.settings()["personas"], ["树精"])
        self.assertNotIn(UUID.replace("-", ""), json.dumps(panel.state()))
        await panel.control({**request, "op": "action", "action": "follow Alex"})
        with self.assertRaises(Refused):
            await panel.control({**request, "op": "action", "action": "cmd time set day"})
        await panel.control({**request, "op": "bookmark", "name": "原服"})
        self.assertEqual(panel.profiles["原服"]["host"], "localhost")
        save = {**request, "op": "save", "settings": {"host": "other.example"}}
        with self.assertRaises(Refused):
            await panel.control(save)
        await panel.control({"op": "disconnect"})
        await panel.control(save)
        self.assertEqual(panel.settings()["settings"]["host"], "other.example")
        self.assertEqual(panel.state()["rooms"], [])
        with self.assertRaises(Refused):
            await panel.control(save)
