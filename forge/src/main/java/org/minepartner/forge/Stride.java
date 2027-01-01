package org.minepartner.forge;

import java.util.Iterator;
import java.util.function.Predicate;

import static org.minepartner.forge.Route.*;

/** Decide the input for this tick. Acceleration, hunger, collisions and speed stay in vanilla travel(). */
final class Stride {
    static boolean ready(int food, boolean ground, boolean collision, boolean impaired, float forward) {
        return food > 6 && ground && !collision && !impaired && forward >= .8F;
    }

    // Require two straight untouched cells ahead. Validate them against the current world, not just the plan.
    static boolean runway(Point here, Iterator<Edge> route, double dx, double dz, Predicate<Point> safe) {
        if (!route.hasNext()) return false;
        Edge first = route.next();
        if (first.edit() != Edit.WALK || first.to().y() != here.y() || !route.hasNext()) return false;
        Edge second = route.next();
        if (second.edit() != Edit.WALK || second.to().y() != here.y()) return false;
        int x = second.to().x() - first.to().x(), z = second.to().z() - first.to().z();
        if (x == 0 && z == 0) return false;
        if (!here.equals(first.to()) && !here.add(x, 0, z).equals(first.to())) return false;
        if (dx*x + dz*z <= 0 || Math.abs(dx*z - dz*x) > .26) return false;
        return safe.test(here) && safe.test(first.to()) && safe.test(second.to());
    }

    static boolean straight(Point from, Edge first, Edge second) {
        if (second == null || first.edit() != Edit.WALK || second.edit() != Edit.WALK ||
                first.to().y() != second.to().y() || from.y() != first.to().y()) return false;
        Point a = first.to(), b = second.to();
        return from.equals(a) || a.add(a.x()-from.x(), 0, a.z()-from.z()).equals(b);
    }

    private Stride() {}
}
