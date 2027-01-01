package org.minepartner.forge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;

import static org.minepartner.forge.Json.*;

record Config(String username, String host, int port, URI url, String token, Pairing pc) {
    static Config load(Path file) throws IOException {
        if (!Files.exists(file)) {
            Files.writeString(file, """
                    {
                      "username": "Alice",
                      "host": "localhost",
                      "port": 25565,
                      "url": "",
                      "token": ""
                    }
                    """, StandardCharsets.UTF_8);
        }
        require(Files.size(file) < 16384, "配置文件过大");
        return parse(JsonParser.parseString(Files.readString(file)).getAsJsonObject());
    }

    static Config parse(JsonObject o) {
        String user = str(o, "username");
        String host = str(o, "host").toLowerCase(Locale.ROOT);
        int port = num(o, "port", 0);
        require(user.matches("[A-Za-z0-9_]{1,16}"), "请检查游戏名");
        require(host.matches("[a-z0-9_.:-]{1,253}") && port >= 1 && port <= 65535, "请检查服务器标识");
        String endpoint = str(o, "url");
        String token = str(o, "token");
        if (o.has("gameLink")) {
            require(o.get("gameLink") instanceof JsonObject && !o.has("url") && !o.has("token")
                    && !o.has("mode"), "游戏端口与反向连接配置不能混用");
            return new Config(user, host, port, null, "", Pairing.load(o.getAsJsonObject("gameLink")));
        }
        require(!o.has("mode") && !o.has("identity"), "请上传游戏服专用配置");
        if (endpoint.isBlank() && token.isBlank()) return new Config(user, host, port, null, "", null);
        URI url = URI.create(endpoint);
        require(url.getPort() != 0 && url.getPort() <= 65535 && url.getHost() != null && url.getRawUserInfo() == null && url.getRawQuery() == null
                && url.getFragment() == null && ("wss".equals(url.getScheme()) ||
                ("ws".equals(url.getScheme()) && Set.of("127.0.0.1", "localhost", "[::1]").contains(url.getHost()))),
                "请使用无凭据、无参数的 WSS 地址");
        require(token.matches("[A-Za-z0-9_-]{40,90}"), "请从插件管理页生成 Forge 配对配置");
        return new Config(user, host, port, url, token, null);
    }

    boolean matches(JsonObject c) {
        return host.equalsIgnoreCase(str(c, "host")) && port == num(c, "port", 0)
                && username.equals(str(c, "username")) && "offline".equals(str(c, "auth"))
                && Set.of("", "1.20.1").contains(str(c, "version"));
    }

    UUID uuid() {
        // Separate from both real and vanilla offline accounts. A port change must not reset playerdata.
        return UUID.nameUUIDFromBytes(("minepartner:forge:" + username.toLowerCase(Locale.ROOT))
                .getBytes(StandardCharsets.UTF_8));
    }

    @Override public String toString() { return "MinePartner[" + username + "]"; }
}
