package org.minepartner.forge;

import com.google.gson.JsonObject;
import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.entity.monster.Creeper;
import net.minecraft.world.level.block.DoorBlock;
import net.minecraft.world.phys.Vec3;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;
import static org.minepartner.forge.Survey.*;

final class Step {
    private final Pilot pilot;
    private final Fieldwork work;
    private final Hands hands;
    private final Equipment gear;
    private final Survey survey;
    private final ServerPlayer p;
    private final JsonObject args;
    private final String op, item;
    private final int count, started, goal;
    private final boolean autonomous;
    private final Provision provision;
    private BlockPos destination;
    private Shelter.Entry entrance;
    private BlockPos threshold, landing;
    private boolean crossed;
    private List<BlockPos> area;
    private int done, cursor;
    private int initial;
    private int hitCount;
    private boolean engaged;
    private String door, pickupItem;
    private Blueprint build;
    private Prospecting prospect;
    private LivingEntity monster;
    private ItemEntity drop;
    Delivery delivery;
    String detail = "已完成";
    private JsonObject proof;

    Step(Pilot pilot, JsonObject args, boolean autonomous) {
        this.pilot = pilot;
        this.args = args;
        this.autonomous = autonomous;
        work = pilot.work;
        p = pilot.player;
        survey = pilot.survey;
        gear = pilot.gear;
        hands = pilot.hands;
        provision = new Provision(work, pilot.recipes);
        op = str(args, "op");
        item = str(args, "item");
        count = num(args, "count", 1);
        started = p.tickCount;
        if (args.has("pos")) destination = survey.position(args, "pos");
        int before = item.isEmpty() ? 0 : gear.count(item);
        goal = (op.equals("obtain") && !yes(args, "fresh")) ? count : Math.addExact(before, count);
        if (op.equals("give")) delivery = new Delivery(work, args);
        if (op.equals("prospect")) prospect = new Prospecting(work, provision, item, count);
        if (op.equals("design") || op.equals("build") || op.equals("supply") || op.equals("prepare"))
            build = new Blueprint(work, args);
    }

    String suppliedWood() {
        return build != null && (op.equals("supply") || op.equals("prepare")) ? build.wood : "";
    }

    void progress(JsonObject data) {
        if (build != null) {
            if (build.origin() != null) data.add("origin", GSON.toJsonTree(build.origin()));
            data.addProperty("wood", build.wood);
            if (op.equals("build") || op.equals("design")) data.add("progress", build.progress());
        } else if (prospect != null) {
            data.add("progress", prospect.progress());
        } else if (op.equals("obtain")) {
            data.add("progress", obj("done", Math.min(goal, gear.count(item)), "total", goal));
        } else if (count > 1 || area != null) {
            data.add("progress", obj("done", done, "total", area != null ? area.size() : count));
        }
    }

    void terminal(JsonObject result) {
        if (proof != null) result.add("proof", proof);
        if (build != null) {
            if (build.origin() != null) result.add("origin", GSON.toJsonTree(build.origin()));
            result.addProperty("wood", build.wood);
        }
    }

    boolean tick() {
        int age = p.tickCount - started;
        require(age <= 18000 || op.equals("wait"), "任务超时");
        if (work.collectDrops()) return false;
        if (provision.tick()) return false;
        switch (op) {
            case "wait": return age >= 20L * num(args, "seconds", 1);
            case "wave", "look", "come", "follow", "guard": {
                var target = survey.target(args);
                require(target.isAlive() && !target.isSpectator(), "目标玩家不可用");
                hands.look(target.getEyePosition());
                if (op.equals("come")) {
                    var crossing = Shelter.separation(work.world, p, target);
                    if (crossing != Shelter.Separation.NONE) {
                        work.nav.toward(target, crossing);
                        return false;
                    }
                    return work.nav.go(work.world.feet(target), 2.1, true);
                }
                if (op.equals("wave")) p.swing(InteractionHand.MAIN_HAND);
                if (op.equals("guard") || op.equals("follow")) {
                    pilot.follow(target, op);
                    detail = op.equals("guard") ? "已开始护卫" : "已开始跟随";
                }
                return true;
            }
            case "go": return work.nav.go(destination, 0, true);
            case "face": hands.look(Vec3.atCenterOf(destination)); return true;
            case "jump": {
                if (age > 0 && !p.onGround()) return true;
                require(age < 30, "没有找到安全起跳位置");
                p.setJumping(true);
                return false;
            }
            case "dance": {
                p.setYRot(p.getYRot() + 20);
                p.setYHeadRot(p.getYRot());
                p.setJumping(age % 12 < 2);
                if (age % 8 == 0) p.swing(InteractionHand.MAIN_HAND);
                return age > 40;
            }
            case "seek", "revisit": {
                var at = work.seek(item, op.equals("revisit"));
                if (at == null) return false;
                hands.look(Vec3.atCenterOf(at));
                detail = "找到了 " + id(work.world.state(at)) + "，我在旁边";
                return true;
            }
            case "gear": gear.upgradeAll(); detail = "已核对护具和盾牌"; return true;
            case "organize": {
                int gained = gear.compact();
                int free = gear.freeSlots();
                detail = "已整理背包，腾出 " + gained + " 格，剩余空位 " + free + " 格";
                proof = obj("op", "organize", "gained", gained, "free", free);
                return true;
            }
            case "equip": {
                if (args.has("hand")) detail = gear.light(item, str(args, "hand").equals("stow"));
                else { gear.hold(item); detail = "已手持 " + item; }
                return true;
            }
            case "eat": {
                if (!engaged) {
                    initial = p.getFoodData().getFoodLevel();
                    require(gear.eat(), "暂时不饿或没有合适食物");
                    engaged = true;
                }
                if (p.isUsingItem()) return false;
                require(p.getFoodData().getFoodLevel() > initial, "未确认进食");
                return true;
            }
            case "exit": return args.has("player") ? together(age, true) : exit();
            case "enter": {
                if (args.has("player")) return together(age, false);
                if (destination == null) {
                    if (!work.nav.inside()) return false;
                    var at = work.world.feet(p);
                    require(Shelter.insideLanding(work.world, at), "未确认已进入屋内");
                    detail = "已进屋";
                    proof = obj("op", "enter", "inside", xyz(at));
                    return true;
                }
                if (entrance == null) {
                    entrance = Shelter.entrance(survey, destination, item, true);
                    require(entrance != null, "附近没有能确认通向室内的入口");
                    if (entrance.already()) {
                        detail = "已经在屋内";
                        proof = obj("op", "enter", "inside", xyz(p.blockPosition()));
                        return true;
                    }
                }
                require(id(work.world.state(entrance.door())).equals(entrance.material()), "入口已变化，请重新指向门");
                require(work.world.walkable(entrance.inside()) && Shelter.covered(work.world, entrance.inside()),
                        "屋内没有可安全站立的位置");
                if (!crossed) {
                    if (!work.nav.go(entrance.door(), 0, false)) return false;
                    crossed = true;
                }
                if (!work.nav.go(entrance.inside(), 0, false)) return false;
                require(work.world.feet(p).equals(entrance.inside()), "未确认已进入屋内");
                detail = "已进屋";
                proof = obj("op", "enter", "inside", xyz(entrance.inside()));
                return true;
            }
            case "bedspawn", "sleep": {
                require(work.world.level.dimensionType().bedWorks(), "当前维度不能睡床");
                var bed = destination == null ? work.findBed() : destination;
                if (bed == null) return false;
                var head = Shelter.bedHead(work.world, bed, item);
                // The server checks sleeping range from the head, even when we click the foot.
                if (!work.nav.go(head, 2, false)) return false;
                if (!work.approach(bed, false)) return false;
                hands.activate(bed, true);
                if (op.equals("bedspawn")) {
                    if (p.isSleeping()) p.stopSleepInBed(false, true);
                    require(p.getRespawnDimension().equals(work.world.level.dimension())
                            && head.equals(p.getRespawnPosition()), "未收到重生点确认，可能已设置或被服务器拒绝");
                    detail = "已确认这张床是我的重生点";
                    proof = obj("op", "bedspawn", "head", xyz(head), "confirmed", true);
                    return true;
                }
                require(p.isSleeping(), "现在不能睡觉");
                detail = "已经躺下了";
                return true;
            }
            case "wake": {
                if (p.isSleeping()) p.stopSleepInBed(false, true);
                return !p.isSleeping();
            }
            case "use": {
                if (engaged) return !p.isUsingItem();
                var stack = gear.hold(item);
                require(p.gameMode.useItem(p, work.world.level, stack, InteractionHand.MAIN_HAND).consumesAction(),
                        "目标未接受交互");
                engaged = true;
                return !p.isUsingItem();
            }
            case "activate": {
                if (!work.approach(destination, false)) return false;
                require(item.isEmpty() || matches(work.world.state(destination), item), "目标方块已变化");
                if (work.world.state(destination).getBlock() instanceof net.minecraft.world.level.block.BedBlock)
                    Shelter.bedHead(work.world, destination, item);
                hands.activate(destination, false);
                detail = "已右键交互，未操作界面";
                return true;
            }
            case "pickup": return pickup();
            case "attack", "clear": return attack();
            case "retreat": return pilot.combat.retreat(pilot.combat.threat(12, null, "", false));
            case "disengage": pilot.disengage(); return true;
            case "collect": {
                if (done >= count) { detail = "已采掘 " + item + " ×" + done; return true; }
                boolean ordered = yes(args, "ordered") && !autonomous;
                if (!ordered && !provision.prepareGather(item)) return false;
                if (work.gather(item, ordered, ordered ? "" : Mining.rawDrop(item))) done++;
                return false;
            }
            case "prospect": {
                if (!prospect.tick()) return false;
                proof = prospect.proof();
                detail = "已采掘 " + item + " ×" + prospect.gained();
                return true;
            }
            case "dig": return dig();
            case "place": {
                if (destination == null && item.endsWith("_door")) return door();
                require(destination != null, "缺少放置位置");
                if (!work.place(destination, item, autonomous || yes(args, "autoSite")
                        ? Hands.Site.WILD : Hands.Site.PLAYER)) return false;
                detail = "已放置 " + item;
                return true;
            }
            case "door": return door();
            case "obtain", "craft", "make": {
                if (!provision.provide(item, goal, op, yes(args, "bench"))) return false;
                int held = gear.count(item);
                require(held >= goal, "未确认目标数量，请先核对背包");
                detail = op.equals("obtain") ? "已备齐 " + item + " ×" + held + "，目标 " + count :
                        "已合成 " + item + " ×" + (held - goal + count);
                proof = obj("op", op, "item", item, "target", count, "held", held);
                return true;
            }
            case "smelt": {
                if (done == count) { detail = "已完成熔炼并取出产物"; return true; }
                provision.smelt(item);
                if (provision.busy()) done++;
                return false;
            }
            case "give": {
                if (!delivery.tick(work)) return false;
                proof = delivery.proof();
                detail = "看到 " + delivery.player() + " 拾取了对应物品 ×" + count;
                return true;
            }
            case "supply", "prepare": {
                if (!build.supply(provision, op.equals("supply"))) return false;
                proof = obj("op", op, "name", build.name, "wood", build.wood, "stock", gear.stock());
                detail = "已备齐 " + build.name + " 蓝图材料 ×" +
                        build.needs.values().stream().mapToInt(Integer::intValue).sum();
                return true;
            }
            case "build", "design": return build.build();
            default: throw fail("当前 Forge 伙伴不支持该动作");
        }
    }

    private boolean together(int age, boolean out) {
        var target = survey.target(args);
        require(target.isAlive() && !target.isSpectator(), "目标玩家不可用");
        require(age < 1800, out ? "还没能一起出屋，后续动作未执行" : "还没能一起进屋，后续动作未执行");
        var world = work.world;
        var here = world.feet(p);
        var there = world.feet(target);
        var crossing = Shelter.separation(world, p, target);
        if (crossing != Shelter.Separation.NONE) work.nav.toward(target, Shelter.Separation.ROOM);
        else if (p.distanceToSqr(target) > 9) work.nav.go(there, 2, false);
        else {
            work.nav.clear();
            if (out ? Shelter.outside(world, here) && Shelter.outside(world, there)
                    : Shelter.indoors(world, here) && Shelter.indoors(world, there)) {
                detail = out ? "已跟着你出屋" : "已跟着你进屋";
                proof = obj("op", op, out ? "outside" : "inside", xyz(here), "player", str(args, "player"));
                return true;
            }
        }
        return false;
    }

    private boolean exit() {
        var world = work.world;
        var here = world.feet(p);
        if (destination != null) {
            var base = Shelter.pointedDoor(survey, destination, item);
            if (threshold == null) {
                var axis = world.state(base).getValue(DoorBlock.FACING);
                double side = p.position().subtract(Vec3.atCenterOf(base)).dot(Vec3.atLowerCornerOf(axis.getNormal()));
                require(Math.abs(side) >= .10, "请站到门的一侧再指定出口");
                landing = Shelter.landing(world, base.relative(side > 0 ? axis.getOpposite() : axis));
                require(landing != null, "门外没有可安全站立的位置");
                threshold = base;
            }
            if (!crossed) {
                if (!work.nav.go(threshold, 0, false)) return false;
                crossed = true;
            }
            if (landing != null) {
                if (!work.nav.go(landing, 0, false)) return false;
                landing = null;
                work.nav.exclude(threshold);
            }
        }
        if (!work.nav.outside()) return false;
        require(Shelter.outside(world, here), "未确认已到达室外");
        proof = obj("op", "exit", "outside", xyz(here));
        detail = "已到室外";
        return true;
    }

    private boolean pickup() {
        if (drop == null) {
            drop = work.nearestItem(e -> !autonomous || p.getFoodData().getFoodLevel() >= 18
                    || gear.foodCount() > 0 || gear.safeFood(e.getItem()));
            require(drop != null, "附近没有可拾取物品");
            initial = gear.count(id(drop.getItem()));
            pickupItem = id(drop.getItem());
        }
        if (!drop.isAlive()) {
            require(gear.count(pickupItem) > initial, "未确认采集产物入包，请检查工具与掉落物");
            detail = "已拾取 " + pickupItem;
            return true;
        }
        if (p.distanceToSqr(drop) > 1.25) work.nav.go(drop.blockPosition(), 0, false);
        require(p.tickCount - started < 280, "无法拾取，请检查背包和物品归属");
        return false;
    }

    private boolean attack() {
        if (monster != null && monster.isDeadOrDying()) {
            require(engaged, "尚未交战，目标已死亡");
            done++;
            monster = null;
            engaged = false;
        }
        if (done == (op.equals("attack") ? 1 : count)) {
            detail = "交手 " + done + " 只，出手 " + hitCount + " 次，确认死亡 " + done + " 只";
            return true;
        }
        if (monster == null) monster = pilot.combat.threat(16, null, str(args, "mob"), yes(args, "engage"));
        require(monster != null && !monster.isRemoved() && !monster.isInvisibleTo(p), "没有可见的目标敌怪");
        if (monster instanceof Creeper || p.getHealth() <= work.rules.retreatHp) {
            if (pilot.combat.retreat(monster)) throw fail("遇到危险，已中断任务并避险");
            return false;
        }
        if (pilot.combat.defend(monster)) { hitCount++; engaged = true; }
        return false;
    }

    private boolean dig() {
        require(!autonomous && yes(args, "ordered"), "拆除需要玩家明确指定目标");
        if (area == null) {
            var end = args.has("end") ? survey.position(args, "end") : destination;
            long n = Math.abs((long)end.getY() - destination.getY()) + 1;
            n *= Math.abs((long)end.getX() - destination.getX()) + 1;
            n *= Math.abs((long)end.getZ() - destination.getZ()) + 1;
            require(n <= work.rules.blocks && n <= 65536, "已达到本次方块预算");
            area = new ArrayList<>();
            for (var pos : BlockPos.betweenClosed(destination, end)) area.add(pos.immutable());
            area.sort(Comparator.comparingInt((BlockPos pos) -> pos.getY()).reversed());
        }
        for (int i = 0; i < 32 && cursor < area.size(); i++) {
            var at = area.get(cursor);
            if (!work.world.loaded(at)) {
                work.nav.go(at, 3, false);
                return false;
            }
            var s = work.world.state(at);
            if (s.isAir() || (!item.isEmpty() && !matches(s, item))) {
                require(area.size() > 1, "目标方块已变化");
                cursor++;
                continue;
            }
            require(!at.equals(p.blockPosition().below()), "不会挖脚下的支撑块");
            if (yes(args, "frontDoor")) require(survey.completeDoor(at), "原来的门已变化");
            if (!work.approach(at, false)) return false;
            if (hands.mine(at, Hands.Purpose.ORDER, item)) { done++; cursor++; }
            return false;
        }
        if (cursor < area.size()) return false;
        require(done > 0, "范围内没有匹配的方块");
        detail = item.endsWith("_door") && done == 1 ? "拆下了一扇 " + item : "已确认拆除 " + done + " 块";
        return true;
    }

    private boolean door() {
        if (destination == null) destination = survey.doorway(autonomous);
        require(destination != null, autonomous ? "附近没找到自建且两侧能通行的空门洞"
                : "附近没找到两格高且两侧能通行的空门洞");
        if (door == null) {
            door = item;
            if (door.isEmpty() || door.equals("wooden_door")) {
                int index = gear.slot("wooden_door");
                door = index >= 0 ? id(gear.inv.getItem(index)) : "oak_door";
                if (index < 0) {
                    for (String species : List.of("spruce", "birch", "acacia", "cherry", "jungle", "mangrove", "dark_oak"))
                        if (gear.count(species + "_log") > 0 || gear.count(species + "_planks") >= 6
                                || survey.recall(species + "_log") != null) { door = species + "_door"; break; }
                }
            }
        }
        if (!provision.provide(door, 1, "obtain", true)) return false;
        require(work.world.state(destination.above()).isAir() && work.world.floor(destination.below()),
                "原来的门洞已变化或有人挡住");
        Hands.Site site = autonomous ? Hands.Site.OWN_DOORWAY
                : args.has("pos") ? Hands.Site.PLAYER : Hands.Site.DOORWAY;
        if (!work.place(destination, door, site)) return false;
        var lower = work.world.state(destination);
        require(lower.getBlock() instanceof DoorBlock && work.world.state(destination.above()).is(lower.getBlock()),
                "服务端没有确认门的上下两半");
        detail = "装好了一扇 " + door + "，已确认上下两半";
        return true;
    }
}
