"""Optional read-only checks on the Forge 1.20.1 mods provided by the operator.

Set MINEPARTNER_MODS to the directory of JARs. No game, mod or installer is executed.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
import unittest
import zipfile
from pathlib import Path

from minepartner.intent import BOTANIA, MOD_ITEMS


@unittest.skipUnless(os.environ.get("MINEPARTNER_MODS"), "set MINEPARTNER_MODS for the mod-pack checks")
class ForgeModsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mods = {}
        cls.requirements = {}
        cls.files = {}
        for path in Path(os.environ["MINEPARTNER_MODS"]).glob("*.jar"):
            with zipfile.ZipFile(path) as jar:
                meta = tomllib.loads(jar.read("META-INF/mods.toml").decode("utf-8-sig"))
                if jar.testzip() is not None:
                    raise ValueError(f"CRC mismatch: {path.name}")
                for entry in meta["mods"]:
                    key = entry["modId"]
                    if key in cls.mods:
                        raise ValueError(f"duplicate mod: {key}")
                    cls.mods[key] = entry["version"]
                    cls.files[key] = path
                    cls.requirements[key] = {
                        dep["modId"]: dep["versionRange"]
                        for dep in meta.get("dependencies", {}).get(key, [])
                        if dep.get("mandatory") and dep.get("side", "BOTH") in {"SERVER", "BOTH"}
                    }

    def test_declared_requirements_present(self):
        for key, deps in self.requirements.items():
            with self.subTest(key=key):
                self.assertFalse(set(deps) - self.mods.keys() - {"minecraft", "forge"})
        self.assertTrue(
            {"ftbultimine", "ftblibrary", "architectury", "yes_steve_model", "botania", "curios", "patchouli"}
            <= self.mods.keys()
        )

    def test_ultimine_and_dependencies(self):
        for key in ("architectury", "ftblibrary"):
            lower = self.requirements["ftbultimine"][key]
            self.assertRegex(lower, r"^\[[0-9.]+,\)$")
            self.assertGreaterEqual(
                tuple(map(int, self.mods[key].split("."))), tuple(map(int, lower[1:-2].split(".")))
            )
        with zipfile.ZipFile(self.files["ftbultimine"]) as jar:
            prefix = "dev/ftb/mods/ftbultimine/"
            client = jar.read(prefix + "client/FTBUltimineClient.class")
            self.assertIn(b"KeyPressedPacket", client)
            self.assertIn(b"key.ftbultimine", client)
            self.assertIn(b"isPressed", jar.read(prefix + "FTBUltimine.class"))

    def test_dynamic_lights_registers_real_air_and_fluid_on_both_sides(self):
        if "dynamiclights" not in self.files:
            self.skipTest("AtomicStryker Dynamic Lights is optional")
        with zipfile.ZipFile(self.files["dynamiclights"]) as jar:
            prefix = "atomicstryker/dynamiclights/server/"
            main = jar.read(prefix + "DynamicLights.class")
            for block in ("lit_air", "lit_cave_air", "lit_water"):
                self.assertIn(block.encode(), main)
                self.assertIn(f"assets/dynamiclights/blockstates/{block}.json", jar.namelist())
            for name in ("BlockLitAir", "BlockLitCaveAir"):
                self.assertIn(b"block/AirBlock", jar.read(prefix + f"blocks/{name}.class"))
            self.assertIn(b"block/LiquidBlock", jar.read(prefix + "blocks/BlockLitWater.class"))
            player = jar.read(prefix + "modules/PlayerSelfLightSource.class")
            for label in (b"PlayerTickEvent", b"MAIN_HAND", b"OFF_HAND"):
                self.assertIn(label, player)
            self.assertNotIn(b"FakePlayer", player)
            self.assertIn(b"minecraft:glowstone_dust", jar.read("data/dynamiclights/tags/items/self.json"))
            self.assertIn(b"minecraft:redstone_torch", jar.read("data/dynamiclights/tags/items/self_5.json"))

    def test_botania_chinese_names(self):
        with zipfile.ZipFile(self.files["botania"]) as jar:
            text = json.loads(jar.read("assets/botania/lang/zh_cn.json"))
            for name, key in BOTANIA.items():
                full = text.get("block.botania." + key, text.get("item.botania." + key))
                self.assertTrue(full, key)
                if name != "活木":
                    self.assertEqual(name, full)
            self.assertEqual(len([x for x in BOTANIA if x.endswith("色神秘花瓣")]), 16)

    def test_daisy_and_pool(self):
        with zipfile.ZipFile(self.files["botania"]) as jar:

            def recipe(path):
                return json.loads(jar.read(f"data/botania/recipes/{path}.json"))

            self.assertEqual(recipe("pure_daisy/livingrock")["input"]["block"], "minecraft:stone")
            self.assertEqual(recipe("pure_daisy/livingrock")["output"]["name"], "botania:livingrock")
            self.assertEqual(recipe("pure_daisy/livingwood")["input"]["tag"], "minecraft:logs")
            self.assertEqual(recipe("pure_daisy/livingwood")["output"], "botania:livingwood_log")
            self.assertEqual(recipe("petal_white")["result"]["count"], 2)
            daisy = recipe("petal_apothecary/pure_daisy")
            self.assertEqual(daisy["ingredients"], [{"tag": "botania:petals/white"}] * 4)
            self.assertEqual(daisy["reagent"]["tag"], "botania:seed_apothecary_reagent")
            pool = recipe("mana_pool")
            self.assertEqual(pool["key"]["R"]["item"], "botania:livingrock")
            self.assertEqual("".join(pool["pattern"]).count("R"), 5)
            for name, cost in (("mana_pearl", 6000), ("manasteel", 3000), ("mana_diamond", 10000)):
                self.assertEqual(recipe("mana_infusion/" + name)["mana"], cost)

    def test_new_dependencies(self):
        self.assertTrue(
            {"sophisticatedbackpacks", "sophisticatedcore", "mythicbotany", "libx", "aiotbotania"}
            <= self.mods.keys()
        )
        self.assertIn("botania", self.requirements["aiotbotania"])
        self.assertIn("libx", self.requirements["mythicbotany"])
        self.assertIn("sophisticatedcore", self.requirements["sophisticatedbackpacks"])
        self.assertGreaterEqual(
            tuple(int(x) for x in self.mods["libx"].split("-")[-1].split(".")), (5, 0, 12)
        )
        self.assertGreaterEqual(tuple(int(x) for x in self.mods["sophisticatedcore"].split(".")), (1, 5, 54))

    def test_expansion_names_and_models(self):
        for mod in ("mythicbotany", "sophisticatedbackpacks", "aiotbotania"):
            with zipfile.ZipFile(self.files[mod]) as jar:
                zh = json.loads(jar.read(f"assets/{mod}/lang/zh_cn.json"))
                for full in set(MOD_ITEMS.values()):
                    namespace, key = full.split(":")
                    if namespace != mod:
                        continue
                    with self.subTest(id=full):
                        self.assertIn(f"assets/{mod}/models/item/{key}.json", jar.namelist())
                        name = zh.get(f"item.{mod}.{key}", zh.get(f"block.{mod}.{key}"))
                        if name and name != "背包":
                            self.assertEqual(MOD_ITEMS[name], full)

    def test_infuser_and_ore_recipes(self):
        with zipfile.ZipFile(self.files["mythicbotany"]) as jar:

            def data(key):
                return json.loads(jar.read("data/" + key + ".json"))

            recipe = data("mythicbotany/recipes/mythicbotany_infusion/alfsteel_ingot")
            self.assertEqual(recipe["type"], "mythicbotany:infuser")
            self.assertEqual(recipe["mana"], 1500000)
            self.assertEqual(recipe["output"], {"count": 1, "item": "mythicbotany:alfsteel_ingot"})
            self.assertEqual(
                recipe["ingredients"],
                [
                    {"tag": "botania:elementium_ingots"},
                    {"tag": "botania:dragonstone_gems"},
                    {"item": "botania:pixie_dust"},
                ],
            )
            self.assertIn("#mythicbotany:alfheim_ores", data("forge/tags/blocks/ores")["values"])
            self.assertIn(
                "mythicbotany:dragonstone_ore", data("minecraft/tags/blocks/needs_diamond_tool")["values"]
            )
            for name, drop in (
                ("dragonstone", "botania:dragonstone"),
                ("elementium", "mythicbotany:raw_elementium"),
            ):
                self.assertIn(
                    "mythicbotany:" + name + "_ore", data("mythicbotany/tags/blocks/alfheim_ores")["values"]
                )
                choices = data("mythicbotany/loot_tables/blocks/" + name + "_ore")["pools"][0]["entries"][0][
                    "children"
                ]
                self.assertEqual(choices[-1]["name"], drop)
            smelt = data("mythicbotany/recipes/smelting/elementium_ingot_from_raw_ore")
            self.assertEqual(smelt["ingredient"]["item"], "mythicbotany:raw_elementium")
            self.assertEqual(smelt["result"], "botania:elementium_ingot")

    def test_mod_tool_modes(self):
        with zipfile.ZipFile(self.files["aiotbotania"]) as jar:
            prefix = "de/melanx/aiotbotania/items/"
            self.assertIn(b"canPerformAction", jar.read(prefix + "base/ItemAIOTBase.class"))
            terra = jar.read(prefix + "terrasteel/ItemTerraSteelAIOT.class")
            for text in (b"enabled", b"isEnabled", b"breakOtherBlockAxe"):
                self.assertIn(text, terra)
            self.assertIn(b"ItemTerraSteelAIOT", jar.read(prefix + "alfsteel/ItemAlfsteelAIOT.class"))
            recipe = json.loads(jar.read("data/aiotbotania/recipes/livingrock_aiot.json"))
            self.assertEqual(recipe["type"], "minecraft:crafting_shapeless")
            self.assertEqual(
                {x["item"] for x in recipe["ingredients"]}, {MOD_ITEMS["活石" + x] for x in "剑斧镐铲锄"}
            )
        with zipfile.ZipFile(self.files["mythicbotany"]) as jar:
            self.assertIn(b"TerraTruncatorItem", jar.read("mythicbotany/alftools/AlfsteelAxe.class"))
            self.assertIn(b"TerraShattererItem", jar.read("mythicbotany/alftools/AlfsteelPick.class"))

    def test_backpack_public_interfaces(self):
        prefix = "net/p3pp3rf1y/sophisticated"
        with zipfile.ZipFile(self.files["sophisticatedbackpacks"]) as jar:
            item = jar.read(prefix + "backpacks/backpack/BackpackItem.class")
            self.assertIn(b"getLinkedStorageEndpointRole", item)
            self.assertIn(
                b"getCapabilityInstance", jar.read(prefix + "backpacks/api/CapabilityBackpackWrapper.class")
            )
            self.assertIn(
                b"IStorageWrapper", jar.read(prefix + "backpacks/backpack/wrapper/IBackpackWrapper.class")
            )
            recipe = json.loads(jar.read("data/sophisticatedbackpacks/recipes/backpack.json"))
            self.assertEqual(recipe["type"], "sophisticatedbackpacks:basic_backpack")
            pattern = "".join(recipe["pattern"])
            self.assertEqual([pattern.count(x) for x in "LSC"], [4, 4, 1])
        with zipfile.ZipFile(self.files["sophisticatedcore"]) as jar:
            api = jar.read(prefix + "core/api/IStorageWrapper.class")
            self.assertIn(b"getInventoryHandler", api)
            self.assertIn(b"getContentsUuid", api)
            self.assertIn(b"ItemStackHandler", jar.read(prefix + "core/inventory/InventoryHandler.class"))

    def test_reobfuscated_jar(self):
        root = Path(__file__).resolve().parents[1]
        path = root / "forge/build/libs/minepartner-forge-1.20.1-0.1.3.jar"
        with zipfile.ZipFile(path) as jar:
            self.assertIsNone(jar.testzip())
            self.assertEqual(
                json.loads(jar.read("blueprints.json")),
                json.loads((root / "engine/blueprints.json").read_bytes()),
            )
            meta = tomllib.loads(jar.read("META-INF/mods.toml").decode())
            self.assertEqual(meta["mods"][0]["displayTest"], "IGNORE_ALL_VERSION")
            self.assertEqual(meta["mods"][0]["modId"], "minepartner")
            self.assertEqual(meta["mods"][0]["version"], "0.1.3")
            self.assertIn(b"0.1.3", jar.read("org/minepartner/forge/Session.class"))
            for name in jar.namelist():
                if name.endswith("/") or name in {
                    "META-INF/MANIFEST.MF",
                    "META-INF/mods.toml",
                    "LICENSE",
                    "pack.mcmeta",
                    "blueprints.json",
                }:
                    continue
                self.assertRegex(name, r"^org/minepartner/forge/[\w$]+\.class$")
                data = jar.read(name)
                self.assertEqual(int.from_bytes(data[6:8], "big"), 61)
                self.assertNotIn(b"net/minecraft/client/", data)
            packs = jar.read("org/minepartner/forge/Backpacks.class")
            for name in (
                b"getLinkedStorageEndpointRole",
                b"getContentsUuid",
                b"getInventoryHandler",
                b"getStackInSlot",
            ):
                self.assertIn(name, packs)
            for method in (
                b"insertItem",
                b"extractItem",
                b"setStackInSlot",
                b"getInventoryForInputOutput",
                b"getBackpackContents",
                b"CompoundTag",
            ):
                self.assertNotIn(method, packs)
            sink = jar.read("org/minepartner/forge/Actor$Sink.class")
            self.assertIsNotNone(re.search(rb"m_\d+_", sink))
            self.assertNotIn(b"handleAcceptTeleportPacket", sink)
