"""Offline Forge profile, protocol and planner tests. No client or Minecraft server is started."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from minepartner.brain import compact, forge_hint
from minepartner.dashboard import Dashboard
from minepartner.diagnostics import engine_detail
from minepartner.engine import Engine
from minepartner.goals import unmet
from minepartner.intent import home_order, local, local_plan, material, product_order, scope_edits, validate
from minepartner.native import ACTION, GATHER, ITEMS, parse_plan
from minepartner.rooms import Peer
from minepartner.service import Service
from minepartner.settings import Refused, Settings


def config(**changes) -> Settings:
    return Settings.from_dict(
        {"transport": "forge", "version": "1.20.1", "username": "Alice", "host": "mc.example.org"} | changes
    )


class ForgePlanningTest(unittest.TestCase):
    def test_mining_orders_bind_the_players_own_request(self):
        for phrase, item, count in (
            ("往地下挖，找铁", "raw_iron", 1),
            ("往下挖找八颗钻石", "diamond", 8),
            ("帮我开条矿道找铜", "raw_copper", 1),
            ("向地下挖一条阶梯，找12个金矿", "raw_gold", 12),
            ("开一条矿道找煤", "coal", 1),
        ):
            expected = {"op": "prospect", "item": item, "count": count}
            self.assertEqual(local(phrase), expected)
            self.assertEqual(parse_plan(GATHER, f"prospect {item} {count}"), [expected])
            plan = product_order(phrase, [{"op": "collect", "item": "iron_ore", "count": 8}])
            self.assertEqual(plan, [expected])
            checked = validate(plan, config(), {})
            scope_edits(phrase, checked)
            self.assertEqual(checked, [{**expected, "tunnel": True}])
            for wrong in (
                "去挖铁",
                "如果往地下挖找铁呢",
                "别往地下挖找铁",
                "挖矿道找铁吗",
                "开矿道找10个红石",
            ):
                with self.assertRaises(Refused):
                    scope_edits(wrong, [expected.copy()])
            for opts in ({"transport": "local"}, {"allow_dig": False}):
                with self.assertRaises(Refused):
                    validate([expected], config(**opts), {})
        self.assertEqual(product_order("去挖铁", [{"op": "obtain", "item": "iron_ore"}]), [local("去挖铁")])
        with self.assertRaises(Refused):
            validate([{"op": "prospect", "item": "logs", "count": 1}], config(), {})

    def test_prospect_requires_a_mined_block_and_the_actual_drop(self):
        step = {"op": "prospect", "item": "raw_iron", "count": 2}
        proof = {"op": "prospect", "item": "raw_iron", "steps": 4, "gained": 2, "mined": 1}
        self.assertFalse(unmet(step, {"proof": proof}, ""))
        for bad in (
            {"op": "obtain"},
            {"item": "iron_ore"},
            {"mined": 0},
            {"steps": -1},
            {"gained": 1},
            {"mined": True},
        ):
            self.assertTrue(unmet(step, {"proof": proof | bad}, "已采掘 raw_iron ×2"))
        self.assertTrue(unmet(step, {}, "已采掘 raw_iron ×2"))

    def test_exit_running_and_organizing_are_exact_orders(self):
        for phrase in ("出屋", "走出去", "到外面去", "请你开门出去", "自己跑出房子", "从屋里出来"):
            self.assertEqual(local(phrase), {"op": "exit"}, phrase)
        for phrase in ("清理一下背包", "你把背包整理好", "整理下自己的背包", "收拾背包"):
            self.assertEqual(local(phrase), {"op": "organize"}, phrase)
        self.assertEqual(local("从我指的这扇门出去"), {"op": "exit", "pos": "target"})
        self.assertEqual(local("跟我出门"), {"op": "follow", "player": "me"})
        self.assertEqual(local("快跟上我"), {"op": "follow", "player": "me"})
        self.assertEqual(local("跑过来"), {"op": "come", "player": "me"})
        self.assertEqual(local("去挖铁"), {"op": "obtain", "item": "raw_iron", "count": 1, "fresh": True})
        self.assertEqual(local("去挖八块铁矿石"), {"op": "collect", "item": "iron_ore", "count": 8})
        self.assertEqual(
            product_order("爱丽丝，清理一下背包", [{"op": "store", "item": "rotten_flesh"}]),
            [{"op": "organize"}],
        )
        self.assertEqual(product_order("爱丽丝，走出去", [{"op": "enter"}]), [{"op": "exit"}])
        self.assertEqual(parse_plan(ACTION, "exit target"), [{"op": "exit", "pos": "target"}])
        self.assertEqual(parse_plan(ITEMS, "organize"), [{"op": "organize"}])
        for phrase in ("先跟我出去，然后整理背包", "跟着我出屋后再整理一下背包"):
            steps = local_plan(phrase)
            self.assertEqual(steps, [{"op": "exit", "player": "me"}, {"op": "organize"}], phrase)
        for phrase in ("别跟我出门", "你会不会出屋", "如果你走出去呢", "不要清理背包", "会整理背包吗"):
            self.assertIsNone(local(phrase), phrase)
            with self.assertRaises(Refused):
                scope_edits(phrase, [{"op": "exit"}])
        with self.assertRaises(Refused):
            validate([{"op": "exit", "pos": "target", "player": "me"}], config(), {}, "Alex")

    def test_exit_and_pack_require_observed_results(self):
        step = {"op": "exit", "player": "Alex"}
        proof = {"op": "exit", "outside": [1, 64, 2], "player": "Alex"}
        self.assertFalse(unmet(step, {"proof": proof}, ""))
        for change in ({"player": "other"}, {"op": "enter"}, {"outside": [1, True, 3]}, {"outside": None}):
            self.assertTrue(unmet(step, {"proof": proof | change}, "已到室外"))
        good = {"op": "organize", "free": 24, "gained": 18}
        self.assertFalse(unmet(good, {"proof": good}, ""))
        for change in ({"free": -1}, {"gained": 25}, {"free": 39}, {"free": False}):
            self.assertTrue(unmet(good, {"proof": good | change}, "已整理背包"))
        line = "已整理背包，腾出 12 格，剩余空位 26 格"
        self.assertEqual(engine_detail(line, "未知"), line)

    def test_enter_bed_and_follow_are_distinct(self):
        for phrase in ("进屋", "走进屋里", "开门进去屋里", "请你进房间", "自己进去屋子里吧"):
            self.assertEqual(local(phrase), {"op": "enter"}, phrase)
        self.assertEqual(local("从我指的这扇门进去"), {"op": "enter", "pos": "target"})
        self.assertEqual(local("回家"), {"op": "return", "name": "家"})
        for phrase in ("跟着我进屋", "跟随我进屋", "跟我一起走进房子里"):
            self.assertEqual(local(phrase), {"op": "follow", "player": "me"})
        for phrase in (
            "去右键床重新设置重生点",
            "找张床设重生点",
            "去点床",
            "重设出生点",
            "去床那边重新设置重生点",
            "走到床旁边右键一下设置重生点",
            "别睡觉，只设重生点",
            "只要右键床设好重生点就行了，不用睡觉",
        ):
            self.assertEqual(local(phrase), {"op": "bedspawn"}, phrase)
        for phrase in ("右键这张床", "把重生点设在我指的床上", "用这张床设复活点"):
            self.assertEqual(local(phrase), {"op": "bedspawn", "pos": "target"}, phrase)
        self.assertEqual(local("去找床睡觉"), {"op": "sleep"})
        self.assertEqual(
            parse_plan(ACTION, "enter target -> bedspawn"),
            [{"op": "enter", "pos": "target"}, {"op": "bedspawn"}],
        )

    def test_escort_sequence_waits_for_indoor_arrival(self):
        expected = [{"op": "enter", "player": "me"}, {"op": "bedspawn"}]
        for phrase in (
            "先跟我进屋，然后右键床重新设置重生点",
            "跟着我进屋后再去点床",
            "跟随我进屋，右键床",
            "跟我进房间后去找床右键设置重生点",
        ):
            self.assertEqual(local_plan(phrase), expected, phrase)
            self.assertEqual(product_order("Moss，" + phrase, [{"op": "follow"}]), expected, phrase)
        self.assertEqual(parse_plan(ACTION, "enter me -> bedspawn"), expected)
        self.assertEqual(validate(expected, config(), {}, "Alex")[0], {"op": "enter", "player": "Alex"})
        for bad in ({"op": "enter", "player": "me", "pos": "target"}, {"op": "enter", "player": ""}):
            with self.assertRaises(Refused):
                validate([bad], config(), {}, "Alex")

    def test_questions_and_incomplete_outcomes(self):
        for phrase in (
            "如果我要你进屋能做到吗",
            "别跟我进屋",
            "你能右键床设置重生点吗",
            "别重新设置重生点",
            "不要点床",
            "别睡觉，也不要设置重生点",
            "不要用这张床设置重生点",
            "不需要找床",
            "会不会进屋？",
        ):
            self.assertIsNone(local(phrase))
            with self.assertRaises(Refused):
                scope_edits(phrase, [{"op": "bedspawn" if "床" in phrase or "重生" in phrase else "enter"}])
        for op in ("bedspawn", "enter"):
            self.assertTrue(unmet({"op": op}, {}, "已完成"))
        self.assertTrue(
            unmet({"op": "bedspawn"}, {"proof": {"op": "bedspawn", "confirmed": 1}}, "已设置重生点")
        )
        self.assertFalse(unmet({"op": "bedspawn"}, {"proof": {"op": "bedspawn", "confirmed": True}}, ""))
        proof = {"proof": {"op": "enter", "inside": [1, 64, 2], "player": "Alex"}}
        self.assertTrue(unmet({"op": "enter", "player": "Sam"}, proof, ""))
        self.assertFalse(unmet({"op": "enter", "player": "Alex"}, proof, ""))

    def test_transport(self):
        for auth, version in (("microsoft", "1.20.1"), ("offline", "1.21.1")):
            with self.assertRaises(Refused):
                config(auth=auth, version=version)
        self.assertNotEqual(config().world, config(transport="connector").world)
        self.assertEqual(config(version="").engine()["auth"], "offline")

    def test_ids(self):
        for bad in [
            "a:b:c",
            "botania:",
            "X:../ore",
            "minecraft:evil:block",
            "mod:123/../a",
            "a:b c",
            "z:x\n",
        ]:
            with self.assertRaises(Refused, msg=bad):
                material(bad)
        self.assertEqual(material("minecraft:oak_log"), "oak_log")
        self.assertEqual(material("botania:livingrock"), "botania:livingrock")
        self.assertEqual(material("white_mod:flora/blue-bell"), "white_mod:flora/blue-bell")

    def test_chinese_queries_are_not_orders(self):
        self.assertEqual(local("怎么做魔力池？"), {"op": "recipe", "item": "botania:mana_pool"})
        self.assertEqual(local("白雏菊怎么做"), {"op": "recipe", "item": "botania:pure_daisy"})
        self.assertEqual(local("搜索物品神秘花"), {"op": "search", "item": "神秘花"})
        self.assertEqual(local("有哪些模组"), {"op": "mods"})
        self.assertEqual(local("帮我找白雏菊"), {"op": "seek", "item": "botania:pure_daisy"})
        self.assertEqual(local("采集3朵白色神秘花")["item"], "botania:white_mystical_flower")
        self.assertIn("botania:", forge_hint(["obtain", "seek"]))

    def test_expansion_phrases(self):
        self.assertEqual(local("背包里有什么"), {"op": "inventory"})
        for text in ("查看精妙背包", "精妙背包里有什么？", "backpacks"):
            self.assertEqual(local(text), {"op": "backpacks"})
        self.assertEqual(local("看看第二个精妙背包"), {"op": "backpacks", "index": 2, "page": 1})
        self.assertEqual(local("backpacks 2 3"), {"op": "backpacks", "index": 2, "page": 3})
        for text in ("backpacks 0", "backpacks 2 9999", "backpacks -1", "别查看精妙背包", "制作精妙背包吗？"):
            self.assertIsNone(local(text))
        self.assertEqual(
            local("精妙背包怎么做？"), {"op": "recipe", "item": "sophisticatedbackpacks:backpack"}
        )
        self.assertEqual(local("帮我做一个精妙背包")["item"], "sophisticatedbackpacks:backpack")
        self.assertEqual(local("怎么做精灵钢")["item"], "mythicbotany:alfsteel_ingot")
        self.assertEqual(local("装备精灵之刃")["item"], "mythicbotany:alfsteel_sword")
        self.assertEqual(local("合成一把活石全能工具")["item"], "aiotbotania:livingrock_aiot")
        self.assertEqual(
            local("帮我连锁挖三块龙石矿"),
            {"op": "collect", "item": "mythicbotany:dragonstone_ore", "count": 3},
        )
        self.assertEqual(
            local("挖三颗龙石"), {"op": "obtain", "item": "botania:dragonstone", "count": 3, "fresh": True}
        )
        self.assertEqual(material("魔钢全能工具"), material("魔力钢全能工具"))
        mods = dict.fromkeys(
            ("sophisticatedbackpacks", "sophisticatedcore", "aiotbotania", "mythicbotany", "libx"), "1"
        )
        summary = compact({"forge": mods | {"unknown": "123"}, "inventory": {"apple": 2}}, {})
        self.assertEqual(set(summary["服务端已加载"]), set(mods))
        self.assertEqual(summary["items"], {"apple": 2})

    def test_light_in_the_offhand_preserves_the_main_hand_intent(self):
        for request, item, hand in (
            ("副手拿火把", "torch", "offhand"),
            ("请用副手拿着一根红石火把照路", "redstone_torch", "offhand"),
            ("把萤石放在副手", "glowstone", "offhand"),
            ("收起副手萤石粉", "glowstone_dust", "stow"),
            ("把副手的火把收起来", "torch", "stow"),
            ("equip torch offhand", "torch", "offhand"),
            ("equip torch stow", "torch", "stow"),
        ):
            action = {"op": "equip", "item": item, "hand": hand}
            self.assertEqual(local(request), action, request)
            self.assertEqual(validate([action], config(), {}), [action])
            with self.assertRaises(Refused):
                validate([action], Settings(), {})
        for text in ("副手拿火把吗？", "别用副手拿火把", "如果我说副手拿火把", "收起副手盾牌"):
            self.assertIsNone(local(text))
        for request in ("equip shield offhand", "equip iron_pickaxe stow"):
            with self.assertRaises(Refused):
                validate([local(request)], config(), {})
        self.assertEqual(local("装备火把"), {"op": "equip", "item": "torch"})
        self.assertEqual(parse_plan(ITEMS, "equip torch offhand")[0]["hand"], "offhand")
        self.assertEqual(parse_plan(ACTION, "equip torch offhand -> seek iron_ore")[0]["hand"], "offhand")
        for line in ("副手已拿着 torch", "已收起副手的 torch", "副手已有其他物品，未替换"):
            self.assertEqual(engine_detail(line, "未知"), line)

    def test_counted_veins_are_not_demolition(self):
        for text in ("帮我连锁挖8块铁矿", "去沿着矿脉挖八块铁矿石", "连续开采8块铁矿"):
            checked = validate([local(text)], config(), {})
            scope_edits(text, checked)
            self.assertEqual(checked, [{"op": "collect", "item": "iron_ore", "count": 8}])
        self.assertEqual(local("挖两颗钻石"), {"op": "obtain", "item": "diamond", "count": 2, "fresh": True})
        self.assertEqual(local("帮我备齐四片白色神秘花瓣")["item"], "botania:white_petal")
        self.assertEqual(local("obtain example:ore/blue.silver-1 2")["item"], "example:ore/blue.silver-1")
        for text in ("别连锁挖8块铁矿", "连锁挖8块铁矿吗？", "你会连锁挖铁矿吗", "连锁拆8块石头"):
            self.assertIsNone(local(text))
        with self.assertRaises(Refused):
            local("search foo:../bar")

    def test_chained_ids_and_scopes(self):
        steps = parse_plan(ACTION, "seek botania:pure_daisy -> obtain botania:livingrock 5")
        self.assertEqual(validate(steps, config(), {})[-1]["count"], 5)
        with self.assertRaises(Refused):
            validate(steps, Settings(), {})
        step = validate([local("activate target")], config(allow_storage=True), {}, me="Alex")
        self.assertEqual(step, [{"op": "activate", "pos": "target"}])
        with self.assertRaises(Refused):
            validate([local("activate target")], config(), {}, me="Alex")
        actions = validate([local("dig target")], config(), {}, me="Alex")
        scope_edits("把我指着的方块拆掉", actions)
        self.assertIs(actions[0]["ordered"], True)
        with self.assertRaises(Refused):
            scope_edits("我只是问你会不会拆门", [{"op": "dig", "pos": "target"}])

    def test_result_filters(self):
        text = "已备齐 botania:livingrock ×5，目标 5"
        self.assertEqual(engine_detail(text, ""), text)
        self.assertEqual(engine_detail("已放置 botania:x [secret]", "隐藏"), "隐藏")

    def test_explicit_names_survive_local_and_model_plans(self):
        for request, block in (
            ("把我指着的箱子拆掉", "chest"),
            ("拆掉我指的这块活石", "botania:livingrock"),
            ("帮我把我正在指着的魔力池拆了", "botania:mana_pool"),
            ("把准星对准的精灵凝聚板拆掉", "mythicbotany:mana_infuser"),
            ("拆掉我指着的白色神秘花", "botania:white_mystical_flower"),
            ("拆掉我指着的玻璃板", "glass_pane"),
            ("拆掉我指着的example:blue_pane", "example:blue_pane"),
            ("dig target botania:mana_pool", "botania:mana_pool"),
            ("dig target minecraft:glass", "glass"),
        ):
            with self.subTest(request=request):
                self.assertEqual(local(request), {"op": "dig", "pos": "target", "item": block})
                actions = [{"op": "dig", "pos": [1, 64, 2]}]
                scope_edits(request, actions)
                self.assertEqual(actions, [{"op": "dig", "pos": "target", "ordered": True, "item": block}])
                with self.assertRaises(Refused):
                    scope_edits(request, [{"op": "dig", "pos": "target", "item": "dirt"}])

    def test_ambiguous_or_passive_does_not_become_an_order(self):
        for text in (
            "把我指着的箱子拆掉吗？",
            "别拆我指着的箱子",
            "把我看着的这台未知机器拆了",
            "拆我指着的魔力池旁边的箱子",
            "拆掉这个水晶箱子",
            "我只是问问你能把我指着的箱子拆掉吗",
        ):
            with self.subTest(text=text), self.assertRaises(Refused):
                scope_edits(text, [{"op": "dig", "pos": "target"}])
        with self.assertRaises(Refused):
            scope_edits("拆我指着的箱子", [{"op": "collect", "item": "glass", "count": 1}])
        for text in ("把我指着的这块拆了", "拆我指着的方块", "dig target"):
            actions = [local(text)]
            scope_edits(text, actions)
            self.assertEqual(actions, [{"op": "dig", "pos": "target", "ordered": True}])


class ForgeDecisionTest(unittest.IsolatedAsyncioTestCase):
    async def test_control_round_trip_and_non_orders(self):
        panel = Dashboard(self.s, {})
        for step in (
            {"op": "enter"},
            {"op": "exit"},
            {"op": "organize"},
            {"op": "prospect", "item": "raw_iron", "count": 1, "tunnel": True},
        ):
            action = step["op"] if step["op"] != "prospect" else "prospect raw_iron 1"
            await panel.control({"op": "action", "revision": panel.revision, "action": action})
            self.assertEqual(self.s.job.actions, [step])
            self.s.job = None
        self.s.engine.submit_action.reset_mock()
        for i, text in enumerate(
            (
                "去挖铁吗",
                "别去挖铁",
                "帮我开条矿道找0个铁",
                "prospect raw_iron 0",
                "挖0颗钻石",
                "如果往地下挖，找铁呢",
            )
        ):
            self.assertFalse((await self.s.qq(self.peer, "Alice，" + text, f"no-action-{i}"))[0])
        self.s.engine.submit_action.assert_not_awaited()

    async def test_bound_qq_commands_resolve_live_player_or_pointed_door(self):
        self.s.brain.think = AsyncMock()
        for number, (phrase, plan) in enumerate(
            (
                ("跑过来", [{"op": "come", "player": "Alex", "uuid": "1" * 32}]),
                ("跟我出屋", [{"op": "follow", "player": "Alex", "uuid": "1" * 32}]),
                ("去挖铁", [{"op": "obtain", "item": "raw_iron", "count": 1, "fresh": True}]),
                ("挖八块铁矿石", [{"op": "collect", "item": "iron_ore", "count": 8}]),
                ("往地下挖，找铁", [{"op": "prospect", "item": "raw_iron", "count": 1, "tunnel": True}]),
                (
                    "先跟我出门，然后整理一下背包",
                    [{"op": "exit", "player": "Alex", "uuid": "1" * 32}, {"op": "organize"}],
                ),
                ("从我指的这扇门出去", [{"op": "exit", "pos": [2, 64, 0], "item": "oak_door"}]),
            )
        ):
            self.s.engine.rpc.return_value = {"name": "oak_door", "pos": [2, 64, 0]}
            result = await self.s.qq(self.peer, "Alice，" + phrase, f"room-014-{number}")
            self.assertTrue(result[0], phrase)
            self.assertEqual(self.s.job.actions, plan)
            self.s.job = None
        self.s.brain.think.assert_not_called()

    async def test_autonomy_uses_real_food_pack_and_axe_readiness(self):
        state = dict(self.s.engine.state, hp=10, food=17, inventory={"rotten_flesh": 3})
        view = state["observed"] = {"equipment": {}, "safeFood": 0, "freeSlots": 0, "mergeable": True}
        self.assertEqual(self.s.routine(state, False), [{"op": "organize"}])
        view.update(freeSlots=18, mergeable=False)
        self.assertFalse(self.s.routine(state, False))
        view.update(safeFood=1)
        self.assertEqual(self.s.routine(state, True), [{"op": "eat"}])
        view.update(safeFood=0, foodDrop=True)
        self.assertEqual(self.s.routine(state, False), [{"op": "pickup"}])
        view.update(foodDrop=False, ripeBerries=True)
        self.assertFalse(self.s.routine(state, False))
        self.s.cfg = config(allow_storage=True, allow_dig=True)
        self.assertEqual(
            self.s.routine(state, False), [{"op": "obtain", "item": "sweet_berries", "count": 1}]
        )
        self.assertFalse(self.s.routine(state, True))
        view.update(ripeBerries=False, nextTool={"item": "stone_axe"})
        state["inventory"].update(birch_log=49, cobbled_deepslate=6, stick=51)
        self.assertEqual(self.s.routine(state, False), [{"op": "obtain", "item": "stone_axe", "count": 1}])
        self.assertFalse(self.s.routine(state, True))

    async def test_autonomy_explains_failed_mine_and_changes_viewpoint_until_new_resources(self):
        self.s.auto_override = "survival"
        self.s.brain.can_call = lambda: True
        view = {"equipment": {}, "resources": [], "explore": [[8, 64, 0]], "safeFood": 0, "upgrades": False}
        self.s.engine.rpc.return_value = view
        plan = [{"op": "obtain", "item": "raw_iron", "count": 3}]
        self.s.brain.think = AsyncMock(return_value=("", plan))
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, plan)
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": False, "detail": "附近没有看到指定方块"})
        self.s.last_autonomy = 0
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, [{"op": "go", "pos": [8, 64, 0]}])
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": True, "detail": "已完成"})
        self.s.last_autonomy = 0
        view["resources"].append(["iron_ore", 3, 64, 0])
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, plan)

    async def test_offline_planner_repositions_only_for_a_current_search_failure(self):
        self.s.auto_override = "survival"
        self.s.priority = "去挖铁"
        self.s.brain.can_call = lambda: False
        view = {"equipment": {}, "resources": [], "explore": [[8, 64, 0]], "freeSlots": 4}
        self.s.engine.rpc.return_value = view
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, [{"op": "obtain", "item": "raw_iron", "count": 1}])
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": False, "detail": "附近没有看到指定方块"})
        self.s.last_autonomy = 0
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, [{"op": "go", "pos": [8, 64, 0]}])
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": True, "detail": "已完成"})
        self.s.last_autonomy = 0
        self.s.experience.visits.clear()
        self.s.engine.state["food"] = 7
        await self.s.autonomy_once()
        self.assertIsNone(self.s.job)

    async def test_planner_defers_eating_without_food_and_keeps_food_preparation(self):
        self.s.auto_override = "survival"
        self.s.brain.can_call = lambda: True
        self.s.engine.state.update(food=11, inventory={"stone_pickaxe": 1})
        self.s.engine.rpc.return_value = {"equipment": {}, "safeFood": 0}
        equip = {"op": "equip", "item": "stone_pickaxe"}
        self.s.brain.think = AsyncMock(return_value=("", [equip, {"op": "eat"}]))
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, [equip])
        await self.s.on_engine("result", {"id": self.s.job.id, "ok": True, "detail": "已完成"})
        self.s.last_autonomy = 0
        plan = [{"op": "obtain", "item": "bread", "count": 1}, {"op": "eat"}]
        self.s.brain.think.return_value = ("", plan)
        await self.s.autonomy_once()
        self.assertEqual(self.s.job.actions, plan)

    async def test_redundant_model_plans_do_not_consume_items_or_report_false_progress(self):
        self.s.auto_override = "survival"
        self.s.brain.can_call = lambda: True
        self.s.engine.state["inventory"].update(birch_log=49, birch_planks=47, stick=51, rotten_flesh=3)
        view = {"equipment": {}, "safeFood": 0, "upgrades": False, "mergeable": False}
        self.s.engine.rpc.return_value = view
        for step in (
            {"op": "obtain", "item": "planks", "count": 1},
            {"op": "make", "item": "stick", "count": 2},
            {"op": "gear"},
            {"op": "eat"},
            {"op": "organize"},
        ):
            self.s.last_autonomy = 0
            self.s.idle_scene = None
            self.s.brain.think = AsyncMock(return_value=("", [step]))
            await self.s.autonomy_once()
            self.assertIsNone(self.s.job)
            self.s.engine.submit_action.assert_not_awaited()
        await self.s.handle(self.peer, "再帮我做两根木棍")
        self.assertTrue(self.s.job.actions[0]["fresh"])

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        svc = self.s = Service(
            None, config(allow_build=True, allow_dig=True), Path(directory.name), AsyncMock(return_value=True)
        )
        self.addAsyncCleanup(svc.shutdown)
        self.peer = Peer(
            '["unit","group","test"]', "unit:GroupMessage:test", "aiocqhttp", "demo", "小明", False
        )
        svc.rooms.request(self.peer)
        svc.rooms.approve(self.peer.room)
        code = svc.rooms.issue(self.peer, "Alex", "1" * 32)
        svc.rooms.confirm(self.peer, code)
        svc.engine.state = {
            "online": True,
            "name": "Alice",
            "dimension": "overworld",
            "pos": [0, 64, 0],
            "hp": 20,
            "food": 19,
            "inventory": {"oak_door": 1},
            "players": ["Alex"],
        }
        svc.engine.active = True
        svc.engine.session = 1
        svc.engine.submit_action = AsyncMock()
        svc.engine.rpc = AsyncMock(return_value={"name": "glass", "pos": [2, 64, 0]})

    async def asyncTearDown(self):
        self.s.job = None
        self.s.engine.active = False

    async def test_named_pointer_checks_real_focus_before_submission(self):
        step = {"op": "dig", "pos": "target"}
        for word in ("魔力池", "活石", "箱子"):
            with self.subTest(word=word), self.assertRaisesRegex(Refused, "不一致"):
                await self.s.execute(self.peer, [step], f"把我指着的{word}拆掉", self.s.reserve(self.peer))
        self.s.engine.submit_action.assert_not_awaited()
        self.s.engine.rpc.return_value = {"name": "botania:mana_pool", "pos": [2, 64, 0]}
        await self.s.execute(self.peer, [step], "把我指着的魔力池拆掉", self.s.reserve(self.peer))
        self.assertEqual(
            self.s.engine.submit_action.await_args.kwargs["actions"],
            [{"op": "dig", "pos": [2, 64, 0], "ordered": True, "item": "botania:mana_pool"}],
        )

    async def test_model_sites_cannot_become_manual_orders(self):
        self.s.auto_override = "survival"
        self.s.brain.can_call = lambda: True
        self.s.engine.rpc.return_value = {"equipment": {}}
        pos = [3, 64, 2]
        self.s.brain.think = AsyncMock(
            return_value=(
                "",
                [
                    {"op": "build", "name": "cabin", "pos": pos},
                    {"op": "door", "pos": pos},
                    {"op": "place", "item": "oak_planks", "pos": pos},
                ],
            )
        )
        await self.s.autonomy_once()
        self.s.engine.submit_action.assert_awaited_once()
        kw = self.s.engine.submit_action.await_args.kwargs
        self.assertTrue(kw["autonomous"])
        self.assertTrue(kw["actions"][0]["autoSite"])
        self.assertNotIn("pos", kw["actions"][1])
        self.assertTrue(kw["actions"][2]["autoSite"])

    async def test_player_coordinates_still_work(self):
        actions = [{"op": "door", "pos": [2, 64, 0]}]
        await self.s.execute(self.peer, actions, "帮我在 2 64 0 装门", self.s.reserve(self.peer))
        self.assertEqual(self.s.engine.submit_action.await_args.kwargs["actions"], actions)

    async def test_light_qq_order_reaches_the_forge_adapter(self):
        consumed, _, _ = await self.s.qq(self.peer, "Alice，副手拿火把", "light-1")
        self.assertTrue(consumed)
        self.assertEqual(
            self.s.engine.submit_action.await_args.kwargs["actions"],
            [{"op": "equip", "item": "torch", "hand": "offhand"}],
        )

    async def test_room_qq_with_binding(self):
        consumed, _, _ = await self.s.qq(self.peer, "Alice，先跟我进屋，然后右键床重新设置重生点", "room-1")
        self.assertTrue(consumed)
        self.assertEqual(
            self.s.engine.submit_action.await_args.kwargs["actions"],
            [{"op": "enter", "player": "Alex", "uuid": "1" * 32}, {"op": "bedspawn"}],
        )

    async def test_spawn_without_sleep_and_unverified_direct_receipt(self):
        consumed, _, _ = await self.s.qq(self.peer, "Alice，别睡觉，只设重生点", "bed-only")
        self.assertTrue(consumed)
        self.assertEqual(self.s.engine.submit_action.await_args.kwargs["actions"], [{"op": "bedspawn"}])
        with self.assertRaises(Refused):
            scope_edits("别睡觉，只设重生点", [{"op": "sleep"}])
        for phrase in ("进屋", "右键床重新设置重生点"):
            await self.s.qq(self.peer, "Alice，" + phrase, "proof-" + phrase)
            job = self.s.job
            self.s.task_event("result", {"id": job.id, "ok": True, "detail": "已完成"})
            self.assertIsNone(self.s.job)
            report = await self.s.receipts(self.peer)
            self.assertIn("完成情况未确认", report)
            self.assertNotIn("已完成", report)

    async def test_bed_pointer_does_not_fall_back_to_nearby_furniture(self):
        for op in ("bedspawn", "enter"):
            with self.assertRaisesRegex(Refused, "你指的不是"):
                await self.s.execute(
                    self.peer, [{"op": op, "pos": "target"}], "用这张床设重生点", self.s.reserve(self.peer)
                )
        self.s.engine.submit_action.assert_not_awaited()
        self.s.engine.rpc.return_value = {"name": "white_bed", "pos": [3, 64, 1]}
        await self.s.execute(self.peer, [local("右键这张床")], "右键这张床", self.s.reserve(self.peer))
        self.assertEqual(
            self.s.engine.submit_action.await_args.kwargs["actions"],
            [{"op": "bedspawn", "pos": [3, 64, 1], "item": "white_bed"}],
        )

    async def test_home_is_only_an_explicit_bound_player_request(self):
        self.s.engine.rpc.return_value = "已记住你站的位置。"
        for i, (phrase, mode, radius) in enumerate(
            (
                ("Alice，保护这里", "protect", 12),
                ("Alice 保护这里，半径十六格！", "protect", 16),
                ("/mp protect 8", "protect", 8),
                ("Alice，查看这里的保护", "protection", 0),
                ("Alice，取消这里的保护", "unprotect", 0),
            )
        ):
            consumed, reply, relay = await self.s.qq(self.peer, phrase, str(i))
            self.assertTrue(consumed and not relay, phrase)
            self.assertIn("已记住", reply)
            call = self.s.engine.rpc.await_args
            self.assertEqual(call.args, ("home",))
            kw = call.kwargs
            self.assertEqual(
                (kw["player"], kw["uuid"], kw["mode"], kw["radius"]), ("Alex", "1" * 32, mode, radius)
            )
            self.assertNotIn("pos", kw)
            self.assertTrue(kw["_guard"]())
        self.s.engine.rpc.reset_mock()
        for phrase in (
            "别保护这里",
            "这里有保护吗？？",
            "如果我叫你取消这里的保护",
            "帮我保护这里吗",
            "保护这里然后拆门",
        ):
            self.assertIsNone(home_order(phrase))
        for radius in (0, 129):
            with self.assertRaisesRegex(Refused, "1 到 128"):
                await self.s.handle(self.peer, f"保护这里 {radius} 格")
        self.s.rooms.unlink(self.peer.room, self.peer.uid)
        self.assertFalse(kw["_guard"]())
        with self.assertRaises(Refused):
            await self.s.handle(self.peer, "取消这里的保护")
        self.s.engine.rpc.assert_not_awaited()
        self.s.engine.submit_action.assert_not_awaited()


class ForgeProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.cfg = config(relay_port=self.port, reconnect=False)
        self.engine = Engine(self.cfg, self.home, AsyncMock())
        self.url = f"ws://127.0.0.1:{self.port}/minepartner"
        self.addAsyncCleanup(self.engine.shutdown)
        await self.engine.initialize()
        self.token = await self.engine.rotate()
        self.hello = {
            "forge": 1,
            "terrain": 1,
            "protocol": 1,
            "token": self.token,
            "minecraft": "1.20.1",
            "mod_version": "0.1.1",
            "actions": ["seek", "obtain"],
            "username": "Alice",
            "port": 25565,
            "host": "mc.example.org",
        }

    async def test_replace_unusable_pick_instead_of_counting_it_again(self):
        service = Service(None, config(), self.home, AsyncMock())
        self.addAsyncCleanup(service.shutdown)
        plan = {
            "equipment": {},
            "resources": [["oak_log", 1, 2, 3]],
            "nextTool": {"item": "wooden_pickaxe", "fresh": True},
        }
        state = {"inventory": {"wooden_pickaxe": 1}, "observed": plan}
        self.assertEqual(
            service.routine(state, False),
            [{"op": "obtain", "item": "wooden_pickaxe", "count": 1, "fresh": True}],
        )
        self.assertEqual(service.routine(state, True), [])
        state["inventory"] = {}
        self.assertNotIn("fresh", service.routine(state, False)[0])

    async def test_only_forge_can_inspect_backpacks(self):
        peer = Peer("@panel", "panel", "dashboard", "test", "服主", False, admin=True)
        query = local("backpacks 2 3")
        service = Service(None, config(allow_storage=True), self.home, AsyncMock())
        self.addAsyncCleanup(service.shutdown)
        service.engine.rpc = AsyncMock(
            return_value={"guide": "精妙背包 2/2 · 钻石背包。只读清单 3/3 · diamond ×2"}
        )
        self.assertIn("diamond ×2", await service.direct(peer, query, "backpacks 2 3"))
        service.engine.rpc.assert_awaited_once_with("query", op="backpacks", index=2, page=3)
        self.assertNotIn("diamond", service.engine.state.get("inventory", {}))
        for cfg in (config(allow_storage=False), config(transport="connector", allow_storage=True)):
            service.cfg = cfg
            with self.assertRaises(Refused):
                await service.direct(peer, query, "backpacks 2 3")
        self.assertEqual(service.engine.rpc.await_count, 1)

    async def test_different_profiles_do_not_share_keys(self):
        e = self.engine
        other = Engine(config(port=25566), self.home, AsyncMock())
        pc = Engine(config(transport="connector"), self.home, AsyncMock())
        self.assertNotEqual(e.key_file, other.key_file)
        self.assertNotEqual(e.key_file, pc.key_file)
        self.assertFalse(pc.key_file.exists())
        self.assertEqual(e.key_file.read_text(), self.token)
        self.assertNotIn(self.token, json.dumps(e.status()))

    async def test_auth_and_wrong_profiles(self):
        from aiohttp import ClientSession, WSMsgType

        async with ClientSession() as session:
            for override in (
                {"forge": 0},
                {"terrain": 0},
                {"token": "incorrect"},
                {"username": "Other"},
                {"host": "other.example.org"},
                {"port": 25566},
                {"minecraft": "1.21.1"},
                {"actions": []},
                {"actions": ["bad-name"]},
            ):
                async with session.ws_connect(self.url) as ws:
                    await ws.send_json(self.hello | override)
                    self.assertEqual((await ws.receive(timeout=3)).type, WSMsgType.CLOSE)
                    self.assertIsNone(self.engine.socket)
            async with session.ws_connect(self.url) as ws:
                await ws.send_json(self.hello)
                self.assertEqual(await ws.receive_json(timeout=3), {"ready": True, "forge": 1})
                self.assertTrue(self.engine.status()["connector"])
                self.assertIn("seek", self.engine.forge_actions)
                with self.assertRaisesRegex(Refused, "整组"):
                    await self.engine.submit_action(1, actions=[{"op": "seek"}, {"op": "fish"}])
        await self.wait(lambda: self.engine.socket is None)
        self.assertFalse(self.engine.forge_actions)

    async def wait(self, ok):
        async with asyncio.timeout(8):
            while not ok():
                await asyncio.sleep(0.02)

    @unittest.skipUnless(os.environ.get("MINEPARTNER_FORGE_CLASSPATH"), "build the Forge probe first")
    async def test_real_java_connector(self):
        env = os.environ
        proc = await asyncio.create_subprocess_exec(
            env.get("MINEPARTNER_JAVA", "java"),
            "-cp",
            env["MINEPARTNER_FORGE_CLASSPATH"],
            "org.minepartner.forge.WireProbe",
            stdin=-1,
            stdout=-1,
            stderr=-1,
        )
        try:
            endpoint = {
                "url": self.url,
                "host": self.cfg.host,
                "username": self.cfg.username,
                "port": self.cfg.port,
                "token": self.token,
            }
            proc.stdin.write((json.dumps(endpoint) + "\n").encode())
            await proc.stdin.drain()
            e = self.engine
            await self.wait(lambda: e.socket is not None or proc.returncode is not None)
            self.assertIsNone(proc.returncode)
            received = []
            e.on_task_event = lambda ev, data: received.append((ev, data))
            self.assertTrue((await e.start())["state"]["online"])
            self.assertIn("obtain", e.state["forge_actions"])
            self.assertEqual(e.state["forge"]["botania"], "457")
            self.assertEqual(
                await e.rpc("query", op="search", item="神秘花"), {"op": "search", "item": "神秘花"}
            )
            replies = await asyncio.gather(*(e.rpc("query", op="search", item=str(i)) for i in range(25)))
            self.assertEqual([r["item"] for r in replies], list(map(str, range(25))))
            step = {"op": "obtain", "item": "botania:livingrock", "count": 5}
            answer = await e.submit_action(1, id="txn", actions=[step])
            self.assertEqual(answer, {"accepted": "txn"})
            self.assertEqual(len(received), 1)
            kind, data = received[0]
            self.assertEqual((kind, data["id"]), ("result", "txn"))
            self.assertEqual(unmet(step, data, data["detail"]), "")
            self.assertTrue(await e.rpc("stop", hard=True))
            await e.disconnect()
            self.assertFalse(e.online)
            self.assertTrue((await e.start())["state"]["online"])
            await e.disconnect()
            await e.rotate()
            await self.wait(lambda: proc.returncode is not None)
            self.assertEqual(proc.returncode, 0)
        finally:
            if proc.returncode is None:
                proc.kill()
            stdout, stderr = await proc.communicate()
            self.assertNotIn(self.token.encode(), stdout + stderr)
