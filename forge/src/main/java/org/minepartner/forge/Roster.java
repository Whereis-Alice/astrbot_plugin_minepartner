package org.minepartner.forge;

import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

import static org.minepartner.forge.Json.*;

/** Validate the entire candidate roster before replacing any live binding. */
final class Roster {
    static final String FOLDER = "minepartner-bots";
    private final Map<String, Config> configs;
    private static final Pattern NAME = Pattern.compile("^[@＠]?([a-zA-Z0-9_]{1,16})(?=$|[\\p{javaWhitespace}，,、：:!！?？。~～\\p{IsHan}])[\\p{javaWhitespace}，,、：:]*");
    record Message(String name, String text) {}

    private Roster(Map<String, Config> configs) { this.configs = Collections.unmodifiableMap(configs); }
    static String key(String name) { return name.toLowerCase(Locale.ROOT); }

    static Roster of(Collection<Config> profiles) {
        require(!profiles.isEmpty(), "请先添加伙伴档案");
        var map = new LinkedHashMap<String, Config>();
        for (var cfg : profiles) {
            require(!map.containsKey(key(cfg.username())), "伙伴游戏名重复（忽略大小写）");
            for (var old : map.values()) {
                require(old.token().isEmpty() || !old.token().equals(cfg.token()), "请为每个伙伴单独生成配对密钥");
                require(old.pc() == null || cfg.pc() == null ||
                        (!old.pc().name.equals(cfg.pc().name) && !old.pc().sameController(cfg.pc())),
                        "请为每个伙伴单独生成配对文件");
            }
            map.put(key(cfg.username()), cfg);
        }
        return new Roster(map);
    }

    static Roster load(Path directory) {
        var profiles = new ArrayList<Config>();
        try {
            Path folder = directory.resolve(FOLDER);
            Files.createDirectories(folder);
            try (var files = Files.list(folder)) {
                for (var path : files.filter(p -> p.getFileName().toString().endsWith(".json")).sorted().toList()) {
                    require(Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS), "请使用普通 JSON 文件");
                    profiles.add(Config.load(path));
                }
            }
            Path legacy = directory.resolve("minepartner-forge.json");
            if (profiles.isEmpty() || Files.exists(legacy)) {
                Config first = Config.load(legacy);
                // The legacy, unpaired trial file isn't an extra bot when named profiles exist.
                if (profiles.isEmpty() || first.url() != null || first.pc() != null) profiles.add(0, first);
            }
        } catch (Exception e) {
            throw fail("请检查 config/minepartner-forge.json 与 config/minepartner-bots 下的伙伴配置和证书");
        }
        return of(profiles);
    }

    Map<String, Config> all() { return configs; }
    String names() { return String.join("、", configs.values().stream().map(Config::username).toList()); }

    String select(String name) {
        if (name.isBlank()) {
            require(configs.size() == 1, "请用 minepartner bot <游戏名> <操作> 指定伙伴");
            return configs.keySet().iterator().next();
        }
        require(configs.containsKey(key(name)), "没有这个伙伴，请查看 minepartner status");
        return key(name);
    }

    Message whisper(String text) {
        text = text.strip();
        var match = NAME.matcher(text);
        String name = match.find() ? key(match.group(1)) : "";
        if (configs.size() == 1 && !text.startsWith("@") && !text.startsWith("＠") && !configs.containsKey(name)) {
            return new Message(select(""), text);
        }
        require(configs.containsKey(name) && !text.substring(match.end()).isBlank(),
                "用法 /mpmsg <伙伴游戏名> <内容>，可选 " + names());
        return new Message(name, text.substring(match.end()).strip());
    }

    /** A named call has one recipient. A generic !mp cannot issue the same order to multiple bots. */
    Message publicChat(String text) {
        text = text.strip();
        boolean order = text.regionMatches(true, 0, "!mp ", 0, 4);
        String rest = order ? text.substring(4).strip() : text;
        var match = NAME.matcher(rest);
        if (match.find() && configs.containsKey(key(match.group(1)))) {
            String body = rest.substring(match.end()).strip();
            if (order && body.isBlank()) return null;
            if (order) text = "!mp " + body;
            return new Message(key(match.group(1)), text);
        }
        if (order && (configs.size() > 1 || rest.startsWith("@") || rest.startsWith("＠"))) return null;
        return new Message("", text);
    }
}
