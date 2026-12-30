'use strict'

const { goals: G } = require('mineflayer-pathfinder')
const { Vec3 } = require('vec3')
const { DANGER, SENSITIVE, clearRay, visible } = require('./safety')
const { hostile: isThreat } = require('./combat')
const { intersects, terrainAt } = require('./terrain')
const { recall } = require('./perception')

const history = new WeakMap()
const distance = (p, q) => Math.hypot(p.x - q.x, p.z - q.z)
const xyz = p => [p.x, p.y, p.z]
function visits (bot) {
  const dim = bot.game.dimension
  let state = history.get(bot)
  if (!state || state.dim !== dim) {
    state = { dim, points: [] }
    history.set(bot, state)
  }
  const p = bot.entity.position.floored()
  if (!state.points.length || distance(p, state.points.at(-1)) > 3) {
    state.points.push(p)
    if (state.points.length > 24) state.points.shift()
  }
  return state.points
}

function standable (at, p) {
  const base = at(p.x, p.y - 1, p.z)
  if (base?.boundingBox !== 'block' || DANGER.has(base.name) || SENSITIVE.test(base.name) ||
      /stairs|wall$|fence$|_leaves$|_slab$|farmland/.test(base.name)) return false
  for (const dy of [0, 1]) {
    const b = at(p.x, p.y + dy, p.z)
    if (b?.boundingBox !== 'empty' || DANGER.has(b.name) || /water|cobweb|bubble_column/.test(b.name)) return false
  }
  return true
}

// Use only loaded, visible and dry footholds. Prefer unvisited directions
// away from visible threats. The normal pathfinder still validates each route.
function viewpoints (bot, cfg, origin = bot.entity.position, tried = [], radius = cfg.max_range) {
  const here = bot.entity.position
  const base = here.floored()
  const at = terrainAt(bot)
  const old = visits(bot)
  const hostile = Object.values(bot.entities || {}).filter(e => isThreat(bot, e) &&
    here.distanceTo(e.position) <= 24 && visible(bot, e)).slice(0, 12)
  const limit = Math.min(12, cfg.max_range - 1, radius)
  const radii = [...new Set([limit, 8, 5, 3])].filter(r => r >= 3 && r <= limit)
  const found = []
  for (let i = 0; i < 16; i++) {
    const bearing = (bot.entity.yaw || 0) + i * Math.PI / 8
    direction: for (const r of radii) {
      const dx = -Math.round(Math.sin(bearing) * r)
      const dz = -Math.round(Math.cos(bearing) * r)
      for (const dy of [0, 1, -1, 2, -2, 3, -3]) {
        const p = base.offset(dx, dy, dz)
        if (origin.distanceTo(p) > radius || here.distanceTo(p) > cfg.max_range ||
            tried.some(q => distance(p, q) < 3) || !standable(at, p) || intersects(bot, p) ||
            hostile.some(e => e.position.distanceTo(p) < 7) ||
            !clearRay(bot, p.offset(0.5, 0.45, 0.5))) continue
        const novel = Math.min(...old.map(q => distance(p, q)))
        const score = novel * 2 + r + Math.cos(i * Math.PI / 8) * 0.6 - Math.abs(dy) * 0.3
        found.push({ p, score })
        break direction
      }
    }
  }
  return found.sort((a, b) => b.score - a.score).map(v => v.p)
}

function expedition (skills, radius = 36) {
  const { bot, cfg, owner, job } = skills
  const following = job.autonomous && ['follow', 'guard'].includes(owner.escort?.mode)
  const origin = bot.entity.position.clone()
  return { origin, radius: Math.min(radius, cfg.max_range, following ? 6 : Infinity), tried: [], moves: 0 }
}

// A remembered location is a waypoint, never permission to use or break
// anything. Scan again from the new viewpoint even when A* stopped halfway.
async function search (skills, names, scan, trip = expedition(skills)) {
  const { bot, cfg } = skills
  const { origin, radius, tried } = trip
  const within = p => origin.distanceTo(p) <= radius && p.distanceTo(bot.entity.position) <= cfg.max_range
  for (;;) {
    skills.check()
    const hit = scan(within)
    if (hit || !bot.pathfinder?.goto || trip.moves >= 5 || tried.length >= 9) return hit
    // Filter by material before the display limit. Nearby trees otherwise
    // displace the remembered workbench/ore the trip is actually looking for.
    const remembered = recall(bot, names).filter(r => !r.visible)
      .map(r => new Vec3(...r.pos)).find(p => within(p) && p.distanceTo(bot.entity.position) > 2 &&
        tried.every(q => distance(q, p) >= 2))
    const next = remembered || viewpoints(bot, cfg, origin, tried, radius)[0]
    if (!next) return null
    tried.push(next)
    const before = bot.entity.position.clone()
    try {
      await skills.walk(new G.GoalNear(...xyz(next), remembered ? 2 : 1), 11000)
    } catch {
      skills.check()
      bot.pathfinder.setGoal(null)
    }
    if (before.distanceTo(bot.entity.position) > 1) {
      trip.moves++
      if (bot.waitForTicks) await skills.wait(bot.waitForTicks(2), 1200)
    }
  }
}

module.exports = { expedition, search, standable, viewpoints }
