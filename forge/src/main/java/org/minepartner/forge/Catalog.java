package org.minepartner.forge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.tags.BlockTags;
import net.minecraft.tags.ItemTags;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraftforge.fml.ModList;
import net.minecraftforge.registries.ForgeRegistries;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

import static org.minepartner.forge.Json.*;

/** Snapshot only ids and translations. Never serialize capabilities, NBT, lore or chat components. */
final class Catalog {
    private static final Set<String> TIMBER = Set.of("oak", "spruce", "birch", "jungle", "acacia",
            "dark_oak", "mangrove", "cherry");
    private static final Map<String, String> ALIASES = Map.of(
            "aiotbotania:terra_aiot", "泰拉全能工具", "aiotbotania:alfsteel_aiot", "精灵钢全能工具",
            "aiotbotania:manasteel_aiot", "魔力钢全能工具", "sophisticatedbackpacks:backpack", "精妙背包",
            "mythicbotany:raw_elementium", "粗源质钢");
    private final Map<String, String> names = new TreeMap<>();
    private final Map<String, String> mods = new TreeMap<>();
    final JsonObject info;

    Catalog() {
        Map<String, Map<String, String>> langs = new HashMap<>();
        ModList.get().getMods().forEach(mod -> mods.put(mod.getModId(), mod.getVersion().toString()));
        ForgeRegistries.ITEMS.getEntries().forEach(entry -> {
            ResourceLocation key = entry.getKey().location();
            String id = key.getNamespace();
            String translationKey = "item." + id + "." + key.getPath().replace('/', '.');
            Map<String, String> table = langs.computeIfAbsent(id, Catalog::language);
            names.put(shortId(key), table.getOrDefault(translationKey, table.getOrDefault(
                    "block." + translationKey.substring(5), ALIASES.getOrDefault(shortId(key), ""))));
        });
        ForgeRegistries.BLOCKS.getKeys().forEach(key -> names.putIfAbsent(shortId(key), ""));
        info = obj("version", mods.get("forge"), "items", ForgeRegistries.ITEMS.getKeys().size(),
                "blocks", ForgeRegistries.BLOCKS.getKeys().size(), "botania", mods.get("botania"),
                "ysm", mods.getOrDefault("yes_steve_model", mods.get("ysm")), "mod_count", mods.size(),
                "curios", mods.get("curios"), "patchouli", mods.get("patchouli"), "voicechat", mods.get("voicechat"),
                "terralith", mods.get("terralith"), "ending", mods.get("mr_limesplatus_ending"),
                "oreharvester", mods.get("oreharvester"), "collective", mods.get("collective"),
                "ftbultimine", mods.get("ftbultimine"), "veinminer", mods.get("veinminer"),
                "ftblibrary", mods.get("ftblibrary"), "architectury", mods.get("architectury"),
                "dynamiclights", mods.get("dynamiclights"),
                "mythicbotany", mods.get("mythicbotany"), "libx", mods.get("libx"),
                "aiotbotania", mods.get("aiotbotania"), "sophisticatedcore", mods.get("sophisticatedcore"),
                "sophisticatedbackpacks", mods.get("sophisticatedbackpacks"));
    }

    private static Map<String, String> language(String id) {
        Map<String, String> result = new HashMap<>();
        if (id.equals("minecraft") || !id.matches("[a-z0-9_][a-z0-9_-]{0,63}")) return result;
        try {
            var file = ModList.get().getModFileById(id);
            if (file == null) return result;
            var path = file.getFile().findResource("assets", id, "lang", "zh_cn.json");
            if (!Files.isRegularFile(path) || Files.size(path) > 4194304) return result;
            try (var reader = Files.newBufferedReader(path)) {
                JsonParser.parseReader(reader).getAsJsonObject().entrySet().forEach(entry -> {
                    if (!entry.getValue().isJsonPrimitive()) return;
                    String label = entry.getValue().getAsString();
                    if (label.matches("[\\p{L}\\p{N} ·（）()_-]{1,48}")) result.put(entry.getKey(), label);
                });
            }
        } catch (Exception ignored) { /* Translation is optional for server-only distributions. */ }
        return result;
    }

    List<String> search(String text) {
        require(!text.isBlank() && text.length() <= 145, "无效查询");
        String q = text.toLowerCase(Locale.ROOT);
        return names.entrySet().stream()
                .filter(e -> e.getKey().contains(q) || e.getValue().toLowerCase(Locale.ROOT).contains(q)
                        || ALIASES.getOrDefault(e.getKey(), "").contains(q))
                .sorted(Comparator.comparingInt(e -> (e.getKey().equals(q) || e.getValue().equals(text)) ? 0 : e.getKey().length()))
                .limit(24).map(e -> e.getKey() + (e.getValue().isEmpty() ? "" : "（" + e.getValue() + "）")).toList();
    }

    List<String> mods() {
        List<String> result = new ArrayList<>();
        mods.forEach((name, version) -> {
            if (result.size() < 200) result.add(name + " " + version.substring(0, Math.min(32, version.length())));
        });
        return result;
    }

    static String shortId(ResourceLocation key) {
        if (key == null) return "";
        return key.getNamespace().equals("minecraft") ? key.getPath() : key.toString();
    }

    static String id(BlockState state) { return shortId(ForgeRegistries.BLOCKS.getKey(state.getBlock())); }
    static String id(Entity e) { return shortId(ForgeRegistries.ENTITY_TYPES.getKey(e.getType())); }
    static String id(ItemStack s) { return s.isEmpty() ? "" : shortId(ForgeRegistries.ITEMS.getKey(s.getItem())); }
    static boolean timber(String id) {
        return id.endsWith("_log") && TIMBER.contains(id.substring(0, id.length() - 4));
    }

    static boolean matches(ItemStack stack, String target) {
        if (stack.isEmpty()) return false;
        return switch (target) {
            case "logs" -> timber(id(stack)) && stack.is(ItemTags.LOGS);
            case "planks" -> stack.is(ItemTags.PLANKS) && !id(stack).contains(":");
            case "wooden_door", "door" -> stack.is(ItemTags.WOODEN_DOORS);
            default -> id(stack).equals(target);
        };
    }

    static boolean matches(BlockState state, String target) {
        return switch (target) {
            case "logs" -> state.is(BlockTags.LOGS) && timber(id(state));
            case "bed" -> state.is(BlockTags.BEDS);
            case "door" -> state.is(BlockTags.DOORS);
            case "wooden_door" -> state.is(BlockTags.WOODEN_DOORS);
            default -> id(state).equals(target);
        };
    }

    static boolean registered(String id) {
        ResourceLocation key = ResourceLocation.tryParse(id);
        return key != null && ForgeRegistries.ITEMS.containsKey(key);
    }

    static Item item(String name) {
        require(Rules.valid(name), "无效的物品标识");
        ResourceLocation key = ResourceLocation.tryParse(name);
        require(key != null && ForgeRegistries.ITEMS.containsKey(key), "服务器未注册这种物品");
        return ForgeRegistries.ITEMS.getValue(key);
    }

    static Map<String, Integer> inventory(Iterable<ItemStack> items) {
        Map<String, Integer> result = new LinkedHashMap<>();
        for (ItemStack s : items) if (!s.isEmpty()) result.merge(id(s), s.getCount(), Integer::sum);
        return result;
    }
}
