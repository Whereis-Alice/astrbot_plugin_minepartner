package org.minepartner.forge;

import java.util.concurrent.TimeUnit;

/** A grace period never extends on failed dials. Only a validated connect reclaims the actor. */
final class Grace {
    static final long LIMIT = TimeUnit.SECONDS.toNanos(90);
    private boolean waiting;
    private long since;
    boolean waiting() { return waiting; }
    boolean begin(long now) {
        if (waiting) return false;
        since = now;
        waiting = true;
        return true;
    }
    boolean expired(long now) { return waiting && now - since >= LIMIT; }
    void reset() { waiting = false; }
}
