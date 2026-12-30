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
from unittest.mock import AsyncMock, Mock, patch

from minepartner.brain import Brain
from minepartner.dashboard import Dashboard
from minepartner.diagnostics import Diagnostics, describe, engine_detail, tracing
from minepartner.engine import Engine
from minepartner.intent import (
    autonomy_order,
    command,
    decode,
    design,
    local,
    local_plan,
    model_actions,
    scope_edits,
    validate,
)
from minepartner.native import (
    ACTION,
    BUILD,
    COMBAT,
    CRAFT,
    GATHER,
    ITEMS,
    PROPOSE,
    QUERY,
    SAY,
    SESSION,
    available,
    instructions,
    parse_plan,
)
from minepartner.rooms import Journal, Peer, Rooms
from minepartner.service import Service
from minepartner.settings import MINIMUMS, Refused, Settings, clean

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
            get_default_persona_v3=AsyncMock(return_value=persona),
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
    def test_model_action_dialects_pass_the_same_checks(self):
        raw = [
            {"type": "collect", "item": "logs"},
            {"action": " FoLLow ", "target": "me"},
            {"name": "make", "parameters": {"item": "wooden_pickaxe", "count": 2}},
            {"op": "BUILD", "args": {"name": "camp"}},
            {"op": "clear", "type": "clear", "params": {"target": "zombie", "count": 1}},
            {"action": "go", "arguments": {"target": [3, 64, 4]}},
        ]
        plan = model_actions({"actions": raw})
        self.assertEqual(raw[0]["type"], "collect")
        self.assertEqual(
            validate(plan, Settings(), STATE, "Alex"),
            [
                {"op": "collect", "item": "logs", "count": 1},
                {"op": "follow", "player": "Alex"},
                {"op": "make", "item": "wooden_pickaxe", "count": 2},
                {"op": "build", "name": "camp"},
                {"op": "clear", "mob": "zombie", "count": 1},
                {"op": "go", "pos": [3, 64, 4]},
            ],
        )
        self.assertEqual(parse_plan(GATHER, json.dumps(raw[0])), plan[:1])
        self.assertEqual(parse_plan(ACTION, json.dumps({"actions": raw})), plan)
        with self.assertRaises(Refused):
            parse_plan(GATHER, '{"action":"command","text":"op Alex"}')
        with self.assertRaises(Refused):
            parse_plan(CRAFT, json.dumps(raw[0]))
        for cfg in (Settings(allow_dig=False), Settings(allow_build=False)):
            with self.assertRaises(Refused):
                validate(plan, cfg, STATE, "Alex")

    def test_demolition_order_applies_only_to_the_requested_work(self):
        def checked(order, line):
            steps = validate(local_plan(line) or [local(line)], Settings(), STATE, "Alex")
            scope_edits(order, steps)
            return steps

        for text in ("跟着我", "帮我收集点材料", "帮我砍掉几根原木", "自己生存，别碰房子"):
            self.assertNotIn("ordered", checked(text, "collect oak_log 3")[0])
        self.assertNotIn("ordered", checked("跟着我", "dig 2 64 1")[0])
        for text in ("别把这块玻璃拆了", "你会拆房子吗？", "如果拆掉这块会怎样", "怎么拆房子", "不用拆"):
            with self.subTest(text), self.assertRaises(Refused):
                checked(text, "dig 2 64 1")
        order = "帮我把 1，64，1 到 3，65，1 的玻璃拆掉，然后砍两根原木"
        steps = checked(order, "dig 3 65 1 1 64 1 -> collect logs 2")
        self.assertTrue(steps[0]["ordered"])
        self.assertEqual(steps[0]["item"], "glass")
        self.assertNotIn("ordered", steps[1])
        for wrong in ("dig 3 65 2 1 64 1", "dig 3 65 1 1 64 1 oak_planks", "dig 7 64 1"):
            with self.assertRaises(Refused):
                checked(order, wrong)
        with self.assertRaises(Refused):
            checked("帮我拆掉这块", "dig 1 64 1 -> dig 2 64 1")
        self.assertTrue(checked("拆掉两块玻璃", "collect glass 2")[0]["ordered"])
        paired = checked("先去砍一根木头，然后拆掉我指着的那块", "collect logs 1 -> dig target")
        self.assertNotIn("ordered", paired[0])
        self.assertTrue(paired[1]["ordered"])
        self.assertEqual(local("帮我拆掉 1，64，2 到 3，64，2 的玻璃")["item"], "glass")
        self.assertEqual(local("挖3块粗铁")["item"], "raw_iron")
        with self.assertRaises(Refused):
            checked("拆掉两块玻璃", "collect glass 3")
        self.assertEqual(checked("把我指着的这块拆掉", "dig 7 64 1")[0]["pos"], "target")
        for line in ("dig 7 64 1", "collect glass 1", "帮我把门口这块玻璃拆了"):
            by_door = checked("帮我把门口这块玻璃拆了", line)
            self.assertEqual(
                by_door[0],
                {"op": "dig", "item": "glass", "ordered": True, "pos": "relative", "relation": "entrance"},
            )
        self.assertTrue(checked("给我盖个小屋", "build cabin 1 64 2")[0]["autoSite"])
        self.assertNotIn("autoSite", checked("在 1 64 2 盖个小屋", "build cabin 1 64 2")[0])
        with self.assertRaises(Refused):
            model_actions({"actions": [{"op": "dig", "pos": [3, 65, 1], "ordered": True}]})
        with self.assertRaises(Refused):
            checked("dig 1 64 1 12 80 12", "dig 1 64 1 12 80 12")
        self.assertIsNone(autonomy_order("你会自己生存吗？"))
        self.assertEqual(autonomy_order("自己去生存吧，先做石镐"), ("survival", "先做石镐"))

    def test_coordinate_free_search_door_build_and_single_door_scope(self):
        for phrase, expected in [
            ("请去找一棵树", "logs"),
            ("帮我找一下工作台", "crafting_table"),
            ("去找铁矿", "iron_ore"),
            ("找水源", "water"),
            ("找床", "bed"),
            ("去附近找门", "door"),
            ("seek diamond", "diamond"),
        ]:
            self.assertEqual(local(phrase), {"op": "seek", "item": expected}, phrase)
        self.assertEqual(local("去找Alex"), {"op": "come", "player": "Alex"})
        self.assertEqual(local("做门安好"), {"op": "door"})
        self.assertEqual(local("请帮我做一扇白桦木门，然后装上"), {"op": "door", "item": "birch_door"})
        self.assertEqual(parse_plan(BUILD, "door"), [{"op": "door"}])
        self.assertEqual(parse_plan(ACTION, "seek bed"), [{"op": "seek", "item": "bed"}])
        with self.assertRaises(Refused):
            validate([local("做门安好")], Settings(allow_build=False), STATE)
        with self.assertRaises(Refused):
            validate([local("door oak_planks")], Settings(), STATE)
        for phrase in ("把你前面这个门拆了", "把你面前这扇门拆掉", "请拆掉你前方的门", "dig front_door"):
            steps = validate([local(phrase)], Settings(), STATE)
            scope_edits(phrase, steps)
            self.assertEqual(steps, [{"op": "dig", "pos": "front_door", "ordered": True}])
        for text in ("主动生存", "别拆你前面的门", "如果我叫你把你面前的门拆了会怎样", "拆掉我指着的方块"):
            with self.assertRaises(Refused):
                scope_edits(text, [{"op": "dig", "pos": "front_door"}])
        for bad in ("你能做门安好吗？", "别拆面前的门", "找门会不会很难", "如果我让你拆门呢"):
            self.assertIsNone(local(bad))
        steps = validate([local("dig 3 64 3")], Settings(), STATE)
        scope_edits("把你前面那扇铁门拆了", steps)
        self.assertEqual(steps[0], {"op": "dig", "pos": "front_door", "ordered": True, "item": "iron_door"})
        with self.assertRaises(Refused):
            scope_edits("拆掉你前面的门", [{"op": "dig", "pos": [3, 64, 2], "end": [3, 64, 3]}])

    def test_ambiguous_model_plans_are_rejected_without_echo(self):
        for bad in (
            {"op": "follow", "type": "stop"},
            {"type": "follow", "player": "Alex", "target": "Steve"},
            {"name": "build"},
            {"op": "wait", "params": {"seconds": 2}, "seconds": 3},
            {"op": "jump", "parameters": {"op": "command"}},
            {"op": "jump", "args": {}, "parameters": {}},
            {"op": "jump", "args": {"args": {}}},
            {"op": "jump", "args": {"admin": True}},
            {"op": "follow", "target": None},
            {"action": "follow", "uuid": UUID},
            {"op": "follow", "name": "guard"},
            {"op": "clear", "target": ""},
            {"op": "/op ConfidentialUser"},
            {"action": {}},
            [],
            {},
            None,
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(Refused, "第 2 步") as caught:
                model_actions({"actions": [{"op": "jump"}, bad]})
            self.assertNotIn("ConfidentialUser", str(caught.exception))
        with self.assertRaisesRegex(Refused, "重复字段"):
            decode('{"actions":[{"op":"jump","op":"stop"}]}')
        with self.assertRaisesRegex(Refused, "截断"):
            decode('{"actions":[{"op":"jump"}')
        with self.assertRaisesRegex(Refused, "第 2 步"):
            validate([{"op": "jump"}, {"op": "collect"}], Settings(), STATE)
        for wrapper in ({"actions": {}}, {"type": "follow"}, {"action": {"op": "follow"}}):
            with self.assertRaises(Refused):
                model_actions(wrapper)

    def test_two_log_sinks_are_identical_and_exclude_sensitive_contents(self):
        logger = Mock()
        diag = Diagnostics(logger)
        invalid = "https://private.invalid/secret abk_" + "a" * 23
        with tracing("T123456"):
            diag.record("warning", f"{invalid} {UUID} /mp approve 1af3cf {GROUP.umo} 验证码 123456")
        event = diag.events[0]
        self.assertEqual(event["trace"], "T123456")
        fmt, prefix, text = logger.warning.call_args.args
        self.assertIn("[MinePartner][警告][T123456]", fmt % (prefix, text))
        self.assertEqual(text, event["text"])
        for word in ("https", "private.invalid", "abk_", UUID, "1af3cf", GROUP.umo, "123456"):
            self.assertNotIn(word, text)
        self.assertEqual(describe([{"op": "command", "text": "op PrivateUser"}]), "发送指令")
        self.assertEqual(describe([{"op": "go", "pos": [2, 64, 2]}]), "前往坐标")
        self.assertEqual(engine_detail("未知 " + invalid, "无法公开"), "无法公开")
        self.assertEqual(
            engine_detail("施工停在 4/8，起点 (1, 64, 1)，缺少相邻的支撑方块 (2, 2, 2)", ""),
            "施工停在 4/8，缺少相邻的支撑方块",
        )
        self.assertEqual(
            engine_detail("已确认 1/3，未确认采掘结果，已停手。请检查领地权限或目标位置 1 64 1", ""),
            "已确认 1/3，未确认采掘结果，已停手。请检查领地权限或目标位置",
        )
        for i in range(230):
            diag.record("task", str(i))
        self.assertEqual((len(diag.events), diag.events[0]["text"]), (200, "229"))

    def test_schema_covers_all_defaults(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "_conf_schema.json").read_text("utf8"))
        self.assertEqual({k: v["default"] for k, v in schema.items()}, asdict(Settings()))
        self.assertFalse(Settings().auto_connect)
        self.assertEqual(Settings().alias, "")
        self.assertEqual(Settings.from_dict({"alias": " "}).alias, "")
        self.assertEqual(Settings.from_dict({"alias": "星-辰"}).alias, "星-辰")
        self.assertEqual(Settings().engine()["commands"], [])

    def test_integer_inputs_have_no_policy_ceiling(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "_conf_schema.json").read_text("utf8"))
        self.assertEqual(set(MINIMUMS), {k for k, spec in schema.items() if spec["type"] == "int"})
        for key, minimum in MINIMUMS.items():
            with self.subTest(key=key):
                spec = schema[key]
                self.assertEqual(spec.get("slider", spec)["min"], minimum)
                self.assertEqual(getattr(Settings.from_dict({key: minimum}), key), minimum)
                for bad in (minimum - 1, True, 1.25, "4"):
                    with self.assertRaises(Refused):
                        Settings.from_dict({key: bad})
                if key in ("port", "relay_port"):
                    with self.assertRaises(Refused):
                        Settings.from_dict({key: 65536})
                else:
                    self.assertNotIn("slider", spec)
                    self.assertNotIn("max", spec)
                    self.assertEqual(getattr(Settings.from_dict({key: 999999}), key), 999999)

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
            ("max_calls_hour", -2),
            ("command_types", "stop foo"),
            ("alias", "/名字"),
            ("transport", "custom"),
        ]:
            with self.subTest(field=field), self.assertRaises(Refused):
                Settings.from_dict({field: val})

    def test_count_and_plan_lengths_are_driven_by_the_order(self):
        for text in ("挖128块石头", "制作128根木棍", "合成128块木板", "collect logs 128", "craft stick 128"):
            with self.subTest(text=text):
                self.assertEqual(validate([local(text)], Settings(), STATE)[0]["count"], 128)
        self.assertEqual(local("needs stick 128")["count"], 128)
        self.assertEqual(validate([local("wait 80")], Settings(), STATE)[0]["seconds"], 80)
        self.assertEqual(
            len(validate(local_plan("build cabin 1 64 2 -> build bridge 10 64 2"), Settings(), STATE)), 2
        )
        long = json.dumps({"actions": [{"op": "jump"}] * 1100})
        self.assertGreater(len(long), 14000)
        self.assertEqual(len(validate(decode(long)["actions"], Settings(), STATE)), 1100)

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
            [{"op": "hunt", "mob": "player"}],
            [{"op": "hunt"}],
            [{"op": "attack", "mob": "cow"}],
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

    def test_bench_is_a_separate_build_grant(self):
        from minepartner.native import requires

        steps = parse_plan(CRAFT, "make 木镐 1 bench")
        self.assertEqual(requires(steps), {BUILD, CRAFT})
        self.assertTrue(validate(steps, Settings(), STATE)[0]["bench"])
        self.assertEqual(requires(parse_plan(CRAFT, "make 木镐 1")), {CRAFT})
        with self.assertRaises(Refused):
            validate(steps, Settings(allow_build=False), STATE)
        with self.assertRaises(Refused):
            validate([dict(steps[0], bench="yes")], Settings(), STATE)

    def test_questions_and_orders_are_distinct(self):
        for text in ("做两把木镐还缺什么材料？", "我想做2把木镐，材料够吗", "合成二把木镐需要什么"):
            self.assertEqual(local(text), {"op": "needs", "item": "wooden_pickaxe", "count": 2})
        self.assertEqual(local("盖个小屋还差多少材料"), {"op": "supplies", "item": "cabin"})
        self.assertEqual(local("帮我做一把木镐"), {"op": "make", "item": "wooden_pickaxe", "count": 1})
        self.assertEqual(local("合成4根木棍")["op"], "craft")
        for text in ("先别做木镐", "做木镐？", "做一把木镐，然后等等", "给我做一次示范", "做木镐还是石镐"):
            self.assertIsNone(local(text))
        self.assertEqual(local("做65个箱子")["count"], 65)
        with self.assertRaises(Refused):
            local("做0个箱子")

    def test_generic_timber_only_in_harvest_and_planks_only_in_crafting(self):
        for text, item in (
            ("帮我砍三根木头", "logs"),
            ("砍三根原木", "logs"),
            ("采集三根白桦原木", "birch_log"),
            ("砍三根橡木原木", "oak_log"),
            ("合成三块木板", "planks"),
            ("做三块云杉木板", "spruce_planks"),
            ("给我三块木板", "oak_planks"),
            ("给我三根木头", "oak_log"),
        ):
            step = validate([local(text)], Settings(), STATE, "Alex")[0]
            self.assertEqual((step["item"], step["count"]), (item, 3), text)
        self.assertEqual(local("现在木头够了吗？"), {"op": "needs", "recent": True})
        self.assertEqual(local("做八块木板够不够？"), {"op": "needs", "item": "planks", "count": 8})
        for text in ("别砍三根木头", "砍两根木头吗", "砍两根木头？", "砍几根木头"):
            self.assertIsNone(local(text))
        with self.assertRaises(Refused):
            validate(parse_plan(GATHER, "collect logs 3"), Settings(allow_dig=False), STATE)

    def test_command_filter(self):
        c = Settings.from_dict({"allow_commands": True, "command_types": "time,weather,skin:change"})
        self.assertEqual(command("/time set day", c, True), "time set day")
        self.assertEqual(command("minecraft:time add 10", c, True), "minecraft:time add 10")
        self.assertEqual(command("/skin:change Blue", c, True), "skin:change Blue")
        for text, admin in [
            ("time set day", False),
            ("weather clear\nop x", True),
            ("custom:time set day", True),
            ("tp @s Alex", True),
            ("execute run time set day", True),
            ("time\x00stop", True),
            ("", True),
        ]:
            with self.subTest(text=text), self.assertRaises(Refused):
                command(text, c, admin)
        deny = replace(c, command_mode="blacklist", command_types="stop,ban,plugin:test")
        for line in ("Stop", "minecraft:stop", "Bukkit:ban Unknown", "Plugin:TEST"):
            with self.assertRaises(Refused):
                command(line, deny, True)
        for line in ("myplugin:music random", 'tellraw @a {"text":"a  b"}', "fill 1 2 3 4 5 6 stone"):
            self.assertEqual(command(line, deny, True), line)
            self.assertEqual(command(line, replace(c, command_types=""), True), line)
        for opts in [replace(deny, allow_build=False), replace(deny, allow_commands=False)]:
            with self.assertRaises(Refused):
                command("minecraft:fill 1 2 3 4 5 6 stone", opts, True)
        self.assertNotIn("[CQ:", clean("[CQ:at,qq=all]\nhello"))

    def test_hunting_and_long_plans(self):
        for line in ("hunt cow 2", "打两头牛", "狩猎2只牛"):
            self.assertEqual(
                validate(parse_plan(COMBAT, line), Settings(), STATE),
                [{"op": "hunt", "mob": "cow", "count": 2}],
            )
        self.assertEqual(validate([local("打三只僵尸")], Settings(), STATE)[0]["op"], "clear")
        self.assertIsNone(local("你打两头牛吗"))
        self.assertEqual(len(validate(parse_plan(ACTION, " -> ".join(["jump"] * 28)), Settings(), STATE)), 28)
        self.assertEqual(validate(parse_plan(COMBAT, "clear 8"), Settings(), STATE)[0]["count"], 8)
        with self.assertRaises(Refused):
            parse_plan(GATHER, "hunt cow 2")

    def test_blueprint(self):
        bp = {"palette": {"A": "橡木"}, "layers": [["AA", "A."]]}
        self.assertEqual(design(bp, 4)["palette"]["A"], "oak_log")
        larger = {"palette": {"Z": "oak_planks"}, "layers": [["Z" * 13] * 13] * 7}
        self.assertEqual(design(larger, 1183), larger)
        with self.assertRaises(Refused):
            design(larger, 1182)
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
            # gather may return synchronously for a just-finished child. Run its done callback.
            await asyncio.sleep(0)
        self.fail("unbounded background task")

    def chat(self, text, *, name="Alex", uuid=UUID, private=False):
        self.s.game_chat({"player": name, "uuid": uuid, "text": text, "private": private})

    def accompany(self, peer=GROUP):
        self.s.active_peer = peer
        self.s.engine.state.update(escort={"mode": "follow", "player": "Alex", "near": True})

    def cue(self, kind):
        return self.s.companion.react({"kind": kind, "player": "Alex", "uuid": UUID})

    def spoken(self):
        return [args for method, args in self.s.engine.sent if method == "say"]

    async def test_door_queries_use_correct_perspective_and_recheck_ticket(self):
        engine = self.s.engine
        engine.rpc = AsyncMock(return_value={"name": "oak_door", "pos": [1, 64, 4]})
        await self.s.handle(GROUP, "把你前面这个门拆了")
        engine.rpc.assert_awaited_once_with("query", op="front_door", item=None)
        self.assertEqual(
            self.s.job.actions,
            [{"op": "dig", "ordered": True, "item": "oak_door", "pos": [1, 64, 4], "frontDoor": True}],
        )
        job = self.s.job
        engine.rpc.return_value = {"name": "stone", "pos": [2, 64, 2]}
        with self.assertRaisesRegex(Refused, "不是门"):
            await self.s.handle(GROUP, "拆掉我指着的门")
        self.assertEqual(engine.rpc.await_args.kwargs["op"], "focus")
        self.assertIs(self.s.job, job)
        engine.rpc.return_value = {"name": "iron_door", "pos": [1, 64, 4]}
        with self.assertRaisesRegex(Refused, "木门"):
            await self.s.handle(GROUP, "拆掉你面前的木门")

        async def displaced(*args, **kwargs):
            self.s.ticket += 1
            return {"name": "oak_door", "pos": [2, 64, 4]}

        engine.rpc.side_effect = displaced
        with self.assertRaisesRegex(Refused, "失效"):
            await self.s.handle(GROUP, "把你前面这个门拆了")
        self.assertIs(self.s.job, job)

    async def test_greeting_never_pauses_and_a_request_in_the_same_burst_still_works(self):
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, alias="爱丽丝")
        self.ctx.respond('{"say":"在呢","actions":[{"op":"stay"}]}')
        self.chat("爱丽丝")
        await self.drain()
        self.assertEqual(self.spoken()[-1]["text"], "在呢")
        self.assertEqual(self.ctx.llm_generate.await_args.kwargs["chat_provider_id"], "actor")
        self.assertFalse(self.s.auto_paused)
        self.assertFalse(any(k in ("stop", "action") for k, _ in self.s.engine.sent))
        self.ctx.respond('{"say":"来啦","actions":[{"op":"follow"}]}')
        self.chat("爱丽丝在吗？")
        self.chat("一起去河边好不好")
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "follow")
        self.assertEqual(self.s.companion.stats["heard"], 3)
        self.assertEqual(self.s.companion.stats["replies"], 2)

    async def test_model_stay_and_stop_keep_only_the_requesting_turns_own_dialogue(self):
        for op, words in (("stay", "等你回来。"), ("stop", "好，停下啦。")):
            self.ctx.respond(json.dumps({"say": words, "actions": [{"op": op}]}))
            self.chat("Scout，先歇一会" if op == "stay" else "Scout，能先停一下吗")
            await self.drain()
            self.assertTrue(self.s.auto_paused)
            self.assertEqual(self.spoken()[-1]["text"], words)
        self.assertEqual([v["hard"] for k, v in self.s.engine.sent if k == "stop"], [False, True])
        self.assertFalse(self.s.replies)

    async def interrupt_model(self, *, private=False, visitor=False, stop=False):
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(**kw):
            started.set()
            await release.wait()
            return SimpleNamespace(
                role="assistant", completion_text='{"say":"旧回复","actions":[{"op":"follow"}]}'
            )

        self.ctx.llm_generate.side_effect = slow
        guest = {"name": "Lily", "uuid": "f" * 32} if visitor else {}
        self.chat("Scout，河边有什么", private=private, **guest)
        await asyncio.wait_for(started.wait(), 3)
        if stop:
            await self.s.stop()
        else:
            self.s.reset(self.s.engine.state)
        release.set()
        await asyncio.gather(*list(self.s.tasks), return_exceptions=True)
        await asyncio.sleep(0)
        self.assertFalse(self.s.replies)
        self.assertFalse(self.spoken())

    async def test_interrupted_bound_call_acknowledged_once_after_spawn_without_replaying_action(self):
        await self.interrupt_model()
        self.assertIn(GROUP.room, self.s.interrupted)
        await self.s.on_engine("spawned", {})
        await self.drain()
        await self.s.on_engine("spawned", {})
        await self.drain()
        self.assertEqual(len(self.spoken()), 1)
        self.assertEqual(self.spoken()[0]["uuid"], UUID.replace("-", ""))
        self.assertIn("再说", self.spoken()[0]["text"])
        self.assertIn(GROUP.room, self.s.companion.windows)
        self.assertFalse(self.s.job)
        self.assertEqual(self.s.companion.stats["respawn_replies"], 1)

    async def test_respawn_never_moves_visitors_whisper_to_public_or_qq(self):
        await self.interrupt_model(private=True, visitor=True)
        await self.s.on_engine("spawned", {})
        await self.drain()
        self.assertEqual(self.spoken()[0]["to"], "Lily")
        self.assertEqual(self.spoken()[0]["uuid"], "f" * 32)
        self.send.assert_not_awaited()

    async def test_no_late_response_on_reconnect_revoke_or_external_stop(self):
        for condition in ("session", "revoke", "stop"):
            self.s.journal = Journal(self.cfg.history_lines)
            await self.interrupt_model(stop=condition == "stop")
            if condition == "session":
                self.s.engine.session += 1
            if condition == "revoke":
                self.s.revoke(GROUP.room)
            await self.s.on_engine("spawned", {})
            await self.drain()
            self.assertFalse(self.spoken())
            self.assertFalse(self.s.interrupted)
            self.assertFalse(self.s.job)

    async def test_named_burst_merges_and_window_expires(self):
        self.ctx.respond("那一起去看看吧！")
        self.chat("树精，你还记得吗")
        self.chat("那片树林")
        self.chat("就在河边")
        await self.drain()
        self.ctx.llm_generate.assert_awaited_once()
        data = json.loads(self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.assertEqual(data["当前请求"], "你还记得吗，那片树林，就在河边")
        self.assertEqual(self.s.companion.stats["merged"], 2)
        self.chat("现在过去看看？")
        await self.drain()
        self.assertNotIn(GROUP.room, self.s.companion.windows)
        self.chat("我去找找")
        await self.drain()
        self.assertEqual(self.ctx.llm_generate.await_count, 2)
        self.chat("Scout，状态")
        await self.drain()
        self.s.companion.windows[GROUP.room].until = time.monotonic() - 1
        self.chat("窗外是谁")
        await self.drain()
        self.assertEqual(self.ctx.llm_generate.await_count, 2)

    async def test_slow_persona_lookup_preserves_order_and_does_not_revive_a_finished_turn(self):
        pm = self.ctx.persona_manager
        waiting = asyncio.Event()
        original = pm.resolve_selected_persona.return_value

        async def slow(**_):
            await waiting.wait()
            return original

        pm.resolve_selected_persona.side_effect = slow
        self.ctx.respond("我也看到了。")
        self.chat("树精，快看那边")
        self.chat("河边那片花")
        self.chat("树精，像不像昨晚见过的")
        await asyncio.sleep(0)
        pm.resolve_selected_persona.assert_awaited_once()
        waiting.set()
        await self.drain()
        self.ctx.llm_generate.assert_awaited_once()
        self.assertEqual(
            json.loads(self.ctx.llm_generate.await_args.kwargs["prompt"])["当前请求"],
            "快看那边，河边那片花，像不像昨晚见过的",
        )
        waiting.clear()
        self.chat("树精，跟着我")
        await asyncio.sleep(0)
        self.chat("Scout，不用回复")
        waiting.set()
        await self.drain()
        self.assertIsNone(self.s.job)
        self.assertFalse(self.s.companion.windows)

    async def test_another_player_and_redirect_end_the_floor(self):
        self.chat("Scout，状态")
        self.chat("嗨", name="Bean", uuid="a" * 32)
        self.chat("保护我")
        self.chat("Scout，背包")
        self.s.engine.state.update(players=["Alex", "Bean"])
        self.chat("Bean，干嘛呢？")
        self.chat("跟着我")
        await self.drain()
        self.assertNotIn(GROUP.room, self.s.companion.windows)
        self.ctx.llm_generate.assert_not_called()
        self.assertIsNone(self.s.job)

    async def test_stop_and_end_conversation_preempt_pending_bursts(self):
        self.chat("Scout，先一起聊聊")
        self.chat("不用回复")
        await self.drain()
        self.ctx.llm_generate.assert_not_called()
        self.chat("Scout，等一下再说")
        self.chat("急停")
        await self.drain()
        self.assertNotIn(GROUP.room, self.s.companion.windows)
        self.ctx.llm_generate.assert_not_called()
        self.assertIn(("stop", {"hard": True}), self.s.engine.sent)

    async def test_scene_model_can_decline_and_never_runs_actions(self):
        c = self.s.companion
        self.accompany()
        self.s.cfg = self.s.brain.cfg = replace(
            self.s.cfg, scene_provider="a-scene-model", scene_calls_hour=4
        )
        self.ctx.respond("SKIP")
        self.assertFalse(self.cue("rain"))
        self.assertTrue(self.cue("dusk"))
        self.assertFalse(self.cue("dusk"))
        await self.drain()
        self.assertFalse(self.spoken())
        req = self.ctx.llm_generate.await_args.kwargs
        self.assertEqual(req["chat_provider_id"], "a-scene-model")
        self.assertNotIn("max_tokens", req)  # inherit provider defaults unless explicitly set
        self.assertNotIn("actions", req["system_prompt"])
        self.assertIn(self.ctx.prompt, req["system_prompt"])
        self.assertEqual(self.s.brain.usage()["scene_hour"], 1)
        self.assertFalse(self.cue("calm"))
        c.last_scene -= 110
        self.ctx.respond('{"say":"hello","actions":[{"op":"guard"}]}')
        self.assertTrue(self.cue("calm"))
        await self.drain()
        self.assertFalse(self.s.engine.sent)
        self.assertEqual(c.stats["silent"], 2)
        c.last_scene -= 110
        self.assertFalse(self.cue("dusk"))
        self.assertTrue(self.cue("diamond"))
        self.ctx.respond("正好凑一把镐！")
        await self.drain()
        self.assertEqual(len(self.spoken()), 1)
        c.last_scene -= 110
        c.last_chat.clear()
        self.assertTrue(self.cue("built"))
        await self.drain()
        self.assertEqual(len(self.spoken()), 1)
        c.last_scene -= 110
        self.assertFalse(self.cue("rescue"))
        self.assertEqual(self.s.brain.usage()["scene_hour"], 4)

    async def test_custom_scene_interval_replaces_both_timers_and_keeps_player_priority(self):
        self.accompany()
        self.ctx.respond("SKIP")
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, scene_interval=0, scene_calls_hour=-1)
        for kind in ("dusk", "dusk", "calm"):
            self.assertTrue(self.cue(kind))
            await self.drain()
        self.assertEqual(self.ctx.llm_generate.await_count, 3)
        c = self.s.companion
        c.heard(GROUP.room)
        self.assertFalse(self.cue("built"))
        c.last_chat.clear()
        self.s.cfg = self.s.brain.cfg = replace(self.s.cfg, scene_interval=20)
        self.assertFalse(self.cue("calm"))
        c.last_scene -= 21
        c.last_cue[GROUP.room, "calm"] -= 21
        self.assertTrue(self.cue("calm"))
        await self.drain()

    async def test_unlimited_counts_both_windows_and_can_be_changed_live(self):
        self.accompany()
        self.ctx.respond("SKIP")
        panel = Dashboard(self.s, FakeConfig())
        brain = self.s.brain
        now = time.monotonic()
        brain.calls.extend([now] * 601)
        brain.scenes.extend([now] * 31)
        self.assertEqual((self.cfg.max_calls_hour, self.cfg.scene_calls_hour), (-1, -1))
        self.assertTrue(brain.can_call(scene=True))

        async def limits(total, active):
            await panel.control(
                {
                    "op": "save",
                    "revision": panel.revision,
                    "settings": {"scene_calls_hour": active, "max_calls_hour": total},
                }
            )

        await limits(36, 4)
        self.assertFalse(self.cue("dusk"))
        await limits(-1, -1)
        self.assertTrue(self.cue("dusk"))
        await self.drain()
        self.assertFalse(self.cue("dusk"))  # Normal cooldown remains in effect.
        await brain.think(GROUP, STATE, "一起去探险", "chat")
        usage = panel.state()["usage"]
        self.assertEqual((usage["limit"], usage["scene_limit"]), (-1, -1))
        self.assertEqual((usage["hour"], usage["scene_hour"], usage["tokens"]), (603, 32, 146))
        self.assertEqual(self.s.ledger.overview()["records"], 2)
        await limits(603, -1)
        self.assertFalse(brain.can_call())
        with self.assertRaises(Refused):
            await brain.scene(GROUP, STATE, "入夜", lambda: True)
        await limits(-1, 32)
        self.assertTrue(brain.can_call())
        self.assertFalse(brain.can_call(scene=True))
        await limits(1000, 1000)
        self.assertTrue(brain.can_call(scene=True))
        await limits(0, -1)
        self.assertFalse(brain.can_call(scene=True))
        await limits(-1, 0)
        self.assertFalse(brain.can_call(scene=True))
        self.assertTrue(brain.can_call())
        self.assertEqual(self.ctx.llm_generate.await_count, 2)
        brain.calls[0] -= 3600
        brain.scenes[0] -= 3600
        await limits(603, 32)
        self.assertTrue(brain.can_call(scene=True))
        self.assertEqual((brain.usage()["hour"], brain.usage()["scene_hour"]), (602, 31))

    async def test_quota_rechecked_after_async_persona_resolution(self):
        brain = self.s.brain
        brain.cfg = replace(self.cfg, max_calls_hour=1, scene_calls_hour=-1)
        pm = self.ctx.persona_manager
        started, done = asyncio.Event(), asyncio.Event()

        async def pause(*, umo, platform_name):
            if umo == GROUP.umo:
                started.set()
                await done.wait()
            return "树精", pm.personas_v3[0], False

        pm.resolve_selected_persona.side_effect = pause
        scene = asyncio.create_task(brain.scene(GROUP, STATE, "入夜", lambda: True))
        await asyncio.wait_for(started.wait(), 2)
        await brain.think(PRIVATE, STATE, "你好", "chat")
        done.set()
        with self.assertRaises(Refused):
            await scene
        self.ctx.llm_generate.assert_awaited_once()
        self.assertEqual(brain.usage()["scene_hour"], 0)

    async def test_high_history_and_output_reach_chat_scene_and_planning(self):
        panel = Dashboard(self.s, FakeConfig())
        j = self.s.journal
        j.remember(GROUP.room, "MC", "Alex", "更改前")
        j.remember(PRIVATE.room, "MC", "Alex", "私聊内容")
        await panel.control(
            {
                "op": "save",
                "revision": panel.revision,
                "settings": {"history_lines": 200, "memory_minutes": 5760, "max_reply_tokens": 16384},
            }
        )
        self.assertEqual(j.recent(GROUP.room, 1, 5)[0].text, "更改前")
        for i in range(210):
            j.remember(GROUP.room, "MC", "Alex", f"记录{i}")
        self.assertEqual(len(j.lines[GROUP.room]), 200)
        j.lines[GROUP.room][0].at -= 2 * 86400
        for role in ("chat", "plan", "scene"):
            if role == "scene":
                self.ctx.respond("SKIP")
                await self.s.brain.scene(GROUP, STATE, "天亮了", lambda: True)
            else:
                await self.s.brain.think(GROUP, STATE, "一起走吧", role)
            req = self.ctx.llm_generate.await_args.kwargs
            self.assertEqual(req["max_tokens"], 16384)
            key = "最近对话，仅供参考" if role == "scene" else "近期聊天，仅供参考"
            rows = json.loads(req["prompt"])[key]
            self.assertEqual(len(rows), 200)
            self.assertIn("记录10", rows[0])
            self.assertIn("记录209", rows[-1])
            self.assertNotIn("私聊内容", req["prompt"])
        await panel.control(
            {"op": "save", "revision": panel.revision, "settings": {"history_lines": 0, "memory_minutes": 1}}
        )
        self.assertEqual(len(j.lines[GROUP.room]), 100)
        self.assertEqual(j.lines[GROUP.room][-1].text, "记录209")
        self.assertFalse(self.s.brain.evidence(GROUP, STATE, "探险")["近期聊天，仅供参考"])
        self.assertFalse(self.s.brain.scene_evidence(GROUP, STATE, "入夜")["最近对话，仅供参考"])

    async def test_social_turn_cannot_become_an_action(self):
        self.accompany()
        self.ctx.respond("天暗啦，你带火把了吗？")
        self.assertTrue(self.cue("dusk"))
        await self.drain()
        self.assertTrue(self.s.companion.windows[GROUP.room].implicit)
        self.ctx.respond('{"say":"在呢。","actions":[{"op":"guard"}]}')
        self.chat("保护我")
        await self.drain()
        self.assertIsNone(self.s.job)
        self.assertEqual(self.spoken()[-1]["text"], "在呢。")
        self.chat("Scout，保护我")
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "guard")

    async def test_scene_requires_nearby_validated_escort_no_recent_chat_and_budget(self):
        self.accompany()
        c = self.s.companion
        self.s.engine.state["escort"]["near"] = False
        self.assertFalse(self.cue("dusk"))
        self.s.engine.state["escort"]["near"] = True
        self.s.engine.state["danger"] = "zombie"
        self.assertFalse(self.cue("dusk"))
        self.s.engine.state["danger"] = ""
        self.s.engine.state["escort"]["player"] = "SomeoneElse"
        self.assertFalse(self.cue("dusk"))
        self.s.engine.state["escort"]["player"] = "Alex"
        c.heard(GROUP.room)
        self.assertFalse(self.cue("dusk"))
        c.last_chat.clear()
        for options in ({"max_calls_hour": 0}, {"scene_calls_hour": 0}, {"companion_mode": "quiet"}):
            self.s.cfg = self.s.brain.cfg = replace(self.cfg, **options)
            self.assertFalse(self.cue("dusk"))
        self.ctx.llm_generate.assert_not_called()
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, max_calls_hour=0)
        self.assertTrue(self.cue("danger"))
        await self.drain()
        self.assertTrue(self.spoken())
        self.ctx.llm_generate.assert_not_called()

    async def test_scene_delivery_is_cancelled_on_chat_stop_persona_change_and_disconnect(self):
        for reason in ("chat", "persona", "stop", "disconnect", "away", "unlink"):
            with self.subTest(reason=reason):
                self.accompany()
                self.s.companion.clear(forget=True)
                self.s.companion.last_scene = -1e9
                self.s.cfg = self.s.brain.cfg = replace(self.cfg, scene_calls_hour=10)
                started, done = asyncio.Event(), asyncio.Event()

                async def slow(started=started, done=done, **kwargs):
                    started.set()
                    try:
                        await done.wait()
                    except asyncio.CancelledError:
                        pass  # emulate a provider that returns even after cancellation
                    return SimpleNamespace(completion_text="不应该发送")

                self.ctx.llm_generate = slow
                self.assertTrue(self.cue("dusk"))
                await asyncio.wait_for(started.wait(), 1)
                if reason == "chat":
                    self.chat("我先说一句")
                elif reason == "persona":
                    self.ctx.persona_manager.resolve_selected_persona.return_value = (
                        "乙",
                        {"prompt": "另一人设"},
                        False,
                    )
                elif reason == "stop":
                    await self.s.stop()
                elif reason == "away":
                    self.s.engine.state["escort"]["near"] = False
                elif reason == "unlink":
                    await self.s.unlink(GROUP.room, GROUP.uid)
                else:
                    self.s.engine.session += 1
                done.set()
                await asyncio.gather(*list(self.s.tasks), return_exceptions=True)
                self.assertFalse(self.spoken())
                self.assertFalse(self.s.companion.pending)
                self.assertFalse(self.s.brain.busy)

    async def test_private_scene_modes_and_local_throttle(self):
        bind(self.s.rooms, PRIVATE)
        self.accompany(PRIVATE)
        self.assertIn("安静", await self.s.handle(PRIVATE, "陪伴 安静"))
        self.assertFalse(self.cue("danger"))
        self.assertFalse(self.cue("rain"))
        self.assertEqual(self.s.companion.mode(GROUP), "natural")
        self.assertIn("活跃", await self.s.handle(PRIVATE, "陪伴 活跃"))
        self.ctx.respond("下雨了，躲会儿？")
        self.assertTrue(self.cue("rain"))
        await self.drain()
        self.assertTrue(self.cue("hurt"))
        self.assertFalse(self.cue("hurt"))
        self.assertFalse(self.cue("hungry"))
        await self.drain()
        self.assertEqual(len(self.spoken()), 2)
        self.assertTrue(all(packet["to"] == "Alex" for packet in self.spoken()))
        self.assertTrue(all(x.args[0] == PRIVATE.umo for x in self.send.await_args_list))
        self.assertNotIn(PRIVATE.room, self.s.companion.windows)
        self.ctx.llm_generate.assert_awaited_once()

    async def test_interrupted_build_acknowledgement_is_qq_only_and_once(self):
        for reason in ("instant", "chat", "respawn", "stop", "unlink"):
            with self.subTest(reason=reason):
                self.send.reset_mock()
                self.accompany()
                self.s.companion.clear(forget=True)
                self.s.companion.last_scene = -1e9
                started = asyncio.Event()

                async def slow(started=started, **_):
                    started.set()
                    await asyncio.Event().wait()

                self.ctx.llm_generate = slow
                await self.s.handle(GROUP, "build cabin", game=True)
                await self.s.on_engine(
                    "result", {"id": self.s.job.id, "index": 0, "ok": True, "detail": "确认完工"}
                )
                if reason != "instant":
                    await asyncio.wait_for(started.wait(), 1)
                if reason == "stop":
                    await self.s.stop()
                elif reason == "respawn":
                    self.s.reset(self.s.engine.state)
                elif reason == "unlink":
                    await self.s.unlink(GROUP.room, GROUP.uid)
                else:
                    self.chat("还有谁在？" + reason, name="Bean", uuid="a" * 32)
                await asyncio.gather(*list(self.s.tasks), return_exceptions=True)
                await self.drain()
                receipts = [c.args for c in self.send.await_args_list if "确认完工" in c.args[1]]
                self.assertEqual(
                    receipts,
                    [(GROUP.umo, "[旅伴] 确认完工")] if reason in ("instant", "chat", "respawn") else [],
                )
                self.assertFalse(self.spoken())
                self.assertFalse(self.s.companion.pending)

    async def test_finished_build_speech_replaces_receipt_but_never_masks_a_later_step(self):
        self.accompany()
        self.ctx.respond("以后下雨有地方躲啦！")
        await self.s.handle(GROUP, "build cabin", game=True)
        await self.s.on_engine("result", {"id": self.s.job.id, "index": 0, "ok": True, "detail": "确认完工"})
        await self.drain()
        self.send.assert_awaited_once_with(GROUP.umo, "[旅伴] 以后下雨有地方躲啦！")
        self.s.companion.clear(forget=True)
        self.s.companion.last_scene = -1e9
        await self.s.handle(GROUP, "build cabin -> give bread 1", game=True)
        await self.s.on_engine(
            "result", {"id": self.s.job.id, "index": 1, "ok": True, "detail": "有其他拾取者"}
        )
        await self.drain()
        self.ctx.llm_generate.assert_awaited_once()
        self.assertIn("别的家伙", self.spoken()[-1]["text"])

    async def test_material_followup_uses_fresh_inventory_and_the_same_speaker(self):
        bind(self.s.rooms, PRIVATE)
        mode = self.s.companion
        self.s.engine.rpc = AsyncMock(
            side_effect=[
                {
                    "summary": [["wooden_pickaxe", 2]],
                    "table": True,
                    "station": [0, 64, 5],
                    "missing": {"stick": 2},
                    "ready": False,
                },
                {
                    "summary": [["wooden_pickaxe", 2]],
                    "table": True,
                    "station": [0, 64, 5],
                    "missing": {},
                    "ready": True,
                },
                {"summary": [], "table": False, "missing": {"glass": 2}},
            ]
        )
        self.assertIn("stick ×2", await self.s.handle(GROUP, "做两把木镐还差什么？", game=True))
        self.assertIsNone(mode.recent_recipe(OTHER))
        self.assertIn("想做哪件", await self.s.handle(PRIVATE, "缺什么材料"))
        self.assertIn("材料和工作台条件符合", await self.s.handle(GROUP, "现在材料够了吗"))
        for call in self.s.engine.rpc.await_args_list[:2]:
            self.assertEqual(call.kwargs, {"op": "needs", "item": "wooden_pickaxe", "count": 2})
        self.assertIn("needs wooden_pickaxe 2", instructions(self.s, GROUP, "还差啥", {QUERY}))
        self.assertNotIn("wooden_pickaxe", instructions(self.s, GROUP, "还差啥", {CRAFT}))
        self.assertIn("glass ×2", await self.s.handle(GROUP, "搭个亭子材料够不够"))
        self.assertEqual(mode.recent_recipe(GROUP), {"op": "supplies", "item": "pavilion"})
        key = (GROUP.room, GROUP.uid)
        mode.topics[key] = (time.monotonic() - 0.1, *mode.topics[key][1:])
        self.assertIn("想做哪件", await self.s.handle(GROUP, "缺什么材料"))
        self.assertEqual(self.s.engine.rpc.await_count, 3)
        self.ctx.llm_generate.assert_not_called()
        self.assertIsNone(self.s.job)

    async def test_material_topic_resists_stale_or_empty_answers(self):
        started, finish = asyncio.Event(), asyncio.Event()

        async def rpc(method, **args):
            if args.get("op") == "recipe":
                if args["item"] == "stone":
                    return []
                if args["item"] == "iron_pickaxe":
                    started.set()
                    await finish.wait()
                return [{"table": True, "needs": [["stick", 2]], "makes": 1}]

        self.s.engine.rpc = rpc
        pending = asyncio.create_task(self.s.handle(GROUP, "查配方铁镐"))
        await asyncio.wait_for(started.wait(), 1)
        await self.s.handle(GROUP, "查配方木镐")
        self.assertIn("没有找到", await self.s.handle(GROUP, "查配方石头"))
        finish.set()
        await pending
        self.assertEqual(self.s.companion.recent_recipe(GROUP)["item"], "wooden_pickaxe")
        started.clear()
        finish.clear()
        pending = asyncio.create_task(self.s.handle(GROUP, "查配方铁镐"))
        await asyncio.wait_for(started.wait(), 1)
        self.s.revoke(GROUP.room)
        finish.set()
        with self.assertRaisesRegex(Refused, "失效"):
            await pending
        self.assertIsNone(self.s.companion.recent_recipe(GROUP))

    async def test_material_topic_from_job_is_forgotten_on_stop_and_change_of_world(self):
        for reason in ("stop", "reset", "revoke"):
            await self.s.handle(GROUP, "帮我做两把铁镐")
            self.assertEqual(
                self.s.companion.recent_recipe(GROUP), {"op": "needs", "item": "iron_pickaxe", "count": 2}
            )
            if reason == "stop":
                await self.s.stop()
            elif reason == "reset":
                self.s.reset(self.s.engine.state)
            else:
                self.s.revoke(GROUP.room)
            self.assertIsNone(self.s.companion.recent_recipe(GROUP))

    async def test_silent_build_still_reports_once_and_respects_task_settings(self):
        self.accompany()
        self.ctx.respond("SKIP")
        await self.s.handle(GROUP, "build cabin", game=True)
        await self.s.on_engine("result", {"id": self.s.job.id, "index": 0, "ok": True, "detail": "核对完工"})
        await self.drain()
        self.assertEqual([s["text"] for s in self.spoken()], ["搭好了，你过来看看？"])
        self.send.assert_awaited_once_with(GROUP.umo, "[旅伴] 核对完工")
        self.assertEqual(self.s.companion.stats["silent"], 1)
        self.s.companion.last_scene -= 500
        self.s.companion.last_cue.clear()
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, report_tasks=False)
        await self.s.handle(GROUP, "build camp", game=True)
        await self.s.on_engine(
            "result", {"id": self.s.job.id, "index": 0, "ok": True, "detail": "新任务完工"}
        )
        await self.drain()
        self.assertEqual(self.s.companion.stats["silent"], 2)
        self.assertEqual(len(self.spoken()), 1)
        self.send.assert_awaited_once()

    async def test_successful_build_replaces_duplicate_receipts(self):
        self.accompany()
        self.ctx.respond("快看，屋顶像不像蘑菇？")
        await self.s.handle(GROUP, "build cabin", game=True)
        await self.s.on_engine(
            "result", {"id": self.s.job.id, "index": 0, "ok": True, "detail": "已核对所有方块"}
        )
        await self.drain()
        self.assertEqual([s["text"] for s in self.spoken()], ["快看，屋顶像不像蘑菇？"])
        self.send.assert_awaited_once()
        self.assertIn("已核对所有方块", await self.s.handle(GROUP, "log"))
        self.assertEqual(self.s.companion.stats["spoken"], 1)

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

    async def test_lines_follow_host_persona_edits_without_another_model_call(self):
        self.ctx.respond(
            json.dumps(dict.fromkeys(["follow", "guard", "lost", "defend", "danger", "found"], "旧台词"))
        )
        await self.s.set_voice(GROUP, "on")
        self.accompany()
        pm = self.ctx.persona_manager
        pm.resolve_selected_persona.return_value = (
            "树精",
            {"name": "树精", "prompt": "同名角色，新提示词"},
            False,
        )
        self.assertTrue(self.cue("lost"))
        await self.drain()
        self.assertFalse(self.spoken())
        self.assertFalse(self.s.voices)
        self.ctx.llm_generate.assert_awaited_once()
        await self.s.set_voice(GROUP, "on")
        pm.resolve_selected_persona.return_value = ("小鹿", {"name": "小鹿", "prompt": "你是鹿"}, False)
        reply = await self.s.handle(GROUP, "跟着我", game=True)
        self.assertNotIn("旧台词", reply)
        self.assertFalse(self.s.voices)
        self.assertEqual(self.ctx.llm_generate.await_count, 2)

    async def test_local_ignores_llm(self):
        ok, reply, mirror = await self.s.qq(GROUP, "/mp 跟着我", "f")
        self.assertTrue(ok and not mirror and "跟随" in reply)
        self.assertEqual(
            self.s.engine.sent[-1][1]["actions"],
            [{"op": "follow", "player": "Alex", "uuid": UUID.replace("-", "")}],
        )
        await self.s.qq(GROUP, "Scout，停下！", "g")
        self.assertIn(("stop", {"hard": True}), self.s.engine.sent)
        self.assertIsNone(self.s.job)
        self.assertEqual(await self.s.qq(GROUP, "mp 跟着我", "f"), (True, "", False))
        self.ctx.llm_generate.assert_not_called()

    async def test_local_sequence_no_llm_and_no_partial_execution(self):
        await self.s.qq(GROUP, "/mp 先砍3根原木，然后合成8块木板，再跟着我", "sequence")
        self.assertEqual([s["op"] for s in self.s.job.actions], ["collect", "craft", "follow"])
        self.assertEqual(self.s.job.actions[-1]["player"], "Alex")
        self.assertIn("Alex", await self.s.handle(GROUP, "whoami"))
        for line in ("砍3根原木 -> cmd time set day", "保护 Alex → 急停", "先装备木镐再存入2块石头"):
            with self.subTest(line), self.assertRaises(Refused):
                await self.s.handle(GROUP, line)
        self.assertEqual([k for k, _ in self.s.engine.sent], ["action"])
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

    async def test_game_only_visitor_cannot_take_control_or_read_qq(self):
        self.s.rooms.forget(GROUP.room)
        self.s.journal.remember(GROUP.room, "QQ", "秘密用户", "私有的记录")
        self.s.engine.state.update(inventory={"secret_diamond": 9}, pos=[45678, 64, 76543])
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, alias="爱丽丝")
        self.ctx.respond('{"say":"听着呢。","actions":[{"op":"command","text":"time set day"}]}')
        self.chat("天黑了")
        self.chat("爱丽丝，你好呀")
        self.chat("你在听吗")
        await self.drain()
        self.ctx.llm_generate.assert_awaited_once()
        req = self.ctx.llm_generate.await_args.kwargs
        self.assertIn(self.ctx.prompt, req["system_prompt"])
        self.assertEqual(req["chat_provider_id"], "actor")
        self.assertEqual(json.loads(req["prompt"])["当前请求"], "你好呀，你在听吗")
        for secret in ("私有的记录", "QQ称呼", "secret_diamond", "45678", "天黑了"):
            self.assertNotIn(secret, req["prompt"])
        self.assertEqual(
            self.spoken()[0], {"text": "听着呢。", "recipient": "Alex", "uuid": UUID.replace("-", "")}
        )
        self.assertIsNone(self.s.job)
        self.assertIsNone(self.s.owner)
        self.assertEqual(self.s.ticket, 0)
        self.send.assert_not_awaited()
        self.chat("跟着我")
        await self.drain()
        self.assertIn("听着呢。", self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.assertIsNone(self.s.job)
        self.assertEqual(self.s.ledger.report(1)["rows"][0]["role"], "visitor")

    async def test_visitor_public_private_uuid_and_qq_boundaries(self):
        self.ctx.respond("我刚才在看星星。")
        guest = {"name": "Lily", "uuid": "f" * 32}
        self.chat("树精，篝火还亮吗", **guest)
        await self.drain()
        self.assertIn("篝火", self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.send.reset_mock()
        self.chat("悄悄话", private=True, **guest)
        await self.drain()
        self.send.assert_not_awaited()
        self.assertNotIn("篝火", self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.assertEqual(self.spoken()[-1]["to"], "Lily")
        self.assertEqual(self.spoken()[-1]["uuid"], "f" * 32)
        self.chat("现在呢", **guest)
        await self.drain()
        prompt = self.ctx.llm_generate.await_args.kwargs["prompt"]
        self.assertIn("篝火", prompt)
        self.assertNotIn("悄悄话", prompt)
        self.chat("大家看这里")
        self.chat("有人在吗", **guest)
        self.chat("Scout，天黑啦", name="Bean", uuid="d" * 32)
        await self.drain()
        self.assertEqual(self.ctx.llm_generate.await_count, 4)
        self.assertNotIn("篝火", self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.chat("Scout，跟着我", name="Unknown", uuid="")
        self.chat("Scout，停下", **guest)
        self.chat("不用回复", **guest)
        await self.drain()
        self.assertEqual(self.ctx.llm_generate.await_count, 4)
        self.assertNotIn("stop", [m for m, _ in self.s.engine.sent])

    async def test_simultaneous_visitors_separate_histories_and_names(self):
        self.s.rooms.forget(GROUP.room)
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, chat_provider="", followup_turns=-1, alias="爱丽丝")
        self.ctx.respond("在呢。")
        self.chat("爱丽丝？")
        self.chat("晚上好，爱丽丝！", name="Lily", uuid="f" * 32)
        await self.drain()
        self.assertEqual({a["text"] for a in self.spoken()}, {"Alex，在呢。", "Lily，在呢。"})
        self.assertEqual(self.ctx.llm_generate.await_count, 2)
        self.ctx.get_current_chat_provider_id.assert_awaited_with(None)
        self.assertEqual(
            {json.loads(call.kwargs["prompt"])["当前请求"] for call in self.ctx.llm_generate.await_args_list},
            {"你好", "晚上好"},
        )
        for idx in range(5):
            self.chat(f"第{idx}天", name="Lily", uuid="f" * 32)
        await self.drain()
        self.assertEqual(self.ctx.llm_generate.await_count, 3)
        latest = json.loads(self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.assertIn("第4天", latest["当前请求"])
        self.assertNotIn("Alex", str(latest))
        self.assertIn("晚上好", str(latest))
        self.assertFalse(self.s.owner)
        self.send.assert_not_awaited()

    async def test_visitor_ends_topic_while_provider_is_busy(self):
        self.s.rooms.forget(GROUP.room)
        started, done = asyncio.Event(), asyncio.Event()

        async def slow(**_):
            started.set()
            await done.wait()
            return SimpleNamespace(role="assistant", completion_text="迟到的回答")

        self.ctx.llm_generate.side_effect = slow
        self.chat("Scout，有空吗")
        await asyncio.wait_for(started.wait(), 2)
        self.chat("先不聊了")
        done.set()
        await self.drain()
        self.assertFalse(self.spoken())
        self.assertFalse(self.s.visitors.history.lines)

    async def test_visitor_relay_off_and_disabled(self):
        self.s.rooms.edit(GROUP.room, "off", "bound", True)
        self.ctx.respond("好久不见")
        self.chat("Scout，跟着我")
        await self.drain()
        self.assertEqual(self.spoken()[-1]["text"], "好久不见")
        self.assertIsNone(self.s.job)
        self.send.assert_not_awaited()
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, visitor_chat=False)
        self.chat("Scout，你在做什么")
        self.chat("你在做什么", private=True)
        await self.drain()
        self.ctx.llm_generate.assert_awaited_once()

    async def test_visitor_late_reply_dropped_after_stop(self):
        entered, finish = asyncio.Event(), asyncio.Event()

        async def slow(**_):
            entered.set()
            await finish.wait()
            return SimpleNamespace(completion_text="旧回复", role="assistant")

        self.ctx.llm_generate.side_effect = slow
        self.chat("等我一会", private=True, name="Lily", uuid="f" * 32)
        await asyncio.wait_for(entered.wait(), 2)
        await self.s.stop()
        finish.set()
        await self.drain()
        self.assertFalse(self.spoken())
        self.assertFalse(self.s.visitors.history.lines)

    async def test_survival_uses_the_requested_goal_and_live_feedback(self):
        self.s.auto_paused = True
        self.s.engine.state["suspended"] = True
        self.assertIn("自由生存", await self.s.handle(GROUP, "自己去生存吧，优先做石镐"))
        self.assertEqual(self.s.engine.sent[-1], ("resume_auto", {"solo": True}))
        self.s.engine.state["suspended"] = False
        self.s.engine.rpc = AsyncMock(
            return_value={"resources": [["stone", 2, 64, 4]], "needsTool": ["stone"]}
        )
        self.ctx.respond('{"actions":[{"op":"collect","item":"logs","count":3}]}')
        await self.s.autonomy_once()
        first = self.ctx.llm_generate.await_args.kwargs
        self.assertIn("优先做石镐", first["prompt"])
        self.assertIn("needsTool", first["prompt"])
        self.assertNotIn("max_tokens", first)
        self.assertTrue(self.s.job.autonomous)
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": False, "index": 0, "detail": "树冠消失"})
        self.s.last_autonomy = 0
        self.ctx.respond('{"actions":[{"op":"go","pos":[5,64,5]}]}')
        await self.s.autonomy_once()
        second = self.ctx.llm_generate.await_args.kwargs
        self.assertIn("树冠消失", second["prompt"])
        self.assertIn("logs", second["prompt"])
        self.assertEqual(self.s.job.actions, [{"op": "go", "pos": [5, 64, 5]}])
        await self.s.stop()
        self.assertEqual(self.s.priority, "")
        self.assertTrue(self.s.auto_paused)

    async def test_model_can_start_focused_autonomy_but_cannot_borrow_a_dig_order(self):
        self.ctx.respond('{"actions":[{"op":"autonomy","mode":"survival","goal":"优先准备食物"}]}')
        self.assertIn("自由生存", await self.s.handle(GROUP, "接下来你自己在这里生活，先找吃的", game=True))
        self.assertEqual(self.s.priority, "优先准备食物")
        self.ctx.respond('{"actions":[{"op":"dig","pos":[2,64,1],"ordered":true}]}')
        with self.assertRaises(Refused):
            await self.s.autonomy_once()
        self.assertIsNone(self.s.job)

    async def test_receipts_survive_planning_rejections_and_an_early_result(self):
        for reason in ("empty", "invalid", "denied", "early"):
            self.send.reset_mock()
            self.s.engine.submit_action = AsyncMock(return_value=True)
            if reason == "early":

                async def immediate(ticket, **kw):
                    for _ in range(2):
                        await self.s.on_engine("result", {"id": kw["id"], "ok": True, "detail": "木板完工"})

                self.s.engine.submit_action.side_effect = immediate
            await self.s.handle(GROUP, "craft planks 4")
            if reason != "early":
                job = self.s.job
                if reason == "empty":
                    self.ctx.respond('{"say":"好呀","actions":[]}')
                    await self.s.handle(GROUP, "plan 有什么建议")
                elif reason == "invalid":
                    with self.assertRaises(Refused):
                        await self.s.handle(GROUP, "go 800 64 0")
                else:
                    self.s.engine.submit_action.side_effect = Refused("正在进食")
                    with self.assertRaises(Refused):
                        await self.s.handle(GROUP, "collect logs 2")
                self.assertIs(self.s.job, job)
                for _ in range(2):
                    await self.s.on_engine("result", {"id": job.id, "ok": True, "detail": "木板完工"})
            await self.drain()
            self.send.assert_awaited_once_with(GROUP.umo, "[旅伴] 木板完工")
            self.assertIsNone(self.s.job)

    async def test_direct_give_and_multi_step_receipts_never_claim_unobserved_pickups(self):
        for order, result in (
            ("give bread 1", {"proof": {"op": "give", "count": 0}}),
            ("give bread 1 -> follow", {"index": 1, "unconfirmed": 0}),
            (
                "give bread 1",
                {"proof": {"op": "give", "player": "Alex", "uuid": "1" * 32, "item": "bread", "count": 1}},
            ),
        ):
            with self.subTest(order=order):
                self.send.reset_mock()
                await self.s.handle(GROUP, order)
                await self.s.on_engine(
                    "result",
                    {"id": self.s.job.id, "ok": True, "detail": "看到 Alex 拾取了对应物品 ×1", **result},
                )
                await self.drain()
                self.send.assert_awaited_once()
                self.assertIn("未确认对方拾取", self.send.await_args.args[1])
                self.assertNotIn("已完成", await self.s.receipts(GROUP))
        self.assertEqual((await self.s.receipts(GROUP)).count("待核对"), 3)
        self.send.reset_mock()
        await self.s.handle(GROUP, "give bread 1")
        job = self.s.job
        await self.s.on_engine(
            "result",
            {
                "id": job.id,
                "ok": True,
                "proof": job.actions[0],
                "detail": "已向 Alex 抛出 bread ×1，看到 Alex 拾取了对应物品 ×1",
            },
        )
        await self.drain()
        self.assertIn("已完成", await self.s.receipts(GROUP))
        self.assertIn("看到 Alex", self.send.await_args.args[1])

    async def test_incomplete_combo_has_one_lookup_receipt_and_no_success(self):
        await self.s.handle(GROUP, "wait 1 -> wait 2")
        frame = {"id": self.s.job.id, "ok": True, "index": 0}
        await self.s.on_engine("result", frame)
        await self.s.on_engine("result", frame)
        await self.drain()
        self.send.assert_awaited_once()
        self.assertIn("未确认全部步骤", await self.s.receipts(GROUP))

    async def test_wait_and_come_report_completion_once_even_without_detail(self):
        for line in ("wait 60", "come"):
            self.send.reset_mock()
            await self.s.handle(GROUP, line)
            job = self.s.job
            for _ in range(2):
                await self.s.on_engine("result", {"id": job.id, "ok": True})
            await self.drain()
            self.send.assert_awaited_once()
            self.assertIn("已完成", self.send.await_args.args[1])

    async def test_engine_never_evicts_results_for_notices_and_reactions(self):
        engine = Engine(self.cfg, self.home, self.s.on_engine)
        engine.enqueue("result", {"id": "first"})
        for _ in range(300):
            for kind in ("notice", "chat", "reaction"):
                engine.enqueue(kind, {})
        engine.enqueue("result", {"id": "last"})
        self.assertLessEqual(engine._queue.qsize(), 91)
        results = [engine._queue.get_nowait() for _ in range(engine._queue.qsize())]
        self.assertEqual([data["id"] for _, event, data in results if event == "result"], ["first", "last"])

    async def test_spoken_build_completion_is_also_prioritized_on_qq(self):
        self.accompany()
        self.ctx.respond("房子建好啦！")
        for _ in range(8):
            self.s.journal.allow(("push", GROUP.room), 8, 12)
        await self.s.handle(GROUP, "build cabin", game=True)
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": True, "detail": "完成"})
        async with asyncio.timeout(2):
            while not self.spoken():
                await asyncio.sleep(0.01)
        self.s.journal.rates.clear()
        await self.drain()
        self.send.assert_awaited_once_with(GROUP.umo, "[旅伴] 房子建好啦！")

    async def test_receipts_queue_ahead_of_busy_relay_and_revoke_on_world_change(self):
        room = self.s.rooms.active(GROUP.room)
        rates = self.s.journal
        for _ in range(8):
            self.assertTrue(rates.allow(("push", GROUP.room), 8, 12))
        await self.s.handle(GROUP, "craft planks 4")
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": True, "detail": "排队回执"})
        await asyncio.sleep(0)
        self.send.assert_not_awaited()
        rates.rates.clear()
        await self.s.publish(room, "[MC] 普通群聊")
        await self.drain()
        self.send.assert_awaited_once_with(GROUP.umo, "[旅伴] 排队回执")
        rates.rates.clear()
        for _ in range(8):
            rates.allow(("push", GROUP.room), 8, 12)
        await self.s.handle(GROUP, "craft planks 4")
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": True, "detail": "旧会话"})
        await asyncio.sleep(0)
        await self.s.unlink(GROUP.room, GROUP.uid)
        await asyncio.gather(*self.s.tasks, return_exceptions=True)
        self.send.assert_awaited_once()

    async def test_server_profiles_are_persistent_and_scoped_to_the_player(self):
        cfg = FakeConfig()
        panel = Dashboard(self.s, cfg)

        async def command(op, **kw):
            return await panel.control({"op": op, "revision": panel.revision, **kw})

        await self.s.rooms.save()
        await command("bookmark", name="旧服")
        await command(
            "bookmark",
            name="旅行",
            server={"host": "second.local", "port": 25571, "username": "Birch", "view_distance": "short"},
        )
        await command("bookmark", name="旅行服", previous="旅行", server=panel.profiles["旅行"])
        self.assertEqual(panel.active_profile, "旧服")
        self.assertNotIn("旅行服", await self.s.handle(GROUP, "servers"))
        self.assertIn("旅行服", await self.s.handle(ADMIN, "servers"))
        self.assertNotIn("second.local", await self.s.handle(ADMIN, "servers"))
        with self.assertRaises(Refused):
            await self.s.handle(GROUP, "server 旅行服")
        with self.assertRaises(Refused):
            await command("bookmark", name="错", server={"host": "x", "allow_commands": True})
        self.assertTrue(self.s.engine.online)
        await self.s.handle(ADMIN, "server 旅行服")
        self.assertFalse(self.s.engine.desired)
        self.assertFalse(self.s.rooms.link(GROUP))
        self.assertEqual(cfg["view_distance"], "short")
        bind(self.s.rooms)
        await self.s.rooms.save()
        self.assertIn("旧服", await self.s.handle(GROUP, "servers"))
        await self.s.handle(GROUP, "server 旧服")
        self.assertEqual(self.s.cfg, self.cfg)
        self.assertEqual(self.s.rooms.link(GROUP).player, "Alex")
        self.assertEqual(panel.profiles, Dashboard(self.s, cfg).profiles)
        await command("remove_bookmark", name="旅行服")
        self.assertEqual(set(Dashboard(self.s, cfg).profiles), {"旧服"})

    async def test_autonomy_has_no_owner_or_qq_and_yields_to_actions(self):
        self.s.rooms.forget(GROUP.room)
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, autonomy_mode="survival")
        self.ctx.respond('{"say":"要出发啦","actions":[{"op":"gear"}]}')
        self.s.journal.remember(GROUP.room, "QQ", "小树", "这句不能进入自主提示")
        await self.s.autonomy_once()
        self.assertTrue(self.s.job.autonomous)
        self.assertEqual(self.s.ticket, 0)
        self.assertIsNone(self.s.owner)
        self.assertIsNone(self.s.active_peer)
        self.assertEqual(self.s.lease, 0)
        self.assertFalse(self.s.engine.sent[-1][1]["admin"])
        self.assertEqual(self.ctx.llm_generate.await_args.kwargs["chat_provider_id"], "planner")
        self.assertNotIn("这句不能", self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.assertFalse(self.spoken())
        self.assertEqual(self.s.ledger.report(1)["rows"][0]["role"], "autonomy")
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": False, "detail": "缺材料"})
        self.s.last_autonomy = 0
        self.s.cfg = self.s.brain.cfg = replace(self.s.cfg, autonomy_provider="survivor")
        await self.s.autonomy_once()
        self.assertIn("缺材料", self.ctx.llm_generate.await_args.kwargs["prompt"])
        self.assertEqual(self.ctx.llm_generate.await_args.kwargs["chat_provider_id"], "survivor")
        bind(self.s.rooms)
        await self.s.handle(GROUP, "跟着我")
        self.assertEqual(self.s.job.actions[0]["op"], "follow")
        self.assertFalse(self.s.job.autonomous)
        self.assertEqual(self.s.engine.action_latest, 3)

    async def test_autonomy_waits_for_player_and_stays_paused_through_reconnect(self):
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, autonomy_mode="survival", autonomy_interval=1)
        started, done = asyncio.Event(), asyncio.Event()

        async def slow(**_):
            started.set()
            await done.wait()
            return SimpleNamespace(role="assistant", completion_text='{"actions":[],"say":"稍等"}')

        self.ctx.llm_generate.side_effect = slow
        task = asyncio.create_task(self.s.think(GROUP, "准备一下去冒险", "plan"))
        await asyncio.wait_for(started.wait(), 2)
        self.s.last_user_action = 0
        await self.s.autonomy_once()
        self.assertEqual(self.ctx.llm_generate.await_count, 1)
        done.set()
        await task
        self.assertEqual(self.s.player_plans, 0)
        await self.s.change_autonomy("assist")
        self.s.reset(self.s.engine.state)
        self.assertEqual(self.s.autonomy_mode, "assist")
        await self.s.stop()
        self.s.reset({})
        self.assertTrue(self.s.auto_paused)
        await self.s.autonomy_once()
        self.assertEqual(self.ctx.llm_generate.await_count, 1)
        await self.s.handle(GROUP, "jump")
        self.assertFalse(self.s.auto_paused)

    async def test_idle_and_assist_guards(self):
        self.ctx.respond('{"say":"","actions":[{"op":"gear"}]}')
        for escort in (
            None,
            {"mode": "nearby", "near": True},
            {"mode": "follow", "player": "Alex", "near": False},
            {"mode": "guard", "player": "Alex", "near": True, "lost": True},
        ):
            self.s.engine.state.update(escort=escort)
            await self.s.autonomy_once()
        self.accompany()
        for k, v in (("suspended", True), ("reflex", "避险"), ("task", {"op": "build"})):
            self.s.engine.state[k] = v
            await self.s.autonomy_once()
            self.s.engine.state.pop(k)
        self.ctx.llm_generate.assert_not_awaited()
        await self.s.autonomy_once()
        self.assertTrue(self.s.job.autonomous)
        self.assertEqual(self.s.active_peer, GROUP)
        self.assertEqual(self.s.engine.sent[-1][1]["escort"], "Alex")
        self.assertIsNone(self.s.owner)
        await self.s.stop(False)
        self.s.last_autonomy = 0
        await self.s.autonomy_once()
        self.ctx.llm_generate.assert_awaited_once()

    async def test_autonomy_stale_plan_cannot_override_player_or_new_mode(self):
        for cause in ("stop", "session", "player", "mode", "escort", "reflex"):
            with self.subTest(cause):
                self.s.reset({})
                self.accompany()
                self.s.last_autonomy = self.s.last_user_action = 0
                self.s.engine.state.pop("reflex", None)
                self.s.engine.sent.clear()
                self.s.auto_paused = False

                async def interrupt(cause=cause, **_):
                    if cause == "stop":
                        await self.s.stop()
                    elif cause == "player":
                        await self.s.handle(GROUP, "jump")
                    elif cause == "mode":
                        await self.s.change_autonomy("off")
                    elif cause == "escort":
                        self.s.engine.state["escort"]["player"] = "Lily"
                    elif cause == "reflex":
                        self.s.engine.state["reflex"] = "避险"
                    else:
                        self.s.engine.session += 1
                    return SimpleNamespace(role="assistant", completion_text='{"actions":[{"op":"gear"}]}')

                self.ctx.llm_generate.side_effect = interrupt
                with self.assertRaises(Refused):
                    await self.s.autonomy_once()
                self.assertFalse(any(args.get("autonomous") for _, args in self.s.engine.sent))
                self.assertEqual(self.s.cfg.autonomy_mode, "assist")

    async def test_public_call_recognizes_private_binding_without_a_model_or_group(self):
        self.s.rooms.forget(GROUP.room)
        peer = replace(PRIVATE, platform="qq_official")
        link = bind(self.s.rooms, peer)
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, alias="旅伴", max_calls_hour=0, visitor_chat=False)
        self.assertIsNone(local("你在跟着我吗？"))
        self.assertIsNone(local("砍一根木头？"))
        self.chat("旅伴跟着我？", name="NewName", uuid=UUID.upper())
        await self.drain()
        self.assertEqual(self.s.job.peer.platform, "minecraft")
        self.assertEqual(link.player, "NewName")
        action = self.s.job.actions[0]
        self.assertEqual((action["op"], action["player"], action["uuid"]), ("follow", "NewName", link.uuid))
        self.assertEqual(self.spoken()[-1]["recipient"], "NewName")
        self.assertEqual(self.spoken()[-1]["uuid"], link.uuid)
        self.assertNotIn(PRIVATE.room, self.s.companion.windows)
        self.chat("保护我", name="Another", uuid="f" * 32)
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "follow")
        self.chat("!mp guard", name="NewName")
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "guard")
        self.chat("Scout，停下", name="NewName")
        await self.drain()
        self.assertIsNone(self.s.job)
        self.ctx.llm_generate.assert_not_called()
        self.assertTrue(all(msg["recipient"] == "NewName" and "to" not in msg for msg in self.spoken()))
        self.send.assert_not_awaited()

    async def test_private_grant_on_public_chat_keeps_dialogue_and_receipts_private(self):
        self.s.rooms.unlink(GROUP.room, GROUP.uid)
        bind(self.s.rooms, PRIVATE)
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, private_public_mode="whisper")
        self.s.journal.remember(PRIVATE.room, "QQ", PRIVATE.name, "私下商量的地点")
        self.ctx.respond('{"say":"去私下商量的地点","actions":[{"op":"follow"}]}')
        self.chat("普通公屏聊天")
        self.chat("树精，出发的时候能陪我一起走吗")
        self.chat("大家吃了没")
        await self.drain()
        self.assertEqual(self.s.job.peer, PRIVATE)
        self.assertEqual(self.s.job.actions[0]["op"], "follow")
        self.assertFalse(self.s.job.peer.admin)
        self.ctx.llm_generate.assert_awaited_once()
        prompt = self.ctx.llm_generate.await_args.kwargs["prompt"]
        self.assertIn("私下商量的地点", prompt)
        self.assertNotIn("普通公屏聊天", prompt)
        self.assertNotIn("大家吃了没", prompt)
        self.assertEqual([msg["to"] for msg in self.spoken()], ["Alex"])
        self.assertNotIn("私下商量", str(self.s.journal.lines[GROUP.room]))
        self.assertNotIn("普通公屏聊天", str(self.s.journal.lines[PRIVATE.room]))
        self.assertNotIn("大家吃了没", str(self.s.journal.lines[PRIVATE.room]))
        for call in self.send.await_args_list:
            if call.args[0] == GROUP.umo:
                self.assertNotIn("私下商量", call.args[1])
            if call.args[0] == PRIVATE.umo:
                self.assertNotIn("普通公屏聊天", call.args[1])
                self.assertNotIn("大家吃了没", call.args[1])

    async def test_public_call_prefers_group_once_even_when_private_grant_was_active(self):
        self.s.rooms.forget(GROUP.room)
        bind(self.s.rooms, PRIVATE)
        bind(self.s.rooms, GROUP)
        self.s.active_peer = PRIVATE
        self.chat("Scout，跟着我")
        await self.drain()
        self.assertEqual(self.s.job.peer, GROUP)
        self.assertEqual([op for op, _ in self.s.engine.sent].count("action"), 1)
        self.assertNotIn(PRIVATE.room, self.s.journal.lines)
        self.assertNotIn("to", self.spoken()[0])
        self.assertTrue(all(call.args[0] == GROUP.umo for call in self.send.await_args_list))

    async def test_public_private_grant_requires_live_link_and_permission_and_never_qq_admin(self):
        self.s.rooms.forget(GROUP.room)
        bind(self.s.rooms, replace(PRIVATE, admin=True))
        self.ctx.respond('{"say":"你好","actions":[{"op":"follow"}]}')
        self.chat("Scout，跟着我", uuid="")
        self.chat("Scout，跟着我", uuid="a" * 32)
        await self.drain()
        self.assertEqual(self.spoken()[-1]["recipient"], "Alex")
        self.assertNotIn(PRIVATE.room, self.s.journal.lines)
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, visitor_chat=False)
        for i, settings in enumerate(
            (("off", "bound", True), ("prefix", "admin", True), ("all", "bound", False))
        ):
            self.s.rooms.edit(PRIVATE.room, *settings)
            self.chat(("Scout，跟着我", "Scout，保护我", "!mp follow")[i])
            await self.drain()
        self.assertNotIn(PRIVATE.room, self.s.journal.lines)
        self.s.rooms.edit(PRIVATE.room, "prefix", "bound", True)
        self.chat("!mp cmd time set day")
        await self.drain()
        self.assertEqual(self.spoken()[-1]["recipient"], "Alex")
        self.chat("树精，跟我走")
        await self.s.unlink(PRIVATE.room, PRIVATE.uid)
        self.chat("Scout，跟我走")
        await self.drain()
        self.assertFalse(any(op == "action" for op, _ in self.s.engine.sent))
        self.assertIsNone(self.s.owner)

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
        self.assertEqual(
            {(x["to"], x["uuid"]) for x in self.spoken()},
            {("Lily", "e" * 32), ("Alex", UUID.replace("-", ""))},
        )
        self.assertEqual(self.s.job.actions[0]["op"], "follow")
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
        self.s.game_chat({"player": "Alex", "uuid": "", "text": "树精，跟着我"})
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
        self.assertFalse(available(self.s, OTHER, "帮忙采集"))
        names = available(self.s, GROUP, "你好吗")
        self.assertEqual(names, {SESSION, ACTION, QUERY, BUILD, SAY, GATHER, CRAFT, ITEMS, COMBAT})
        self.assertNotIn(PROPOSE, names)
        self.assertIn(PROPOSE, available(self.s, ADMIN, "调到白天"))
        self.assertIn("Alex", instructions(self.s, GROUP, "你在矿洞吗", names))
        self.assertNotIn("游戏快照", instructions(self.s, GROUP, "你在矿洞吗", names))
        await self.s.handle(GROUP, "guard")
        self.s.rooms.edit(GROUP.room, "prefix", "all", True)
        with self.assertRaises(Refused):
            await self.s.handle(OTHER, "go 2 64 2")
        await self.s.handle(OTHER, "stop")
        self.assertIsNone(self.s.owner)

    async def test_natural_qq_is_handled_by_astrbot_only(self):
        self.s.cfg = replace(self.s.cfg, alias="明月")
        for n, msg in enumerate(
            (
                "明月，跟我一会儿，好吗？",
                "你手头还有吃的吗？",
                "我迷路了",
                "给我面包",
                "跟着我",
                "Scout 帮我盖房",
            )
        ):
            self.assertEqual(await self.s.qq(GROUP, msg, str(n), wake=True), (False, "", False))
            self.assertIn(ACTION, available(self.s, GROUP, msg))
        self.ctx.llm_generate.assert_not_called()
        self.assertFalse(self.s.engine.sent)
        self.assertTrue((await self.s.qq(GROUP, "急停！", "s", wake=True))[0])
        self.assertEqual(self.s.engine.sent, [("stop", {"hard": True})])

    async def test_persona_stop_preempts_pending_actions_even_when_overheard(self):
        self.chat("树精，来我这")
        self.chat("树精，急停！")
        self.chat("有谁在吗", name="Other", uuid="e" * 32)
        await self.drain()
        self.assertEqual([m for m, _ in self.s.engine.sent if m in ("action", "stop")], ["stop"])
        self.assertFalse(self.s.companion.windows)
        self.ctx.llm_generate.assert_not_called()
        self.assertTrue((await self.s.qq(GROUP, "树精，快停！", "s", wake=True))[0])
        self.assertFalse((await self.s.qq(GROUP, "小鹿，快停！", "t", wake=True))[0])

    async def test_automatic_persona_name_and_optional_alias_are_independent(self):
        self.s.cfg = self.s.brain.cfg = replace(self.s.cfg, alias="阿星")

        def receive(line):
            self.s.game_chat({"player": "Alex", "uuid": UUID, "text": line})

        receive("树精，跟着我")
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "follow")
        pm = self.ctx.persona_manager
        pm.personas_v3.append({"name": "小鹿", "prompt": "你是鹿"})
        pm.resolve_selected_persona.return_value = ("小鹿", pm.personas_v3[-1], False)
        receive("树精，过来")
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "follow")
        receive("小鹿，保护我")
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "guard")
        receive("阿星，停下")
        await self.drain()
        self.assertIsNone(self.s.job)
        self.ctx.llm_generate.assert_not_called()
        self.ctx.respond('{"say":"我过来啦", "actions":[{"op":"come"}]}')
        receive("小鹿，过来陪我一会儿好吗")
        await self.drain()
        self.assertEqual(self.s.job.actions[0]["op"], "come")
        self.assertIn("你是鹿", self.ctx.llm_generate.await_args.kwargs["system_prompt"])
        self.assertNotIn("阿星", self.ctx.llm_generate.await_args.kwargs["system_prompt"])
        self.assertNotIn("小方", self.ctx.llm_generate.await_args.kwargs["system_prompt"])
        self.assertEqual(self.ctx.llm_generate.await_args.kwargs["chat_provider_id"], "actor")

    async def test_no_default_name_and_no_auto_wake_on_public_chat(self):
        self.ctx.persona_manager.personas_v3 = [{"name": "default"}]
        self.ctx.persona_manager.resolve_selected_persona.return_value = (
            "default",
            {"name": "default", "prompt": "原有提示"},
            False,
        )
        for msg in ["小方，跟着我", "default，跟着我", "过来陪我一会儿", "树精，来我这"]:
            self.s.game_chat({"player": "Alex", "uuid": UUID, "text": msg})
        await self.drain()
        self.ctx.llm_generate.assert_not_called()
        self.assertFalse(self.s.engine.sent)

    async def test_optional_game_context_and_identity(self):
        self.s.cfg = replace(self.s.cfg, native_snapshot=True)
        self.s.journal.remember(GROUP.room, "MC", "Alex", "刚挖到矿")
        self.s.journal.remember(PRIVATE.room, "MC", "Alex", "私聊片段")
        hint = instructions(self.s, GROUP, "真的吗？", {QUERY})
        self.assertIn("刚挖到矿", hint)
        self.assertNotIn("私聊片段", hint)
        self.assertNotIn("刚挖到矿", instructions(self.s, GROUP, "真的吗？", {ACTION}))
        self.assertNotIn(GROUP.uid, hint)
        self.assertNotIn(UUID, hint)

    async def test_native_action_and_build_contracts(self):
        for name, line in [
            (QUERY, "command time set day"),
            (ACTION, "build cabin"),
            (ACTION, "prepare camp"),
            (ACTION, "status"),
            (BUILD, "follow"),
            (BUILD, "prepare cabin -> cmd time set day"),
            (ACTION, "come -> invalid"),
            (BUILD, 'design {"op":"command"}'),
        ]:
            with self.subTest(name=name, line=line), self.assertRaises(Refused):
                parse_plan(name, line)
        self.assertEqual(
            [x["op"] for x in parse_plan(ACTION, "come -> give bread 2 -> follow")],
            ["come", "give", "follow"],
        )
        self.assertEqual(
            [x["op"] for x in parse_plan(BUILD, "prepare cabin -> build cabin")], ["prepare", "build"]
        )
        plan = parse_plan(BUILD, 'design {"palette":{"A":"oak_planks"},"layers":[["AA"]],"pos":[3,64,5]}')
        self.assertEqual(validate(plan, self.cfg, STATE)[0]["pos"], [3, 64, 5])

    async def test_resource_scan_and_equipment_are_local_and_authorized(self):
        with self.assertRaises(Refused):
            await self.s.qq(OTHER, "/mp inventory", "unbound")
        with self.assertRaises(Refused):
            parse_plan(ACTION, "cmd time set day")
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

    async def test_model_plans_from_game_reach_engine_with_one_trace(self):
        self.ctx.respond('{"actions":[{"action":"FOLLOW","arguments":{"target":"me"}}]}')
        self.chat("Scout，咱们沿着河一直走好不好")
        await self.drain()
        job = self.s.job
        self.assertEqual(job.actions[0]["player"], "Alex")
        self.assertTrue(job.actions[0].get("uuid"))
        await self.s.on_engine("notice", {"id": job.id, "text": "门已打开，继续通行"})
        await self.s.on_engine("result", {"id": job.id, "ok": True, "index": 0})
        related = [n for n in self.s.notes if n["trace"] == job.trace]
        self.assertTrue(job.trace)
        messages = "\n".join(n["text"] for n in related)
        for part in ("MC 公屏", "已兼容动作字段", "引擎已接单", "跟随 Alex", "已完成", "门已打开"):
            self.assertIn(part, messages)
        self.assertNotIn("沿着河", messages)
        self.assertNotIn(UUID, messages)
        self.assertNotIn(GROUP.uid, messages)

    async def test_bad_second_step_never_starts_first_and_explains_the_failure(self):
        self.ctx.respond('{"actions":[{"op":"jump"},{"type":"collect"}]}')
        self.chat("Scout，咱们一起摘点东西吧")
        await self.drain()
        self.assertFalse(any(k == "action" for k, _ in self.s.engine.sent))
        self.assertTrue(any("第 2 步" in n["text"] and n["level"] == "warning" for n in self.s.notes))
        self.assertIn("第 2 步", self.spoken()[-1]["text"])

    async def test_timeout_modes_and_backup_billing(self):
        brain = self.s.brain
        brain.cfg = replace(self.cfg, model_timeout=0, scene_timeout=900, fallback_provider="backup")
        ok = self.ctx.llm_generate.return_value
        self.ctx.llm_generate.side_effect = [TimeoutError("private endpoint"), ok]
        with patch("minepartner.brain.asyncio.timeout", wraps=asyncio.timeout) as timeout:
            _, steps = await brain.think(GROUP, STATE, "散步", "game")
            self.assertEqual([c.args[0] for c in timeout.call_args_list], [None, None])
        self.assertEqual(steps, [{"op": "follow"}])
        attempts = [c.kwargs for c in self.ctx.llm_generate.await_args_list]
        self.assertEqual([a["chat_provider_id"] for a in attempts], ["actor", "backup"])
        for key in ("system_prompt", "prompt"):
            self.assertEqual(attempts[0][key], attempts[1][key])
        self.assertEqual(brain.usage()["hour"], 2)
        self.assertEqual(brain.latest["game"]["result"], "供应商请求超时")
        self.assertEqual(brain.latest["game/backup"]["result"], "已回复")
        self.assertNotIn("private endpoint", str(self.s.notes))
        self.ctx.respond("SKIP")
        with patch("minepartner.brain.asyncio.timeout", wraps=asyncio.timeout) as timeout:
            self.assertFalse(await brain.scene(GROUP, STATE, "雨", lambda: True))
            self.assertEqual(timeout.call_args.args, (900,))
        self.assertEqual(brain.usage()["scene_hour"], 1)
        self.assertEqual(sum(r["records"] for r in self.s.ledger.report(1)["rows"]), 3)

    async def test_local_timeout_cancellation_duplicate_provider_and_invalidated_turn(self):
        brain = self.s.brain
        brain.cfg = replace(self.cfg, model_timeout=1, fallback_provider="actor")

        async def slow(**kwargs):
            await asyncio.sleep(3)

        self.ctx.llm_generate.side_effect = slow
        with self.assertRaisesRegex(Refused, "插件等待超时"):
            await brain.think(GROUP, STATE, "一起散步", "game")
        self.assertEqual(self.ctx.llm_generate.await_count, 1)
        brain.cfg = replace(self.cfg, fallback_provider="backup")
        self.ctx.llm_generate.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await brain.think(GROUP, STATE, "一起散步", "game")
        self.assertEqual(self.ctx.llm_generate.await_count, 2)
        self.assertFalse(brain.busy)
        current = True

        async def revoke(**kwargs):
            nonlocal current
            current = False
            raise TimeoutError

        self.ctx.llm_generate.side_effect = revoke
        with self.assertRaisesRegex(Refused, "本轮对话已结束"):
            await brain.think(GROUP, STATE, "一起散步", "game", guard=lambda: current)
        self.assertEqual(self.ctx.llm_generate.await_count, 3)
        self.assertNotIn("game/backup", brain.latest)

    async def test_wire_errors_are_classified_before_reaching_user_or_logs(self):
        engine = Engine(self.cfg, self.home, AsyncMock())
        engine.waiting[3] = asyncio.get_running_loop().create_future()
        engine.handle({"id": 3, "error": "untrusted confidential value"})
        with self.assertRaisesRegex(Refused, "引擎拒绝请求") as caught:
            await engine.waiting[3]
        self.assertNotIn("confidential", str(caught.exception))
        self.s.engine.state["escort"] = {"mode": "guard", "player": "Alex"}
        await self.s.on_engine("notice", {"text": "门未打开，可能受到保护，正在绕行"})
        self.assertIn("护卫 Alex · 门未打开", self.s.notes[0]["text"])
        self.assertEqual(self.s.notes[0]["level"], "warning")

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
        self.assertEqual(
            {r["role"]: (r["provider"], r["total"]) for r in self.s.ledger.report(1)["rows"]},
            {
                "chat": ("actor", 73),
                "plan": ("planner", 73),
                "replan": ("repair", 73),
                "build": ("builder", 73),
            },
        )
        brain = Brain(self.ctx, replace(self.cfg, max_calls_hour=0), self.s.rooms, self.s.journal)
        with self.assertRaises(Refused):
            await brain.think(GROUP, STATE, "hello", "chat")

    async def test_direct_usage_and_errors(self):
        brain = self.s.brain
        self.ctx.get_provider_by_id = lambda _: SimpleNamespace(get_model=lambda: "configured")
        success = SimpleNamespace(
            usage=SimpleNamespace(input_other=30, input_cached=10, output=20),
            raw_completion=SimpleNamespace(model="actual"),
            completion_text="SKIP",
        )
        self.ctx.llm_generate = AsyncMock(
            side_effect=[success, RuntimeError("offline"), asyncio.CancelledError]
        )
        self.assertEqual(await brain.scene(GROUP, STATE, "入夜", lambda: True), "")
        with self.assertRaises(Refused):
            await brain.think(GROUP, STATE, "一起玩", "chat")
        with self.assertRaises(asyncio.CancelledError):
            await brain.think(GROUP, STATE, "去河边", "plan")
        with self.assertRaises(Refused):
            await brain.scene(GROUP, STATE, "走散", lambda: False)
        rows = {r["role"]: r for r in self.s.ledger.report(7)["rows"]}
        self.assertEqual(
            (rows["scene"]["model"], rows["scene"]["total"], rows["scene"]["cached"]), ("actual", 60, 10)
        )
        self.assertEqual((rows["chat"]["model"], rows["chat"]["failed"]), ("configured", 1))
        self.assertEqual((rows["plan"]["cancelled"], rows["plan"]["reported"]), (1, 0))
        self.assertEqual((brain.usage()["tokens"], self.s.ledger.overview()["records"]), (60, 3))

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

    async def test_admin_default_direct_preview_and_optional_confirmation(self):
        s = self.s
        self.assertFalse(s.cfg.confirm_commands)
        self.ctx.respond('{"actions":[{"op":"command","text":"time set day"}]}')
        for peer, game in ((GROUP, False), (ADMIN, True)):
            with self.assertRaises(Refused):
                await s.handle(peer, "cmd time set day", game=game)
        self.assertFalse(s.engine.sent)
        self.assertIn("尚未执行", await s.handle(ADMIN, "previewcmd 帮我调白天"))
        self.assertFalse(s.engine.sent)
        self.assertIn("已提交", await s.handle(ADMIN, "suggest 帮我调白天"))
        self.assertIn("已提交", await s.handle(ADMIN, "cmd time set night"))
        s.cfg = s.brain.cfg = replace(s.cfg, confirm_commands=True)
        self.assertIn("尚未执行", await s.handle(ADMIN, "cmd weather clear"))
        self.assertEqual(len(s.engine.sent), 2)
        code = s.proposals[ADMIN.room, ADMIN.uid][1]
        with self.assertRaises(Refused):
            await s.handle(replace(OTHER, admin=True), "approve " + code)
        await s.handle(ADMIN, "approve " + code)
        self.assertEqual(len(s.engine.sent), 3)
        self.assertEqual(s.engine.sent[-1][1]["actions"], [{"op": "command", "text": "weather clear"}])

    async def test_commands(self):
        self.s.cfg = self.s.brain.cfg = replace(self.cfg, confirm_commands=True)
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
        self.s.engine.on_chat({"player": "Alex", "uuid": UUID, "text": "Scout，急停！"})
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

    async def test_connect_can_preserve_standby_through_reload(self):
        panel = Dashboard(self.s, FakeConfig())
        await panel.control({"op": "disconnect"})
        engine = self.s.engine
        engine.reason = "连接中"
        request = {"revision": panel.revision, "op": "connect", "paused": True}
        engine.start = AsyncMock(side_effect=Refused("offline"))
        with self.assertRaises(Refused):
            await panel.control(request)
        self.assertFalse(self.s.auto_paused)
        engine.start = AsyncMock()
        await panel.control(request)
        self.assertTrue(self.s.auto_paused)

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
        request["revision"] = panel.revision
        save = {**request, "op": "save", "settings": {"host": "other.example"}}
        with self.assertRaises(Refused):
            await panel.control(save)
        await panel.control({"op": "disconnect"})
        await panel.control(save)
        self.assertEqual(panel.settings()["settings"]["host"], "other.example")
        self.assertEqual(panel.state()["rooms"], [])
        with self.assertRaises(Refused):
            await panel.control(save)
