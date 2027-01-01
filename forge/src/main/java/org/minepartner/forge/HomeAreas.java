package org.minepartner.forge;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;

/** Optional edit hints in one world dimension. No claims on human players or other mods. */
final class HomeAreas {
    static final int DEFAULT = 12;
    static final int MAX = 128;

    record Area(UUID owner, int x, int y, int z, int radius) {
        boolean covers(int px, int py, int pz) {
            return Math.abs((long) x - px) <= radius && Math.abs((long) y - py) <= radius
                    && Math.abs((long) z - pz) <= radius;
        }
        long distance(int px, int py, int pz) {
            long dx = (long) x - px, dy = (long) y - py, dz = (long) z - pz;
            return dx * dx + dy * dy + dz * dz;
        }
    }

    private final List<Area> areas = new ArrayList<>();

    List<Area> snapshot() { return List.copyOf(areas); }

    boolean contains(int x, int y, int z) {
        for (var area : areas) if (area.covers(x,y,z)) return true;
        return false;
    }

    record Plot(int dx, int dz, long distance) {}
    private static final int[][] DIRECTIONS = {{0,-1}, {1,0}, {0,1}, {-1,0}, {1,-1}, {1,1}, {-1,1}, {-1,-1}};

    // Project the whole plot, including its empty cells, along eight rays. Skip directly
    // to the first clear edge, checking again for overlapping homes. No chunk reads here.
    List<Plot> plots(int x, int y, int z, int width, int height, int depth, int range) {
        List<Plot> choices = new ArrayList<>(16);
        for (int[] ray : DIRECTIONS) {
            int step = 4 + Math.max(width, depth) / 2;
            int found = 0;
            while (step <= range && found < 2) {
                int dx = ray[0] * step - width / 2, dz = ray[1] * step - depth / 2;
                int furthestX = Math.max(Math.abs(dx), Math.abs(dx + width - 1));
                int furthestZ = Math.max(Math.abs(dz), Math.abs(dz + depth - 1));
                if ((double) furthestX * furthestX + (double) furthestZ * furthestZ
                        + (double) (height - 1) * (height - 1) > (double) range * range) break;
                int skip = 0;
                for (var a : areas) {
                    if (y > a.y + a.radius || y + height - 1 < a.y - a.radius) continue;
                    int sx = skipAxis(x + dx, width, ray[0], a.x, a.radius);
                    int sz = skipAxis(z + dz, depth, ray[1], a.z, a.radius);
                    skip = Math.max(skip, Math.min(sx, sz));
                }
                if (skip != 0) { step += skip; continue; }
                // Doubled centre coordinates keep even-sized plots symmetric.
                long cx = 2L * dx + width - 1, cz = 2L * dz + depth - 1;
                choices.add(new Plot(dx, dz, cx * cx + cz * cz));
                found++;
                step += 3; // Another site if a wall or fixture borders the first one.
            }
        }
        choices.sort(Comparator.comparingLong(Plot::distance));
        return choices;
    }

    private static int skipAxis(int start, int length, int direction, int center, int radius) {
        int end = start + length - 1;
        if (start > center + radius || end < center - radius) return 0;
        if (direction == 0) return Integer.MAX_VALUE;
        return direction > 0 ? center + radius - start + 1 : end - (center - radius) + 1;
    }

    void put(UUID owner, int x, int y, int z, int radius) {
        if (owner == null || radius < 1 || radius > MAX) throw new IllegalArgumentException("invalid home");
        areas.removeIf(a -> a.owner.equals(owner) && a.x == x && a.y == y && a.z == z);
        areas.add(new Area(owner, x, y, z, radius));
    }

    Area nearest(UUID owner, int x, int y, int z) {
        return areas.stream().filter(a -> a.owner.equals(owner) && a.covers(x,y,z))
                .min(Comparator.comparingLong(a -> a.distance(x,y,z))).orElse(null);
    }

    boolean remove(UUID owner, int x, int y, int z) {
        var home = nearest(owner,x,y,z);
        return home != null && areas.remove(home);
    }
}
