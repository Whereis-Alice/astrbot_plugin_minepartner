'use strict'

const { Vec3 } = require('vec3')
const { goals: G } = require('mineflayer-pathfinder')
const { DANGER, checkPoint, ensure, visible } = require('./safety')
const { terrainAt } = require('./terrain')
const { standable } = require('./exploration')
const { pair, frameAt, isDoor } = require('./doors')
const { inspect } = require('./perception')

const sides = [new Vec3(0, 0, 1), new Vec3(0, 0, -1), new Vec3(1, 0, 0), new Vec3(-1, 0, 0)]
const partial = /^(?:dirt_path|grass_path|farmland|.+_slab|.+_stairs)$/
const threshold = name => isDoor(name) || name?.endsWith('_fence_gate')

function feet (bot, position = bot.entity.position) {
  const p = position.floored()
  if (position.y - p.y < 0.49 || !bot.blockAt) return p
  return partial.test(bot.blockAt(p, false)?.name) ? p.offset(0, 1, 0) : p
}

function walkable (at, p) {
  const floor = at(p.x, p.y - 1, p.z)
  if (!partial.test(floor?.name)) return standable(at, p)
  if (String(floor.getProperties?.().waterlogged) === 'true') return false
  return [0, 1].every(y => {
    const b = at(p.x, p.y + y, p.z)
    return b?.boundingBox === 'empty' && !DANGER.has(b.name) && !/water|cobweb|bubble_column/.test(b.name)
  })
}

function landing (at, p) {
  for (const y of [0, -1, 1]) {
    const q = p.offset(0, y, 0)
    if (walkable(at, q)) return q
  }
}

function covered (at, p) {
  for (let y = 2; y <= 16; y++) {
    const block = at(p.x, p.y + y, p.z)
    if (!block || block.name.endsWith('_leaves')) return false
    if (block.boundingBox === 'block') return !DANGER.has(block.name)
  }
  return false
}

function indoors (at, p) {
  return !threshold(at(p.x, p.y, p.z)?.name) && covered(at, p)
}

function outside (at, p) {
  if (!walkable(at, p) || threshold(at(p.x, p.y, p.z)?.name) || covered(at, p)) return false
  for (const axis of [0, 2]) {
    let span = 1
    for (const d of [sides[axis], sides[axis + 1]]) {
      let q = p
      while (span < 4) {
        q = landing(at, q.plus(d))
        if (!q || threshold(at(q.x, q.y, q.z)?.name) || covered(at, q)) break
        if (++span === 4) return true
      }
    }
  }
  return false
}

class GoalRoom extends G.Goal {
  constructor (bot, origin, radius, skip, enter) {
    super()
    this.enter = enter
    this.at = terrainAt(bot)
    this.origin = origin
    this.radius = radius
    this.skip = skip
  }

  isEnd (node) {
    const p = new Vec3(node.x, node.y, node.z)
    return this.origin.distanceTo(p) <= this.radius && !this.skip.has(p.toString()) &&
      (this.enter ? insideLanding(this.at, p) : outside(this.at, p))
  }
}

// Proximity alone cannot finish a follow through a wall or on the outside of an open door.
function separation (bot, target) {
  const from = bot.entity.position
  const to = target.position
  const distance = from.distanceTo(to)
  if (!bot.blockAt || !bot.world?.raycast) return ''
  const at = terrainAt(bot)
  const dest = feet(bot, to)
  const underRoof = covered(at, dest)
  const here = feet(bot, from)
  if (underRoof !== covered(at, here) || threshold(at(here.x, here.y, here.z)?.name)) return 'room'
  if (distance > 12) return underRoof && !visible(bot, target) ? 'room' : ''
  const n = Math.max(1, Math.ceil(distance * 3))
  const delta = to.minus(from).scaled(1 / n)
  for (let i = 0; i < n; i++) {
    const pt = from.plus(delta.scaled(i)).floored()
    if (!pt.equals(dest) && (threshold(at(pt.x, pt.y, pt.z)?.name) || threshold(at(pt.x, pt.y + 1, pt.z)?.name))) return 'room'
  }
  return visible(bot, target) ? '' : underRoof ? 'room' : 'obstacle'
}

function separated (bot, target) {
  return Boolean(separation(bot, target))
}

function score (at, door, axis) {
  const inside = landing(at, door.plus(axis))
  if (!inside || !covered(at, inside)) return -1
  let value = 1
  for (let i = 2; i <= 4; i++) {
    const p = door.plus(axis.scaled(i))
    const block = at(p.x, p.y, p.z)
    if (!block) return -1
    if (block.boundingBox !== 'empty') {
      if (!DANGER.has(block.name)) value += 2
      break
    }
    if (covered(at, p)) value += 2
  }
  for (const d of [-1, 1]) {
    const p = inside.offset(axis.z * d, 0, axis.x * d)
    if (covered(at, p) || at(p.x, p.y, p.z)?.boundingBox === 'block') value++
  }
  return value
}

function chooseSide (bot, p, axis, pointed) {
  const at = terrainAt(bot)
  const positive = score(at, p, axis)
  const negative = score(at, p, axis.scaled(-1))
  if (Math.max(positive, negative) < 1) return
  const projection = bot.entity.position.minus(p.offset(0.5, 0, 0.5)).dot(axis)
  if (positive === negative && (!pointed || Math.abs(projection) < 0.1)) return
  const side = positive === negative ? -Math.sign(projection) : positive > negative ? 1 : -1
  const here = feet(bot)
  const already = side * projection > 0.5 && indoors(at, here) &&
    !!inspect(bot, p.plus(axis.scaled(side)).offset(0, -1, 0))
  return { p, inside: landing(at, p.plus(axis.scaled(side))), already }
}

// Check the actual inside landing next to a passage on the reachable frontier.
function insideLanding (at, p) {
  if (!walkable(at, p) || !indoors(at, p)) return false
  for (const d of sides) {
    const inward = d.scaled(-1)
    for (const dy of [0, 1, -1]) {
      const base = p.plus(d).offset(0, dy, 0)
      const lower = at(base.x, base.y, base.z)
      if (threshold(lower?.name)) {
        const props = lower.getProperties()
        if (['east', 'west'].includes(props.facing) !== !!d.x) continue
        const high = at(base.x, base.y + 1, base.z)
        if (isDoor(lower.name)) {
          if (lower.name === 'iron_door' && String(props.open) !== 'true') continue
          if (props.half !== 'lower' || high?.name !== lower.name || high.getProperties().half !== 'upper' ||
            ['facing', 'hinge', 'open'].some(k => props[k] !== high.getProperties()[k])) continue
        } else if (high?.boundingBox !== 'empty') continue
      } else if (dy || !frameAt(base, at, d)) continue
      if (!landing(at, base.plus(inward))?.equals(p) || !landing(at, base.plus(d))) continue
      const inner = score(at, base, inward)
      if (inner > 0 && inner > score(at, base, d)) return true
    }
  }
  return false
}

function entry (bot, door, pointed) {
  const base = pair(bot, door)
  if (!base) return
  const { facing, open } = base.getProperties()
  if (base.name === 'iron_door' && open !== true && open !== 'true') return
  const axis = facing === 'north' || facing === 'south' ? new Vec3(0, 0, 1) : new Vec3(1, 0, 0)
  const chosen = chooseSide(bot, base.position, axis, pointed)
  if (chosen) return { ...chosen, material: base.name }
}

async function accompany (skills, step, getPlayer) {
  const bot = skills.bot
  const out = step.op === 'exit'
  const reached = out ? outside : indoors
  const deadline = Date.now() + 90000
  // A dynamic follow can stop outside when the other player is within normal follow range.
  // Wait for both positions on the requested side, with no intervening wall or door.
  let moving, last = 0
  while (Date.now() < deadline) {
    skills.check()
    const target = getPlayer(bot, step.player, step.uuid)
    const dest = feet(bot, target.position)
    const here = feet(bot)
    checkPoint(bot, skills.cfg, [dest.x, dest.y, dest.z])
    const crossing = separated(bot, target)
    const together = !crossing && bot.entity.position.distanceTo(target.position) <= 3
    if (together) {
      if (moving) bot.pathfinder.setGoal(null)
      moving = null
      const at = terrainAt(bot)
      if (reached(at, here) && reached(at, dest)) {
        skills.job.proof = { op: step.op, [out ? 'outside' : 'inside']: [here.x, here.y, here.z], player: step.player }
        return out ? '已跟着你出屋' : '已跟着你进屋'
      }
    } else {
      const range = crossing ? 0 : 2
      if (moving?.target !== target || moving?.range !== range || !bot.pathfinder.goal || Date.now() - last > 3500) {
        bot.pathfinder.setGoal(new G.GoalFollow(target, range), true)
        moving = { target, range }
        last = Date.now()
      }
    }
    await skills.wait(bot.waitForTicks(4))
  }
  throw new Error(out ? '还没能一起出屋，后续动作未执行' : '还没能一起进屋，后续动作未执行')
}

// Use the pathfinder's own neighbour and protection checks. Unlike goto(), keep
// advancing a partial zero-heuristic search even when it has no best path yet.
async function findExit (skills, skip, enter = false) {
  const { bot, cfg } = skills
  const start = bot.entity.position.clone()
  const radius = Math.min(cfg.max_range, 48)
  const goal = new GoalRoom(bot, feet(bot), radius, skip, enter)
  const missing = enter ? '附近没有能确认通向室内的入口' : '没有找到通向室外的安全出口'
  const moves = bot.pathfinder.movements
  ensure(moves && !moves.canDig && !moves.scafoldingBlocks.length, missing)
  const search = bot.pathfinder.getPathFromTo(moves, start, goal, {
    optimizePath: false, searchRadius: cfg.max_range, tickTimeout: 12, timeout: 4000
  })
  for (const { result } of search) {
    skills.check()
    if (result.status === 'success') {
      const end = result.path.at(-1)
      return end ? new Vec3(end.x, end.y, end.z) : feet(bot)
    }
    if (result.status !== 'partial') break
    await skills.wait(bot.waitForTicks(1))
    goal.at = terrainAt(bot)
  }
  throw new Error(missing)
}

async function exit (skills, step, getPlayer) {
  if (step.player) return accompany(skills, step, getPlayer)
  const { bot, cfg } = skills
  let excluded
  if (step.pos) {
    const block = bot.blockAt(new Vec3(...step.pos))
    const base = block && pair(bot, block)
    ensure(base && (!step.item || base.name === step.item), '入口已变化，请重新指向门')
    const { facing, open } = base.getProperties()
    ensure(base.name !== 'iron_door' || open === true || open === 'true', '门不完整或不能徒手打开')
    const axis = ['north', 'south'].includes(facing) ? new Vec3(0, 0, 1) : new Vec3(1, 0, 0)
    const p = base.position
    const side = bot.entity.position.minus(p.offset(0.5, 0, 0.5)).dot(axis)
    ensure(Math.abs(side) >= 0.1, '请站到门的一侧再指定出口')
    const at = terrainAt(bot)
    const spot = landing(at, p.minus(axis.scaled(Math.sign(side))))
    ensure(spot, '门外没有可安全站立的位置')
    checkPoint(bot, cfg, [spot.x, spot.y, spot.z])
    await skills.walk(new G.GoalBlock(p.x, p.y, p.z))
    skills.check()
    ensure(pair(bot, bot.blockAt(p))?.name === base.name, '入口已变化，请重新指向门')
    ensure(feet(bot).equals(p), '未确认到达指定的门')
    await skills.walk(new G.GoalBlock(spot.x, spot.y, spot.z))
    ensure(feet(bot).equals(spot), '未确认走过指定的门')
    excluded = p
  }
  const skip = new Set()
  const moves = skills.owner.buildMoves
  const old = bot.pathfinder.movements
  if (excluded) {
    const avoid = Object.assign(Object.create(moves), {
      exclusionAreasStep: [...moves.exclusionAreasStep, b => b.position.equals(excluded) ? 100 : 0]
    })
    bot.pathfinder.setMovements(avoid)
  }
  try {
    for (let tries = 0; tries < 3; tries++) {
      skills.check()
      const here = feet(bot)
      if (outside(terrainAt(bot), here)) {
        skills.job.proof = { op: 'exit', outside: [here.x, here.y, here.z] }
        return '已到室外'
      }
      const q = await findExit(skills, skip)
      checkPoint(bot, cfg, [q.x, q.y, q.z])
      try { await skills.walk(new G.GoalBlock(q.x, q.y, q.z)) } catch (err) {
        skills.check()
        if (tries === 2) throw err
      }
      skip.add(q.toString())
    }
    const here = feet(bot)
    ensure(outside(terrainAt(bot), here), '未确认已到达室外')
    skills.job.proof = { op: 'exit', outside: [here.x, here.y, here.z] }
    return '已到室外'
  } finally {
    if (excluded && skills.owner.job === skills.job) bot.pathfinder.setMovements(old)
  }
}

async function enter (skills, step, getPlayer) {
  if (step.player) return accompany(skills, step, getPlayer)
  const { bot, cfg } = skills
  if (step.pos) {
    const door = bot.blockAt(new Vec3(...step.pos))
    ensure(door && (!step.item || door.name === step.item), '入口已变化，请重新指向门')
    const plan = entry(bot, door, true)
    ensure(plan, '附近没有能确认通向室内的入口')
    return walkInside(skills, plan)
  }
  const skip = new Set()
  for (let tries = 0; tries < 3; tries++) {
    skills.check()
    const p = await findExit(skills, skip, true)
    checkPoint(bot, cfg, [p.x, p.y, p.z])
    try {
      if (!feet(bot).equals(p)) await skills.walk(new G.GoalBlock(p.x, p.y, p.z))
      skills.check()
      if (feet(bot).equals(p) && insideLanding(terrainAt(bot), p)) {
        skills.job.proof = { op: 'enter', inside: [p.x, p.y, p.z] }
        return '已进屋'
      }
    } catch (error) {
      skills.check()
      if (tries === 2) throw error
    }
    skip.add(p.toString())
  }
  throw new Error('未确认已进入屋内')
}

async function walkInside (skills, plan) {
  const bot = skills.bot
  if (plan.already) {
    const here = feet(bot)
    skills.job.proof = { op: 'enter', inside: [here.x, here.y, here.z] }
    return '已经在屋内'
  }
  const { x, y, z } = plan.inside
  checkPoint(bot, skills.cfg, [x, y, z])
  await skills.walk(new G.GoalBlock(plan.p.x, plan.p.y, plan.p.z))
  skills.check()
  ensure(feet(bot).equals(plan.p) && pair(bot, bot.blockAt(plan.p))?.name === plan.material, '入口已变化，请重新指向门')
  await skills.walk(new G.GoalBlock(x, y, z))
  skills.check()
  if (plan.material) ensure(bot.blockAt(plan.p)?.name === plan.material, '入口已变化，请重新指向门')
  ensure(feet(bot).equals(plan.inside) && indoors(terrainAt(bot), plan.inside), '未确认已进入屋内')
  skills.job.proof = { op: 'enter', inside: [x, y, z] }
  return '已进屋'
}

function verifyBed (bot, block, expected) {
  ensure(['overworld', 'minecraft:overworld'].includes(bot.game.dimension), '只在主世界使用床')
  ensure(block && bot.isABed(block) && (!expected || expected === block.name), '床已变化，请重新指定')
  const part = bot.parseBedMetadata(block)
  const other = bot.blockAt(block.position.plus(part.headOffset.scaled(part.part ? -1 : 1)))
  ensure(other?.name === block.name, '目标不是完整的床')
  const pair = bot.parseBedMetadata(other)
  ensure(part.facing === pair.facing && part.part !== pair.part, '目标不是完整的床')
  ensure(!part.occupied && !pair.occupied, '床已经被占用')
  return part.part ? block : other
}

async function findBed (skills, step) {
  const bot = skills.bot
  ensure(['overworld', 'minecraft:overworld'].includes(bot.game.dimension), '只在主世界使用床')
  if (step.pos) return bot.blockAt(new Vec3(...step.pos))
  const names = Object.keys(bot.registry.blocksByName).filter(n => n.endsWith('_bed'))
  const usable = block => {
    try { return !!verifyBed(bot, block) } catch { return false }
  }
  // Do not look through walls. Try a reachable indoor landing before exploring farther.
  if (!skills.job.autonomous && !indoors(terrainAt(bot), feet(bot))) {
    const ids = names.map(n => bot.registry.blocksByName[n].id)
    for (const p of bot.findBlocks({ matching: ids, maxDistance: Math.min(24, skills.cfg.max_range), count: 128 })) {
      const block = inspect(bot, p)
      if (block && usable(block)) return block
    }
    try {
      await enter(skills, {})
    } catch (error) {
      skills.check()
      if (error.message !== '附近没有能确认通向室内的入口') throw error
    } finally {
      skills.job.proof = null
    }
  }
  return skills.findVisible(names, 24, usable)
}

async function bedSpawn (skills, step) {
  const bot = skills.bot
  const bed = await findBed(skills, step)
  ensure(bed, '附近没有床')
  const head = verifyBed(bot, bed, step.item)
  await skills.walk(new G.GoalNear(head.position.x, head.position.y, head.position.z, 2))
  const target = await skills.reach(bed)
  skills.check()
  const current = verifyBed(bot, target, step.item)
  ensure(current.position.equals(head.position) && inspect(bot, target.position), '床已变化，请重新指定')
  // Only a server-side, translatable system notification is evidence. Never trust player text.
  let confirm, timer
  const answer = new Promise(resolve => { confirm = resolve })
  function message (msg, kind, sender) {
    if (sender == null && ['system', 'game_info'].includes(kind) &&
        (msg?.translate ?? msg?.json?.translate) === 'block.minecraft.set_spawn') confirm(true)
  }
  bot.on('message', message)
  try {
    await skills.wait(bot.activateBlock(target))
    timer = setTimeout(() => confirm(false), 2600)
    const confirmed = await skills.wait(answer, 3100)
    if (confirmed && !bot.isSleeping) await skills.wait(bot.waitForTicks(5), 1600)
    if (bot.isSleeping) {
      await skills.wait(bot.wake())
      for (let i = 0; i < 10 && bot.isSleeping; i++) await skills.wait(bot.waitForTicks(3), 1400)
    }
    ensure(confirmed, '未收到重生点确认，可能已设置或被服务器拒绝')
    ensure(!bot.isSleeping, '已设置重生点，但尚未确认起床')
    skills.job.proof = { op: 'bedspawn', confirmed: true }
    return '已设置重生点'
  } finally {
    clearTimeout(timer)
    bot.off('message', message)
  }
}

module.exports = { enter, exit, findBed, bedSpawn, verifyBed, entry, chooseSide, separated, separation, covered, indoors, outside, findExit, feet }
