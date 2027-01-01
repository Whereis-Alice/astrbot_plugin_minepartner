"""Local decisions for automatic turns only. Player orders never enter this filter."""

from __future__ import annotations

import json
import time
from collections import deque

from .goals import quantity

COOK = {
    "beef": "cooked_beef",
    "porkchop": "cooked_porkchop",
    "mutton": "cooked_mutton",
    "chicken": "cooked_chicken",
    "rabbit": "cooked_rabbit",
    "cod": "cooked_cod",
    "salmon": "cooked_salmon",
    "potato": "baked_potato",
}


def situation(state: dict) -> str:
    """Inventory order, hand switches, memory ages and wandering animals don't supply tools."""
    view = state.get("observed") or {}
    if not isinstance(view, dict):
        view = {}
    facts = {
        "dimension": state.get("dimension"),
        "pos": state.get("pos"),
        "stock": state.get("inventory"),
        "home": state.get("home_protected"),
        "room": view.get("indoors"),
        "slots": view.get("freeSlots"),
        "merge": view.get("mergeable"),
        "food": view.get("safeFood"),
        "drop": view.get("foodDrop"),
        "berries": view.get("ripeBerries"),
        "tool": view.get("nextTool"),
        "gear": view.get("upgrades"),
        "door": view.get("ownDoorway"),
        "near": sorted(str(row) for row in (view.get("blocks") or [])),
        "resources": sorted(str(row) for row in (view.get("resources") or [])),
    }
    return json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def identity(step: dict) -> tuple:
    op = step.get("op")
    if op in {"make", "craft", "obtain", "collect"}:
        # Asking for one instead of eight doesn't fix a missing tool or a full backpack.
        return "get", step.get("item")
    return op, step.get("item"), step.get("name"), tuple(step.get("pos") or ())


class Experience:
    def __init__(self):
        self.recent: deque[tuple[str, tuple, float, str]] = deque(maxlen=24)
        self.visits: deque[tuple] = deque(maxlen=12)

    def clear(self):
        self.recent.clear()
        self.visits.clear()

    def failed(self, scene: str, step: dict, reason: str):
        if scene:
            self.recent.append((scene, identity(step), time.monotonic() + 180, reason[:100]))

    def why(self, scene: str, step: dict) -> str:
        key = identity(step)
        now = time.monotonic()
        for previous, action, expiry, reason in reversed(self.recent):
            if now < expiry and action == key and scene == previous:
                return reason or "现场条件和上次失败时相同"
        return ""

    def detour(self, state: dict, scene: str, following: bool) -> list[dict]:
        """Move only to observed positions. Do not drag an escort away or wander off at low HP."""
        view = state.get("observed") or {}
        if following or not isinstance(view, dict) or state.get("danger") or state.get("hp", 20) <= 7:
            return []
        if view.get("indoors") and not self.why(scene, {"op": "exit"}):
            return [{"op": "exit"}]
        if view.get("indoors"):
            return []
        here = state.get("pos")
        if not isinstance(here, list) or len(here) != 3:
            return []
        candidates = []
        for pos in view.get("explore", []):
            if not isinstance(pos, list) or len(pos) != 3 or not all(type(i) is int for i in pos):
                continue
            step = {"op": "go", "pos": pos}
            if self.why(scene, step):
                continue
            distances = [
                sum((a - b) ** 2 for a, b in zip(pos, old, strict=True)) for old in (*self.visits, here)
            ]
            if min(distances) >= 16:
                candidates.append((min(distances), step))
        return [max(candidates, key=lambda row: row[0])[1]] if candidates else []


def immediate(state: dict, following: bool, auto_eat: bool, interact: bool) -> list[dict]:
    view, stock = state["observed"], state.get("inventory") or {}
    if state.get("danger"):
        return []
    if view.get("mergeable") and view.get("freeSlots") in (0, 1, 2):
        return [{"op": "organize"}]
    hungry = state.get("food", 20) <= (17 if state.get("hp", 20) < 20 else 14)
    if not hungry or not auto_eat or "safeFood" not in view:
        return []
    if view["safeFood"] > 0:
        return [{"op": "eat"}]
    if view.get("freeSlots") == 0 or following:
        return []
    if view.get("foodDrop"):
        return [{"op": "pickup"}]
    if view.get("ripeBerries") and interact:
        return [{"op": "obtain", "item": "sweet_berries", "count": 1}]
    if stock.get("wheat", 0) >= 3:
        return [{"op": "obtain", "item": "bread", "count": 1}]
    if interact:
        for raw, result in COOK.items():
            if stock.get(raw, 0):
                return [{"op": "obtain", "item": result, "count": 1}]
    return []


def redundant(step: dict, state: dict) -> str:
    """Check only a plan's next step. A recipe may consume items needed later."""
    view, stock = state.get("observed") or {}, state.get("inventory") or {}
    if not isinstance(view, dict):
        return ""
    op = step["op"]
    if op == "gear" and "upgrades" in view and not view["upgrades"]:
        return "没有可升级的装备"
    if op == "organize" and view.get("mergeable") is False:
        return "背包已整理"
    if op == "eat" and (view.get("safeFood") == 0 or state.get("food", 0) >= 20):
        return "没有安全食物或不饿"
    if op == "go" and step.get("pos") == state.get("pos"):
        return "已经到达"
    if op == "obtain" and not step.get("fresh") and quantity(stock, step["item"]) >= step["count"]:
        return "已备齐"
    if op in ("make", "craft", "collect") and not state.get("priority"):
        key = step["item"]
        if (key == "stick" or key == "planks" or key == "logs" or key.endswith(("_planks", "_log"))) and (
            quantity(stock, key) >= max(16, step["count"])
        ):
            return "常用材料已有储备"
    return ""
