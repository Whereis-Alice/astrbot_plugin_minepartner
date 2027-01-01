package org.minepartner.forge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;

import static org.minepartner.forge.Json.*;

/** Single-use, ordered RPC stream shared by the outbound WebSocket and the paired PC. */
abstract class Session implements AutoCloseable {
    static final int FRAME = 65536;
    static final String VERSION = "0.1.3";
    private final ArrayBlockingQueue<JsonObject> inbox = new ArrayBlockingQueue<>(48);
    volatile boolean dead;
    volatile String reason = "";
    private volatile boolean ready;
    private volatile boolean requested = true;
    private volatile long last = System.nanoTime();
    private long beat;

    String reason() { return reason; }

    void hello(Config config, List<String> actions) {
        send(obj("protocol", 1, "token", config.pc() == null ? config.token() : null, "forge", 1, "terrain", 1,
                "mod_version", VERSION, "minecraft", "1.20.1", "actions", actions,
                "host", config.host(), "port", config.port(), "username", config.username()));
    }

    void receive(String text) {
        if (dead) return;
        try {
            require(text.getBytes(StandardCharsets.UTF_8).length < FRAME, "消息过大");
            var msg = JsonParser.parseString(text).getAsJsonObject();
            last = System.nanoTime();
            if (!ready) {
                require(yes(msg, "ready") && num(msg, "forge", 0) == 1, "需要支持 Forge 的插件");
                requested = !msg.has("want") || yes(msg, "want");
                ready = true;
            } else if (!msg.has("heartbeat")) {
                require(msg.get("id") instanceof com.google.gson.JsonPrimitive id && id.isNumber()
                        && msg.get("args") instanceof JsonObject && !str(msg, "method").isEmpty()
                        && inbox.offer(msg), "无效请求或请求过多");
            }
        } catch (RuntimeException | StackOverflowError ignored) { close(); }
    }

    boolean ready() { return ready && !dead; }
    boolean requested() { return requested; }
    JsonObject poll() { return ready() ? inbox.poll() : null; }

    boolean tick() {
        long now = System.nanoTime();
        if (now - last > TimeUnit.SECONDS.toNanos(ready ? 35 : 18)) {
            reason = "等待控制端响应超时";
            close();
        }
        if (ready() && now - beat > TimeUnit.SECONDS.toNanos(10)) {
            beat = now;
            send(obj("heartbeat", System.currentTimeMillis()));
        }
        return !dead;
    }

    void send(JsonObject frame) {
        if (dead) return;
        String data = GSON.toJson(frame);
        if (data.getBytes(StandardCharsets.UTF_8).length >= FRAME) {
            if (!frame.has("id")) { close(); return; }
            data = GSON.toJson(obj("id", frame.get("id"), "error", "响应过大，请缩小查询范围"));
        }
        write(data);
    }

    abstract void write(String line);
    abstract void disconnect();

    @Override public void close() {
        dead = true;
        inbox.clear();
        disconnect();
    }
}
