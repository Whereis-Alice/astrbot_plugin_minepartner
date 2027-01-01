'use strict'

const { identity, removed, reserved, withdrawal } = require('./products')
const { enter, exit, findBed, bedSpawn, verifyBed, separated, separation, indoors, feet } = require('./shelter')

const { inspect, findSeen, recall } = require('./perception')
const { Vec3 } = require('vec3')
const { goals: G } = require('mineflayer-pathfinder')
const { AIR, DANGER, FORBIDDEN, SENSITIVE, ITEM, checkPoint, ensure, findPlayer, uuidOf, visible, runCommand, readable } = require('./safety')
const { hostile } = require('./combat')
const { isDoor, pair, frontDoor, doorway, install, besideEntrance } = require('./doors')
const { expedition, search, viewpoints } = require('./exploration')
const { harvestTool, sameStack, upgrades } = require('./equipment')
const { obtain, supply, canFit } = require('./provision')
const { blueprint, survey } = require('./blueprints')
const { inventorySlot, selectStacks, tossSelected, watchDelivery } = require('./delivery')
const { buildingSite, canClear, digRisk, intersects, nearStructure, openGround, recordPlacement, terrainAt } = require('./terrain')
const { inventory, optionsFor, demand, supplies, craftPlan, planBench, freeBenchSite, treeLogs, plankPlan, harvestable, underCanopy, selectWood, reportWood } = require('./workshop')

const EDIBLE = ('cooked_beef cooked_porkchop golden_carrot cooked_mutton cooked_chicken cooked_salmon ' +
  'bread baked_potato cooked_cod cooked_rabbit carrot apple melon_slice sweet_berries glow_berries potato dried_kelp').split(' ')
const CROPS = { wheat: [7, 'wheat_seeds'], carrots: [7, 'carrot'], potatoes: [7, 'potato'], beetroots: [3, 'beetroot_seeds'] }
const up = new Vec3(0, 1, 0)
const sides = [up, new Vec3(1, 0, 0), new Vec3(-1, 0, 0), new Vec3(0, 0, 1), new Vec3(0, 0, -1)]
// Common drops resolve to natural sources, never to a cobblestone wall.
function harvestSources (name) {
  const source = { cobblestone: 'stone', cobbled_deepslate: 'deepslate', coal: 'coal_ore',
    raw_iron: 'iron_ore', raw_copper: 'copper_ore', raw_gold: 'gold_ore',
    diamond: 'diamond_ore', lapis_lazuli: 'lapis_ore', emerald: 'emerald_ore', redstone: 'redstone_ore' }
  const block = Object.hasOwn(source, name) ? source[name] : name
  return /^(?:coal|iron|copper|gold|diamond|lapis|emerald|redstone)_ore$/.test(block)
    ? [block, 'deepslate_' + block] : [block]
}


function focus (bot, cfg, args) {
  const e = entityOf(bot, args.player, args.uuid)
  ensure(args.uuid && Number.isFinite(e.yaw) && Number.isFinite(e.pitch), '看不清你的朝向，请靠近或给出坐标')
  // Zero pitch or yaw is valid. Mineflayer's blockAtEntityCursor skips both.
  const cos = Math.cos(e.pitch)
  const direction = new Vec3(-Math.sin(e.yaw) * cos, Math.sin(e.pitch), -Math.cos(e.yaw) * cos)
  const b = bot.world.raycast(e.position.offset(0, e.eyeHeight || 1.62, 0), direction, 6)
  ensure(b?.position && !AIR.has(b.name), '没看到你指的方块，请靠近或给出坐标')
  const pos = tuple(b.position)
  checkPoint(bot, cfg, pos)
  return { name: b.name, pos }
}

// Mineflayer predicts air locally at the end of dig(). Wait for a matching
// inbound server update as well. A sequence acknowledgement alone says nothing
// about a protection plugin accepting the edit. Stop the batch if unsure.
class DigUnconfirmed extends Error {}
class SiteChanged extends Error {}
function watchDig (bot, pos) {
  let resolve, confirmed = false
  const answer = new Promise(done => { resolve = done })
  function update (id) {
    confirmed = id === 0 || AIR.has(bot.registry.blocksByStateId?.[id]?.name)
    if (confirmed) resolve()
  }
  function single (packet) {
    const p = packet.location
    if (p && p.x === pos.x && p.y === pos.y && p.z === pos.z) update(packet.type)
  }
  function multi (packet) {
    const section = packet.chunkCoordinates
    if (!section || section.x !== (pos.x >> 4) || section.y !== (pos.y >> 4) || section.z !== (pos.z >> 4)) return
    const offset = ((pos.x & 15) << 8) | ((pos.z & 15) << 4) | (pos.y & 15)
    for (const record of packet.records) {
      const n = Number(record)
      if (Number.isSafeInteger(n) && (n & 4095) === offset) update(n >>> 12)
    }
  }
  bot._client.on('block_change', single)
  bot._client.on('multi_block_change', multi)
  return { answer, confirmed: () => confirmed, close () {
    bot._client.off('block_change', single)
    bot._client.off('multi_block_change', multi)
  } }
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
function tuple (v) { return [Math.floor(v.x), Math.floor(v.y), Math.floor(v.z)] }
function mergePair (bot) {
  const inv = bot.inventory
  const stacks = inv.items().filter(i => i.slot >= inv.inventoryStart && i.slot < inv.inventoryEnd &&
    i.count < i.stackSize && !reserved(bot, i))
  const rank = item => item.slot === inv.hotbarStart + bot.quickBarSlot ? -1
    : item.slot >= inv.hotbarStart ? item.slot - inv.hotbarStart : item.slot + 9
  const byKind = new Map()
  for (const item of stacks.sort((a, b) => rank(a) - rank(b))) {
    const key = identity(item)
    const dest = byKind.get(key)
    if (dest) return { source: item, dest, key }
    byKind.set(key, item)
  }
}

async function organize (skills) {
  const bot = skills.bot
  const inventory = bot.inventory
  const before = inventory.emptySlotCount()
  for (let i = 0; i < 36; i++) {
    skills.check()
    ensure(!bot.currentWindow && !inventory.selectedItem && !bot.usingHeldItem, '正在使用物品或容器，稍后再整理')
    const pair = mergePair(bot)
    if (!pair) break
    const { source, dest, key } = pair
    const from = source.slot, to = dest.slot
    const size = source.count, old = dest.count
    const count = Math.min(size, dest.stackSize - old)
    await skills.wait(bot.transfer({ window: inventory, itemType: source.type, metadata: source.metadata,
      count, sourceStart: from, sourceEnd: from + 1, destStart: to, destEnd: to + 1 }))
    const now = inventory.slots[to]
    ensure(!bot.currentWindow && !inventory.selectedItem && now?.count === old + count &&
      identity(now) === key && removed({ key, size, count }, inventory.slots[from]), '未确认背包整理结果')
  }
  const free = inventory.emptySlotCount()
  ensure(free >= before, '未确认背包整理结果')
  skills.job.proof = { op: 'organize', free, gained: free - before }
  return '已整理背包，腾出 ' + (free - before) + ' 格，剩余空位 ' + free + ' 格'
}

function food (bot) {
  // Some 1.21 registries return foodPoints * 2 * saturation. Normalize
  // impossible values before evaluating hunger, saturation and wasted points.
  const missing = Math.max(0, 20 - (bot.food ?? 0))
  const healing = bot.health < 16
  let best, score = -Infinity
  for (const item of bot.inventory.items()) {
    const rank = EDIBLE.indexOf(item.name)
    if (rank < 0 || reserved(bot, item)) continue
    const info = bot.registry?.foodsByName?.[item.name]
    let value = -rank
    if (info?.foodPoints) {
      const points = info.foodPoints
      const gain = Math.min(points, missing)
      const extra = points - gain
      const saturation = info.saturation > points * 2 ? info.saturation / (points * 2) : info.saturation
      const useful = Math.max(0, Math.min(saturation, 20 - missing + gain - (bot.foodSaturation || 0)))
      value = gain * 3 + useful * (healing ? 1.2 : 0.45) - extra * (healing ? 0.25 : 1.3) - rank / 100
    }
    if (value > score) { score = value; best = item }
  }
  return best
}
function entityOf (bot, name, uuid, requireVisible = false) {
  const player = findPlayer(bot, name)
  ensure(!uuid || uuidOf(player?.uuid) === uuidOf(uuid), '目标的游戏身份已变化，请重新确认')
  const entity = player?.entity
  ensure(entity?.isValid && (!requireVisible || visible(bot, entity)), '暂时找不到 ' + name + '，请靠近或共享坐标')
  return entity
}
function relativeTarget (bot, cfg, args) {
  const id = bot.registry.blocksByName[args.item]?.id
  ensure(id > 0 && ['entrance', 'front', 'visible'].includes(args.relation), '目标材料或方位不明确')
  const range = Math.min(args.relation === 'front' ? 6 : 10, cfg.max_range)
  const { yaw, position } = bot.entity
  const at = terrainAt(bot)
  const candidates = bot.findBlocks({ matching: [id], count: 256, maxDistance: range }).filter(p => {
    if (inspect(bot, p)?.name !== args.item) return false
    if (args.relation === 'entrance') return besideEntrance(bot, p, at)
    if (args.relation !== 'front') return true
    const d = p.offset(0.5, 0.5, 0.5).minus(position)
    return -Math.sin(yaw) * d.x - Math.cos(yaw) * d.z > 0 &&
      Math.abs(Math.cos(yaw) * d.x - Math.sin(yaw) * d.z) <= 0.72 && Math.abs(d.y - 1) <= 1.8
  })
  ensure(candidates.length, '指定位置没有看到对应方块，可以指着它再叫我拆')
  let target
  if (args.uuid) {
    try {
      const hit = focus(bot, cfg, args)
      target = candidates.find(p => p.equals(new Vec3(...hit.pos)))
    } catch {} // The owner may be away. A unique visible match still works.
  }
  ensure(target || candidates.length === 1, '有多块符合描述，请指着要拆的那一块')
  return { pos: tuple(target || candidates[0]), name: args.item }
}
function nearBlock (bot, names, range = 24) {
  const ids = names.map(n => bot.registry.blocksByName[n]?.id).filter(id => id != null)
  ensure(ids.length, '当前版本没有该方块')
  const block = findSeen(bot, names, range)
  ensure(block, '附近 ' + range + ' 格看不到 ' + names.join('/'))
  return block
}
function recipes (bot, item) {
  const id = bot.registry.itemsByName[item]?.id
  ensure(id != null, '没有这个物品')
  return optionsFor(bot, item).slice(0, 5).map(r => ({
    table: !!r.requiresTable,
    needs: r.delta.filter(i => i.count < 0).map(i => [bot.registry.items[i.id]?.name, -i.count]),
    makes: r.result.count
  }))
}
function survivalView (bot, cfg, at, resources) {
  const stock = inventory(bot)
  const view = { explore: viewpoints(bot, cfg).slice(0, 8).map(tuple), food: food(bot)?.name || null,
    freeSlots: bot.inventory.emptySlotCount?.(), mergeable: !!mergePair(bot), indoors: indoors(at, feet(bot)),
    safeFood: bot.inventory.items().filter(i => EDIBLE.includes(i.name) && !reserved(bot, i)).reduce((sum, i) => sum + i.count, 0),
    upgrades: upgrades(bot).map(({ item }) => item.name) }
  const gap = doorway(bot, cfg, undefined, 6)
  if (gap) view.doorway = tuple(gap.p)
  try { view.frontDoor = frontDoor(bot, cfg) } catch { /* No unambiguous door ahead. */ }
  const pick = ['netherite', 'diamond', 'iron', 'stone', 'copper', 'wooden'].find(k => stock[k + '_pickaxe'])
  const upgrade = !pick ? 'wooden_pickaxe' : pick === 'wooden' ? 'stone_pickaxe' : ['stone', 'copper'].includes(pick) ? 'iron_pickaxe' : null
  if (upgrade) {
    try {
      const plan = craftPlan(bot, upgrade, 1, true, cfg.allow_build, true)
      view.nextTool = { item: upgrade, station: plan.station, missing: plan.missing,
        ready: plan.ready, withWorkbench: plan.bench }
    } catch { /* Some server versions use non-vanilla recipes. */ }
  }
  // Report whether the best tool in the inventory would really yield drops.
  view.needsTool = []
  for (const [name, x, y, z] of resources) {
    const block = at(x, y, z)
    if (bot.game.gameMode !== 'creative' && !block.canHarvest(null) &&
        !bot.inventory.items().some(i => block.canHarvest(i.type))) view.needsTool.push(name)
  }
  return view
}

function query (bot, cfg, args) {
  if (args.op === 'inventory') return inventory(bot)
  if (args.op === 'relative') return relativeTarget(bot, cfg, args)
  if (args.op === 'front_door') return frontDoor(bot, cfg, args.item)
  if (args.op === 'focus') return focus(bot, cfg, args)
  if (args.op === 'needs') return craftPlan(bot, args.item, args.count, args.chain !== false, cfg.allow_build)
  if (args.op === 'recall') return recall(bot, args.item)
  if (args.op === 'block') {
    checkPoint(bot, cfg, args.pos)
    const b = inspect(bot, new Vec3(...args.pos))
    ensure(b, '目前看不到这个位置，可能有遮挡、太远或区块尚未加载')
    return { name: b.name, pos: args.pos, solid: b.boundingBox === 'block',
      dangerous: DANGER.has(b.name), harvestable: harvestable(bot, b), properties: b.getProperties() }
  }
  if (args.op === 'equipment') {
    const gear = { hand: bot.heldItem?.name || null }
    for (const slot of ['head', 'torso', 'legs', 'feet', 'off-hand']) {
      gear[slot] = bot.inventory.slots[bot.getEquipmentDestSlot(slot)]?.name || null
    }
    return gear
  }
  if (args.op === 'search') {
    ensure(ITEM.test(args.item) && args.item.length >= 2, '请用至少两个字符的物品名片段')
    return Object.keys(bot.registry.itemsByName).filter(n => n.includes(args.item))
      .sort((a, b) => a.length - b.length || a.localeCompare(b)).slice(0, 18)
  }
  if (args.op === 'supplies') return supplies(bot, cfg, args.item)
  if (args.op === 'site') {
    if (args.pos) checkPoint(bot, cfg, args.pos)
    const step = { name: args.name, pos: args.pos }
    selectWood(bot, cfg, step)
    const { origin, todo, size, total, missing } = survey(bot, cfg, step)
    const grounded = todo.filter(c => c.pos.y === origin.y && bot.blockAt(c.pos.offset(0, -1, 0))?.boundingBox === 'block').length
    return { origin: tuple(origin), wood: step.wood, size, total, remaining: todo.length, missing, grounded, dimension: bot.game.dimension }
  }
  if (args.op === 'observe') {
    const entities = query(bot, cfg, { op: 'nearby' }).slice(0, 6)
    const blocks = []
    const resources = []
    const at = terrainAt(bot)
    const groups = [ ['crafting_table', 'furnace', 'chest', 'barrel', 'smoker', 'blast_furnace'],
      Object.keys(bot.registry.blocksByName).filter(n => n.endsWith('_bed') || isDoor(n)),
      treeLogs,
      ['coal', 'raw_iron', 'raw_copper', 'raw_gold', 'diamond', 'lapis_lazuli', 'redstone', 'emerald', 'ancient_debris'].flatMap(harvestSources),
      ['water', 'lava', 'wheat', 'carrots', 'potatoes'], ['stone', 'deepslate'], ['dirt', 'grass_block'] ]
    const seen = new Set()
    for (const group of groups) {
      const matching = group.map(n => bot.registry.blocksByName[n]?.id).filter(n => n != null)
      if (!matching.length) continue
      for (const pos of bot.findBlocks({ matching, maxDistance: 18, count: 32 })) {
        const block = inspect(bot, pos)
        if (!block) continue
        if (!resources.some(r => r[0] === block.name) && harvestable(bot, block, false, at)) {
          resources.push([block.name, ...tuple(pos)])
        }
        if (seen.has(block.name)) continue
        seen.add(block.name)
        blocks.push([block.name, ...tuple(pos)])
      }
    }
    return { entities, blocks: blocks.slice(0, 12), resources: resources.slice(0, 10),
      ...survivalView(bot, cfg, at, resources),
      nearBuilding: nearStructure(bot, bot.entity.position.floored(), at), equipment: query(bot, cfg, { op: 'equipment' }), remembered: recall(bot).filter(r => !r.visible).slice(0, 3) }
  }
  if (args.op === 'players') return Object.values(bot.players).slice(0, 80).map(p => p.username)
  if (args.op === 'locatePlayer') {
    const p = findPlayer(bot, args.player)
    ensure(p?.uuid, '没有找到在线玩家 ' + args.player)
    return { name: p.username, uuid: p.uuid, pos: p.entity && tuple(p.entity.position) }
  }
  if (args.op === 'threats') {
    const pos = bot.entity.position
    return Object.values(bot.entities).filter(e => hostile(bot, e) && pos.distanceTo(e.position) <= 24)
      .sort((a, b) => pos.distanceTo(a.position) - pos.distanceTo(b.position)).slice(0, 24).filter(e => visible(bot, e)).slice(0, 8)
      .map(e => [e.name, ...tuple(e.position), Math.ceil(pos.distanceTo(e.position)) + '格',
        ['creeper', 'warden'].includes(e.name) ? '避开' : '可见'])
  }
  if (args.op === 'nearby') {
    const pos = bot.entity.position
    return Object.values(bot.entities).filter(e => e !== bot.entity && e.position.distanceTo(pos) < 30)
      .sort((a, b) => a.position.distanceTo(pos) - b.position.distanceTo(pos)).slice(0, 32).filter(e => visible(bot, e)).slice(0, 15)
      .map(e => [e.username || e.name, ...tuple(e.position)])
  }
  if (args.op === 'preview') {
    const { width, height, depth, totals } = blueprint({ name: args.item }, cfg.max_blocks)
    return { size: [width, height, depth], totals }
  }
  ensure(ITEM.test(args.item) && !Object.hasOwn(Object.prototype, args.item), '物品名称无效')
  if (args.op === 'recipe') return recipes(bot, args.item)
  if (args.op === 'find') return tuple(nearBlock(bot, [args.item], 48).position)
  throw new Error('未知查询')
}

class Skills {
  constructor (owner, job) {
    this.owner = owner
    this.bot = owner.bot
    this.cfg = owner.cfg
    this.job = job
    this.signal = job.controller.signal
  }

  check () {
    this.signal.throwIfAborted()
    ensure(this.owner.job === this.job && this.owner.ready, '任务已结束')
    ensure(Date.now() < this.job.until, '任务超时，请检查进度')
  }

  async wait (promise, ms = 12000) {
    const signal = this.signal
    let timer, cancel
    const timeout = new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('动作超时')), ms)
      cancel = () => reject(signal.reason)
      signal.addEventListener('abort', cancel, { once: true })
      if (signal.aborted) cancel()
    })
    try {
      const result = await Promise.race([promise, timeout])
      this.check()
      return result
    } finally {
      clearTimeout(timer)
      signal.removeEventListener('abort', cancel)
    }
  }

  async walk (goal, ms = 36000) {
    this.check()
    const bot = this.bot
    const arrived = () => goal.isEnd(bot.entity.position.floored()) || goal.isEnd(feet(bot))
    if (arrived()) return
    let stuckCount = 0
    let lastPos = bot.entity.position.clone()
    let timer = null
    try {
      timer = setInterval(() => {
        if (!bot.entity?.position) return
        if (bot.entity.position.distanceTo(lastPos) < 0.45) {
          stuckCount++
          if (stuckCount === 2 || stuckCount === 4) {
            bot.pathfinder.setMovements(bot.pathfinder.movements)
          }
          if (stuckCount >= 6) {
            bot.pathfinder?.setGoal(null)
          }
        } else {
          stuckCount = 0
          lastPos = bot.entity.position.clone()
        }
      }, 2000)
      await this.wait(bot.pathfinder.goto(goal), ms)
    } finally {
      if (timer) clearInterval(timer)
    }
    ensure(arrived(), '无法抵达，可能有保护区、障碍或未加载的区块')
  }

  async clearSoftObstacle (targetPos) {
    const bot = this.bot
    if (!(this.cfg.allow_path_dig ?? this.cfg.allow_dig) || !bot.world?.raycast ||
        (this.owner.buildMoves && bot.pathfinder.movements === this.owner.buildMoves)) return
    for (let i = 0; i < 3; i++) {
      this.check()
      const eye = bot.entity.position.offset(0, bot.entity.eyeHeight || 1.62, 0)
      const center = targetPos.offset(0.5, 0.5, 0.5)
      const delta = center.minus(eye)
      const dist = delta.norm()
      if (!Number.isFinite(dist) || dist < 0.2 || dist > 5) break
      const hit = bot.world.raycast(eye, delta.normalize(), dist)
      if (!hit?.position || hit.position.equals(targetPos)) break
      const obs = bot.blockAt(hit.position)
      if (!obs?.diggable || !/(?:_leaves|grass|fern|vine|snow)$/.test(obs.name) ||
          !bot.canDigBlock(obs) || !canClear(bot, obs)) break
      const tool = harvestTool(bot, obs, { travel: true })
      if (tool && !sameStack(tool, bot.heldItem)) await this.wait(bot.equip(tool, 'hand'))
      if (reserved(bot, bot.heldItem)) break
      const live = bot.blockAt(hit.position)
      if (live?.name !== obs.name || live.stateId !== obs.stateId || !bot.canDigBlock(live) || !canClear(bot, live) || digRisk(bot, live)) break
      try { await this.wait(bot.dig(live, true), 4000) } catch { break }
    }
  }

  async reach (b) {
    try {
      await this.walk(new G.GoalLookAtBlock(b.position, this.bot.world, { reach: 4.1 }), 24000)
    } catch {
      this.check()
      await this.walk(new G.GoalNear(b.position.x, b.position.y, b.position.z, 3), 24000)
    }
    this.check()
    await this.clearSoftObstacle(b.position)
    const now = this.bot.blockAt(b.position)
    ensure(now?.name === b.name, '目标方块已变化')
    return now
  }

  async equip (name, hand = 'hand', create = false) {
    this.check()
    const b = this.bot
    if (hand === 'hand' && b.heldItem?.name === name && !reserved(b, b.heldItem)) return
    const matching = b.inventory.items().filter(i => i.name === name)
    let item = matching.find(i => !reserved(b, i))
    ensure(item || !matching.length, '指定物品正在等待交付')
    if (!item && create && b.game.gameMode === 'creative') {
      const Item = require('prismarine-item')(b.registry)
      const slot = b.inventory.firstEmptyInventorySlot()
      ensure(slot != null && slot >= 9 && slot <= 44, '需要一个空背包槽')
      const info = b.registry.itemsByName[name]
      ensure(info, '当前版本没有这个材料')
      await this.wait(b.creative.setInventorySlot(slot, new Item(info.id, info.stackSize || 64)))
      item = b.inventory.slots[slot]
    }
    ensure(item, '缺少 ' + name)
    await this.wait(b.equip(item, hand))
  }

  async dig (block, { tree = false, loose = false, crop = false, ordered = false, requested, relation } = {}) {
    const bot = this.bot
    ordered = ordered && !this.job.autonomous
    const protectedBlock = SENSITIVE.test(block?.name) &&
      !(ordered && /(?:^|_)(?:door|trapdoor|fence_gate|bed|banner|sign|bookshelf)$/.test(block.name))
    ensure(this.cfg.allow_dig && block?.diggable && !protectedBlock && !FORBIDDEN.test(block.name) &&
      !DANGER.has(block.name), '目标不可采掘或已受保护')
    const eligible = b => ordered || (crop
      ? CROPS[b?.name] && Number(b.getProperties().age) === CROPS[b.name][0]
      : harvestable(bot, b, loose))
    ensure(eligible(block), '看起来像建筑或设施，请指定要拆除的目标')
    const b = await this.reach(block)
    const pos = b.position
    const risk = digRisk(bot, b, ordered)
    ensure(!risk, risk)
    this.check()
    const tool = harvestTool(bot, b, { requested, ordered })
    if (tool && !sameStack(tool, bot.heldItem)) await this.wait(bot.equip(tool, 'hand'))
    ensure(!reserved(bot, bot.heldItem), '手中物品正在等待交付')
    if (!ordered && bot.game.gameMode !== 'creative') ensure(b.canHarvest(bot.heldItem?.type ?? null), '缺少合适的采掘工具')
    this.check()
    ensure(bot.canDigBlock(b), '无法触及目标')
    const live = bot.blockAt(pos)
    ensure(live?.name === block.name && live.stateId === b.stateId, '目标方块已变化')
    if (relation) ensure(inspect(bot, pos)?.name === live.name &&
      (relation !== 'entrance' || besideEntrance(bot, pos)), '原来的门口或目标已变化')
    if (isDoor(live.name)) ensure(pair(bot, live) && inspect(bot, pos), '原来的门已变化或被遮挡')
    if (tree) ensure(underCanopy(bot, inspect(bot, pos)), '靠近后看不到匹配树冠，已停手')
    ensure(eligible(live), '看起来像建筑或设施，请指定要拆除的目标')
    const currentRisk = digRisk(bot, live, ordered)
    ensure(!currentRisk, currentRisk)
    this.owner.logTool?.(ordered ? '指定拆除' : '采掘工具', live.name)
    const receipt = watchDig(bot, pos)
    try {
      await this.wait(bot.dig(b, true), 24000)
      if (!receipt.confirmed()) await this.wait(receipt.answer, 2200)
      ensure(receipt.confirmed() && AIR.has(bot.blockAt(pos)?.name), '目标方块未消失')
    } catch (err) {
      if (bot.targetDigBlock?.position?.equals(pos)) bot.stopDigging()
      this.check()
      throw new DigUnconfirmed('未确认采掘结果，已停手。请检查领地权限或目标位置 ' + tuple(pos).join(' '))
    } finally {
      receipt.close()
    }
  }

  async findVisible (names, range = 32, canUse = () => true, trip = expedition(this)) {
    const b = this.bot
    const ids = names.map(n => b.registry.blocksByName[n]?.id).filter(n => n > 0)
    ensure(ids.length, '当前版本没有这样的方块')
    return search(this, names, within => {
      const matches = b.findBlocks({ matching: ids, count: 128, maxDistance: Math.min(this.cfg.max_range, range) })
      for (const p of matches) {
        if (!within(p)) continue
        const block = inspect(b, p)
        if (block && names.includes(block.name) && canUse(block)) return block
      }
    }, trip)
  }

  async seek (item) {
    const b = this.bot
    const names = item === 'logs' ? treeLogs : item === 'bed' || item === 'door'
      ? Object.keys(b.registry.blocksByName).filter(n => n.endsWith('_' + item)) : harvestSources(item)
    const trip = expedition(this, 48)
    const skipped = new Set()
    const usable = block => !skipped.has(block.position.toString()) &&
      (item !== 'logs' || harvestable(b, block)) && (!isDoor(block.name) || pair(b, block))
    for (let i = 0; i < 4; i++) {
      this.check()
      const block = await this.findVisible(names, 40, usable, trip)
      if (!block) break
      const p = block.position
      skipped.add(p.toString())
      try {
        await this.walk(new G.GoalNear(...tuple(p), 2), 16000)
      } catch {
        this.check()
        b.pathfinder.setGoal(null)
      }
      const live = inspect(b, p)
      if (live?.name !== block.name || p.distanceTo(b.entity.position) > 4.5) continue
      await this.wait(b.lookAt(p.offset(0.5, 0.5, 0.5), true))
      if (inspect(b, p)?.name === block.name) return '找到了 ' + block.name + '，我在旁边'
    }
    throw new Error('在附近找了一圈，暂时没有找到可以靠近的 ' + item)
  }

  async collect (s, trip = expedition(this), canopyOnly = false, received = null) {
    const b = this.bot
    const tree = s.item === 'logs'
    const ordered = !tree && s.ordered === true && !this.job.autonomous
    const names = tree ? treeLogs : ordered ? [s.item] : harvestSources(s.item)
    const ids = names.map(name => b.registry.blocksByName[name]?.id).filter(id => id > 0)
    ensure(this.cfg.allow_dig && Number.isSafeInteger(s.count) && s.count > 0, '采掘未授权或数量无效')
    ensure(ids.length, '请指定要采集的方块 ID')
    const loose = !tree && !this.job.autonomous && !canopyOnly
    const candidates = () => b.findBlocks({ matching: ids, count: 128, maxDistance: Math.min(32, this.cfg.max_range) })
    // Named demolition is a snapshot. Don't spill into the next building
    // when the bot walks or more blocks become visible.
    const selected = ordered ? candidates().filter(p => inspect(b, p)?.name === s.item).slice(0, s.count) : null
    const skip = new Set()
    const gathered = new Map()
    const before = tree ? inventory(b) : null
    let n = 0
    let last = ''
    while (n < s.count) {
      this.check()
      const scan = within => {
        const at = terrainAt(b)
        return (selected || candidates()).find(p => {
          if (skip.has(p.toString()) || (!ordered && !within(p))) return false
          const block = inspect(b, p)
          if (!names.includes(block?.name)) return false
          if (ordered) return true
          if (p.equals(b.entity.position.floored().offset(0, -1, 0))) return false
          if (harvestable(b, block, loose, at)) return true
          if (!tree) last = '已跳过疑似建筑或设施，没找到可采的 ' + s.item
          return false
        })
      }
      const pos = ordered ? scan(p => p.distanceTo(trip.origin) <= trip.radius)
        : await search(this, names, scan, trip)
      this.check()
      ensure(pos && skip.size < 8, '已采掘 ' + n + '/' + s.count + '，' + (last || (tree ? '没看到带匹配树冠的树干' : '没有更多可达的 ' + s.item)))
      checkPoint(b, this.cfg, tuple(pos))
      const block = b.blockAt(pos)
      const have = received?.() || 0
      if (received) ensure(canFit(b, tree ? block.name : s.item), '背包空间不足，先整理背包再采集')
      try {
        await this.dig(block, { tree, loose, ordered, requested: s.item })
      } catch (e) {
        this.check()
        if (e instanceof DigUnconfirmed) throw new Error('已确认 ' + n + '/' + s.count + '，' + e.message)
        last = readable(e)
        if (/缺少合适的采掘工具|只有精准采集工具/.test(last)) throw e
        skip.add(pos.toString())
        continue
      }
      n++
      gathered.set(block.name, (gathered.get(block.name) || 0) + 1)
      this.owner.progress(n, s.count, block.name)
      await this.wait(sleep(270))
      const wanted = tree ? block.name : s.item
      const match = e => {
        if (e.name !== 'item' || e.position.distanceTo(pos) >= 3) return false
        if (!received) return true
        try { return e.getDroppedItem?.()?.name === wanted } catch { return false }
      }
      for (let attempt = 0; attempt < (received ? 10 : 1); attempt++) {
        if (received && received() > have) break
        const drop = b.nearestEntity(match)
        if (drop && drop.position.distanceTo(b.entity.position) > 1.2 && attempt < 4) {
          try { await this.walk(new G.GoalNear(...tuple(drop.position), attempt ? 0 : 1), 4500) } catch { this.check() }
        }
        if (received) await this.wait(sleep(160))
      }
      if (received) {
        ensure(received() > have, '已采掘但没有捡到 ' + wanted + '，请检查背包和落地点')
        if (received() >= s.count) break // Fortune or a multi-drop ore.
      }
    }
    const summary = [...gathered].map(([name, count]) => name + ' ×' + count).join('，')
    if (!tree) return '已采掘 ' + summary
    const after = inventory(b)
    const delta = [...gathered.keys()].reduce((sum, name) => sum + (after[name] || 0) - (before[name] || 0), 0)
    return '已采掘 ' + summary + '，背包对应原木净增加 ' + delta
  }

  async excavate (s) {
    const b = this.bot
    const ordered = s.ordered === true && !this.job.autonomous
    if (!s.end) {
      const block = b.blockAt(new Vec3(...s.pos))
      ensure(!s.item || block?.name === s.item, '目标方块已变化')
      const door = isDoor(block?.name) && pair(b, block)
      if (s.frontDoor) ensure(door && ordered && s.item === door.name, '原来的门已变化')
      await this.dig(block, { ordered, relation: s.relation })
      if (door) {
        const gone = () => [door.position, door.position.plus(up)].every(p => AIR.has(b.blockAt(p, false)?.name))
        for (let i = 0; i < 10 && !gone(); i++) await this.wait(b.waitForTicks(1), 800)
        ensure(gone(), '门还没完全拆下，请检查保护或同步状态')
        return '拆下了一扇 ' + door.name
      }
      return '已采掘指定方块 ' + block.name
    }
    ensure(ordered, '区域拆除需要玩家明确指定范围')
    checkPoint(b, this.cfg, s.end)
    const low = s.pos.map((v, i) => Math.min(v, s.end[i]))
    const high = s.pos.map((v, i) => Math.max(v, s.end[i]))
    const volume = high.reduce((n, v, i) => n * (v - low[i] + 1), 1)
    ensure(volume <= this.cfg.max_blocks, '拆除范围超过单次方块预算')
    const targets = []
    for (let y = high[1]; y >= low[1]; --y) {
      for (let x = low[0]; x <= high[0]; x++) {
        for (let z = low[2]; z <= high[2]; z++) {
          const block = b.blockAt(new Vec3(x, y, z))
          ensure(block, '目标位置未加载')
          if (!AIR.has(block.name) && (!s.item || block.name === s.item)) targets.push(block)
        }
      }
    }
    ensure(targets.length, '范围内没有匹配的方块')
    let done = 0
    for (const block of targets) {
      this.check()
      try {
        const live = b.blockAt(block.position)
        if (live && AIR.has(live.name)) continue // other half of a removed door
        ensure(live?.name === block.name, '目标方块已变化')
        await this.dig(live, { ordered })
        this.owner.progress(++done, targets.length, block.name)
      } catch (e) {
        this.check()
        throw new Error('已拆除 ' + done + '/' + targets.length + '，' + readable(e))
      }
    }
    return '已拆除指定范围内 ' + done + ' 块'
  }

  checkPlacement (pos, site) {
    const b = this.bot
    ensure(AIR.has(b.blockAt(pos, false)?.name), '放置前目标已变化')
    ensure(!intersects(b, pos), '放置位置有玩家或生物')
    if (site) {
      const foot = new Vec3(pos.x, site.base, pos.z)
      if (!buildingSite(b, foot, terrainAt(b), site.height, site.bridge, this.job.id)) {
        throw new SiteChanged('工地周围出现建筑或地基变化，已暂停施工')
      }
    } else if (this.job.autonomous && !['build', 'design'].includes(this.job.actions[this.job.index].op)) {
      ensure(openGround(b, pos, terrainAt(b), this.job.id), '未找到能避开建筑和通道的空地')
    }
  }

  async jumpPlace (pos, name, goal, site) {
    // For the tops of low, isolated pillars, aim while jumping from a safe
    // adjacent cell. Never place a block through our own collision box.
    const b = this.bot
    const below = b.blockAt(pos.offset(0, -1, 0))
    if (!below || below.boundingBox !== 'block') return false
    const spots = []
    for (const dir of sides.slice(1)) {
      const foot = pos.plus(dir).offset(0, -2, 0)
      const base = b.blockAt(foot.offset(0, -1, 0))
      if (!base || base.boundingBox !== 'block' || DANGER.has(base.name)) continue
      if ([0,1,2,3].some(dy => !AIR.has(b.blockAt(foot.offset(0, dy, 0))?.name))) continue
      if (!goal.getFaceAndRef(foot.offset(0.5, 2.65, 0.5))) continue
      spots.push(new G.GoalBlock(...tuple(foot)))
    }
    if (!spots.length) return false
    await this.walk(new G.GoalCompositeAny(spots), 7000)
    this.check()
    await this.equip(name, 'hand', true)
    this.check()
    await this.wait(b.lookAt(pos.offset(0.5, 0, 0.5), true))
    b.setControlState('jump', true)
    try {
      for (let i = 0; i < 12; i++) {
        await this.wait(b.waitForTicks(1), 750)
        const here = b.entity.position
        if (here.y + 1.6 < pos.y + 0.28) continue
        if (Math.abs(here.x - pos.x - 0.5) < 0.81 && Math.abs(here.z - pos.z - 0.5) < 0.81) break
        const face = goal.getFaceAndRef(here.offset(0, 1.6, 0))
        if (!face || !AIR.has(b.blockAt(pos)?.name)) break
        b.setControlState('jump', false)
        this.checkPlacement(pos, site)
        await this.wait(b.placeBlock(b.blockAt(face.ref), face.face.scaled(-1)), 6500)
        if (b.blockAt(pos)?.name === name) recordPlacement(b, pos, name, false, this.job.id)
        await this.wait(b.waitForTicks(8))
        return b.blockAt(pos)?.name === name
      }
    } finally { b.setControlState('jump', false) }
    return false
  }

  async place (pos, name, floorY = null, site = null) {
    const b = this.bot
    ensure(this.cfg.allow_build && b.registry.blocksByName[name] && !FORBIDDEN.test(name), '不能放置 ' + name)
    checkPoint(b, this.cfg, tuple(pos))
    const old = b.blockAt(pos)
    if (old?.name === name) return
    ensure(old && AIR.has(old.name), '目标被占用或区块未加载')
    const goal = new G.GoalPlaceBlock(pos, b.world, { range: 4.25, LOS: true })
    if (floorY != null) {
      const valid = goal.isEnd.bind(goal)
      goal.isEnd = node => node.y <= floorY + 1 && valid(node)
    }
    ensure(goal.facesPos.length, '缺少相邻的支撑方块 ' + pos)
    const faceFromHere = () => {
      const here = b.entity.position
      if (floorY != null && here.y > floorY + 1.25) return null
      if (here.y < pos.y + 1 && here.y + 1.8 > pos.y && Math.abs(here.x - pos.x - 0.5) < 0.81 && Math.abs(here.z - pos.z - 0.5) < 0.81) return null
      return goal.getFaceAndRef(here.offset(0, 1.6, 0))
    }
    let face = faceFromHere()
    if (!face && floorY != null && pos.y === floorY + 2 && await this.jumpPlace(pos, name, goal, site)) return
    const excluded = new Set()
    const valid = goal.isEnd.bind(goal)
    goal.isEnd = node => valid(node) && !excluded.has([node.x,node.y,node.z].join(','))
    for (let attempt = 0; !face && attempt < 4; attempt++) {
      excluded.add(tuple(b.entity.position).join(','))
      this.check()
      await this.wait(b.pathfinder.goto(goal), 9500)
      await this.wait(sleep(90))
      face = faceFromHere()
    }
    this.check()
    ensure(face && AIR.has(b.blockAt(pos)?.name), '放置位置不可见或被占用 ' + pos)
    await this.equip(name, 'hand', true)
    this.check()
    const ref = b.blockAt(face.ref)
    ensure(ref, '放置前目标已变化')
    this.checkPlacement(pos, site)
    b.setControlState('sneak', true)
    try {
      await this.wait(b.placeBlock(ref, face.face.scaled(-1)), 6500)
    } finally { b.setControlState('sneak', false) }
    ensure(b.blockAt(pos)?.name === name, '服务端没有确认放置 ' + name)
    recordPlacement(b, pos, name, false, this.job.id)
  }

  async construct (s) {
    ensure(this.cfg.allow_build, '建造已关闭')
    const plan = survey(this.bot, this.cfg, { ...s, autonomous: !!this.job.autonomous })
    const { todo, origin, missing, total } = plan
    const site = (!s.pos || s.autoSite || this.job.autonomous)
      ? { base: origin.y, height: plan.size[1], bridge: s.name === 'bridge' } : null
    s.pos = tuple(origin)
    this.owner.state()
    ensure(!Object.keys(missing).length, '缺少材料 ' + JSON.stringify(missing))
    let done = total - todo.length
    let skipped = 0
    let reason = ''
    let floorOnly = plan.descend
    if (floorOnly && todo.length) await this.walk(new G.GoalY(origin.y), 15000)
    const attempts = new Map()
    this.owner.progress(done, total, '起点 ' + origin)
    while (todo.length) {
      this.check()
      const { pos, item, descend } = todo.shift()
      try {
        await this.place(pos, item, floorOnly ? origin.y : null, site)
        done++
        skipped = 0
        this.owner.progress(done, total, '起点 ' + origin)
      } catch (e) {
        this.check()
        reason = readable(e)
        if (e instanceof SiteChanged) throw new Error('施工停在 ' + done + '/' + total + '，起点 ' + origin + '，' + reason)
        const tries = (attempts.get(pos.toString()) || 0) + 1
        attempts.set(pos.toString(), tries)
        if (tries < 3 && !reason.includes('支撑')) todo.unshift({ pos, item, descend })
        else todo.push({ pos, item, descend })
        if (++skipped >= Math.min(3 * todo.length, 48)) throw new Error('施工停在 ' + done + '/' + total + '，起点 ' + origin + '，' + reason)
      }
      if (descend && !skipped) {
        const floor = new G.GoalY(origin.y)
        await this.walk(floor, 15000)
        floorOnly = true
      }
      await this.wait(sleep(110))
    }
    ensure(survey(this.bot, this.cfg, { ...s, autoSite: false }).todo.length === 0, '复查发现方块缺失，请在原地续建')
    return '已核对 ' + total + ' 块，起点 ' + origin
  }

  async craft (s) {
    const b = this.bot
    if (s.item === 'planks') return this.produce({ ...s, op: 'make' })
    const id = b.registry.itemsByName[s.item]?.id
    ensure(id != null, '未知物品')
    let recipe = b.recipesFor(id, null, s.count, null)[0]
    let table = null
    if (!recipe) {
      recipe = b.recipesFor(id, null, s.count, true)[0]
      ensure(recipe, '材料不足或没有配方，试试 /mp recipe ' + s.item)
      const bench = await this.findVisible(['crafting_table'], 24)
      ensure(bench, '附近没找到工作台')
      table = await this.reach(bench)
    }
    this.check()
    const before = inventory(b)[s.item] || 0
    for (let i = 0; i < Math.ceil(s.count / recipe.result.count); i++) {
      this.check()
      await this.wait(b.craft(recipe, 1, table), 15000)
    }
    const delta = (inventory(b)[s.item] || 0) - before
    ensure(delta >= s.count, '仅确认合成 ' + s.item + ' ×' + Math.max(0, delta))
    return '合成了 ' + s.item + ' ×' + delta
  }

  async produce (s) {
    const b = this.bot
    const make = s.op === 'make'
    const order = make ? { [s.item]: s.count } : blueprint(s, this.cfg.max_blocks).totals
    const planks = make && s.item === 'planks'
    const plan = planks ? plankPlan(b, s.count) : demand(b, order, make)
    if (make && !planks) ensure(plan.estimate, '没有可用的普通合成配方')
    ensure(!Object.keys(plan.missing).length, '未消耗材料。仍需补齐 ' + JSON.stringify(plan.estimate?.costs || plan.missing))
    if (!plan.steps.length) return '蓝图材料已经备齐'
    let table = plan.table ? findSeen(b, ['crafting_table'], 16) : null
    let placed = ''
    if (plan.table && !table && make && (s.bench === true || (this.job.autonomous && this.cfg.allow_build))) {
      ensure(this.cfg.allow_build, '放工作台需要建造权限')
      const option = planBench(b, s.item, s.count, this.job.autonomous, s.doorSite)
      ensure(option?.site, '未消耗材料。附近没有可安全放置工作台的空地')
      ensure(!Object.keys(option.missing).length, '未消耗材料。连工作台一起制作还缺 ' + JSON.stringify(option.missing))
      checkPoint(b, this.cfg, tuple(option.site))
      await this.craftSteps(option.before, null)
      this.check()
      ensure(freeBenchSite(b, option.site), '原定工作台位置已被占用，工作台留在背包')
      await this.place(option.site, 'crafting_table')
      table = b.blockAt(option.site)
      ensure(table?.name === 'crafting_table', '服务端尚未确认工作台')
      placed = '已放置工作台 ' + tuple(option.site).join(' ') + '。'
      plan.steps = option.after
    }
    if (plan.table) {
      if (!table) table = await this.findVisible(['crafting_table'], 24)
      ensure(table, '附近没找到工作台，可以让我做一张')
      table = await this.reach(table)
    }
    await this.craftSteps(plan.steps, table)
    return placed + '已合成 ' + plan.steps.map(s => s.item + ' ×' + s.count).join('，')
  }

  async craftSteps (steps, table) {
    const b = this.bot
    for (let i = 0; i < steps.length; i++) {
      const { item, times, recipe, count } = steps[i]
      const before = inventory(b)[item] || 0
      for (let j = 0; j < times; j++) {
        this.check()
        await this.wait(b.craft(recipe, 1, recipe.requiresTable ? table : null), 15000)
      }
      ensure((inventory(b)[item] || 0) >= before + count, '未确认合成 ' + item)
      this.owner.progress(i + 1, steps.length, item)
    }
  }

  async station (s) {
    const b = this.bot
    const smelt = s.op === 'smelt'
    const station = await this.findVisible(smelt ? ['furnace'] : ['chest', 'barrel'], 12)
    ensure(station, smelt ? '附近找不到熔炉' : '附近找不到箱子或木桶')
    const block = await this.reach(station)
    const id = b.registry.itemsByName[s.item]?.id
    ensure(id != null || s.op === 'contents', '未知物品')
    this.check()
    const window = await this.wait(smelt ? b.openFurnace(block) : b.openContainer(block))
    try {
      if (s.op === 'contents') {
        const stock = new Map()
        for (const item of window.containerItems()) stock.set(item.name, (stock.get(item.name) || 0) + item.count)
        const summary = [...stock.entries()].slice(0, 14).map(([name, count]) => name + ' ×' + count).join('、')
        return block.name + ' ' + block.position + ' · ' + (summary || '空') + (stock.size > 14 ? ' 等' : '')
      }
      if (smelt) {
        ensure(!window.inputItem() && !window.outputItem() && !window.fuelItem(), '炉子已被占用')
        const fuel = b.inventory.items().find(i => ['coal', 'charcoal'].includes(i.name) && i.count >= Math.ceil(s.count / 8))
        ensure(fuel && (inventory(b)[s.item] || 0) >= s.count, '缺少煤炭或原料')
        await this.wait(window.putInput(id, null, s.count))
        await this.wait(window.putFuel(fuel.type, null, Math.ceil(s.count / 8)))
        return '已放入原料和燃料，产物将留在熔炉 ' + block.position
      }
      const store = s.op === 'store'
      const candidates = store ? window.items() : window.containerItems()
      const chosen = selectStacks(b, s, candidates)
      const account = store && withdrawal(b)
      for (const row of chosen) {
        const stack = window.slots[row.slot]
        ensure(b.currentWindow === window && !window.selectedItem && stack?.count === row.size &&
          selectStacks(b, { ...s, count: row.count }, [stack])[0].key === row.key, '容器或背包已变化，请重新核对')
        await this.wait(b.transfer({ window, itemType: id, metadata: null, count: row.count,
          sourceStart: row.slot, sourceEnd: row.slot + 1,
          destStart: store ? 0 : window.inventoryStart, destEnd: store ? window.inventoryStart : window.inventoryEnd }))
        // Until closeWindow, the container holds the live player slots.
        const left = window.slots[row.slot]
        ensure(b.currentWindow === window && !window.selectedItem && removed(row, left),
          '没有核实转移数量，请先检查容器和背包')
        if (store) account({ ...row, slot: inventorySlot(b, s, row.slot) }, left || null)
      }
      return (s.op === 'store' ? '存入 ' : '取出 ') + s.item + ' ×' + s.count
    } finally { if (b.currentWindow === window) window.close() }
  }

  async tend () {
    const b = this.bot
    ensure(this.cfg.allow_dig && this.cfg.allow_build, '农作需要采掘和建造权限')
    const list = b.findBlocks({ maxDistance: 14, count: 12, matching: block => {
      const crop = CROPS[block?.name]
      return crop && Number(block.getProperties().age) === crop[0]
    }, useExtraInfo: true })
    let done = 0
    for (const pos of list) {
      const block = b.blockAt(pos)
      const crop = CROPS[block?.name]
      if (!crop || Number(block.getProperties().age) !== crop[0]) continue
      ensure(b.inventory.items().some(i => i.name === crop[1]), '为保证补种，请带上 ' + crop[1])
      await this.dig(block, { crop: true })
      await this.equip(crop[1])
      await this.wait(b.placeBlock(b.blockAt(pos.offset(0, -1, 0)), up))
      done++
    }
    return '已收割并补种 ' + done + ' 株'
  }

  async gear () {
    const b = this.bot
    const worn = []
    for (const { item, slot, dest, current } of upgrades(b)) {
      this.check()
      ensure(b.inventory.slots[dest] === current && (!Number.isInteger(item.slot) || b.inventory.slots[item.slot] === item),
        '装备槽位已变化，请重新核对')
      await this.wait(b.equip(item, slot))
      ensure(b.inventory.slots[dest]?.name === item.name, '服务端未确认穿戴 ' + item.name)
      this.owner.emit?.('notice', { text: '护具升级 · ' + (current?.name || '空位') + ' → ' + item.name, id: this.job.id })
      worn.push(item.name)
    }
    this.job.proof = { op: 'gear', changed: worn.length }
    return worn.length ? '已穿戴 ' + worn.join('、') : '已检查，背包里没有更合适的护具或盾牌'
  }

  async player (s) {
    const b = this.bot
    const needSight = ['look', 'wave'].includes(s.op)
    let e = entityOf(b, s.player, s.uuid, needSight)
    if (['come', 'give', 'follow', 'guard'].includes(s.op)) {
      checkPoint(b, this.cfg, tuple(e.position))
      if (s.op === 'follow' || s.op === 'guard') {
        this.owner.setEscort(s.op, s.player, s.uuid)
        return (s.op === 'guard' ? '开始护卫 ' : '开始跟随 ') + s.player
      }
      for (let attempt = 0; attempt < 4; attempt++) {
        const target = e.position.clone()
        checkPoint(b, this.cfg, tuple(target))
        const crossing = separation(b, e)
        if (crossing === 'room' && this.owner.buildMoves) b.pathfinder.setMovements(this.owner.buildMoves)
        await this.walk(new G.GoalNear(...tuple(target), crossing ? 0 : attempt ? 1 : 2))
        e = entityOf(b, s.player, s.uuid, false)
        if (e.position.distanceTo(b.entity.position) <= 3 && visible(b, e) && !separated(b, e)) break
        if (attempt) this.owner.emit?.('notice', { id: this.job.id, text: '重新靠近 · 玩家已移动或被遮挡' })
      }
    }
    await this.wait(b.lookAt(e.position.offset(0, 1.3, 0), true))
    if (['come', 'give'].includes(s.op)) {
      ensure(e === entityOf(b, s.player, s.uuid), '接收人身份已变化')
      ensure(e.position.distanceTo(b.entity.position) <= 3 && visible(b, e) && !separated(b, e), '接收人走远或被遮挡')
      this.owner.meet(s.player, s.uuid)
      if (s.op === 'come') return '已到 ' + s.player + ' 身边'
    }
    if (s.op === 'give') {
      const id = b.registry.itemsByName[s.item]?.id
      ensure(id != null && (inventory(b)[s.item] || 0) >= s.count, '背包数量不足')
      const before = inventory(b)[s.item]
      const rows = selectStacks(b, s)
      this.owner.emit?.('notice', { id: this.job.id, text: '交付核对 · ' + s.item + ' ×' + s.count +
        (s.product ? ' · 本次新增' : ' · 指定库存') + ' · 槽位 ' + rows.map(r => r.slot).join(',') })
      const receipt = watchDelivery(b, e, s.item, s.count, rows)
      try {
        await tossSelected(this, s, rows, e, receipt)
        const detail = await this.wait(receipt.wait(), 3500)
        ensure(before - (inventory(b)[s.item] || 0) === s.count, '未确认抛出数量，请先检查背包和落地点')
        this.job.proof = receipt.proof || { op: 'give', count: 0 }
        return '已向 ' + s.player + ' 抛出 ' + s.item + ' ×' + s.count + '，' + detail
      } finally { receipt.close() }
    }
    if (s.op === 'wave') {
      for (let i = 0; i < 3; i++) {
        this.check()
        b.swingArm('right')
        await this.wait(sleep(320))
      }
    }
    return '在看 ' + s.player
  }

  async perform (s) {
    this.check()
    if (['prepare', 'build'].includes(s.op)) reportWood(this, s, selectWood(this.bot, this.cfg, s))
    const b = this.bot
    if (s.item != null) ensure(ITEM.test(s.item) && !Object.hasOwn(Object.prototype, s.item), '无效物品')
    if (s.count != null) ensure(Number.isSafeInteger(s.count) && s.count > 0 && (s.op !== 'smelt' || s.count <= 64), '数量越界')
    if (s.pos) checkPoint(b, this.cfg, s.pos)
    if (['contents', 'store', 'take', 'smelt', 'use', 'interact', 'activate'].includes(s.op)) ensure(this.cfg.allow_storage, '交互已关闭')
    switch (s.op) {
      case 'come': case 'follow': case 'guard': case 'look': case 'give': case 'wave': return this.player(s)
      case 'jump': {
        ensure(b.entity.onGround && !b.isSleeping && !b.vehicle, '现在不能起跳')
        b.setControlState('jump', true)
        try { await this.wait(b.waitForTicks(3), 1200) } finally {
          if (this.owner.job === this.job) b.setControlState('jump', false)
        }
        return '跳了一下'
      }
      case 'face': await this.wait(b.lookAt(new Vec3(...s.pos).offset(0.5, 0.5, 0.5), false)); return '看向 ' + s.pos.join(' ')
      case 'wait':
        ensure(Number.isSafeInteger(s.seconds) && s.seconds > 0, '等待时间应为正整数秒')
        for (let left = s.seconds; left > 0; left -= 60) {
          this.check()
          await require('node:timers/promises').setTimeout(Math.min(left, 60) * 1000, undefined, { signal: this.signal })
          this.check()
          this.owner.progress(s.seconds - Math.max(0, left - 60), s.seconds, '等待')
        }
        return '等待结束'
      case 'disengage':
        this.owner.peaceUntil = Date.now() + 20000
        if (this.owner.escort?.mode === 'guard') this.owner.escort.mode = 'follow'
        this.owner.battle = null
        return '已脱战，20 秒内不主动还击，保留紧急避险'
      case 'contents': return this.station(s)
      case 'revisit': {
        const entry = recall(b, s.item)[0]
        ensure(entry, '没有见过该地点，或记忆已过期')
        checkPoint(b, this.cfg, entry.pos)
        const pos = new Vec3(...entry.pos)
        await this.walk(new G.GoalNear(...entry.pos, 2), 50000)
        this.check()
        const block = inspect(b, pos)
        ensure(block, '回到了附近，但还看不到原位置')
        ensure(block.name === s.item, '已回到原位置，那里现在是 ' + block.name)
        return '重新看到 ' + s.item + ' · ' + entry.pos.join(' ')
      }
      case 'seek': return this.seek(s.item)
      case 'door': return install(this, s)
      case 'go': await this.walk(new G.GoalNear(...s.pos, 1), 85000); return '到达 ' + tuple(b.entity.position).join(' ')
      case 'build': case 'design': return this.construct(s)
      case 'dig': return this.excavate(s)
      case 'place': {
        if (isDoor(s.item)) return install(this, s)
        const p = new Vec3(...s.pos)
        const auto = this.job.autonomous || s.autoSite
        if (auto) ensure(openGround(b, p, terrainAt(b), this.job.id), '未找到能避开建筑和通道的空地')
        await this.place(p, s.item, null, auto ? { base: p.y, height: 2, bridge: false } : null)
        return '已放置 ' + s.item
      }
      case 'collect': return this.collect(s)
      case 'obtain': return obtain(this, s)
      case 'supply': return supply(this, s)
      case 'craft': return this.craft(s)
      case 'make': case 'prepare': return this.produce(s)
      case 'take': case 'store': case 'smelt': return this.station(s)
      case 'tend': return this.tend()
      case 'command': runCommand(b, this.cfg, s.text, this.job.admin); return '指令已发送，执行结果以服务器为准'
      case 'enter': return enter(this, s, entityOf)
      case 'exit': return exit(this, s, entityOf)
      case 'organize': return organize(this)
      case 'bedspawn': return bedSpawn(this, s)
      case 'sleep': {
        const bed = await findBed(this, s)
        ensure(bed, '附近没有床')
        const head = verifyBed(b, bed)
        await this.walk(new G.GoalNear(...tuple(head.position), 2))
        const target = await this.reach(bed)
        this.check()
        ensure(verifyBed(b, target).position.equals(head.position), '床已变化，请重新指定')
        await this.wait(b.sleep(target))
        return '已尝试入睡'
      }
      case 'wake': await this.wait(b.wake()); return '起床了'
      case 'eat': {
        const item = food(b)
        ensure(b.food < 20 && item, '饱食度已满，或缺少安全食物')
        await this.equip(item.name)
        await this.wait(b.consume())
        return '吃了 ' + item.name
      }
      case 'gear': return this.gear()
      case 'equip': {
        const armor = { helmet: 'head', chestplate: 'torso', leggings: 'legs', boots: 'feet', elytra: 'torso', shield: 'off-hand' }
        await this.equip(s.item, armor[s.item.split('_').at(-1)] || 'hand')
        return '已装备 ' + s.item
      }
      case 'activate': {
        const block = b.blockAt(new Vec3(...s.pos))
        ensure(block && /(?:_door|_trapdoor|_fence_gate|_button|lever|note_block|bell)$/.test(block.name), '只接受门、开关、钟和音符盒')
        const target = await this.reach(block)
        this.check()
        await this.wait(b.activateBlock(target))
        return '已交互 ' + block.name
      }
      case 'use': {
        ensure(!FORBIDDEN.test(s.item) && !/bucket|flint_and_steel|bow|trident|potion|pearl|firework|charge|crystal|spawn_egg/.test(s.item), '此物品不允许自动使用')
        await this.equip(s.item)
        this.check()
        b.activateItem()
        await this.wait(sleep(900))
        b.deactivateItem()
        return '已使用 ' + s.item
      }
      case 'pickup': case 'ride': case 'interact': {
        const e = b.nearestEntity(e => e.type !== 'player' && (s.op === 'ride' ? /boat$|minecart$|^horse$/.test(e.name) :
          s.op === 'pickup' ? e.name === 'item' : /^(villager|wandering_trader|allay)$/.test(e.name)))
        ensure(e && b.entity.position.distanceTo(e.position) <= 20, '附近没有可交互的目标')
        await this.walk(new G.GoalNear(...tuple(e.position), s.op === 'pickup' ? 0 : 2))
        if (s.op === 'pickup') return '已靠近掉落物，拾取结果请查看背包'
        ensure(e.isValid && b.entity.position.distanceTo(e.position) <= 3, '目标已移动')
        if (s.op === 'ride') b.mount(e)
        else await this.wait(b.activateEntity(e))
        return '已尝试与 ' + e.name + ' 交互'
      }
      case 'dismount': ensure(b.vehicle, '未在载具上'); b.dismount(); return '已尝试离开载具'
      case 'fish': {
        const pond = await this.findVisible(['water'], 9)
        ensure(pond, '附近没有找到水面')
        await this.equip('fishing_rod')
        await this.wait(b.lookAt(pond.position.offset(0.5, 0.4, 0.5), true))
        await this.wait(b.fish(), 68000)
        return '收竿了'
      }
      case 'retreat': return this.owner.retreat(this)
      case 'attack': case 'clear': case 'hunt': return this.owner.fight(this, s)
      case 'dance': {
        for (let i = 0; i < 6; i++) {
          this.check()
          b.setControlState('sneak', i % 2 === 0)
          await this.wait(b.look(b.entity.yaw + 0.65, i % 2 ? -0.2 : 0.15, true))
          await this.wait(sleep(230))
        }
        return '跳完了'
      }
      default: throw new Error('未知动作 ' + s.op)
    }
  }
}
module.exports = { Skills, inventory, query, food, tuple, sleep }
