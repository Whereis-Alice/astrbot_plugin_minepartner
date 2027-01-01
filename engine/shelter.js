'use strict'

const { Vec3 } = require('vec3')
const { goals: G } = require('mineflayer-pathfinder')
const { DANGER, checkPoint, ensure, visible } = require('./safety')
const { terrainAt } = require('./terrain')
const { standable } = require('./exploration')
const { pair, doorway, isDoor } = require('./doors')
const { inspect } = require('./perception')

function covered (at, p) {
  for (let y = 2; y <= 8; y++) {
    const block = at(p.x, p.y + y, p.z)
    if (!block || block.name.endsWith('_leaves')) return false
    if (block.boundingBox === 'block') return !DANGER.has(block.name)
  }
  return false
}

function indoors (at, p) {
  return !isDoor(at(p.x, p.y, p.z)?.name) && covered(at, p)
}

// Proximity alone cannot finish a follow through a wall or on the outside of an open door.
function separation (bot, target) {
  const from = bot.entity.position
  const to = target.position
  const distance = from.distanceTo(to)
  if (distance > 12 || !bot.blockAt || !bot.world?.raycast) return ''
  const at = terrainAt(bot)
  const dest = to.floored()
  const underRoof = covered(at, dest)
  if (underRoof && !covered(at, from.floored())) return 'room'
  const n = Math.max(1, Math.ceil(distance * 3))
  const delta = to.minus(from).scaled(1 / n)
  for (let i = 0; i < n; i++) {
    const pt = from.plus(delta.scaled(i)).floored()
    if (!pt.equals(dest) && isDoor(at(pt.x, pt.y, pt.z)?.name)) return 'room'
  }
  return visible(bot, target) ? '' : underRoof ? 'room' : 'obstacle'
}

function separated (bot, target) {
  return Boolean(separation(bot, target))
}

function score (at, door, axis) {
  const inside = door.plus(axis)
  if (!standable(at, inside) || !covered(at, inside)) return -1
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
  const here = bot.entity.position.floored()
  const already = side * projection > 0.5 && indoors(at, here) &&
    !!inspect(bot, p.plus(axis.scaled(side)).offset(0, -1, 0))
  return { p, inside: p.plus(axis.scaled(side)), already }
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
  const deadline = Date.now() + 90000
  // A dynamic follow can stop outside when the other player is within normal follow range.
  // Wait for both positions under cover, with no intervening wall or door, before continuing.
  let moving, last = 0
  while (Date.now() < deadline) {
    skills.check()
    const target = getPlayer(bot, step.player, step.uuid)
    const dest = target.position.floored()
    const here = bot.entity.position.floored()
    checkPoint(bot, skills.cfg, [dest.x, dest.y, dest.z])
    const crossing = separated(bot, target)
    const together = !crossing && bot.entity.position.distanceTo(target.position) <= 3
    if (together) {
      if (moving) bot.pathfinder.setGoal(null)
      moving = null
      const at = terrainAt(bot)
      if (indoors(at, here) && indoors(at, dest)) {
        skills.job.proof = { op: 'enter', inside: [here.x, here.y, here.z], player: step.player }
        return '已跟着你进屋'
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
  throw new Error('还没能一起进屋，后续动作未执行')
}

function findEntry (skills, step) {
  const bot = skills.bot
  let plan
  if (step.pos) {
    const door = bot.blockAt(new Vec3(...step.pos))
    ensure(door && (!step.item || door.name === step.item), '入口已变化，请重新指向门')
    plan = entry(bot, door, true)
  } else {
    const ids = Object.values(bot.registry.blocksByName).filter(b => isDoor(b.name)).map(b => b.id)
    for (const p of bot.findBlocks({ matching: ids, maxDistance: Math.min(24, skills.cfg.max_range), count: 80 })) {
      const door = inspect(bot, p)
      if (!door) continue
      plan = entry(bot, door, false)
      if (plan) break
    }
    if (!plan) {
      const gap = doorway(bot, skills.cfg)
      if (gap) plan = chooseSide(bot, gap.p, gap.axis, false)
    }
  }
  return plan
}

async function enter (skills, step, getPlayer) {
  if (step.player) return accompany(skills, step, getPlayer)
  const plan = findEntry(skills, step)
  ensure(plan, '附近没有能确认通向室内的入口')
  return walkInside(skills, plan)
}

async function walkInside (skills, plan) {
  const bot = skills.bot
  if (plan.already) {
    const here = bot.entity.position.floored()
    skills.job.proof = { op: 'enter', inside: [here.x, here.y, here.z] }
    return '已经在屋内'
  }
  const { x, y, z } = plan.inside
  checkPoint(bot, skills.cfg, [x, y, z])
  await skills.walk(new G.GoalBlock(x, y, z))
  skills.check()
  if (plan.material) ensure(bot.blockAt(plan.p)?.name === plan.material, '入口已变化，请重新指向门')
  ensure(bot.entity.position.floored().equals(plan.inside) && covered(terrainAt(bot), plan.inside), '未确认已进入屋内')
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
  // Do not look through walls. If we're outside, try a visible entrance before roaming farther.
  if (!skills.job.autonomous && !indoors(terrainAt(bot), bot.entity.position.floored())) {
    const ids = names.map(n => bot.registry.blocksByName[n].id)
    for (const p of bot.findBlocks({ matching: ids, maxDistance: Math.min(24, skills.cfg.max_range), count: 128 })) {
      const block = inspect(bot, p)
      if (block && usable(block)) return block
    }
    const plan = findEntry(skills, {})
    if (plan && !plan.already) {
      await walkInside(skills, plan)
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

module.exports = { enter, findBed, bedSpawn, verifyBed, entry, chooseSide, separated, separation, covered }
