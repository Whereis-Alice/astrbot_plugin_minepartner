package org.minepartner.forge;

import com.google.gson.JsonObject;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraftforge.event.entity.player.PlayerEvent;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Only a matching Forge pickup event is proof of delivery. Never re-throw a missing batch. */
final class Delivery {
    private final ServerPlayer recipient;
    private final String item;
    private final int requested;
    private int confirmed, sent, until;
    private boolean other;
    private ItemEntity drop;

    Delivery(Fieldwork work, JsonObject step) {
        recipient = work.survey.target(step);
        item = str(step, "item");
        requested = num(step, "count", 1);
        require(work.gear.count(item) >= requested, "背包中缺少指定物品");
    }

    void onPickup(PlayerEvent.ItemPickupEvent e) {
        if (drop == null || drop != e.getOriginalEntity() || !matches(e.getStack(), item)) return;
        if (e.getEntity() != recipient) { other = true; return; }
        confirmed += e.getStack().getCount();
    }

    boolean tick(Fieldwork work) {
        var p = work.player;
        require(!other, "有其他拾取者，未确认交给目标");
        require(confirmed <= sent, "未确认对方拾取");
        if (confirmed == requested) return true;
        if (confirmed < sent) {
            require(p.tickCount < until, "未确认对方拾取");
            return false;
        }
        require(recipient.isAlive() && !recipient.isRemoved() && recipient.level() == p.level() &&
                recipient == work.survey.find(recipient.getGameProfile().getName(), Survey.uuid(recipient), true),
                "接收人身份已变化");
        if (p.distanceToSqr(recipient) > 8) {
            work.nav.go(recipient.blockPosition(), 1.5, true);
            return false;
        }
        require(p.hasLineOfSight(recipient), "目标被遮挡");
        work.hands.look(recipient.position().add(0, 0.5, 0));
        var gear = work.gear;
        var stack = gear.hold(item);
        require(stack.onDroppedByPlayer(p), "物品禁止丢弃");
        int amount = Math.min(stack.getCount(), requested - confirmed);
        drop = p.drop(gear.inv.removeItem(gear.inv.selected, amount), true);
        require(drop != null && matches(drop.getItem(), item) && drop.getItem().getCount() == amount,
                "未确认对方拾取");
        drop.setTarget(recipient.getUUID());
        sent += amount;
        until = p.tickCount + 160;
        return false;
    }

    String player() { return recipient.getGameProfile().getName(); }
    JsonObject proof() {
        return obj("op", "give", "player", player(), "uuid", Survey.uuid(recipient), "item", item, "count", confirmed);
    }
}
