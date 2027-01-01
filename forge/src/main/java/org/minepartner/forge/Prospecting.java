package org.minepartner.forge;

import com.google.gson.JsonObject;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.FallingBlock;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import org.minepartner.forge.Route.Point;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Excavation.*;
import static org.minepartner.forge.Json.*;
import static org.minepartner.forge.Navigation.*;

/** Player-requested prospecting. All cuts still go through ordinary natural gathering checks. */
final class Prospecting {
    private final Fieldwork work;
    private final Provision provision;
    private final Terrain world;
    private final Equipment gear;
    private final ServerPlayer player;
    private final String item, source;
    private final int target, level, initial;
    private final BlockPos origin;
    private final Set<BlockPos> supports = new HashSet<>();
    private final Set<Point> preserved = new HashSet<>();
    private BlockPos anchor, ore, approach;
    private Direction forward;
    private Face face;
    private int steps, mined, lastCount, searches;
    private boolean awaitOre, moving, leaving, cutting;

    Prospecting(Fieldwork work, Provision provision, String item, int count) {
        this.work = work;
        this.provision = provision;
        world = work.world;
        gear = work.gear;
        player = work.player;
        require(world.level.dimension().equals(Level.OVERWORLD), "开矿道只适用于主世界矿物");
        this.item = item;
        source = Mining.SOURCE.get(item);
        level = LEVELS.get(item);
        target = count;
        initial = gear.count(item);
        origin = world.feet(player).immutable();
        forward = player.getDirection();
    }

    private boolean within(BlockPos pos) {
        return origin.distSqr(pos) <= (double)work.rules.range * work.rules.range && world.loaded(pos);
    }

    private boolean acceptable(BlockPos pos) {
        return within(pos) && !supports.contains(pos) && world.allowed(pos)
                && world.safeToBreak(pos) && world.harvest(pos, false);
    }

    private BlockPos visibleOre() {
        // Survey checks exposure and eye rays before invoking the harvesting predicate.
        int radius = steps == 0 ? 16 : 4;
        var found = work.survey.nearest(source, radius, this::acceptable);
        var deep = work.survey.nearest("deepslate_" + source, radius, this::acceptable);
        var feet = world.feet(player);
        return deep == null || (found != null && found.distSqr(feet) <= deep.distSqr(feet)) ? found : deep;
    }

    private void roomFor(String drop) {
        if (gear.freeSlots() > 0) return;
        if (gear.mergeable()) gear.compact();
        require(gear.fits(List.of(new ItemStack(Catalog.item(drop)))), "矿道采掘需要背包空间，请先整理或存放物品");
    }

    private boolean extract() {
        var block = world.state(ore);
        require(Mining.accepts(source, id(block)) && acceptable(ore), "矿石已变化或受到保护");
        if (!provision.prepareGather(source)) return false;
        if (!work.approach(ore, false)) return false;
        roomFor(item);
        int before = gear.count(item);
        if (work.hands.mine(ore, Hands.Purpose.GATHER, id(block), item)) {
            mined++;
            work.survey.forget(ore);
            work.awaitPickup(ore, item);
            lastCount = before;
            awaitOre = true;
            ore = null;
        }
        return false;
    }

    private boolean safe(Face next) {
        var floor = pos(next.landing()).below();
        return Excavation.safe(next, q -> {
            var at = pos(q);
            if (!within(at) || world.history.atHome(at) || world.built(at)) return Tile.UNSAFE;
            var block = world.state(at);
            if (at.equals(floor)) {
                return world.floor(at) && !(block.getBlock() instanceof FallingBlock) ? Tile.SUPPORT : Tile.UNSAFE;
            }
            if (block.isAir()) return Tile.AIR;
            // Treat natural ore and rock alike while checking an unopened face.
            // Only direct sight may reveal which mineral it contains.
            if ((!Terrain.SOIL.contains(id(block)) && !block.is(net.minecraftforge.common.Tags.Blocks.ORES))
                    || block.getBlock() instanceof FallingBlock || !acceptable(at))
                return Tile.UNSAFE;
            return Tile.EARTH;
        });
    }

    private Face choose() {
        for (var direction : List.of(forward, forward.getClockWise(), forward.getCounterClockWise(), forward.getOpposite())) {
            var next = face(point(anchor), direction.getStepX(), direction.getStepZ(), level);
            if (supports.contains(pos(next.landing()).below()) || !next.avoids(preserved) || !safe(next)) continue;
            forward = direction;
            return next;
        }
        return null;
    }

    private boolean start() {
        if (leaving) {
            if (!work.nav.outside()) return false;
            leaving = false;
        }
        if (approach != null) {
            if (!work.nav.go(approach, 0, false)) return false;
            approach = null;
        }
        if (!player.onGround()) return false;
        var feet = world.feet(player);
        if (world.walkable(feet) && !world.protectedSite(feet)) {
            anchor = feet.immutable();
            supports.add(anchor.below());
            face = choose();
            if (face != null) return true;
            anchor = null;
        }
        if (++searches == 1 && Shelter.indoors(world, feet)
                && (world.history.atHome(feet) || world.built(feet) || work.survey.nearest("door") != null)) {
            leaving = true;
            return false;
        }
        require(searches <= 4, "没有找到远离建筑的安全矿道入口");
        approach = work.survey.explore().stream().filter(q -> within(q) && !supports.contains(q.below())
                && !world.protectedSite(q)).findFirst().orElseThrow(() -> fail("没有找到远离建筑的安全矿道入口"));
        return false;
    }

    int gained() { return Math.max(0, gear.count(item) - initial); }

    JsonObject progress() {
        return obj("done", Math.min(gained(), target), "total", target, "advanced", steps,
                "mined", mined, "y", player.getBlockY());
    }

    JsonObject proof() {
        return obj("op", "prospect", "item", item, "gained", gained(), "steps", steps, "mined", mined);
    }

    boolean tick() {
        if (awaitOre) {
            require(gear.count(item) > lastCount, "未确认采集产物入包，请检查工具与掉落物");
            awaitOre = false;
            if (gained() >= target) return true;
        }
        if (moving) {
            var landing = pos(face.landing());
            require(safe(face) && world.walkable(landing), "矿道工作面已变化，停止下挖");
            if (!work.nav.go(landing, 0, false)) return false;
            anchor = landing;
            supports.add(anchor.below());
            face = null;
            steps++;
            moving = false;
        }
        if (ore != null) return extract();
        if (!cutting) {
            if (anchor == null && !work.survey.warmed()) return false;
            if ((ore = visibleOre()) != null) return extract();
            // A wooden pick can bootstrap a stone pick from the first descent.
            if (!provision.prepareGather("stone")) return false;
            if (anchor == null && !start()) return false;
            if (!work.nav.go(anchor, 0, false)) return false;
            if (face == null || !safe(face)) face = choose();
            require(face != null, "矿道前方没有可安全返回的工作面，停止下挖");
        }
        require(world.feet(player).equals(anchor) && player.onGround() && safe(face), "矿道工作面已变化，停止下挖");
        for (var q : face.cut()) {
            BlockPos at = pos(q);
            var s = world.state(at);
            if (s.isAir()) continue;
            require(world.sight(at) != null && world.within(at), "矿道工作面被遮挡，停止下挖");
            if (!Terrain.SOIL.contains(id(s))) {
                if (Mining.accepts(source, id(s))) {
                    ore = at;
                    return extract();
                }
                // Only remember ore after direct sight. The new face must pass
                // every check, including preserving the steps we walked down.
                preserved.add(q);
                face = choose();
                require(face != null, "矿道遇到其他矿物，保留矿脉并停止下挖");
                return false;
            }
            String drop = switch (id(s)) {
                case "stone" -> "cobblestone";
                case "deepslate" -> "cobbled_deepslate";
                case "grass_block" -> "dirt";
                default -> id(s);
            };
            roomFor(drop);
            cutting = !work.hands.mine(at, Hands.Purpose.GATHER, id(s));
            if (!cutting) work.survey.forget(at);
            return false;
        }
        moving = true;
        return false;
    }
}
