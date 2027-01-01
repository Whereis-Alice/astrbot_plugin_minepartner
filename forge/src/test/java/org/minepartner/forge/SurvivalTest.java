package org.minepartner.forge;

import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Random;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;
import static org.minepartner.forge.SiteCheck.*;
import static org.minepartner.forge.Json.*;

/** No world, server or registries. These are the same decisions used by the in-game adapter. */
class SurvivalTest {
    private final Rules rules = new Rules(obj("allow_dig", true, "allow_build", true,
            "allow_path_build", true, "allow_path_dig", true));

    @Test void modelSitesAreRecheckedEvenWhenTheSenderForgotTheFlag() {
        for (String op : List.of("build", "design", "door", "place")) {
            var step = obj("op", op, "item", "oak_door", "pos", List.of(3,64,2), "autoSite", false);
            rules.check(step, true);
            assertFalse(step.has("pos"), op);
            if (op.equals("design") || op.equals("build")) assertTrue(yes(step, "autoSite"));
            var manual = obj("op", op, "item", "oak_door", "pos", List.of(3,64,2));
            rules.check(manual, false);
            assertTrue(manual.has("pos"), op);
            manual.addProperty("autoSite", true);
            rules.check(manual, false);
            assertFalse(manual.has("pos"), op);
        }
        var ordinary = obj("op","place","item","oak_planks","pos",List.of(3,64,2));
        rules.check(ordinary, true);
        assertTrue(ordinary.has("pos") && yes(ordinary,"autoSite"));
    }

    @Test void onlyThePlayersOwnDemolitionCanBeOrdered() {
        var explicit = obj("op","dig","item","botania:mana_pool","pos",List.of(2,64,0),"ordered",true);
        assertThrows(Refused.class, () -> rules.check(explicit, true));
        rules.check(explicit, false);
        assertEquals("botania:mana_pool", str(explicit,"item"));
    }

    @Test void offhandLightsAreValidatedBeforeTheJobStarts() {
        for (String name : List.of("torch", "redstone_torch", "glowstone", "glowstone_dust")) {
            for (String hand : List.of("offhand", "stow"))
                rules.check(obj("op","equip","item",name,"hand",hand),false);
        }
        rules.check(obj("op","equip","item","iron_sword"),false);
        assertThrows(Refused.class, () -> rules.check(obj("op","equip","item","shield","hand","stow"),false));
        assertThrows(Refused.class, () -> rules.check(obj("op","place","item","torch","hand","offhand",
                "pos",List.of(0,64,0)),false));
        assertThrows(Refused.class, () -> rules.check(obj("op","equip","item","torch","hand","drop"),false));
    }

    @Test void doorAheadUsesBothHalvesAndDoesNotWidenWithDistance() {
        for (int yaw=0; yaw<360; yaw+=45) {
            double fx=-Math.sin(Math.toRadians(yaw)), fz=Math.cos(Math.toRadians(yaw));
            for (int n : new int[]{1,2,5}) {
                assertTrue(ahead(fx, fz, n*fx, -0.62, n*fz, 6));
                assertFalse(ahead(fx, fz, n*fx + fz, -0.62, n*fz - fx, 6));
                assertFalse(ahead(fx, fz, -n*fx, -0.62, -n*fz, 6));
                assertFalse(ahead(fx, fz, n*fx, 2.38, n*fz, 6));
            }
        }
        assertFalse(ahead(0,1,0,-0.62,4,3));
        assertTrue(ahead(0,1,0.5,-0.62,2,6));
        assertTrue(ahead(0,1,-0.5,-0.62,2,6));
    }

    @Test void shortMixedWindowIsProtectedInBothDirections() {
        for (int axis : new int[]{0,1}) {
            var view = new SiteCheck((x,y,z) -> {
                int side = axis == 0 ? x : z;
                int depth = axis == 0 ? z : x;
                if (depth != 0 || Math.abs(side) > 1 || (y == 1 && side == 0)) return AIR;
                return side == 0 ? ROCK : SOLID;
            });
            assertTrue(view.sill());
        }
        assertFalse(new SiteCheck((x,y,z) -> y == 0 && x == 0 && z == 0 ? ROCK : AIR).sill());
    }

    @Test void oldFloorIncludingCornersHasNoUnprotectedStrip() {
        for (int cx=-1; cx<=1; cx++) for (int cz=-1; cz<=1; cz++) {
            int ox=cx, oz=cz;
            var floor=new SiteCheck((x,y,z) -> y>0 ? AIR :
                    (Math.abs(x+ox)<=1 && Math.abs(z+oz)<=1 ? ROCK:SOLID));
            assertTrue(floor.paved(0));
        }
        assertTrue(new SiteCheck((x,y,z) -> y<0 ? ROCK : AIR).paved(-1));
        assertFalse(new SiteCheck((x,y,z) -> y<=0 ? SOLID : AIR).paved(0));
        assertFalse(new SiteCheck((x,y,z) -> y<=0 && z==0 ? ROCK : AIR).paved(0));
        assertFalse(new SiteCheck((x,y,z) -> y==0 ? ROCK : AIR).paved(0));
    }

    @Test void protectIndoorGapButKeepOutdoorBridgeAndMineFace() {
        for (int height : new int[]{2,3,4}) for (int axis : new int[]{0,1}) {
            var hall=new SiteCheck((x,y,z) -> y==height+1 || Math.abs(axis==0 ? x:z)==2 ? ROCK : AIR);
            assertTrue(hall.passage(1));
        }
        var wild=new SiteCheck((x,y,z) -> y<=0 && z!=0 ? ROCK : AIR);
        assertFalse(wild.passage(1));
        var hill=new SiteCheck((x,y,z) -> z>=0 ? ROCK : AIR);
        assertFalse(hill.passage(0));
        assertFalse(hill.passage(1));
        assertFalse(hill.sill());
        assertFalse(hill.paved(0));
    }

    @Test void twoSticksFeedOneOreAndAThirdIsLeftAlone() {
        for(int count:new int[]{2,3,64}) {
            var plan=FuelPlan.forInput(200,0,0,List.of(new FuelPlan.Stack(3,count,100)));
            assertEquals(List.of(3,3),List.copyOf(plan.slots()));
            assertEquals(0,plan.missingTicks());
        }
        var split=FuelPlan.forInput(200,0,3,List.of(new FuelPlan.Stack(1,1,100),new FuelPlan.Stack(2,1,100)));
        assertEquals(List.of(1,2),List.copyOf(split.slots()));
    }

    @Test void homesAreLocalReversibleAndNeverRemoveAnotherPlayersArea() {
        HomeAreas homes = new HomeAreas();
        UUID owner = new UUID(1,1), other = new UUID(2,2);
        homes.put(owner, -20, 44, -70, 12);
        assertTrue(homes.contains(-8,56,-58));
        assertFalse(homes.contains(-7,44,-70));
        assertFalse(homes.contains(-20,57,-70));
        assertFalse(homes.remove(other,-20,44,-70));
        homes.put(owner,-20,44,-70,16);
        assertEquals(1,homes.snapshot().size());
        assertTrue(homes.contains(-20,57,-70));
        homes.put(owner,-22,44,-70,5);
        homes.put(other,-22,44,-70,3);
        assertTrue(homes.remove(owner,-22,44,-70));
        assertTrue(homes.remove(owner,-22,44,-70));
        assertFalse(homes.remove(owner,-22,44,-70));
        assertTrue(homes.contains(-22,44,-70));
        assertNull(homes.nearest(owner,-22,44,-70));
        assertTrue(homes.remove(other,-22,44,-70));
        assertFalse(homes.contains(-22,44,-70));
        assertThrows(IllegalArgumentException.class,()->homes.put(owner,1,2,3,129));
    }

    @Test void automaticPlotClearsTheWholeHomeBeforeSamplingTerrain() {
        HomeAreas homes = new HomeAreas();
        var owner = new UUID(0,1);
        var normal = homes.plots(-30,64,-6,5,4,5,160);
        assertEquals(16, normal.size());
        assertEquals(-2, normal.get(0).dx());
        assertEquals(-8, normal.get(0).dz());
        homes.put(owner,-30,64,-6,16);
        var choices = homes.plots(-30,64,-6,5,4,5,160);
        assertEquals(16, choices.size());
        assertEquals(-21, choices.get(0).dz());
        assertTrue(choices.stream().anyMatch(p -> p.dx()==17 && p.dz()==17));
        assertTrue(homes.plots(-30,64,-6,5,4,5,21).isEmpty());
        assertEquals(4, homes.plots(-30,64,-6,5,4,5,22).size());
        assertEquals(17, homes.plots(-30,64,-6,1,1,1,18).get(1).dx());
        assertEquals(normal, homes.plots(-30,81,-6,5,4,5,160));
        assertEquals(choices, homes.plots(-30,45,-6,5,4,5,160)); // Only the roof overlaps.
        homes.put(new UUID(0,2), -12,64,-6,5);
        choices = homes.plots(-30,64,-6,5,4,5,160);
        assertTrue(choices.stream().anyMatch(p -> p.dx()==24 && p.dz()==-2));
        assertTrue(choices.stream().noneMatch(p -> p.dx()==17 && p.dz()==-2));
        assertTrue(choices.stream().anyMatch(p -> p.dx()==17 && p.dz()==17));
        for (int i=1; i<choices.size(); i++) assertTrue(choices.get(i-1).distance() <= choices.get(i).distance());
    }

    @Test void plotJumpsMatchBlockByBlockSearchForOverlappingHomes() {
        var rng = new Random(1977);
        for (int trial=0; trial<300; trial++) {
            HomeAreas homes = new HomeAreas();
            for(int n=0; n<6; n++) homes.put(new UUID(0,n), rng.nextInt(41)-20,
                    64+rng.nextInt(31)-15, rng.nextInt(41)-20, rng.nextInt(18)+1);
            int w = 1+rng.nextInt(9), h = 1+rng.nextInt(7), d = 1+rng.nextInt(9), range = 6+rng.nextInt(37);
            var choices = homes.plots(0,64,0,w,h,d,range);
            int expected = 0;
            for (int rx=-1; rx<=1; rx++) for (int rz=-1; rz<=1; rz++) {
                if (rx==0 && rz==0) continue;
                int found=0;
                outer: for (int s=4+Math.max(w,d)/2; s<=range && found<2; s++) {
                    int x = rx*s-w/2, z = rz*s-d/2;
                    for(int i=x;i<x+w;i++) for(int j=z;j<z+d;j++) for(int k=0;k<h;k++)
                        if (i*i+j*j+k*k > range*range || homes.contains(i,64+k,j)) continue outer;
                    assertTrue(choices.stream().anyMatch(p -> p.dx()==x && p.dz()==z));
                    found++;
                    expected++;
                    s+=2;
                }
            }
            assertEquals(expected,choices.size());
        }
    }

    @Test void residualHeatAndRawLogAreNotDoubleCounted() {
        var logs=List.of(new FuelPlan.Stack(5,1,300));
        assertEquals(200,FuelPlan.forInput(200,0,5,logs).missingTicks());
        assertEquals(1,FuelPlan.forInput(200,200,5,logs).missingTicks());
        var enough=FuelPlan.forInput(200,201,4,logs);
        assertTrue(enough.slots().isEmpty());
        assertEquals(0,enough.missingTicks());
        var stick=List.of(new FuelPlan.Stack(4,1,100));
        assertEquals(0,FuelPlan.forInput(200,101,5,stick).missingTicks());
        assertEquals(1,FuelPlan.forInput(200,100,5,stick).missingTicks());
        assertEquals(0,FuelPlan.forInput(200,0,5,List.of(new FuelPlan.Stack(5,2,300))).missingTicks());
    }

    @Test void fuelMatchesATickByTickFurnaceAcrossDifferentRecipes() {
        var rng = new Random(175);
        for(int trial=0;trial<2000;trial++) {
            int need = rng.nextInt(1200)+1, heat = rng.nextInt(500);
            int pieces = rng.nextInt(12), burn = rng.nextInt(350)+1;
            var stock = List.of(new FuelPlan.Stack(4,pieces,burn));
            var plan = FuelPlan.forInput(need,heat,2,stock);
            int done=0, used=0;
            while(done<need) {
                if(heat>0) heat--;
                if(heat==0 && used<pieces) { heat=burn; used++; }
                if(heat==0) break;
                done++;
            }
            assertEquals(used,plan.slots().size());
            assertEquals(need-done,plan.missingTicks());
        }
    }
}
