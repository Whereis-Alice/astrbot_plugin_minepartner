"""One sanitized event stream for the AstrBot plugin logger and the in-memory panel."""

from __future__ import annotations

import contextvars
import functools
import logging
import re
import secrets
import time
from collections import deque
from contextlib import contextmanager

from .settings import ITEM, NAME, clean
from .usage import label

TRACE = contextvars.ContextVar("minepartner_trace", default="")
GOAL = contextvars.ContextVar("minepartner_goal", default=0)
PURPOSE = {
    "game": "游戏对话",
    "chat": "闲聊",
    "visitor": "访客对话",
    "scene": "主动发言",
    "plan": "行动规划",
    "autonomy": "自主决策",
    "goal": "待办拆解",
    "detour": "待办纠错",
    "replan": "重新规划",
    "lines": "即时台词",
    "build": "建造规划",
    "command": "管理员指令",
}
CATEGORY = {
    "progress": "进度",
    "receipt": "回执",
    "task": "行动",
    "control": "行动",
    "success": "结果",
    "connection": "连接",
    "config": "设置",
    "game": "游戏",
    "chat": "对话",
    "model": "模型",
    "tool": "工具",
    "warning": "警告",
    "error": "错误",
}
SECRET = re.compile(
    r"(?:\babk_[a-zA-Z\d_-]{10,}|\bsk-[a-zA-Z\d_-]{10,}|\bgh[pousr]_[\w-]{10,}|-----BEGIN .*KEY|(?:密码|口令|验证码|password|access[_ -]?token)\s*[:：= ]\s*\S+)",
    re.IGNORECASE,
)
LABELS = {
    "follow": "跟随",
    "nearby": "在身边",
    "guard": "护卫",
    "collect": "采集",
    "prospect": "开矿道找矿",
    "obtain": "备齐",
    "gear": "穿戴护具",
    "equip": "装备",
    "tend": "收割补种",
    "pickup": "拾取",
    "dance": "跳舞",
    "dismount": "离开载具",
    "activate": "使用开关",
    "wake": "起床",
    "use": "使用物品",
    "interact": "交互",
    "store": "存入",
    "take": "取出",
    "smelt": "烧炼",
    "command": "发送指令",
    "craft": "合成",
    "make": "连锁合成",
    "prepare": "背包备料",
    "supply": "备齐蓝图材料",
    "go": "前往坐标",
    "seek": "寻找目标",
    "door": "准备并安装门",
    "come": "靠近",
    "build": "建造",
    "design": "蓝图施工",
    "attack": "对付敌怪",
    "hunt": "狩猎",
    "clear": "清理附近敌怪",
    "retreat": "撤至安全处",
    "revisit": "回到记忆地点",
    "wait": "等待",
    "jump": "跳跃",
    "face": "注视",
    "contents": "查看箱子",
    "disengage": "脱战",
    "give": "交付",
    "eat": "进食",
    "wave": "挥手",
    "look": "看向",
    "ride": "乘坐",
    "fish": "钓鱼",
    "sleep": "入睡",
    "bedspawn": "用床设置重生点",
    "enter": "进屋",
    "exit": "出屋",
    "organize": "整理背包",
    "dig": "采掘",
    "place": "放置",
    "stay": "待命",
    "stop": "急停",
}


def trace_id() -> str:
    return TRACE.get() or "T" + secrets.token_hex(6)


@contextmanager
def tracing(request_id: str = "", *, goal: int | None = None):
    token = TRACE.set(request_id or trace_id())
    tag = GOAL.set(GOAL.get() if goal is None else goal)
    try:
        yield
    finally:
        TRACE.reset(token)
        GOAL.reset(tag)


def traced(fn):
    @functools.wraps(fn)
    async def run(*args, **kwargs):
        with tracing():
            return await fn(*args, **kwargs)

    return run


def player_name(value) -> str:
    return value if isinstance(value, str) and NAME.fullmatch(value) else "玩家"


def describe(actions: list[dict]) -> str:
    """Validated fields only. Never include coordinates, UUIDs, custom text or commands."""
    labels = []
    for step in actions[:8]:
        op = step["op"]
        parts = [LABELS.get(op, "动作")]
        if op == "equip" and step.get("hand") in ("offhand", "stow"):
            parts = ["副手照明" if step["hand"] == "offhand" else "收起副手照明"]
        if step.get("player"):
            parts.append(player_name(step["player"]))
        target = step.get("item") or step.get("mob") or step.get("name")
        if isinstance(target, str) and ITEM.fullmatch(target):
            parts.append(target)
        if type(step.get("count")) is int:
            parts.append("×" + str(step["count"]))
        labels.append(" ".join(parts))
    if len(actions) > 8:
        labels.append(f"共 {len(actions)} 步")
    return " → ".join(labels)


# The engine may include arbitrary server kick reasons, external library messages or chest
# contents. Render recognized outcomes, not the original text returned on the wire.
_REASONS = (
    "已阻止额外连锁采掘",
    "没有可用于单块采掘的工具或空手位置",
    "需要更高等级或专用采掘工具",
    "已关闭容器与物品交互",
    "需要植物魔法专用设施，请查配方后由玩家投料",
    "没有对应的熔炉配方",
    "熔炉配方耗时无效",
    "熔炉已变化",
    "熔炉未打开",
    "熔炉燃料已变化，保留现场",
    "背包燃料已变化，保留现场",
    "熔炉原料已变化，保留现场",
    "未确认燃料放置",
    "未确认材料放置",
    "熔炉交互已中断",
    "缺少原料或背包空格",
    "附近没有熔炉",
    "附近没有工作台",
    "放置未成功，请检查支撑和领地权限",
    "无法采掘或进度超时",
    "未确认进食",
    "背包缺少直接合成材料",
    "坐标超出范围",
    "没有对应的地点记忆",
    "服务器地址、端口或角色名不匹配",
    "采集原矿方块需要精准采集工具",
    "未确认采掘结果，请检查领地权限",
    "服务器拒绝连接，请检查白名单、封禁和人数",
    "同名角色已在线，请先让试用伙伴离开",
    "伙伴需要生存模式",
    "伙伴需要普通玩家身份",
    "当前 Forge 伙伴不支持按批次或附魔交付",
    "服务器未注册这种物品",
    "附近未见白雏菊，请先放置白雏菊",
    "白雏菊旁没有可用的自然空位",
    "白雏菊转化超时，保留现场",
    "已放入白雏菊原料，等待实际转化",
    "白雏菊已变化，保留现场",
    "转化位置已变化",
    "未确认转化产物入包",
    "背包缺少白雏菊转化原料",
    "白雏菊转化需要建造和采掘权限",
    "无效的物品标识",
    "没有找到安全可达路线",
    "服务端操作失败，请检查模组版本",
    "当前 Forge 伙伴不支持该查询",
    "目标超出交互距离或领地拒绝操作",
    "没有唯一目标，请用准星指向方块",
    "开矿道只适用于主世界矿物",
    "开矿道需要玩家明确指定矿物",
    "矿道采掘需要背包空间，请先整理或存放物品",
    "矿石已变化或受到保护",
    "没有找到远离建筑的安全矿道入口",
    "矿道工作面已变化，停止下挖",
    "矿道前方没有可安全返回的工作面，停止下挖",
    "矿道工作面被遮挡，停止下挖",
    "矿道遇到其他矿物，保留矿脉并停止下挖",
    "采摘浆果需要采集和交互权限",
    "附近没有可采摘的成熟野生甜浆果",
    "采摘浆果需要背包空间",
    "未确认浆果采摘",
    "未找到可执行的普通合成配方",
    "熔炉已有物品，保留现场",
    "熔炉等待超时，保留现场",
    "未确认熔炉产物入包",
    "缺少燃料",
    "配方存在循环或缺少前置材料",
    "目标未接受交互",
    "目标方块已变化",
    "缺少可达支撑面",
    "缺少合适的采掘工具",
    "附近没有看到指定方块",
    "附近没有安全施工空地",
    "建筑保护已阻止采掘",
    "建筑保护已阻止施工",
    "已开始跟随",
    "已开始护卫",
    "已核对护具和盾牌",
    "已右键交互，未操作界面",
    "不会挖脚下的支撑块",
    "未确认采集产物入包，请检查工具与掉落物",
    "已达到本次方块预算",
    "请留一个空背包格",
    "没有可见的目标敌怪",
    "配方结果与预期不符",
    "目标被遮挡",
    "已完成熔炼并取出产物",
    "目标玩家不在当前维度",
    "背包里没有对应物品",
    "副手已有其他物品，未替换",
    "副手没有指定的照明物品",
    "正前方没有唯一可见的完整门，请用准星指向要拆的门",
    "正前方的门与指定材质不符",
    "请指定副手照明物品与操作",
    "请重新指向方块",
    "没有可用的安全路线",
    "寻路超时",
    "未找到安全退路",
    "门未打开，可能受到保护，正在绕行",
    "正前方没看见完整的门",
    "目标材料或方位不明确",
    "指定位置没有看到对应方块，可以指着它再叫我拆",
    "有多块符合描述，请指着要拆的那一块",
    "走不到门洞正面，门留在背包里了",
    "无法核对本次制作记录",
    "无法核对新制物品，请检查背包后重新指定",
    "新制物品已变化，不会改用旧装备，请核对背包",
    "背包中缺少指定物品",
    "交付槽位已变化，请先核对背包",
    "手中物品正在等待交付",
    "指定物品正在等待交付",
    "部分指定物品正在等待交付，其他库存不足",
    "容器或背包已变化，请重新核对",
    "原来的门口或目标已变化",
    "接收人身份已变化",
    "已检查，背包里没有更合适的护具或盾牌",
    "多方向遭遇敌怪，先撤出包围",
    "原来的门已变化",
    "原来的门洞已变化或有人挡住",
    "附近没找到两格高且两侧能通行的空门洞",
    "附近没找到自建且两侧能通行的空门洞",
    "门上方已被占用或受保护",
    "门洞两侧没有能站稳的位置",
    "服务端没有确认门的上下两半",
    "门还没完全拆下",
    "在附近找了一圈，暂时没有找到可以靠近的",
    "附近没找到工作台",
    "附近找不到箱子或木桶",
    "附近找不到熔炉",
    "只有精准采集工具",
    "无法抵达，可能有保护区、障碍或未加载的区块",
    "附近有流体或风险方块",
    "目标上方有玩家或生物，暂不采掘",
    "上方有落沙或受保护的方块",
    "目标不可采掘或已受保护",
    "看起来像建筑或设施，请指定要拆除的目标",
    "已跳过疑似建筑或设施",
    "区域拆除需要玩家明确指定范围",
    "范围内没有匹配的方块",
    "拆除范围超过单次方块预算",
    "看不清你的朝向，请靠近或给出坐标",
    "没看到你指的方块，请靠近或给出坐标",
    "未找到能避开建筑和通道的空地",
    "放置位置有玩家或生物",
    "不能挖脚下支撑",
    "目标被占用或区块未加载",
    "目标方块已变化",
    "未确认采掘结果，已停手。请检查领地权限或目标位置",
    "缺少合适的采掘工具",
    "烧炼需要容器交互权限",
    "熔炉内容已变化",
    "原定熔炉已变化",
    "烧炼未见进展，物品留在熔炉里",
    "未确认烧炼产物入包",
    "熔炉窗口已关闭",
    "缺少可用燃料或原料",
    "附近没有可安全放置设施的空地",
    "已采掘但没有捡到",
    "背包没有增加",
    "背包空间不足",
    "材料发生变化，暂时无法合成",
    "没有找到新的备料方案",
    "没有可用的普通合成配方",
    "无法触及目标",
    "靠近后看不到匹配树冠，已停手",
    "当前版本没有该方块",
    "未消耗材料。附近没有可安全放置工作台的空地",
    "需要可见的工作台",
    "服务端尚未确认工作台",
    "原定工作台位置已被占用，工作台留在背包",
    "未消耗材料。连工作台一起制作还缺",
    "未消耗材料。仍需补齐",
    "复查发现方块缺失，请在原地续建",
    "工地尚未加载，请先走近",
    "工地周围出现建筑或地基变化，已暂停施工",
    "施工记录读取失败，已保留原文件，本次仅使用现场观察",
    "施工记录保存失败，本次仍使用现场观察",
    "缺少相邻的支撑方块",
    "放置前目标已变化",
    "服务端没有确认放置",
    "缺少材料",
    "蓝图中有无效或受限材料",
    "缺少煤炭或原料",
    "炉子已被占用",
    "附近没有床",
    "现在不能睡觉",
    "当前维度不能睡床",
    "只在主世界使用床",
    "床已经被占用",
    "目标不是完整的床",
    "未收到重生点确认，可能已设置或被服务器拒绝",
    "已确认这张床是我的重生点",
    "已设置重生点",
    "已进屋",
    "已到室外",
    "已跟着你出屋",
    "还没能一起出屋，后续动作未执行",
    "未确认已跟随指定玩家出屋",
    "未确认已到达室外",
    "未确认背包整理结果",
    "没有找到通向室外的安全出口",
    "门外没有可安全站立的位置",
    "门不完整或不能徒手打开",
    "请站到门的一侧再指定出口",
    "请单独指定进出屋目标",
    "正在使用物品或容器，稍后再整理",
    "背包没有空间容纳成品和返还材料",
    "已跟着你进屋",
    "还没能一起进屋，后续动作未执行",
    "附近看见的床已被占用、不完整或不允许使用",
    "未确认已跟随指定玩家进屋",
    "已设置重生点，但尚未确认起床",
    "已经在屋内",
    "附近没有能确认通向室内的入口",
    "入口已变化，请重新指向门",
    "这扇门需要先打开",
    "屋内没有可安全站立的位置",
    "入口不明确，请指向要进的门",
    "未确认已进入屋内",
    "床已变化，请重新指定",
    "已躺下",
    "已经躺下了",
    "已尝试入睡",
    "起床了",
    "控制连接中断",
    "附近没有可交互的目标",
    "附近没有符合条件的普通敌怪",
    "饱食度已满，或缺少安全食物",
    "目标仍在附近，已到追击时间上限",
    "目标已离开防守区域，不再追赶",
    "遇到危险，已中断任务并避险",
    "需要先避险，停止追击",
    "正在防御，原任务已中断",
    "队友走远，结束自主行动并跟上",
    "任务超时",
    "动作超时",
    "动作已过期",
    "目前看不到这个位置，可能有遮挡、太远或区块尚未加载",
    "没有找到在线玩家",
    "没有这个物品",
    "没有见过该地点，或记忆已过期",
    "游戏消息队列已满",
    "对方离线或 UUID 不匹配",
    "请用至少两个字符的物品名片段",
    "面板与连接器的目标不一致，请核对地址、端口、账号和登录方式",
    "本地引擎启动失败",
    "本地引擎退出",
    "引擎未启动",
    "还没有进入游戏",
    "游戏连接已关闭",
    "已停止",
    "目标超出范围",
    "目标位置未加载",
    "没看到带匹配树冠的树干",
    "没有更多可达的",
    "背包数量不足",
    "缺材料",
    "接收人走远或被遮挡",
    "未确认抛出数量",
    "未确认对方拾取",
    "未确认目标数量，请先核对背包",
    "未确认蓝图材料，请先核对背包",
    "引擎未确认全部步骤，请核对现场",
    "材料不足或没有配方",
    "请指定要采集的方块 ID",
    "没有可用的普通合成配方",
    "没有工作台",
    "需要工作台",
    "放置位置不可见或被占用",
    "找不到跟随目标或身份已变化",
    "暂时找不到",
    "身份已变化",
    "队友已走远，继续跟随",
    "队友或方块挡住攻击路线",
    "没有可攻击的",
    "没有合适的",
    "正在避险或进食",
    "自主计划已过期",
    "同行状态已改变",
    "被新任务接替",
    "角色死亡",
    "已切换维度或重生",
    "连接器已断开",
    "已断开",
    "未收到引擎心跳",
    "引擎意外退出",
    "等待服务器或微软登录超时",
    "连接或登录失败",
    "无法连接游戏引擎",
    "游戏连接已断开",
    "登录配置错误",
    "连接器已离线",
    "白名单",
    "同名",
    "版本不匹配",
    "服务器拒绝连接",
    "连接结束",
    "ECONNREFUSED",
    "ETIMEDOUT",
    "ECONNRESET",
    "ENOTFOUND",
    "EAI_AGAIN",
    "EPIPE",
)


def engine_detail(value, default: str) -> str:
    line = clean(value, 420).split("；")[-1]
    rid = r"(?:[a-z0-9_][a-z0-9_.-]{0,47}:)?[a-z0-9_][a-z0-9_./-]{0,95}"
    if ".." not in line and re.fullmatch(
        rf"已备齐 {rid} ×\d+，目标 \d+|已(?:合成|采掘) {rid} ×\d+|找到了 {rid}，我在旁边"
        rf"|(?:已放置|已手持|已拾取|副手已拿着|已收起副手的) {rid}|(?:近战|采掘工具) {rid} · (?:{rid}|空手|徒手)|已整理背包，腾出 \d{{1,2}} 格，剩余空位 \d{{1,2}} 格|已确认拆除 \d+ 块",
        line,
    ):
        return line
    if re.fullmatch(
        r"已备齐 [a-z]+ 蓝图材料 ×\d+|已备齐 [a-z][a-z0-9_]{0,55} ×\d+，目标 \d+|缺少 [a-z][a-z0-9_]{0,55} ×\d+，请先准备这种材料",
        line,
    ):
        return line
    item = r"[a-z][a-z0-9_]{0,55}"
    enchant = r"(?:锋利|亡灵杀手|节肢杀手|穿刺|时运|精准采集|效率|力量|无限)\d{1,3}"
    if re.fullmatch(
        rf"(?:近战|远射|采掘工具|指定拆除) {item} · (?:空手|{item})(?: · {enchant}(?:、{enchant}){{0,8}})?"
        rf"|(?:寻路破障|寻路垫脚|战后恢复) · {item}"
        rf"|图纸选材 · {item} · {item} · (?:按指定木材|优先现有材料|附近可采集|沿用图纸)"
        rf"|建筑保护 · 跳过 {item} · (?:上方有建筑承重|紧邻建筑或设施|连续墙面连接门窗、设施或施工记录|等厚且两面外露的规则墙体|规则悬空楼板或屋面)"
        rf"|交付核对 · {item} ×\d{{1,9}} · (?:本次新增|指定库存) · 槽位 \d{{1,2}}(?:,\d{{1,2}}){{0,35}}"
        rf"|护具升级 · (?:空位|{item}) → {item}|已穿戴 {item}(?:、{item}){{0,4}}"
        rf"|附近找到 {item}，改用 {item}|重新靠近 · 玩家已移动或被遮挡",
        line,
    ):
        return line
    hazard = r"(?:岩浆块|熔岩|仙人掌|火焰|灵魂火|营火|灵魂营火|甜浆果丛|细雪|凋灵玫瑰)"
    if re.fullmatch(rf"门已打开，继续通行|前方有{hazard}，正在绕行|寻路已排除附近的{hazard}", line):
        return line
    if re.fullmatch(
        r"找到了 [a-z][a-z0-9_]{0,55}，我在旁边|装好了一扇 [a-z_]+_door，已确认上下两半|拆下了一扇 [a-z_]+_door",
        line,
    ):
        return line
    if delivery := re.fullmatch(
        r"已向 [A-Za-z0-9_]{1,16} 抛出 [a-z][a-z0-9_]{0,55} ×\d+，(看到 [A-Za-z0-9_]{1,16} 拾取了对应物品 ×\d+|有其他拾取者，未确认交给目标|未确认对方拾取)",
        line,
    ):
        return delivery[1]
    if re.fullmatch(
        r"已加入世界 · Java [0-9.]+|角色死亡，等待重生|等待超时，结束跟随|跟随目标暂时不可见，原地等候(?: \d+ 秒)?|请在连接器本机终端查看微软登录提示",
        line,
    ):
        return line
    if re.fullmatch(
        r"看到 [A-Za-z0-9_]{1,16} 拾取了对应物品 ×\d+|交手 \d+ 只，出手 \d+ 次，确认死亡 \d+ 只", line
    ):
        return line
    if re.fullmatch(
        r"已(?:采掘|合成) [a-z][a-z0-9_]{0,55} ×\d+(?:，[a-z][a-z0-9_]{0,55} ×\d+)*(?:，背包对应原木净增加 -?\d+)?",
        line,
    ):
        return line
    if re.fullmatch(r"(?:缺少|未确认合成|仅确认合成) [a-z][a-z0-9_]{0,55}(?: ×\d+)?", line):
        return line
    if re.search(r"附近 \d+ 格看不到 ", line):
        return "附近没有看到指定方块"
    if "工地被 " in line and " 占用" in line:
        return "工地被占用，不会强拆"
    info = re.match(r"(?:已采掘|已确认|施工停在) \d+/\d+，", line)
    reason = next((reason for reason in _REASONS if reason in line), "")
    if reason == "没有更多可达的":
        reason += "目标方块"
    if reason == "暂时找不到":
        reason += "目标玩家，请让对方靠近"
    if reason.startswith("未消耗材料。") and reason.endswith(("还缺", "补齐")):
        reason += "材料"
    return (info[0] if info else "") + (reason or default)


def sanitized(value: str) -> str:
    line = clean(value, 300)
    line = SECRET.sub("[已隐去]", line)
    line = re.sub(
        r"(?i)\b(?:bearer\s+\S+|github_pat_[\w-]+|https?://\S+|[\w.-]+:(?:friendmessage|groupmessage):\S+)",
        "[已隐去]",
        line,
    )
    line = re.sub(
        r"(?i)(?<![a-f0-9])[a-f0-9]{8}-?(?:[a-f0-9]{4}-?){3}[a-f0-9]{12}(?![a-f0-9])|(?<!\d)\d{6,}(?!\d)",
        "[已隐去]",
        line,
    )
    line = re.sub(r"(?i)/mp (?:approve|confirm)\s+\S+", "[已隐去]", line)
    return re.sub(r"指令 [a-z0-9_.:-]+ (不在白名单内|已被黑名单禁止)", r"指令 \1", line)


class Diagnostics:
    def __init__(self, logger=None, sink=None):
        self.logger = logger if logger is not None else logging.getLogger("astrbot")
        self.sink = sink
        self.events: deque[dict] = deque(maxlen=200)

    def record(
        self,
        kind: str,
        text: str,
        *,
        level: str = "",
        trace: str = "",
        goal: int = 0,
        model: str = "",
        role: str = "",
        recipient: str = "",
    ) -> None:
        level = level or (kind if kind in ("warning", "error") else "info")
        trace = trace or TRACE.get()
        message = sanitized(text)
        entry = {
            "time": int(time.time()),
            "kind": kind,
            "level": level,
            "trace": trace,
            "text": message,
            "goal": goal or GOAL.get(),
        }
        if kind == "model" and role in PURPOSE:
            entry.update(model=sanitized(label(model)), role=role)
        self.events.appendleft(entry)
        if self.sink:
            self.sink({**entry, "recipient": recipient})
        prefix = f"[MinePartner][{CATEGORY[kind]}]" + (f"[{trace}]" if trace else "")
        getattr(self.logger, level)("%s %s", prefix, message)
