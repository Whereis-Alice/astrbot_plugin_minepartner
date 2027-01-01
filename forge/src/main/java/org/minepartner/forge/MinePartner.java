package org.minepartner.forge;

import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.arguments.IntegerArgumentType;
import com.mojang.authlib.GameProfile;
import com.mojang.logging.LogUtils;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.server.players.UserWhiteListEntry;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.RegisterCommandsEvent;
import net.minecraftforge.event.ServerChatEvent;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.event.OnDatapackSyncEvent;
import net.minecraftforge.event.entity.player.PlayerEvent;
import net.minecraftforge.event.level.BlockEvent;
import net.minecraftforge.event.level.PistonEvent;
import net.minecraftforge.event.server.ServerStartedEvent;
import net.minecraftforge.event.server.ServerStoppingEvent;
import net.minecraftforge.eventbus.api.EventPriority;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.loading.FMLPaths;
import org.slf4j.Logger;
import io.netty.channel.ChannelFuture;
import io.netty.channel.socket.ServerSocketChannel;
import net.minecraft.server.network.ServerConnectionListener;
import net.minecraftforge.fml.util.ObfuscationReflectionHelper;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static net.minecraft.commands.Commands.argument;
import static net.minecraft.commands.Commands.literal;
import static org.minepartner.forge.Json.*;

@Mod("minepartner")
public final class MinePartner {
    private static final Logger LOG = LogUtils.getLogger();
    private Map<String, Station> stations = Map.of();
    private Roster roster;
    private GamePort port;
    private Catalog catalog;

    public MinePartner() { MinecraftForge.EVENT_BUS.register(this); }

    private static GamePort open(MinecraftServer server) {
        GamePort port = new GamePort();
        try {
            // Forge 1.20.1 SRG name of ServerConnectionListener.channels. Only the TCP listeners.
            List<ChannelFuture> channels = ObfuscationReflectionHelper.getPrivateValue(
                    ServerConnectionListener.class, server.getConnection(), "f_9703_");
            boolean found = false;
            synchronized (channels) {
                for (var future : channels) {
                    if (future.channel() instanceof ServerSocketChannel tcp && tcp.isActive()) {
                        port.attach(tcp);
                        found = true;
                    }
                }
            }
            require(found, "找不到独立服 TCP 监听");
            return port;
        } catch (RuntimeException | LinkageError e) {
            port.close();
            throw fail("无法启用伙伴游戏端口，请检查 Forge 1.20.1 版本和端口代理");
        }
    }

    private void reload(MinecraftServer server) {
        require(server.isDedicatedServer(), "仅用于独立 Forge 服务器");
        var profiles = Roster.load(FMLPaths.CONFIGDIR.get());
        if (catalog == null) catalog = new Catalog();
        Map<String, Station> next = new LinkedHashMap<>();
        profiles.all().forEach((name, cfg) -> {
            Station old = stations.get(name);
            next.put(name, old != null && old.config.equals(cfg) ? old : new Station(server, cfg, catalog));
        });
        var slots = next.values().stream().filter(s -> s.slot != null).map(s -> s.slot).toList();
        if (slots.isEmpty()) {
            if (port != null) port.close();
            port = null;
        } else {
            if (port == null) port = open(server);
            port.configure(slots);
        }
        stations.forEach((name, station) -> {
            if (next.get(name) != station) shutdown(station);
        });
        stations = next;
        roster = profiles;
        stations.values().forEach(s -> LOG.info("[MinePartner] {}", s.status()));
    }

    private void shutdown(Station station) {
        try { station.close(); }
        catch (RuntimeException | LinkageError e) { LOG.warn("[MinePartner] {} 关闭过程中有模组异常", station.config.username()); }
    }

    @SubscribeEvent public void started(ServerStartedEvent event) {
        if (!event.getServer().isDedicatedServer()) return;
        try { reload(event.getServer()); }
        catch (Refused ex) { LOG.error("[MinePartner] {}", ex.getMessage()); }
        catch (RuntimeException | LinkageError ex) { LOG.error("[MinePartner] 初始化失败 ({})", ex.getClass().getSimpleName()); }
    }

    @SubscribeEvent public void tick(TickEvent.ServerTickEvent event) {
        if (event.phase != TickEvent.Phase.END) return;
        for (var station : stations.values()) if (station.server == event.getServer()) station.tick();
    }

    @SubscribeEvent public void stopping(ServerStoppingEvent event) {
        if (port != null) port.close();
        port = null;
        stations.values().forEach(this::shutdown);
        stations = Map.of();
        roster = null;
        catalog = null;
    }

    @SubscribeEvent public void reloadRecipes(OnDatapackSyncEvent event) {
        if (event.getPlayer() == null) for (var station : stations.values())
            if (station.pilot != null) station.pilot.recipes.reload();
    }

    @SubscribeEvent(priority = EventPriority.LOWEST)
    public void placed(BlockEvent.EntityPlaceEvent event) {
        if (stations.isEmpty() || !(event.getLevel() instanceof ServerLevel level)) return;
        var data = Construction.of(level);
        if (event instanceof BlockEvent.EntityMultiPlaceEvent multi)
            multi.getReplacedBlockSnapshots().forEach(s -> data.record(s.getPos(), true));
        else data.record(event.getPos(), true);
    }

    /** Limit only our actor, including nested break events from vein miners. Human players are unaffected. */
    @SubscribeEvent(priority = EventPriority.HIGHEST)
    public void checkBreak(BlockEvent.BreakEvent event) {
        for (var station : stations.values()) if (station.pilot != null && event.getPlayer() == station.pilot.player
                && !station.pilot.hands.allowsBreak(event.getPos())) {
            event.setCanceled(true);
            station.pilot.notice("已阻止额外连锁采掘");
        }
    }

    @SubscribeEvent(priority = EventPriority.LOWEST)
    public void broken(BlockEvent.BreakEvent event) {
        if (!stations.isEmpty() && event.getLevel() instanceof ServerLevel level)
            Construction.of(level).record(event.getPos(), false);
    }

    @SubscribeEvent(priority = EventPriority.LOWEST)
    public void piston(PistonEvent.Pre event) {
        if (stations.isEmpty() || !(event.getLevel() instanceof ServerLevel level)) return;
        var helper = event.getStructureHelper();
        if (helper == null || !helper.resolve()) return;
        var data = Construction.of(level);
        var direction = event.getPistonMoveType().isExtend ? event.getDirection() : event.getDirection().getOpposite();
        // Invalidate both source and destination claims, including overlapping piston chains.
        helper.getToPush().forEach(pos -> data.record(pos, false));
        helper.getToDestroy().forEach(pos -> data.record(pos, false));
        helper.getToPush().forEach(pos -> data.record(pos.relative(direction), true));
    }

    @SubscribeEvent(priority = EventPriority.LOWEST)
    public void chat(ServerChatEvent event) {
        if (roster == null) return;
        ServerPlayer sender = event.getPlayer();
        for (var s : stations.values()) if (s.pilot != null && sender == s.pilot.player) return;
        var msg = roster.publicChat(event.getMessage().getString());
        if (msg == null) {
            sender.sendSystemMessage(Component.literal("请指定伙伴，如 !mp @" + roster.all().values().iterator().next().username() + " 跟着我"));
        } else if (!msg.name().isEmpty()) stations.get(msg.name()).chat(sender, msg.text(), false);
        else for (var s : stations.values()) s.chat(sender, msg.text(), false);
    }

    @SubscribeEvent public void pickup(PlayerEvent.ItemPickupEvent event) {
        // The human recipient, not the companion, fires this event. Delivery checks the exact item entity.
        for (var s : stations.values()) if (s.pilot != null) s.pilot.onPickup(event);
    }

    @SubscribeEvent public void commands(RegisterCommandsEvent event) {
        var root = literal("minepartner").requires(s -> s.hasPermission(2));
        for (String action : List.of("reload", "status", "spawn", "dismiss", "stop", "allowlist",
                "protection", "unprotect")) {
            root.then(literal(action).executes(ctx -> command(ctx.getSource(), action, "")));
        }
        root.then(literal("protect").executes(ctx -> command(ctx.getSource(), "protect", ""))
                .then(argument("radius", IntegerArgumentType.integer(1, HomeAreas.MAX)).executes(ctx ->
                        command(ctx.getSource(), "protect", Integer.toString(IntegerArgumentType.getInteger(ctx, "radius"))))));
        root.then(literal("test").then(argument("action", StringArgumentType.greedyString())
                .executes(ctx -> command(ctx.getSource(), "test", StringArgumentType.getString(ctx, "action")))));
        var byName = argument("bot", StringArgumentType.word()).suggests((ctx, b) -> {
            for (var s : stations.values()) b.suggest(s.config.username());
            return b.buildFuture();
        });
        for (String action : List.of("status", "spawn", "dismiss", "stop", "allowlist")) {
            byName.then(literal(action).executes(ctx -> command(ctx.getSource(), action, "",
                    StringArgumentType.getString(ctx, "bot"))));
        }
        byName.then(literal("test").then(argument("action", StringArgumentType.greedyString())
                .executes(ctx -> command(ctx.getSource(), "test", StringArgumentType.getString(ctx, "action"),
                        StringArgumentType.getString(ctx, "bot")))));
        root.then(literal("bot").then(byName));
        event.getDispatcher().register(root);
        event.getDispatcher().register(literal("mpmsg").then(argument("text", StringArgumentType.greedyString())
                .executes(ctx -> {
                    ServerPlayer p = ctx.getSource().getPlayerOrException();
                    try {
                        require(roster != null, "伙伴暂未接入 AstrBot");
                        var msg = roster.whisper(StringArgumentType.getString(ctx, "text"));
                        var station = stations.get(msg.name());
                        require(station.pilot != null && station.paired(), "指定伙伴暂未接入 AstrBot");
                        require(!msg.text().startsWith("/") && msg.text().length() <= 300, "请发送 1 至 300 字普通消息");
                        station.chat(p, msg.text(), true);
                        ctx.getSource().sendSuccess(() -> Component.literal("已提交给 " + station.config.username()), false);
                        return 1;
                    } catch (Refused e) {
                        ctx.getSource().sendFailure(Component.literal(e.getMessage()));
                        return 0;
                    }
                })));
    }

    private int command(CommandSourceStack source, String action, String args) {
        return command(source, action, args, "");
    }

    private int command(CommandSourceStack source, String action, String args, String name) {
        try {
            if (action.equals("reload")) reload(source.getServer());
            require(roster != null, "伙伴未初始化，请检查配置后执行 minepartner reload");
            if (name.isEmpty() && (action.equals("status") || action.equals("reload"))) {
                for (var s : stations.values()) source.sendSuccess(() -> Component.literal(s.status()), false);
                return stations.size();
            }
            if (List.of("protect", "protection", "unprotect").contains(action)) {
                require(source.getEntity() instanceof ServerPlayer, "请从游戏内以服主身份操作");
                var answer = Construction.home((ServerPlayer)source.getEntity(), action,
                        args.isEmpty() ? HomeAreas.DEFAULT : Integer.parseInt(args));
                source.sendSuccess(() -> Component.literal(answer), false);
                return 1;
            }
            var station = stations.get(roster.select(name));
            String response = switch (action) {
                case "spawn" -> { station.localSpawn(); yield station.status(); }
                case "dismiss" -> { station.dismiss(); yield station.status(); }
                case "stop" -> {
                    if (station.pilot != null) station.pilot.stop(true);
                    yield station.config.username() + " 已停止";
                }
                case "allowlist" -> {
                    require(source.hasPermission(3), "白名单操作需要服主管理权限");
                    Config cfg = station.config;
                    station.server.getPlayerList().getWhiteList().add(
                            new UserWhiteListEntry(new GameProfile(cfg.uuid(), cfg.username())));
                    yield "已将伙伴独立 UUID 加入白名单";
                }
                case "test" -> {
                    String[] parts = args.strip().split("\\s+", 2);
                    yield station.test(parts[0], parts.length > 1 ? parts[1] : "", source.getEntity() instanceof ServerPlayer p ? p : null);
                }
                default -> station.status();
            };
            source.sendSuccess(() -> Component.literal(response), false);
            return 1;
        } catch (Refused ex) {
            source.sendFailure(Component.literal(ex.getMessage()));
        } catch (RuntimeException | LinkageError ex) {
            source.sendFailure(Component.literal("伙伴操作失败，请查看服务端日志"));
            LOG.error("[MinePartner] 服主操作失败 ({})", ex.getClass().getSimpleName());
        }
        return 0;
    }
}
