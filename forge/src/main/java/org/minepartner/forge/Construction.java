package org.minepartner.forge;

import it.unimi.dsi.fastutil.longs.LongOpenHashSet;
import net.minecraft.core.BlockPos;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.Tag;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.saveddata.SavedData;
import static org.minepartner.forge.Json.*;

/** Placement history is world data, scoped to the dimension. Never infer ownership from a block id alone. */
final class Construction extends SavedData {
    private final LongOpenHashSet placed = new LongOpenHashSet();
    private final HomeAreas homes = new HomeAreas();

    boolean atHome(BlockPos pos) {
        return homes.contains(pos.getX(), pos.getY(), pos.getZ());
    }

    java.util.List<BlockPos> plots(BlockPos from, int width, int height, int depth, int range) {
        return homes.plots(from.getX(), from.getY(), from.getZ(), width, height, depth, range)
                .stream().map(p -> from.offset(p.dx(), 0, p.dz())).toList();
    }

    static String home(ServerPlayer player, String mode, int radius) {
        var data = of(player.serverLevel());
        var owner = player.getUUID();
        var p = player.blockPosition();
        int x = p.getX(), y = p.getY(), z = p.getZ();
        return switch (mode) {
            case "protect" -> {
                require(radius >= 1 && radius <= HomeAreas.MAX, "保护半径请用 1 到 128 格");
                data.homes.put(owner, x, y, z, radius);
                data.setDirty();
                yield "已记住你站的位置，向各方向保护 " + radius + " 格。指名拆除和定点施工仍可用。";
            }
            case "unprotect" -> {
                if (!data.homes.remove(owner, x, y, z)) yield "这里没有你设置的保护。";
                data.setDirty();
                yield data.atHome(p) ? "已移除你最近的一处保护，这里仍有其他保护覆盖。" : "已移除这里的保护。";
            }
            case "protection" -> {
                var here = data.homes.nearest(owner, x, y, z);
                if (here != null) yield "这里在你设置的保护范围内，半径 " + here.radius() + " 格。";
                yield data.atHome(p) ? "这里已有其他人的保护。" : "这里未设置额外保护，仍会识别建筑。";
            }
            default -> throw fail("无效的家园保护操作");
        };
    }
    // Only verified blueprint pieces, never scaffolding, are potential automatic door frames.
    private final java.util.Map<Long, java.util.UUID> frames = new java.util.HashMap<>();
    boolean frame(BlockPos pos, java.util.UUID owner) { return owner.equals(frames.get(pos.asLong())); }
    void markFrame(BlockPos pos, java.util.UUID owner) {
        if (has(pos) && !owner.equals(frames.put(pos.asLong(), owner))) setDirty();
    }
    // Ephemeral claims expire on another placement, break, piston move, job end or restart.
    private final java.util.Map<Long, java.util.UUID> staged = new java.util.HashMap<>();
    void stage(BlockPos pos, java.util.UUID owner) { staged.put(pos.asLong(), owner); }
    boolean owns(BlockPos pos, java.util.UUID owner) { return owner.equals(staged.get(pos.asLong())); }
    void release(java.util.UUID owner) { staged.values().removeIf(owner::equals); }

    static Construction of(ServerLevel level) {
        return level.getDataStorage().computeIfAbsent(Construction::load, Construction::new, "minepartner_builds");
    }

    static Construction load(CompoundTag tag) {
        Construction result = new Construction();
        for (long l : tag.getLongArray("positions")) result.placed.add(l);
        // Old frames without a verified builder remain protected as ordinary player placements.
        var frames = tag.getList("builders", Tag.TAG_COMPOUND);
        for (int i = 0; i < frames.size(); i++) {
            var row = frames.getCompound(i);
            if (row.hasUUID("owner") && row.contains("pos", Tag.TAG_LONG) && result.placed.contains(row.getLong("pos")))
                result.frames.put(row.getLong("pos"), row.getUUID("owner"));
        }
        var homes = tag.getList("homes", Tag.TAG_COMPOUND);
        for (int i = 0; i < homes.size(); i++) {
            var row = homes.getCompound(i);
            int radius = row.getInt("radius");
            if (!row.hasUUID("owner") || radius < 1 || radius > HomeAreas.MAX || !row.contains("pos", Tag.TAG_LONG)) continue;
            var p = BlockPos.of(row.getLong("pos"));
            result.homes.put(row.getUUID("owner"), p.getX(), p.getY(), p.getZ(), radius);
        }
        return result;
    }

    @Override public CompoundTag save(CompoundTag tag) {
        tag.putLongArray("positions", placed.toLongArray());
        var builders = new ListTag();
        frames.forEach((pos, owner) -> {
            var row = new CompoundTag();
            row.putLong("pos", pos);
            row.putUUID("owner", owner);
            builders.add(row);
        });
        tag.put("builders", builders);
        var homes = new ListTag();
        for (var home : this.homes.snapshot()) {
            var row = new CompoundTag();
            row.putUUID("owner", home.owner());
            row.putLong("pos", BlockPos.asLong(home.x(), home.y(), home.z()));
            row.putInt("radius", home.radius());
            homes.add(row);
        }
        tag.put("homes", homes);
        return tag;
    }

    boolean has(BlockPos pos) { return placed.contains(pos.asLong()); }

    void record(BlockPos pos, boolean isPlacement) {
        staged.remove(pos.asLong());
        if (frames.remove(pos.asLong()) != null) setDirty();
        if (isPlacement ? placed.add(pos.asLong()) : placed.remove(pos.asLong())) setDirty();
    }
}
