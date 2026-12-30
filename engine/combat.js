'use strict'

const { reserved } = require('./products')

const { Vec3 } = require('vec3')
const { HOSTILE, visible, eyeOf, clearRay } = require('./safety')
const { effectsOf, remaining } = require('./equipment')

const neutral = new Set(['spider', 'cave_spider', 'enderman', 'piglin', 'zombified_piglin'])
const hurts = new WeakMap()
const approaches = new WeakMap()

function metadata (bot, mob, name) {
  const index = bot.registry?.entitiesByName?.[mob.name]?.metadataKeys?.indexOf(name)
  return index >= 0 ? mob.metadata?.[index] : undefined
}

function hurtBy (mob) {
  if (mob && mob.type !== 'player' && HOSTILE.has(mob.name)) hurts.set(mob, Date.now() + 12000)
}

// A damage packet, an angry mob flag or sustained pursuit is evidence.
// A hurt animation without the source and a mob's mere proximity are not.
function hostile (bot, mob, now = Date.now()) {
  if (!mob?.isValid || mob.type === 'player' || !HOSTILE.has(mob.name)) return false
  if (!neutral.has(mob.name) || hurts.get(mob) > now || (metadata(bot, mob, 'mob_flags') & 4)) return true
  if (mob.name === 'enderman') return !!metadata(bot, mob, 'creepy')
  if (mob.name === 'zombified_piglin') return false
  if (mob.name === 'piglin') {
    if (metadata(bot, mob, 'baby')) return false
    if (metadata(bot, mob, 'is_charging_crossbow')) return true
    if ([5, 6, 7, 8].some(i => bot.inventory.slots?.[i]?.name?.startsWith('golden_'))) return false
  } else if (bot.time?.isDay !== false) {
    const here = bot.blockAt?.(mob.position, false)
    if ((here?.skyLight ?? 15) > 7 || (here?.light ?? 15) > 7) return false
  }
  return approaches.get(mob)?.until > now
}

function observeApproach (bot, mob, now, partner) {
  if (!mob?.isValid || !['spider', 'cave_spider', 'piglin'].includes(mob.name)) return
  const to = bot.entity.position
  if (to.distanceTo(mob.position) > 15 || !visible(bot, mob)) return
  const last = approaches.get(mob)
  if (last && now - last.time < 160) return
  let streak = 0
  if (last && now - last.time < 650) {
    // Measure the mob's displacement toward us, not our own approach.
    const movement = mob.position.minus(last.pos)
    const closing = [to, partner?.position].some(p => {
      if (!p) return false
      const dir = p.minus(last.pos)
      return dir.norm() > 0.2 && movement.dot(dir.normalize()) > 0.18
    })
    if (closing) streak = last.streak + 1
  }
  approaches.set(mob, { time: now, pos: mob.position.clone(), streak, until: streak >= 2 ? now + 1800 : last?.until })
}

function surrounded (bot, dead) {
  const center = bot.entity.position
  const directions = []
  for (const e of Object.values(bot.entities)) {
    if (!e?.position || dead.has(e) || center.distanceTo(e.position) > 4.8 || !hostile(bot, e) || !visible(bot, e)) continue
    directions.push(e.position.minus(center).normalize())
  }
  return directions.length >= 3 && directions.some(a => directions.some(b => a.dot(b) < -0.25))
}

function bowFor (bot) {
  const items = bot.inventory.items().filter(i => !reserved(bot, i))
  const ammo = [bot.inventory.slots?.[45], ...bot.inventory.items()]
  if (!ammo.some(i => i?.name === 'arrow' && i.count > 0) ||
      ammo.some(i => i?.name === 'tipped_arrow' || (i?.name === 'arrow' && reserved(bot, i)))) return null
  const rank = i => {
    const e = effectsOf(bot, i)
    return 10 * (e.power || 0) + (e.infinity || 0) + (e.punch || 0) + Math.min(1, remaining(i) / 100)
  }
  return items.filter(i => i.name === 'bow' && remaining(i) > 1).sort((a, b) => rank(b) - rank(a))[0]
}

// Vanilla full draw starts near 3 blocks/tick, with 0.99 drag and 0.05
// gravity. Limit the lead on fast or teleporting entities. Check the flight
// corridor again at release, including players behind a potentially moving mob.
function shot (bot, mob) {
  if (!mob?.isValid || mob.type === 'player' || ['enderman', 'warden'].includes(mob.name) ||
      bot.entity.isInWater || bot.entity.isInLava || !visible(bot, mob)) return null
  const from = eyeOf(bot).offset(0, -0.1, 0)
  const delta = mob.position.offset(0, Math.min((mob.height || 1.6) * 0.55, 1.3), 0).minus(from)
  const distance = delta.norm()
  if (distance < (mob.name === 'creeper' ? 8 : 5.5) || distance > 18) return null
  const ticks = Math.log(1 - distance / 300) / Math.log(0.99)
  const lead = new Vec3(mob.velocity?.x || 0, 0, mob.velocity?.z || 0).scaled(ticks)
  if (lead.norm() > 1.65) return null
  const target = delta.plus(lead)
  const aim = target.offset(0, 0.025 * ticks * Math.max(0, ticks - 1), 0)
  const players = Object.values(bot.players).map(p => p.entity).filter(p => p?.isValid && p !== bot.entity)
  for (const p of players) {
    const d = p.position.offset(0, 1, 0).minus(from)
    const t = Math.max(0, Math.min(1 + 7 / distance, d.dot(target) / target.dot(target)))
    const gap = d.minus(target.scaled(t))
    if (Math.abs(gap.y) < 2 && Math.hypot(gap.x, gap.z) < 1.4) return null
    if (mob.name === 'creeper' && mob.position.distanceTo(p.position) < 6) return null
  }
  const point = from.plus(aim)
  if (!clearRay(bot, point)) return null
  // Include the lower part of the arc where a block edge can clip the arrow.
  let prev = from
  for (let i = 1; i <= 5; i++) {
    const t = i / 5
    const next = from.plus(aim.scaled(t)).offset(0, -0.025 * ticks * t * Math.max(0, ticks * t - 1), 0)
    const leg = next.minus(prev)
    if (bot.world.raycast(prev, leg.normalize(), leg.norm())) return null
    prev = next
  }
  return point
}

module.exports = { bowFor, hostile, hurtBy, neutral, observeApproach, shot, surrounded }
