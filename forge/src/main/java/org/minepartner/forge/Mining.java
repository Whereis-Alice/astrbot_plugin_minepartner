package org.minepartner.forge;

import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;
import java.util.function.Predicate;

import static org.minepartner.forge.Route.Point;

/** A frontier of possible next targets only. The caller authorizes and mines one visible block per request. */
final class Mining {
    static final Map<String, String> SOURCE = Map.ofEntries(
            Map.entry("cobblestone", "stone"), Map.entry("cobbled_deepslate", "deepslate"),
            Map.entry("raw_iron", "iron_ore"), Map.entry("raw_copper", "copper_ore"),
            Map.entry("raw_gold", "gold_ore"), Map.entry("coal", "coal_ore"),
            Map.entry("diamond", "diamond_ore"), Map.entry("redstone", "redstone_ore"),
            Map.entry("lapis_lazuli", "lapis_ore"), Map.entry("emerald", "emerald_ore"),
            Map.entry("quartz", "nether_quartz_ore"),
            Map.entry("mythicbotany:raw_elementium", "mythicbotany:elementium_ore"),
            Map.entry("botania:dragonstone", "mythicbotany:dragonstone_ore"));
    static String rawDrop(String ore) {
        for (var pair : SOURCE.entrySet()) if (pair.getValue().endsWith("_ore") && accepts(pair.getValue(), ore))
            return pair.getKey();
        return "";
    }
    // These modes can start secondary operations before a normal break event is emitted.
    static boolean areaTool(String id, boolean enabled) {
        if (!enabled) return false;
        return switch (id) {
            case "botania:terra_pick", "mythicbotany:alfsteel_pick",
                    "aiotbotania:terra_aiot", "aiotbotania:terra_aiot_tipped",
                    "aiotbotania:alfsteel_aiot", "aiotbotania:alfsteel_aiot_tipped",
                    "aiotbotania:terra_shovel", "aiotbotania:alfsteel_shovel" -> true;
            default -> false;
        };
    }

    static boolean singleTreeCut(String id) {
        return id.equals("botania:terra_axe") || id.equals("mythicbotany:alfsteel_axe");
    }

    enum Silk { ANY, AVOID, REQUIRE }

    static boolean accepts(String wanted, String actual) {
        return wanted.equals(actual) || (!wanted.contains(":") && wanted.endsWith("_ore") && SOURCE.containsValue(wanted)
                && actual.equals("deepslate_" + wanted));
    }

    static Silk silk(String block, String desired) {
        if (desired.isEmpty()) return Silk.ANY;
        if (SOURCE.containsKey(desired) && accepts(SOURCE.get(desired), block)) return Silk.AVOID;
        if (block.equals(desired) && (block.endsWith("_ore") || block.equals("deepslate")
                || block.equals("grass_block"))) return Silk.REQUIRE;
        return Silk.ANY;
    }

    static double score(Silk policy, boolean silk, int fortune, int efficiency, double speed) {
        if ((silk && policy == Silk.AVOID) || (!silk && policy == Silk.REQUIRE)) return -1;
        double efficient = speed > 1 && efficiency > 0 ? speed + efficiency * efficiency + 1 : speed;
        return efficient + (policy == Silk.AVOID ? 50.0 : 0.1) * fortune;
    }

    private final Set<Point> frontier = new LinkedHashSet<>();
    private String family = "";

    void clear() { family = ""; frontier.clear(); }

    void mined(String key, Point at) {
        if (!family.equals(key) || !frontier.remove(at)) clear();
        family = key;
        // Face neighbours first, then touching edges and corners. Never inspect hidden blocks here.
        for (int distance = 1; distance <= 3; distance++) {
            for (int x = -1; x <= 1; x++) for (int y = -1; y <= 1; y++) for (int z = -1; z <= 1; z++) {
                if (Math.abs(x) + Math.abs(y) + Math.abs(z) != distance) continue;
                frontier.add(at.add(x, y, z));
            }
        }
        while (frontier.size() > 96) frontier.remove(frontier.iterator().next());
    }

    Point next(String key, Point feet, Predicate<Point> canMine) {
        if (!family.equals(key)) return null;
        Point best = null;
        double cost = Double.POSITIVE_INFINITY;
        for (Point candidate : frontier) {
            if (candidate.equals(feet.add(0, -1, 0))) continue;
            double dist = feet.distance(candidate);
            if (dist < cost && dist <= 6 && canMine.test(candidate)) {
                best = candidate;
                cost = dist;
            }
        }
        return best;
    }
}
