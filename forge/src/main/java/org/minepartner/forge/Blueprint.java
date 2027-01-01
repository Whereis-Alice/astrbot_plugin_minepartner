package org.minepartner.forge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import net.minecraft.core.BlockPos;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.*;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

final class Blueprint {
    private record Cell(int x, int y, int z, String id) {}
    private static final JsonObject BOOK = book();
    private final List<Cell> cells = new ArrayList<>();
    final String name;
    final String wood;
    final Map<String, Integer> needs = new LinkedHashMap<>();
    final List<Integer> size;
    private final Fieldwork work;
    private final boolean autoSite;
    private BlockPos origin;
    private boolean checked;
    private int index;

    private static JsonObject book() {
        try (var in = new InputStreamReader(Objects.requireNonNull(Blueprint.class.getResourceAsStream("/blueprints.json")),
                StandardCharsets.UTF_8)) {
            return JsonParser.parseReader(in).getAsJsonObject();
        } catch (Exception ex) { throw fail("内置图纸加载失败"); }
    }

    Blueprint(Fieldwork work, JsonObject step) {
        this.work = work;
        name = str(step, "name").isEmpty() ? str(step, "item") : str(step, "name");
        wood = chooseWood(work, str(step, "wood"));
        var design = step.has("design") ? step.getAsJsonObject("design") : BOOK.getAsJsonObject(name);
        require(design != null, "未知建筑图纸");
        var palette = design.getAsJsonObject("palette");
        JsonArray levels = array(design, "layers");
        int width = 0, depth = 0;
        for (int y = 0; y < levels.size(); y++) {
            var rows = levels.get(y).getAsJsonArray();
            depth = Math.max(depth, rows.size());
            for (int z = 0; z < rows.size(); z++) {
                String row = rows.get(z).getAsString();
                width = Math.max(width, row.length());
                for (int x = 0; x < row.length(); x++) {
                    String key = String.valueOf(row.charAt(x));
                    if (key.equals(".")) continue;
                    String value = str(palette, key);
                    if (!step.has("design") && value.startsWith("oak_")) value = wood + value.substring(3);
                    require(Catalog.item(value) instanceof net.minecraft.world.item.BlockItem, "图纸材料不能放置");
                    cells.add(new Cell(x, y, z, value));
                    needs.merge(value, 1, Integer::sum);
                }
            }
        }
        size = List.of(width, levels.size(), depth);
        require(!cells.isEmpty() && cells.size() <= work.rules.blocks, "已达到本次方块预算");
        if (step.has("pos") && !step.get("pos").isJsonNull()) origin = work.survey.position(step, "pos");
        if (yes(step, "autoSite")) origin = null;
        autoSite = origin == null;
    }

    private static String chooseWood(Fieldwork work, String requested) {
        if (!requested.isEmpty()) return requested;
        String best = "oak";
        int high = 0;
        for (String wood : List.of("oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "cherry", "mangrove")) {
            int score = work.gear.count(wood + "_log") * 4 + work.gear.count(wood + "_planks")
                    + (work.survey.recall(wood + "_log") != null ? 1 : 0);
            if (score > high) { high = score; best = wood; }
        }
        return best;
    }

    boolean supply(Provision provision, boolean auto) {
        for (var need : needs.entrySet()) {
            if (!provision.provide(need.getKey(), need.getValue(), auto ? "obtain" : "make", auto)) return false;
        }
        return true;
    }

    private boolean available(BlockPos at, boolean auto) {
        if (auto) {
            // Negative space matters too: never surround a chest or an existing entry with a new shell.
            int width = size.get(0), depth = size.get(2);
            if (!work.world.loaded(at) || !work.world.loaded(at.offset(width - 1, size.get(1) - 1, depth - 1)))
                return false;
            for (int x = 0; x < width; x++) for (int z = 0; z < depth; z++) {
                var foot = at.offset(x, 0, z);
                if (!work.world.state(foot).isAir() || !work.world.state(foot.above()).isAir()
                        || work.world.protectedSite(foot)) return false;
            }
        }
        for (Cell cell : cells) {
            var pos = at.offset(cell.x, cell.y, cell.z);
            if (!work.world.loaded(pos) || pos.distSqr(work.player.blockPosition()) > (double)work.rules.range * work.rules.range) return false;
            var s = work.world.state(pos);
            if (!auto && matches(s, cell.id)) continue;
            if (!s.isAir() || work.world.history.has(pos) || !work.world.allowed(pos)) return false;
            if (auto && cell.y > 0 && (work.world.history.atHome(pos) || work.world.built(pos))) return false;
            if (cell.y == 0 && !work.world.floor(pos.below()) && !name.equals("bridge")) return false;
        }
        return true;
    }

    private void confirm() {
        if (checked) return;
        if (origin == null) {
            var from = work.player.blockPosition();
            for (var at : work.world.history.plots(from, size.get(0), size.get(1), size.get(2), work.rules.range)) {
                if (available(at, true)) { origin = at; break; }
            }
            require(origin != null, "附近没有安全施工空地");
        } else require(available(origin, false), "工地被方块占用，不会强拆");
        checked = true;
    }

    boolean build() {
        confirm();
        while (index < cells.size()) {
            Cell c = cells.get(index);
            BlockPos pos = origin.offset(c.x, c.y, c.z);
            if (!autoSite && matches(work.world.state(pos), c.id)) { index++; continue; }
            require(work.world.state(pos).isAir(), "工地被方块占用，不会强拆");
            if (work.place(pos, c.id, autoSite ? Hands.Site.PLAN : Hands.Site.PLAYER_PLAN)) index++;
            return false;
        }
        for (Cell c : cells) require(matches(work.world.state(origin.offset(c.x, c.y, c.z)), c.id), "施工结果已变化");
        return true;
    }

    List<Integer> origin() { return origin == null ? null : Survey.xyz(origin); }

    JsonObject progress() { return obj("done", index, "total", cells.size()); }

    JsonObject query(String op) {
        if (op.equals("preview")) return obj("size", size, "totals", needs);
        Map<String, Integer> missing = new LinkedHashMap<>();
        if (op.equals("site")) confirm();
        int grounded = 0, remaining = 0;
        for (Cell c : cells) {
            if (origin != null) {
                var pos = origin.offset(c.x, c.y, c.z);
                if (matches(work.world.state(pos), c.id)) continue;
                if (c.y == 0 && work.world.floor(pos.below())) grounded++;
            }
            remaining++;
            missing.merge(c.id, 1, Integer::sum);
        }
        missing.replaceAll((key, n) -> n - work.gear.count(key));
        missing.values().removeIf(n -> n <= 0);
        return obj("summary", List.of(), "table", false, "origin", origin(), "missing", missing,
                "remaining", remaining, "total", cells.size(), "grounded", grounded);
    }
}
