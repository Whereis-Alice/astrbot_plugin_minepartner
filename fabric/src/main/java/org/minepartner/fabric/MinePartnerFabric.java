package org.minepartner.fabric;

import com.mojang.brigadier.arguments.StringArgumentType;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.Properties;
import java.util.UUID;
import java.util.regex.Pattern;
import net.fabricmc.api.DedicatedServerModInitializer;
import net.fabricmc.fabric.api.command.v2.CommandRegistrationCallback;
import net.fabricmc.fabric.api.networking.v1.PayloadTypeRegistry;
import net.fabricmc.fabric.api.networking.v1.ServerPlayNetworking;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.network.RegistryByteBuf;
import net.minecraft.network.codec.PacketCodec;
import net.minecraft.network.packet.CustomPayload;
import net.minecraft.server.command.CommandManager;
import net.minecraft.server.network.ServerPlayerEntity;
import net.minecraft.text.Text;
import net.minecraft.util.Identifier;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** Dedicated server only. Never capture other mods' chat channels or private commands. */
public final class MinePartnerFabric implements DedicatedServerModInitializer {
    private static final Logger LOG = LoggerFactory.getLogger("minepartner_bridge");
    private static final Pattern NAME = Pattern.compile("[a-zA-Z0-9_]{1,16}");
    private static final String DEFAULTS = "# Set bot-name to the companion's in-game name.\n"
        + "# Optional: also restrict the recipient to the server's hyphenated UUID.\n"
        + "bot-name=MinePartner\nbot-uuid=\n";
    private String name;
    private UUID uuid;

    private record ChatPacket(byte[] bytes) implements CustomPayload {
        static final Id<ChatPacket> ID = new Id<>(Identifier.of("minepartner", "chat"));
        static final PacketCodec<RegistryByteBuf, ChatPacket> CODEC = new PacketCodec<>() {
            @Override public void encode(RegistryByteBuf buf, ChatPacket value) {
                buf.writeBytes(value.bytes()); // Mineflayer expects raw UTF-8 without a VarInt prefix.
            }
            @Override public ChatPacket decode(RegistryByteBuf buf) {
                if (buf.readableBytes() > 2048) throw new IllegalArgumentException("Chat payload too long");
                byte[] bytes = new byte[buf.readableBytes()];
                buf.readBytes(bytes);
                return new ChatPacket(bytes);
            }
        };
        @Override public Id<ChatPacket> getId() { return ID; }
    }

    @Override public void onInitializeServer() {
        Path cfg = FabricLoader.getInstance().getConfigDir().resolve("minepartner-bridge.properties");
        Properties props = new Properties();
        try {
            if (!Files.exists(cfg)) Files.writeString(cfg, DEFAULTS, StandardOpenOption.CREATE_NEW);
            try (var in = Files.newBufferedReader(cfg)) { props.load(in); }
            name = props.getProperty("bot-name", "").strip();
            if (!NAME.matcher(name).matches()) throw new IllegalArgumentException("Invalid bot-name");
            String id = props.getProperty("bot-uuid", "").strip();
            if (!id.isEmpty()) uuid = UUID.fromString(id);
        } catch (IllegalArgumentException | IOException ex) {
            LOG.error("MinePartner bridge disabled. Check {}", cfg.getFileName());
            return;
        }
        PayloadTypeRegistry.playS2C().register(ChatPacket.ID, ChatPacket.CODEC);
        CommandRegistrationCallback.EVENT.register((dispatcher, registryAccess, environment) -> {
            for (String verb : new String[] {"mpchat", "mpwhisper"}) {
                dispatcher.register(CommandManager.literal(verb)
                    .then(CommandManager.argument("message", StringArgumentType.greedyString())
                    .executes(ctx -> deliver(ctx.getSource().getPlayerOrThrow(),
                        verb.equals("mpchat") ? "chat" : "dm",
                        StringArgumentType.getString(ctx, "message")))));
            }
        });
    }

    private int deliver(ServerPlayerEntity sender, String kind, String body) {
        ServerPlayerEntity target = sender.getServerWorld().getServer().getPlayerManager().getPlayer(name);
        String from = sender.getGameProfile().getName();
        String text = body.replaceAll("[\\p{Cc}]+", " ").strip();
        byte[] bytes = (kind + "\n" + sender.getUuid() + "\n" + from + "\n" + text)
            .getBytes(StandardCharsets.UTF_8);
        if (target == null || target == sender || (uuid != null && !uuid.equals(target.getUuid()))
                || !ServerPlayNetworking.canSend(target, ChatPacket.ID) || !NAME.matcher(from).matches()
                || text.isEmpty() || bytes.length > 2048) {
            sender.sendMessage(Text.literal("旅伴不可用。请确认旅伴在线，通道已启用且消息长度合适。"), false);
            return 0;
        }
        ServerPlayNetworking.send(target, new ChatPacket(bytes));
        sender.sendMessage(Text.literal(kind.equals("chat") ? "已递交旅伴，目标为关联的公开群聊。" : "已递交旅伴，目标为已绑定的私聊。"), false);
        return 1;
    }
}
