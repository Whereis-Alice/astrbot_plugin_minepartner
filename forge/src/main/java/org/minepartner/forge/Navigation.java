package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.DoorBlock;
import net.minecraft.world.phys.Vec3;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

import static org.minepartner.forge.Json.*;
import static org.minepartner.forge.Route.*;

/** Rotate and provide ordinary movement inputs. No position writes, flight, chunk tickets or teleport shortcuts. */
final class Navigation {
    private enum Goal { NEAR, TOGETHER, OUTSIDE, INSIDE }
    private final Hands hands;
    private final Terrain world;
    private final ServerPlayer p;
    private final Rules rules;
    private final ArrayDeque<Edge> path = new ArrayDeque<>();
    private final Map<BlockPos, Integer> avoid = new HashMap<>();
    private Route search;
    private BlockPos destination, origin;
    private Goal mode;
    private boolean mayEdit, sprint;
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
        sprint = false;
        p.setJumping(p.isInWater());
    }

    void applyStride() {
        if (p.isSprinting() != sprint) p.setSprinting(sprint);
    }

    void clear() {
        avoid.clear();
        retry();
    }

    void retry() {
        idle();
        applyStride();
        search = null;
        destination = origin = null;
        mode = null;
        path.clear();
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

    private boolean available(BlockPos feet) {
        return world.loaded(feet) && avoid.getOrDefault(feet, 0) <= p.tickCount &&
                feet.distSqr(origin) <= (double)rules.range * rules.range;
    }

    private boolean level(BlockPos feet) {
        return available(feet) && world.walkable(feet) && !Shelter.threshold(world.state(feet))
                && !world.state(feet.below()).is(net.minecraft.tags.BlockTags.STAIRS);
    }

    private boolean diagonal(BlockPos from, BlockPos to) {
        if (from.getX() == to.getX() || from.getZ() == to.getZ()) return true;
        return from.getY() == to.getY() && level(new BlockPos(from.getX(), from.getY(), to.getZ()))
                && level(new BlockPos(to.getX(), to.getY(), from.getZ())) && level(to);
    }

    private List<Edge> neighbors(Point from) {
        List<Edge> out = new ArrayList<>(8);
        BlockPos here = pos(from);
        var current = world.state(here);
        boolean door = Shelter.threshold(current);
        boolean free = !door && level(here);
        for (Direction direction : Terrain.SIDES) {
            if (door && Shelter.facing(current).getAxis() != direction.getAxis()) continue;
            BlockPos next = here.relative(direction);
            if (free) {
                BlockPos corner = next.relative(direction.getClockWise());
                if (diagonal(here, corner)) out.add(new Edge(point(corner), Edit.WALK, null));
            }
            for (int dy : new int[]{0, 1, -1, -2}) {
                BlockPos feet = next.above(dy);
                if (!available(feet)) continue;
                if (dy > 0 && !world.clear(here.above(2))) continue;
                BlockPos head = feet.above(), below = feet.below();
                boolean low = world.feetClear(feet), high = world.clear(head);
                if (dy < 0 && (!world.clear(next.above()) || (dy < -1 && !world.clear(next)))) continue;
                var s = world.state(feet);
                if (Shelter.threshold(s)) {
                    if (world.footing(below) && Shelter.passage(world, feet)
                            && direction.getAxis() == Shelter.facing(s).getAxis())
                        out.add(new Edge(point(feet), Edit.OPEN, point(feet)));
                } else if (low && high) {
                    if (world.footing(below)) {
                        if (dy > 0 && world.surface(feet) - world.surface(here) > 1.24) continue;
                        out.add(new Edge(point(feet), Edit.WALK, null));
                    } else if (!door && dy == 0 && bridge(below)) out.add(new Edge(point(feet), Edit.SUPPORT, point(below)));
                } else if (world.footing(below)) {
                    if (!door && dy == 0 && mayEdit && rules.pathDig && (low || high)) {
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
        return travel(Goal.NEAR, goal, radius, edit);
    }

    boolean toward(ServerPlayer target, Shelter.Separation crossing) {
        // A neighbour on the player's side of the door is enough. Don't push the player
        // or accept a point within follow distance which is still behind a wall.
        return travel(Goal.TOGETHER, world.feet(target), 1.8, crossing == Shelter.Separation.OBSTACLE);
    }

    boolean outside() { return travel(Goal.OUTSIDE, null, 0, false); }
    boolean inside() { return travel(Goal.INSIDE, null, 0, false); }

    void exclude(BlockPos at) { avoid.put(at.immutable(), Integer.MAX_VALUE); }

    private boolean goalAt(BlockPos at) {
        if (mode == Goal.OUTSIDE) return Shelter.outside(world, at);
        if (mode == Goal.INSIDE) return Shelter.insideLanding(world, at);
        if (at.distSqr(destination) > tolerance*tolerance) return false;
        if (mode != Goal.TOGETHER) return true;
        // The caller only requests this mode while the *live* sight line
        // crosses a barrier. The centre of our current block may see around
        // a corner even though the player, at its edge, still cannot.
        if (!at.equals(destination) && at.equals(world.feet(p))) return false;
        return Shelter.sameSide(world, at, destination);
    }

    private boolean travel(Goal kind, BlockPos goal, double radius, boolean edit) {
        var here = world.feet(p);
        require(goal == null || here.distSqr(goal) <= (double) rules.range * rules.range, "目标超出行动范围");
        boolean same = kind == mode && edit == mayEdit && radius == tolerance;
        if (!same || !Objects.equals(goal, destination)) {
            // Keep a useful route while a moving player advances one cell. Never
            // finish against an old endpoint or keep planning from a stale start.
            boolean moving = same && goal != null && destination != null
                    && goal.distSqr(destination) <= 4 && (path.size() > 2 || (search != null && radius > 0));
            if (!moving) {
                hands.abort();
                path.clear();
                search = null;
                origin = here.immutable();
                destination = goal == null ? null : goal.immutable();
                mode = kind;
                mayEdit = edit;
                tolerance = radius;
                lastAdvance = p.tickCount;
            }
        }
        if (Objects.equals(goal, destination) && goalAt(here) && (radius > 0 ||
                (p.onGround() && p.position().distanceToSqr(Vec3.atBottomCenterOf(here)
                        .add(0, world.surface(here)-here.getY(), 0)) < .19))) {
            clear();
            hands.abort();
            return true;
        }
        if (path.isEmpty()) {
            if (search == null) {
                avoid.values().removeIf(t -> t <= p.tickCount);
                search = new Route(point(here), goal == null ? null : point(goal), q -> goalAt(pos(q)), this::neighbors);
            }
            if (!search.advance(60, System.nanoTime() + 1_500_000)) return false;
            path.addAll(search.steps());
            if (search.found() && path.isEmpty()) {
                var move = Shelter.passage(world, here) ? Edit.OPEN : Edit.WALK;
                path.add(new Edge(point(here), move, null));
            }
            search = null;
            require(!path.isEmpty(), kind == Goal.OUTSIDE ? "没有找到通向室外的安全出口"
                    : kind == Goal.INSIDE ? "附近没有能确认通向室内的入口" : "没有找到安全可达路线");
            lastAdvance = p.tickCount;
        }
        return advance(here);
    }

    private boolean fastGround(Point point) {
        BlockPos at = pos(point);
        if (!level(at) || Math.abs(world.surface(at) - p.getY()) > .125) return false;
        var ground = world.state(at.below());
        if (ground.is(Blocks.ICE) || ground.is(Blocks.PACKED_ICE) || ground.is(Blocks.BLUE_ICE)
                || ground.is(Blocks.FROSTED_ICE) || ground.is(Blocks.SLIME_BLOCK)) return false;
        for (Direction d : Terrain.SIDES) {
            var side = at.relative(d);
            if (world.hazard(world.state(side)) || (world.feetClear(side) &&
                    (!world.footing(side.below()) || Math.abs(world.surface(side) - p.getY()) > .6))) return false;
        }
        return true;
    }

    private boolean running(Point here, Vec3 delta) {
        boolean impaired = p.isUsingItem() || p.isPassenger() || p.isFallFlying() || p.isShiftKeyDown()
                || p.isInWater() || p.isInLava() || p.isCrouching() || p.hasEffect(MobEffects.BLINDNESS);
        return Stride.ready(p.getFoodData().getFoodLevel(), p.onGround(), p.horizontalCollision, impaired, p.zza)
                && Stride.runway(here, path.iterator(), delta.x, delta.z, this::fastGround);
    }

    private boolean open(BlockPos at) {
        if (!Shelter.passage(world, at)) return false;
        if (Shelter.open(world.state(at))) return true;
        // A step can obscure the lower half; use whichever half is actually visible.
        for (var half : world.state(at).getBlock() instanceof DoorBlock
                ? new BlockPos[]{at, at.above()} : new BlockPos[]{at}) {
            if (!world.allowed(half) || !world.within(half) || !p.canReach(half, 0) || world.sight(half) == null) continue;
            try { hands.activate(half, true); }
            catch (Refused denied) { return false; }
            return Shelter.passage(world, at) && Shelter.open(world.state(at));
        }
        return false;
    }

    private Vec3 aim(BlockPos next, BlockPos here) {
        Vec3 center = Vec3.atBottomCenterOf(next);
        // Opening a door leaves a 3/16 slab. Steer through the centre of the *free*
        // width. Hold that line until the back of the player clears the frame.
        BlockPos door = world.state(next).getBlock() instanceof DoorBlock ? next :
                world.state(here).getBlock() instanceof DoorBlock ? here : null;
        if (door == null) return center;
        var s = world.state(door);
        if (!s.getValue(DoorBlock.OPEN)) return center;
        var shape = s.getCollisionShape(world.level, door);
        if (shape.isEmpty()) return center;
        var box = shape.bounds();
        return center.add((1 - box.maxX - box.minX) * .115, 0, (1 - box.maxZ - box.minZ) * .115);
    }

    private boolean advance(BlockPos here) {
        while (!path.isEmpty()) {
            Edge edge = path.peek();
            BlockPos next = pos(edge.to());
            if (next.distSqr(here) > 9 || p.tickCount - lastAdvance > 65 || !diagonal(here, next)) return blocked(next);
            if (edge.edit() == Edit.MINE && !world.clear(pos(edge.target()))) {
                var target = pos(edge.target());
                if (target.equals(destination) || !world.harvest(target, true) || !world.safeToBreak(target)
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
                if (!world.footing(next.below()) || !open(next)) return blocked(next);
            } else if (!world.walkable(next)) return blocked(next);
            Vec3 target = aim(next, here);
            Vec3 delta = target.subtract(p.position());
            double rise = world.surface(next) - p.getY();
            var it = path.iterator();
            it.next();
            var following = it.hasNext() ? it.next() : null;
            boolean straight = Stride.straight(point(here), edge, following);
            if (delta.horizontalDistanceSqr() < (straight ? .116 : .044) && Math.abs(rise) < .55 && p.onGround()) {
                path.remove();
                lastAdvance = p.tickCount;
                misses = 0;
                continue;
            }
            boolean jump = rise > .60;
            hands.look(target.add(0, p.getEyeHeight(), 0));
            p.setJumping(jump || p.isInWater());
            p.zza = jump || straight ? 1.0f : (float)Math.min(1, delta.horizontalDistance() * 1.65);
            sprint = !jump && running(point(here), delta);
            return false;
        }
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
