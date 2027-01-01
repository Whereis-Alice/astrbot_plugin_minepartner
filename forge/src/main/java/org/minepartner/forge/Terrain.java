package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.tags.BlockTags;
import net.minecraft.world.level.ClipContext;
import net.minecraft.world.level.block.*;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.HitResult;
import net.minecraft.world.phys.Vec3;
import net.minecraftforge.common.Tags;
import java.util.Set;

import static org.minepartner.forge.Catalog.*;

/** All terrain checks are repeated at the point of use, including after walking to a target. */
final class Terrain {
    static final Direction[] SIDES = { Direction.NORTH, Direction.EAST, Direction.SOUTH, Direction.WEST };
    static final Direction[] FACES = { Direction.DOWN, Direction.NORTH, Direction.EAST,
            Direction.SOUTH, Direction.WEST, Direction.UP };
    static final Set<String> SOIL = Set.of("dirt", "grass_block", "gravel", "sand", "clay", "stone",
            "andesite", "diorite", "granite", "deepslate", "tuff", "netherrack", "red_sand");
    private static final Set<String> ROCK = Set.of("stone", "granite", "diorite", "andesite", "deepslate", "tuff");
    private final ServerPlayer player;
    final ServerLevel level;
    final Construction history;

    Terrain(ServerPlayer p) {
        player = p;
        level = p.serverLevel();
        history = Construction.of(level);
    }

    boolean loaded(BlockPos pos) {
        return !level.isOutsideBuildHeight(pos) && level.getWorldBorder().isWithinBounds(pos)
                && level.getChunkSource().getChunkNow(pos.getX() >> 4, pos.getZ() >> 4) != null;
    }

    BlockState state(BlockPos pos) {
        return loaded(pos) ? level.getBlockState(pos) : Blocks.BARRIER.defaultBlockState();
    }

    boolean hazard(BlockState s) {
        return !s.getFluidState().isEmpty() || s.is(BlockTags.FIRE) || s.is(Blocks.MAGMA_BLOCK)
                || s.is(Blocks.CACTUS) || s.is(Blocks.POWDER_SNOW) || s.is(Blocks.SWEET_BERRY_BUSH)
                || s.is(Blocks.WITHER_ROSE) || s.is(Blocks.NETHER_PORTAL) || s.is(Blocks.END_PORTAL)
                || s.is(Blocks.COBWEB) || s.getBlock() instanceof CampfireBlock;
    }

    boolean clear(BlockPos pos) {
        BlockState s = state(pos);
        return !hazard(s) && s.getCollisionShape(level, pos).isEmpty();
    }

    boolean floor(BlockPos pos) {
        BlockState s = state(pos);
        return !s.is(Blocks.BARRIER) && !hazard(s) && s.isFaceSturdy(level, pos, Direction.UP)
                && s.getCollisionShape(level, pos).max(Direction.Axis.Y) <= 1.001;
    }

    boolean stand(BlockPos pos) { return floor(pos.below()) && clear(pos) && clear(pos.above()); }

    // Path nodes represent the air cell above the support, even on 15/16 paths
    // and bottom slabs. Never use this looser test to justify placing a block.
    boolean footing(BlockPos below) {
        if (floor(below)) return true;
        var s = state(below);
        return !hazard(s) && (s.is(Blocks.DIRT_PATH) || s.is(Blocks.FARMLAND)
                || s.is(BlockTags.SLABS) || s.is(BlockTags.STAIRS));
    }

    boolean feetClear(BlockPos pos) {
        if (clear(pos)) return true;
        var s = state(pos);
        if (hazard(s)) return false;
        double height = s.getCollisionShape(level, pos).max(Direction.Axis.Y);
        return (s.is(BlockTags.WOOL_CARPETS) || s.is(Blocks.SNOW)) && height <= .1875;
    }

    boolean walkable(BlockPos pos) {
        return feetClear(pos) && clear(pos.above()) && footing(pos.below());
    }

    BlockPos feet(net.minecraft.world.entity.Entity entity) {
        BlockPos at = entity.blockPosition();
        return !feetClear(at) && footing(at) && entity.getY() - at.getY() >= .49 ? at.above() : at;
    }

    double surface(BlockPos pos) {
        var low = state(pos).getCollisionShape(level, pos);
        if (!low.isEmpty() && feetClear(pos)) return pos.getY() + low.max(Direction.Axis.Y);
        var ground = pos.below();
        var shape = state(ground).getCollisionShape(level, ground);
        return shape.isEmpty() ? pos.getY() : ground.getY() + shape.max(Direction.Axis.Y);
    }

    boolean feature(BlockPos p) {
        BlockState s = state(p);
        if (s.isAir()) return false;
        if (history.has(p) || s.hasBlockEntity() || s.is(BlockTags.PLANKS) || s.is(BlockTags.DOORS)
                || s.is(BlockTags.WALLS) || s.is(BlockTags.FENCES) || s.is(BlockTags.BEDS)
                || s.is(BlockTags.SLABS) || s.is(BlockTags.STAIRS) || s.is(BlockTags.WOOL)
                || s.is(Blocks.FARMLAND) || s.is(Blocks.DIRT_PATH) || s.is(Blocks.CRAFTING_TABLE)
                || s.is(Blocks.COBBLESTONE) || s.is(Blocks.BRICKS) || s.is(Blocks.STONE_BRICKS)
                || s.is(Blocks.REDSTONE_WIRE) || s.is(Blocks.RAIL) || s.getBlock() instanceof CropBlock
                || s.getBlock() instanceof TorchBlock) return true;
        String key = id(s);
        // Dynamic Lights temporarily replaces water. Keep its fluid hazard, without treating
        // the light itself as a nearby machine. Both illuminated air variants are already air.
        if (key.equals("dynamiclights:lit_water")) return false;
        return key.contains("glass") || key.contains("concrete") || key.contains("lantern")
                || key.contains("polished_") || key.contains("bricks") || key.endsWith("_planks")
                || (key.contains(":") && !Rules.mystical(key) && !s.is(Tags.Blocks.ORES)
                && !s.is(BlockTags.LEAVES) && !s.is(BlockTags.LOGS));
    }

    boolean built(BlockPos p) { return built(p, ignored -> false); }

    boolean built(BlockPos p, java.util.function.Predicate<BlockPos> ownSupport) {
        if (!ownSupport.test(p) && feature(p)) return true;
        for (Direction d : FACES) {
            var next = p.relative(d);
            if (!ownSupport.test(next) && feature(next)) return true;
        }
        for (Direction side : SIDES) {
            BlockPos q = p.relative(side);
            var far = q.relative(side);
            var corner = q.relative(side.getClockWise());
            if ((!ownSupport.test(q.above()) && feature(q.above())) || (!ownSupport.test(q.below()) && feature(q.below()))
                    || (!ownSupport.test(far) && feature(far))
                    || (!ownSupport.test(corner) && feature(corner))) return true;
        }
        return false;
    }

    private SiteCheck shape(BlockPos center, java.util.function.Predicate<BlockPos> own) {
        return new SiteCheck((dx, dy, dz) -> {
            BlockPos q = center.offset(dx, dy, dz);
            BlockState s = state(q);
            if (s.isAir() || own.test(q)) return SiteCheck.AIR;
            if (s.is(Blocks.BARRIER) || hazard(s) || !s.isFaceSturdy(level, q, Direction.UP))
                return SiteCheck.PARTIAL;
            return ROCK.contains(id(s)) ? SiteCheck.ROCK : SiteCheck.SOLID;
        });
    }

    boolean protectedSite(BlockPos pos, boolean bridge, java.util.function.Predicate<BlockPos> own) {
        if (history.atHome(pos) || built(pos, own)) return true;
        var shape = shape(pos, own);
        return shape.passage(bridge ? 1 : 0) || (!bridge && shape.paved(-1));
    }

    boolean protectedSite(BlockPos pos) { return protectedSite(pos, false, ignored -> false); }

    boolean canopy(BlockPos pos) {
        if (!timber(id(state(pos)))) return false;
        BlockPos q = pos;
        for (int i = 0; i < 12 && (i == 0 || state(q).is(BlockTags.LOGS)); i++, q = q.above()) {
            if (history.has(q)) return false;
            int leaves = 0;
            for (BlockPos v : BlockPos.betweenClosed(q.offset(-1, 0, -1), q.offset(1, 1, 1))) {
                BlockState s = state(v);
                if (s.is(BlockTags.LEAVES) && !history.has(v)
                        && (!s.hasProperty(LeavesBlock.PERSISTENT) || !s.getValue(LeavesBlock.PERSISTENT))) leaves++;
            }
            if (leaves >= 3) return true;
        }
        return false;
    }

    boolean regularSurface(BlockPos pos, BlockState s) {
        int samePlane = 0;
        for (Direction d : SIDES) if (state(pos.relative(d)).is(s.getBlock())) samePlane++;
        if (samePlane >= 2 && clear(pos.below())) return true;
        // Old walls can predate the placement history. Check both faces of one- to three-block
        // thick panels, including mixed stone/soil panels and hollow, low foundations.
        for (Direction normal : SIDES) {
            if (!clear(pos.relative(normal))) continue;
            Direction inward = normal.getOpposite();
            for (int depth = 1; depth <= 3; depth++) {
                var far = pos.relative(inward, depth);
                if (!clear(far)) {
                    if (!SOIL.contains(id(state(far)))) break;
                    continue;
                }
                int panels = 1;
                for (Direction tangent : new Direction[]{normal.getClockWise(), normal.getCounterClockWise()}) {
                    for (int step = 1; step <= 4; step++) {
                        var q = pos.relative(tangent, step);
                        if (feature(q)) return true;
                        if (!clear(q.relative(normal)) || !clear(q.relative(inward, depth))) break;
                        boolean solid = true;
                        for (int d = 0; d < depth; d++) {
                            var part = q.relative(inward, d);
                            if (feature(part)) return true;
                            if (!SOIL.contains(id(state(part)))) { solid = false; break; }
                        }
                        if (!solid) break;
                        if (++panels >= 5) return true;
                    }
                }
                break;
            }
        }
        for (Direction side : new Direction[] { Direction.NORTH, Direction.EAST }) {
            Direction along = side.getClockWise();
            if (clear(pos.relative(side)) && clear(pos.relative(side.getOpposite())) &&
                    (state(pos.relative(along)).is(s.getBlock()) || state(pos.relative(along.getOpposite())).is(s.getBlock())))
                return true;
        }
        return false;
    }

    boolean safeToBreak(BlockPos pos) {
        if (pos.equals(player.blockPosition().below())) return false;
        var feet = new net.minecraft.world.phys.AABB(pos.above()).inflate(0, 0.05, 0);
        return level.getEntitiesOfClass(net.minecraft.world.entity.LivingEntity.class, feet,
                e -> e.isAlive() && !e.isSpectator() && e.getY() >= pos.getY() + 0.95).isEmpty();
    }

    boolean harvest(BlockPos p, boolean path) {
        if (history.atHome(p)) return false;
        BlockState s = state(p);
        if (s.isAir() || s.is(Blocks.BARRIER) || s.hasBlockEntity() || hazard(s) || built(p)) return false;
        String key = id(s);
        if (state(p.above()).getBlock() instanceof FallingBlock) return false;
        for (int h = 2; h <= 5; h++) {
            if (state(p.above(h - 1)).isAir()) break;
            if (feature(p.above(h))) return false;
        }
        for (Direction d : FACES) {
            BlockPos next = p.relative(d);
            if (!loaded(next) || !state(next).getFluidState().isEmpty()) return false;
        }
        SiteCheck shape = shape(p, ignored -> false);
        if (shape.passage(0) || shape.passage(1) || (path && shape.passage(-1))) return false;
        if (s.is(BlockTags.LOGS)) return !path && canopy(p);
        if (s.is(BlockTags.LEAVES)) return path && s.hasProperty(LeavesBlock.PERSISTENT) && !s.getValue(LeavesBlock.PERSISTENT);
        if (Rules.mystical(key)) return !path;
        if (s.is(Tags.Blocks.ORES)) return !path;
        if (!SOIL.contains(key) || regularSurface(p, s) || shape.sill() || shape.paved(0)) return false;
        for (Direction d : FACES) if (state(p.relative(d)).is(BlockTags.LOGS)) return false;
        return true;
    }

    BlockHitResult ray(Vec3 point) {
        return level.clip(new ClipContext(player.getEyePosition(), point, ClipContext.Block.OUTLINE,
                ClipContext.Fluid.NONE, player));
    }

    BlockHitResult sight(BlockPos p) {
        if (!loaded(p)) return null;
        Vec3 center = Vec3.atCenterOf(p);
        BlockHitResult hit = state(p).getFluidState().isEmpty() ? ray(center) :
                level.clip(new ClipContext(player.getEyePosition(), center, ClipContext.Block.OUTLINE,
                        ClipContext.Fluid.ANY, player));
        if (hit.getType() == HitResult.Type.BLOCK && hit.getBlockPos().equals(p)) return hit;
        // Flowers and other partial shapes may have an empty centre.
        var shape = state(p).getShape(level, p);
        if (!shape.isEmpty()) {
            Vec3 mid = shape.bounds().getCenter().add(Vec3.atLowerCornerOf(p));
            hit = ray(mid);
            if (hit.getType() == HitResult.Type.BLOCK && hit.getBlockPos().equals(p)) return hit;
        }
        return null;
    }

    boolean within(BlockPos pos) {
        return player.getEyePosition().distanceToSqr(Vec3.atCenterOf(pos)) <= 4.5 * 4.5;
    }

    boolean allowed(BlockPos pos) {
        return loaded(pos) && level.mayInteract(player, pos) && !player.blockActionRestricted(level, pos, player.gameMode.getGameModeForPlayer());
    }

    BlockHitResult support(BlockPos pos, boolean bridge) {
        if (!within(pos) || !state(pos).isAir()) return null;
        for (Direction d : FACES) {
            BlockPos q = pos.relative(d);
            BlockState s = state(q);
            Direction face = d.getOpposite();
            if (s.hasBlockEntity() || !s.isFaceSturdy(level, q, face) || hazard(s)) continue;
            Vec3 point = Vec3.atCenterOf(q).relative(face, 0.5);
            BlockHitResult hit = ray(point.relative(d, 0.001));
            if (hit.getType() == HitResult.Type.BLOCK && hit.getBlockPos().equals(q) && hit.getDirection() == face)
                return hit;
            // While bridging the far face of the block we stand on is below the eyes.
            if (bridge && q.equals(player.blockPosition().below()) && d.getAxis().isHorizontal())
                return new BlockHitResult(point, face, q, false);
        }
        return null;
    }
}
