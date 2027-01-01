package org.minepartner.forge;

import java.net.http.HttpClient;
import java.net.http.WebSocket;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/** One logical session per socket. No network callback can touch Minecraft objects. */
final class Wire extends Session implements WebSocket.Listener {
    private final AtomicInteger pending = new AtomicInteger();
    private final StringBuilder buffer = new StringBuilder();
    private final Config config;
    private final List<String> actions;
    private volatile WebSocket socket;
    private CompletableFuture<?> writes = CompletableFuture.completedFuture(null);

    Wire(Config config, List<String> actions) {
        this.config = config;
        this.actions = List.copyOf(actions);
    }

    void open(HttpClient client) {
        client.newWebSocketBuilder().connectTimeout(Duration.ofSeconds(12))
                .buildAsync(config.url(), this).whenComplete((ws, error) -> {
                    if (error != null) {
                        reason = "连接未建立，请检查反代地址、证书和监听状态";
                        close();
                    }
                });
    }

    @Override public void onOpen(WebSocket ws) {
        socket = ws;
        if (dead) { ws.abort(); return; }
        hello(config, actions);
        ws.request(1);
    }

    @Override public CompletionStage<?> onText(WebSocket ws, CharSequence part, boolean end) {
        if (dead || buffer.length() + part.length() >= FRAME) { close(); return null; }
        buffer.append(part);
        if (end) {
            receive(buffer.toString());
            buffer.setLength(0);
        }
        ws.request(1);
        return null;
    }

    @Override public CompletionStage<?> onClose(WebSocket ws, int code, String reason) {
        this.reason = switch (code) {
            case 4003 -> "配对被拒绝，请核对密钥和是否已连接其他实例";
            case 4004 -> "当前档案、引擎或版本不匹配";
            default -> "连接关闭，状态码 " + code;
        };
        dead = true;
        return null;
    }

    @Override public void onError(WebSocket ws, Throwable error) { close(); }

    @Override synchronized void write(String line) {
        WebSocket ws = socket;
        if (dead || ws == null) return;
        if (pending.incrementAndGet() > 64) { close(); return; }
        // HttpClient permits only one pending text send. Serialize writes without blocking a server tick.
        writes = writes.thenCompose(ignored -> ws.sendText(line, true)).orTimeout(8, TimeUnit.SECONDS)
                .whenComplete((ignored, ex) -> {
                    pending.decrementAndGet();
                    if (ex != null) close();
                });
    }

    @Override void disconnect() {
        WebSocket ws = socket;
        if (ws != null) ws.abort();
    }
}
