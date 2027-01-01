package org.minepartner.forge;

import org.junit.jupiter.api.Test;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.tree.ClassNode;
import org.objectweb.asm.tree.MethodInsnNode;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

/** Check the actual Forge call sites without booting a Minecraft server. */
class AdmissionTest {
    private List<String> playerListCalls(String type, String method) throws IOException {
        var node = new ClassNode();
        try (var bytes = getClass().getResourceAsStream(type + ".class")) {
            assertNotNull(bytes);
            new ClassReader(bytes).accept(node, ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
        }
        var calls = new ArrayList<String>();
        for (var m : node.methods) {
            if (method != null && !m.name.equals(method)) continue;
            for (var insn : m.instructions) {
                if (insn instanceof MethodInsnNode call && call.owner.equals("net/minecraft/server/players/PlayerList"))
                    calls.add(call.name);
            }
        }
        return calls;
    }

    @Test void serverChecksIdentityAndAdmissionBeforePlacement() throws IOException {
        var calls = playerListCalls("Actor", "join");
        int admission = calls.indexOf("canPlayerLogin");
        assertTrue(calls.contains("getPlayer") && calls.contains("getPlayerByName"));
        assertTrue(admission >= 0 && admission < calls.indexOf("placeNewPlayer"));
    }

    @Test void operatorStatusIsOwnedByTheServer() {
        assertAll("operator accounts", List.of("Actor", "Station").stream().map(type -> () -> {
            var calls = playerListCalls(type, null);
            for (String forbidden : Set.of("isOp", "getOps", "op", "deop"))
                assertFalse(calls.contains(forbidden), type + " calls PlayerList." + forbidden);
        }));
    }
}
