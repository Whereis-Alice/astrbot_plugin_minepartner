package org.minepartner.forge;

import java.util.ArrayDeque;
import java.util.List;

/** Plan a single input against the actual recipe and Forge burn times, before touching the slots. */
record FuelPlan(ArrayDeque<Integer> slots, int missingTicks) {
    record Stack(int slot, int count, int ticks) {}

    static FuelPlan forInput(int cookingTicks, int litTicks, int source, List<Stack> stock) {
        if (cookingTicks <= 0) throw new IllegalArgumentException("Invalid furnace recipe time");
        // A previously lit furnace decrements its counter before cooking. New fuel burns immediately.
        int left = cookingTicks - (litTicks > 0 ? litTicks - 1 : 0);
        ArrayDeque<Integer> slots = new ArrayDeque<>();
        for (Stack stack : stock) {
            if (left <= 0) break;
            if (stack.ticks <= 0) continue;
            int count = stack.count - (stack.slot == source ? 1 : 0);
            for (int n = 0; n < count && left > 0; n++) {
                slots.addLast(stack.slot);
                left -= stack.ticks;
            }
        }
        return new FuelPlan(slots, Math.max(0, left));
    }
}
