package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.Tag;
import org.junit.jupiter.api.Test;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;

/** Exercise just the 1.20.1 NBT data format, without a level, server or game bootstrap. */
class HistoryTest {
    final UUID alice = new UUID(1, 3);
    final UUID second = new UUID(1, 4);

    @Test void ownershipNeverSpillsAcrossBots() {
        var h = new Construction();
        var p = new BlockPos(0, 61, 2);
        var q = p.above();
        h.record(p, true);
        h.record(q, true);
        h.stage(p, alice);
        h.stage(q, second);
        h.markFrame(p, alice);
        h.markFrame(q, second);
        h.release(alice);
        assertTrue(h.owns(q, second));
        assertFalse(h.owns(p, alice));
        assertFalse(h.owns(q, alice));
        var next = Construction.load(h.save(new CompoundTag()));
        assertTrue(next.frame(q, second));
        assertFalse(next.frame(q, alice));
        assertTrue(next.frame(p, alice));
        next.record(q, false);
        assertFalse(next.frame(q, second));
        assertTrue(next.frame(p, alice));
    }
    @Test void oldSavesKeepPositionsAndNeverAcquireFrameClaims() {
        var old = new CompoundTag();
        var pos = new BlockPos(-34, 65, 78);
        old.putLongArray("positions", new long[]{pos.asLong()});
        var history = Construction.load(old);
        assertTrue(history.has(pos));
        assertFalse(history.frame(pos, alice));
        assertFalse(history.atHome(pos));
        history.markFrame(pos, alice);
        history.stage(pos, alice);
        var restored = Construction.load(history.save(new CompoundTag()));
        assertTrue(restored.has(pos));
        assertTrue(restored.frame(pos, alice));
        assertFalse(restored.owns(pos, alice));
        restored.record(pos, true);
        assertFalse(restored.frame(pos, alice));
        assertTrue(restored.has(pos));
        restored.record(pos, false);
        assertFalse(restored.has(pos));
    }

    @Test void homesRoundTripPerDimensionWithoutLeakingToOtherWorlds() {
        var root = new CompoundTag();
        var pos = new BlockPos(-54, -43, 145);
        var list = new ListTag();
        var row = new CompoundTag();
        var owner = new UUID(22, 2);
        row.putUUID("owner", owner);
        row.putLong("pos", pos.asLong());
        row.putInt("radius", 12);
        list.add(row);
        list.add(new CompoundTag());
        root.put("homes", list);
        var data = Construction.load(root);
        assertTrue(data.atHome(pos.offset(12,12,12)));
        assertFalse(data.atHome(pos.offset(13,0,0)));
        var saved = data.save(new CompoundTag());
        var stored = saved.getList("homes", Tag.TAG_COMPOUND);
        assertEquals(1, stored.size());
        assertEquals(owner, stored.getCompound(0).getUUID("owner"));
        assertTrue(Construction.load(saved).atHome(pos));
        assertFalse(Construction.load(new CompoundTag()).atHome(pos));
    }
}
