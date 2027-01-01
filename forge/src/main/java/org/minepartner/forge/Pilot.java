package org.minepartner.forge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.level.GameType;
import net.minecraftforge.event.entity.player.PlayerEvent;
import java.util.List;
import java.util.Set;
import java.util.function.BiConsumer;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;
import static org.minepartner.forge.Survey.*;

/** Single server-thread owner for one life and dimension. RPC replies acknowledge jobs, results settle them. */
final class Pilot {
    final ServerPlayer player;
    final Rules rules;
    final Terrain world;
    final Survey survey;
    final Equipment gear;
    final Hands hands;
    final Navigation nav;
    final Fieldwork work;
    final Combat combat;
    final Recipes recipes;
    private final Catalog catalog;
    private final Curios curios;
    private final BiConsumer<String, JsonObject> emit;
    private Job job;
    private Escort escort;
    private String reflex = "";
    private String lastNotice = "";
    private int noticeTime;
    private boolean suspended;
    private int nextEat;
    private LivingEntity danger;

    static final class Job {
        final String id;
        final boolean autonomous;
        final JsonArray steps;
        int index;
        Step current;
        Job(JsonObject args) {
            id = str(args, "id");
            autonomous = yes(args, "autonomous");
            steps = array(args, "actions");
            require(!id.isBlank() && id.length() <= 64 && !steps.isEmpty(), "无可用任务");
        }
        JsonObject step() { return steps.get(index).getAsJsonObject(); }
    }

    static final class Escort {
        final String player, uuid, mode;
        int missing, retryAt, attempts;
        BlockPos blockedAt;
        Escort(ServerPlayer other, String mode) {
            this.player = other.getGameProfile().getName();
            this.uuid = Survey.uuid(other);
            this.mode = mode;
        }
    }

    Pilot(ServerPlayer p, Rules rules, Catalog catalog, Curios curios, BiConsumer<String, JsonObject> emit) {
        this.player = p;
        this.rules = rules;
        this.catalog = catalog;
        this.curios = curios;
        this.emit = emit;
        world = new Terrain(p);
        survey = new Survey(world, p, rules);
        gear = new Equipment(p);
        hands = new Hands(survey, gear, this::notice);
        nav = new Navigation(hands);
        work = new Fieldwork(survey, gear, nav, hands);
        combat = new Combat(work);
        recipes = new Recipes(survey, gear);
    }

    void notice(String text) {
        if (lastNotice.equals(text) && player.tickCount - noticeTime < 100) return;
        lastNotice = text;
        noticeTime = player.tickCount;
        emit.accept("notice", obj("text", text, "id", job == null ? null : job.id));
    }

    JsonObject equipment() {
        var out = gear.snapshot();
        curios.append(player, out);
        return out;
    }

    Object query(JsonObject args) {
        String op = str(args, "op"), item = str(args, "item");
        return switch (op) {
            case "mods" -> catalog.mods();
            case "players" -> players();
            case "inventory" -> gear.stock();
            case "equipment" -> equipment();
            case "backpacks" -> {
                require(rules.interact, "已关闭容器与物品交互");
                yield obj("guide", Backpacks.query(player, curios, num(args, "index", 1), num(args, "page", 1)));
            }
            case "locatePlayer" -> {
                var p = survey.find(str(args, "player"), "", false);
                yield obj("name", p.getGameProfile().getName(), "uuid", uuid(p));
            }
            case "observe" -> {
                var data = survey.observe(gear);
                data.add("equipment", equipment());
                yield data;
            }
            case "search" -> catalog.search(item);
            case "nearby", "threats" -> survey.entities(op.equals("threats"));
            case "recall" -> survey.memory(item);
            case "block" -> survey.block(survey.position(args, "pos"));
            case "focus" -> survey.focus(survey.target(args));
            case "find" -> {
                BlockPos pos = survey.nearest(item);
                require(pos != null, "附近没有看到指定方块");
                yield xyz(pos);
            }
            case "front_door" -> {
                var target = survey.frontDoor();
                require(target != null, "正前方没有唯一可见的完整门，请用准星指向要拆的门");
                require(item.isEmpty() || item.equals(str(target,"name")), "正前方的门与指定材质不符");
                yield target;
            }
            case "relative" -> survey.relative(item, str(args, "relation"));
            case "recipe", "needs" -> recipes.query(item, num(args, "count", 1), op.equals("needs"));
            case "preview", "site", "supplies" -> new Blueprint(work, args).query(op);
            default -> throw fail("当前 Forge 伙伴不支持该查询");
        };
    }

    private List<String> players() {
        return world.level.getServer().getPlayerList().getPlayers().stream()
                .filter(p -> p != player && !p.isSpectator() && !p.isInvisibleTo(player))
                .map(p -> p.getGameProfile().getName()).limit(80).toList();
    }

    private ServerPlayer friend() {
        if (escort == null) return null;
        try { return survey.find(escort.player, escort.uuid, true); }
        catch (Refused ignored) { return null; }
    }

    private boolean near(ServerPlayer p) {
        return p != null && p.isAlive() && player.distanceToSqr(p) <= 144 && !Shelter.separated(world, player, p);
    }

    void follow(ServerPlayer target, String mode) { escort = new Escort(target, mode); }
    void disengage() { if (escort != null) escort = null; danger = null; }

    JsonObject snapshot() {
        List<String> players = players();
        var companion = friend();
        JsonObject following = escort == null ? null : obj("mode", escort.mode, "player", escort.player,
                "uuid", escort.uuid, "near", near(companion), "lost", escort.missing > 0,
                "searching", escort.retryAt > player.tickCount);
        JsonObject task = null;
        if (job != null) {
            task = obj("id", job.id, "op", str(job.step(), "op"), "autonomous", job.autonomous,
                    "step", job.index + 1, "total", job.steps.size());
            if (job.current != null) job.current.progress(task);
        }
        return obj("online", true, "name", player.getGameProfile().getName(), "version", "1.20.1",
                "mode", player.gameMode.getGameModeForPlayer().getName(), "pos", xyz(player.blockPosition()),
                "dimension", shortId(world.level.dimension().location()), "hp", player.getHealth(),
                "food", player.getFoodData().getFoodLevel(), "oxygen", Math.max(0, player.getAirSupply() / 15),
                "time", world.level.isDay() ? "白天" : "夜晚", "rain", world.level.isRaining(),
                "sleeping", player.isSleeping(), "riding", player.isPassenger(), "sprinting", player.isSprinting(),
                "indoors", Shelter.indoors(world, world.feet(player)),
                "players", players, "player_count", players.size(), "inventory", gear.stock(), "freeSlots", gear.freeSlots(),
                "hand", id(player.getMainHandItem()), "suspended", suspended, "escort", following,
                "reflex", reflex, "danger", danger == null || !danger.isAlive() ? "" : id(danger), "task", task,
                "home_protected", world.history.atHome(player.blockPosition()), "forge", catalog.info);
    }

    void state() { emit.accept("state", snapshot()); }
    boolean paused() { return suspended; }

    JsonObject start(JsonObject args) {
        Job next = new Job(args);
        require(job == null || !job.id.equals(next.id), "任务已提交");
        for (var a : next.steps) {
            var step = a.getAsJsonObject();
            rules.check(step, next.autonomous);
            if (step.has("pos")) survey.position(step, "pos");
            if (step.has("end")) survey.position(step, "end");
            if (str(step, "item").contains(":") && !Set.of("dig", "seek", "revisit", "activate", "collect").contains(str(step, "op")))
                Catalog.item(str(step, "item"));
        }
        String op = str(next.step(), "op");
        if (next.autonomous) {
            require(!suspended && job == null && reflex.isEmpty() && !player.isSleeping()
                    && !player.isPassenger(), "自主计划已过期");
            require(escort == null ? str(args, "escort_uuid").isEmpty() :
                    (near(friend()) && escort.uuid.equals(str(args, "escort_uuid"))), "跟随目标已变化");
        }
        require(!player.isSleeping() || op.equals("wake"), "角色正在睡觉");
        cancel("被新任务接替", !next.autonomous && (yes(args, "handover") ||
                Set.of("go", "come", "follow", "guard", "sleep", "bedspawn", "enter", "exit", "seek", "revisit", "retreat").contains(op)));
        job = next;
        suspended = false;
        state();
        return obj("accepted", job.id);
    }

    void resume(boolean solo) {
        if (solo) disengage();
        suspended = false;
        state();
    }

    void cancelAuto(String id) {
        if (job != null && job.autonomous && job.id.equals(id)) cancel("已切换自主模式", false);
    }

    void stop(boolean hard) {
        suspended = hard;
        cancel("已停止", true);
        state();
    }

    void onPickup(PlayerEvent.ItemPickupEvent event) {
        if (job != null && job.current != null && job.current.delivery != null) job.current.delivery.onPickup(event);
    }

    private void resetStep() {
        hands.reset();
        nav.clear();
        work.clear();
        reflex = "";
    }

    private void finish(boolean ok, boolean cancelled, String detail) {
        Job old = job;
        job = null;
        JsonObject result = obj("id", old.id, "ok", ok, "cancelled", cancelled,
                "detail", detail, "index", old.index);
        if (old.current != null) old.current.terminal(result);
        resetStep();
        state();
        emit.accept("result", result);
    }

    void cancel(String reason, boolean clearEscort) {
        if (clearEscort) disengage();
        if (job != null) finish(false, true, reason);
        else resetStep();
    }

    private void walkTogether(ServerPlayer other) {
        if (other == null || !other.isAlive() || player.distanceToSqr(other) > (double)rules.range * rules.range) {
            nav.clear();
            if (escort.missing++ == 0) notice("跟随目标暂时不可见，原地等候");
            if (rules.memory > 0 && escort.missing > (long)rules.memory * 20) {
                escort = null;
                notice("等待超时，结束跟随");
            }
            return;
        }
        escort.missing = 0;
        var target = world.feet(other);
        if (escort.retryAt > player.tickCount && target.equals(escort.blockedAt)) return;
        var crossing = Shelter.separation(world, player, other);
        try {
            if (crossing != Shelter.Separation.NONE)
                nav.toward(other, crossing);
            else if (player.distanceToSqr(other) > Math.pow(rules.distance + 0.5, 2))
                nav.go(target, rules.distance, true);
            else {
                nav.clear();
                hands.abort();
                hands.look(other.getEyePosition());
            }
            if (player.zza > 0 || near(other)) {
                escort.attempts = 0;
                escort.retryAt = 0;
            }
        } catch (Refused blocked) {
            // Retain recently refused doors. Avoid starting a full route on every
            // tick while the player is stationary behind a locked entrance.
            hands.abort();
            nav.retry();
            escort.blockedAt = target.immutable();
            escort.retryAt = player.tickCount + Math.min(100, 15 * ++escort.attempts);
            if (escort.attempts == 1 || escort.attempts % 12 == 0)
                notice(blocked.getMessage() + "，会继续尝试跟上");
        }
    }

    void tick() {
        nav.idle();
        try { decide(); }
        finally { nav.applyStride(); }
    }

    private void decide() {
        if (suspended || player.isRemoved() || !player.isAlive() || player.gameMode.getGameModeForPlayer() != GameType.SURVIVAL) return;
        survey.tick();
        ServerPlayer other = friend();
        String op = job == null ? "" : str(job.step(), "op");
        if (player.isSleeping() && !op.equals("wake")) return;
        if (player.tickCount % 6 == 0 || (danger != null && !danger.isAlive())) danger = combat.threat(9, other, "", false);
        if (danger != null && (danger.level() != player.level() || player.distanceToSqr(danger) > 100)) danger = null;
        boolean explicitFight = op.equals("attack") || op.equals("clear") || op.equals("retreat");
        reflex = "";
        try {
            if (!explicitFight && (rules.defend || (escort != null && escort.mode.equals("guard")))
                    && danger != null && danger.isAlive() && player.hasLineOfSight(danger)) {
                if (job != null) cancel("遇到危险，已中断任务并避险", false);
                if (danger == null) return;
                if (player.isUsingItem()) player.stopUsingItem();
                hands.abort();
                reflex = "自卫";
                combat.defend(danger);
                return;
            }
            if (player.isUsingItem() && !op.equals("eat") && !op.equals("use")) { reflex = "进食"; return; }
            boolean travelling = job != null && switch (op) {
                case "go", "come", "enter", "exit", "seek", "revisit" -> player.onGround()
                        && world.walkable(world.feet(player)) && !hands.busy();
                default -> false;
            };
            if (rules.eat && (player.getFoodData().getFoodLevel() <= 14 ||
                    (player.getHealth() < player.getMaxHealth() && player.getFoodData().getFoodLevel() < 18))
                    && player.tickCount >= nextEat
                    && (job == null || travelling) && !player.isUsingItem() && !hands.busy()) {
                nextEat = player.tickCount + 60;
                if (gear.eat()) { reflex = "进食"; return; }
            }
            if (job == null) {
                if (escort != null) walkTogether(other);
                return;
            }
            if (job.autonomous && escort != null && !near(other)) {
                cancel("队友已走远，继续跟随", false);
                return;
            }
            if (job.current == null) job.current = new Step(this, job.step(), job.autonomous);
            if (!job.current.tick()) return;
            if (job.index + 1 == job.steps.size()) finish(true, false, job.current.detail);
            else {
                String wood = job.current.suppliedWood();
                String name = str(job.step(), "name");
                resetStep();
                job.index++;
                if (!wood.isEmpty() && str(job.step(), "op").equals("build")
                        && name.equals(str(job.step(), "name")) && !job.step().has("wood"))
                    job.step().addProperty("wood", wood);
                job.current = null;
                state();
            }
        } catch (Refused ex) {
            if (job != null) finish(false, false, ex.getMessage());
            else {
                hands.abort();
                nav.clear();
                notice(ex.getMessage());
            }
        }
    }
}
