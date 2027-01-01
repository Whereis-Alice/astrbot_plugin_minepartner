package org.minepartner.forge;

import com.google.gson.JsonObject;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.EquipmentSlot;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.ai.attributes.Attribute;
import net.minecraft.world.entity.ai.attributes.AttributeModifier;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.entity.player.Inventory;
import net.minecraft.world.item.*;
import net.minecraft.world.item.enchantment.EnchantmentHelper;
import net.minecraft.world.item.enchantment.Enchantments;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraftforge.common.ToolActions;
import java.util.List;
import java.util.Map;
import java.util.function.Predicate;
import java.util.function.ToDoubleFunction;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

final class Equipment {
    private static final Map<EquipmentSlot, String> SLOTS = Map.of(EquipmentSlot.HEAD, "head",
            EquipmentSlot.CHEST, "torso", EquipmentSlot.LEGS, "legs", EquipmentSlot.FEET, "feet",
            EquipmentSlot.OFFHAND, "off-hand");
    private final ServerPlayer player;
    final Inventory inv;

    Equipment(ServerPlayer p) { player = p; inv = p.getInventory(); }

    Map<String, Integer> stock() { return inventory(inv.items); }
    int count(String item) {
        int result = 0;
        for (ItemStack s : inv.items) if (matches(s, item)) result += s.getCount();
        return result;
    }

    JsonObject snapshot() {
        JsonObject data = obj("hand", id(player.getMainHandItem()));
        SLOTS.forEach((slot, key) -> data.addProperty(key, id(player.getItemBySlot(slot))));
        return data;
    }

    int first(Predicate<ItemStack> test) {
        for (int i = 0; i < inv.items.size(); i++) if (test.test(inv.getItem(i))) return i;
        return -1;
    }

    int slot(String name) { return first(s -> matches(s, name)); }

    ItemStack select(int index) {
        require(index >= 0 && index < inv.items.size(), "背包里没有对应物品");
        if (index != inv.selected) {
            if (player.isUsingItem()) player.stopUsingItem();
            if (Inventory.isHotbarSlot(index)) inv.selected = index;
            else inv.pickSlot(index);
            inv.setChanged();
            player.resetAttackStrengthTicker();
        }
        return player.getMainHandItem();
    }

    ItemStack hold(String item) { return select(slot(item)); }

    int freeSlots() { return (int)inv.items.stream().filter(ItemStack::isEmpty).count(); }

    int limit(ItemStack stack) {
        return stack.isStackable() ? Math.min(stack.getMaxStackSize(), inv.getMaxStackSize()) : 1;
    }

    private boolean same(ItemStack a, ItemStack b) {
        return a.isStackable() && b.isStackable() && ItemStack.isSameItemSameTags(a, b);
    }

    private List<Packing.Move> packing() {
        return Packing.merge(inv.items, inv.selected, ItemStack::getCount, this::limit, this::same);
    }

    boolean mergeable() { return !packing().isEmpty(); }

    int compact() {
        require(!player.isUsingItem() && player.containerMenu == player.inventoryMenu
                && player.containerMenu.getCarried().isEmpty(), "正在使用物品或容器，稍后再整理");
        int free = freeSlots();
        var moves = packing();
        for (var move : moves) {
            var source = inv.getItem(move.from());
            var dest = inv.getItem(move.to());
            require(same(source, dest) && source.getCount() >= move.amount()
                    && limit(dest) - dest.getCount() >= move.amount(), "材料已变化");
            dest.grow(move.amount());
            source.shrink(move.amount());
            if (source.isEmpty()) inv.setItem(move.from(), ItemStack.EMPTY);
        }
        if (!moves.isEmpty()) {
            inv.setChanged();
            player.inventoryMenu.broadcastChanges();
        }
        return freeSlots() - free;
    }

    boolean fits(List<ItemStack> returns) {
        return Packing.fits(inv.items, returns, ItemStack::getCount, this::limit, this::same);
    }

    int storageSlot(ItemStack item) {
        int found = first(stack -> same(item, stack) && stack.getCount() < limit(stack));
        return found >= 0 ? found : inv.getFreeSlot();
    }

    // Move just one light, keeping the selected weapon/tool and any occupied offhand intact.
    String light(String name, boolean stow) {
        ItemStack old = player.getOffhandItem();
        if (!stow) {
            if (matches(old, name)) return "副手已拿着 " + name;
            require(old.isEmpty(), "副手已有其他物品，未替换");
            int source = slot(name);
            require(source >= 0, "背包里没有对应物品");
            player.setItemSlot(EquipmentSlot.OFFHAND, inv.removeItem(source, 1));
        } else {
            require(matches(old, name), "副手没有指定的照明物品");
            int dest = first(stack -> ItemStack.isSameItemSameTags(stack, old)
                    && stack.getCount() + old.getCount() <= stack.getMaxStackSize());
            if (dest < 0) dest = inv.getFreeSlot();
            require(dest >= 0, "请留一个空背包格");
            ItemStack stack = inv.getItem(dest);
            if (stack.isEmpty()) inv.setItem(dest, old);
            else stack.grow(old.getCount());
            player.setItemSlot(EquipmentSlot.OFFHAND, ItemStack.EMPTY);
        }
        inv.setChanged();
        return (stow ? "已收起副手的 " : "副手已拿着 ") + name;
    }

    int best(ToDoubleFunction<ItemStack> score) {
        int choice = -1;
        double high = -1;
        for (int i = 0; i < inv.items.size(); i++) {
            ItemStack stack = inv.getItem(i);
            if (stack.isEmpty()) continue;
            double value = score.applyAsDouble(stack);
            if (value > high || (value >= 0 && value == high && i == inv.selected)) {
                high = value;
                choice = i;
            }
        }
        return choice;
    }

    private static boolean durable(ItemStack s) {
        return !s.isDamageableItem() || s.getMaxDamage() - s.getDamageValue() > 1;
    }

    static boolean areaTool(ItemStack stack) {
        return !stack.isEmpty() && stack.hasTag() && Mining.areaTool(id(stack), stack.getTag().getBoolean("enabled"));
    }

    boolean hasTool(BlockState s) { return hasTool(s, ""); }

    boolean hasTool(BlockState s, String desired) {
        Mining.Silk policy = Mining.silk(id(s), desired);
        return (!s.requiresCorrectToolForDrops() && policy != Mining.Silk.REQUIRE) || toolSlot(s, policy) >= 0;
    }

    private int toolSlot(BlockState s, Mining.Silk policy) {
        return best(stack -> {
            if (!durable(stack) || areaTool(stack) || (s.requiresCorrectToolForDrops() && !stack.isCorrectToolForDrops(s))) return -1;
            double speed = stack.getDestroySpeed(s);
            if (speed <= 1 && !s.requiresCorrectToolForDrops()) return -1;
            return Mining.score(policy, stack.getEnchantmentLevel(Enchantments.SILK_TOUCH) > 0,
                    stack.getEnchantmentLevel(Enchantments.BLOCK_FORTUNE),
                    stack.getEnchantmentLevel(Enchantments.BLOCK_EFFICIENCY), speed);
        });
    }

    void tool(BlockState s, String desired) {
        var policy = Mining.silk(id(s), desired);
        int choice = toolSlot(s, policy);
        require(choice >= 0 || policy != Mining.Silk.REQUIRE, "采集原矿方块需要精准采集工具");
        require(choice >= 0 || !s.requiresCorrectToolForDrops(), policy == Mining.Silk.AVOID && hasTool(s)
                ? "只有精准采集工具" : "缺少合适的采掘工具");
        if (choice < 0 && inv.getFreeSlot() < 0) compact();
        if (choice < 0) choice = first(ItemStack::isEmpty);
        if (choice < 0) choice = first(stack -> !stack.isDamageableItem() && !areaTool(stack));
        if (choice < 0) choice = first(stack -> durable(stack) && !areaTool(stack));
        require(choice >= 0, "没有可用于单块采掘的工具或空手位置");
        select(choice);
    }

    private static double bonus(ItemStack stack, EquipmentSlot slot, Attribute attribute, double base) {
        double value = base;
        var attributes = stack.getAttributeModifiers(slot).get(attribute);
        for (var mod : attributes) if (mod.getOperation() == AttributeModifier.Operation.ADDITION) value += mod.getAmount();
        double after = value;
        for (var mod : attributes) if (mod.getOperation() == AttributeModifier.Operation.MULTIPLY_BASE) after += value * mod.getAmount();
        for (var mod : attributes) if (mod.getOperation() == AttributeModifier.Operation.MULTIPLY_TOTAL) after *= 1 + mod.getAmount();
        return after;
    }

    void weapon(LivingEntity target) {
        int choice = best(stack -> {
            if (!durable(stack)) return -1;
            double damage = bonus(stack, EquipmentSlot.MAINHAND, Attributes.ATTACK_DAMAGE, 1);
            if (damage <= 1) return -1;
            damage += EnchantmentHelper.getDamageBonus(stack, target.getMobType());
            double speed = bonus(stack, EquipmentSlot.MAINHAND, Attributes.ATTACK_SPEED, 4);
            return damage * Math.max(0.1, Math.min(2, speed));
        });
        if (choice >= 0) select(choice);
        else if (player.getMainHandItem().isDamageableItem() && inv.getFreeSlot() >= 0) select(inv.getFreeSlot());
    }

    private double protection(ItemStack stack, EquipmentSlot slot) {
        if (stack.isEmpty()) return 0;
        if (!durable(stack) || EnchantmentHelper.hasBindingCurse(stack)) return -1;
        if (slot == EquipmentSlot.OFFHAND) return stack.canPerformAction(ToolActions.SHIELD_BLOCK) ? 1 : -1;
        if (LivingEntity.getEquipmentSlotForItem(stack) != slot || stack.getCount() != 1) return -1;
        return bonus(stack, slot, Attributes.ARMOR, 0)
                + bonus(stack, slot, Attributes.ARMOR_TOUGHNESS, 0) * 0.3
                + stack.getEnchantmentLevel(Enchantments.ALL_DAMAGE_PROTECTION) * 0.55;
    }

    private int upgrade(EquipmentSlot slot) {
        ItemStack old = player.getItemBySlot(slot);
        if (EnchantmentHelper.hasBindingCurse(old) || (slot == EquipmentSlot.OFFHAND && !old.isEmpty())
                || !Backpacks.name(id(old)).isEmpty()) return -1;
        int i = best(s -> protection(s, slot));
        return i >= 0 && protection(inv.getItem(i), slot) > Math.max(0, protection(old, slot)) ? i : -1;
    }

    boolean hasUpgrade() { return SLOTS.keySet().stream().anyMatch(s -> upgrade(s) >= 0); }
    void upgradeAll() {
        for (var slot : SLOTS.keySet()) {
            int index = upgrade(slot);
            if (index >= 0) {
                ItemStack old = player.getItemBySlot(slot);
                player.setItemSlot(slot, inv.getItem(index));
                inv.setItem(index, old);
            }
        }
        inv.setChanged();
    }

    boolean hasAxe() {
        return first(s -> !s.isEmpty() && s.canPerformAction(ToolActions.AXE_DIG) && !areaTool(s) && durable(s)) >= 0;
    }

    private boolean stoneTools() {
        return count("cobblestone") + count("blackstone") + count("cobbled_deepslate") >= 3;
    }

    String axe() { return stoneTools() ? "stone_axe" : "wooden_axe"; }

    JsonObject nextTool() {
        if (first(s -> s.canPerformAction(ToolActions.PICKAXE_DIG) && !areaTool(s) && durable(s)) < 0) {
            String next = stoneTools() ? "stone_pickaxe" : "wooden_pickaxe";
            return obj("item", next, "fresh", count(next) > 0);
        }
        if (!hasTool(net.minecraft.world.level.block.Blocks.IRON_ORE.defaultBlockState()))
            return obj("item", "stone_pickaxe", "fresh", count("stone_pickaxe") > 0);
        if (!hasAxe() && count("logs") + count("planks") > 0)
            return obj("item", axe(), "fresh", count(axe()) > 0);
        return null;
    }

    boolean safeFood(ItemStack s) {
        var food = s.getFoodProperties(player);
        return food != null && food.getNutrition() > 0 && food.getEffects().isEmpty() &&
                !s.is(Items.CHORUS_FRUIT) && !s.is(Items.ROTTEN_FLESH) && !s.is(Items.SPIDER_EYE)
                && !s.is(Items.PUFFERFISH) && !s.is(Items.SUSPICIOUS_STEW);
    }

    int foodCount() {
        return inv.items.stream().filter(this::safeFood).mapToInt(ItemStack::getCount).sum();
    }

    boolean eat() {
        if (!player.canEat(false)) return false;
        int choice = best(s -> {
            var food = s.getFoodProperties(player);
            if (!safeFood(s)) return -1;
            return Math.min(20 - player.getFoodData().getFoodLevel(), food.getNutrition()) + food.getSaturationModifier();
        });
        if (choice < 0) return false;
        ItemStack stack = select(choice);
        return player.gameMode.useItem(player, player.serverLevel(), stack, InteractionHand.MAIN_HAND).consumesAction();
    }
}
