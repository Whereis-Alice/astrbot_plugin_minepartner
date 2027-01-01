package org.minepartner.forge;

import org.junit.jupiter.api.Test;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.minepartner.forge.Route.*;
import static org.minepartner.forge.Json.*;

class TravelTest {
    private final Point start = new Point(0,64,0);
    private Edge walk(int x, int z) { return new Edge(start.add(x,0,z), Edit.WALK, null); }

    @Test void sprintUsesLandFoodThresholdAndActualInputs() {
        for (int food = 0; food <= 20; food++) {
            assertEquals(food > 6, Stride.ready(food, true, false, false, .8F));
            assertFalse(Stride.ready(food, false, false, false, 1));
            assertFalse(Stride.ready(food, true, true, false, 1));
            assertFalse(Stride.ready(food, true, false, true, 1));
            assertFalse(Stride.ready(food, true, false, false, .79F));
        }
    }

    @Test void sprintContinuousAlongStraightOrDiagonalStopsBeforeObstacles() {
        for (int x = -1; x <= 1; x++) for (int z = -1; z <= 1; z++) {
            if (x == 0 && z == 0) continue;
            var a = walk(x,z);
            var b = walk(2*x,2*z);
            var line = List.of(a,b);
            assertTrue(Stride.runway(start, line.iterator(), x,z, q->true));
            assertTrue(Stride.runway(a.to(), line.iterator(), x*.43,z*.43, q->true));
            assertFalse(Stride.runway(start, line.iterator(), -x,-z, q->true));
            assertFalse(Stride.runway(start, line.iterator(), x,z, q->!q.equals(b.to())));
            assertFalse(Stride.runway(start, List.of(a).iterator(), x,z, q->true));
            assertFalse(Stride.runway(start, List.of(a,walk(x-z,z+x)).iterator(), x,z, q->true));
            for (var edit : List.of(Edit.MINE, Edit.SUPPORT, Edit.OPEN)) {
                assertFalse(Stride.runway(start, List.of(a,new Edge(b.to(),edit,b.to())).iterator(),x,z,q->true));
                assertFalse(Stride.runway(start, List.of(new Edge(a.to(),edit,a.to()),b).iterator(),x,z,q->true));
            }
        }
        assertFalse(Stride.runway(start, List.of(walk(1,0),new Edge(start.add(2,-1,0),Edit.WALK,null))
                .iterator(),1,0,q->true));
    }

    @Test void chooseReachableOutdoorLandingAroundCornerAndThroughDoor() {
        var grid = List.of(
                "#########",
                "#.#..D..#",
                "#S#.#.#O#",
                "#...#.#.#",
                "#####D###",
                "#O...O..#",
                "#########");
        for (boolean closed : List.of(false,true)) {
            var route = new Route(new Point(1,0,2), null, q->grid.get(q.z()).charAt(q.x()) == 'O', p->{
                var edges = new ArrayList<Edge>();
                for (var q : List.of(p.add(0,0,-1),p.add(1,0,0),p.add(0,0,1),p.add(-1,0,0))) {
                    char c = grid.get(q.z()).charAt(q.x());
                    if (c == '#' || (closed && c == 'D' && q.z() == 4)) continue;
                    edges.add(new Edge(q,c=='D'?Edit.OPEN:Edit.WALK,null));
                }
                return edges;
            });
            int ticks = 1;
            while (!route.advance(1,Long.MAX_VALUE)) assertTrue(++ticks < 90);
            assertTrue(route.found());
            assertTrue(route.steps().stream().anyMatch(s->s.edit()==Edit.OPEN));
            assertTrue(route.steps().stream().allMatch(s->s.edit()==Edit.WALK || s.edit()==Edit.OPEN));
            assertEquals(new Point(7,0,2), route.steps().get(route.steps().size()-1).to());
        }
    }

    @Test void unreachableExteriorNeverReturnsPartialSuccess() {
        var route = new Route(start, null, q -> q.x()==5, p -> p.x()<4 ? List.of(walk(p.x()+1,0)) : List.of());
        assertTrue(route.advance(20,Long.MAX_VALUE));
        assertFalse(route.found());
        assertTrue(route.steps().isEmpty());
    }

    @Test void escortTargetNeedsUserAndCannotBeMixedWithDoor() {
        var rules = new Rules(obj());
        for (String op : List.of("exit","enter")) {
            rules.check(obj("op",op),true);
            rules.check(obj("op",op,"player","Alex"),false);
            assertThrows(Refused.class,()->rules.check(obj("op",op,"player","Alex"),true));
            assertThrows(Refused.class,()->rules.check(obj("op",op,"player","Alex","pos",List.of(0,64,0)),false));
        }
        rules.check(obj("op","organize"),false);
    }
}
