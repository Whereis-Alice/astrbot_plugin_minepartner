package org.minepartner.bridge;

import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.regex.Pattern;
import org.bukkit.Bukkit;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.player.AsyncPlayerChatEvent;
import org.bukkit.plugin.java.JavaPlugin;

/** Optional, outbound-only bridge. Does not read arbitrary commands or private messages. */
public final class MinePartnerBridge extends JavaPlugin implements Listener {
    private static final String CHANNEL = "minepartner:chat";
    private static final Pattern PLAYER_NAME = Pattern.compile("[A-Za-z0-9_]{1,16}");
    private String botName;
    private UUID expectedId;
    private boolean publicChat;

    @Override public void onEnable() {
        saveDefaultConfig();
        botName = getConfig().getString("bot-name", "MinePartner");
        String id = getConfig().getString("bot-uuid", "").trim();
        if (!PLAYER_NAME.matcher(botName).matches()) {
            getLogger().severe("Invalid bot-name. Bridge disabled.");
            Bukkit.getPluginManager().disablePlugin(this);
            return;
        }
        if (!id.isEmpty()) {
            try {
                expectedId = UUID.fromString(id);
            } catch (IllegalArgumentException e) {
                getLogger().severe("Invalid bot-uuid. Bridge disabled.");
                Bukkit.getPluginManager().disablePlugin(this);
                return;
            }
        }
        publicChat = getConfig().getBoolean("forward-visible-chat", false);
        Bukkit.getMessenger().registerOutgoingPluginChannel(this, CHANNEL);
        Bukkit.getPluginManager().registerEvents(this, this);
    }

    @Override public void onDisable() {
        Bukkit.getMessenger().unregisterOutgoingPluginChannel(this, CHANNEL);
    }

    private boolean isTarget(Player target) {
        return target.getName().equalsIgnoreCase(botName)
            && (expectedId == null || expectedId.equals(target.getUniqueId()));
    }

    private boolean deliver(Player sender, Player target, String kind, String body) {
        if (target == null || target == sender || !isTarget(target) || !target.isOnline()
                || !sender.isOnline() || !target.canSee(sender)
                || !target.getListeningPluginChannels().contains(CHANNEL)) return false;
        String text = body.replaceAll("[\\p{Cc}]+", " ").strip();
        if (text.isEmpty() || !PLAYER_NAME.matcher(sender.getName()).matches()) return false;
        String packet = kind + "\n" + sender.getUniqueId() + "\n" + sender.getName() + "\n" + text;
        byte[] bytes = packet.getBytes(StandardCharsets.UTF_8);
        if (bytes.length > 2048) return false;
        target.sendPluginMessage(this, CHANNEL, bytes);
        return true;
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onChat(AsyncPlayerChatEvent event) {
        if (!publicChat || event.getMessage().startsWith("/")) return;
        // Check the actual recipient set so local chat and channel rules are preserved.
        Player sender = event.getPlayer();
        String body = event.getMessage();
        for (Player target : event.getRecipients()) {
            if (isTarget(target)) {
                Bukkit.getScheduler().runTask(this, () -> {
                    if (!event.isCancelled()) deliver(sender, target, "chat", body);
                });
                return;
            }
        }
    }

    @Override public boolean onCommand(CommandSender source, Command command, String label, String[] args) {
        if (!(source instanceof Player sender)) {
            source.sendMessage("Run this command in game.");
            return true;
        }
        if (args.length == 0) return false;
        boolean direct = command.getName().equalsIgnoreCase("mpwhisper");
        if (!deliver(sender, Bukkit.getPlayerExact(botName), direct ? "dm" : "chat", String.join(" ", args))) {
            source.sendMessage("旅伴目前不可用，请检查是否在线并启用了聊天桥。");
        } else source.sendMessage(direct ? "已递交旅伴，目标为已绑定的私聊。" : "已递交旅伴，目标为关联的公开群聊。");
        return true;
    }
}
