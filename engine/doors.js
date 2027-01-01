'use strict'

const { Vec3 } = require('vec3')
const { goals: G } = require('mineflayer-pathfinder')
const { AIR, DANGER, SENSITIVE, clearRay, eyeOf, ensure, checkPoint } = require('./safety')
const { builtByBot, intersects, recordPlacement, terrainAt } = require('./terrain')
const { inspect, findSeen } = require('./perception')
const { inventory, treeLogs } = require('./workshop')
const { expedition, search, standable } = require('./exploration')

const xyz = p => [p.x, p.y, p.z]
const up = new Vec3(0, 1, 0)
const axes = [new Vec3(1, 0, 0), new Vec3(0, 0, 1)]
const isDoor = name => typeof name === 'string' && name.endsWith('_door')
const wood = treeLogs.map(log => log.slice(0, -4)).concat(['bamboo', 'warped', 'crimson'])
const available = (bot, name) => isDoor(name) && !!bot.registry.blocksByName[name] && !!bot.registry.itemsByName[name]
const family = name => name.slice(0, -5)
function pair (bot, block) {
  if (!isDoor(block?.name)) return null
  const lo = block.getProperties().half === 'upper' ? bot.blockAt(block.position.minus(up), false) : block
  const hi = lo && bot.blockAt(lo.position.plus(up), false)
  return lo?.name === block.name && hi?.name === block.name &&
    lo.getProperties().half === 'lower' && hi.getProperties().half === 'upper' ? lo : null
}

// Resolve "in front of you" from the bot's own direction now, before any
// movement. A directly hit door wins. A narrow corridor also covers an open
// door whose rotated collision shape the centre ray would miss.
function frontDoor (bot, cfg, wanted) {
  const eye = eyeOf(bot)
  const { yaw, pitch = 0 } = bot.entity
  ensure(Number.isFinite(yaw) && Number.isFinite(pitch), '暂时看不清前方')
  const f = new Vec3(-Math.sin(yaw), 0, -Math.cos(yaw))
  const dir = f.scaled(Math.cos(pitch)).offset(0, Math.sin(pitch), 0)
  const range = Math.min(6, cfg.max_range)
  const ray = bot.world.raycast(eye, dir, range)
  let door = pair(bot, ray)
  if (door) ensure(inspect(bot, ray.position), '前面的门已被挡住')
  if (!door) {
    const ids = Object.values(bot.registry.blocksByName).filter(b => isDoor(b.name)).map(b => b.id)
    const nearby = []
    for (const p of bot.findBlocks({ matching: ids, maxDistance: range + 1, count: 48 })) {
      const block = bot.blockAt(p, false)
      if (block?.getProperties().half !== 'lower' || !pair(bot, block)) continue
      const delta = p.offset(0.5, 1, 0.5).minus(eye)
      const ahead = f.dot(delta)
      const side = Math.abs(f.x * delta.z - f.z * delta.x)
      if (ahead <= 0 || ahead > range || side > 0.72 || Math.abs(delta.y) > 1.8 ||
          (!inspect(bot, p) && !inspect(bot, p.plus(up)))) continue
      nearby.push({ block, score: ahead + 2 * side })
    }
    nearby.sort((a, b) => a.score - b.score)
    ensure(nearby.length < 2 || nearby[1].score - nearby[0].score > 0.22,
      '前面有两扇门，我分不清是哪一扇。请指着要拆的门说「拆掉我指着的门」')
    door = nearby[0]?.block
  }
  ensure(door, '正前方没看见完整的门。可以指着它说「拆掉我指着的门」')
  ensure(!wanted || wanted === door.name, '正前方的门与指定材质不符')
  const pos = xyz(door.position)
  checkPoint(bot, cfg, pos)
  return { name: door.name, pos }
}

function solid (b) {
  return b?.boundingBox === 'block' && !DANGER.has(b.name) && !SENSITIVE.test(b.name) &&
    !/(?:_fence|_wall|_stairs|_slab|_leaves|farmland)$/.test(b.name)
}
function frameAt (p, at, axis) {
  const get = (q, dy) => at(q.x, q.y + dy, q.z)
  if (!solid(get(p, -1)) || !AIR.has(get(p, 0)?.name) || !AIR.has(get(p, 1)?.name)) return false
  const across = axis.x ? axes[1] : axes[0]
  const wall = q => solid(get(q, 0)) && solid(get(q, 1))
  const empty = q => AIR.has(get(q, 0)?.name) && AIR.has(get(q, 1)?.name)
  const jamb = sign => {
    const q = p.plus(across.scaled(sign))
    if (wall(q)) return 1
    if (!wall(q.plus(across.scaled(sign)))) return 0
    if (isDoor(get(q, 0)?.name) && get(q, 0)?.name === get(q, 1)?.name) return 0.8
    return empty(q) && solid(get(q, -1)) && solid(get(q, 2)) ? 0.6 : 0
  }
  const l = jamb(-1), r = jamb(1)
  if (!l || !r || l + r < 1.6 || !empty(p.plus(axis)) || !empty(p.minus(axis))) return false
  // A lintel or two matching built jambs; don't seal a natural ravine.
  if (!solid(get(p, 2)) && !/_planks$|bricks$|cobblestone|_log$/.test(get(p.plus(across), 0)?.name)) return false
  return l + r
}

function besideEntrance (bot, p, at = terrainAt(bot)) {
  for (const axis of axes) {
    for (const side of [-1, 0, 1]) {
      for (const down of [0, 1, 2]) {
        if (side === 0 && down !== 2) continue
        const q = p.plus(axis.scaled(side)).offset(0, -down, 0)
        const block = at(q.x, q.y, q.z)
        if (isDoor(block?.name) && pair(bot, block) && (inspect(bot, q) || inspect(bot, q.plus(up)))) return true
        if (AIR.has(block?.name) && frameAt(q, at, axis.x ? axes[1] : axes[0]) && inspect(bot, q)) return true
      }
    }
  }
  return false
}

function ownFrame (bot, p, axis) {
  const across = axis.x ? axes[1] : axes[0]
  return [p.plus(across), p.minus(across)].every(side =>
    [side, side.plus(up)].every(q => builtByBot(bot, bot.blockAt(q, false))))
}

function doorway (bot, cfg, within = () => true, radius = 9, ownOnly = false) {
  const at = terrainAt(bot), here = bot.entity.position, base = here.floored()
  const yaw = bot.entity.yaw || 0
  const front = new Vec3(-Math.sin(yaw), 0, -Math.cos(yaw))
  let best = null
  const r = Math.min(radius, cfg.max_range)
  for (let x = -r; x <= r; x++) for (let z = -r; z <= r; z++) {
    if (x * x + z * z > r * r) continue
    for (const dy of [0, 1, -1, 2, -2]) {
      const p = base.offset(x, dy, z)
      if (!within(p) || !AIR.has(at(p.x, p.y, p.z)?.name) || !solid(at(p.x, p.y - 1, p.z))) continue
      for (const axis of axes) {
        const shape = frameAt(p, at, axis)
        if (!shape || (ownOnly && !ownFrame(bot, p, axis)) || !standable(at, p.plus(axis)) || !standable(at, p.minus(axis)) ||
            intersects(bot, p, false) || intersects(bot, p.plus(up), false)) continue
        const d = p.offset(0.5, 0, 0.5).minus(here)
        const score = d.norm() + Math.abs(d.y) + (2 - shape) - 2 * front.dot(d.scaled(1 / Math.max(0.1, d.norm())))
        if ((!best || score < best.score) && inspect(bot, p) && inspect(bot, p.plus(up))) best = { p, axis, score }
      }
    }
  }
  return best
}

function chooseDoor (bot, wanted, bench) {
  const stock = inventory(bot)
  if (wanted && wanted !== 'wooden_door') {
    ensure(available(bot, wanted), '当前版本没有需要的门')
    return wanted
  }
  const kinds = wood.map(w => w + '_door').filter(name => available(bot, name))
  const ready = kinds.find(n => stock[n]) || (!wanted && Object.keys(stock).find(n => available(bot, n)))
  if (ready) return ready
  const value = n => {
    const w = family(n)
    const planks = stock[w + '_planks'] || 0
    const total = planks + 4 * (stock[w + '_log'] || stock[w + '_stem'] || 0)
    return (total >= (bench ? 6 : 10) ? 10000 : 0) + Math.min(total, 32) + Math.min(planks, 6)
  }
  return kinds.sort((a, b) => value(b) - value(a))[0]
}

async function supplyDoor (skills, request, site) {
  const b = skills.bot
  const station = findSeen(b, ['crafting_table'], 16)
  const bench = !!(station || inventory(b).crafting_table)
  let item = chooseDoor(b, request, bench)
  if (inventory(b)[item] || b.game.gameMode === 'creative') return item
  const generic = !request || request === 'wooden_door'
  const stock = () => {
    const s = inventory(b), w = family(item)
    return (s[w + '_planks'] || 0) + 4 * (s[w + '_log'] || s[w + '_stem'] || 0)
  }
  // Keep an explicit species. With a partial stack and no matching tree
  // in sight, let the ordinary protected tree search select the first log.
  if (generic && stock() < (bench ? 6 : 10) && !treeLogs.includes(family(item) + '_log')) item = 'oak_door'
  if (treeLogs.includes(family(item) + '_log') && skills.cfg.allow_dig) {
    const trip = expedition(skills, Math.min(22, skills.cfg.max_range))
    const required = bench ? 6 : 10
    for (let i = 0; i < 4 && stock() < required; ++i) {
      const any = generic && i === 0 && (!stock() || !findSeen(b, [family(item) + '_log'], 18))
      const before = inventory(b)
      let prev = stock()
      try {
        await skills.collect({ item: any ? 'logs' : family(item) + '_log', count: 1 }, trip, true)
      } catch (err) {
        skills.check()
        throw new Error('做门还缺同种木板，' + err.message)
      }
      // Item drops have a pickup delay, plus any server lag. Wait for the
      // inventory packet instead of felling a second tree on a stale count.
      for (let t = 0; t < 24; t++) {
        if (any) {
          const now = inventory(b)
          const log = treeLogs.find(n => now[n] > (before[n] || 0))
          if (log) {
            const next = log.slice(0, -4) + '_door'
            if (item !== next) skills.owner.emit?.('notice', { id: skills.job.id, text: '附近找到 ' + log + '，改用 ' + next })
            item = next
            prev = (before[family(item) + '_planks'] || 0) + 4 * (before[log] || 0)
          }
        }
        if (stock() > prev || !b.waitForTicks) break
        await skills.wait(b.waitForTicks(1), 1000)
      }
      ensure(stock() > prev, '木头还没捡到，无法确认做门材料')
    }
    if (site && site.p.distanceTo(b.entity.position) > 4) await approach(skills, site)
  }
  await skills.produce({ op: 'make', item, count: 1, bench: true, doorSite: site })
  ensure(inventory(b)[item], '没有确认门已放入背包')
  return item
}

async function approach (skills, { p, axis }) {
  const b = skills.bot
  const safe = q => standable(terrainAt(b), q) && !intersects(b, q, false)
  const good = () => {
    const diff = b.entity.position.minus(p.offset(0.5, 0, 0.5))
    const along = Math.abs(diff.dot(axis))
    return along > 0.85 && Math.abs(diff.x * axis.z - diff.z * axis.x) < along * 0.68 &&
      eyeOf(b).distanceTo(p.offset(0.5, 0, 0.5)) < 4.2 &&
      clearRay(b, p.offset(0.5, 0.01, 0.5))
  }
  if (!good()) {
    const choices = [1, -1, 2, -2].map(n => p.plus(axis.scaled(n))).filter(safe)
    ensure(choices.length, '门洞两侧没有能站稳的位置')
    await skills.walk(new G.GoalCompositeAny(choices.map(q => new G.GoalBlock(...xyz(q)))), 19000)
  }
  ensure(good(), '走不到门洞正面，门留在背包里了')
}

async function install (skills, step) {
  const { bot: b, cfg } = skills
  ensure(cfg.allow_build, '建造已关闭')
  let site
  if (step.pos) {
    const p = new Vec3(...step.pos)
    const at = terrainAt(b)
    const axis = axes.find(a => frameAt(p, at, a)) ||
      (Math.abs(b.entity.position.x - p.x - 0.5) > Math.abs(b.entity.position.z - p.z - 0.5) ? axes[0] : axes[1])
    site = { p, axis }
  } else {
    site = await search(skills, [], within => doorway(b, cfg, within, 9, skills.job.autonomous), expedition(skills, 16))
    ensure(site, '附近没找到两格高且两侧能通行的空门洞。带我到门口就能装')
  }
  const { p, axis } = site
  checkPoint(b, cfg, xyz(p))
  checkPoint(b, cfg, xyz(p.plus(up)))
  const verify = () => {
    const at = terrainAt(b)
    if (skills.job.autonomous) ensure(ownFrame(b, p, axis) && frameAt(p, at, axis), '我只能自行给刚建的房子安装门')
    ensure((step.pos || frameAt(p, at, axis)) && solid(b.blockAt(p.minus(up), false)) &&
      [p, p.plus(up)].every(q => AIR.has(b.blockAt(q, false)?.name) && !intersects(b, q)),
    '原来的门洞已变化或有人挡住，没放门')
  }
  await approach(skills, site)
  verify()
  const item = step.op === 'place' ? step.item : await supplyDoor(skills, step.item, site)
  await approach(skills, site)
  await skills.equip(item, 'hand', true)
  await skills.wait(b.lookAt(p.offset(0.5, 0, 0.5), true))
  verify()
  ensure(b.heldItem?.name === item, '手中的门已变化')
  b.setControlState('sneak', true)
  try {
    await skills.wait(b.placeBlock(b.blockAt(p.minus(up), false), up), 6500)
  } finally { b.setControlState('sneak', false) }
  for (let i = 0; i < 10 && !pair(b, b.blockAt(p, false)); i++) await skills.wait(b.waitForTicks(1), 800)
  const door = pair(b, b.blockAt(p, false))
  ensure(door?.name === item && door.position.equals(p), '服务端没有确认门的上下两半')
  for (const q of [p, p.plus(up)]) recordPlacement(b, q, item, false, skills.job.id)
  return '装好了一扇 ' + item + '，已确认上下两半'
}

module.exports = { isDoor, pair, frontDoor, frameAt, doorway, besideEntrance, chooseDoor, supplyDoor, install }
