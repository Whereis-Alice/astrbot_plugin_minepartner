package org.minepartner.forge;

import com.google.gson.JsonObject;
import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.inventory.AbstractContainerMenu;
import net.minecraft.world.inventory.ClickType;
import net.minecraft.world.inventory.CraftingMenu;
import net.minecraft.world.inventory.CraftingContainer;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.*;
import net.minecraftforge.common.crafting.IShapedRecipe;
import java.util.*;
import java.util.stream.IntStream;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

final class Recipes {
    record Plan(CraftingRecipe recipe, int makes, int size, int width, int[] slots,
                Map<String, Integer> needs, Map<String, Integer> missing) {
        int score() {
            int cost = missing.values().stream().mapToInt(Integer::intValue).sum() * 20 + size;
            for (String key : missing.keySet()) {
                if (key.endsWith("_block") || key.startsWith("stripped_") || key.endsWith("_wood")) cost += 20;
                if (key.endsWith("_double_flower") || key.endsWith("_slab")) cost += 10;
            }
            return cost;
        }
    }

    final Botany botany = new Botany();
    final Survey survey;
    final Equipment gear;
    final ServerPlayer p;
    private final Map<String, List<CraftingRecipe>> byItem = new HashMap<>();

    Recipes(Survey survey, Equipment gear) {
        this.survey = survey;
        this.gear = gear;
        p = survey.player;
        reload();
    }

    void reload() {
        byItem.clear();
        botany.reload(p.serverLevel());
        for (CraftingRecipe recipe : p.serverLevel().getRecipeManager().getAllRecipesFor(RecipeType.CRAFTING)) {
            try {
                ItemStack out = recipe.getResultItem(p.level().registryAccess());
                if (out.isEmpty() || recipe.isSpecial() || recipe.getIngredients().isEmpty() ||
                        recipe.getIngredients().size() > 9 || !recipe.canCraftInDimensions(3, 3)) continue;
                byItem.computeIfAbsent(id(out), ignored -> new ArrayList<>()).add(recipe);
                if (matches(out, "planks")) byItem.computeIfAbsent("planks", ignored -> new ArrayList<>()).add(recipe);
            } catch (RuntimeException ignored) { /* Dynamic client previews need an actual crafting grid. */ }
        }
    }

    private String preferred(Ingredient ingredient) {
        String first = "";
        for (ItemStack s : ingredient.getItems()) {
            String name = id(s);
            if (name.isEmpty()) continue;
            if (first.isEmpty()) first = name;
            if (gear.count(name) > 0) return name;
            if (timber(name) && survey.recall(name) != null) return name;
            if (name.endsWith("_planks") && !name.contains(":")) {
                String log = name.replace("_planks", "_log");
                if (gear.count(log) > 0 || survey.recall(log) != null) return name;
            }
            if (name.equals("cobblestone") || name.equals("oak_planks") || name.equals("oak_log")) first = name;
        }
        return first;
    }

    Plan plan(CraftingRecipe recipe) {
        var ingredients = recipe.getIngredients();
        int size = recipe.canCraftInDimensions(2, 2) ? 2 : 3;
        int width = recipe instanceof IShapedRecipe<?> shaped ? shaped.getRecipeWidth() : size;
        if (width < 1 || width > size || ingredients.size() > size * width) return null;
        int[][] choices = new int[ingredients.size()][];
        int[] counts = gear.inv.items.stream().mapToInt(ItemStack::getCount).toArray();
        for (int i = 0; i < choices.length; i++) {
            Ingredient in = ingredients.get(i);
            choices[i] = in.isEmpty() ? new int[0] : IntStream.range(0, counts.length)
                    .filter(slot -> counts[slot] > 0 && in.test(gear.inv.getItem(slot))
                            && !gear.inv.getItem(slot).isEnchanted() && !gear.inv.getItem(slot).hasCustomHoverName())
                    .toArray();
        }
        int[] slots = Allocation.assign(choices, counts);
        Map<String, Integer> needs = new LinkedHashMap<>(), missing = new LinkedHashMap<>();
        for (int i = 0; i < slots.length; i++) {
            Ingredient input = ingredients.get(i);
            if (input.isEmpty()) continue;
            String name = slots[i] >= 0 ? id(gear.inv.getItem(slots[i])) : preferred(input);
            if (name.isEmpty()) return null;
            if (slots[i] < 0) missing.merge(name, 1, Integer::sum);
            needs.merge(name, 1, Integer::sum);
        }
        if (needs.isEmpty()) return null;
        return new Plan(recipe, recipe.getResultItem(p.level().registryAccess()).getCount(), size, width, slots, needs, missing);
    }

    List<Plan> plans(String item) {
        return byItem.getOrDefault(item, List.of()).stream().limit(96).map(this::plan)
                .filter(Objects::nonNull).sorted(Comparator.comparingInt(Plan::score)).toList();
    }

    Plan best(String item) {
        var choices = plans(item);
        if (choices.isEmpty()) return null;
        for (Plan plan : choices) {
            if (plan.missing.isEmpty()) return plan;
        }
        if (item.equals("planks")) {
            for (Plan plan : choices) {
                if (plan.missing.keySet().stream().anyMatch(k -> timber(k) && survey.recall(k) != null)) return plan;
            }
        }
        return choices.get(0);
    }

    Object query(String item, int n, boolean needs) {
        String input = Rules.daisyInput(item);
        String special = botany.guide(item);
        if (!special.isEmpty()) {
            var ordinary = best(item);
            if (ordinary != null) special += " 另有普通配方，每次使用 " + String.join("、",
                    ordinary.needs.entrySet().stream().map(e -> e.getKey() + " ×" + e.getValue()).toList())
                    + " 得到 " + ordinary.makes + "。";
            return obj("guide", special);
        }
        if (!input.isEmpty()) {
            Catalog.item(item);
            BlockPos flower = survey.nearest("botania:pure_daisy");
            var ordinary = best(item);
            String alternative = ordinary == null ? "" : " 另有普通配方，每次使用 " +
                    String.join("、", ordinary.needs.entrySet().stream().map(e -> e.getKey() + " ×" + e.getValue()).toList())
                    + " 得到 " + ordinary.makes + "，用 craft 直接合成。";
            return obj("guide", "白雏菊转化 · " + input + " ×" + n + " → " + item + " ×" + n
                    + "，背包有原料 " + gear.count(input) + "，"
                    + (flower == null ? "附近未见白雏菊" : "白雏菊 " + Survey.xyz(flower))
                    + "。需要同高度的空位、支撑面和合适工具，使用 obtain 等待转化并回收。" + alternative);
        }
        List<Plan> choices = plans(item);
        if (choices.isEmpty()) {
            if (item.contains(":")) Catalog.item(item);
            return obj("guide", "没有找到可用的普通合成配方。可能需要专用设施、特殊机制或采集。");
        }
        if (!needs) {
            return choices.stream().limit(6).map(c -> obj("table", c.size == 3, "makes", c.makes,
                    "needs", c.needs.entrySet().stream().map(e -> List.of(e.getKey(), e.getValue())).toList())).toList();
        }
        Plan pick = choices.get(0);
        int times = 1 + (n - 1) / pick.makes;
        Map<String, Long> shortage = new LinkedHashMap<>();
        pick.needs.forEach((k, count) -> {
            long missing = (long) count * times - gear.count(k);
            if (missing > 0) shortage.put(k, missing);
        });
        var table = pick.size == 3 ? survey.nearest("crafting_table") : null;
        return obj("summary", List.of(List.of(item, (long) times * pick.makes)), "table", pick.size == 3,
                "station", table == null ? null : Survey.xyz(table), "missing", shortage,
                "ready", pick.missing.isEmpty() && shortage.isEmpty() && (pick.size == 2 || table != null));
    }

    static int menuIndex(AbstractContainerMenu menu, ServerPlayer player, int inventoryIndex) {
        for (var slot : menu.slots)
            if (slot.container == player.getInventory() && slot.getSlotIndex() == inventoryIndex) return slot.index;
        throw fail("工作台槽位不匹配");
    }

    static void moveOne(AbstractContainerMenu menu, ServerPlayer p, int from, int to) {
        require(menu.getCarried().isEmpty() && menu.getSlot(from).hasItem(), "材料已变化");
        menu.clicked(from, 0, ClickType.PICKUP, p);
        menu.clicked(to, 1, ClickType.PICKUP, p);
        if (!menu.getCarried().isEmpty()) menu.clicked(from, 0, ClickType.PICKUP, p);
        require(menu.getCarried().isEmpty(), "未确认材料放置");
    }

    /** A single real result-slot take, including Forge's remaining items, advancements and crafting hooks. */
    int craft(Plan plan, String expected) {
        AbstractContainerMenu menu = p.containerMenu;
        boolean useTable = plan.size == 3;
        require((useTable ? menu instanceof CraftingMenu : menu == p.inventoryMenu)
                && menu.stillValid(p) && menu.getCarried().isEmpty(), "工作台不可用");
        int before = gear.count(expected);
        try {
            for (int i = 1; i <= plan.size * plan.size; i++) require(!menu.getSlot(i).hasItem(), "合成格已占用");
            for (int i = 0; i < plan.slots.length; i++) {
                if (plan.slots[i] < 0) continue;
                int dest = 1 + (i / plan.width) * plan.size + i % plan.width;
                int source = menuIndex(menu, p, plan.slots[i]);
                require(plan.recipe.getIngredients().get(i).test(menu.getSlot(source).getItem()), "材料已变化");
                moveOne(menu, p, source, dest);
            }
            ItemStack out = menu.getSlot(0).getItem();
            require(matches(out, expected) && out.getCount() == plan.makes, "配方结果与预期不符");
            var grid = (CraftingContainer)menu.getSlot(1).container;
            var returns = new ArrayList<ItemStack>();
            returns.add(out);
            returns.addAll(p.serverLevel().getRecipeManager().getRemainingItemsFor(RecipeType.CRAFTING, grid, p.level()));
            require(gear.fits(returns), "背包没有空间容纳成品和返还材料");
            menu.clicked(0, 0, ClickType.PICKUP, p);
            require(matches(menu.getCarried(), expected), "未确认合成");
            while (!menu.getCarried().isEmpty()) {
                int dest = gear.storageSlot(menu.getCarried());
                require(dest >= 0, "背包没有空间容纳成品和返还材料");
                int held = menu.getCarried().getCount();
                menu.clicked(menuIndex(menu, p, dest), 0, ClickType.PICKUP, p);
                require(menu.getCarried().getCount() < held, "未确认合成");
            }
        } finally {
            if (menu != p.inventoryMenu) p.closeContainer();
            else menu.removed(p);
        }
        int made = gear.count(expected) - before;
        require(made == plan.makes, "未确认合成");
        return made;
    }
}
