package org.minepartner.forge;

import com.google.gson.JsonObject;
import com.mojang.logging.LogUtils;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.GameType;
import org.slf4j.Logger;
import java.net.http.HttpClient;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.List;
import java.util.Set;

import static org.minepartner.forge.Json.*;

/** Dedicated-server lifecycle. Only this object switches between console testing and a paired engine. */
final class Station implements AutoCloseable {
    private static final Logger LOG = LogUtils.getLogger();
    final MinecraftServer server;
    final Config config;
    private final Catalog catalog;
    private final Curios curios;
    private final HttpClient client;
    private Actor actor;
    Pilot pilot;
    final GamePort.Slot slot;
    private Session wire;
    private final Grace grace = new Grace();
    private boolean dismissed;
    private boolean manual;
    private String lastError = "";
    private int deadTicks, nextAttempt, retry = 40, lastSay;
    private final ArrayDeque<JsonObject> speech = new ArrayDeque<>();

    Station(MinecraftServer server, Config config, Catalog catalog) {
        this.server = server;
        this.config = config;
        this.catalog = catalog;
        curios = new Curios();
        slot = config.pc() == null ? null : new GamePort.Slot(config);
        client = config.url() == null ? null :
                HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
    }

    boolean paired() { return !manual && !grace.waiting() && wire != null && wire.ready(); }

    String status() {
        String relay = client == null && slot == null ? "仅本服试用" : wire != null && wire.ready()
                ? "已配对" : slot != null ? "等待电脑或本机引擎" : "等待配对";
        if (!lastError.isEmpty()) relay += "（" + lastError + "）";
        return "MinePartner " + Session.VERSION + " · " + config.username() + " · " + config.uuid() + " · " + relay
                + (actor == null ? " · 未加入" : manual ? " · 本地试用中" :
                        grace.waiting() ? " · 断线留服，任务已停止" : " · AstrBot 控制中")
                + (catalog.info.has("botania") ? " · Botania " + str(catalog.info, "botania") : "")
                + (catalog.info.has("ftbultimine") ? " · FTB Ultimine " + str(catalog.info, "ftbultimine") : "")
                + (catalog.info.has("dynamiclights") ? " · 动态光源 " + str(catalog.info, "dynamiclights") : "")
                + (catalog.info.has("mythicbotany") ? " · MythicBotany " + str(catalog.info, "mythicbotany") : "")
                + (catalog.info.has("aiotbotania") ? " · AIOT " + str(catalog.info, "aiotbotania") : "")
                + (catalog.info.has("sophisticatedbackpacks") ? " · 精妙背包 " + str(catalog.info, "sophisticatedbackpacks") : "")
                + (catalog.info.has("ysm") ? " · YSM " + str(catalog.info, "ysm") : "");
    }

    void spawn(boolean local, JsonObject options) {
        if (!local) require(config.matches(options), "服务器地址、端口或角色名不匹配");
        boolean resume = !local && grace.waiting() && actor != null && actor.present();
        require(actor == null || resume, "同名角色已在线，请先让试用伙伴离开");
        Rules rules = new Rules(options);
        activeRules = rules;
        boolean paused = resume && pilot != null && pilot.paused();
        if (!resume) actor = Actor.join(server, config);
        else if (pilot != null) pilot.cancel("已重新配对", true);
        grace.reset();
        manual = local;
        try {
            pilot = new Pilot(actor.player(), rules, catalog, curios, this::emit);
            if (paused) pilot.stop(true);
            else pilot.state();
            if (!resume) pilot.notice("已加入世界 · Java 1.20.1");
        } catch (RuntimeException | LinkageError ex) {
            remove();
            throw ex;
        }
    }

    void localSpawn() {
        spawn(true, obj("allow_dig", true, "allow_build", true, "allow_path_dig", true,
                "allow_path_build", true, "allow_storage", true, "auto_defend", true, "auto_eat", true));
    }

    void remove() {
        grace.reset();
        if (actor == null) return;
        Actor old = actor;
        actor = null;
        try {
            speech.clear();
            if (pilot != null) pilot.cancel("已断开", true);
        } finally {
            pilot = null;
            deadTicks = 0;
            manual = false;
            old.close();
        }
    }

    void dismiss() {
        boolean managed = actor != null && !manual;
        if (managed && !paired()) dismissed = true;
        remove();
        if (managed) emit("end", obj("reason", "已断开", "manual", true));
    }

    void chat(ServerPlayer sender, String text, boolean whisper) {
        if (pilot == null || !paired() || sender == pilot.player || sender.server != server || text.isBlank()
                || text.length() > 300 || text.startsWith("/")) return;
        emit("chat", obj("text", text, "player", sender.getGameProfile().getName(),
                "uuid", Survey.uuid(sender), "private", whisper));
    }

    private void emit(String event, JsonObject data) {
        if (manual) {
            if (event.equals("result") || event.equals("notice")) {
                String detail = str(data, event.equals("result") ? "detail" : "text");
                LOG.info("[MinePartner] [{}] {} {}", config.username(), event, detail);
                if (event.equals("result")) {
                    for (var p : server.getPlayerList().getPlayers()) if (p.hasPermissions(2))
                        p.sendSystemMessage(Component.literal("[MinePartner " + config.username() + "] " + detail));
                }
            }
        } else if (paired()) wire.send(obj("event", event, "data", data));
    }

    private ServerPlayer recipient(JsonObject args) {
        String to = str(args, "to");
        if (to.isBlank()) to = str(args, "recipient");
        if (to.isEmpty()) return null;
        require(!str(args, "uuid").isEmpty(), "接收人身份已变化");
        return pilot.survey.find(to, str(args, "uuid"), false);
    }

    private void flush() {
        if (speech.isEmpty() || server.getTickCount() - lastSay < 13) return;
        JsonObject args = speech.remove();
        try {
            ServerPlayer target = recipient(args);
            var message = Component.literal("<" + config.username() + "> " + str(args, "text"));
            if (!str(args, "to").isEmpty()) target.sendSystemMessage(message);
            else server.getPlayerList().broadcastSystemMessage(message, false);
            lastSay = server.getTickCount();
        } catch (Refused ex) { pilot.notice(ex.getMessage()); }
    }

    private Object handle(String method, JsonObject args) {
        if (method.equals("hello")) return obj("protocol", 1, "forge", 1);
        if (method.equals("connect")) {
            if (dismissed) {
                dismissed = false;
                emit("end", obj("reason", "已断开", "manual", true));
                throw fail("已断开");
            }
            spawn(false, args.getAsJsonObject("config"));
            return obj("connecting", true);
        }
        if (method.equals("close")) {
            dismissed = false;
            if (!manual) remove();
            return true;
        }
        if (method.equals("state")) return pilot == null || !paired() ? obj("online", false) : pilot.snapshot();
        require(!grace.waiting(), "还没有进入游戏");
        require(!manual && pilot != null && actor.present(), "还没有进入游戏");
        return switch (method) {
            case "stop" -> { speech.clear(); pilot.stop(!args.has("hard") || yes(args, "hard")); yield true; }
            case "cancel_auto" -> { pilot.cancelAuto(str(args, "id")); yield true; }
            case "resume_auto" -> { pilot.resume(yes(args, "solo")); yield true; }
            case "discard" -> { speech.removeIf(s -> str(args, "scope").equals(str(s, "scope"))); yield true; }
            case "say" -> {
                String text = str(args, "text");
                require(speech.size() < 14 && !text.isBlank() && text.length() <= 512
                        && !text.matches("(?s).*[\\p{Cntrl}§].*"), "游戏消息无效或队列已满");
                recipient(args);
                speech.add(args);
                yield obj("queued", true);
            }
            case "query" -> pilot.query(args);
            case "home" -> {
                require(!str(args, "uuid").isBlank(), "请绑定游戏角色");
                var who = pilot.survey.find(str(args, "player"), str(args, "uuid"), false);
                require(who.isAlive() && !who.isSpectator(), "目标玩家不可用");
                yield Construction.home(who, str(args, "mode"), num(args, "radius", HomeAreas.DEFAULT));
            }
            case "action" -> pilot.start(args);
            default -> throw fail("未知请求");
        };
    }

    private void rpc(JsonObject msg) {
        try {
            Object out = handle(str(msg, "method"), msg.getAsJsonObject("args"));
            wire.send(obj("id", msg.get("id"), "result", out));
        } catch (Refused e) {
            wire.send(obj("id", msg.get("id"), "error", e.getMessage()));
        } catch (RuntimeException | LinkageError e) {
            // Never include input payloads, endpoints, pairing tokens or player chat.
            LOG.warn("[MinePartner] 请求执行失败 ({})", e.getClass().getSimpleName());
            wire.send(obj("id", msg.get("id"), "error", "服务端操作失败，请检查模组版本"));
        }
    }

    private void network() {
        if (client == null && slot == null) return;
        if (grace.expired(System.nanoTime())) remove();
        int tick = server.getTickCount();
        if (wire == null && slot != null) wire = slot.current.get();
        if (wire == null && client != null && tick >= nextAttempt) {
            var outbound = new Wire(config, Rules.ACTIONS);
            wire = outbound;
            outbound.open(client);
        }
        if (wire == null) return;
        if (!wire.tick()) {
            lastError = wire.reason();
            wire.close();
            if (slot != null) slot.current.compareAndSet(wire, null);
            wire = null;
            nextAttempt = tick + retry;
            retry = Math.min(1200, retry * 2);
            if (!manual && actor != null && grace.begin(System.nanoTime())) {
                speech.clear();
                if (pilot != null) pilot.cancel("控制连接中断", true);
            }
            return;
        }
        if (!wire.ready()) return;
        if (!wire.requested()) {
            if (grace.waiting()) remove();
            dismissed = false;
        }
        lastError = "";
        retry = 40;
        // Limit expensive queries per tick. Inbound queues, frame sizes and write backlog are bounded.
        long deadline = System.nanoTime() + 2_000_000;
        for (int i = 0; i < 6 && System.nanoTime() < deadline; i++) {
            var msg = wire.poll();
            if (msg == null) break;
            rpc(msg);
        }
    }

    void tick() {
        try {
            network();
            if (actor == null) return;
            if (!actor.present()) { dismiss(); return; }
            var p = actor.player();
            if (!p.isAlive() || p.wonGame) {
                if (pilot != null) {
                    pilot.cancel("角色死亡，任务已结束", true);
                    pilot = null;
                    speech.clear();
                    emit("state", obj("online", false));
                    emit("notice", obj("text", "角色死亡，等待重生"));
                }
                if (++deadTicks < 24) return;
                actor.respawn();
                p = actor.player();
                deadTicks = 0;
            }
            if (p.gameMode.getGameModeForPlayer() != GameType.SURVIVAL) {
                dismiss();
                return;
            }
            if (pilot == null || pilot.world.level != p.serverLevel()) {
                if (pilot != null) pilot.cancel("已切换维度或重生", true);
                pilot = new Pilot(p, activeRules, catalog, curios, this::emit);
                pilot.state();
            }
            pilot.tick();
            actor.tick();
            flush();
            if (paired() && server.getTickCount() % 20 == 0) pilot.state();
        } catch (RuntimeException | LinkageError e) {
            LOG.error("[MinePartner] 伙伴已暂停，异常类型 {}，位置 {}", e.getClass().getSimpleName(),
                    e.getStackTrace().length > 0 ? e.getStackTrace()[0] : "unknown");
            try { remove(); } catch (RuntimeException | LinkageError ignored) { }
            if (wire != null) wire.close();
        }
    }

    private Rules activeRules;

    String test(String op, String item, ServerPlayer owner) {
        require(manual && pilot != null, "请先用 minepartner spawn 开启本服试用");
        if (op.equals("backpacks")) {
            require(item.isBlank() || item.matches("[1-9][0-9]{0,2}(?:\\s+[1-9][0-9]{0,2})?"), "用法为 backpacks [编号] [页码]");
            String[] args = item.strip().split("\\s+");
            var result = pilot.query(obj("op", op, "index", item.isBlank() ? 1 : Integer.parseInt(args[0]),
                    "page", args.length < 2 ? 1 : Integer.parseInt(args[1])));
            return str((JsonObject)result, "guide");
        }
        if (op.equals("inventory") || op.equals("equipment") || op.equals("mods") ||
                op.equals("search") || op.equals("recipe") || op.equals("find")) {
            Object answer = pilot.query(obj("op", op, "item", item));
            String result = answer instanceof JsonObject data && data.has("guide") ? str(data, "guide") : GSON.toJson(answer);
            return result.substring(0, Math.min(result.length(), 1200));
        }
        require(Set.of("follow", "guard", "wave", "come", "seek", "obtain", "collect", "prospect", "equip", "gear",
                "pickup", "craft", "make", "eat", "jump", "look", "enter", "exit", "organize", "bedspawn").contains(op), "不支持的试用动作");
        JsonObject step = obj("op", op);
        if (Set.of("follow", "guard", "wave", "come", "look").contains(op)) {
            require(owner != null, "请从游戏内以服主身份操作");
            step.addProperty("player", owner.getGameProfile().getName());
            step.addProperty("uuid", Survey.uuid(owner));
        } else if (op.equals("enter") || op.equals("exit") || op.equals("bedspawn")) {
            require(item.isEmpty() || (item.equals("target") && owner != null), "请使用 enter、exit 或 bedspawn，可附加 target");
            if (!item.isEmpty()) {
                var target = pilot.survey.focus(owner);
                step.add("pos", target.get("pos"));
                step.addProperty("item", str(target, "name"));
            }
        } else if (!Set.of("gear", "eat", "pickup", "jump", "organize").contains(op)) {
            String[] values = item.strip().split("\\s+");
            require(values.length <= 2 && Rules.valid(values[0]), "请提供物品或方块标识");
            step.addProperty("item", values[0]);
            if (op.equals("prospect")) step.addProperty("tunnel", true);
            if (values.length == 2 && op.equals("equip")) {
                step.addProperty("hand", values[1]);
            } else if (values.length == 2) {
                require(Set.of("obtain", "collect", "craft", "make", "prospect").contains(op)
                        && values[1].matches("[1-9][0-9]{0,8}"), "无效数量");
                step.addProperty("count", Integer.parseInt(values[1]));
            }
        }
        pilot.start(obj("id", "local-" + server.getTickCount(), "actions", List.of(step)));
        return "已接单，请留意游戏内动作和服务端日志";
    }

    @Override public void close() {
        if (slot != null) slot.close();
        if (wire != null) wire.close();
        wire = null;
        remove();
    }
}
