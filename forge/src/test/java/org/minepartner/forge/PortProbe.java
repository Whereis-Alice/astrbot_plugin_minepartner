package org.minepartner.forge;

import com.google.gson.JsonParser;
import io.netty.bootstrap.ServerBootstrap;
import io.netty.buffer.ByteBuf;
import io.netty.channel.*;
import io.netty.channel.nio.NioEventLoopGroup;
import io.netty.channel.socket.nio.NioServerSocketChannel;
import io.netty.handler.timeout.ReadTimeoutHandler;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.concurrent.TimeUnit;

import static org.minepartner.forge.Json.*;

/** Test fixture with a plain byte-echo handler where Forge's ordinary game decoder would be. */
public final class PortProbe {
    public static void main(String[] args) throws Exception {
        var stdin = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        var game = new NioEventLoopGroup(2);
        try (GamePort port = new GamePort()) {
            var parent = new ServerBootstrap().group(game).channel(NioServerSocketChannel.class)
                    .childHandler(new ChannelInitializer<Channel>() {
                        @Override public void initChannel(Channel ch) {
                            ch.pipeline().addLast("timeout", new ReadTimeoutHandler(30));
                            ch.pipeline().addLast("legacy_query", new ChannelInboundHandlerAdapter() {
                                @Override public void channelRead(ChannelHandlerContext ctx, Object msg) {
                                    ctx.writeAndFlush((ByteBuf) msg);
                                }
                            });
                        }
                    }).bind("127.0.0.1", 0).sync().channel();
            System.out.println(((java.net.InetSocketAddress)parent.localAddress()).getPort());
            var profiles = new ArrayList<Config>();
            for (var entry : JsonParser.parseString(stdin.readLine()).getAsJsonArray())
                profiles.add(Config.parse(entry.getAsJsonObject()));
            var routes = Roster.of(profiles).all().values().stream().map(GamePort.Slot::new).toList();
            port.attach(parent);
            port.configure(routes);
            System.out.println("ready");
            int requests = 0;
            var lastPlan = new HashMap<String, com.google.gson.JsonArray>();
            long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(140);
            while (System.nanoTime() < until) {
                if (stdin.ready()) {
                    var command = stdin.readLine();
                    if ("quit".equals(command)) break;
                    for (var route : routes) {
                        if (("dismiss " + route.config.username()).equals(command)) {
                            Session active = route.current.get();
                            if (active != null) active.send(obj("event", "end", "data",
                                    obj("reason", "已断开", "manual", true)));
                        }
                        if (route.config.username().equals(command)) {
                            Session active = route.current.get();
                            if (active != null) active.close();
                        }
                    }
                }
                for (var route : routes) {
                    Session link = route.current.get();
                    if (link == null || !link.tick()) continue;
                    var msg = link.poll();
                    if (msg == null) continue;
                    var a = msg.getAsJsonObject("args");
                    var id = msg.get("id");
                    var name = route.config.username();
                    switch (str(msg, "method")) {
                        case "connect" -> {
                            require(route.config.matches(a.getAsJsonObject("config")), "wrong profile");
                            link.send(obj("event", "state", "data", obj("online", true, "name", name,
                                    "dimension", "overworld", "version", "1.20.1")));
                            link.send(obj("id", id, "result", obj("connecting", true)));
                        }
                        case "query" -> link.send(obj("id", id, "result", obj("bot", name, "query", a,
                                "actions", requests, "lastPlan", lastPlan.get(name))));
                        case "action" -> {
                            requests++;
                            var steps = array(a, "actions");
                            lastPlan.put(name, steps);
                            var step = steps.get(steps.size() - 1).getAsJsonObject();
                            var op = str(step, "op");
                            var proof = switch (op) {
                                case "enter" -> obj("op", op, "inside", List.of(2, 64, -1), "player", str(step, "player"));
                                case "exit" -> obj("op", op, "outside", List.of(7, 64, -1), "player", str(step, "player"));
                                case "organize" -> obj("op", op, "free", 26, "gained", 12);
                                case "bedspawn" -> obj("op", op, "confirmed", true, "head", List.of(5, 64, -1));
                                default -> null;
                            };
                            // A fast action can report success before the acceptance frame arrives.
                            link.send(obj("event", "result", "data", obj("id", str(a, "id"), "ok", true,
                                    "index", steps.size() - 1, "proof", proof, "bot", name,
                                    "detail", name + switch (op) {
                                        case "bedspawn" -> " 已设置重生点";
                                        case "exit" -> " 已到室外";
                                        case "organize" -> " 已整理背包，腾出 12 格，剩余空位 26 格";
                                        default -> " 已进屋";
                                    })));
                            link.send(obj("id", id, "result", obj("accepted", str(a, "id"))));
                        }
                        case "stop", "close" -> link.send(obj("id", id, "result", true));
                        default -> link.send(obj("id", id, "error", "未知请求"));
                    }
                }
                Thread.sleep(3);
            }
            port.close();
            routes.forEach(GamePort.Slot::close);
            parent.close().sync();
        } finally { game.shutdownGracefully(0, 1, TimeUnit.SECONDS).sync(); }
    }
}
