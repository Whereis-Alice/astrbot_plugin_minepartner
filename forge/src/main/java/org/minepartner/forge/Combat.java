package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.monster.Creeper;
import net.minecraft.world.phys.Vec3;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

final class Combat {
    private final ServerPlayer p;
    private final Fieldwork work;
    private BlockPos escape;

    Combat(Fieldwork work) { this.work = work; p = work.player; }

    LivingEntity threat(int range, ServerPlayer friend, String name, boolean engage) {
        for (LivingEntity e : work.survey.nearby(range)) {
            if ((name.isEmpty() || name.equals(id(e))) && Survey.hostile(e, p, friend, engage)) return e;
        }
        return null;
    }

    boolean defend(LivingEntity e) {
        if (e instanceof Creeper || p.getHealth() <= work.rules.retreatHp) {
            retreat(e);
            return false;
        }
        require(e.isAlive() && e.level() == p.level() && p.distanceToSqr(e) < 20 * 20, "目标敌怪已离开");
        if (!p.canReach(e, 0) || !p.hasLineOfSight(e)) {
            work.nav.go(e.blockPosition(), 1, false);
            return false;
        }
        work.hands.look(e.getEyePosition());
        work.gear.weapon(e);
        // Avoid sweep damage to nearby players, pets and neutral mobs.
        if (p.getAttackStrengthScale(0.5f) < 0.98f) return false;
        if (p.getMainHandItem().canPerformAction(net.minecraftforge.common.ToolActions.SWORD_SWEEP)) {
            boolean bystander = !work.world.level.getEntitiesOfClass(LivingEntity.class,
                    p.getMainHandItem().getSweepHitBox(p, e),
                    x -> x != p && x != e && !Survey.hostile(x, p, null, false)).isEmpty();
            if (bystander && p.onGround()) { p.setJumping(true); return false; }
        }
        work.hands.notice.accept("近战 " + id(e) + " · " + (p.getMainHandItem().isEmpty() ? "空手" : id(p.getMainHandItem())));
        p.attack(e);
        p.swing(InteractionHand.MAIN_HAND);
        return true;
    }

    boolean retreat(LivingEntity danger) {
        if (escape == null || !work.world.stand(escape) || (danger != null &&
                escape.distSqr(danger.blockPosition()) + 1 < p.distanceToSqr(danger))) {
            var from = p.blockPosition();
            List<BlockPos> candidates = new ArrayList<>();
            for (int r : new int[]{7, 4, 2}) for (int i = 0; i < 12; i++) {
                double a = i * Math.PI / 6;
                for (int y : new int[]{0, -1, 1}) {
                    BlockPos v = from.offset((int)Math.round(Math.cos(a)*r), y, (int)Math.round(Math.sin(a)*r));
                    if (work.world.stand(v) && work.world.sight(v.below()) != null) { candidates.add(v); break; }
                }
            }
            var enemies = work.survey.nearby(16).stream().filter(e -> Survey.hostile(e, p, null, false)).toList();
            Vec3 away = danger == null ? p.getLookAngle().scale(-1) : p.position().subtract(danger.position()).normalize();
            escape = candidates.stream().max(Comparator.comparingDouble(v -> {
                Vec3 dst = Vec3.atBottomCenterOf(v);
                double score = dst.subtract(p.position()).dot(away);
                for (var enemy : enemies) score -= 3 * Math.max(0, 6 - dst.distanceTo(enemy.position()));
                return score;
            })).orElseThrow(() -> fail("没有找到安全可达路线"));
        }
        if (work.nav.go(escape, 1.0, false)) { escape = null; return true; }
        return false;
    }

}
