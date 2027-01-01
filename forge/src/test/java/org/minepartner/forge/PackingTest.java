package org.minepartner.forge;

import org.junit.jupiter.api.Test;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class PackingTest {
    record Pile(int kind, int tag, int amount, int limit) {
        Pile with(int n) { return new Pile(kind,tag,n,limit); }
        boolean same(Pile other) { return kind==other.kind && tag==other.tag; }
    }

    boolean fits(List<Pile> inventory, Pile... returns) {
        return Packing.fits(inventory,List.of(returns),Pile::amount,Pile::limit,Pile::same);
    }

    @Test void outputCanUseAnExistingStackButBucketsAlsoNeedSpace() {
        var plank = new Pile(1,1,4,64);
        var bucket = new Pile(2,1,1,16);
        assertTrue(fits(List.of(plank.with(60)),plank));
        assertTrue(fits(List.of(plank.with(62),plank.with(62)),plank));
        assertFalse(fits(List.of(plank.with(61)),plank));
        assertFalse(fits(List.of(plank.with(60)),plank,bucket));
        assertTrue(fits(List.of(plank.with(60),plank.with(0)),plank,bucket));
        assertFalse(fits(List.of(plank.with(59),bucket.with(16)),plank,bucket));
        assertTrue(fits(List.of(plank.with(0)),bucket,bucket,bucket));
        assertFalse(fits(List.of(plank.with(0)),bucket,plank));
    }

    @Test void fullPackWithManySmallPilesKeepsSelectedItemAndTags() {
        var rng = new Random(143);
        for (int trial=0; trial<1000; trial++) {
            var stock = new ArrayList<Pile>();
            int selected = rng.nextInt(9);
            int[] totals = new int[12];
            for (int i=0; i<36; i++) {
                int kind=rng.nextInt(6), tag=rng.nextInt(2), limit=kind==0?1:kind==1?16:64;
                int n = 1+rng.nextInt(limit);
                stock.add(new Pile(kind,tag,n,limit));
                totals[kind*2+tag]+=n;
            }
            var before = stock.get(selected);
            for (var move : Packing.merge(stock,selected,Pile::amount,Pile::limit,Pile::same)) {
                var a=stock.get(move.from());
                var b=stock.get(move.to());
                assertTrue(a.same(b));
                assertTrue(move.amount()>0 && move.amount()<=a.amount && move.amount()+b.amount<=b.limit);
                stock.set(move.from(),a.with(a.amount-move.amount()));
                stock.set(move.to(),b.with(b.amount+move.amount()));
            }
            assertTrue(stock.get(selected).amount>=before.amount);
            for (var s:stock) totals[s.kind*2+s.tag]-=s.amount;
            assertArrayEquals(new int[12],totals);
            assertTrue(Packing.merge(stock,selected,Pile::amount,Pile::limit,Pile::same).isEmpty());
        }
    }
}
