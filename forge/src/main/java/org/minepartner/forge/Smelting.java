package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.world.inventory.ClickType;
import net.minecraft.world.inventory.FurnaceMenu;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.RecipeType;
import net.minecraftforge.common.ForgeHooks;
import net.minecraft.world.level.block.entity.AbstractFurnaceBlockEntity;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** One input at a time, ordinary furnace UI. Never take existing contents or clear someone else's furnace. */
final class Smelting {
    private final Fieldwork work;
    private final BlockPos pos;
    private final String input;
    private final String output;
    private final ItemStack expected;
    private final int started;
    private FurnaceMenu menu;
    private int held;
    private final Map<Integer, ItemStack> stock = new HashMap<>();
    private FuelPlan fuel;
    private int timeout;
    private ItemStack placed;
    private ItemStack queued;

    Smelting(Fieldwork work, BlockPos pos, String input, ItemStack output) {
        this.work = work;
        this.pos = pos;
        this.input = input;
        this.output = id(output);
        this.expected = output.copy();
        started = work.player.tickCount;
    }

    /** Return missing burn ticks, leaving all slots empty on shortage. */
    int load(int cookingTicks) {
        var p = work.player;
        var gear = work.gear;
        work.hands.activate(pos, true);
        require(p.containerMenu instanceof FurnaceMenu, "熔炉未打开");
        menu = (FurnaceMenu)p.containerMenu;
        require(!menu.getSlot(0).hasItem() && !menu.getSlot(1).hasItem() && !menu.getSlot(2).hasItem(),
                "熔炉已有物品，保留现场");
        var furnace = work.world.level.getBlockEntity(pos);
        require(furnace instanceof AbstractFurnaceBlockEntity, "熔炉已变化");
        int remaining = furnace.saveWithoutMetadata().getInt("BurnTime");
        int source = gear.slot(input);
        require(source >= 0 && (gear.inv.getItem(source).getCount() == 1 ||
                gear.fits(List.of(expected))), "缺少原料或背包空格");
        List<FuelPlan.Stack> available = new ArrayList<>();
        for (var name : List.of("coal", "charcoal", "planks", "logs", "stick")) {
            for (int i = 0; i < gear.inv.items.size(); i++) {
                ItemStack stack = gear.inv.getItem(i);
                if (!matches(stack, name)) continue;
                int burn = ForgeHooks.getBurnTime(stack, RecipeType.SMELTING);
                if (burn <= 0) continue;
                stock.put(i, stack.copy());
                available.add(new FuelPlan.Stack(i, stack.getCount(), burn));
            }
        }
        require(cookingTicks > 0, "熔炉配方耗时无效");
        fuel = FuelPlan.forInput(cookingTicks, remaining, source, available);
        if (fuel.missingTicks() > 0) {
            p.closeContainer();
            return fuel.missingTicks();
        }
        timeout = Math.max(1600, Math.min(18000, cookingTicks + 400));
        held = gear.count(output);
        placed = gear.inv.getItem(source).copyWithCount(1);
        Recipes.moveOne(menu, p, Recipes.menuIndex(menu, p, source), 0);
        require(ItemStack.matches(menu.getSlot(0).getItem(), placed), "未确认材料放置");
        refill();
        return 0;
    }

    private void refill() {
        var p = work.player;
        ItemStack current = menu.getSlot(1).getItem();
        if (!current.isEmpty()) {
            require(queued != null && ItemStack.matches(current, queued), "熔炉燃料已变化，保留现场");
            return;
        }
        queued = null;
        if (fuel.slots().isEmpty()) {
            require(menu.isLit(), "缺少燃料");
            return;
        }
        // Refill the moment the preceding piece ignites. Waiting for the fire to go out loses progress.
        int slot = fuel.slots().removeFirst();
        var stack = work.gear.inv.getItem(slot);
        require(ItemStack.isSameItemSameTags(stock.get(slot), stack)
                && ForgeHooks.getBurnTime(stack, RecipeType.SMELTING) > 0, "背包燃料已变化，保留现场");
        queued = stack.copyWithCount(1);
        Recipes.moveOne(menu, p, Recipes.menuIndex(menu, p, slot), 1);
        require(ItemStack.matches(menu.getSlot(1).getItem(), queued), "未确认燃料放置");
    }

    boolean tick() {
        var p = work.player;
        var gear = work.gear;
        require(p.tickCount - started < timeout, "熔炉等待超时，保留现场");
        require(p.containerMenu == menu && menu.stillValid(p), "熔炉交互已中断");
        if (menu.getSlot(2).hasItem()) {
            var result = menu.getSlot(2).getItem();
            require(ItemStack.matches(result, expected) && !menu.getSlot(0).hasItem(),
                    "熔炉产物已变化，保留现场");
            menu.clicked(2, 0, ClickType.QUICK_MOVE, p);
            p.closeContainer();
            require(gear.count(output) == held + 1, "未确认熔炉产物入包");
            return true;
        }
        require(ItemStack.matches(menu.getSlot(0).getItem(), placed), "熔炉原料已变化，保留现场");
        refill();
        return false;
    }
}
