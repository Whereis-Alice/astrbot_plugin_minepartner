package org.minepartner.forge;

import java.util.ArrayList;
import java.util.List;
import java.util.function.BiPredicate;
import java.util.function.ToIntFunction;

/** Non-mutating plan. Preserve the selected slot, then the hotbar, then the other stacks. */
final class Packing {
    record Move(int from, int to, int amount) {}

    static <T> List<Move> merge(List<T> stacks, int selected, ToIntFunction<T> count,
                                ToIntFunction<T> limit, BiPredicate<T,T> equal) {
        int n = stacks.size();
        int[] left = stacks.stream().mapToInt(count).toArray();
        int[] order = new int[n];
        for (int i = 0; i < n; i++) order[i] = i == 0 ? selected : i <= selected ? i - 1 : i;
        var moves = new ArrayList<Move>();
        for (int i = 0; i < n; i++) {
            int dest = order[i];
            if (left[dest] <= 0) continue;
            int room = limit.applyAsInt(stacks.get(dest)) - left[dest];
            for (int j = n - 1; j > i && room > 0; j--) {
                int source = order[j];
                if (left[source] <= 0 || !equal.test(stacks.get(source), stacks.get(dest))) continue;
                int amount = Math.min(room, left[source]);
                moves.add(new Move(source, dest, amount));
                left[source] -= amount;
                room -= amount;
            }
        }
        return moves;
    }

    // Try filling compatible stacks before reserving a free slot, for *all* returns including buckets.
    static <T> boolean fits(List<T> stacks, List<T> returns, ToIntFunction<T> count,
                             ToIntFunction<T> limit, BiPredicate<T,T> equal) {
        var slots = new ArrayList<>(stacks);
        int[] sizes = stacks.stream().mapToInt(count).toArray();
        for (T item : returns) {
            int need = count.applyAsInt(item);
            for (int pass = 0; pass < 2 && need > 0; pass++) {
                for (int i = 0; i < sizes.length && need > 0; i++) {
                    if (pass == 0 && (sizes[i] == 0 || !equal.test(item, slots.get(i)))) continue;
                    if (pass == 1 && sizes[i] > 0) continue;
                    if (sizes[i] == 0) slots.set(i, item);
                    int take = Math.min(need, Math.max(0, limit.applyAsInt(slots.get(i)) - sizes[i]));
                    sizes[i] += take;
                    need -= take;
                }
            }
            if (need > 0) return false;
        }
        return true;
    }

    private Packing() {}
}
