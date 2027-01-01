package org.minepartner.forge;

import com.google.gson.JsonObject;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.tags.BlockTags;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.Mob;
import net.minecraft.world.entity.NeutralMob;
import net.minecraft.world.entity.monster.Enemy;
import net.minecraft.world.entity.monster.warden.Warden;
import net.minecraft.world.level.block.DoorBlock;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.DoubleBlockHalf;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.HitResult;
import net.minecraft.world.phys.Vec3;
import net.minecraftforge.common.Tags;
import java.util.*;
import java.util.function.Predicate;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Incrementally sample loaded chunks. Positions are hints and must pass a fresh check before use. */
final class Survey {
    final ServerPlayer player;
    final Terrain world;
    final Rules rules;
    private record Seen(String name, long time) {}
    private final Map<BlockPos, Seen> seen = new LinkedHashMap<>();
    private BlockPos center;
    private Iterator<BlockPos> cursor;
    private boolean warmed;
    private long round;
    private static final Set<String> FACILITIES = Set.of("crafting_table", "furnace", "chest", "barrel",
            "stone", "deepslate", "sand", "gravel", "clay", "dirt", "water", "lava", "obsidian", "sweet_berry_bush");

    Survey(Terrain world, ServerPlayer player, Rules rules) {
        this.world = world;
        this.player = player;
        this.rules = rules;
    }

    static List<Integer> xyz(BlockPos p) { return List.of(p.getX(), p.getY(), p.getZ()); }
    static String uuid(ServerPlayer p) { return p.getUUID().toString().replace("-", ""); }

    BlockPos position(JsonObject step, String field) {
        var a = array(step, field);
        require(a.size() == 3, "坐标格式无效");
        BlockPos pos = new BlockPos(a.get(0).getAsBigDecimal().intValueExact(),
                a.get(1).getAsBigDecimal().intValueExact(), a.get(2).getAsBigDecimal().intValueExact());
        require(pos.distSqr(player.blockPosition()) <= (double) rules.range * rules.range &&
                !world.level.isOutsideBuildHeight(pos) && world.level.getWorldBorder().isWithinBounds(pos), "坐标超出范围");
        return pos;
    }

    ServerPlayer find(String name, String expected, boolean sameLevel) {
        ServerPlayer p = world.level.getServer().getPlayerList().getPlayerByName(name);
        require(p != null && p != player && !p.isRemoved() && (expected.isEmpty() ||
                uuid(p).equalsIgnoreCase(expected.replace("-", ""))), "找不到玩家或身份已变化");
        require(!sameLevel || p.level() == world.level, "目标玩家不在当前维度");
        return p;
    }

    ServerPlayer target(JsonObject args) { return find(str(args, "player"), str(args, "uuid"), true); }

    void tick() {
        if (cursor == null || !cursor.hasNext() || center.distSqr(player.blockPosition()) >= 25) {
            if (cursor != null && !cursor.hasNext()) { warmed = true; round++; }
            center = player.blockPosition();
            int r = Math.min(16, rules.range);
            cursor = BlockPos.withinManhattan(center, r, Math.min(7, r), r).iterator();
        }
        long deadline = System.nanoTime() + 750_000;
        int samples = 0;
        for (int i = 0; i < 480 && cursor.hasNext() && (i % 16 != 0 || i == 0 || System.nanoTime() < deadline); i++) {
            BlockPos p = cursor.next();
            if (p.distSqr(center) > 16 * 16 || !world.loaded(p)) continue;
            BlockState s = world.state(p);
            if (s.isAir()) continue;
            String name = id(s);
            if (!(s.is(BlockTags.LOGS) || s.is(BlockTags.DOORS) || s.is(BlockTags.BEDS) ||
                    s.is(Tags.Blocks.ORES) || s.hasBlockEntity() || name.contains(":") || FACILITIES.contains(name))) continue;
            if (!exposed(p) || world.sight(p) == null) continue;
            remember(p, name);
            if (++samples >= 12) break;
        }
    }

    private boolean exposed(BlockPos pos) {
        for (Direction d : Terrain.FACES) if (world.state(pos.relative(d)).isAir()) return true;
        return false;
    }

    void remember(BlockPos p, String name) {
        seen.remove(p);
        seen.put(p.immutable(), new Seen(name, world.level.getGameTime()));
        if (seen.size() > 768) seen.remove(seen.keySet().iterator().next());
    }

    long round() { return round; }
    boolean warmed() { return warmed; }

    List<BlockPos> ordered() {
        BlockPos from = player.blockPosition();
        return seen.keySet().stream().sorted(Comparator.comparingDouble(from::distSqr)).toList();
    }

    void forget(BlockPos pos) { seen.remove(pos); }

    private boolean possible(String name, String key) {
        return name.equals(key) || (key.equals("logs") && timber(name)) ||
                (key.equals("bed") && name.endsWith("_bed")) ||
                ((key.equals("door") || key.equals("wooden_door")) && name.endsWith("_door"));
    }

    BlockPos nearest(String name, int range, Predicate<BlockPos> test) {
        int r = Math.min(range, rules.range);
        BlockPos from = player.blockPosition();
        BlockPos nearest = null;
        double best = (double) r * r + 1;
        for (var entry : seen.entrySet()) {
            BlockPos p = entry.getKey();
            double distance = p.distSqr(from);
            if (distance >= best || !possible(entry.getValue().name, name)) continue;
            if (matches(world.state(p), name) && world.sight(p) != null && test.test(p)) {
                nearest = p;
                best = distance;
            }
        }
        if (nearest != null) return nearest;
        // Also check the immediate neighborhood, e.g. a table just placed this tick.
        for (BlockPos p : BlockPos.withinManhattan(from, Math.min(4, r), Math.min(3, r), Math.min(4, r))) {
            if (p.distSqr(from) <= (double) r * r && matches(world.state(p), name)
                    && world.sight(p) != null && test.test(p)) {
                remember(p, id(world.state(p)));
                return p.immutable();
            }
        }
        return null;
    }

    BlockPos nearest(String name) { return nearest(name, 16, p -> true); }

    boolean ripe(BlockPos p) {
        var block = world.state(p);
        return block.is(net.minecraft.world.level.block.Blocks.SWEET_BERRY_BUSH)
                && block.getValue(net.minecraft.world.level.block.SweetBerryBushBlock.AGE) >= 2
                && world.allowed(p) && !world.protectedSite(p);
    }

    BlockPos berries() { return nearest("sweet_berry_bush", 16, this::ripe); }

    BlockPos recall(String key) {
        BlockPos nearest = null;
        double best = (double) rules.range * rules.range + 1;
        for (var entry : seen.entrySet()) {
            if (!possible(entry.getValue().name, key)) continue;
            var p = entry.getKey();
            double distance = p.distSqr(player.blockPosition());
            if (distance >= best || (world.loaded(p) && !matches(world.state(p), key))) continue;
            nearest = p;
            best = distance;
        }
        return nearest;
    }

    List<JsonObject> memory(String key) {
        List<JsonObject> out = new ArrayList<>();
        Set<String> unique = new HashSet<>();
        for (BlockPos p : ordered()) {
            Seen note = seen.get(p);
            if (!key.isEmpty() && !note.name.equals(key) && !(key.equals("logs") && timber(note.name))) continue;
            if (!unique.add(note.name)) continue;
            boolean visible = p.distSqr(player.blockPosition()) <= 256 && id(world.state(p)).equals(note.name)
                    && world.sight(p) != null;
            out.add(obj("name", note.name, "pos", xyz(p), "visible", visible,
                    "age", Math.max(0, world.level.getGameTime() - note.time) / 20));
            if (out.size() >= 8) break;
        }
        return out;
    }

    static boolean hostile(LivingEntity entity, ServerPlayer p, ServerPlayer friend, boolean engage) {
        if (!(entity instanceof Mob mob) || entity instanceof Warden || !entity.isAlive()
                || entity.isAlliedTo(p) || (friend != null && entity.isAlliedTo(friend))) return false;
        if (mob.getTarget() == p || (friend != null && mob.getTarget() == friend)) return true;
        return entity instanceof Enemy && (engage || !(entity instanceof NeutralMob));
    }

    List<LivingEntity> nearby(int range) {
        return world.level.getEntitiesOfClass(LivingEntity.class, player.getBoundingBox().inflate(range),
                e -> e != player && e.isAlive() && !e.isSpectator() && !e.isInvisibleTo(player)
                        && player.distanceToSqr(e) <= range * range && player.hasLineOfSight(e))
                .stream().sorted(Comparator.comparingDouble(player::distanceToSqr)).limit(32).toList();
    }

    List<List<Object>> entities(boolean threats) {
        List<List<Object>> rows = new ArrayList<>();
        for (var e : nearby(16)) {
            if (threats && !hostile(e, player, null, false)) continue;
            rows.add(List.of(id(e), e.getBlockX(), e.getBlockY(), e.getBlockZ()));
            if (rows.size() == 12) break;
        }
        return rows;
    }

    List<BlockPos> explore() {
        List<BlockPos> points = new ArrayList<>();
        for (int angle = 0; angle < 12; angle++) {
            double rad = Math.PI * angle / 6;
            directions: for (int r : new int[]{12, 8, 5}) for (int i : new int[] { 0, 1, -1, 2, -2, 3, -3 }) {
                BlockPos p = player.blockPosition().offset((int)Math.round(r * Math.cos(rad)), i,
                        (int)Math.round(r * Math.sin(rad)));
                if (p.distSqr(player.blockPosition()) > (double)rules.range * rules.range ||
                        !world.walkable(p) || world.built(p) || world.sight(p.below()) == null) continue;
                points.add(p);
                break directions;
            }
        }
        return points;
    }

    JsonObject observe(Equipment gear) {
        List<List<Object>> blocks = new ArrayList<>(), resources = new ArrayList<>();
        Set<String> sampled = new HashSet<>(), available = new HashSet<>();
        Set<String> missing = new LinkedHashSet<>();
        int tries = 0;
        for (BlockPos p : ordered()) {
            if (player.blockPosition().distSqr(p) > 256 || ++tries > 280) break;
            BlockState s = world.state(p);
            String name = id(s);
            if (s.isAir() || !name.equals(seen.get(p).name) || available.contains(name)) continue;
            if (world.sight(p) == null) continue;
            List<Object> row = List.of(name, p.getX(), p.getY(), p.getZ());
            if (sampled.add(name)) blocks.add(row);
            if (world.harvest(p, false)) {
                if (gear.hasTool(s)) {
                    available.add(name);
                    resources.add(row);
                } else missing.add(name);
            }
            if (blocks.size() == 24 || resources.size() == 14) break;
        }
        boolean ownDoorway = doorway(true) != null;
        return obj("blocks", blocks, "resources", resources, "needsTool", missing, "entities", entities(false),
                "frontDoor", frontDoor(),
                "explore", explore().stream().map(Survey::xyz).toList(), "remembered", memory(""),
                "equipment", gear.snapshot(), "upgrades", gear.hasUpgrade(), "nextTool", gear.nextTool(),
                "indoors", Shelter.indoors(world, world.feet(player)), "freeSlots", gear.freeSlots(),
                "mergeable", gear.mergeable(), "safeFood", gear.foodCount(),
                "ripeBerries", rules.interact && rules.dig && berries() != null,
                "foodDrop", world.level.getEntitiesOfClass(net.minecraft.world.entity.item.ItemEntity.class,
                        player.getBoundingBox().inflate(12), e -> e.isAlive() && player.hasLineOfSight(e)
                        && gear.safeFood(e.getItem())).size() > 0,
                "scanning", !warmed, "doorway", ownDoorway || doorway() != null, "ownDoorway", ownDoorway);
    }

    private boolean jamb(BlockPos pos, boolean own) {
        var s = world.state(pos);
        return (!own || world.history.frame(pos, player.getUUID())) && !s.hasBlockEntity() && !s.is(BlockTags.DOORS)
                && world.floor(pos) && (world.feature(pos) || Terrain.SOIL.contains(id(s)) || s.is(BlockTags.LOGS));
    }

    Direction frameAxis(BlockPos p, boolean own) {
        if (own && (world.history.atHome(p) || world.history.atHome(p.above()))) return null;
        if (!world.state(p).isAir() || !world.state(p.above()).isAir() || !world.floor(p.below())
                || !jamb(p.above(2), own) || !world.allowed(p) || !world.allowed(p.above())) return null;
        for (Direction d : new Direction[] {Direction.NORTH, Direction.EAST}) {
            var left = p.relative(d);
            var right = p.relative(d.getOpposite());
            if (jamb(left, own) && jamb(right, own) && jamb(left.above(), own) && jamb(right.above(), own)
                    && world.stand(p.relative(d.getClockWise())) && world.stand(p.relative(d.getCounterClockWise())))
                return d;
        }
        return null;
    }

    BlockPos doorway(boolean own) {
        for (BlockPos p : BlockPos.withinManhattan(player.blockPosition(), 6, 2, 6)) {
            if (own && !world.history.frame(p.above(2), player.getUUID())) continue;
            if (frameAxis(p, own) != null && world.sight(p.below()) != null) return p.immutable();
        }
        return null;
    }

    BlockPos doorway() { return doorway(false); }

    JsonObject block(BlockPos p) {
        require(p != null && world.loaded(p) && player.blockPosition().distSqr(p) <= (double) rules.range * rules.range
                && world.sight(p) != null, "附近没有看到指定方块");
        return obj("name", id(world.state(p)), "pos", xyz(p), "placed", world.history.has(p),
                "natural", world.harvest(p, false), "blockEntity", world.state(p).hasBlockEntity());
    }

    JsonObject focus(ServerPlayer p) {
        HitResult hit = p.pick(Math.min(6, p.getBlockReach()), 1, false);
        require(hit.getType() == HitResult.Type.BLOCK, "请重新指向方块");
        BlockPos pos = ((BlockHitResult) hit).getBlockPos();
        require(pos.distSqr(player.blockPosition()) <= (double) rules.range * rules.range, "坐标超出范围");
        return obj("name", id(world.state(pos)), "pos", xyz(pos));
    }

    boolean completeDoor(BlockPos p) {
        var s = world.state(p);
        if (!(s.getBlock() instanceof DoorBlock)) return false;
        var half = s.getValue(DoorBlock.HALF);
        var pair = world.state(half == DoubleBlockHalf.UPPER ? p.below() : p.above());
        return pair.is(s.getBlock()) && pair.getValue(DoorBlock.HALF) != half;
    }

    JsonObject frontDoor() {
        int r = Math.min(6, rules.range);
        double yaw = Math.toRadians(player.getYRot());
        double fx = -Math.sin(yaw), fz = Math.cos(yaw);
        Vec3 eye = player.getEyePosition();
        var from = player.blockPosition();
        BlockPos found = null;
        for (BlockPos base : BlockPos.withinManhattan(from, r, 2, r)) {
            if (!SiteCheck.ahead(fx, fz, base.getX()+0.5-eye.x, base.getY()+1-eye.y,
                    base.getZ()+0.5-eye.z, r)) continue;
            var s = world.state(base);
            if (!(s.getBlock() instanceof DoorBlock) || s.getValue(DoorBlock.HALF) != DoubleBlockHalf.LOWER
                    || !completeDoor(base)) continue;
            BlockPos visible = null;
            for (BlockPos part : new BlockPos[]{base, base.above()}) {
                if (part.distSqr(from) <= r*r && world.sight(part) != null) { visible = part; break; }
            }
            if (visible == null) continue;
            if (found != null) return null; // Do not use a material filter to guess between adjacent doors.
            found = visible.immutable();
        }
        return found == null ? null : obj("name", id(world.state(found)), "pos", xyz(found));
    }

    JsonObject relative(String key, String relation) {
        List<BlockPos> found = new ArrayList<>();
        for (BlockPos p : BlockPos.withinManhattan(player.blockPosition(), 6, 3, 6)) {
            BlockState s = world.state(p);
            if (!matches(s, key)) continue;
            if (s.getBlock() instanceof DoorBlock && world.state(p.below()).is(s.getBlock())) continue;
            Vec3 delta = Vec3.atCenterOf(p).subtract(player.getEyePosition());
            if (delta.lengthSqr() > 36 || world.sight(p) == null) continue;
            if (relation.equals("front") && player.getLookAngle().dot(delta.normalize()) < 0.78) continue;
            if (relation.equals("entrance") && Arrays.stream(Terrain.SIDES)
                    .noneMatch(d -> world.state(p.relative(d)).is(BlockTags.DOORS))) continue;
            found.add(p.immutable());
        }
        require(found.size() == 1, "没有唯一目标，请用准星指向方块");
        return block(found.get(0));
    }
}
