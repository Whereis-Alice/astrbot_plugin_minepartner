package org.minepartner.forge;

import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;
import static org.minepartner.forge.Json.*;
import static org.minepartner.forge.Excavation.*;
import static org.minepartner.forge.Route.Point;

class ExcavationTest {
    @Test void seekAndGatherAcceptDeepOreWithoutSubstitutingExactOrders() {
        for (var mode : Fieldwork.Search.values()) {
            boolean family = mode == Fieldwork.Search.SEEK || mode == Fieldwork.Search.GATHER;
            for (var mineral : LEVELS.keySet()) {
                String ore = Mining.SOURCE.get(mineral);
                assertEquals(family, mode.variants(ore));
                assertFalse(mode.variants("deepslate_" + ore));
            }
            assertFalse(mode.variants("stone"));
            assertFalse(mode.variants("mythicbotany:dragonstone_ore"));
        }
    }

    @Test void doesNotInterpretGatheringAsPermissionForATunnel() {
        var r = new Rules(obj("allow_dig", true, "max_blocks", 16));
        for (String item : LEVELS.keySet()) {
            assertTrue(Mining.SOURCE.containsKey(item));
            var step = obj("op","prospect","item",item,"count",4);
            assertThrows(Refused.class, () -> r.check(step, false));
            step.addProperty("tunnel", true);
            assertThrows(Refused.class, () -> r.check(step, true));
            assertThrows(Refused.class, () -> new Rules(obj()).check(step, false));
            r.check(step, false);
            step.addProperty("ordered", true);
            assertThrows(Refused.class, () -> r.check(step, false));
        }
        assertThrows(Refused.class, () -> r.check(obj("op","prospect","item","oak_log","tunnel",true), false));
        assertThrows(Refused.class, () -> r.check(obj("op","prospect","item","coal","tunnel",true,"count",17), false));
    }

    @Test void descentClearsHeadroomFirstAndNeverCutsTheFloorOrCurrentColumn() {
        for (int level : LEVELS.values()) {
            for (int[] d : new int[][]{{0,1},{0,-1},{1,0},{-1,0}}) {
                Point here = new Point(10, 100, -10);
                for (int i = 0; i < 170; i++) {
                    var face = face(here, d[0], d[1], level);
                    assertEquals(here.y() > level ? 3 : 2, face.cut().size());
                    assertEquals(here.y()+1, face.cut().get(0).y());
                    assertEquals(here.y() > level ? here.y()-1 : here.y(), face.landing().y());
                    var floor = face.landing().add(0,-1,0);
                    assertFalse(face.cut().contains(floor));
                    assertFalse(face.cut().contains(here.add(0,-1,0)));
                    for (int j=0;j<face.cut().size();j++)
                        assertEquals(here.add(d[0],1-j,d[1]), face.cut().get(j));
                    here = face.landing();
                }
                assertEquals(level, here.y());
            }
        }
        assertThrows(IllegalArgumentException.class, () -> face(new Point(0,64,0),0,0,16));
    }

    @Test void preserveVisibleNonTargetVeinsWhenChoosingASidePassage() {
        var origin = new Point(0, 64, 0);
        for (int level : List.of(16, 96)) {
            var ahead = face(origin, 1, 0, level);
            var side = face(origin, 0, 1, level);
            assertTrue(ahead.avoids(Set.of()));
            for (var block : ahead.cut()) {
                assertFalse(ahead.avoids(Set.of(block)));
                assertTrue(side.avoids(Set.of(block)));
                assertFalse(side.avoids(Set.of(block, side.landing())));
            }
        }
    }

    @Test void rejectEveryUnsafeLayerBeforeStartingAndAfterEachCut() {
        for (int level : List.of(16, 96)) {
            var f = face(new Point(0,64,0),1,0,level);
            var floor = f.landing().add(0,-1,0);
            for (var empty : List.of(Tile.AIR,Tile.EARTH)) {
                assertTrue(safe(f,q -> q.equals(floor) ? Tile.SUPPORT : empty));
                assertFalse(safe(f,q -> q.equals(floor) ? Tile.UNSAFE : empty));
                assertFalse(safe(f,q -> q.equals(floor) ? Tile.AIR : empty));
                for (var cell : f.cut()) {
                    assertFalse(safe(f,q -> q.equals(floor) ? Tile.SUPPORT : q.equals(cell) ? Tile.UNSAFE : empty));
                    assertFalse(safe(f,q -> q.equals(floor) || q.equals(cell) ? Tile.SUPPORT : empty));
                }
            }
        }
    }
}
