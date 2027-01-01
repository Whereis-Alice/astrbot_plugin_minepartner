package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.world.level.block.Blocks;
import java.util.LinkedHashMap;
import java.util.Map;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Botania 457. The actual flower performs every transformation. No synthetic drops or forced ticks. */
final class Daisy {
    private final Fieldwork work;
    private final String output;
    private final BlockPos flower;
    private final int count;
    private final Map<BlockPos, Integer> pending = new LinkedHashMap<>();
    private int placed;
    private int collected;
    private final int before;
    private boolean waiting;

    Daisy(Fieldwork work, String output, BlockPos flower, int wanted) {
        this.work = work;
        this.output = output;
        this.flower = flower;
        this.count = Math.min(8, wanted);
        this.before = work.gear.count(output);
    }

    private BlockPos available() {
        var world = work.world;
        for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++) {
            if (dx == 0 && dz == 0) continue;
            BlockPos q = flower.offset(dx, 0, dz);
            var below = world.state(q.below());
            if (!world.history.atHome(q) && world.state(q).isAir() && world.state(q.above()).isAir() && !world.history.has(q)
                    && !world.history.has(q.below()) && world.floor(q.below()) && !world.feature(q.below())
                    && !below.is(Blocks.FARMLAND) && !world.state(q.above(2)).hasBlockEntity()
                    && world.allowed(q) && !q.equals(work.player.blockPosition())) return q;
        }
        return null;
    }

    boolean tick() {
        var world = work.world;
        require(id(world.state(flower)).equals("botania:pure_daisy"), "白雏菊已变化，保留现场");
        if (!waiting) {
            BlockPos next = available();
            if (next != null && placed < count) {
                if (work.place(next, Rules.daisyInput(output), Hands.Site.DAISY)) {
                    world.history.stage(next, work.player.getUUID());
                    pending.put(next, work.player.tickCount);
                    placed++;
                }
                return false;
            }
            require(!pending.isEmpty(), "白雏菊旁没有可用的自然空位");
            waiting = true;
            work.hands.notice.accept("已放入白雏菊原料，等待实际转化");
        }
        for (var entry : pending.entrySet()) {
            BlockPos pos = entry.getKey();
            require(world.history.owns(pos, work.player.getUUID()), "转化位置已变化");
            BlockPos source = pos;
            var state = world.state(source);
            String name = id(state);
            if (name.equals(output)) {
                if (!work.approach(pos, false)) return false;
                if (work.hands.mine(pos, Hands.Purpose.DAISY, output)) {
                    pending.remove(pos);
                    work.awaitPickup(pos, output);
                    collected++;
                }
                return false;
            }
            require(matches(state, Rules.daisyInput(output)), "转化位置已变化");
            require(work.player.tickCount - entry.getValue() < 3000, "白雏菊转化超时，保留现场");
        }
        if (!pending.isEmpty()) return false;
        require(work.gear.count(output) >= before + collected, "未确认转化产物入包");
        return true;
    }
}
