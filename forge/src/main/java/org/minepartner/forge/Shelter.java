package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.tags.BlockTags;
import net.minecraft.world.level.block.BedBlock;
import net.minecraft.world.level.block.DoorBlock;
import net.minecraft.world.level.block.state.properties.BedPart;
import net.minecraft.world.level.block.state.properties.DoubleBlockHalf;
import net.minecraft.world.phys.Vec3;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Doorways and beds are destinations. Navigation here never needs to mine or place a block. */
final class Shelter {
    record Entry(BlockPos door, BlockPos inside, String material, boolean already) {}

    static boolean covered(Terrain world, BlockPos feet) {
        for (int height = 2; height <= 8; height++) {
            BlockPos at = feet.above(height);
            if (!world.loaded(at)) return false;
            var block = world.state(at);
            if (block.is(BlockTags.LEAVES)) return false;
            if (!block.getCollisionShape(world.level, at).isEmpty()) return !world.hazard(block);
        }
        return false;
    }

    enum Separation { NONE, ROOM, OBSTACLE }

    static boolean separated(Terrain world, ServerPlayer player, ServerPlayer other) {
        return separation(world, player, other) != Separation.NONE;
    }

    static Separation separation(Terrain world, ServerPlayer player, ServerPlayer other) {
        if (player.distanceToSqr(other) > 144) return Separation.NONE;
        var from = player.position();
        var to = other.position();
        boolean underRoof = covered(world, other.blockPosition());
        if (underRoof && !covered(world, player.blockPosition())) return Separation.ROOM;
        int samples = Math.max(1, (int)Math.ceil(from.distanceTo(to) * 3));
        for (int i = 0; i < samples; i++) {
            var at = BlockPos.containing(from.lerp(to, i / (double)samples));
            if (world.state(at).is(BlockTags.DOORS) && !at.equals(other.blockPosition())) return Separation.ROOM;
        }
        return player.hasLineOfSight(other) ? Separation.NONE : underRoof ? Separation.ROOM : Separation.OBSTACLE;
    }

    static boolean indoors(Terrain world, BlockPos pos) {
        return !world.state(pos).is(BlockTags.DOORS) && covered(world, pos);
    }

    static boolean availableBed(Terrain world, BlockPos pos) {
        try {
            return world.allowed(pos) && world.allowed(bedHead(world, pos, ""));
        } catch (Refused ignored) {
            return false;
        }
    }

    static BlockPos bedHead(Terrain world, BlockPos pos, String expected) {
        require(world.level.dimensionType().bedWorks(), "当前维度不能睡床");
        var block = world.state(pos);
        require(block.getBlock() instanceof BedBlock && block.is(BlockTags.BEDS), "目标不是完整的床");
        require(expected.isEmpty() || id(block).equals(expected), "床已变化，请重新指定");
        Direction dir = block.getValue(BedBlock.FACING);
        BlockPos head = block.getValue(BedBlock.PART) == BedPart.HEAD ? pos : pos.relative(dir);
        var h = world.state(head);
        var f = world.state(head.relative(dir.getOpposite()));
        require(h.is(block.getBlock()) && f.is(block.getBlock()) && h.getValue(BedBlock.PART) == BedPart.HEAD
                && f.getValue(BedBlock.PART) == BedPart.FOOT && h.getValue(BedBlock.FACING) == dir
                && f.getValue(BedBlock.FACING) == dir, "目标不是完整的床");
        require(!h.getValue(BedBlock.OCCUPIED) && !f.getValue(BedBlock.OCCUPIED), "床已经被占用");
        return head;
    }

    static int side(int positive, int negative, double projection, boolean pointed) {
        if (positive < 1 && negative < 1) return 0;
        if (positive != negative) return positive > negative ? 1 : -1;
        if (Math.abs(projection) < .1) return 0;
        return pointed ? (projection > 0 ? -1 : 1) : 0;
    }

    private static int score(Terrain world, BlockPos door, Direction d) {
        var at = door.relative(d);
        if (!world.stand(at) || !covered(world, at)) return -1;
        int value = 1;
        for (int i = 2; i <= 4; i++) {
            var next = door.relative(d, i);
            if (!world.loaded(next)) return -1;
            if (!world.clear(next)) {
                if (!world.hazard(world.state(next))) value += 2;
                break;
            }
            if (covered(world, next)) value += 2;
        }
        for (Direction across : new Direction[]{d.getClockWise(), d.getCounterClockWise()}) {
            var side = at.relative(across);
            if (world.loaded(side) && (covered(world, side) || !world.clear(side))) value++;
        }
        return value;
    }

    static Entry entrance(Survey survey, BlockPos at, String expected, boolean pointed) {
        var world = survey.world;
        Direction axis;
        var block = world.state(at);
        if (block.getBlock() instanceof DoorBlock && survey.completeDoor(at)) {
            if (block.getValue(DoorBlock.HALF) == DoubleBlockHalf.UPPER) at = at.below();
            block = world.state(at);
            if (!expected.isEmpty() && !expected.equals(id(block))) return null;
            if (!block.is(BlockTags.WOODEN_DOORS) && !block.getValue(DoorBlock.OPEN)) return null;
            axis = block.getValue(DoorBlock.FACING);
        } else {
            Direction jamb = survey.frameAxis(at, false);
            if (pointed || jamb == null) return null;
            axis = jamb.getClockWise();
        }
        double projection = survey.player.position().subtract(Vec3.atCenterOf(at)).dot(Vec3.atLowerCornerOf(axis.getNormal()));
        int side = side(score(world, at, axis), score(world, at, axis.getOpposite()), projection, pointed);
        if (side == 0) return null;
        boolean ownSide = side * projection > .5 && indoors(world, survey.player.blockPosition())
                && world.sight(at) != null && world.sight(at.relative(axis, side).below()) != null;
        return new Entry(at.immutable(), at.relative(axis, side), id(block), ownSide);
    }

    static Entry find(Survey survey) {
        var at = survey.nearest("door", 24, pos -> entrance(survey, pos, "", false) != null);
        if (at != null) return entrance(survey, at, "", false);
        var gap = survey.doorway();
        return gap == null ? null : entrance(survey, gap, "", false);
    }

    private Shelter() {}
}
