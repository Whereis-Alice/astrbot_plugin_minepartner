package org.minepartner.forge;

import java.util.Arrays;
import java.util.Comparator;
import java.util.stream.IntStream;

/** Match a recipe to real slots. A flexible tag must not take the last stack needed by a narrower slot. */
final class Allocation {
    static int[] assign(int[][] alternatives, int[] counts) {
        int[] assigned = new int[alternatives.length];
        Arrays.fill(assigned, -1);
        int[] order = IntStream.range(0, alternatives.length).boxed()
                .sorted(Comparator.comparingInt(i -> alternatives[i].length)).mapToInt(i -> i).toArray();
        for (int i : order) move(i, alternatives, counts, assigned, new boolean[counts.length]);
        return assigned;
    }

    private static boolean move(int i, int[][] options, int[] counts, int[] chosen, boolean[] seen) {
        for (int slot : options[i]) {
            if (seen[slot] || counts[slot] <= 0) continue;
            seen[slot] = true;
            int used = 0;
            for (int value : chosen) if (value == slot) used++;
            if (used >= counts[slot]) {
                boolean freed = false;
                for (int j = 0; j < chosen.length; j++) {
                    if (chosen[j] == slot && move(j, options, counts, chosen, seen)) { freed = true; break; }
                }
                if (!freed) continue;
            }
            chosen[i] = slot;
            return true;
        }
        return false;
    }

    private Allocation() {}
}
