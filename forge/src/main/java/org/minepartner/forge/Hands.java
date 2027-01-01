package org.minepartner.forge;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.network.protocol.game.ServerboundPlayerActionPacket.Action;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.Vec3;
import java.util.function.Consumer;

import static org.minepartner.forge.Catalog.*;
import static org.minepartner.forge.Json.*;

/** Perform player interactions through the Forge-patched game mode, never by editing chunks or generating drops. */
final class Hands {
    enum Purpose { GATHER, PATH, ORDER, DAISY }
    enum Site { PLAYER, WILD, PLAN, PLAYER_PLAN, PATH, DOORWAY, OWN_DOORWAY, DAISY }
    private final Survey survey;
    final ServerPlayer p;
    final Terrain world;
    final Equipment gear;
    final Rules rules;
    final Consumer<String> notice;
    private BlockPos mining;
    private BlockState initial;
    private Direction side;
    private int started;
    private Purpose purpose;
    private String tool;
    private int edits;
    private BlockPos authorized;
    private final java.util.Map<BlockPos, BlockState> supports = new java.util.HashMap<>();
    private final java.util.Map<BlockPos, BlockState> construction = new java.util.HashMap<>();

    private boolean ownCell(BlockPos pos) {
        return world.history.owns(pos, p.getUUID()) && construction.get(pos) == world.state(pos);
    }

    boolean ownSupport(BlockPos pos) {
        return world.history.owns(pos, p.getUUID()) && supports.get(pos) == world.state(pos);
    }

    boolean allowsBreak(BlockPos p) { return authorized != null && authorized.equals(p); }
    boolean busy() { return mining != null; }

    Hands(Survey survey, Equipment gear, Consumer<String> notice) {
        this.survey = survey;
        this.p = survey.player;
        this.world = survey.world;
        this.rules = survey.rules;
        this.gear = gear;
        this.notice = notice;
    }

    void reset() {
        abort();
        edits = 0;
        world.history.release(p.getUUID());
        supports.clear();
        construction.clear();
        if (p.isUsingItem()) p.stopUsingItem();
        if (p.containerMenu != p.inventoryMenu) p.closeContainer();
    }

    void abort() {
        if (mining != null) {
            var pos = mining;
            mining = null;
            if (p.level() == world.level && world.loaded(pos)) action(Action.ABORT_DESTROY_BLOCK, pos, side);
        }
    }

    void look(Vec3 point) {
        Vec3 d = point.subtract(p.getEyePosition());
        float yaw = (float) Math.toDegrees(Math.atan2(-d.x, d.z));
        float pitch = (float) -Math.toDegrees(Math.atan2(d.y, Math.max(0.0001, d.horizontalDistance())));
        p.setYRot(yaw);
        p.setYHeadRot(yaw);
        p.setXRot(pitch);
    }

    private void action(Action action, BlockPos at, Direction face) {
        require(authorized == null, "已阻止额外连锁采掘");
        boolean shift = p.isShiftKeyDown();
        if (action == Action.START_DESTROY_BLOCK || action == Action.STOP_DESTROY_BLOCK) {
            require(!Equipment.areaTool(p.getMainHandItem()), "已阻止额外连锁采掘");
            p.setShiftKeyDown(Mining.singleTreeCut(id(p.getMainHandItem())));
            authorized = at.immutable();
        }
        try {
            p.gameMode.handleBlockBreakAction(at, action, face, world.level.getMaxBuildHeight(), 0);
        } finally {
            authorized = null;
            p.setShiftKeyDown(shift);
        }
    }

    private void check(BlockPos pos, Purpose why, String expected) {
        require(world.within(pos) && p.canReach(pos, 0) && world.allowed(pos), "目标超出交互距离或领地拒绝操作");
        BlockState s = world.state(pos);
        require(!s.isAir() && (expected.isEmpty() || matches(s, expected)), "目标方块已变化");
        require(why == Purpose.PATH ? rules.pathDig : rules.dig, "已关闭采掘");
        if (why == Purpose.GATHER || why == Purpose.PATH)
            require(world.harvest(pos, why == Purpose.PATH), "建筑保护已阻止采掘");
        if (why == Purpose.DAISY)
            require(!Rules.daisyInput(expected).isEmpty() && world.history.owns(pos, p.getUUID()), "转化位置已变化");
        require(world.safeToBreak(pos), "目标上方有玩家或生物，暂不采掘");
        require(s.getDestroySpeed(world.level, pos) >= 0, "无法破坏该方块");
        require(edits < rules.blocks, "已达到本次方块预算");
    }

    boolean mine(BlockPos pos, Purpose why, String expected) {
        return mine(pos, why, expected, "");
    }

    boolean mine(BlockPos pos, Purpose why, String expected, String desired) {
        if (mining != null && (!mining.equals(pos) || purpose != why)) abort();
        check(pos, why, expected);
        BlockHitResult hit = world.sight(pos);
        require(hit != null, "目标被遮挡");
        look(hit.getLocation());
        if (mining == null) {
            initial = world.state(pos);
            gear.tool(initial, desired);
            tool = id(p.getMainHandItem());
            purpose = why;
            started = p.tickCount;
            side = hit.getDirection();
            mining = pos.immutable();
            String used = p.getMainHandItem().getDestroySpeed(initial) > 1 || initial.requiresCorrectToolForDrops()
                    ? tool : "徒手";
            notice.accept("采掘工具 " + id(initial) + " · " + used);
            p.swing(InteractionHand.MAIN_HAND);
            action(Action.START_DESTROY_BLOCK, pos, side);
            if (world.state(pos).isAir()) return mined();
            require(world.state(pos) == initial, "目标方块已变化");
        }
        require(world.state(pos) == initial && id(p.getMainHandItem()).equals(tool), "采掘目标或工具已变化");
        int elapsed = p.tickCount - started + 1;
        float progress = initial.getDestroyProgress(p, world.level, pos);
        require(progress > 0 && elapsed < 1200, "无法采掘或进度超时");
        if (elapsed % 5 == 0) p.swing(InteractionHand.MAIN_HAND);
        if (progress * elapsed < 1.0f) return false;
        action(Action.STOP_DESTROY_BLOCK, pos, side);
        require(world.state(pos).isAir() || world.state(pos).is(world.state(pos).getFluidState().createLegacyBlock().getBlock()),
                "未确认采掘结果，请检查领地权限");
        return mined();
    }

    private boolean mined() {
        if (purpose == Purpose.PATH) notice.accept("寻路破障 · " + id(initial));
        world.history.record(mining, false);
        mining = null;
        edits++;
        return true;
    }

    void place(BlockPos pos, String name, Site site) {
        boolean path = site == Site.PATH;
        require(path ? rules.pathBuild : rules.build, "已关闭建造");
        require(edits < rules.blocks, "已达到本次方块预算");
        require(world.allowed(pos) && world.state(pos).isAir(), "工地被方块占用，不会强拆");
        boolean protectedSite = switch (site) {
            case WILD -> world.protectedSite(pos);
            case PLAN -> world.protectedSite(pos, false, this::ownCell);
            case PATH -> world.protectedSite(pos, true, this::ownSupport);
            case DOORWAY, OWN_DOORWAY -> survey.frameAxis(pos, site == Site.OWN_DOORWAY) == null;
            case PLAYER, PLAYER_PLAN, DAISY -> false; // Explicit player site or separately checked flower ring.
        };
        require(!protectedSite, "建筑保护已阻止施工");
        BlockHitResult support = world.support(pos, path);
        require(support != null && p.canReach(support.getBlockPos(), 0) && world.allowed(support.getBlockPos()),
                "缺少可达支撑面");
        ItemStack stack = gear.hold(name);
        require(stack.getItem() instanceof BlockItem, "物品不能直接放置");
        var block = ((BlockItem)stack.getItem()).getBlock();
        look(support.getLocation());
        if (block instanceof net.minecraft.world.level.block.DoorBlock) {
            require(world.allowed(pos.above()) && world.state(pos.above()).isAir(), "门上方已被占用或受保护");
            Direction axis = survey.frameAxis(pos, site == Site.OWN_DOORWAY);
            if (axis != null) {
                Direction facing = axis.getClockWise();
                if (facing.getAxis().choose(p.getX() - pos.getX() - 0.5, 0, p.getZ() - pos.getZ() - 0.5)
                        * facing.getAxisDirection().getStep() > 0) facing = facing.getOpposite();
                p.setYRot(facing.toYRot());
                p.setYHeadRot(p.getYRot());
            }
        }
        boolean shift = p.isShiftKeyDown();
        try {
            p.setShiftKeyDown(true);
            InteractionResult result = p.gameMode.useItemOn(p, world.level, stack, InteractionHand.MAIN_HAND, support);
            require(result.consumesAction() && world.state(pos).is(block), "放置未成功，请检查支撑和领地权限");
        } finally { p.setShiftKeyDown(shift); }
        p.swing(InteractionHand.MAIN_HAND);
        world.history.record(pos, true);
        edits++;
        if (site == Site.PLAN || site == Site.PLAYER_PLAN) {
            construction.put(pos.immutable(), world.state(pos));
            world.history.stage(pos, p.getUUID());
            world.history.markFrame(pos, p.getUUID());
        }
        if (path) {
            supports.put(pos.immutable(), world.state(pos));
            world.history.stage(pos, p.getUUID());
            notice.accept("寻路垫脚 · " + name);
        }
    }

    void activate(BlockPos at, boolean emptyHand) {
        require(world.allowed(at) && world.within(at) && p.canReach(at, 0), "目标超出交互距离或领地拒绝操作");
        BlockHitResult hit = world.sight(at);
        require(hit != null, "目标被遮挡");
        look(hit.getLocation());
        InteractionHand hand = InteractionHand.MAIN_HAND;
        if (emptyHand && !p.getMainHandItem().isEmpty()) {
            if (gear.inv.getFreeSlot() < 0 && gear.mergeable()) gear.compact();
            int slot = gear.inv.getFreeSlot();
            if (slot < 0 && p.getOffhandItem().isEmpty()) hand = InteractionHand.OFF_HAND;
            else {
                    if (slot < 0) slot = gear.first(s -> !id(s).contains(":") &&
                            (s.getItem() instanceof net.minecraft.world.item.SwordItem
                                    || s.getItem() instanceof net.minecraft.world.item.PickaxeItem
                                    || (s.getItem().getClass() == net.minecraft.world.item.Item.class && !s.isEdible())));
                require(slot >= 0, "请留一个空背包格");
                gear.select(slot);
            }
        }
        var res = p.gameMode.useItemOn(p, world.level, p.getItemInHand(hand), hand, hit);
        require(res.consumesAction(), "目标未接受交互");
        p.swing(hand);
    }
}
