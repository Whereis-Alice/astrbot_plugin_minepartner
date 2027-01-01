package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.tags.BlockTags;
import net.minecraft.world.level.block.DoorBlock;
import net.minecraft.world.phys.Vec3;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.minepartner.forge.Json.*;
import static org.minepartner.forge.Route.*;

/** Rotate and provide ordinary movement inputs. No position writes, flight, chunk tickets or teleport shortcuts. */
final class Navigation {
    private final Hands hands;
    private final Terrain world;
    private final ServerPlayer p;
    private final Rules rules;
    private final ArrayDeque<Edge> path = new ArrayDeque<>();
    private final Map<BlockPos, Integer> avoid = new HashMap<>();
    private Route search;
    private BlockPos destination;
    private boolean mayEdit;
    private int lastAdvance;
    private double tolerance;
    private int misses;

    Navigation(Hands hands) {
        this.hands = hands;
        world = hands.world;
        p = hands.p;
        rules = hands.rules;
    }

    static Point point(BlockPos p) { return new Point(p.getX(), p.getY(), p.getZ()); }
    static BlockPos pos(Point p) { return new BlockPos(p.x(), p.y(), p.z()); }

    void idle() {
        p.zza = p.xxa = 0;
        p.setSprinting(false);
        p.setJumping(p.isInWater());
    }

    void clear() {
        idle();
        search = null;
        destination = null;
        path.clear();
        avoid.clear();
        misses = 0;
    }

    private String scaffold() {
        for (String name : List.of("dirt", "cobblestone", "cobbled_deepslate", "netherrack"))
            if (hands.gear.slot(name) >= 0) return name;
        return "";
    }

    private boolean bridge(BlockPos at) {
        if (!mayEdit || !rules.pathBuild || !world.state(at).isAir()
                || world.protectedSite(at, true, hands::ownSupport)) return false;
        for (int i = 1; i <= 4; i++) {
            BlockPos below = at.below(i);
            if (world.floor(below)) return !scaffold().isEmpty();
            if (!world.clear(below)) return false;
        }
        return false;
    }

    private List<Edge> neighbors(Point from) {
        List<Edge> out = new ArrayList<>(8);
        BlockPos here = pos(from);
        for (Direction direction : Terrain.SIDES) {
            BlockPos next = here.relative(direction);
            for (int dy : new int[]{0, 1, -1, -2}) {
                BlockPos feet = next.above(dy);
                if (!world.loaded(feet) || avoid.getOrDefault(feet, 0) > p.tickCount) continue;
                if (dy > 0 && !world.clear(here.above(2))) continue;
                if (dy < 0 && (!world.clear(next.above()) || !world.clear(next))) continue;
                BlockPos head = feet.above(), below = feet.below();
                boolean low = world.clear(feet), high = world.clear(head);
                if (low && high) {
                    if (world.floor(below)) out.add(new Edge(point(feet), Edit.WALK, null));
                    else if (dy == 0 && bridge(below)) out.add(new Edge(point(feet), Edit.SUPPORT, point(below)));
                } else if (dy >= 0 && world.floor(below)) {
                    var s = world.state(feet);
                    // A doorway can sit one block above the path. Open it before jumping
                    // onto the sill. Keep mining limited to level approaches.
                    if (s.getBlock() instanceof DoorBlock && (s.is(BlockTags.WOODEN_DOORS) || s.getValue(DoorBlock.OPEN))
                            && direction.getAxis() == s.getValue(DoorBlock.FACING).getAxis()
                            && world.state(head).is(s.getBlock())) {
                        out.add(new Edge(point(feet), Edit.OPEN, point(feet)));
                    } else if (dy == 0 && mayEdit && rules.pathDig && (low || high)) {
                        var obstruction = low ? head : feet;
                        if (!obstruction.equals(destination) && world.harvest(obstruction, true) && hands.gear.hasTool(world.state(obstruction)))
                            out.add(new Edge(point(feet), Edit.MINE, point(obstruction)));
                    }
                }
            }
        }
        return out;
    }

    boolean go(BlockPos goal, double radius, boolean edit) {
        var here = p.blockPosition();
        require(here.distSqr(goal) <= (double) rules.range * rules.range, "目标超出行动范围");
        if (here.distSqr(goal) <= radius * radius) {
            clear();
            hands.abort();
            return true;
        }
        if (!goal.equals(destination) || edit != mayEdit || radius != tolerance) {
            boolean moving = destination != null && edit == mayEdit && radius == tolerance
                    && goal.distSqr(destination) <= 4 && !path.isEmpty();
            if (!moving) {
                hands.abort();
                path.clear();
                search = null;
                destination = goal.immutable();
                mayEdit = edit;
                tolerance = radius;
                lastAdvance = p.tickCount;
            }
        }
        if (path.isEmpty()) {
            if (search == null) {
                avoid.values().removeIf(t -> t <= p.tickCount);
                search = new Route(point(here), point(goal), radius, this::neighbors);
            }
            if (!search.advance(60, System.nanoTime() + 1_500_000)) return false;
            path.addAll(search.steps());
            search = null;
            require(!path.isEmpty(), "没有找到安全可达路线");
            lastAdvance = p.tickCount;
        }
        Edge edge = path.peek();
        BlockPos next = pos(edge.to());
        Vec3 delta = Vec3.atBottomCenterOf(next).subtract(p.position());
        if (delta.horizontalDistanceSqr() < 0.078 && Math.abs(delta.y) < 0.65) {
            path.remove();
            lastAdvance = p.tickCount;
            misses = 0;
            return false;
        }
        if (next.distSqr(here) > 9 || p.tickCount - lastAdvance > 80) return blocked(next);
        if (edge.edit() == Edit.MINE && !world.clear(pos(edge.target()))) {
            var target = pos(edge.target());
            if (target.equals(goal) || !world.harvest(target, true) || !world.safeToBreak(target)
                    || world.sight(target) == null) return blocked(next);
            hands.mine(target, Hands.Purpose.PATH, Catalog.id(world.state(target)));
            lastAdvance = p.tickCount;
            return false;
        }
        if (edge.edit() == Edit.SUPPORT && !world.floor(next.below())) {
            if (!bridge(next.below())) return blocked(next);
            hands.place(next.below(), scaffold(), Hands.Site.PATH);
            return false;
        }
        if (edge.edit() == Edit.OPEN) {
            var door = world.state(next);
            if (door.is(BlockTags.WOODEN_DOORS) && door.getBlock() instanceof DoorBlock && !door.getValue(DoorBlock.OPEN)) {
                hands.activate(next, true);
                return false;
            }
        }
        boolean open = edge.edit() == Edit.OPEN && world.state(next).getBlock() instanceof DoorBlock
                && world.state(next).getValue(DoorBlock.OPEN)
                && world.state(next.above()).is(world.state(next).getBlock());
        if (!world.floor(next.below()) || (!open && (!world.clear(next) || !world.clear(next.above()))))
            return blocked(next);
        boolean jump = next.getY() - p.getY() > 0.51;
        hands.look(Vec3.atBottomCenterOf(next).add(0, p.getEyeHeight(), 0));
        p.setJumping(jump || p.isInWater());
        p.zza = jump ? 1.0f : (float) Math.min(1, delta.horizontalDistance() * 1.95);
        return false;
    }

    private boolean blocked(BlockPos next) {
        hands.abort();
        path.clear();
        search = null;
        avoid.put(next.immutable(), p.tickCount + 100);
        require(++misses <= 4, "没有找到安全可达路线");
        return false;
    }
}
