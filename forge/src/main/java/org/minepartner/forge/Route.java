package org.minepartner.forge;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.PriorityQueue;
import java.util.function.Function;
import java.util.function.Predicate;

/** Bounded incremental A*. A route contains only proposed edits, never permission to perform them. */
final class Route {
    record Point(int x, int y, int z) {
        Point add(int dx, int dy, int dz) { return new Point(x + dx, y + dy, z + dz); }
        double distance(Point p) {
            double a = x - p.x, b = y - p.y, c = z - p.z;
            return Math.sqrt(a * a + b * b + c * c);
        }
    }
    enum Edit { WALK, OPEN, MINE, SUPPORT }
    record Edge(Point to, Edit edit, Point target) {
        int cost() {
            return switch (edit) {
                case WALK -> 10;
                case OPEN -> 16;
                case MINE -> 125;
                case SUPPORT -> 150;
            };
        }
    }
    record Node(Point p, Node parent, Edge via, int cost, double estimate) {}
    private final PriorityQueue<Node> pending = new PriorityQueue<>(Comparator.comparingDouble(Node::estimate));
    private final Map<Point, Integer> seen = new HashMap<>();
    private final Point goal;
    private final Predicate<Point> reached;
    private Node best;
    private int expanded;
    private boolean complete;
    private boolean found;
    private final Function<Point, List<Edge>> neighbors;

    Route(Point from, Point goal, double tolerance, Function<Point, List<Edge>> neighbors) {
        this(from, goal, p -> goal.distance(p) <= tolerance, neighbors);
    }

    // No single goal for "outside". Use Dijkstra, so the first valid landing is the
    // cheapest reachable one, and an unreachable opening cannot win by proximity.
    Route(Point from, Point goal, Predicate<Point> reached, Function<Point, List<Edge>> neighbors) {
        this.goal = goal;
        this.reached = reached;
        this.neighbors = neighbors;
        best = new Node(from, null, null, 0, heuristic(from));
        pending.add(best);
        seen.put(from, 0);
    }

    private double heuristic(Point p) {
        if (goal == null) return 0;
        int dx = Math.abs(p.x - goal.x), dz = Math.abs(p.z - goal.z);
        return 10.0 * Math.max(dx, dz) + 4.0 * Math.min(dx, dz);
    }

    boolean found() { return found; }

    boolean advance(int limit, long deadline) {
        for (int i = 0; !complete && i < limit && (i == 0 || System.nanoTime() < deadline); i++) {
            Node current = pending.poll();
            if (current == null || ++expanded > 1800) { complete = true; break; }
            if (current.cost > seen.get(current.p)) continue;
            if (goal != null && goal.distance(current.p) < goal.distance(best.p)) best = current;
            if (reached.test(current.p)) { best = current; found = complete = true; break; }
            for (Edge e : neighbors.apply(current.p)) {
                int cost = current.cost + e.cost() + (e.to.y != current.p.y ? 3 : 0);
                if (e.to.x != current.p.x && e.to.z != current.p.z) cost += 4;
                if (cost >= seen.getOrDefault(e.to, Integer.MAX_VALUE)) continue;
                seen.put(e.to, cost);
                pending.add(new Node(e.to, current, e, cost, cost + heuristic(e.to)));
            }
        }
        return complete;
    }

    List<Edge> steps() {
        List<Edge> path = new ArrayList<>();
        for (Node n = best; n.parent != null; n = n.parent) path.add(n.via);
        Collections.reverse(path);
        return path;
    }
}
