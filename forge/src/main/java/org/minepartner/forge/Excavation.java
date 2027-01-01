package org.minepartner.forge;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import static org.minepartner.forge.Route.Point;

/** Adjacent work face only. No ore map, buried-block ranking, or vertical shafts. */
final class Excavation {
    // Practical exploration levels in the 1.20.1 overworld. Never climb to a target
    // level if the miner is already deeper. A visible ore always takes priority.
    static final Map<String, Integer> LEVELS = Map.of(
            "raw_iron", 16, "raw_copper", 48, "raw_gold", -16, "coal", 96,
            "diamond", -54, "redstone", -54, "lapis_lazuli", 0);
    enum Tile { AIR, EARTH, SUPPORT, UNSAFE }
    record Face(Point landing, List<Point> cut) {
        boolean avoids(Set<Point> preserved) {
            for (var cell : cut) if (preserved.contains(cell)) return false;
            return true;
        }
    }

    static Face face(Point feet, int dx, int dz, int level) {
        if (Math.abs(dx) + Math.abs(dz) != 1) throw new IllegalArgumentException("not a cardinal step");
        var ahead = feet.add(dx, 0, dz);
        var head = ahead.add(0, 1, 0);
        if (feet.y() <= level) return new Face(ahead, List.of(head, ahead));
        // Three clear blocks above the lower floor give the return jump headroom.
        var low = ahead.add(0, -1, 0);
        return new Face(low, List.of(head, ahead, low));
    }

    static boolean safe(Face face, Function<Point, Tile> tile) {
        if (tile.apply(face.landing.add(0,-1,0)) != Tile.SUPPORT) return false;
        for (Point p : face.cut) {
            Tile t = tile.apply(p);
            if (t != Tile.EARTH && t != Tile.AIR) return false;
        }
        return true;
    }

    private Excavation() {}
}
