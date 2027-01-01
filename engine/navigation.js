'use strict'

const { Movements, pathfinder } = require('mineflayer-pathfinder')
const { Vec3 } = require('vec3')
const { AIR, DANGER, SENSITIVE, clearRay, eyeOf, ensure } = require('./safety')
const { harvestTool, liveMiningTime } = require('./equipment')
const { reserved } = require('./products')
const { canClear, canScaffold, cheap, digRisk, isOrdinary, recordPlacement, terrainAt } = require('./terrain')

const entrance = /(?:^|_)(?:door|fence_gate)$/
const protectedDoor = /(?:^|_)(?:door|trapdoor|fence_gate)$/
const isOpen = props => props?.open === true || props?.open === 'true'
const keyOf = p => p.x + ',' + p.y + ',' + p.z
const alongX = facing => facing === 'east' || facing === 'west'
const liveRoutes = new WeakMap()
const dangerNames = {
  magma_block: '岩浆块', lava: '熔岩', cactus: '仙人掌', fire: '火焰', soul_fire: '灵魂火',
  campfire: '营火', soul_campfire: '灵魂营火', sweet_berry_bush: '甜浆果丛', powder_snow: '细雪', wither_rose: '凋灵玫瑰'
}

// Pathfinder 2.4.5 only handles gates, consumes a scaffolding slot to use one,
// and aims for the top of door collision shapes. Keep the API and the A* solver,
// but model both halves as a single level passage and operate it on the live route.
class SafeMovements extends Movements {
  constructor (bot) {
    super(bot)
    this.blockedDoors = new Map()
    this.hazards = new Set()
    this.spared = new Map()
    this.scafoldingBlocks = cheap.map(n => bot.registry.itemsByName[n]?.id).filter(Boolean)
    this.digCost = 3
    this.placeCost = 8
    this.canOpenDoors = false // never queue the native useOne placement
    for (const block of bot.registry.blocksArray) {
      if (DANGER.has(block.name)) this.blocksToAvoid.add(block.id)
      if (protectedDoor.test(block.name) || DANGER.has(block.name)) this.blocksCantBreak.add(block.id)
    }
  }

  countScaffoldingItems () {
    return this.bot.inventory.items().reduce((sum, i) =>
      sum + (this.scafoldingBlocks.includes(i.type) && isOrdinary(i) && !reserved(this.bot, i) ? i.count : 0), 0)
  }

  getScaffoldingItem () {
    const items = this.bot.inventory.items()
    for (const id of this.scafoldingBlocks) {
      const stack = items.find(i => i.type === id && isOrdinary(i) && !reserved(this.bot, i))
      if (stack) return stack
    }
    return null
  }

  clearCollisionIndex () {
    super.clearCollisionIndex()
    this.hazards?.clear()
    this.spared?.clear()
  }

  getBlock (pos, dx, dy, dz) {
    const block = super.getBlock(pos, dx, dy, dz)
    if (!block.position) return block
    if (entrance.test(block.name)) {
      const props = block.getProperties()
      const base = props.half === 'upper' ? block.position.offset(0, -1, 0) : block.position
      const blocked = (this.blockedDoors.get(keyOf(base)) || 0) > Date.now()
      block.safe = isOpen(props) || (block.name !== 'iron_door' && !blocked)
      block.physical = block.replaceable = block.openable = false
      block.height = block.position.y
    }
    return block
  }

  safeToBreak (block) {
    if (!this.canDig || !block?.position || this.blocksCantBreak.has(block.type)) return false
    if (!canClear(this.bot, block, this.at, why => {
      if (!this.spared.has(why)) this.spared.set(why, block.name)
    })) return false
    const above = this.bot.blockAt(block.position.offset(0, 1, 0), false)
    if (!above || SENSITIVE.test(above.name) || DANGER.has(above.name)) return false
    return super.safeToBreak(block)
  }

  getNeighbors (node) {
    // Only cache during this expansion. A door or lava flow can change on the next tick.
    const at = this.at = terrainAt(this.bot)
    this.toolCache = new Map()
    try {
      return super.getNeighbors(node).filter(move => this.permitted(node, move, at))
    } finally { this.at = this.toolCache = undefined }
  }

  permitted (from, to, at) {
    const dx = to.x - from.x, dz = to.z - from.z
    const floor = Math.min(from.y, to.y) - 1
    const top = Math.max(from.y, to.y) + 1
    const straight = Math.abs(dx) + Math.abs(dz) === 1 && Math.abs(to.y - from.y) <= 1
    const start = at(from.x, from.y, from.z)
    if (entrance.test(start?.name) && (!straight || alongX(start.getProperties().facing) !== !!dx)) return false
    const safeColumn = (x, z, end) => {
      for (let y = floor; y <= top; y++) {
        const b = at(x, y, z)
        if (!b) return false
        if (DANGER.has(b.name)) {
          if (b.position.distanceTo(this.bot.entity.position) < 4) this.hazards.add(b.name)
          return false
        }
        if (!entrance.test(b.name)) continue
        if (!straight || !end || y < to.y || to.toBreak.length || to.toPlace.length) return false
        const props = b.getProperties()
        if (alongX(props.facing) !== !!dx) return false
        if (y === to.y) {
          if (props.half === 'upper') return false
          if (props.half === 'lower') {
            const head = at(x, y + 1, z)
            if (head?.name !== b.name || head.getProperties().half !== 'upper' ||
              head.getProperties().facing !== props.facing || isOpen(head.getProperties()) !== isOpen(props)) return false
          }
          to.passage = new Vec3(x, y, z)
          if (!isOpen(props)) to.cost += 0.35
        } else if (!to.passage || !props.half) return false
      }
      return true
    }
    // Check the actual support, the full landing shaft and both corners cut by
    // a player-sized body. Never jump over or build a bridge directly into lava.
    if (!safeColumn(to.x, to.z, true)) return false
    if (dx && dz && (!safeColumn(from.x, to.z, false) || !safeColumn(to.x, from.z, false))) return false
    if (to.parkour) {
      for (let i = 1; i < Math.max(Math.abs(dx), Math.abs(dz)); i++) {
        const x = from.x + Math.sign(dx) * i, z = from.z + Math.sign(dz) * i
        if (!safeColumn(x, z, false)) return false
        for (let y = floor - 1; y >= floor - this.maxDropDown; --y) {
          const b = at(x, y, z)
          if (!b || DANGER.has(b.name)) return false
          if (b.boundingBox === 'block') break
        }
      }
    }
    if (to.toPlace.length && !this.scafoldingBlocks.length) return false
    for (const p of to.toPlace) {
      const ref = at(p.x, p.y, p.z)
      const dest = at(p.x + p.dx, p.y + p.dy, p.z + p.dz)
      // A* also evaluates the second step of a bridge before the first exists.
      if (!canScaffold(this.bot, ref, dest, at, AIR.has(ref?.name))) return false
    }
    // Bias towards a walkable detour even for instant breaks in creative mode.
    to.cost += to.toBreak.length * 5
    return true
  }
}

// Mineflayer-pathfinder can equip a tool asynchronously after A* finishes.
// Re-read the live tile here. Install these guards only on the pathfinder's
// view of the bot, so an explicit dig/placement never changes route privileges.
function travelPlugin (bot) {
  const edits = {
    setControlState (name, pressed) {
      // Mineflayer sends an entity_action packet synchronously. Veto sprint
      // before that call, so the route watcher never has to undo a start
      // every tick while hungry, braking or crossing a doorway.
      if (name === 'sprint' && pressed) pressed = safeSprint(bot, liveRoutes.get(bot))
      bot.setControlState(name, pressed)
    },
    async dig (block, ...args) {
      const pf = bot.pathfinder
      const live = bot.blockAt(block.position, false)
      ensure(pf.goal && pf.isMining() && live && live.stateId === block.stateId &&
        pf.movements instanceof SafeMovements && pf.movements.safeToBreak(live), '目标方块已变化')
      const risk = digRisk(bot, live)
      ensure(!risk, risk)
      ensure(!reserved(bot, bot.heldItem), '手中物品正在等待交付')
      bot.emit('minepartnerRouteEdit', '寻路破障 · ' + live.name)
      return bot.dig(live, ...args)
    },
    async placeBlock (ref, face, ...args) {
      const pf = bot.pathfinder
      const stack = bot.heldItem
      const dest = ref.position.plus(face)
      const live = bot.blockAt(ref.position, false)
      ensure(pf.goal && pf.isBuilding() && pf.movements instanceof SafeMovements &&
        isOrdinary(stack) && !reserved(bot, stack) && pf.movements.scafoldingBlocks.includes(stack.type) &&
        live?.stateId === ref.stateId && canScaffold(bot, live, bot.blockAt(dest, false)), '放置前目标已变化')
      await bot.placeBlock(live, face, ...args)
      ensure(bot.blockAt(dest, false)?.name === stack.name, '服务端没有确认放置')
      recordPlacement(bot, dest, stack.name, true)
      bot.emit('minepartnerRouteEdit', '寻路垫脚 · ' + stack.name)
    }
  }
  pathfinder(new Proxy(bot, {
    get: (target, prop) => Object.hasOwn(edits, prop) ? edits[prop] : Reflect.get(target, prop)
  }))
  // Used by both A* cost estimation and live obstacle removal.
  bot.pathfinder.bestHarvestTool = block => {
    if (!block) return null
    const cache = bot.pathfinder.movements?.toolCache
    if (cache?.has(block.stateId)) return cache.get(block.stateId)
    const tool = harvestTool(bot, block, { travel: true })
    cache?.set(block.stateId, tool)
    return tool
  }
  bot.digTime = block => liveMiningTime(bot, block)
}

// Aim at the broad face that is actually visible from this side of the door.
function doorHit (bot, block) {
  const eye = eyeOf(bot)
  const axis = alongX(block.getProperties().facing) ? 'x' : 'z'
  const face = new Vec3(0, 0, 0)
  face[axis] = eye[axis] < block.position[axis] + 0.5 ? -1 : 1
  const shape = block.shapes[0]
  if (!shape) return null
  const cursor = new Vec3(0.5, 0.5, 0.5)
  cursor[axis] = shape[(axis === 'x' ? 0 : 2) + (face[axis] > 0 ? 3 : 0)]
  const aim = block.position.plus(cursor)
  if (eye.distanceTo(aim) > 4.2 || !clearRay(bot, aim, block.position)) return null
  return { block, face, cursor, aim }
}

function safeSprint (bot, route) {
  const e = bot.entity
  if (!e || !route?.length) return false
  if (bot.food <= 6 || bot.vehicle || bot.usingHeldItem || bot.controlState.sneak ||
    e.isInWater || e.isInLava || e.isCollidedHorizontally || e.effects?.[bot.registry?.effectsByName?.Blindness?.id]) return false
  if (route.slice(0, 2).some(step => step.passage || step.toBreak?.length || step.toPlace?.length)) return false
  // Preserve jumps calculated by pathfinder physics. Stopping in mid-air can cause a short landing.
  if (bot.controlState.jump || !e.onGround || route[0].parkour) return true
  const p = e.position
  const [a, b] = route
  if (!b || Math.abs(a.y - p.y) > 0.3 || Math.abs(b.y - a.y) > 0.3) return false
  const dx = b.x - a.x, dz = b.z - a.z
  if ((a.x - p.x) * dx + (a.z - p.z) * dz <= 0 || Math.abs((a.x - p.x) * dz - (a.z - p.z) * dx) > 0.32) return false
  for (const step of [a, b]) {
    const q = new Vec3(step.x, step.y, step.z).floored()
    const below = bot.blockAt(q.offset(0, -1, 0), false)
    if (below?.boundingBox !== 'block' || DANGER.has(below.name) || /ice$|slime_block/.test(below.name)) return false
    for (const sign of [-1, 1]) {
      const side = bot.blockAt(q.offset(Math.sign(dz) * sign, -1, -Math.sign(dx) * sign), false)
      if (side?.boundingBox !== 'block' || DANGER.has(side.name)) return false
    }
  }
  return true
}

function watchRoute (bot, notice) {
  let route = [], pending = null, lastClick = null
  const recent = new Map()
  const report = text => {
    const now = Date.now()
    if (now - (recent.get(text) || 0) < 5000) return
    recent.set(text, now)
    notice(text)
  }
  function reset () { route = []; pending = null; liveRoutes.delete(bot) }
  function update (result) {
    route = result.path // pathfinder shifts this array as waypoints are reached
    liveRoutes.set(bot, route)
    for (const step of route) {
      if (step.passage) step.update(step.passage.offset(0.5, 0, 0.5))
    }
    if (result.status === 'noPath') report('没有可用的安全路线')
    if (result.status === 'timeout') report('寻路超时')
    const saved = bot.pathfinder.movements.spared
    if (saved?.size) {
      for (const [why, where] of saved) report('建筑保护 · 跳过 ' + where + ' · ' + why)
      saved.clear()
    }
    for (const name of bot.pathfinder.movements.hazards) report('寻路已排除附近的' + dangerNames[name])
    bot.pathfinder.movements.hazards.clear()
  }
  function replan () {
    reset()
    bot.pathfinder.setMovements(bot.pathfinder.movements)
  }
  function avoidDoor (pos) {
    const blocked = bot.pathfinder.movements.blockedDoors
    const now = Date.now()
    for (const [key, until] of blocked) if (until <= now) blocked.delete(key)
    blocked.set(keyOf(pos), now + 15000)
    report('门未打开，可能受到保护，正在绕行')
    replan()
  }
  function door (pos) {
    const block = bot.blockAt(pos, false)
    if (!entrance.test(block?.name)) return replan()
    const props = block.getProperties()
    if (isOpen(props)) {
      if (lastClick?.pos.equals(pos)) {
        report('门已打开，继续通行')
        lastClick = null
      }
      pending = null
      return
    }
    bot.clearControlStates()
    if (block.name === 'iron_door') return replan()
    if (pending?.pos.equals(pos)) {
      if (Date.now() >= pending.until) avoidDoor(pos)
      return
    }
    // A moving player can reset GoalFollow between the click and the server's
    // acknowledgement. Do not let the new path toggle the same door back shut.
    if (lastClick?.pos.equals(pos) && lastClick.until > Date.now()) {
      pending = lastClick
      return
    }
    const upper = props.half === 'lower' && bot.blockAt(pos.offset(0, 1, 0), false)
    const hit = doorHit(bot, block) || (upper?.name === block.name && doorHit(bot, upper))
    if (!hit) return avoidDoor(pos)
    const request = pending = { pos, until: Date.now() + 2200 }
    // activateBlock resolving only confirms the click was sent. Wait for the
    // server's open property, including when a region plugin denies the use.
    void bot.lookAt(hit.aim, true).then(() => {
      if (pending !== request) return
      const live = bot.blockAt(pos, false)
      if (live?.name !== block.name || isOpen(live.getProperties())) return
      lastClick = request
      return bot.activateBlock(hit.block, hit.face, hit.cursor)
    }).catch(() => { if (pending === request) avoidDoor(pos) })
  }
  function tick () {
    if (!bot.pathfinder.goal || !route.length || !bot.entity) return
    const next = route[0]
    if (next.passage) door(next.passage)
    else pending = null
    if (!route.length) return
    if (bot.controlState.sprint && !safeSprint(bot, route)) bot.setControlState('sprint', false)
    if (bot.pathfinder.isMining() || bot.pathfinder.isBuilding()) return
    const p = bot.entity.position, v = bot.entity.velocity
    if (!bot.controlState.forward || !v || bot.entity.isInLava) return
    // A moving target, momentum at a turn or a late block update can invalidate
    // a planned step. Look ahead before the next physics tick. Do allow escape.
    const x = Math.floor(p.x + 2 * v.x), z = Math.floor(p.z + 2 * v.z)
    if (x === Math.floor(p.x) && z === Math.floor(p.z)) return
    for (let y = Math.floor(p.y) - 1; y <= Math.floor(p.y) + 1; ++y) {
      const b = bot.blockAt(new Vec3(x, y, z), false)
      if (!DANGER.has(b?.name)) continue
      report('前方有' + dangerNames[b.name] + '，正在绕行')
      replan()
      return
    }
  }
  const listeners = { minepartnerRouteEdit: report, path_update: update, path_reset: reset, goal_updated: reset, path_stop: reset, physicsTick: tick }
  for (const [name, fn] of Object.entries(listeners)) bot.on(name, fn)
  return () => {
    reset()
    for (const [name, fn] of Object.entries(listeners)) bot.off(name, fn)
  }
}

module.exports = { SafeMovements, travelPlugin, watchRoute, safeSprint }
