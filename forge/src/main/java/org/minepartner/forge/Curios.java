package org.minepartner.forge;

import com.google.gson.JsonObject;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.LivingEntity;
import net.minecraftforge.common.util.LazyOptional;
import net.minecraftforge.fml.ModList;
import net.minecraftforge.items.IItemHandler;
import java.lang.reflect.Method;

/** Optional Curios 5 public API. No class loading dependency when Curios is absent. */
final class Curios {
    private Method inventory, equipped;

    Curios() {
        if (!ModList.get().isLoaded("curios")) return;
        try {
            String api = "top.theillusivec4.curios.api.";
            inventory = Class.forName(api + "CuriosApi").getMethod("getCuriosInventory", LivingEntity.class);
            equipped = Class.forName(api + "type.capability.ICuriosItemHandler").getMethod("getEquippedCurios");
        } catch (ReflectiveOperationException | LinkageError ignored) { inventory = null; }
    }

    IItemHandler slots(ServerPlayer player) {
        if (inventory == null || equipped == null) return null;
        try {
            var optional = (LazyOptional<?>)inventory.invoke(null, player);
            var resolved = optional.resolve();
            if (resolved.isEmpty()) return null;
            return (IItemHandler)equipped.invoke(resolved.get());
        } catch (ReflectiveOperationException | LinkageError | RuntimeException ignored) {
            return null;
        }
    }

    void append(ServerPlayer player, JsonObject out) {
        try {
            var slots = slots(player);
            if (slots == null) return;
            for (int i = 0; i < Math.min(slots.getSlots(), 24); i++) {
                var stack = slots.getStackInSlot(i);
                if (!stack.isEmpty()) out.addProperty("curios-" + (i + 1), Catalog.id(stack));
            }
        } catch (LinkageError | RuntimeException ignored) {
            out.addProperty("curios", "接口暂不可用");
        }
    }
}
