package org.minepartner.forge;

import com.google.gson.JsonObject;
import io.netty.buffer.Unpooled;
import io.netty.channel.embedded.EmbeddedChannel;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.minepartner.forge.Json.*;

class RosterTest {
    private JsonObject profile(String name) {
        return obj("username", name, "host", "test.example", "port", 24444);
    }

    private Roster two() {
        return Roster.of(List.of(Config.parse(profile("Lilac")), Config.parse(profile("Nova"))));
    }

    @Test void namesAndProfilesAreIndependent() {
        var roster = two();
        assertEquals("lilac", roster.select("LiLAc"));
        assertNotEquals(roster.all().get("lilac").uuid(), roster.all().get("nova").uuid());
        assertThrows(Refused.class, () -> roster.select(""));
        assertThrows(Refused.class, () -> roster.select("Other"));
        assertThrows(Refused.class, () -> Roster.of(List.of(Config.parse(profile("Fox")), Config.parse(profile("fox")))));
        var a = profile("One");
        a.addProperty("url", "wss://test.example/minepartner");
        a.addProperty("token", "m".repeat(43));
        var b = a.deepCopy();
        b.addProperty("username", "Two");
        assertThrows(Refused.class, () -> Roster.of(List.of(Config.parse(a), Config.parse(b))));
    }

    @Test void whispersAreAddressedOrRefused() {
        var roster = two();
        assertEquals(new Roster.Message("nova", "跟着我"), roster.whisper("@Nova 跟着我"));
        assertEquals(new Roster.Message("nova", "进屋"), roster.whisper("＠Nova，进屋"));
        assertEquals(new Roster.Message("nova", "右键床"), roster.whisper("Nova： 右键床"));
        assertThrows(Refused.class, () -> roster.whisper("@Nova，"));
        assertThrows(Refused.class, () -> roster.whisper("Nova2，进屋"));
        assertEquals(new Roster.Message("lilac", "帮我找床"), roster.whisper("lilac 帮我找床"));
        assertThrows(Refused.class, () -> roster.whisper("跟着我"));
        assertThrows(Refused.class, () -> roster.whisper("@Nobody 别发给另一个人"));
        var one = Roster.of(List.of(Config.parse(profile("Echo"))));
        assertEquals(new Roster.Message("echo", "跟着我"), one.whisper("跟着我"));
        assertThrows(Refused.class, () -> one.whisper("@Nova 跟着我"));
        assertEquals(new Roster.Message("echo", "跟着我"), one.whisper("Echo　跟着我"));
        assertNull(one.publicChat("!mp @Nova 跟着我"));
    }

    @Test void publicCommandCannotBroadcastToTwoBots() {
        var r = two();
        assertNull(r.publicChat("!mp 跟着我"));
        assertEquals("lilac", r.publicChat("Lilac跟着我").name());
        assertEquals("nova", r.publicChat("＠NOVA，进屋").name());
        assertEquals("", r.publicChat("Nova2 hi").name());
        assertEquals(new Roster.Message("nova", "!mp 保护这里"), r.publicChat("!mp @Nova 保护这里"));
        assertEquals(new Roster.Message("nova", "!mp 进屋"), r.publicChat("!mp @Nova，进屋"));
        assertEquals(new Roster.Message("lilac", "!mp 去点床"), r.publicChat("!mp ＠lilac　去点床"));
        assertNull(r.publicChat("!mp @Nova，"));
        assertEquals("", r.publicChat("今天天气怎么样").name());
    }

    @Test void addingProfilesReplacesOnlyTheUnpairedTrial(@TempDir Path root) throws Exception {
        assertEquals(1, Roster.load(root).all().size());
        Path bots = root.resolve(Roster.FOLDER);
        var a = profile("Oak");
        Files.writeString(bots.resolve("Oak.json"), a.toString());
        assertEquals("oak", Roster.load(root).select(""));
        Files.writeString(bots.resolve("Birch.json"), profile("Birch").toString());
        var current = Roster.load(root);
        assertEquals(2, current.all().size());
        Files.writeString(bots.resolve("bad.json"), "{");
        assertThrows(Refused.class, () -> Roster.load(root));
        assertEquals(2, current.all().size());
        Files.delete(bots.resolve("bad.json"));
        var legacy = profile("Bridge");
        legacy.addProperty("url", "ws://127.0.0.1:28500/minepartner");
        legacy.addProperty("token", "M".repeat(43));
        Files.writeString(root.resolve("minepartner-forge.json"), legacy.toString());
        assertEquals(3, Roster.load(root).all().size());
    }

    @Test void clientFileCannotBeMistakenForServerConfig() {
        var client = profile("Rose_12");
        client.addProperty("mode", "minepartner-forge-1");
        assertThrows(Refused.class, () -> Config.parse(client));
        var bogus = profile("Rose_12");
        bogus.add("gameLink", obj("password", "super-secret"));
        assertThrows(Refused.class, () -> Config.parse(bogus));
        bogus.addProperty("url", "wss://test.example");
        assertThrows(Refused.class, () -> Config.parse(bogus));
    }

    @Test void graceHasFixedExpiryAndCanBeCleared() {
        var grace = new Grace();
        long instant = TimeUnit.SECONDS.toNanos(1);
        assertFalse(grace.waiting());
        assertTrue(grace.begin(instant));
        assertFalse(grace.begin(instant + 50 * instant));
        assertFalse(grace.expired(90 * instant));
        assertTrue(grace.expired(91 * instant));
        grace.reset();
        assertFalse(grace.waiting());
        assertFalse(grace.expired(1000 * instant));
    }

    @Test void noInboxReplayOrTakeover() {
        var cfg = Config.parse(profile("Harbor"));
        var slot = new GamePort.Slot(cfg);
        Session a = new Wire(cfg, Rules.ACTIONS);
        Session b = new Wire(cfg, Rules.ACTIONS);
        assertTrue(slot.accept(a));
        assertFalse(slot.accept(b));
        a.receive("{\"ready\":true,\"forge\":1,\"want\":true}");
        a.receive("{\"id\":42,\"method\":\"action\",\"args\":{}}");
        a.close();
        assertNull(a.poll());
        assertTrue(slot.accept(b));
        b.receive("{\"ready\":true,\"forge\":1,\"want\":false}");
        assertTrue(b.ready());
        assertFalse(b.requested());
        assertNull(b.poll());
        slot.close();
        assertFalse(b.ready());
        assertFalse(slot.accept(new Wire(cfg, Rules.ACTIONS)));
    }

    @Test void shelterSideUsesRoofEvidenceFirst() {
        assertEquals(1, Shelter.side(7, -1, -3, false));
        assertEquals(-1, Shelter.side(-1, 8, 3, false));
        assertEquals(0, Shelter.side(-1, -1, 3, true));
        assertEquals(0, Shelter.side(7, 7, 3, false));
        assertEquals(1, Shelter.side(7, 7, -2, true));
        assertEquals(-1, Shelter.side(7, 7, 2, true));
        assertEquals(0, Shelter.side(7, 7, 0, true));
    }

    @Test void bedspawnIsDistinctFromSleep() {
        Rules r = new Rules(obj());
        assertTrue(Rules.ACTIONS.containsAll(List.of("sleep", "enter", "bedspawn")));
        assertDoesNotThrow(() -> r.check(obj("op", "bedspawn"), false));
        assertThrows(Refused.class, () -> r.check(obj("op", "bedspawn"), true));
        assertDoesNotThrow(() -> r.check(obj("op", "enter"), false));
        assertDoesNotThrow(() -> r.check(obj("op", "enter", "player", "Guide"), false));
        assertThrows(Refused.class, () -> r.check(obj("op", "enter", "player", "Guide"), true));
        assertThrows(Refused.class, () -> r.check(obj("op", "enter", "player", "Guide", "pos", List.of(0, 64, 0)), false));
        assertDoesNotThrow(() -> r.check(obj("op", "sleep"), true));
    }

    @Test void inactiveProtocolLeavesPlayerDataAlone() {
        try (GamePort port = new GamePort()) {
            var channel = new EmbeddedChannel(port.new Protocol());
            var data = Unpooled.wrappedBuffer(new byte[]{22, 0, 0, 1, 0});
            channel.writeInbound(data);
            io.netty.buffer.ByteBuf received = channel.readInbound();
            assertEquals(5, received.readableBytes());
            received.release();
            assertFalse(channel.finishAndReleaseAll());
        }
    }
}
