package org.minepartner.forge;

import io.netty.buffer.ByteBuf;
import io.netty.buffer.Unpooled;
import io.netty.channel.Channel;
import io.netty.channel.ChannelHandlerContext;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.SimpleChannelInboundHandler;
import io.netty.handler.codec.ByteToMessageDecoder;
import io.netty.handler.codec.LineBasedFrameDecoder;
import io.netty.handler.ssl.AbstractSniHandler;
import io.netty.handler.ssl.SslHandler;
import io.netty.handler.ssl.SslCloseCompletionEvent;
import io.netty.handler.ssl.SslHandshakeCompletionEvent;
import io.netty.handler.timeout.WriteTimeoutHandler;
import io.netty.util.concurrent.Future;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.minepartner.forge.Json.*;

/**
 * Optional application protocol for this server's companions. Ordinary Minecraft traffic is
 * forwarded byte for byte. No second listening socket, game login, or general-purpose tunnel.
 * Only an authenticated controller can reach a slot, and only the main thread can poll it.
 */
final class GamePort implements AutoCloseable {
    private static final String HOOK = "minepartner-listener";
    private final Set<Channel> parents = new HashSet<>();
    private final Set<Channel> sessions = ConcurrentHashMap.newKeySet();
    private final Semaphore pending = new Semaphore(8);
    private volatile Map<String, Slot> routes = Map.of();
    private volatile boolean closed;

    static final class Slot implements AutoCloseable {
        final Config config;
        final AtomicReference<Session> current = new AtomicReference<>();
        private boolean closed;

        Slot(Config config) { this.config = config; }

        synchronized boolean accept(Session next) {
            if (closed) return false;
            var old = current.get();
            if (old != null && !old.dead) return false;
            current.set(next);
            return true;
        }

        @Override public synchronized void close() {
            closed = true;
            var session = current.getAndSet(null);
            if (session != null) session.close();
        }
    }

    void configure(Iterable<Slot> slots) {
        var next = new HashMap<String, Slot>();
        for (var slot : slots) {
            var key = slot.config.pc().name;
            require(next.put(key, slot) == null, "伙伴配置重复，请重新配对");
        }
        routes = Map.copyOf(next);
    }

    void attach(Channel parent) {
        if (parents.contains(parent)) return;
        parent.pipeline().addFirst(HOOK, new ChannelInboundHandlerAdapter() {
            @Override public void channelRead(ChannelHandlerContext ctx, Object value) {
                if (!routes.isEmpty() && value instanceof Channel child) {
                    child.pipeline().addFirst(new ChannelInboundHandlerAdapter() {
                        @Override public void channelActive(ChannelHandlerContext ctx) {
                            var chain = ctx.pipeline();
                            // Keep the normal idle timeout in front of the discriminator on the Forge pipeline.
                            String after = chain.get("timeout") == null ? ctx.name() : "timeout";
                            chain.addAfter(after, "minepartner-protocol", new Protocol());
                            chain.remove(this);
                            ctx.fireChannelActive();
                        }
                    });
                }
                ctx.fireChannelRead(value);
            }
        });
        parents.add(parent);
    }

    final class Protocol extends ByteToMessageDecoder {
        @Override protected void decode(ChannelHandlerContext ctx, ByteBuf buf, List<Object> out) {
            int n = buf.readableBytes();
            int i = buf.readerIndex();
            if (n == 0) return;
            // A handshake of length 22 starts with 0x16 too. Minecraft's handshake packet id is 0.
            if (routes.isEmpty() || buf.getUnsignedByte(i) != 22 ||
                    n >= 2 && buf.getUnsignedByte(i + 1) != 3 ||
                    n >= 3 && (buf.getUnsignedByte(i + 2) < 1 || buf.getUnsignedByte(i + 2) > 3)) {
                ctx.pipeline().remove(this); // ByteToMessageDecoder forwards the entire cumulation.
                return;
            }
            if (n < 9) return;
            if (buf.getUnsignedByte(i + 5) != 1 || buf.getUnsignedMedium(i + 6) > 32768 ||
                    !pending.tryAcquire()) {
                buf.skipBytes(n);
                ctx.close();
                return;
            }
            Channel ch = ctx.channel();
            sessions.add(ch);
            var admission = new Admission();
            ch.closeFuture().addListener(f -> {
                sessions.remove(ch);
                admission.release();
            });
            if (closed) { buf.skipBytes(n); ctx.close(); return; }
            ctx.executor().schedule(() -> { if (!admission.finished) ch.close(); }, 8, TimeUnit.SECONDS);
            ctx.pipeline().addAfter(ctx.name(), "minepartner-sni", new Select(admission));
            ctx.pipeline().addAfter("minepartner-sni", "minepartner-error", new ChannelInboundHandlerAdapter() {
                @Override public void exceptionCaught(ChannelHandlerContext c, Throwable cause) { c.close(); }
            });
            ctx.pipeline().remove(this);
        }
    }

    private final class Admission {
        boolean finished;
        void release() {
            if (finished) return;
            finished = true;
            pending.release();
        }
    }

    private final class Select extends AbstractSniHandler<Slot> {
        private final Admission admission;
        Select(Admission admission) { this.admission = admission; }
        @Override protected Future<Slot> lookup(ChannelHandlerContext ctx, String name) {
            return ctx.executor().newSucceededFuture(name == null ? null : routes.get(name));
        }
        @Override protected void onLookupComplete(ChannelHandlerContext ctx, String name, Future<Slot> result) {
            Slot slot = result.getNow();
            if (slot == null || closed) { ctx.close(); return; }
            SslHandler tls = new SslHandler(slot.config.pc().engine());
            tls.setHandshakeTimeoutMillis(7000);
            var pipe = ctx.pipeline();
            pipe.addAfter(ctx.name(), "minepartner-lines", new LineBasedFrameDecoder(Session.FRAME - 1, true, true));
            pipe.addAfter("minepartner-lines", "minepartner-write", new WriteTimeoutHandler(8));
            pipe.addAfter("minepartner-write", "minepartner-client", new Client(slot, tls, admission));
            // Replacing the SNI decoder last preserves all bytes, including fragmented ClientHello.
            pipe.replace(this, "minepartner-tls", tls);
        }
    }

    private final class Client extends SimpleChannelInboundHandler<ByteBuf> {
        private final Slot slot;
        private final SslHandler tls;
        private final Admission admission;
        private Direct link;
        Client(Slot slot, SslHandler tls, Admission admission) {
            this.slot = slot;
            this.tls = tls;
            this.admission = admission;
        }
        @Override public void userEventTriggered(ChannelHandlerContext ctx, Object event) {
            if (event instanceof SslCloseCompletionEvent) {
                release();
                ctx.close();
                return;
            }
            if (!(event instanceof SslHandshakeCompletionEvent done)) return;
            admission.release();
            var pairing = slot.config.pc();
            if (!done.isSuccess() || closed || routes.get(pairing.name) != slot ||
                    !pairing.paired(tls.engine()) || link != null) { ctx.close(); return; }
            Direct next = new Direct(ctx);
            if (!slot.accept(next)) { ctx.close(); return; }
            link = next;
            link.hello(slot.config, Rules.ACTIONS);
        }
        @Override protected void channelRead0(ChannelHandlerContext ctx, ByteBuf msg) throws Exception {
            if (link == null || msg.readableBytes() >= Session.FRAME) { ctx.close(); return; }
            link.receive(StandardCharsets.UTF_8.newDecoder().decode(msg.nioBuffer()).toString());
        }
        private void release() {
            if (link != null) {
                link.dead = true;
                slot.current.compareAndSet(link, null);
            }
        }
        @Override public void channelInactive(ChannelHandlerContext ctx) {
            release();
            ctx.fireChannelInactive();
        }
    }

    private static final class Direct extends Session {
        private final ChannelHandlerContext ctx;
        private final AtomicInteger pending = new AtomicInteger();
        Direct(ChannelHandlerContext ctx) { this.ctx = ctx; }
        @Override void write(String line) {
            if (!ctx.channel().isActive() || pending.incrementAndGet() > 64) { close(); return; }
            ctx.writeAndFlush(Unpooled.copiedBuffer(line + "\n", StandardCharsets.UTF_8)).addListener(f -> {
                pending.decrementAndGet();
                if (!f.isSuccess()) close();
            });
        }
        @Override void disconnect() { ctx.close(); }
    }

    @Override public void close() {
        closed = true;
        routes = Map.of();
        for (var parent : parents) {
            if (parent.pipeline().get(HOOK) != null) parent.pipeline().remove(HOOK);
        }
        parents.clear();
        sessions.forEach(Channel::close);
    }
}
