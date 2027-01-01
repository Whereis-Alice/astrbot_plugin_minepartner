package org.minepartner.forge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;

import static org.minepartner.forge.Json.*;

/** Loopback fixture for tests/test_forge.py. Uses the release Wire and Config classes, no game or mod loader. */
public final class WireProbe {
    public static void main(String[] args) throws Exception {
        var stdin = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        var config = Config.parse(JsonParser.parseString(stdin.readLine()).getAsJsonObject());
        try (Wire wire = new Wire(config, Rules.ACTIONS)) {
            wire.open(HttpClient.newHttpClient());
            long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(25);
            while (System.nanoTime() < until && wire.tick()) {
                JsonObject msg = wire.poll();
                if (msg == null) { Thread.sleep(5); continue; }
                JsonObject a = msg.getAsJsonObject("args");
                Object id = msg.get("id");
                switch (str(msg, "method")) {
                    case "connect" -> {
                        require(config.matches(a.getAsJsonObject("config")), "target mismatch");
                        wire.send(obj("event", "state", "data", obj("online", true, "name", config.username(),
                                "dimension", "overworld", "version", "1.20.1", "forge", obj("botania", "457"))));
                        wire.send(obj("id", id, "result", obj("connecting", true)));
                    }
                    case "action" -> {
                        var step = array(a, "actions").get(0).getAsJsonObject();
                        new Rules(obj("allow_dig", true, "allow_build", true)).check(step, false);
                        var item = str(step, "item");
                        var n = num(step, "count", 1);
                        wire.send(obj("event", "result", "data", obj("id", str(a, "id"), "index", 0,
                                "ok", true, "detail", "已备齐 " + item + " ×" + n + "，目标 " + n,
                                "proof", obj("op", "obtain", "item", item, "target", n, "held", n))));
                        wire.send(obj("id", id, "result", obj("accepted", str(a, "id"))));
                    }
                    case "query" -> wire.send(obj("id", id, "result", a));
                    case "close", "stop" -> wire.send(obj("id", id, "result", true));
                    default -> wire.send(obj("id", id, "error", "未知请求"));
                }
            }
        }
    }
}
