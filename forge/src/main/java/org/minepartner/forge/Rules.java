package org.minepartner.forge;

import com.google.gson.JsonObject;
import java.util.List;
import java.util.Set;

import static org.minepartner.forge.Json.*;

/** Only declare actions with a server-side implementation. Preflight every step before replacing an active job. */
final class Rules {
    static final List<String> ACTIONS = List.of(
            "go", "come", "follow", "guard", "face", "look", "wave", "jump", "dance", "wait",
            "seek", "revisit", "pickup", "collect", "dig", "place", "activate", "use", "equip",
            "gear", "eat", "attack", "clear", "retreat", "disengage", "sleep", "wake", "give",
            "craft", "make", "obtain", "smelt", "door", "build", "design", "supply", "prepare", "enter", "exit",
            "organize", "bedspawn", "prospect");
    private static final Set<String> MANUAL = Set.of("give", "come", "follow", "guard", "look", "wave",
            "disengage", "activate", "use", "dig", "bedspawn", "prospect");
    private static final Set<String> BUILD = Set.of("door", "place", "build", "design", "prepare", "supply");
    private static final Set<String> DIG = Set.of("dig", "collect", "prospect");
    final boolean dig, build, pathDig, pathBuild, interact, defend, eat;
    final int range, blocks, distance, retreatHp, memory;

    Rules(JsonObject cfg) {
        dig = yes(cfg, "allow_dig");
        build = yes(cfg, "allow_build");
        pathDig = yes(cfg, "allow_path_dig");
        pathBuild = yes(cfg, "allow_path_build");
        interact = yes(cfg, "allow_storage");
        defend = yes(cfg, "auto_defend");
        eat = yes(cfg, "auto_eat");
        range = Math.max(1, num(cfg, "max_range", 160));
        blocks = Math.max(1, num(cfg, "max_blocks", 160));
        distance = Math.max(1, num(cfg, "follow_distance", 3));
        retreatHp = num(cfg, "retreat_hp", 7);
        memory = Math.max(0, num(cfg, "follow_memory", 90));
    }

    void check(JsonObject step, boolean autonomous) {
        String op = str(step, "op");
        require(ACTIONS.contains(op), "当前 Forge 伙伴不支持该动作");
        require(!autonomous || (!MANUAL.contains(op) && !yes(step, "ordered")), "自主任务不能代替玩家授权");
        if ((op.equals("enter") || op.equals("exit")) && step.has("player"))
            require(!autonomous && !step.has("pos") && !str(step, "player").isBlank(), "请单独指定进出屋目标");
        require(dig || !DIG.contains(op), "已关闭采掘");
        require(build || !BUILD.contains(op), "已关闭建造");
        require(interact || !(op.equals("activate") || op.equals("use") || op.equals("smelt")), "已关闭物品交互");
        int count = num(step, "count", 1);
        require(count > 0 && count <= 999999999, "无效数量");
        if (Set.of("go", "dig", "face", "activate").contains(op))
            require(step.has("pos"), "坐标格式无效");
        if (Set.of("seek", "revisit", "collect", "use", "give", "equip", "craft", "make", "obtain", "smelt", "place").contains(op))
            require(step.has("item"), "无效的物品标识");
        if (op.equals("collect")) require(count <= blocks, "已达到本次方块预算");
        if (op.equals("prospect")) {
            require(yes(step, "tunnel") && !yes(step, "ordered") && !step.has("pos")
                    && Excavation.LEVELS.containsKey(str(step, "item")), "开矿道需要玩家明确指定矿物");
            require(count <= blocks, "已达到本次方块预算");
        }
        require(!step.has("select") && !step.has("product"), "当前 Forge 伙伴不支持按批次或附魔交付");
        if (step.has("item")) require(valid(str(step, "item")), "无效的物品标识");
        if (step.has("hand")) require(op.equals("equip")
                && Set.of("torch", "redstone_torch", "glowstone", "glowstone_dust").contains(str(step, "item"))
                && Set.of("offhand", "stow").contains(str(step, "hand")), "请指定副手照明物品与操作");
        if (op.equals("dig")) require(yes(step, "ordered"), "拆除需要玩家明确指定目标");
        if (op.equals("place")) require(step.has("pos") || str(step, "item").endsWith("_door"), "缺少放置位置");
        scopeSite(step, autonomous);
    }

    /** A model can suggest where to look, never make that site a player-selected one. */
    private static void scopeSite(JsonObject step, boolean autonomous) {
        if (!autonomous && !yes(step, "autoSite")) return;
        String op = str(step, "op");
        if (op.equals("door") || (op.equals("place") && str(step, "item").endsWith("_door"))) {
            step.remove("pos");
        } else if (op.equals("build") || op.equals("design")) {
            step.remove("pos");
            step.addProperty("autoSite", true);
        } else if (op.equals("place")) step.addProperty("autoSite", true);
    }

    static boolean valid(String id) {
        return !id.contains("..") && id.length() <= 145 &&
                id.matches("(?:[a-z0-9_][a-z0-9_.-]{0,47}:)?[a-z0-9_][a-z0-9_.-]*(?:/[a-z0-9_][a-z0-9_.-]*)*");
    }

    static String daisyInput(String product) {
        return switch (product) {
            case "botania:livingrock" -> "stone";
            case "botania:livingwood_log" -> "logs";
            default -> "";
        };
    }

    static boolean mystical(String id) {
        return id.startsWith("botania:") && id.endsWith("_mystical_flower") && !id.contains("double") && !id.contains("potted");
    }
}
