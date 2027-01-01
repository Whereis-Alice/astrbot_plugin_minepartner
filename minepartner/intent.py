"""Small action language shared by local phrases, the AstrBot tool and the planner."""

from __future__ import annotations

import json
import math
import re
from typing import Any

from .settings import ITEM, NAME, Refused, Settings

PLAYER = {"follow", "guard", "come", "give", "look", "wave"}
ITEMS = {
    "obtain",
    "prospect",
    "seek",
    "revisit",
    "collect",
    "craft",
    "make",
    "equip",
    "give",
    "smelt",
    "store",
    "take",
    "place",
    "use",
}
COUNT = {"collect", "prospect", "craft", "make", "obtain", "give", "smelt", "store", "take"}
POINT = {"face", "go", "place", "dig", "activate", "build", "design"}
SIMPLE = {
    "jump",
    "contents",
    "disengage",
    "stop",
    "stay",
    "sleep",
    "bedspawn",
    "enter",
    "exit",
    "organize",
    "attack",
    "retreat",
    "eat",
    "tend",
    "fish",
    "dance",
    "ride",
    "dismount",
    "pickup",
    "interact",
    "wake",
    "gear",
}
BUILDS = {"cabin", "bridge", "tower", "camp", "pavilion", "wall"}
OPS = (
    PLAYER
    | ITEMS
    | POINT
    | SIMPLE
    | {"door", "autonomy", "command", "return", "prepare", "supply", "clear", "hunt", "wait"}
)
MOBS = {
    "僵尸": "zombie",
    "骷髅": "skeleton",
    "小白": "skeleton",
    "蜘蛛": "spider",
    "洞穴蜘蛛": "cave_spider",
    "女巫": "witch",
    "溺尸": "drowned",
    "尸壳": "husk",
    "史莱姆": "slime",
    "掠夺者": "pillager",
    "烈焰人": "blaze",
    "幻翼": "phantom",
    "苦力怕": "creeper",
    "爬行者": "creeper",
    "末影人": "enderman",
    "小黑": "enderman",
    "猪灵": "piglin",
    "僵尸猪灵": "zombified_piglin",
    "僵尸猪人": "zombified_piglin",
    "监守者": "warden",
}
PREY = {
    "猪": "pig",
    "牛": "cow",
    "羊": "sheep",
    "鸡": "chicken",
    "兔子": "rabbit",
    "兔": "rabbit",
    "哞菇": "mooshroom",
    "蘑菇牛": "mooshroom",
    "疣猪兽": "hoglin",
}
HOSTILES = set(
    (
        "zombie zombie_villager husk drowned skeleton bogged stray spider cave_spider witch "
        "slime magma_cube blaze ghast pillager vindicator evoker vex ravager guardian elder_guardian phantom "
        "silverfish endermite hoglin zoglin piglin_brute wither_skeleton shulker breeze "
        "creeper enderman piglin zombified_piglin"
    ).split()
)
QUERIES = {
    "status",
    "inventory",
    "backpacks",
    "nearby",
    "players",
    "marks",
    "recipe",
    "find",
    "preview",
    "supplies",
    "site",
    "scan",
    "focus",
    "block",
    "search",
    "mods",
    "equipment",
    "needs",
    "threats",
    "recall",
}
MARK = re.compile(r"[\w\-]{1,20}")
DOORS = {
    "橡木门": "oak_door",
    "白桦木门": "birch_door",
    "云杉木门": "spruce_door",
    "深色橡木门": "dark_oak_door",
    "金合欢木门": "acacia_door",
    "丛林木门": "jungle_door",
    "红树木门": "mangrove_door",
    "樱花木门": "cherry_door",
    "苍白橡木门": "pale_oak_door",
    "竹门": "bamboo_door",
    "绯红木门": "crimson_door",
    "诡异木门": "warped_door",
    "铁门": "iron_door",
    "铜门": "copper_door",
}
TIMBER = {
    "深色橡木": "dark_oak",
    "苍白橡木": "pale_oak",
    "云杉木": "spruce",
    "白桦木": "birch",
    "樱花木": "cherry",
    "丛林木": "jungle",
    "金合欢木": "acacia",
    "红树木": "mangrove",
    "橡木": "oak",
}
_TIMBER_WORD = re.compile("|".join(TIMBER))
BOTANIA = {
    "白雏菊": "pure_daisy",
    "活石": "livingrock",
    "活木原木": "livingwood_log",
    "活木": "livingwood_log",
    "活木板": "livingwood_planks",
    "森林法杖": "twig_wand",
    "魔力池": "mana_pool",
    "魔力发射器": "mana_spreader",
    "魔力珍珠": "mana_pearl",
    "魔力钻石": "mana_diamond",
    "魔力钢锭": "manasteel_ingot",
    "魔力石板": "mana_tablet",
    "符文祭坛": "runic_altar",
    "火红莲": "endoflame",
    "花药台": "apothecary_default",
    "植物魔法辞典": "lexicon",
    "泰拉钢锭": "terrasteel_ingot",
    "泰拉之刃": "terra_sword",
    "泰拉粉碎者": "terra_pick",
    "泰拉断裂者": "terra_axe",
    "魔钢剑": "manasteel_sword",
    "魔钢镐": "manasteel_pick",
    "源质钢锭": "elementium_ingot",
    "源质钢镐": "elementium_pickaxe",
    "源质钢剑": "elementium_sword",
    "精灵尘": "pixie_dust",
    "龙石": "dragonstone",
}
for color, dye in zip(
    "白 橙 品红 淡蓝 黄 黄绿 粉 灰 淡灰 青 紫 蓝 棕 绿 红 黑".split(),
    "white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue brown green red black".split(),
    strict=True,
):
    BOTANIA[color + "色神秘花"] = dye + "_mystical_flower"
    BOTANIA[color + "色神秘花瓣"] = dye + "_petal"

MOD_ITEMS = {
    "精妙背包": "sophisticatedbackpacks:backpack",
    "铜制背包": "sophisticatedbackpacks:copper_backpack",
    "铁制背包": "sophisticatedbackpacks:iron_backpack",
    "金制背包": "sophisticatedbackpacks:gold_backpack",
    "钻石背包": "sophisticatedbackpacks:diamond_backpack",
    "下界合金背包": "sophisticatedbackpacks:netherite_backpack",
    "精灵钢": "mythicbotany:alfsteel_ingot",
    "精灵钢锭": "mythicbotany:alfsteel_ingot",
    "精灵钢粒": "mythicbotany:alfsteel_nugget",
    "精灵钢块": "mythicbotany:alfsteel_block",
    "精灵凝聚板": "mythicbotany:mana_infuser",
    "精灵之刃": "mythicbotany:alfsteel_sword",
    "精灵粉碎者": "mythicbotany:alfsteel_pick",
    "精灵断裂者": "mythicbotany:alfsteel_axe",
    "精灵盔": "mythicbotany:alfsteel_helmet",
    "精灵战甲": "mythicbotany:alfsteel_chestplate",
    "精灵护腿": "mythicbotany:alfsteel_leggings",
    "精灵靴": "mythicbotany:alfsteel_boots",
    "源质钢矿石": "mythicbotany:elementium_ore",
    "源质钢矿": "mythicbotany:elementium_ore",
    "粗源质钢": "mythicbotany:raw_elementium",
    "龙石矿石": "mythicbotany:dragonstone_ore",
    "龙石矿": "mythicbotany:dragonstone_ore",
    "魔钢全能工具": "aiotbotania:manasteel_aiot",
    "魔力钢全能工具": "aiotbotania:manasteel_aiot",
    "活木全能工具": "aiotbotania:livingwood_aiot",
    "活石全能工具": "aiotbotania:livingrock_aiot",
    "源质钢全能工具": "aiotbotania:elementium_aiot",
    "泰拉全能工具": "aiotbotania:terra_aiot",
    "泰拉钢全能工具": "aiotbotania:terra_aiot",
    "精灵钢全能工具": "aiotbotania:alfsteel_aiot",
}
for base, prefix in (("活木", "livingwood"), ("活石", "livingrock")):
    for tool, suffix in zip(
        ("剑", "斧", "镐", "铲", "锄", "剪刀"),
        ("sword", "axe", "pickaxe", "shovel", "hoe", "shears"),
        strict=True,
    ):
        MOD_ITEMS[base + tool] = f"aiotbotania:{prefix}_{suffix}"

MATERIAL = {
    **{name: "botania:" + path for name, path in BOTANIA.items()},
    **MOD_ITEMS,
    **DOORS,
    "原木": "oak_log",
    "橡木": "oak_log",
    "橡木原木": "oak_log",
    "木头": "oak_log",
    "木板": "oak_planks",
    "橡木木板": "oak_planks",
    "圆石": "cobblestone",
    "深板岩圆石": "cobbled_deepslate",
    "煤矿": "coal_ore",
    "粗铁": "raw_iron",
    "粗铜": "raw_copper",
    "粗金": "raw_gold",
    "玻璃板": "glass_pane",
    "石头": "stone",
    "面包": "bread",
    "火把": "torch",
    "红石火把": "redstone_torch",
    "萤石": "glowstone",
    "萤石粉": "glowstone_dust",
    "土": "dirt",
    "泥土": "dirt",
    "煤炭": "coal",
    "钻石": "diamond",
    "钻石矿": "diamond_ore",
    "铁矿": "iron_ore",
    "铁矿石": "iron_ore",
    "金矿石": "gold_ore",
    "铜矿石": "copper_ore",
    "钻石矿石": "diamond_ore",
    "红石矿": "redstone_ore",
    "青金石矿": "lapis_ore",
    "绿宝石矿": "emerald_ore",
    "煤矿石": "coal_ore",
    "深层铁矿": "deepslate_iron_ore",
    "深层钻石矿": "deepslate_diamond_ore",
    "铁锭": "iron_ingot",
    "金锭": "gold_ingot",
    "铜锭": "copper_ingot",
    "煤": "coal",
    "木炭": "charcoal",
    "沙子": "sand",
    "沙": "sand",
    "红石": "redstone",
    "青金石": "lapis_lazuli",
    "绿宝石": "emerald",
    "金矿": "gold_ore",
    "铜矿": "copper_ore",
    "石铲": "stone_shovel",
    "铁铲": "iron_shovel",
    "木铲": "wooden_shovel",
    "石锄": "stone_hoe",
    "铁锄": "iron_hoe",
    "钻石斧": "diamond_axe",
    "铁头盔": "iron_helmet",
    "铁胸甲": "iron_chestplate",
    "铁护腿": "iron_leggings",
    "铁靴子": "iron_boots",
    "熟牛肉": "cooked_beef",
    "牛排": "cooked_beef",
    "熟猪排": "cooked_porkchop",
    "熟鸡肉": "cooked_chicken",
    "熟羊肉": "cooked_mutton",
    "烤土豆": "baked_potato",
    "工作台": "crafting_table",
    "熔炉": "furnace",
    "箱子": "chest",
    "木棍": "stick",
    "小麦": "wheat",
    "甜浆果": "sweet_berries",
    "苹果": "apple",
    "玻璃": "glass",
    "木镐": "wooden_pickaxe",
    "石镐": "stone_pickaxe",
    "铁镐": "iron_pickaxe",
    "钻石镐": "diamond_pickaxe",
    "木剑": "wooden_sword",
    "石剑": "stone_sword",
    "铁剑": "iron_sword",
    "钻石剑": "diamond_sword",
    "木斧": "wooden_axe",
    "石斧": "stone_axe",
    "铁斧": "iron_axe",
    "盾牌": "shield",
    "书架": "bookshelf",
    "木桶": "barrel",
    "漏斗": "hopper",
    "营火": "campfire",
    "纸": "paper",
    "书": "book",
    "梯子": "ladder",
    "白桦原木": "birch_log",
    "云杉原木": "spruce_log",
    "白桦木板": "birch_planks",
    "云杉木板": "spruce_planks",
    "丛林原木": "jungle_log",
    "金合欢原木": "acacia_log",
    "深色橡木原木": "dark_oak_log",
    "樱花原木": "cherry_log",
    "红树原木": "mangrove_log",
    "苍白橡木原木": "pale_oak_log",
    "丛林木板": "jungle_planks",
    "金合欢木板": "acacia_planks",
    "深色橡木木板": "dark_oak_planks",
    "樱花木板": "cherry_planks",
    "红树木板": "mangrove_planks",
    "苍白橡木木板": "pale_oak_planks",
}
STRUCTURES = {
    "林间小屋": "cabin",
    "小屋": "cabin",
    "房子": "cabin",
    "木桥": "bridge",
    "桥": "bridge",
    "瞭望塔": "tower",
    "塔": "tower",
    "营地": "camp",
    "城墙": "wall",
    "观景亭": "pavilion",
    "亭子": "pavilion",
}
NUMBERS = {n: i for i, n in enumerate("零一二三四五六七八九十")} | {"两": 2}
MISSING = (
    r"(?:还)?(?:缺|差|要|需要)(?:啥|什么|哪些|多少)(?:材料|东西)?|(?:材料|木头|木板)?够(?:不够|了?吗)|能做吗"
)
ALIASES = {
    "跟上": "follow",
    "跟紧": "follow",
    "跟着我走": "follow",
    "跟上我": "follow",
    "跟随我": "follow",
    "跟我来": "follow",
    "跟紧我": "follow",
    "跟着我": "follow",
    "跟我走": "follow",
    "跟随": "follow",
    "保护我一下": "guard",
    "护送我": "guard",
    "来我这里": "come",
    "来我这儿": "come",
    "快过来": "come",
    "保护我": "guard",
    "护卫": "guard",
    "来我这": "come",
    "过来": "come",
    "到我身边": "come",
    "停手": "stop",
    "快停": "stop",
    "快停下": "stop",
    "别动": "stop",
    "停止行动": "stop",
    "待命": "stay",
    "停": "stop",
    "停止": "stop",
    "急停": "stop",
    "停下": "stop",
    "别跟了": "stop",
    "原地待命": "stay",
    "吃饭": "eat",
    "吃东西": "eat",
    "睡觉": "sleep",
    "起床": "wake",
    "钓鱼": "fish",
    "跳舞": "dance",
    "挥手": "wave",
    "看我": "look",
    "穿好装备": "gear",
    "穿上护甲": "gear",
    "整备": "gear",
    "看看资源": "scan",
    "侦察": "scan",
    "捡东西": "pickup",
    "收庄稼": "tend",
    "跳一下": "jump",
    "看箱子": "contents",
    "别打了": "disengage",
    "脱战": "disengage",
    "打怪": "attack",
    "清怪": "clear 3",
    "清理附近的怪": "clear 3",
    "快撤": "retreat",
    "撤退": "retreat",
    "附近有怪吗": "threats",
    "查看装备": "equipment",
    "还记得哪里": "recall",
    "回到工作台": "revisit crafting_table",
    "工作台在哪": "recall crafting_table",
    "上船": "ride",
    "下船": "dismount",
    "状态": "status",
    "你在哪": "status",
    "背包": "inventory",
    "背包里有什么": "inventory",
    "你在哪里": "status",
    "看看周围": "nearby",
    "在线玩家": "players",
    "附近": "nearby",
    "玩家": "players",
    "地标": "marks",
    "回家": "return 家",
    "小屋备料": "prepare cabin",
    "盖房子": "build cabin",
    "盖个房子": "build cabin",
    "造房子": "build cabin",
    "搭桥": "build bridge",
    "造塔": "build tower",
    "扎营": "build camp",
    "建亭子": "build pavilion",
    "筑墙": "build wall",
}


def material(value: Any) -> str:
    if not isinstance(value, str):
        raise Refused("请提供物品或方块的英文 ID。")
    name = MATERIAL.get(value, value.lower().removeprefix("minecraft:"))
    if not ITEM.fullmatch(name) or ".." in name or (value.lower().startswith("minecraft:") and ":" in name):
        raise Refused("未知物品名称，请用如 oak_log 的英文 ID。")
    return name


def target_item(op: str, value: Any) -> str:
    # Only harvest and plank recipes accept families. Placement, delivery and
    # storage still name a concrete item and cannot choose an arbitrary variant.
    if op == "seek" and isinstance(value, str):
        value = {"床": "bed", "门": "door", "水": "water", "水源": "water", "树": "logs", "树木": "logs"}.get(
            value, value
        )
    if op in ("collect", "seek", "obtain") and value in ("木头", "原木"):
        return "logs"
    if op in ("make", "craft", "needs", "obtain") and value == "木板":
        return "planks"
    return material(value)


def integer(value: Any, lo: int, hi: int) -> int:
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,9}", value):
        value = int(value)
    if type(value) is not int or not lo <= value <= hi:
        raise Refused(f"数值需为 {lo} 到 {hi} 的整数。")
    return value


def position(value: Any, cfg: Settings, state: dict) -> list[int]:
    if not isinstance(value, list) or len(value) != 3:
        raise Refused("坐标按 x y z 填写。")
    p = [integer(v, -30000000, 30000000) for v in value]
    if not -64 <= p[1] < 320:
        raise Refused("高度超出 -64…319。")
    if state.get("pos") and math.dist(p, state["pos"]) > cfg.max_range:
        raise Refused(f"离我太远了，单次最远 {cfg.max_range} 格。")
    return p


def design(value: Any, limit: int) -> dict:
    if not isinstance(value, dict):
        raise Refused("自定义建筑需要 palette 和 layers。")
    palette, layers = value.get("palette"), value.get("layers")
    if (
        not isinstance(palette, dict)
        or not palette
        or not all(isinstance(k, str) and re.fullmatch("[A-Z]", k) for k in palette)
    ):
        raise Refused("调色板请使用 A 到 Z 的单个大写字母。")
    palette = {k: material(v) for k, v in palette.items()}
    if not isinstance(layers, list) or not layers:
        raise Refused("蓝图至少要有一层，从地面向上排列。")
    count, width, depth = 0, None, None
    for layer in layers:
        if not isinstance(layer, list) or not layer:
            raise Refused("每层至少要有一行。")
        depth = depth or len(layer)
        if len(layer) != depth:
            raise Refused("每层的行数应相同。")
        for row in layer:
            if not isinstance(row, str) or not row or set(row) - set(palette) - {"."}:
                raise Refused("每行至少有一格，仅使用调色板字符和英文句点。")
            width = width or len(row)
            if len(row) != width:
                raise Refused("每一行的宽度应相同。")
            count += len(row) - row.count(".")
    if not 1 <= count <= limit:
        raise Refused(f"蓝图大小应为 1–{limit} 块。")
    return {"palette": palette, "layers": layers}


def command(text: Any, cfg: Settings, admin: bool) -> str:
    if not cfg.allow_commands or not admin:
        raise Refused("游戏指令需管理员启用且由 QQ 管理员明确发起。")
    if not isinstance(text, str) or len(text) > 220 or re.search(r"[\x00-\x1f\x7f]", text):
        raise Refused("指令格式无效。")
    line = text.strip().lstrip("/").strip()
    verb = line.split(maxsplit=1)[0].lower() if line else ""
    if not re.fullmatch(r"(?:[a-z0-9_.-]+:)?[a-z0-9_.-]+", verb):
        raise Refused("指令名无效。")
    name = verb.rpartition(":")[2]
    entries = {c.lower() for c in cfg.commands}
    if entries:
        if cfg.command_mode == "whitelist" and not (
            verb in entries or (verb.startswith("minecraft:") and name in entries)
        ):
            raise Refused(f"指令 {verb} 不在白名单内。")
        if cfg.command_mode == "blacklist" and (verb in entries or name in entries):
            raise Refused(f"指令 {verb} 已被黑名单禁止。")
    if name in ("setblock", "fill") and not cfg.allow_build:
        raise Refused("已关闭建造。")
    return line


def action_op(step: Any, index: int) -> str:
    if not isinstance(step, dict):
        raise Refused(f"第 {index} 步不是动作对象，整组未执行。")
    if "op" not in step:
        raise Refused(f"第 {index} 步缺少动作名 op，整组未执行。")
    op = step["op"]
    if not isinstance(op, str) or not op.strip():
        raise Refused(f"第 {index} 步的 op 需要填写动作名，整组未执行。")
    if op not in OPS:
        # Never echo arbitrary model fields or embedded commands to public chat.
        label = f"「{op}」" if re.fullmatch(r"[a-z]{2,16}", op) else ""
        raise Refused(f"第 {index} 步的动作{label}暂不支持，整组未执行。")
    return op


_ARGUMENTS = {"args", "arguments", "params", "parameters"}
_OP_KEYS = {"op", "action", "type"}


def _flatten_step(value: dict, index: int) -> dict:
    """Accept one object of parameters, never nested operations or permission hints."""
    step = value.copy()
    wrappers = _ARGUMENTS.intersection(step)
    if wrappers:
        if len(wrappers) != 1:
            raise Refused(f"第 {index} 步有多组参数，整组未执行。")
        params = step.pop(wrappers.pop())
        if not isinstance(params, dict) or (_ARGUMENTS | _OP_KEYS).intersection(params):
            raise Refused(f"第 {index} 步的参数需要是单层对象，整组未执行。")
        if step.keys() & params.keys():
            raise Refused(f"第 {index} 步的参数重复，整组未执行。")
        if not _OP_KEYS.intersection(step) and "name" not in step:
            raise Refused(f"第 {index} 步缺少动作名 op，整组未执行。")
        step.update(params)
    if {"uuid", "admin", "actions", "autonomous", "handover", "ordered", "tunnel"}.intersection(step):
        raise Refused(f"第 {index} 步含有内部控制字段，整组未执行。")
    return step


def model_actions(data: dict) -> list[dict]:
    """Normalize only unambiguous model fields, before autonomy or player permissions."""
    if "actions" not in data and {"action", "op", "type", "steps", "plan"}.intersection(data):
        raise Refused("模型计划缺少 actions 数组，未执行。")
    if not isinstance(data.get("actions", []), list):
        raise Refused("模型计划的 actions 必须是数组，未执行。")
    steps = []
    for index, value in enumerate(data.get("actions", []), 1):
        if not isinstance(value, dict):
            raise Refused(f"第 {index} 步不是动作对象，整组未执行。")
        step = _flatten_step(value, index)
        fields = [key for key in ("op", "type", "action") if key in step]
        # name is normally a landmark or blueprint parameter, never override it.
        if not fields and isinstance(step.get("name"), str):
            token = step["name"].strip().lower()
            if token in OPS - {"build", "prepare", "supply", "return", "command"}:
                fields = ["name"]
        for key in fields:
            token = step.pop(key)
            if not isinstance(token, str) or not token.strip():
                raise Refused(f"第 {index} 步的 {key} 需要填写动作名，整组未执行。")
            token = token.strip().lower()
            if "op" in step and step["op"] != token:
                raise Refused(f"第 {index} 步的动作名字段冲突，整组未执行。")
            step["op"] = token
        op = action_op(step, index)
        if op not in {"build", "prepare", "supply", "return"} and "name" in step:
            if not isinstance(step["name"], str) or step["name"].strip().lower() != op:
                raise Refused(f"第 {index} 步的 name 和动作含义不明确，整组未执行。")
            step.pop("name")
        if "target" in step:
            if op in PLAYER:
                destination = "player"
            elif op in {"attack", "clear", "hunt"}:
                destination = "mob"
            elif op in POINT or op in ("enter", "exit", "bedspawn"):
                destination = "pos"
            elif op in ITEMS:
                destination = "item"
            else:
                raise Refused(f"第 {index} 步的 target 用途不明确，整组未执行。")
            if destination in step and step[destination] != step["target"]:
                raise Refused(f"第 {index} 步的目标冲突，整组未执行。")
            step[destination] = step.pop("target")
        if (
            (op in PLAYER or op in ("enter", "exit"))
            and "player" in step
            and (not isinstance(step["player"], str) or not step["player"].strip())
        ):
            raise Refused(f"第 {index} 步的玩家目标无效，整组未执行。")
        if "mob" in step and op in {"attack", "clear", "hunt"} and not step["mob"]:
            raise Refused(f"第 {index} 步没有指定有效的生物，整组未执行。")
        steps.append(step)
    return steps


def validate(
    actions: Any, cfg: Settings, state: dict, me: str = "", admin: bool = False, marks: dict | None = None
) -> list[dict]:
    if not isinstance(actions, list) or not actions:
        raise Refused("请安排至少一个动作。")
    out = []
    for index, a in enumerate(actions, 1):
        op = action_op(a, index)
        try:
            out.append(_validate_step(a, op, cfg, state, me, admin, marks, len(actions)))
        except Refused as exc:
            raise Refused(f"第 {index} 步（{op}）未通过检查，{exc}") from exc
    return out


def _validate_step(
    a: dict, op: str, cfg: Settings, state: dict, me: str, admin: bool, marks: dict | None, size: int
) -> dict:
    step: dict[str, Any] = {"op": op}
    if op == "autonomy":
        raise Refused("切换自主模式需要单独提出。")
    if op in {"stop", "stay", "command"} and size > 1:
        raise Refused("停止、待命或管理指令需要单独执行。")
    if op in ("collect", "prospect", "dig", "tend") and not cfg.allow_dig:
        raise Refused("已关闭采掘。")
    if op in ("build", "design", "place", "tend", "prepare", "supply", "door") and not cfg.allow_build:
        raise Refused("已关闭建造。")
    if op in ("contents", "store", "take", "smelt", "activate", "interact", "use") and not cfg.allow_storage:
        raise Refused("请先在面板允许容器与使用交互。")
    if "bench" in a:
        if op != "make" or type(a["bench"]) is not bool:
            raise Refused("只有连锁合成可以指定是否放置工作台。")
        if a["bench"]:
            if not cfg.allow_build:
                raise Refused("放置工作台需要建造权限。")
            step["bench"] = True
    if op in ("clear", "hunt"):
        step["count"] = integer(a.get("count", 1 if op == "hunt" else 3), 1, 999999999)
    if op == "hunt":
        mob = material(PREY.get(str(a.get("mob")), a.get("mob")))
        if mob not in PREY.values():
            raise Refused("请指定猎物，例如 hunt cow 2。")
        step["mob"] = mob
    if op == "wait":
        step["seconds"] = integer(a.get("seconds", 1), 1, 999999999)
    if op in ("attack", "clear") and a.get("mob"):
        mob = material(MOBS.get(str(a["mob"]), a["mob"]))
        if mob not in HOSTILES and not (cfg.transport == "forge" and ":" in mob):
            raise Refused("只能选择支持的敌怪。监守者请保持距离。")
        step["mob"] = mob
    if op in PLAYER or (op in ("enter", "exit") and "player" in a):
        if op in ("enter", "exit") and (a.get("pos") is not None or not a.get("player")):
            raise Refused("请指定要跟随的玩家，或单独指向门。")
        p = a.get("player") or "me"
        p = me if p in ("me", "我", "self") else p
        if not isinstance(p, str) or not NAME.fullmatch(p):
            raise Refused("请先 /mp bind 游戏名，或明确指定在线玩家名。")
        if p.lower() == str(state.get("name", "")).lower():
            raise Refused("不能把自己当作目标。")
        step["player"] = p
    if op in ITEMS:
        step["item"] = target_item(op, a.get("item"))
    if "hand" in a:
        if cfg.transport != "forge":
            raise Refused("副手照明需要 Forge 服务端伙伴。")
        if op != "equip" or step["item"] not in _LIGHTS or a["hand"] not in ("offhand", "stow"):
            raise Refused("请指定副手照明物品与操作。")
        step["hand"] = a["hand"]
    if op in COUNT:
        step["count"] = integer(a.get("count", 1), 1, 64 if op == "smelt" else 999999999)
    if op == "prospect":
        if cfg.transport != "forge":
            raise Refused("开矿道需要 Forge 服务端伙伴。普通采矿可以用 collect。")
        if step["item"] not in PROSPECT.values() or step["count"] > cfg.max_blocks:
            raise Refused("请指定可开矿道寻找的矿物，数量不能超过本次方块预算。")
    if "select" in a:
        if (
            op not in ("give", "store", "take")
            or not isinstance(a["select"], str)
            or a["select"] not in SELECTION
        ):
            raise Refused("请明确要交付或存取的物品条件。")
        step["select"] = a["select"]
    if op == "obtain" and "fresh" in a:
        if type(a["fresh"]) is not bool:
            raise Refused("请明确是否需要额外制作。")
        if a["fresh"]:
            step["fresh"] = True
    if op == "door":
        if "item" in a:
            name = "wooden_door" if a["item"] == "木门" else material(a["item"])
            if not name.endswith("_door"):
                raise Refused("请提供门的材料，或省略材料让我选择。")
            step["item"] = name
        if a.get("pos") is not None:
            step["pos"] = position(a["pos"], cfg, state)
    if op in ("enter", "exit", "bedspawn") and a.get("pos") is not None:
        if a["pos"] == "target":
            if not me:
                raise Refused("请先绑定角色再指向床或门。")
            step["pos"] = "target"
        else:
            step["pos"] = position(a["pos"], cfg, state)
    elif op == "activate" and a.get("pos") == "target" and cfg.transport == "forge":
        if not me:
            raise Refused("请先绑定角色再指向方块。")
        step["pos"] = "target"
    elif op == "dig" and a.get("pos") == "front_door":
        if "end" in a or ("item" in a and not material(a["item"]).endswith("_door")):
            raise Refused("正前方一次只能拆一扇门。")
        step["pos"] = "front_door"
    elif op == "dig" and a.get("pos") == "target":
        if not me or "end" in a:
            raise Refused("指向拆除需要绑定玩家，一次指向一个方块。")
        step["pos"] = "target"
    elif op in POINT and (op not in ("build", "design") or a.get("pos") is not None):
        step["pos"] = position(a.get("pos"), cfg, state)
    if op == "dig":
        if "end" in a:
            step["end"] = position(a["end"], cfg, state)
            if (
                math.prod(abs(x - y) + 1 for x, y in zip(step["pos"], step["end"], strict=True))
                > cfg.max_blocks
            ):
                raise Refused("拆除范围超过单次方块预算，请分区拆除。")
        if "item" in a:
            step["item"] = material(a["item"])
    if op in ("build", "prepare", "supply"):
        name = a.get("name", "cabin")
        if not isinstance(name, str) or name not in BUILDS:
            raise Refused("可选建筑为 " + ", ".join(sorted(BUILDS)))
        step["name"] = name
        if "wood" in a:
            if a["wood"] not in TIMBER.values():
                raise Refused("请选择可用的原木种类。")
            step["wood"] = a["wood"]
    if op == "design":
        step["design"] = design(a.get("design"), cfg.max_blocks)
    if op == "return":
        name = a.get("name", "家")
        if not isinstance(name, str) or name not in (marks or {}):
            raise Refused("没有这个地标，请用 /mp marks 查看。")
        mark = marks[name]
        if mark["dimension"] != state.get("dimension"):
            raise Refused("地标位于其他维度。")
        step = {"op": "go", "pos": position(mark["pos"], cfg, state)}
    if op == "command":
        step["text"] = command(a.get("text"), cfg, admin)
    if cfg.transport != "forge" and ":" in step.get("item", ""):
        raise Refused("模组物品需要 Forge 服务端伙伴。")
    return step


_COORD = r"(?<!\d)(-?\d{1,9})[\s,，]+(-?\d{1,9})[\s,，]+(-?\d{1,9})(?!\d)"
_DEMOLITION = re.compile(
    r"拆(?:除|掉|了|开|下|去|光|毁|解)?|挖(?:掉|开|走|穿|除)|敲(?:掉|碎|开)|砸(?:掉|开|碎)|"
    r"打掉|卸下|卸掉|破坏|移除|清除|推掉|铲掉|凿开|打通|刨掉|破开|毁掉|"
    r"\b(?:dig|demolish|dismantle|break|tear down|remove|mine out)\b",
    re.I,
)
_PASSIVE = re.compile(
    r"不(?:要|用|许|能|准|可|会|想|该|必|得|拆|挖)|别|禁止|避免|无需|防止|怎么|如何|为什么|能否|会不会|"
    r"假如|假设|如果|不希望|不打算|没(?:有)?(?:让|叫|要|请|打算)|只是问|只问|只看|预览|模拟|告诉我|解释|(?:有人|他|她)说|"
    r"(?:你|你们)(?:会|能|可以)拆.*吗|(?:能|可以|会)拆(?:吗|不)|拆.*(?:会怎样|会怎么样|有什么|过吗|了吗)|"
    r"\b(?:do not|don't|never|avoid|without|how to|preview|simulate)\b",
    re.I,
)
_POINTED = re.compile(r"我(?:现在|正在)?(?:指|看|瞄准|对准)(?:着|向)?的|准[心星]|\bdig\s+target\b", re.I)
_FRONT_DOOR = re.compile(
    r"(?:你(?:自己)?的?|(?<!我)(?<!我的))正?(?:前面|前方|面前|眼前|跟前|正对着).{0,14}(?<!活板)(?<!栅栏)门(?!框|洞|板|把手)|\bdig\s+front_door\b",
    re.I,
)
_DOOR_NAME = "(?:" + "|".join(sorted(DOORS, key=len, reverse=True)) + "|木门|门)"
_DOOR_PLACE = r"(?:(?:给我|帮我|请|麻烦|你|去|先|来){0,4})"
_DOOR_QTY = r"(?:这|那)?(?:一|1)?(?:个|扇|道)?"
_BLOCK_WORDS = {
    "陷阱箱": "trapped_chest",
    "末影箱": "ender_chest",
    "木箱": "chest",
    "高炉": "blast_furnace",
    "烟熏炉": "smoker",
    "石砖": "stone_bricks",
    "安山岩": "andesite",
    "闪长岩": "diorite",
    "花岗岩": "granite",
    "铁块": "iron_block",
    "金块": "gold_block",
    "钻石块": "diamond_block",
    "红石块": "redstone_block",
    **DOORS,
    **{
        k: v
        for k, v in MATERIAL.items()
        if (k.endswith(("原木", "木板", "矿石", "神秘花", "背包")) and len(k) > 2)
        or v.endswith("_ore")
        or k
        in {
            "玻璃板",
            "玻璃",
            "圆石",
            "深板岩圆石",
            "石头",
            "泥土",
            "工作台",
            "箱子",
            "熔炉",
            "火把",
            "红石火把",
            "萤石",
            "梯子",
            "书架",
            "木桶",
            "漏斗",
            "营火",
            "沙子",
            "白雏菊",
            "活石",
            "活木",
            "魔力池",
            "魔力发射器",
            "符文祭坛",
            "火红莲",
            "花药台",
            "精灵钢块",
            "精灵凝聚板",
        }
    },
}
_BLOCK_NAME = "(?:" + "|".join(map(re.escape, sorted(_BLOCK_WORDS, key=len, reverse=True))) + ")"
_BLOCK_MATCH = re.compile(_BLOCK_NAME)
_POINT_VERB = r"(?:拆下来|拆下|拆掉|拆除|拆了|敲掉|挖掉|打掉|移除|砸掉|拆|挖|卸掉|破坏)"
_POINT_OBJECT = r"我(?:现在|正在)?(?:指|看|瞄准|对准)(?:着|向)?的|(?:我的?)?准[星心](?:所?对准|对着|瞄准|指向|指着|下)?的?"
_POINT_QTY = r"(?:这|那)?(?:一|1)?(?:个|扇|道|块|台|朵|座)?"
_POINT_TARGET = (
    rf"(?:{_POINT_OBJECT})(?:(?:这|那)(?:一|1)?块|"
    rf"{_POINT_QTY}(?:{_BLOCK_NAME}|方块|[a-z0-9_.-]+:[a-z0-9_./-]+))"
)
_POINT_ORDER = re.compile(
    rf"{_DOOR_PLACE}(?:(?:把|将)?{_POINT_TARGET}(?:给我)?{_POINT_VERB}|"
    rf"{_POINT_VERB}{_POINT_TARGET})(?:吧|一下|了)?",
    re.I,
)


def pointed_material(part: str, pointed: re.Match) -> str:
    """Parse the noun attached to the player's pointer, independently of model arguments."""
    tail = part[pointed.end() :].strip()
    if pointed[0].lower().startswith("dig"):
        return material(tail) if tail else ""
    if pointed[0] in {"准心", "准星"}:
        tail = re.sub(r"^(?:所?对准|对着|瞄准|指向|指着|下)?的?", "", tail)
    tail = re.sub(rf"^{_POINT_QTY}\s*", "", tail)
    tail = re.sub(rf"(?:给我|帮我|给它)?(?:{_POINT_VERB}|敲|卸|砍|打碎).*$", "", tail)
    name = re.sub(r"(?:吧|一下|了|啊|呀|啦|哦|呗|嘛|。|！|!)\s*$", "", tail).strip()
    if name in {"", "方块", "东西", "门", "木门", "目标"}:
        return ""
    if name in _BLOCK_WORDS:
        return _BLOCK_WORDS[name]
    if name in MATERIAL or ITEM.fullmatch(name.lower()):
        return material(name)
    raise Refused("没认清你点名的方块，请说出它的名称或 ID。只想拆准星下这一块可以说「拆我指着的这块」。")


def demolition_material(part: str) -> str:
    """Keep an explicit material even when a model omits the optional filter."""
    if pointed := _POINTED.search(part):
        return pointed_material(part, pointed)
    # Don't turn a longer unrecognised name such as 水晶箱子 into an ordinary chest.
    if _DEMOLITION.search(part) and (label := re.search(r"[这那](?:一|1)?[块个台座朵]", part)):
        return pointed_material(part, label)
    if m := re.search(r"(?:\d|front_door)\s+([a-z0-9_./:-]+)\s*$", part, re.I):
        if ITEM.fullmatch(m[1].lower()):
            return material(m[1])
    if m := re.search(r"[a-z0-9_.-]+:[a-z0-9_./-]+", part, re.I):
        return material(m[0])
    if m := _BLOCK_MATCH.search(part):
        return _BLOCK_WORDS[m[0]]
    return ""


SELECTION = {
    "fortune": "时运",
    "silk_touch": "精准采集",
    "sharpness": "锋利",
    "enchanted": "附魔",
    "plain": "未附魔",
    "worn": "旧",
}
_FILTER = r"(?:未附魔|没有附魔|没附魔|不带附魔|时运|精准采集|锋利|附魔|用过|旧)的?"


def selection(text: str) -> str:
    if re.search(r"(?:未|没有|没|不带)附魔", text):
        return "plain"
    for choice, word in SELECTION.items():
        if choice == "worn":
            word = r"(?:用过的?|旧(?=的|那|一|[把件个]|[铁石钻木金下界合金]{0,5}[镐斧剑铲锄盔靴甲弓盾]))"
        if re.search(word, text) and not re.search(
            r"(?:不|别|不要|没|没有|不是)(?:带|有)?(?:的)?" + word, text
        ):
            return choice
    return ""


def scope_transfers(text: str, steps: list[dict]) -> None:
    """Match a requested variant to its own transfer, including identical item types."""
    transfers = [s for s in steps if s["op"] in ("give", "store", "take")]
    if not transfers:
        return
    parts = [
        p
        for p in re.split(r"[。！!?？；;\n，,]|->|→|然后再?|接着|最后|再(?=把|给|存|取)", text)
        if re.search(r"给|交|递|扔|存|放|取|拿|give|store|take", p, re.I)
    ]
    for index, step in enumerate(transfers):
        if len(transfers) == len(parts):
            part = parts[index]
        elif len(transfers) == 1:
            part = text
        else:
            matches = [
                p
                for p in parts
                if step["item"] in p or any(v == step["item"] and k in p for k, v in MATERIAL.items())
            ]
            if len(matches) != 1:
                if not step.get("select") and selection(text):
                    raise Refused("请分别说清要给、存、取哪件装备，我先不动物品。")
                continue
            part = matches[0]
        if choice := selection(part):
            step["select"] = choice


# Look at the full sentence before splitting it into orders. The words
# introducing a quotation, hypothetical or cancellation may be in another clause.
_DISCUSSION = re.compile(
    r"(?:如果|假设|假如|要是)(?:我|有人|你|他|她|我们|玩家)?(?:这样|这么)?(?:跟你)?(?:说|叫|让|要求|喊|问|输入|发)"
    r"|(?:只是|只想|就是|仅仅|举个|举一个)(?:在)?(?:问|看看|想问|想知道|知道|例子|举例|测试|打个比方)"
    r"|(?:只是|就是|仅供|这是|当成)(?:个|一个)?(?:例子|示例|举例|假设|比方)"
    r"|(?:比如说?|例如|举个例子|打个比方|原话是|我在想|开个玩笑|说着玩|别当真)"
    r"|(?:是不是|有没有|是否|难道)(?:我|曾经|刚才|刚刚)?(?:说过|叫|让|请|要求|喊)"
)


def discussion(text: str) -> bool:
    """A quoted example remains an example even after a comma or address."""
    return bool(_DISCUSSION.search(text))


_DISCUSS_WORK = re.compile(
    r"(?:我|有人|他|她)(?:可)?没(?:有)?(?:让|叫|要|请)你(?:动|执行|操作)"
    r"|(?:别|不要|不许|不用|禁止|先不|暂时不|无需)(?:真的?|实际|现在|马上|直接|再)?(?:执行|操作|动手|行动|施工|开工|照做|动(?:了|啊|哈|哦)?(?:[，,。！!?？\s]|$))"
    r"|(?:今天|这次|现在|先|暂时)(?:不要|别|不)(?:动门|动工|动它|动这|动那|碰它|碰门)"
    r"|(?:能听懂|听得懂|能做到|做得到|做得到吗|能办到|是什么意思|会怎么做|会发生什么|后果是什么)"
    r"|(?:你|她|它)(?:会不会|能不能|可以|会|能)(?:自己)?(?:做|装|安|拆|挖|建).{0,40}(?:吗|么|嘛)[。？！?!\s]*$"
)


_NO_SLEEP = r"(?:先)?(?:别|不要|不用|无需|不必|不需要|不)(?:去)?睡(?:觉)?"


def _without_sleep(text: str) -> str:
    """Keep a request to set spawn when the only negation refers to sleeping."""
    text = re.sub(rf"^{_NO_SLEEP}[，,、 ]*(?:只要|只需|就|只)", "", text)
    return re.sub(rf"[，,、 ]*{_NO_SLEEP}$", "", text)


def check_work_request(text: str, steps: list[dict]) -> None:
    if any(step["op"] == "prospect" for step in steps) and steps != [prospect_order(text)]:
        raise Refused("开矿道需要明确指定下挖和目标矿物，如「往地下挖，找铁」。")
    room_text = text.strip().rstrip("。！!~～")
    if steps and all(a["op"] == "bedspawn" for a in steps):
        room_text = _without_sleep(room_text)
    if any(
        step["op"] in {"enter", "exit", "bedspawn", "organize"}
        or (
            step["op"] in {"follow", "sleep", "activate"}
            and re.search(r"进屋|进房|出屋|出门|出房|出去|出来|床|重生点|复活点", text)
        )
        for step in steps
    ) and re.search(
        r"如果|假如|怎么(?:进|出|设|改|跑|整理)|如何|能不能做到|会不会|能否|是否|(?:能|会|可以).{0,24}吗[？?]?$"
        r"|(?:别|不要|不用|无需|不必|不需要|不许|先不|暂不|没叫你|没让你)(?:再|现在|马上|急着|去|跟着我|跟我|帮我|给我)*"
        r"(?:动|进|走进|走出|出|跑|快跑|整理|清理|收拾|跟|点床|点这张床|右键|设|改|重置|重设|重新|碰床|睡|找床|用床|用这张床)",
        room_text,
    ):
        raise Refused("听起来是在询问或取消操作，暂不执行。")
    installing = any(
        a["op"] == "door" or (a["op"] == "place" and a.get("item", "").endswith("_door")) for a in steps
    )
    if installing and re.search(
        r"如果|假如|能不能做到|会不会|怎么做|怎么装|如何安装"
        r"|(?:别|不要|不用|无需|不许|禁止|不需要|先不|暂不|没叫你|没让你)"
        r"(?:再|现在|马上|急着|帮我|给我|自己|去)*(?:装|安|放|做门|做[一扇个木铁]*门)",
        text,
    ):
        raise Refused("这听起来是在询问或取消安装，我先不改动现场。")
    if not discussion(text) and not _DISCUSS_WORK.search(text):
        return
    if any(
        step["op"] in {"dig", "door", "place", "build", "design"}
        or (step["op"] == "collect" and _DEMOLITION.search(text))
        for step in steps
    ):
        raise Refused("这句话像是在举例、询问或要求先别动，我先不改动现场。")


def home_order(text: str) -> tuple[str, int] | None:
    """Only an exact message from the bound player may manage protection at their own feet."""
    text = text.strip().rstrip("。！!~～").strip().lower()
    if text in {"取消这里的保护", "取消这里保护", "解除这里的保护", "取消家园保护", "unprotect"}:
        return "unprotect", 0
    if text in {
        "这里有保护吗",
        "这里有保护吗？",
        "这里有保护吗?",
        "查看这里的保护",
        "查看家园保护",
        "protection",
    }:
        return "protection", 0
    match = re.fullmatch(
        r"(?:请|帮我|请帮我)?(?:保护这里|保护我家|保护这栋房子|保护这间房子|保护我周围|把这里设为家园保护区|protect)"
        r"(?:[，,\s]*(?:周围|半径|方圆)?\s*(\d{1,4}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])\s*格?)?",
        text,
    )
    if not match:
        return None
    token = match[1] or "12"
    radius = int(token) if token.isdecimal() else amount(token)
    if not 1 <= radius <= 128:
        raise Refused("保护半径请用 1 到 128 格。")
    return "protect", radius


_LIGHTS = {"torch", "redstone_torch", "glowstone", "glowstone_dust"}
_LIGHT_NAME = r"(红石火把|火把|萤石粉|萤石)"


def light_order(text: str) -> dict | None:
    """One physical offhand item. No simulated placing or assumptions about brightness."""
    text = text.strip().rstrip("。！!~～").strip()
    text = re.sub(r"^(?:请你?|帮我|麻烦你|你)?(?:先)?", "", text)
    if m := re.fullmatch(
        rf"用?副手(?:拿着?|拿起|举着?|举起|装备|手持)(?:一[根个块支])?{_LIGHT_NAME}(?:照明|照路)?(?:吧)?",
        text,
    ):
        return {"op": "equip", "item": MATERIAL[m[1]], "hand": "offhand"}
    if m := re.fullmatch(rf"把{_LIGHT_NAME}(?:放到|放在|拿到|装备到)副手(?:上)?(?:吧)?", text):
        return {"op": "equip", "item": MATERIAL[m[1]], "hand": "offhand"}
    if m := re.fullmatch(rf"(?:收起副手的?{_LIGHT_NAME}|把副手的?{_LIGHT_NAME}收起(?:来)?)(?:吧)?", text):
        return {"op": "equip", "item": MATERIAL[m[1] or m[2]], "hand": "stow"}
    return None


def scope_sites(steps: list[dict], sites: list[list[int]] | None = None) -> None:
    """Only coordinates in the player's message may designate a manual site."""
    for step in steps:
        if step["op"] not in {"build", "design", "place", "door"} or "pos" not in step:
            continue
        if sites and step["pos"] in sites:
            continue
        if step["op"] == "door" or (step["op"] == "place" and step["item"].endswith("_door")):
            step.pop("pos")
        else:
            step["autoSite"] = True


def scope_edits(text: str, steps: list[dict]) -> None:
    """Derive work orders from the actual player's message, never from tool arguments."""
    check_work_request(text, steps)
    if any(step["op"] == "prospect" for step in steps):
        steps[0]["tunnel"] = True
        return
    sites = [list(map(int, xyz)) for xyz in re.findall(_COORD, text)]
    species = {TIMBER[k] for k in _TIMBER_WORD.findall(text)}
    scope_transfers(text, steps)
    if text != "resume":
        scope_sites(steps, sites)
    for step in steps:
        if step["op"] in ("build", "prepare", "supply") and len(species) == 1 and not _PASSIVE.search(text):
            step["wood"] = next(iter(species))
        if step["op"] in ("attack", "clear") and (mob := step.get("mob")):
            named = mob in text.lower().split() or any(
                name == mob
                for name in (MOBS[word] for word in sorted(MOBS, key=len, reverse=True) if word in text)
            )
            if mob == "piglin" and re.search(r"僵尸猪灵|猪灵蛮兵", text):
                named = False
            if (
                named
                and not _PASSIVE.search(text)
                and re.search(r"打|攻击|射|杀|消灭|清|attack|clear", text, re.I)
            ):
                step["engage"] = True
    parts = re.split(r"[。！!?？；;\n，,](?!\s*-?\d)|->|→|然后|接着|再(?=拆|挖|砍)", text)
    orders = []
    denied = False
    for part in parts:
        points = [list(map(int, xyz)) for xyz in re.findall(_COORD, part)]
        pointed = _POINTED.search(part)
        if not (
            _DEMOLITION.search(part)
            or ((points or pointed or _FRONT_DOOR.search(part)) and re.search(r"挖|砍|敲|打碎|卸", part))
        ):
            continue
        if (
            _PASSIVE.search(part)
            or re.search(r"(?:吗|么|嘛)\s*$", part)
            or (re.search(r"能不能做到|能不能办到|做得到吗|做不到吗|可不可以做到", text) and "门" in part)
        ):
            denied = True
            continue
        orders.append((part, points, pointed, demolition_material(part)))

    # A wrong model suggestion must not fall through to collecting another matching
    # block elsewhere when the only request was to remove one pointed block.
    if len(steps) == 1 and steps[0]["op"] == "collect" and _DEMOLITION.search(text):
        if denied or (
            any(pointed for _, _, pointed, _ in orders)
            and not any(
                pointed and item == steps[0]["item"] and steps[0].get("count", 1) == 1
                for _, _, pointed, item in orders
            )
        ):
            raise Refused("请明确告诉我需要拆掉哪一块，工具目标要与指令一致。")

    # A single order cannot silently expand into many independent digs. A
    # cuboid needs both corners, and a pointing request always uses a live ray.
    for step in steps:
        op = step["op"]
        if op not in ("collect", "dig"):
            continue
        for i, (part, points, pointed, item) in enumerate(orders):
            if item and step.get("item", item) != item:
                continue
            if not points and not pointed and _FRONT_DOOR.search(part):
                if op != "dig" or "end" in step or not step.get("item", "_door").endswith("_door"):
                    continue
                step["pos"] = "front_door"
                if not item and "木门" in part:
                    step["woodenOnly"] = True
            elif step.get("pos") == "front_door":
                continue
            elif pointed and not points:
                if op == "collect" and (not item or any(s["op"] == "dig" for s in steps)):
                    continue
                if "end" in step or step.get("count", 1) != 1:
                    continue
                step.update(op="dig", pos="target")
                if re.search(r"(?<!活板)门(?!框|板|洞|把手)", part):
                    step["doorOnly"] = True
                    if not item and "木门" in part:
                        step["woodenOnly"] = True
                step.pop("count", None)
            elif (
                not points
                and "end" not in step
                and (
                    re.search(
                        r"门口|门旁|门边|门框|门洞|门的?[左右两]边|你(?:的)?(?:正?前面|正?前方|面前)", part
                    )
                    or (item and step.get("count", 1) == 1)
                )
            ):
                if not item or step.get("count", 1) != 1:
                    raise Refused("请指向要拆的那一块，或明确指定材料和范围。")
                relation = (
                    "entrance"
                    if "门" in part
                    else "front"
                    if re.search(r"前面|前方|面前", part)
                    else "visible"
                )
                step.update(op="dig", pos="relative", relation=relation)
                step.pop("count", None)
            elif op == "collect":
                # Never let resource searches inherit a nearby demolition.
                # Only a named, counted removal can use the local batch tool.
                name = step["item"]
                if points or not re.search(r"拆|移除|敲掉|砸掉|打掉|remove|demolish", part, re.I):
                    continue
                if name == "logs" or not any(
                    word in part for word in [name, *(k for k, v in MATERIAL.items() if v == name)]
                ):
                    continue
                count = re.search(r"(\d{1,9}|[一二两三四五六七八九十])\s*(?:个|块|根|扇|面)", part)
                if step["count"] > (int(NUMBERS.get(count[1], count[1])) if count else 1):
                    raise Refused("请把要拆的数量或范围说清楚。")
            elif "end" in step:
                if len(points) != 2 or sorted(points) != sorted([step["pos"], step["end"]]):
                    continue
            elif points and step["pos"] not in points:
                continue
            elif not points and op == "dig" and not item:
                # A bare “这块” refers to the player's actual crosshair.
                if not re.search(r"这块|这一块|那块|那一块", part):
                    continue
                step["pos"] = "target"
            if item:
                step["item"] = item
            step["ordered"] = True
            orders.pop(i)
            break
        if (
            op == "dig"
            and not step.get("ordered")
            and (
                "end" in step
                or step["pos"] in ("target", "front_door")
                or denied
                or orders
                or any(s.get("ordered") for s in steps)
            )
        ):
            raise Refused("请明确告诉我需要拆掉哪一块或哪个范围，工具目标要与指令一致。")


def denied_login(text: str) -> bool:
    return discussion(text) or bool(
        re.search(
            r"(?:别|不要|不用|不必|无需|不许|禁止|别再|先不|不想|不需要|不能|不准|不要再|没让你|没叫你)"
            r"[，,、\s]*(?:你|再|先|去|现在|着急|急着|急于|帮我|自己|给我|随便|自动|马上|直接|忙着|想着)*"
            r"(?:上号|上线|登录游戏|登陆游戏|进入游戏|进游戏|切服|换服|切换服务器|"
            r"(?:去|进|加入|登录|切换到|切到)\s*[「“]?[\w-]{1,20}(?:服|世界|服务器|」|”))",
            text,
        )
    )


def login_order(text: str) -> str:
    """Return the instruction following a request to join the current world."""
    phrase = text.strip().rstrip("。！!~～").strip()
    if denied_login(phrase) or re.search(
        r"[？?]|怎么|为什么|能不能|可以吗|是不是|可以不|行吗|好吗|不要|别去|不许|假如|如果|要是|能否|吗$",
        phrase,
    ):
        return ""
    match = re.fullmatch(
        r"(?:[\w·]{1,12}[，,\s]+)?(?:请|麻烦)?(?:你|你先|先)?"
        r"(?:上号|上线|登录游戏|登陆游戏|进入游戏|进游戏)(?:以后|之后|后|吧)?[，,、\s]*"
        r"(?:然后|接着)?[，,、\s]*(.+)",
        phrase,
    )
    if not match or re.search(r"不要|别|先不|不用|不需要|拆|指令|命令", match[1]):
        return ""
    return match[1].strip()


def autonomy_order(text: str) -> tuple[str, str] | None:
    """Short, complete requests can switch mode without waiting for a model."""
    phrase = login_order(text) or text.strip().rstrip("。！!~～").strip()
    if phrase in {"关闭自主", "关闭自主生存", "停止自主生存", "先别自己玩", "auto_off"}:
        return "off", ""
    if phrase in {"智能同行", "开启智能同行", "切换到智能同行", "auto_assist"}:
        return "assist", ""
    if phrase in {"auto_survival", "auto_on"}:
        return "survival", ""
    match = re.fullmatch(
        r"(?:请|麻烦)?(?:你|你先|你就|先)?(?:开启|切换到|进入|去)?"
        r"(?:自主生存|自由生存|独立生存|自己(?:先|去|去好好)?(?:生存|玩)(?:一会儿?|会儿|一阵子)?)"
        r"(?:模式)?(?:吧|啦|去吧)?(?:[，,、\s]+(.+))?",
        phrase,
    )
    if match and not re.search(r"[？?]|怎么|为什么|能不能|可以吗|是不是|可以不|行吗|好吗", phrase):
        return "survival", (match[1] or "").strip()
    return None


def _server_phrase(text: str) -> str:
    if denied_login(text):
        return ""
    phrase = text.strip().rstrip("。！!~～").strip()
    if addressed := re.fullmatch(r"([\w·-]{1,12})[，,]\s*(.+)", phrase):
        if not re.search(
            r"如果|假设|假如|说|问|别|不|禁止|去|切换|上号|上线|登录|加入|换服|切服", addressed[1]
        ):
            phrase = addressed[2]
    return phrase


def named_destination(text: str) -> str:
    """Recognize an explicit destination, never invent one from ordinary chat."""
    phrase = _server_phrase(text)
    match = re.fullmatch(
        r"(?:请|麻烦)?(?:你|你先|先)?(?:帮我)?(?:去|进|登录|加入|切到|切换到|切服|换服|上)\s*"
        r"(?:[「“]([\w-]{1,20})[」”]|([\w-]{1,18}(?:服|世界|服务器)))"
        r"(?:上号|上线|玩|吧|去吧)?",
        phrase,
    )
    return (match[1] or match[2]) if match else ""


def play_order(text: str) -> tuple[str, str] | None:
    """Match a complete server + survival request without guessing a host."""
    phrase = _server_phrase(text)
    if login_order(phrase) or re.match(r"^(?:请|麻烦)?(?:你|你先|先)?(?:上号|上线|登录游戏)", phrase):
        return None
    match = re.fullmatch(
        r"(?:请|麻烦)?(?:你|你先|先)?(?:帮我)?(?:去|进|登录|加入|切到|切换到|上)\s*[「“]?([\w\-]{1,20}?)[」”]?"
        r"(?:[，,\s]+)?(?:然后)?((?:自己|自主|自由|独立).+)",
        phrase,
    )
    if match and (order := autonomy_order(match[2])) and order[0] == "survival":
        return match[1], order[1]
    return None


def amount(token: str | None) -> int:
    if not token:
        return 1
    if "十" in token and token != "十":
        tens, _, units = token.partition("十")
        return NUMBERS.get(tens, 1) * 10 + NUMBERS.get(units, 0)
    return integer(NUMBERS.get(token, token), 1, 999999999)


_AMOUNT = r"(\d{1,9}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])?"
_UNIT = r"(?:个|把|本|根|块|张|扇|支|份|颗|件|双|枚|锭|朵|片)?"

PROSPECT = {
    "铁": "raw_iron",
    "铜": "raw_copper",
    "金": "raw_gold",
    "煤": "coal",
    "煤炭": "coal",
    "钻石": "diamond",
    "红石": "redstone",
    "青金石": "lapis_lazuli",
}


def prospect_order(text: str) -> dict | None:
    """A mining tunnel changes the terrain. Bind the whole request, mineral and quantity."""
    text = text.strip().rstrip("。！!~～").strip()
    if _PASSIVE.search(text) or re.search(r"[吗么嘛？?]|不想|待办|之后再|等会", text):
        return None
    if m := re.fullmatch(r"prospect\s+([a-z_]+)(?:\s+(\d{1,9}))?", text):
        if m[1] in PROSPECT.values() and (not m[2] or int(m[2]) > 0):
            return {"op": "prospect", "item": m[1], "count": amount(m[2])}
        return None
    if m := re.fullmatch(
        r"(?:请你?|麻烦你?)?(?:你|帮我|给我)?(?:自己|去)?"
        r"(?:(?:往|向|朝)(?:地下|下方|下|地底)(?:斜着|斜|按阶梯)?挖(?:下去)?(?:一条)?(?:矿道|矿洞|阶梯)?"
        r"|(?:开|挖|打)(?:一?条|一?个|一座)?(?:下行|阶梯|斜向下的?)?(?:矿道|矿洞))"
        rf"[，,、\s]*(?:去|帮我|给我)?(?:找找|寻找|找|挖|采集|开采)?\s*{_AMOUNT}\s*{_UNIT}\s*"
        r"(?:粗)?(铁|金|铜|煤炭?|钻石|红石|青金石)(?:矿石?|矿脉)?(?:吧)?",
        text,
    ):
        if m[1] and m[1].isdecimal() and not int(m[1]):
            return None
        return {"op": "prospect", "item": PROSPECT[m[2]], "count": amount(m[1])}
    return None


def mining_order(text: str) -> dict | None:
    """Only a complete order addressed to this partner can bypass the planner."""
    text = text.strip().rstrip("。！!~～").strip()
    if order := prospect_order(text):
        return order
    if m := re.fullmatch(
        rf"(?:请你?|麻烦你?)?(?:帮我|给我)?(?:去|自己去)?(?:挖|采集|开采)\s*{_AMOUNT}\s*{_UNIT}\s*"
        r"(?:铁|金|铜|煤炭?|钻石|红石|青金石)(?:矿石?)?(?:吧)?",
        text,
    ):
        if m[1] and m[1].isdecimal() and not int(m[1]):
            return None
        if (mineral := local(text)) and mineral["op"] in ("obtain", "collect"):
            return mineral
    return None


def room_order(text: str) -> dict | None:
    """Exact indoor/outdoor, escort, pack and bed requests; never a partial order."""
    original = text
    text = _without_sleep(text)
    if _PASSIVE.search(text) or text.endswith(("？", "?", "吗", "么")):
        return None
    if text != original and (not re.search("床|重生|复活点|出生点", text) or "睡" in text):
        return None
    body = re.sub(r"^(?:请|麻烦)?(?:让)?(?:你)?(?:帮我|给我)?(?:先|赶紧)?", "", text)
    body = re.sub(r"(?:一下)?(?:吧|啦|哦)?$", "", body)
    if re.fullmatch(
        r"(?:把)?(?:你(?:自己)?的|自己的)?背包(?:里(?:的东西)?)?(?:清理|整理|收拾|合并)(?:好|下)?"
        r"|(?:清理|整理|收拾|合并)(?:一下|下|好)?(?:你(?:自己)?的|自己的)?背包(?:里(?:的东西)?)?",
        body,
    ):
        return {"op": "organize"}
    if re.fullmatch(
        r"(?:快点?|赶紧|用冲刺|用疾跑)?(?:跑|冲)(?:过来|回来|来我这(?:里|儿)?|到我(?:这边|身边))", body
    ):
        return {"op": "come", "player": "me"}
    if re.fullmatch(
        r"(?:快点?|赶紧|跑步|跑起来|跑着|加速|疾跑|冲刺)(?:跟上|跟紧|追上|跟着|跟)(?:我)?(?:跑|走)?", body
    ):
        return {"op": "follow", "player": "me"}
    out = (
        r"(?:自己|快点?|赶紧|先)?(?:开门|从门口|从屋里|从房间里|从房子里)?"
        r"(?:(?:走|跑|冲)?出(?:屋子?|房子|房间|门|去|来|室内)(?:去|来)?"
        r"|(?:走到|跑到|到|去)(?:屋外|室外|外面)(?:去|来)?|离开(?:屋子?|房间|房子))"
    )
    if re.fullmatch(r"(?:跟(?:随|着)?我|和我一起|一起)(?:一起)?[，, ]*" + out, body):
        return {"op": "follow", "player": "me"}
    if re.fullmatch(out, body):
        return {"op": "exit"}
    if re.fullmatch(
        r"(?:从|走|打开|通过)?(?:我(?:正|正在)?(?:指|看)(?:着|向)?的这?|这)(?:个|道|扇)?门(?:走|跑)?出(?:去|来|屋|门)",
        body,
    ):
        return {"op": "exit", "pos": "target"}
    room = r"(?:进|走进|走到|回到|回|进入|去|到)(?:去|来|到)?(?:我(?:的)?|这(?:间|座|个|栋))?(?:屋子?|房子|房间|家|室内|门)(?:中|里|里面|内)?(?:来|去)?"
    if re.fullmatch(r"(?:去)?(?:找(?:一张|张|个)?床|上床|床上)?睡觉", body):
        return {"op": "sleep"}
    body = re.sub(r"^来这里(?=右键|设置|重新设置)", "", body)
    if re.fullmatch(r"(?:跟(?:随|着)?我|和我一起|一起)(?:一起)?(?:走)?[，, ]*" + room, body):
        return {"op": "follow", "player": "me"}
    if re.fullmatch(r"(?:自己|快|先)?(?:去)?(?:开门|从门口)?(?:走)?" + room, body) and body not in (
        "回家",
        "回到家",
    ):
        return {"op": "enter"}
    if re.fullmatch(
        r"(?:从|走|打开|通过)?(?:我(?:正|正在)?(?:指|看)(?:着|向)?的(?:这)?|这)(?:个|道|扇)?门(?:进(?:来|去)|进屋|进入房间)",
        body,
    ):
        return {"op": "enter", "pos": "target"}
    body = re.sub(r"^(?:只要|只需|只)", "", body)
    body = re.sub(r"(?:就好|就行|即可)(?:了)?$", "", body)
    bed = r"(?:床|床铺|床上)"
    which = (
        r"(?:我(?:正|正在)?(?:指|看|瞄准|对准)(?:着|向)?的(?:这张)?|这(?:个|张)?|准[星心](?:指着|对着)?的)"
    )
    choose = r"(?:" + which + r"|附近的?|最近的?|屋里的?|房间里的?|一张|个|一(?:个|张)?|张)?"
    spawn = r"(?:重生点|重生位置|复活点|出生点)"
    verb = r"(?:重新|重|再|更新|重置|更改)?(?:设置|设|设定|绑定|记录|重置|更新|刷新|修改|更改|改|定)(?:好|一下)?(?:你(?:自己)?的|自己的)?"
    if (
        re.fullmatch(
            r"(?:去|自己去|先去)?(?:找(?:到)?|走到|到)?(?:用|使用|对着|右键(?:点击|一下)?|点一下|点击|点)?"
            + choose
            + bed
            + r"(?:上|那边|旁边)?(?:右键(?:一下)?|点一下|一下)?(?:给自己)?[，, ]*(?:来|去|把)?"
            + verb
            + r"(?:为|成)?"
            + spawn,
            body,
        )
        or re.fullmatch(
            r"(?:把|将)?(?:你(?:自己)?的|自己的)?" + spawn + verb + r"(?:到|为|在|成)" + choose + bed, body
        )
        or re.fullmatch(r"(?:把|将)" + choose + bed + verb + r"(?:为|成)" + spawn, body)
        or re.fullmatch(
            r"(?:去)?(?:" + verb + spawn + r"|(?:右键(?:点击|一下)?|点一下|点)" + choose + bed + ")", body
        )
    ):
        return {"op": "bedspawn", **({"pos": "target"} if re.search(which, body) else {})}
    return None


def local(text: str) -> dict | None:
    """Exact, anchored phrases only. Never execute a partial natural-language match."""
    text = text.strip().rstrip("。！!~～").strip()
    if not text:
        return None
    home = room_order(text) or prospect_order(text)
    if home:
        return home
    extra = bool(
        re.search(r"(?:再|重新|另外|额外)(?:帮我|给我|请你)?(?:做|制作|合成)|(?:做|制作|合成).*新", text)
    )
    text = re.sub(r"^(?:再|重新|另外|额外)(?=帮我|给我|请|你|去|做|制作|合成)", "", text)
    text = re.sub(r"^(帮我|请你|给我)(?:再|另外|额外)(?=做|制作|合成)", r"\1", text)
    if (
        re.search(r"搭|盖|建|造|建材|材料", text)
        and len(_TIMBER_WORD.findall(text)) == 1
        and not _PASSIVE.search(text)
    ):
        wood = _TIMBER_WORD.search(text)[0]
        bare = re.sub(r"(?:使用|用)?" + wood + r"的?", "", text, count=1)
        if (step := local(bare)) and step["op"] in ("supply", "build", "prepare"):
            return {**step, "wood": TIMBER[wood]}
    if m := re.fullmatch(
        r"(?:请|麻烦你)?(?:帮我|给我)?(?:去|自己)?(?:备齐|备好|凑齐|准备好?|补齐|收集)\s*"
        r"(?:(?:搭建|建|盖|造)(?:个|一座|一间)?)?([\w]{1,20}?)(?:用)?的?(?:全部)?(?:建材|材料)(?:吧)?",
        text,
    ):
        if m[1] in STRUCTURES or m[1] in BUILDS:
            return {"op": "supply", "name": STRUCTURES.get(m[1], m[1])}
    if m := re.fullmatch(
        r"(?:请|麻烦你)?(?:帮我|给我)?(?:去|自己)?(?:搭建|修建|建造|建|搭|盖|造)(?:一?[个座间栋道]?)?([\w]{1,20}?)(?:吧)?",
        text,
    ):
        if m[1] in STRUCTURES or m[1] in BUILDS:
            return {"op": "build", "name": STRUCTURES.get(m[1], m[1])}
    if m := re.fullmatch(
        rf"(?:请|请你|麻烦你)?(?:帮我|给我)?(?:去|自己去)?(?:沿着?矿脉|用连锁|连锁|连续)?"
        rf"(?:挖|采集|开采)\s*{_AMOUNT}\s*{_UNIT}\s*([\u4e00-\u9fff]+?)(?:吧)?",
        text,
    ):
        key = {"铁": "raw_iron", "铜": "raw_copper", "金": "raw_gold"}.get(m[2], MATERIAL.get(m[2], ""))
        if key.endswith("_ore"):
            return {"op": "collect", "item": key, "count": amount(m[1])}
        if key in {
            "raw_iron",
            "raw_gold",
            "raw_copper",
            "mythicbotany:raw_elementium",
            "botania:dragonstone",
            "sweet_berries",
            "coal",
            "diamond",
            "lapis_lazuli",
            "redstone",
            "emerald",
        }:
            return {"op": "obtain", "item": key, "count": amount(m[1]), "fresh": True}
    if m := re.fullmatch(r"obtain\s+([\w:./-]+)(?:\s+(\d{1,9}))?(\s+new)?", text, re.I):
        return {
            "op": "obtain",
            "item": target_item("obtain", m[1]),
            "count": amount(m[2]),
            **({"fresh": True} if m[3] else {}),
        }
    if m := re.fullmatch(
        rf"(?:麻烦|请)?(?:你|帮我|给我)?(?:自己|去|自己去)?(?:备齐|备好|准备好?|凑齐|攒够|弄到|弄|搞到|搞|收集到|收集够|集齐|做够|补齐|补到)"
        rf"\s*{_AMOUNT}\s*{_UNIT}\s*([\w]{{1,56}}?)(?:吧|就行)?",
        text,
    ):
        if m[2] in MATERIAL or ITEM.fullmatch(m[2]):
            return {"op": "obtain", "item": target_item("obtain", m[2]), "count": amount(m[1])}
    if m := re.fullmatch(r"seek\s+([\w:./-]+)", text, re.I):
        return {"op": "seek", "item": target_item("seek", m[1])}
    if m := re.fullmatch(
        r"(?:请|帮我|请帮我|麻烦你)?(?:去|自己去|去附近|在附近)?(?:找找|找一下|找一找|找|搜寻|寻找)"
        r"(?:附近的|一下|个|一张|一棵|一些|点|一扇)?([\w]+?)(?:吧|去)?",
        text,
    ):
        if m[1] in MATERIAL or m[1] in {"树", "树木", "床", "门", "水", "水源"}:
            return {"op": "seek", "item": target_item("seek", m[1])}
    if m := re.fullmatch(r"door(?:\s+([\w]+))?", text, re.I):
        return {"op": "door", **({"item": m[1]} if m[1] else {})}
    if m := re.fullmatch(r"dig\s+front_door(?:\s+([\w]+))?", text, re.I):
        return {"op": "dig", "pos": "front_door", **({"item": m[1]} if m[1] else {})}
    phrase = re.sub(r"[\s、，,]", "", text)
    where = r"(?:门口|门边|门旁边?|门洞旁|门框旁|你(?:的)?(?:正?前方|正?前面|面前))的?(?:这|那)?(?:一|1)?块?"
    if _POINT_ORDER.fullmatch(phrase):
        name = demolition_material(phrase)
        return {"op": "dig", "pos": "target", **({"item": name} if name else {})}
    what = _BLOCK_NAME
    if (
        re.fullmatch(
            rf"{_DOOR_PLACE}(?:(?:把|将)?{where}{what}(?:拆掉|拆了|拆除|敲掉|打掉)|"
            rf"(?:拆掉|拆除|敲掉|打掉){where}{what})(?:吧)?",
            phrase,
        )
        and (block := demolition_material(phrase))
        and not block.endswith("_door")
    ):
        return {"op": "collect", "item": block, "count": 1}
    front = r"(?:你(?:自己)?的?)?正?(?:面前|前面|前方|眼前|跟前|正对着)的?"
    pointed = r"我(?:现在|正在)?(?:指|看|瞄准|对准)(?:着|向)?的"
    obj = rf"(?:{front}|{pointed}){_DOOR_QTY}{_DOOR_NAME}"
    if re.fullmatch(
        rf"{_DOOR_PLACE}(?:(?:把|将)?{obj}(?:给我)?(?:拆|卸|敲|打)(?:掉|下|下来|了|除|走)?|"
        rf"(?:拆掉|拆除|卸下|打掉|拆){obj})(?:吧|一下|了)?",
        phrase,
    ):
        name = demolition_material(phrase)
        return {
            "op": "dig",
            "pos": "target" if _POINTED.search(phrase) else "front_door",
            **({"item": name} if name else {}),
        }
    if re.fullmatch(
        rf"{_DOOR_PLACE}(?:(?:做|制作|合成|造){_DOOR_QTY}{_DOOR_NAME}(?:然后|顺便|并且|并|再|给我|帮我|把它)*"
        rf"(?:安|装|安装)(?:好|上|上去|起来|到门洞里|(?:在|到)(?:门口|门洞里?))|(?:安|装|安装)(?:好|上)?{_DOOR_QTY}{_DOOR_NAME}|"
        rf"(?:把|将){_DOOR_QTY}{_DOOR_NAME}(?:安装|安|装)(?:上|好|上去))(?:吧|啦|了)?",
        phrase,
    ):
        name = demolition_material(phrase) or ("wooden_door" if "木门" in phrase else "")
        return {"op": "door", **({"item": name} if name else {})}
    # Questions must never turn into a craft or construction order. Match the entire
    # sentence, preserving the distinction between asking about a recipe and using it.
    question = text.rstrip("？?").strip()
    # A standalone invitation such as “跟着我？” is still a follow request.
    # Keep status questions and all other actions on the usual path.
    if "我" in question and ALIASES.get(question) == "follow":
        return {"op": "follow"}
    if re.fullmatch(
        r"(?:那|现在|那现在)?(?:还)?(?:(?:缺|差)(?:啥|什么|哪些|多少)(?:材料|东西)?|(?:材料|木头|原木|木板)?够(?:不够|了?吗))",
        question,
    ):
        return {"op": "needs", "recent": True}
    if m := re.fullmatch(
        rf"(?:帮我看看|我想|咱们|我们)?(?:做|制作|合成|搭|建|盖|造)?\s*"
        rf"(\d{{1,9}}|[一二两三四五六七八九十])?\s*(?:个|把|根|块|本|张|座|间)?\s*"
        rf"([\w]{{1,56}}?)[,，\s]*(?:{MISSING})",
        question,
    ):
        qty, item = m.groups()
        count = integer(NUMBERS.get(qty, qty or 1), 1, 999999999)
        if item in STRUCTURES or item in BUILDS:
            if count == 1:
                return {"op": "supplies", "item": STRUCTURES.get(item, item)}
            return None
        if item in MATERIAL or ITEM.fullmatch(item):
            return {"op": "needs", "item": target_item("needs", item), "count": count}
    if m := re.fullmatch(
        rf"(?:请|请你|麻烦你)?(?:帮我|给我)?(?:做|制作)\s*{_AMOUNT}\s*{_UNIT}\s*(?:新的?)?([\w]{{1,56}}?)(?:吧)?",
        text,
    ):
        qty, item = m.groups()
        if item in MATERIAL or ITEM.fullmatch(item):
            return {
                "op": "make",
                "item": target_item("make", item),
                "count": amount(qty),
                **({"fresh": True} if extra else {}),
            }
    if m := re.fullmatch(
        r"(?:请|帮我|去)?(?:打猎|狩猎|猎杀|猎|打|杀)\s*(\d+|[一二两三四五六七八九十])?\s*(?:只|头)?\s*([\u4e00-\u9fff]+)",
        text,
    ):
        qty, mob = m.groups()
        if mob in PREY:
            return {"op": "hunt", "mob": PREY[mob], "count": NUMBERS.get(qty, qty or 1)}
        if mob in MOBS:
            return {"op": "clear" if qty else "attack", "mob": MOBS[mob], "count": NUMBERS.get(qty, qty or 1)}
    if question in {"mods", "模组列表", "有哪些模组", "查看模组", "装了哪些模组", "服务器有哪些模组"}:
        return {"op": "mods"}
    if question in {"backpacks", "查看精妙背包", "看看精妙背包", "精妙背包里有什么", "你的精妙背包里有什么"}:
        return {"op": "backpacks"}
    if m := re.fullmatch(r"backpacks\s+([1-9]\d{0,2})(?:\s+([1-9]\d{0,2}))?", question):
        return {"op": "backpacks", "index": int(m[1]), "page": int(m[2] or 1)}
    if m := re.fullmatch(rf"(?:查看|看看)?第{_AMOUNT}个精妙背包(?:里有什么)?", question):
        if m[1] and 1 <= amount(m[1]) <= 999:
            return {"op": "backpacks", "index": amount(m[1]), "page": 1}
    if m := re.fullmatch(r"(?:search\s+|搜索物品\s*|查物品\s*)([\w:./-]{1,145})", text):
        query = m[1].lower()
        if ".." in query:
            raise Refused("请提供物品名或 ID 片段。")
        return {"op": "search", "item": query}
    if m := re.fullmatch(
        r"(?:怎么(?:做|制作|合成)([\w:./-]+)|([\w:./-]+?)(?:的配方|怎么(?:做|制作|合成)))", question
    ):
        key = m[1] or m[2]
        if key in MATERIAL or ITEM.fullmatch(key):
            return {"op": "recipe", "item": material(key)}
    if text in {"focus", "我指的是哪块", "看看我指的方块"}:
        return {"op": "focus"}
    if re.fullmatch(
        r"dig target|(?:请|帮我|请帮我)?(?:把我指(?:着)?的(?:这|那)?(?:一)?块(?:方块)?拆掉|拆(?:掉|除)?我指(?:着)?的(?:这|那)?(?:一)?块(?:方块)?)",
        text,
        re.I,
    ):
        return {"op": "dig", "pos": "target"}
    if m := re.fullmatch(
        rf"(?:请|帮我|请帮我)?(?:把\s*)?(?:挖掉|拆掉|拆除|打掉|挖|拆|dig)\s*(?:坐标\s*)?{_COORD}"
        rf"(?:\s*(?:到|至|~|～)\s*{_COORD})?(?:\s*的?(?:方块|这块)?([\w]+)?)?",
        text,
        re.I,
    ):
        first, last, name = list(m.groups()[:3]), list(m.groups()[3:6]), m[7]
        if not name or name in MATERIAL or ITEM.fullmatch(name):
            return {
                "op": "dig",
                "pos": first,
                **({"end": last} if m[4] else {}),
                **({"item": material(name)} if name else {}),
            }
    text = ALIASES.get(text, text)
    if "副手" in text and (light := light_order(text)):
        return light
    if m := re.fullmatch(r"(跟随|跟着|保护|护卫|看向|去找)\s*([A-Za-z0-9_]{1,16})", text):
        op = {
            "跟随": "follow",
            "跟着": "follow",
            "保护": "guard",
            "护卫": "guard",
            "看向": "look",
            "去找": "come",
        }[m[1]]
        return {"op": op, "player": m[2]}
    if m := re.fullmatch(r"(查配方|寻找|查找|装备|回到)\s*([\w-]{1,32})", text):
        op = {"查配方": "recipe", "寻找": "find", "查找": "find", "装备": "equip", "回到": "return"}[m[1]]
        if op == "return":
            return {"op": op, "name": m[2]}
        if m[2] in MATERIAL or ITEM.fullmatch(m[2]):
            return {"op": op, "item": material(m[2])}
    if match := re.fullmatch(
        rf"(?:请|帮我)?(?:把)?(?:这|那)?(?:一)?(?:把|件)?({_FILTER})([\w]+?)(?:拿|交|送|递)?给我(?:吧)?", text
    ):
        if match[2] in MATERIAL:
            return {
                "op": "give",
                "count": 1,
                "item": target_item("give", match[2]),
                "select": selection(text),
            }
    if match := re.fullmatch(
        rf"(?:请|帮我)?(给我|存入|取出|拿出)(?:这|那)?{_AMOUNT}{_UNIT}({_FILTER})([\w]+?)(?:吧)?", text
    ):
        if match[4] in MATERIAL:
            op = {"给我": "give", "存入": "store"}.get(match[1], "take")
            return {
                "op": op,
                "count": amount(match[2]),
                "item": target_item(op, match[4]),
                "select": selection(text),
            }
    match = re.fullmatch(
        r"(?:帮我)?(挖|采集|砍|合成|给我|存入|取出|烧炼)\s*(\d{1,9}|[一二两三四五六七八九十])?\s*(?:个|块|根|份|颗|把|扇|朵|片)?\s*([a-zA-Z_]+|[\u4e00-\u9fff]{1,8})",
        text,
    )
    if match:
        act, qty, item = match.groups()
        if item not in MATERIAL and not ITEM.fullmatch(item):
            return None
        op = {"合成": "craft", "给我": "give", "存入": "store", "取出": "take", "烧炼": "smelt"}.get(
            act, "collect"
        )
        return {
            "op": op,
            "count": NUMBERS.get(qty, qty or 1),
            "item": target_item(op, item),
            **({"fresh": True} if extra and op == "craft" else {}),
        }
    text = re.sub(r"^(?:去|前往|走到|到)\s*(?=-?\d)", "go ", text)
    op, *args = text.split()
    op = op.lower()
    if op == "hunt" and len(args) in (1, 2):
        return {"op": op, "mob": args[0], "count": args[1] if len(args) == 2 else 1}
    if op == "attack" and len(args) == 1:
        return {"op": op, "mob": args[0]}
    if op == "wait" and len(args) == 1:
        return {"op": op, "seconds": args[0]}
    if op == "clear" and len(args) <= 2:
        return {"op": op, "count": args[0] if args else 3, **({"mob": args[1]} if len(args) > 1 else {})}
    if op == "needs" and len(args) in (1, 2):
        return {
            "op": op,
            "item": target_item(op, args[0]),
            "count": integer(args[1] if len(args) > 1 else 1, 1, 999999999),
        }
    if op == "dig" and (len(args) == 4 or (len(args) == 2 and args[0] == "target")):
        return {"op": op, "pos": args[:3] if len(args) == 4 else "target", "item": material(args[-1])}
    if op == "dig" and len(args) in (6, 7):
        return {
            "op": "dig",
            "pos": args[:3],
            "end": args[3:6],
            **({"item": args[6]} if len(args) == 7 else {}),
        }
    if op == "block" and len(args) == 3:
        return {"op": op, "pos": args}
    if (
        op
        in SIMPLE
        | {"status", "inventory", "nearby", "players", "marks", "scan", "equipment", "threats", "recall"}
        and not args
    ):
        return {"op": op}
    if op == "site" and len(args) in (1, 4):
        return {"op": op, "name": args[0], "pos": args[1:] or None}
    if op in {"recipe", "find", "preview", "supplies", "recall", "revisit"} and len(args) == 1:
        return {"op": op, "item": material(args[0])}
    if op in PLAYER - {"give"} and len(args) <= 1:
        return {"op": op, "player": args[0] if args else "me"}
    if op in {"activate", "bedspawn", "enter", "exit"} and args == ["target"]:
        return {"op": op, "pos": "target"}
    if op in ("enter", "exit") and len(args) == 1 and NAME.fullmatch(args[0]):
        return {"op": op, "player": args[0]}
    if op in {"go", "face", "dig", "activate", "bedspawn", "enter", "exit"} and len(args) == 3:
        return {"op": op, "pos": args}
    if op == "place" and len(args) == 4:
        return {"op": op, "item": args[0], "pos": args[1:]}
    if op == "make" and len(args) == 3 and args[2] == "bench":
        return {"op": op, "item": args[0], "count": args[1], "bench": True}
    if op in COUNT and 1 <= len(args) <= (3 if op == "give" else 2):
        return {
            "op": op,
            "item": args[0],
            "count": args[1] if len(args) > 1 else 1,
            "player": args[2] if len(args) > 2 else "me",
        }
    if op in {"equip", "use"} and len(args) == 1:
        return {"op": op, "item": args[0]}
    if op == "equip" and len(args) == 2 and args[1] in ("offhand", "stow"):
        return {"op": op, "item": args[0], "hand": args[1]}
    if op in ("prepare", "supply") and len(args) in (1, 2):
        return {"op": op, "name": args[0], **({"wood": args[1]} if len(args) == 2 else {})}
    if op == "build" and len(args) in (2, 5) and args[1] in TIMBER.values():
        return {"op": op, "name": args[0], "wood": args[1], "pos": args[2:] or None}
    if op == "build" and len(args) in (0, 1, 4):
        return {"op": op, "name": args[0] if args else "cabin", "pos": args[1:] or None}
    if op == "return" and len(args) <= 1:
        return {"op": op, "name": args[0] if args else "家"}
    if op in {"cmd", "command"}:
        return {"op": "command", "text": " ".join(args)}
    return None


def local_plan(text: str) -> list[dict] | None:
    """Accept only complete sequences of literal actions. Never run a partial match."""
    body = text.strip()
    if m := re.fullmatch(
        r"(?:请|请你|麻烦你)?(?:帮我|给我)?(?:先)?(?:自己|去)?(?:备料|备齐材料|收集材料|找材料|准备材料)(?:好)?[，, ]*(?:然后|以后|好后|并|再|并且|后)?(.+)",
        body,
    ):
        step = local(m[1].removeprefix("再").strip())
        if step and step["op"] == "build" and not step.get("pos"):
            return [{**step, "op": "supply"}, step]
    if m := re.fullmatch(
        r"(.+?)(?:，|,)?(?:做好后?|然后再?|再|做完后)?(?:把它|把这个)?(?:拿给我|送给我|交给我|给我)(?:吧)?[。！!]*",
        body,
    ):
        step = local(m[1].removeprefix("先").strip())
        if step and step["op"] in ("make", "obtain", "craft") and step["item"] not in ("logs", "planks"):
            return [
                {**step, "op": "obtain", **({"fresh": True} if step["op"] in ("make", "craft") else {})},
                {"op": "give", "item": step["item"], "count": step["count"], "player": "me"},
            ]
    if "门" in body and (combined := local(body)) and combined["op"] == "door":
        return None
    body = re.sub(
        r"(进(?:入)?(?:屋子?|房子|房间|家|室内|门)(?:里面|里|内)?(?:去|来)?)(?:之后|以后|后)?[，, ]*(?:再)?"
        r"(?=(?:去|先去)?(?:右键|点床|找(?:一张|张|个)?床|设重生|重新设|重设|睡觉))",
        r"\1然后",
        body,
    )
    body = re.sub(
        r"(出(?:屋子?|房子|房间|门|去|来))(?:之后|以后|后)[，, ]*(?:再)?(?=.)",
        r"\1然后",
        body,
    )
    parts = re.split(r"->|→|然后再?|接着|最后|再", body)
    if len(parts) < 2:
        return None
    parts[0] = parts[0].removeprefix("先").strip()
    steps = []
    for index, part in enumerate(parts):
        phrase = part.strip(" ，,、")
        step = local(phrase)
        if index < len(parts) - 1 and step and step["op"] == "follow" and room_order(phrase):
            # Wait for both players to cross the threshold before a subsequent errand.
            if re.search(r"出|外面|室外", phrase):
                step = {"op": "exit", "player": step["player"]}
            elif re.search(r"屋|门|房|家|室内", phrase):
                step = {"op": "enter", "player": step["player"]}
        if not step:
            return None
        if step["op"] in QUERIES | {"command", "stop", "stay"}:
            raise Refused("查询、游戏指令或停止需要单独发送，未执行这组动作。")
        steps.append(step)
    return steps


def room_plan(text: str) -> list[dict] | None:
    """Only consume complete room requests, keeping general conversation with the persona."""
    if not re.search(
        r"屋|房间|房子|进门|室内|室外|床|重生|复活点|出生点|出门|出去|出来|外面|背包|跑|跟上", text
    ):
        return None
    phrase = text.strip().rstrip("。！!~～")
    if step := room_order(phrase):
        return [step]
    if _PASSIVE.search(phrase):
        return None
    try:
        steps = local_plan(phrase)
    except Refused:
        return None
    if (
        steps
        and any(a["op"] in {"enter", "exit", "bedspawn", "organize"} for a in steps)
        and all(
            a["op"] in {"enter", "exit", "bedspawn", "sleep", "follow", "come", "organize"} for a in steps
        )
    ):
        return steps
    return None


def product_order(text: str, proposed: list[dict]) -> list[dict]:
    """Keep the player's explicit target and sequence if the planner shortens a request."""
    if proposed and all(
        isinstance(a, dict) and a.get("op") in {"obtain", "seek", "collect", "prospect"} for a in proposed
    ):
        if order := mining_order(text):
            return [order]
    if (
        proposed
        and re.search(r"屋|房间|房子|门|床|重生|复活点|出生点|出去|出来|外面|室外|背包|跑|跟上", text)
        and not _PASSIVE.search(text)
        and all(
            isinstance(a, dict)
            and a.get("op")
            in {
                "enter",
                "exit",
                "follow",
                "come",
                "bedspawn",
                "sleep",
                "activate",
                "seek",
                "go",
                "organize",
                "store",
            }
            for a in proposed
        )
    ):
        source = login_order(text) or text
        phrase = re.sub(r"^(?!.*(?:取消|先不|别|不要|不必))[\w·]{1,16}[，,]\s*", "", source, count=1)
        for original in dict.fromkeys((source, phrase)):
            if order := room_plan(original):
                return order
    if (
        not proposed
        or not re.search(r"做|制作|合成", text)
        or _PASSIVE.search(text)
        or re.search(r"[？?]|先不|等会|之后再|忙完|待办|如果|假设|假如|不是|不用|别", text)
        or any(
            not isinstance(a, dict) or a.get("op") not in {"obtain", "make", "craft", "give", "come"}
            for a in proposed
        )
    ):
        return proposed
    text = login_order(text) or text
    order = local_plan(text) or [local(text)]
    if not order[0]:
        phrase = re.sub(r"^[\w·]{1,12}[，,]\s*(?=帮我|给我|请|再|另外|额外|先做|做|制作|合成)", "", text)
        if phrase == text:
            return proposed
        order = local_plan(phrase) or [local(phrase)]
    if not order[0] or len(order) > 2:
        return proposed
    first = order[0]
    if first["op"] not in ("make", "craft", "obtain"):
        return proposed
    if len(order) == 1 and not first.get("fresh"):
        return proposed
    if len(order) == 2 and (
        order[1]["op"] != "give"
        or order[1].get("player", "me") != "me"
        or order[1].get("select")
        or order[1]["item"] != first["item"]
    ):
        return proposed
    if not any(a.get("op") != "come" for a in proposed):
        return proposed
    if first["op"] == "obtain" and not first.get("fresh"):
        return proposed
    # Use the explicit item, quantity and recipient together. The caller checks
    # all newly required tool domains and the current binding before committing.
    return [{"op": "obtain", "item": first["item"], "count": first["count"], "fresh": True}, *order[1:]]


def _unique_fields(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Refused("模型计划有重复字段，无法确定动作或参数，未执行。")
    return result


def decode(text: str) -> dict:
    text = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", str(text).strip(), flags=re.IGNORECASE).strip()
    try:
        data = json.loads(text, object_pairs_hook=_unique_fields)
    except Refused:
        raise
    except json.JSONDecodeError as exc:
        issue = (
            "内容可能被截断" if exc.pos >= len(text) - 1 or exc.msg.startswith("Unterminated") else "格式错误"
        )
        raise Refused(f"模型计划 JSON 第 {exc.lineno} 行第 {exc.colno} 列{issue}，未执行。") from exc
    except (ValueError, RecursionError) as exc:
        raise Refused("模型没有返回完整的 JSON 计划，未执行。") from exc
    if not isinstance(data, dict):
        raise Refused("模型计划需要一个 JSON 对象，未执行。")
    if not isinstance(data.get("say", ""), str):
        raise Refused("模型计划的 say 必须是文本，未执行。")
    if not isinstance(data.get("actions", []), list):
        raise Refused("模型计划的 actions 必须是数组，未执行。")
    return data
