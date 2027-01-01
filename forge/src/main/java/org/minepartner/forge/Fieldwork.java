package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.common.Tags;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.phys.Vec3;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.function.Predicate;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Reusable bounded search / approach / harvest cycle for both direct and provisioned jobs. */
final class Fieldwork {
    final Survey survey;
    final Equipment gear;
    final Navigation nav;
    final Hands hands;
    final ServerPlayer player;
    final Terrain world;
    final Rules rules;
    private final Mining vein = new Mining();
    private String wanted = "";
    private BlockPos selected, walkTo;
    private boolean entering;
    private boolean leaving, wentOut;
    private final List<BlockPos> visited = new ArrayList<>();
    private long startedScan = -1;
    private BlockPos pickup;
    private int pickupUntil;
    private String desiredDrop = "";

    Fieldwork(Survey survey, Equipment gear, Navigation nav, Hands hands) {
        this.survey = survey;
        this.gear = gear;
        this.nav = nav;
        this.hands = hands;
        player = survey.player;
        world = survey.world;
        rules = survey.rules;
    }

    void clear() {
        vein.clear();
        resetTarget();
    }

    private void resetTarget() {
        wanted = "";
        selected = walkTo = pickup = null;
        entering = false;
        leaving = wentOut = false;
        visited.clear();
        startedScan = -1;
    }

    boolean approach(BlockPos pos, boolean editing) {
        if (world.within(pos) && world.sight(pos) != null) return true;
        boolean there = nav.go(pos, 2.4, editing);
        if (there) throw fail("目标被遮挡");
        return false;
    }

    enum Search {
        SEEK, REVISIT, BED, GATHER, EXACT_DROP, ORDERED;

        boolean variants(String key) {
            return (this == SEEK || this == GATHER) && Mining.accepts(key, "deepslate_" + key);
        }
    }

    BlockPos seek(String key, boolean revisit) {
        return search(key, revisit ? Search.REVISIT : Search.SEEK);
    }

    BlockPos findBed() {
        return search("bed", Search.BED);
    }

    private boolean suitable(BlockPos pos) {
        return world.harvest(pos, false) && world.safeToBreak(pos) && world.allowed(pos);
    }

    private BlockPos search(String key, Search mode) {
        require(Rules.valid(key), "无效的物品标识");
        boolean harvest = mode == Search.GATHER || mode == Search.EXACT_DROP;
        boolean forSleep = mode == Search.BED;
        boolean family = mode.variants(key);
        if (!wanted.equals(key)) {
            resetTarget();
            wanted = key;
            if (harvest) {
                var next = vein.next(key, Navigation.point(player.blockPosition()), point -> {
                    BlockPos candidate = Navigation.pos(point);
                    return world.within(candidate) && world.state(candidate).is(Tags.Blocks.ORES)
                            && (family ? Mining.accepts(key, id(world.state(candidate))) : key.equals(id(world.state(candidate))))
                            && world.sight(candidate) != null
                            && suitable(candidate);
                });
                if (next != null) selected = Navigation.pos(next);
            }
        }
        if (selected == null) {
            if (mode == Search.REVISIT) {
                selected = survey.recall(key);
                require(selected != null, "没有对应的地点记忆");
            } else {
                if (leaving) {
                    if (!nav.outside()) return null;
                    leaving = false;
                    wentOut = true;
                    startedScan = survey.round();
                }
                if (entering) {
                    // A bed behind a corner may be invisible from every outdoor
                    // viewpoint. Try a reachable indoor landing once, then scan.
                    try {
                        if (!nav.inside()) return null;
                    } catch (Refused noEntrance) {
                        nav.clear();
                    }
                    entering = false;
                    startedScan = survey.round();
                }
                if (walkTo != null) {
                    if (!nav.go(walkTo, 1, !forSleep)) return null;
                    walkTo = null;
                    startedScan = survey.round();
                }
                if (startedScan < 0) startedScan = survey.warmed() ? survey.round() - 1 : survey.round();
                if (startedScan == survey.round() && player.tickCount % 8 != 0) return null;
                if (mode == Search.ORDERED) {
                    // A counted demolition stays local. It cannot turn into exploration across a village.
                    selected = survey.nearest(key, 6, pos -> world.within(pos) && world.safeToBreak(pos));
                    require(selected != null, "指定位置没有看到对应方块，可以指着它再叫我拆");
                } else {
                    Predicate<BlockPos> test = pos -> forSleep ? Shelter.availableBed(world, pos)
                            : !(harvest || key.equals("logs")) || suitable(pos);
                    selected = survey.nearest(key, 16, test);
                    if (forSleep && selected == null && survey.nearest(key) != null)
                        throw fail("附近看见的床已被占用、不完整或不允许使用");
                    if (family) {
                        var deep = survey.nearest("deepslate_" + key, 16, test);
                        if (deep != null && (selected == null ||
                                deep.distSqr(player.blockPosition()) < selected.distSqr(player.blockPosition())))
                            selected = deep;
                    }
                }
                if (selected == null) {
                    if (survey.round() == startedScan) return null;
                    if ((harvest || key.equals("logs") || key.endsWith("_ore"))
                            && !wentOut && Shelter.indoors(world, world.feet(player))
                            && (key.equals("logs") || timber(key) || Rules.mystical(key) || survey.nearest("door") != null)) {
                        leaving = true;
                        return null;
                    }
                    if (forSleep && visited.isEmpty() && !Shelter.indoors(world, world.feet(player))) {
                        visited.add(player.blockPosition());
                        entering = true;
                        return null;
                    }
                    require(visited.size() < 5, "附近没有看到指定方块");
                    var options = survey.explore().stream().filter(q -> visited.stream().noneMatch(v -> q.distSqr(v) < 25)).toList();
                    require(!options.isEmpty(), "附近没有看到指定方块");
                    visited.add(player.blockPosition());
                    walkTo = options.get(0);
                    startedScan = survey.round();
                    return null;
                }
            }
        }
        if (!world.within(selected)) {
            nav.go(selected, 2, !forSleep);
            return null;
        }
        var block = world.state(selected);
        require(matches(block, key) || (family && Mining.accepts(key, id(block))), "目标方块已变化");
        if (world.sight(selected) == null) {
            if (!approach(selected, false)) return null;
        }
        return selected;
    }

    boolean gather(String key, boolean order, String drop) {
        require(rules.dig, "已关闭采掘");
        BlockPos target = search(key, order ? Search.ORDERED : key.equals(drop) ? Search.EXACT_DROP : Search.GATHER);
        if (target == null) return false;
        require(!target.equals(player.blockPosition().below()), "不会挖脚下的支撑块");
        var block = world.state(target);
        if (!hands.mine(target, order ? Hands.Purpose.ORDER : Hands.Purpose.GATHER, id(block), drop)) return false;
        if (!order && block.is(Tags.Blocks.ORES)) vein.mined(key, Navigation.point(target));
        else vein.clear();
        survey.forget(target);
        resetTarget();
        awaitPickup(target, drop);
        return true;
    }

    void awaitPickup(BlockPos pos, String name) {
        pickup = pos.immutable();
        pickupUntil = player.tickCount + 55;
        desiredDrop = name;
    }

    boolean pendingPickup() { return pickup != null; }

    boolean collectDrops() {
        if (pickup == null) return false;
        ItemEntity entity = nearestItem(e -> e.blockPosition().distSqr(pickup) <= 9 &&
                (desiredDrop.isEmpty() || matches(e.getItem(), desiredDrop)));
        if (player.tickCount >= pickupUntil || (entity == null && player.tickCount >= pickupUntil - 49)) {
            pickup = null;
            return false;
        }
        if (entity != null && player.distanceToSqr(entity) > 1.4) {
            BlockPos ground = entity.blockPosition();
            if (world.stand(ground)) nav.go(ground, 0, false);
            else if (world.stand(ground.below())) nav.go(ground.below(), 0, false);
            else if (world.state(ground).is(net.minecraft.world.level.block.Blocks.SWEET_BERRY_BUSH)) {
                // Reach from the side. Don't path onto the thorns to pick up fruit.
                var spot = java.util.Arrays.stream(Terrain.SIDES).map(ground::relative)
                        .filter(world::walkable).min(Comparator.comparingDouble(q -> q.distSqr(player.blockPosition())));
                if (spot.isPresent()) nav.go(spot.get(), 0, false);
            }
        }
        return true;
    }

    ItemEntity nearestItem(Predicate<ItemEntity> predicate) {
        return world.level.getEntitiesOfClass(ItemEntity.class, player.getBoundingBox().inflate(12),
                e -> e.isAlive() && player.hasLineOfSight(e) && predicate.test(e)).stream()
                .min(Comparator.comparingDouble(player::distanceToSqr)).orElse(null);
    }

    boolean stationSite(BlockPos pos) {
        return world.loaded(pos) && world.stand(pos) && world.state(pos).isAir() && world.state(pos.above()).isAir()
                && Terrain.SOIL.contains(id(world.state(pos.below()))) && world.allowed(pos)
                && world.allowed(pos.below()) && !world.protectedSite(pos);
    }

    BlockPos safeSite() {
        var from = player.blockPosition();
        for (BlockPos pos : BlockPos.withinManhattan(from, 3, 1, 3)) {
            double distance = from.distSqr(pos);
            if (distance < 2 || distance > (double) rules.range * rules.range || !world.within(pos)
                    || !stationSite(pos) || world.support(pos, false) == null) continue;
            return pos.immutable();
        }
        // If home surrounds the player, approach a loaded outdoor site without editing the route.
        for (var pos : world.history.plots(from, 1, 1, 1, rules.range))
            if (stationSite(pos) && (!world.within(pos) || world.support(pos, false) != null)) return pos;
        throw fail("附近没有安全施工空地");
    }

    boolean place(BlockPos pos, String key, Hands.Site site) {
        if (!world.within(pos)) {
            nav.go(pos, 2, false);
            return false;
        }
        require(world.state(pos).isAir(), "工地被方块占用，不会强拆");
        if (player.getBoundingBox().intersects(new net.minecraft.world.phys.AABB(pos)) || world.support(pos, false) == null) {
            BlockPos around = workSpot(pos);
            if (around != null && !around.equals(player.blockPosition())) {
                nav.go(around, 0, false);
                return false;
            }
            throw fail("缺少可达支撑面");
        }
        hands.place(pos, key, site);
        return true;
    }

    private BlockPos workSpot(BlockPos p) {
        BlockPos best = null;
        double score = Double.MAX_VALUE;
        for (BlockPos q : BlockPos.withinManhattan(p, 3, 3, 3)) {
            if (!world.stand(q) || p.equals(q) || p.equals(q.above()) || q.equals(player.blockPosition())) continue;
            Vec3 eyes = Vec3.atBottomCenterOf(q).add(0, player.getEyeHeight(), 0);
            double d = eyes.distanceToSqr(Vec3.atCenterOf(p));
            if (d >= 18 || d < 1.4) continue;
            double cost = player.blockPosition().distSqr(q) + d;
            if (cost < score) { score = cost; best = q.immutable(); }
        }
        return best;
    }
}
