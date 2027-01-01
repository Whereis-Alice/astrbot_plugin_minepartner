package org.minepartner.forge;

/** Local shapes that can survive an upgrade without placement history. Offsets are relative to the edit. */
final class SiteCheck {
    static final int AIR = 0, SOLID = 1, ROCK = 2, PARTIAL = -1;

    @FunctionalInterface interface View { int at(int x, int y, int z); }
    private final View view;
    SiteCheck(View view) { this.view = view; }

    // Test a narrow horizontal strip using the whole doorway's centre. The actor often
    // looks down at the last block it walked to. A view cone at the bottom half misses
    // even a closed door one step away and becomes too wide at the far end.
    static boolean ahead(double fx, double fz, double dx, double dy, double dz, int range) {
        double forward = fx * dx + fz * dz;
        return forward > 0 && forward <= range && Math.abs(fx * dz - fz * dx) <= 0.72
                && Math.abs(dy) <= 1.8;
    }

    private boolean solid(int x, int y, int z) { return view.at(x, y, z) > 0; }
    private boolean air(int x, int y, int z) { return view.at(x, y, z) == AIR; }

    // A narrow mixed-material sill can be shorter than a full wall. Check both jambs
    // and a lintel across the opening, independent of the block type of each jamb.
    boolean sill() {
        if (!air(0, 1, 0) || !solid(0, 2, 0)) return false;
        return frame(1, 0) || frame(0, 1);
    }

    private boolean frame(int x, int z) {
        return air(z, 0, x) && air(-z, 0, -x) && air(z, 1, x) && air(-z, 1, -x)
                && post(x, 0, z) && post(-x, 0, -z);
    }

    private boolean post(int x, int y, int z) { return solid(x, y, z) && solid(x, y + 1, z); }

    // A continuous rock floor with a foundation. Flat dirt, grassy meadows,
    // uneven outcrops, vertical mine faces and isolated stones remain usable.
    boolean paved(int y) {
        if (view.at(0, y, 0) != ROCK || !air(0, y + 1, 0) || !solid(0, y - 1, 0)) return false;
        int mask = 0;
        for (int x = -2, bit = 1; x <= 2; x++) {
            for (int z = -2; z <= 2; z++, bit <<= 1) {
                if (view.at(x, y, z) == ROCK && air(x, y + 1, z)) mask |= bit;
            }
        }
        // Any solid 3x3 within the 5x5 must contain the candidate, even at a corner.
        int square = 7 | (7 << 5) | (7 << 10);
        for (int x = 0; x < 3; x++) for (int z = 0; z < 3; z++) {
            int patch = square << (5 * x + z);
            if ((mask & patch) == patch) return true;
        }
        return false;
    }

    // Check a two-block-high passage between opposed walls under a continuous roof.
    // The centre can be an obstruction or the air above a gap.
    boolean passage(int feet) {
        for (int height = 2; height <= 4; height++) {
            int roof = feet + height;
            if (air(0, roof, 0)) continue;
            if (!solid(0, roof, 0)) return false;
            return axis(1, 0, feet, roof) || axis(0, 1, feet, roof);
        }
        return false;
    }

    private boolean axis(int x, int z, int feet, int roof) {
        if (!solid(z, roof, x) || !solid(-z, roof, -x)) return false;
        if (!air(z, feet, x) || !air(-z, feet, -x)
                || !air(z, feet + 1, x) || !air(-z, feet + 1, -x)) return false;
        return wall(x, z, feet, roof) && wall(-x, -z, feet, roof);
    }

    private boolean wall(int x, int z, int feet, int roof) {
        for (int i = 1; i <= 4; i++) {
            int dx = x * i, dz = z * i;
            if (post(dx, feet, dz)) return true;
            if (!solid(dx, roof, dz) || !air(dx, feet, dz) || !air(dx, feet + 1, dz)) return false;
        }
        return false;
    }
}
