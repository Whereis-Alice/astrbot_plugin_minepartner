package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.world.inventory.CraftingMenu;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.RecipeType;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import java.util.*;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Re-plan after each successful inventory change. At most one physical work operation per tick. */
final class Provision {
    private static final Map<String, String> COOK = Map.ofEntries(
            Map.entry("iron_ingot", "raw_iron"), Map.entry("gold_ingot", "raw_gold"),
            Map.entry("copper_ingot", "raw_copper"), Map.entry("glass", "sand"), Map.entry("stone", "cobblestone"),
            Map.entry("botania:elementium_ingot", "mythicbotany:raw_elementium"),
            Map.entry("cooked_beef", "beef"), Map.entry("cooked_chicken", "chicken"),
            Map.entry("cooked_rabbit", "rabbit"), Map.entry("cooked_mutton", "mutton"),
            Map.entry("cooked_cod", "cod"), Map.entry("cooked_salmon", "salmon"),
            Map.entry("cooked_porkchop", "porkchop"), Map.entry("baked_potato", "potato"));
    private final Fieldwork work;
    private final Equipment gear;
    private final Recipes recipes;
    private final Survey survey;
    private final Set<String> active = new HashSet<>();
    private Daisy daisy;
    private Smelting furnace;
    private String gathering, harvesting;
    private int oldCount;
    private String mode;
    private boolean bench;
    private BlockPos stationSite;
    private BlockPos berry;

    Provision(Fieldwork work, Recipes recipes) {
        this.work = work;
        gear = work.gear;
        survey = work.survey;
        this.recipes = recipes;
    }

    boolean busy() { return daisy != null || furnace != null || gathering != null; }

    boolean tick() {
        if (daisy != null) {
            if (daisy.tick()) daisy = null;
            return true;
        }
        if (furnace != null) {
            if (furnace.tick()) furnace = null;
            return true;
        }
        if (gathering != null) {
            if (harvesting != null) {
                if (work.gather(harvesting, false, gathering)) harvesting = null;
            } else {
                require(gear.count(gathering) > oldCount, "未确认采集产物入包，请检查工具与掉落物");
                gathering = null;
            }
            return true;
        }
        return false;
    }

    boolean provide(String item, int target, String mode, boolean bench) {
        if (gear.inv.getFreeSlot() < 0 && gear.mergeable()) gear.compact();
        this.mode = mode;
        this.bench = bench || mode.equals("obtain");
        active.clear();
        return ensure(item, target);
    }

    private boolean ensure(String item, int target) {
        if (gear.count(item) >= target) return true;
        require(active.size() < 12 && active.add(item), "配方存在循环或缺少前置材料");
        require(target > 0 && target <= 999999999, "无效数量");
        if (item.contains(":")) Catalog.item(item);
        boolean auto = mode.equals("obtain");
        if (auto && item.equals("sweet_berries")) return gatherBerries();
        if (!mode.equals("craft") && !Rules.daisyInput(item).isEmpty()) {
            var direct = recipes.best(item);
            if (direct == null || !direct.missing().isEmpty()) return flower(item, target, auto);
        }
        boolean raw = item.equals("logs") || timber(item) || Rules.mystical(item) ||
                Terrain.SOIL.contains(item) || item.endsWith("_ore") ||
                (Mining.SOURCE.containsKey(item) && registered(Mining.SOURCE.get(item)));
        if (auto && raw && !item.equals("stone")) return collect(item);
        var plan = recipes.best(item);
        if (auto && COOK.containsKey(item) && registered(COOK.get(item)) && (plan == null || !plan.missing().isEmpty())) {
            return cook(COOK.get(item), item, true);
        }
        if (!recipes.botany.guide(item).isEmpty() && (plan == null || !plan.missing().isEmpty()))
            throw fail("需要植物魔法专用设施，请查配方后由玩家投料");
        if (plan == null) {
            if (auto && !Block.byItem(Catalog.item(item)).equals(Blocks.AIR)) return collect(item);
            throw fail("未找到可执行的普通合成配方");
        }
        if (!plan.missing().isEmpty()) {
            require(!mode.equals("craft"), "背包缺少直接合成材料");
            var input = plan.missing().entrySet().iterator().next();
            return ensure(input.getKey(), gear.count(input.getKey()) + input.getValue());
        }
        if (plan.size() == 3) {
            BlockPos table = station("crafting_table");
            if (table == null || !work.approach(table, false)) return false;
            work.hands.activate(table, true);
            require(work.player.containerMenu instanceof CraftingMenu, "工作台未打开");
            // Selecting an empty hand may move hotbar stacks. Resolve the real recipe slots again.
            plan = recipes.plan(plan.recipe());
            require(plan != null && plan.missing().isEmpty(), "材料已变化");
        }
        recipes.craft(plan, item);
        work.hands.notice.accept("已合成 " + item + " ×" + plan.makes());
        return false;
    }

    private BlockPos station(String key) {
        BlockPos pos = survey.nearest(key);
        if (pos != null) {
            stationSite = null;
            return pos;
        }
        if (!survey.warmed()) return null;
        require(bench && work.rules.build, key.equals("furnace") ? "附近没有熔炉" : "附近没有工作台");
        if (!ensure(key, 1)) return null;
        // Keep the chosen destination fixed while walking, then validate it again at arm's reach.
        if (stationSite == null || !work.stationSite(stationSite)) stationSite = work.safeSite();
        if (!work.place(stationSite, key, Hands.Site.WILD)) return null;
        survey.remember(stationSite, key);
        stationSite = null;
        return null;
    }

    private boolean collect(String item) {
        require(work.rules.dig, "已关闭采掘");
        String source = Mining.SOURCE.getOrDefault(item, item);
        if (!prepareTool(source, item)) return false;
        gathering = item;
        harvesting = source;
        oldCount = gear.count(item);
        return false;
    }

    private boolean gatherBerries() {
        require(work.rules.dig && work.rules.interact, "采摘浆果需要采集和交互权限");
        if (berry == null) berry = survey.berries();
        if (berry == null && !survey.warmed()) return false;
        require(berry != null && survey.ripe(berry), "附近没有可采摘的成熟野生甜浆果");
        if (!work.approach(berry, false)) return false;
        require(survey.ripe(berry) && gear.fits(List.of(new ItemStack(net.minecraft.world.item.Items.SWEET_BERRIES, 3))),
                "采摘浆果需要背包空间");
        oldCount = gear.count("sweet_berries");
        work.hands.activate(berry, true);
        var after = work.world.state(berry);
        require(after.is(Blocks.SWEET_BERRY_BUSH)
                && after.getValue(net.minecraft.world.level.block.SweetBerryBushBlock.AGE) < 2, "未确认浆果采摘");
        gathering = "sweet_berries";
        work.awaitPickup(berry, gathering);
        berry = null;
        return false;
    }

    boolean prepareGather(String source) {
        mode = "obtain";
        bench = true;
        active.clear();
        return prepareTool(source, Mining.rawDrop(source));
    }

    private boolean prepareTool(String source, String desired) {
        // Do not start an axe -> logs -> axe cycle, or spend the last wood on a
        // bench we cannot place. Accept a few hand cuts to bootstrap a new life.
        if ((source.equals("logs") || timber(source)) && !gear.hasAxe()
                && (active.isEmpty() || (active.size() == 1 && active.contains(source))) && gear.freeSlots() > 0) {
            boolean table = survey.nearest("crafting_table") != null;
            int planks = (gear.count("stick") >= 2 ? 0 : 2) + (gear.axe().equals("wooden_axe") ? 3 : 0);
            if (!table && gear.count("crafting_table") == 0) planks += 4;
            if (gear.count("planks") + gear.count("logs") * 4 >= planks) {
                if (!table) {
                    if (!work.rules.build || Shelter.indoors(work.world, work.world.feet(work.player))) return true;
                    try { stationSite = work.safeSite(); }
                    catch (Refused unavailable) { return true; } // An optional axe should not stop a hand cut.
                }
                return ensure(gear.axe(), gear.count(gear.axe()) + 1);
            }
        }
        if (source.equals("stone") || source.equals("deepslate") || source.endsWith("_ore")) {
            var state = Block.byItem(Catalog.item(source)).defaultBlockState();
            if (gear.hasTool(state, desired)) return true;
            require(Mining.silk(source, desired) != Mining.Silk.REQUIRE, "采集原矿方块需要精准采集工具");
            String needed = List.of("wooden_pickaxe", "stone_pickaxe", "iron_pickaxe", "diamond_pickaxe").stream()
                    .filter(key -> new ItemStack(Catalog.item(key)).isCorrectToolForDrops(state))
                    .findFirst().orElseThrow(() -> fail("需要更高等级或专用采掘工具"));
            // A nearly broken or silk-touch-only pick cannot satisfy a request for raw drops.
            if (!ensure(needed, gear.count(needed) + 1)) return false;
            require(gear.hasTool(state, desired), "缺少合适的采掘工具");
        }
        return true;
    }

    private boolean flower(String output, int target, boolean auto) {
        require(work.rules.build && work.rules.dig, "白雏菊转化需要建造和采掘权限");
        String source = Rules.daisyInput(output);
        BlockPos flower = survey.nearest("botania:pure_daisy");
        if (flower == null && !survey.warmed()) return false;
        require(flower != null, "附近未见白雏菊，请先放置白雏菊");
        int amount = Math.min(8, Math.min(target - gear.count(output), work.rules.blocks / 2));
        require(amount > 0, "已达到本次方块预算");
        if (gear.count(source) < amount) {
            require(auto, "背包缺少白雏菊转化原料");
            if (!ensure(source, amount)) return false;
        }
        var state = Block.byItem(Catalog.item(output)).defaultBlockState();
        if (!gear.hasTool(state)) {
            require(auto, "缺少合适的采掘工具");
            if (!ensure("wooden_pickaxe", 1)) return false;
            require(gear.hasTool(state), "缺少合适的采掘工具");
        }
        if (!work.approach(flower, false)) return false;
        daisy = new Daisy(work, output, flower, amount);
        return false;
    }

    boolean smelt(String input) {
        mode = "craft";
        bench = false;
        active.clear();
        return cook(input, "", false);
    }

    private boolean cook(String input, String output, boolean auto) {
        require(work.rules.interact, "已关闭物品交互");
        if (!auto) require(gear.count(input) > 0, "缺少熔炼原料");
        if (!ensure(input, 1)) return false;
        ItemStack raw = gear.inv.getItem(gear.slot(input));
        var level = work.world.level;
        var recipe = level.getRecipeManager().getRecipeFor(RecipeType.SMELTING,
                new net.minecraft.world.SimpleContainer(raw.copyWithCount(1)), level)
                .orElseThrow(() -> fail("没有对应的熔炉配方"));
        ItemStack result = recipe.getResultItem(level.registryAccess());
        String real = id(result);
        require(!result.isEmpty() && result.getCount() == 1 && (output.isEmpty() || output.equals(real)),
                "没有对应的熔炉配方");
        BlockPos pos = station("furnace");
        if (pos == null || !work.approach(pos, false)) return false;
        var attempt = new Smelting(work, pos, input, result);
        int missing = attempt.load(recipe.getCookingTime());
        if (missing > 0) {
            require(auto, "缺少燃料");
            ensure("planks", gear.count("planks") + 1);
            return false;
        }
        furnace = attempt;
        return false;
    }
}
