package org.minepartner.forge;

import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.item.ItemStack;
import net.minecraftforge.common.capabilities.Capability;
import net.minecraftforge.fml.ModList;
import net.minecraftforge.items.IItemHandler;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.IntFunction;

import static org.minepartner.forge.Json.*;

/** Inspect one carried pack on demand. Never follow a link, open a menu or walk nested packs. */
final class Backpacks {
    private static final Map<String, String> TYPES = Map.of(
            "backpack", "精妙背包", "copper_backpack", "铜制背包", "iron_backpack", "铁制背包",
            "gold_backpack", "金制背包", "diamond_backpack", "钻石背包", "netherite_backpack", "下界合金背包");
    private static final String PREFIX = "sophisticatedbackpacks:";
    private record Pack(String label, ItemStack stack) {}

    static String name(String id) {
        return id.startsWith(PREFIX) ? TYPES.getOrDefault(id.substring(PREFIX.length()), "") : "";
    }

    private static void find(List<Pack> packs, String where, int size, IntFunction<ItemStack> slots) {
        for (int i = 0; i < size; i++) {
            ItemStack stack = slots.apply(i);
            String label = name(Catalog.id(stack));
            if (!label.isEmpty()) packs.add(new Pack(where + (i + 1) + " · " + label, stack));
        }
    }

    static String query(ServerPlayer player, Curios curios, int index, int page) {
        if (!ModList.get().isLoaded("sophisticatedbackpacks")) return "本服未加载精妙背包。";
        List<Pack> packs = new ArrayList<>();
        String note = "";
        if (ModList.get().isLoaded("curios")) {
            try {
                IItemHandler worn = curios.slots(player);
                if (worn == null) note = "饰品栏暂不可读。";
                else {
                    int size = worn.getSlots();
                    find(packs, "饰品栏", Math.min(64, size), worn::getStackInSlot);
                    if (size > 64) note = "仅检查前 64 个饰品位。";
                }
            } catch (RuntimeException | LinkageError ex) { note = "饰品栏未全部检查。"; }
        }
        var inv = player.getInventory();
        find(packs, "护甲栏", inv.armor.size(), inv.armor::get);
        find(packs, "副手", inv.offhand.size(), inv.offhand::get);
        find(packs, "物品栏", inv.items.size(), inv.items::get);
        if (packs.isEmpty()) return note + "在可读的随身物品中没找到精妙背包。";
        require(index > 0 && index <= packs.size() && page > 0, "没有这个背包或页码");
        Pack pack = packs.get(index - 1);
        String header = "精妙背包 " + index + "/" + packs.size() + " · " + pack.label + "。";
        if (packs.size() > 1) note += "可用 backpacks 编号 查看其他包。";
        return header + note + read(pack.stack, index, page);
    }

    private static String read(ItemStack stack, int index, int page) {
        // The generic automation handler may include upgrades and nested inventories. Use the
        // public wrapper for the pack's own inventory and reject unknown API versions.
        try {
            String root = "net.p3pp3rf1y.sophisticated";
            var role = Class.forName(root + "backpacks.backpack.BackpackItem")
                    .getMethod("getLinkedStorageEndpointRole", ItemStack.class).invoke(null, stack);
            if (!(role instanceof Optional<?> endpoint)) return "无法核实链接状态，已跳过。";
            if (endpoint.isPresent()) return "这是链接背包，已跳过共享库存。";
            var cap = (Capability<?>)Class.forName(root + "backpacks.api.CapabilityBackpackWrapper")
                    .getMethod("getCapabilityInstance").invoke(null);
            Object wrapper = stack.getCapability(cap).resolve().orElse(null);
            if (wrapper == null) return "背包接口暂不可用。";
            Class<?> api = Class.forName(root + "core.api.IStorageWrapper");
            var uuid = (Optional<?>)api.getMethod("getContentsUuid").invoke(wrapper);
            if (uuid.isEmpty()) return "背包尚无独立库存，未打开或初始化。";
            var slots = (IItemHandler)api.getMethod("getInventoryHandler").invoke(wrapper);
            int size = slots.getSlots();
            if (size < 0 || size > 512) return "背包容量超出当前可核对的范围。";
            Map<String, Long> counts = new LinkedHashMap<>();
            for (int i = 0; i < size; i++) {
                ItemStack entry = slots.getStackInSlot(i);
                if (!entry.isEmpty()) counts.merge(Catalog.id(entry), (long)entry.getCount(), Long::sum);
            }
            return describe(counts, index, page);
        } catch (ReflectiveOperationException | LinkageError | RuntimeException ex) {
            return "未能核对包内物品，请检查精妙背包和精妙核心版本。";
        }
    }

    static String describe(Map<String, Long> counts, int index, int page) {
        if (counts.isEmpty()) return "包内没有物品。";
        List<StringBuilder> pages = new ArrayList<>();
        StringBuilder current = new StringBuilder();
        pages.add(current);
        for (var e : counts.entrySet()) {
            String part = e.getKey() + " ×" + e.getValue();
            if (current.length() > 0 && current.length() + part.length() + 1 > 620) {
                current = new StringBuilder();
                pages.add(current);
            }
            if (!current.isEmpty()) current.append("、");
            current.append(part);
        }
        if (page < 1 || page > pages.size()) return "本包共 " + pages.size() + " 页，请重新选择。";
        String more = page < pages.size() ? "。下一页用 backpacks " + index + " " + (page + 1) : "";
        return "只读清单 " + page + "/" + pages.size() + " · " + pages.get(page - 1) + more;
    }

    private Backpacks() {}
}
