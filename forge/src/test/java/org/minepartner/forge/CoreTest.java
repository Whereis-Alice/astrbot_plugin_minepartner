package org.minepartner.forge;

import com.google.gson.JsonObject;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.minepartner.forge.Json.*;
import static org.minepartner.forge.Route.*;

class CoreTest {
    private JsonObject template() {
        return obj("url", "wss://example.org/minepartner", "username", "Alice", "host", "Server.EXAMPLE",
                "port", 25565, "token", "k".repeat(43));
    }

    @Test void localByDefault(@TempDir Path dir) throws Exception {
        Path file = dir.resolve("minepartner-forge.json");
        Config c = Config.load(file);
        assertNull(c.url());
        assertEquals("Alice", c.username());
        assertTrue(Files.isRegularFile(file));
        assertEquals(c, Config.load(file));
    }

    @Test void identity() {
        var a = Config.parse(template());
        JsonObject o = template();
        o.addProperty("username", "alice");
        o.addProperty("port", 25000);
        o.addProperty("token", "p".repeat(43));
        assertEquals(a.uuid(), Config.parse(o).uuid());
        assertNotEquals(a.uuid(), UUID.nameUUIDFromBytes("OfflinePlayer:Alice".getBytes()));
        assertFalse(a.toString().contains("kkkk"));
        assertFalse(a.toString().contains("example"));
    }

    @Test void pairingRequiresSecureUrl() {
        for (var url : List.of("http://localhost", "ws://example.org", "ws://localhost.example.org",
                "wss://foo:bar@example.org", "wss://example.org/x?key=secret", "wss://example.org/#secret",
                "wss:/malformed", "ws://127.0.0.2", "wss://example.org:70000", "wss://example.org:0", "")) {
            var o = template();
            o.addProperty("url", url);
            assertThrows(RuntimeException.class, () -> Config.parse(o), url);
        }
        for (var url : List.of("ws://localhost:28746/minepartner", "ws://127.0.0.1:28746/minepartner",
                "ws://[::1]:28746/minepartner", "wss://example.org/minepartner")) {
            var o = template();
            o.addProperty("url", url);
            assertEquals(url, Config.parse(o).url().toString());
        }
    }

    @Test void pairingRefusesPartialOrInvalid() {
        for (var field : List.of("username", "token", "host", "port")) {
            var o = template();
            o.addProperty(field, "bad !");
            assertThrows(Refused.class, () -> Config.parse(o));
        }
        var o = template();
        o.addProperty("port", 1.7);
        assertThrows(Refused.class, () -> Config.parse(o));
    }

    @Test void targetPinned() {
        var c = Config.parse(template());
        var t = obj("host", "server.example", "port", 25565, "username", "Alice", "auth", "offline",
                "version", "1.20.1");
        assertTrue(c.matches(t));
        for (var key : List.of("host", "username", "auth", "version")) {
            var other = t.deepCopy();
            other.addProperty(key, "other");
            assertFalse(c.matches(other));
        }
        t.addProperty("port", 26000);
        assertFalse(c.matches(t));
    }

    @Test void noUnorderedOrAutonomousDemolition() {
        var r = new Rules(obj("allow_dig", true));
        var a = obj("op", "dig", "item", "botania:livingrock", "pos", List.of(1,64,1));
        assertThrows(Refused.class, () -> r.check(a, false));
        a.addProperty("ordered", true);
        assertDoesNotThrow(() -> r.check(a, false));
        assertThrows(Refused.class, () -> r.check(a, true));
        assertThrows(Refused.class, () -> new Rules(obj()).check(a, false));
        assertThrows(Refused.class, () -> r.check(obj("op", "collect", "ordered", true), true));
        assertThrows(Refused.class, () -> r.check(obj("op", "command"), false));
    }

    @Test void independentPermissions() {
        var r = new Rules(obj("allow_path_dig", true, "allow_path_build", true));
        assertTrue(r.pathBuild && r.pathDig);
        assertFalse(r.dig || r.build || r.interact);
        for (String op : List.of("place", "design", "door", "build", "collect", "activate", "use", "smelt"))
            assertThrows(Refused.class, () -> r.check(obj("op", op, "item", "stone"), false));
        assertDoesNotThrow(() -> r.check(obj("op", "seek", "item", "botania:pure_daisy"), false));
    }

    @Test void idsAndFlowers() {
        assertTrue(Rules.valid("botania:livingrock"));
        assertTrue(Rules.valid("mod.ext:ores/deep-silver_2"));
        for (String id : List.of("z:http:a", "a:../../b", "minecraft:", "/stone", ":stone", "a b"))
            assertFalse(Rules.valid(id));
        assertTrue(Rules.mystical("botania:white_mystical_flower"));
        assertFalse(Rules.mystical("botania:potted_white_mystical_flower"));
        assertFalse(Rules.mystical("botania:pure_daisy"));
        assertEquals("stone", Rules.daisyInput("botania:livingrock"));
        assertEquals("logs", Rules.daisyInput("botania:livingwood_log"));
        assertEquals("", Rules.daisyInput("other:livingrock"));
    }

    @Test void veinPrefersVisibleNeighborsOnly() {
        var vein = new Mining();
        var here = new Point(0, 64, 0);
        var start = here.add(1, 0, 0);
        var next = here.add(2, 1, 1);
        var under = here.add(0, -1, 0);
        assertNull(vein.next("iron_ore", here, p -> true));
        vein.mined("iron_ore", start);
        assertNull(vein.next("iron_ore", here, under::equals));
        assertNull(vein.next("diamond_ore", here, p -> true));
        assertNull(vein.next("iron_ore", here, p -> false));
        assertNull(vein.next("iron_ore", here, here.add(4, 0, 0)::equals));
        assertEquals(next, vein.next("iron_ore", here, next::equals));
        vein.mined("iron_ore", next);
        Point exposed = next.add(1,0,0);
        assertEquals(exposed, vein.next("iron_ore", here, exposed::equals));
        assertNull(vein.next("iron_ore", here.add(12,0,0), p -> true));
        vein.mined("iron_ore", here.add(12, 0, 0));
        assertNull(vein.next("iron_ore", here, exposed::equals));
        vein.clear();
        assertNull(vein.next("iron_ore", here.add(12,0,0), p -> true));
    }

    @Test void oreFamiliesAndDrops() {
        assertTrue(Mining.accepts("iron_ore", "deepslate_iron_ore"));
        assertFalse(Mining.accepts("deepslate_iron_ore", "iron_ore"));
        assertFalse(Mining.accepts("iron_ore", "deepslate_gold_ore"));
        assertFalse(Mining.accepts("botania:ore", "deepslate_botania:ore"));
        assertEquals(Mining.Silk.AVOID, Mining.silk("deepslate_diamond_ore", "diamond"));
        assertEquals(Mining.Silk.AVOID, Mining.silk("stone", "cobblestone"));
        assertEquals(Mining.Silk.REQUIRE, Mining.silk("iron_ore", "iron_ore"));
        assertEquals(Mining.Silk.ANY, Mining.silk("stone", ""));
        assertTrue(Mining.score(Mining.Silk.AVOID, true, 0, 5, 9) < 0);
        assertTrue(Mining.score(Mining.Silk.REQUIRE, false, 3, 5, 9) < 0);
        assertTrue(Mining.score(Mining.Silk.AVOID, false, 1, 0, 4)
                > Mining.score(Mining.Silk.AVOID, false, 0, 5, 9));
        assertTrue(Mining.score(Mining.Silk.ANY, false, 0, 5, 9)
                > Mining.score(Mining.Silk.ANY, false, 3, 0, 4));
    }

    @Test void guideRecognizesOnlyActiveSpecialRecipes() {
        var white = obj("tag", "botania:petals/white");
        var daisy = obj("type", "botania:petal_apothecary", "output", obj("item", "botania:pure_daisy"),
                "ingredients", List.of(white,white,white,white), "reagent", obj("tag","botania:seed_apothecary_reagent"));
        assertTrue(Botany.describe("botania:pure_daisy", daisy).contains("4 片白色神秘花瓣"));
        assertTrue(Botany.describe("botania:endoflame", daisy).isEmpty());
        var pool = obj("type", "botania:mana_infusion", "output", obj("item","botania:mana_diamond"),
                "input", obj("item","minecraft:diamond"), "mana", 10000);
        assertTrue(Botany.describe("botania:mana_diamond", pool).contains("10000 魔力"));
        pool.addProperty("catalyst", "custom");
        assertTrue(Botany.describe("botania:mana_diamond", pool).isEmpty());
    }

    @Test void onlyBreakOneBlockWithModdedTools() {
        for (String id : List.of("botania:terra_pick", "mythicbotany:alfsteel_pick",
                "aiotbotania:terra_aiot", "aiotbotania:alfsteel_aiot", "aiotbotania:terra_shovel",
                "aiotbotania:alfsteel_shovel")) {
            assertTrue(Mining.areaTool(id, true), id);
            assertFalse(Mining.areaTool(id, false), id);
        }
        assertFalse(Mining.areaTool("aiotbotania:manasteel_aiot", true));
        assertFalse(Mining.areaTool("other:terra_pick", true));
        assertTrue(Mining.singleTreeCut("botania:terra_axe"));
        assertTrue(Mining.singleTreeCut("mythicbotany:alfsteel_axe"));
        assertFalse(Mining.singleTreeCut("iron_axe"));
        assertEquals("mythicbotany:raw_elementium", Mining.rawDrop("mythicbotany:elementium_ore"));
        assertEquals("botania:dragonstone", Mining.rawDrop("mythicbotany:dragonstone_ore"));
        assertEquals(Mining.Silk.AVOID, Mining.silk("mythicbotany:dragonstone_ore", "botania:dragonstone"));
        assertFalse(Mining.accepts("mythicbotany:dragonstone_ore", "deepslate_mythicbotany:dragonstone_ore"));
    }

    @Test void infuserUsesActiveRecipe() {
        var elements = List.of(obj("tag", "botania:elementium_ingots"), obj("tag", "botania:dragonstone_gems"),
                obj("item", "botania:pixie_dust"));
        String key = "mythicbotany:alfsteel_ingot";
        var data = obj("type", "mythicbotany:infuser", "mana", 1500000, "ingredients", elements,
                "output", obj("item", key, "count", 1));
        for (String word : List.of("源质钢锭 ×1", "龙石 ×1", "精灵尘 ×1", "消耗 1500000 魔力", "得到精灵钢 ×1"))
            assertTrue(Botany.describe(key, data).contains(word));
        data.addProperty("mana", 2222);
        assertTrue(Botany.describe(key, data).contains("消耗 2222 魔力"));
        data.getAsJsonObject("output").addProperty("count", 3);
        assertTrue(Botany.describe(key, data).contains("精灵钢 ×3"));
        data.getAsJsonArray("ingredients").add(obj("item", "example:bad name"));
        assertTrue(Botany.describe(key, data).isEmpty());
        assertTrue(Botany.describe("botania:manasteel_ingot", data).isEmpty());
    }

    @Test void backpackSelectionAndPaging() {
        assertEquals("精妙背包", Backpacks.name("sophisticatedbackpacks:backpack"));
        assertEquals("钻石背包", Backpacks.name("sophisticatedbackpacks:diamond_backpack"));
        assertEquals("", Backpacks.name("other:gold_backpack"));
        assertEquals("", Backpacks.name("sophisticatedbackpacks:unknown_backpack"));
        assertTrue(Backpacks.describe(Map.of(), 1, 1).contains("没有物品"));
        Map<String, Long> entries = new LinkedHashMap<>();
        for (int i = 0; i < 105; i++) entries.put("mod:material_" + i, 4000000000L + i);
        int page = 0;
        StringBuilder collected = new StringBuilder();
        String result;
        do {
            result = Backpacks.describe(entries, 2, ++page);
            assertTrue(page < 12);
            assertTrue(result.length() < 750);
            if (result.contains("下一页")) assertTrue(result.endsWith("backpacks 2 " + (page + 1)));
            collected.append(result);
        } while (result.contains("下一页"));
        assertTrue(page > 1);
        entries.forEach((k, v) -> assertTrue(collected.toString().contains(k + " ×" + v)));
        assertTrue(Backpacks.describe(entries, 2, page + 1).contains("重新选择"));
    }

    @Test void inventoryMatching() {
        assertArrayEquals(new int[]{1, 0}, Allocation.assign(new int[][]{{0, 1}, {0}}, new int[]{1, 1}));
        assertArrayEquals(new int[]{0, 0, -1}, Allocation.assign(new int[][]{{0}, {0}, {0}}, new int[]{2}));
        assertArrayEquals(new int[]{-1, 1}, Allocation.assign(new int[][]{{}, {1}}, new int[]{0, 1}));
    }

    @Test void matchingMatchesExhaustiveOracle() {
        Random random = new Random(2121);
        for (int trial = 0; trial < 800; trial++) {
            int n = 1 + random.nextInt(6);
            int[][] choices = new int[n][];
            int[] stock = {random.nextInt(3),random.nextInt(3),random.nextInt(3)};
            for (int i = 0; i < n; i++) choices[i] = java.util.stream.IntStream.range(0,3)
                    .filter(k -> random.nextBoolean()).toArray();
            int[] result = Allocation.assign(choices, stock);
            assertEquals(oracle(choices, 0, stock), Arrays.stream(result).filter(i -> i >= 0).count());
            for (int i = 0; i < result.length; i++) {
                int actual = result[i];
                if (actual >= 0) {
                    assertTrue(Arrays.stream(choices[i]).anyMatch(k -> k == actual));
                    assertTrue(--stock[actual] >= 0);
                }
            }
        }
    }

    int oracle(int[][] choices, int i, int[] stock) {
        if (i == choices.length) return 0;
        int best = oracle(choices, i + 1, stock);
        for (int slot : choices[i]) {
            if (stock[slot] <= 0) continue;
            stock[slot]--;
            best = Math.max(best, 1 + oracle(choices, i + 1, stock));
            stock[slot]++;
        }
        return best;
    }

    private Route route(boolean detour, Edit edit) {
        return new Route(new Point(0, 0, 0), new Point(2, 0, 0), 0, p -> {
            List<Edge> options = new ArrayList<>();
            if (p.x() < 2) {
                boolean obstruction = p.x() == 0 && p.z() == 0;
                options.add(new Edge(p.add(1, 0, 0), obstruction ? edit : Edit.WALK, null));
            }
            if (detour && p.z() == 0) options.add(new Edge(p.add(0, 0, 1), Edit.WALK, null));
            if (p.z() == 1) options.add(new Edge(p.add(0, 0, -1), Edit.WALK, null));
            return options;
        });
    }

    @Test void routePrefersWalkingAndOpening() {
        for (var edit : List.of(Edit.MINE, Edit.SUPPORT)) {
            var route = route(true, edit);
            assertFalse(route.advance(1, Long.MAX_VALUE));
            assertTrue(route.advance(12, Long.MAX_VALUE));
            assertEquals(4, route.steps().size());
            assertTrue(route.steps().stream().allMatch(x -> x.edit() == Edit.WALK));
            var single = route(false, edit);
            single.advance(10, Long.MAX_VALUE);
            assertEquals(edit, single.steps().get(0).edit());
        }
        var door = route(true, Edit.OPEN);
        door.advance(10, Long.MAX_VALUE);
        assertEquals(Edit.OPEN, door.steps().get(0).edit());
    }

    @Test void routeCannotCrossProtectedBoundary() {
        var route = new Route(new Point(0, 0, 0), new Point(1, 0, 0), 0, p -> List.of());
        assertTrue(route.advance(8, Long.MAX_VALUE));
        assertTrue(route.steps().isEmpty());
    }
}
