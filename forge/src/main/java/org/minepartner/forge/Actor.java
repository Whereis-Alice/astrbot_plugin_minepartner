package org.minepartner.forge;

import com.mojang.authlib.GameProfile;
import io.netty.channel.embedded.EmbeddedChannel;
import io.netty.util.AttributeKey;
import net.minecraftforge.network.NetworkConstants;
import net.minecraft.network.Connection;
import net.minecraft.network.ConnectionProtocol;
import net.minecraft.network.PacketSendListener;
import net.minecraft.network.chat.Component;
import net.minecraft.network.protocol.Packet;
import net.minecraft.network.protocol.PacketFlow;
import net.minecraft.network.protocol.game.ClientboundPlayerPositionPacket;
import net.minecraft.network.protocol.game.ServerboundAcceptTeleportationPacket;
import net.minecraft.network.protocol.game.ServerboundClientCommandPacket;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.GameType;
import net.minecraft.world.phys.Vec3;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.SocketAddress;

import static org.minepartner.forge.Json.*;

/**
 * A server-owned player with an in-process packet sink. PlayerList handles normal player data,
 * Forge login/logout, entity tracking and tab-list broadcasts. There is no remote game client.
 */
final class Actor implements AutoCloseable {
    private static final InetSocketAddress LOCAL = new InetSocketAddress(InetAddress.getLoopbackAddress(), 0);

    private static final class Sink extends Connection {
        private volatile int teleport = -1;
        Sink() { super(PacketFlow.SERVERBOUND); }
        @Override public SocketAddress getRemoteAddress() { return LOCAL; }
        @Override public void send(Packet<?> packet, PacketSendListener callback) {
            if (packet instanceof ClientboundPlayerPositionPacket pos) teleport = pos.getId();
            if (callback != null) callback.onSuccess();
        }
        void acknowledge(ServerPlayer player) {
            int id = teleport;
            if (id != -1) {
                teleport = -1;
                player.connection.handleAcceptTeleportPacket(new ServerboundAcceptTeleportationPacket(id));
            }
        }
    }

    final MinecraftServer server;
    private final Sink connection;
    private final EmbeddedChannel channel;
    private ServerPlayer player;

    private Actor(MinecraftServer server) {
        this.server = server;
        this.connection = new Sink();
        channel = new EmbeddedChannel(connection);
        // Mods may ask NetworkHooks for the connection type during PlayerLoggedInEvent.
        // There is no remote client or negotiated mod list on this local sink.
        channel.attr(AttributeKey.<String>valueOf("fml:netversion")).set(NetworkConstants.NOVERSION);
        connection.setProtocol(ConnectionProtocol.PLAY);
        channel.runPendingTasks();
    }

    private void options() {
        player.updateOptions(new net.minecraft.network.protocol.game.ServerboundClientInformationPacket(
                "zh_cn", 8, net.minecraft.world.entity.player.ChatVisiblity.SYSTEM, true, 127,
                net.minecraft.world.entity.HumanoidArm.RIGHT, false, true));
    }

    static Actor join(MinecraftServer server, Config config) {
        var list = server.getPlayerList();
        var profile = new GameProfile(config.uuid(), config.username());
        require(list.getPlayer(profile.getId()) == null && list.getPlayerByName(profile.getName()) == null,
                "同名角色已在线");
        // Let the server apply its login policy, including any permissions it gives operators.
        require(list.canPlayerLogin(LOCAL, profile) == null, "服务器拒绝连接，请检查白名单、封禁和人数");
        Actor actor = new Actor(server);
        try {
            actor.player = new ServerPlayer(server, server.overworld(), profile);
            list.placeNewPlayer(actor.connection, actor.player);
            require(actor.present(), "服务器拒绝连接");
            if (actor.player.isCreative()) actor.player.setGameMode(GameType.SURVIVAL);
            require(actor.player.gameMode.getGameModeForPlayer() == GameType.SURVIVAL, "伙伴需要生存模式");
            actor.options();
            actor.connection.acknowledge(actor.player);
            return actor;
        } catch (RuntimeException | LinkageError ex) {
            actor.close();
            throw ex;
        }
    }

    ServerPlayer player() { return player; }

    boolean present() {
        return player != null && connection.isConnected() && !player.hasDisconnected()
                && server.getPlayerList().getPlayer(player.getUUID()) == player;
    }

    void respawn() {
        var listener = player.connection;
        listener.handleClientCommand(new ServerboundClientCommandPacket(
                ServerboundClientCommandPacket.Action.PERFORM_RESPAWN));
        player = listener.player;
        options();
        connection.acknowledge(player);
        require(present() && !player.isSpectator(), "角色死亡，当前世界不能重生");
    }

    void tick() {
        // The world already runs ServerPlayer.tick. Supply just the normal connection's doTick,
        // retaining the authoritative physics position instead of restoring a client's last packet.
        channel.runPendingTasks();
        connection.acknowledge(player);
        var previous = player.serverLevel();
        Vec3 start = player.position();
        player.xo = start.x;
        player.yo = start.y;
        player.zo = start.z;
        player.doTick();
        if (present() && !player.isRemoved() && previous == player.serverLevel() && !player.isPassenger()) {
            Vec3 delta = player.position().subtract(start);
            previous.getChunkSource().move(player);
            if (delta.lengthSqr() < 64) player.doCheckFallDamage(delta.x, delta.y, delta.z, player.onGround());
        }
        connection.acknowledge(player);
    }

    @Override public void close() {
        try {
            if (player != null && server.getPlayerList().getPlayer(player.getUUID()) == player) {
                if (player.containerMenu != player.inventoryMenu) player.closeContainer();
                if (connection.isConnected()) player.connection.disconnect(Component.literal("MinePartner"));
                else connection.handleDisconnection();
            }
        } finally {
            channel.finishAndReleaseAll();
            player = null;
        }
    }
}
