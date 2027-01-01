package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.tags.BlockTags;
import net.minecraft.world.level.block.BedBlock;
import net.minecraft.world.level.block.DoorBlock;
import net.minecraft.world.level.block.FenceGateBlock;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.BedPart;
import net.minecraft.world.level.block.state.properties.DoubleBlockHalf;
import net.minecraft.world.phys.Vec3;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Doorways and beds are destinations. Navigation here never needs to mine or place a block. */
final class Shelter {
    record Entry(BlockPos door, BlockPos inside, String material, boolean already) {}

    static boolean covered(Terrain world, BlockPos feet) {
        for (int height = 2; height <= 16; height++) {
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
        var start = world.feet(player);
        var end = world.feet(other);
        boolean underRoof = covered(world, end);
        boolean shelter = covered(world, start);
        if (shelter != underRoof || threshold(world.state(start))) return Separation.ROOM;
        if (player.distanceToSqr(other) > 144)
            return shelter && !player.hasLineOfSight(other) ? Separation.ROOM : Separation.NONE;
        var from = player.position();
        var to = other.position();
        int samples = Math.max(1, (int)Math.ceil(from.distanceTo(to) * 3));
        for (int i = 0; i < samples; i++) {
            var at = BlockPos.containing(from.lerp(to, i / (double)samples));
            if (!at.equals(end) && (threshold(world.state(at)) || threshold(world.state(at.above()))))
                return Separation.ROOM;
        }
        return player.hasLineOfSight(other) ? Separation.NONE : underRoof ? Separation.ROOM : Separation.OBSTACLE;
    }

    static boolean indoors(Terrain world, BlockPos pos) {
        return !threshold(world.state(pos)) && covered(world, pos);
    }

    static boolean sameSide(Terrain world, BlockPos from, BlockPos to) {
        if (from.equals(to)) return true;
        if (!world.walkable(from) || threshold(world.state(from))
                || covered(world, from) != covered(world, to)) return false;
        Vec3 a = Vec3.atBottomCenterOf(from).add(0, 1.5, 0);
        Vec3 b = Vec3.atBottomCenterOf(to).add(0, 1.5, 0);
        for (int i = 1; i < 6; i++) {
            var at = BlockPos.containing(a.lerp(b, i/6.0));
            if (!at.equals(to.above()) && (!world.clear(at) || threshold(world.state(at.below())))) return false;
        }
        return true;
    }

    static boolean outside(Terrain world, BlockPos feet) {
        if (!world.walkable(feet) || threshold(world.state(feet)) || covered(world, feet)) return false;
        // A strip of daylight through a skylight isn't an exit. Require a
        // continuous four-cell stretch of open ground along one horizontal
        // axis, counting both directions so even a narrow lane qualifies.
        boolean sky = world.level.canSeeSky(feet);
        boolean stretch = false;
        for (var axis : new Direction[]{Direction.EAST, Direction.NORTH}) {
            int span = 1;
            for (var d : new Direction[]{axis, axis.getOpposite()}) {
                var at = feet;
                while (span < 4) {
                    at = landing(world, at.relative(d));
                    if (at == null || threshold(world.state(at)) || covered(world, at)) break;
                    span++;
                    sky |= world.level.canSeeSky(at);
                }
            }
            if (span >= 4) stretch = true;
            if (stretch && sky) return true;
        }
        // Leaves obstruct sky light but aren't a ceiling. Never accept the
        // dark floor of a very tall cave simply because the roof is far away.
        if (stretch) for (int h = 2; h <= 16; h++)
            if (world.state(feet.above(h)).is(BlockTags.LEAVES)) return true;
        return false;
    }

    static boolean threshold(BlockState s) {
        return s.getBlock() instanceof DoorBlock || s.getBlock() instanceof FenceGateBlock;
    }

    static boolean passage(Terrain world, BlockPos base) {
        var s = world.state(base);
        if (s.getBlock() instanceof FenceGateBlock) return !world.hazard(s) && world.clear(base.above());
        return door(world, base);
    }

    static boolean open(BlockState s) {
        return s.getBlock() instanceof FenceGateBlock ? s.getValue(FenceGateBlock.OPEN) :
                s.getBlock() instanceof DoorBlock && s.getValue(DoorBlock.OPEN);
    }

    static Direction facing(BlockState s) {
        return s.getBlock() instanceof FenceGateBlock ? s.getValue(FenceGateBlock.FACING) : s.getValue(DoorBlock.FACING);
    }

    static BlockPos landing(Terrain world, BlockPos pos) {
        for (int dy : new int[]{0, -1, 1}) if (world.walkable(pos.above(dy))) return pos.above(dy);
        return null;
    }

    // Evaluate landings on the reachable frontier, so a nearer locked door, a
    // corner, or a door hidden behind a porch doesn't preselect the route.
    static boolean insideLanding(Terrain world, BlockPos feet) {
        if (!world.walkable(feet) || !indoors(world, feet)) return false;
        for (var d : Terrain.SIDES) {
            var adjacent = feet.relative(d);
            var in = d.getOpposite();
            for (int height : new int[]{0, 1, -1}) {
                var base = adjacent.above(height);
                var s = world.state(base);
                if (threshold(s)) {
                    if (!passage(world, base) || facing(s).getAxis() != d.getAxis()) continue;
                } else {
                    if (height != 0 || !world.stand(base) || !world.floor(base.above(2))) continue;
                    var left = base.relative(d.getClockWise());
                    var right = base.relative(d.getCounterClockWise());
                    if (!world.floor(left) || !world.floor(left.above()) ||
                            !world.floor(right) || !world.floor(right.above())) continue;
                }
                if (!feet.equals(landing(world, base.relative(in))) || landing(world, base.relative(d)) == null) continue;
                int inner = score(world, base, in);
                if (inner > 0 && inner > score(world, base, d)) return true;
            }
        }
        return false;
    }

    static boolean door(Terrain world, BlockPos base) {
        var lower = world.state(base);
        if (!(lower.getBlock() instanceof DoorBlock) || lower.getValue(DoorBlock.HALF) != DoubleBlockHalf.LOWER)
            return false;
        var upper = world.state(base.above());
        return upper.is(lower.getBlock()) && upper.getValue(DoorBlock.HALF) == DoubleBlockHalf.UPPER
                && lower.getValue(DoorBlock.FACING) == upper.getValue(DoorBlock.FACING)
                && lower.getValue(DoorBlock.HINGE) == upper.getValue(DoorBlock.HINGE)
                && lower.getValue(DoorBlock.OPEN) == upper.getValue(DoorBlock.OPEN)
                && (DoorBlock.isWoodenDoor(lower) || lower.getValue(DoorBlock.OPEN))
                && !world.hazard(lower) && !world.hazard(upper);
    }

    static BlockPos pointedDoor(Survey survey, BlockPos at, String expected) {
        var world = survey.world;
        var state = world.state(at);
        require(state.getBlock() instanceof DoorBlock && (expected.isEmpty() || expected.equals(id(state))),
                "入口已变化，请重新指向门");
        var base = state.getValue(DoorBlock.HALF) == DoubleBlockHalf.UPPER ? at.below() : at;
        require(door(world, base), "门不完整或不能徒手打开");
        return base;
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
        var at = landing(world, door.relative(d));
        if (at == null || !covered(world, at)) return -1;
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
            if (!door(world, at)) return null;
            axis = block.getValue(DoorBlock.FACING);
        } else {
            Direction jamb = survey.frameAxis(at, false);
            if (pointed || jamb == null) return null;
            axis = jamb.getClockWise();
        }
        double projection = survey.player.position().subtract(Vec3.atCenterOf(at)).dot(Vec3.atLowerCornerOf(axis.getNormal()));
        int side = side(score(world, at, axis), score(world, at, axis.getOpposite()), projection, pointed);
        if (side == 0) return null;
        boolean ownSide = side * projection > .5 && indoors(world, world.feet(survey.player))
                && world.sight(at) != null && world.sight(at.relative(axis, side).below()) != null;
        BlockPos inside = landing(world, at.relative(axis, side));
        return inside == null ? null : new Entry(at.immutable(), inside, id(block), ownSide);
    }

    private Shelter() {}
}
