package org.minepartner.forge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;

import static org.minepartner.forge.Json.*;

/** Read-only hints from the active data pack. Never simulate an infusion by modifying inventories. */
final class Botany {
    private static final Map<String, String> SPECIAL = Map.of(
            "petal_apothecary/pure_daisy", "botania:pure_daisy",
            "petal_apothecary/endoflame", "botania:endoflame",
            "mana_infusion/manasteel", "botania:manasteel_ingot",
            "mana_infusion/mana_diamond", "botania:mana_diamond",
            "mana_infusion/mana_pearl", "botania:mana_pearl",
            "mythicbotany_infusion/alfsteel_ingot", "mythicbotany:alfsteel_ingot");
    private final Map<String, String> guides = new HashMap<>();

    void reload(ServerLevel level) {
        guides.clear();
        SPECIAL.forEach((path, output) -> {
            try {
                String prefix = output.substring(0, output.indexOf(':') + 1);
                var recipe = ResourceLocation.tryParse(prefix + path);
                var file = ResourceLocation.tryParse(prefix + "recipes/" + path + ".json");
                if (recipe == null || file == null || level.getRecipeManager().byKey(recipe).isEmpty()) return;
                var resource = level.getServer().getResourceManager().getResource(file);
                if (resource.isEmpty()) return;
                try (var reader = resource.get().openAsReader()) {
                    String text = describe(output, JsonParser.parseReader(reader).getAsJsonObject());
                    if (!text.isEmpty()) guides.put(output, text);
                }
            } catch (Exception ignored) { /* Missing, overridden or unsupported recipe. */ }
        });
    }

    String guide(String item) { return guides.getOrDefault(item, ""); }

    static String describe(String output, JsonObject data) {
        if (!output.equals(str(data.getAsJsonObject("output"), "item")) || !Rules.valid(output)) return "";
        String type = str(data, "type");
        if (type.equals("mythicbotany:infuser") && output.equals("mythicbotany:alfsteel_ingot")) {
            int mana = num(data, "mana", 0), makes = num(data.getAsJsonObject("output"), "count", 1);
            if (mana <= 0 || makes <= 0 || data.has("catalyst")) return "";
            var parts = array(data, "ingredients");
            if (parts.isEmpty() || parts.size() > 12) return "";
            var counts = new LinkedHashMap<String, Integer>();
            for (var part : parts) {
                var ingredient = part.getAsJsonObject();
                if (ingredient.size() != 1) return "";
                String key = ingredient.has("tag") ? "tag" : "item";
                String id = str(ingredient, key);
                if (!Rules.valid(id)) return "";
                String label = switch (key.equals("tag") ? "#" + id : id) {
                    case "#botania:elementium_ingots" -> "源质钢锭";
                    case "#botania:dragonstone_gems" -> "龙石";
                    case "botania:pixie_dust" -> "精灵尘";
                    default -> key.equals("tag") ? "#" + id : id;
                };
                counts.merge(label, 1, Integer::sum);
            }
            StringBuilder text = new StringBuilder("精灵凝聚板 · 每次放入 ");
            counts.forEach((key, count) -> text.append(key).append(" ×").append(count).append("，"));
            return text + "消耗 " + mana + " 魔力，得到精灵钢 ×" + makes + "。可帮忙备料，投料由玩家操作。";
        }
        if (type.equals("botania:mana_infusion")) {
            String item = str(data.getAsJsonObject("input"), "item");
            int mana = num(data, "mana", 0);
            if (!Rules.valid(item) || mana <= 0 || data.has("catalyst")) return "";
            return "魔力池 · 每次投入 " + item + " ×1，消耗 " + mana + " 魔力，得到 " + output
                    + "。可帮忙备料，投料由玩家操作。";
        }
        if (type.equals("botania:petal_apothecary")) {
            if (!str(data.getAsJsonObject("reagent"), "tag").equals("botania:seed_apothecary_reagent")) return "";
            var ingredients = array(data, "ingredients");
            if (ingredients.isEmpty() || ingredients.size() > 16) return "";
            var counts = new LinkedHashMap<String, Integer>();
            for (var part : ingredients) {
                String tag = str(part.getAsJsonObject(), "tag");
                if (!tag.matches("botania:petals/[a-z_]{1,24}")) return "";
                counts.merge("botania:" + tag.substring("botania:petals/".length()) + "_petal", 1, Integer::sum);
            }
            StringBuilder text = new StringBuilder("花药台 · 先装水，再投入 ");
            counts.forEach((item, count) -> text.append(item).append(" ×").append(count).append("，"));
            if (counts.size() == 1 && counts.getOrDefault("botania:white_petal",0) == 4)
                text.append("通常用 2 朵白色神秘花拆出 4 片白色神秘花瓣，");
            return text + "最后投入一粒可用种子，得到 " + output + "。可帮忙备料，投料由玩家操作。";
        }
        return "";
    }
}
