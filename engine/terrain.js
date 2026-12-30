'use strict'

// Vanilla block states have no "placed by" bit. Require evidence of natural
// terrain for incidental edits, and keep the player's exact work order separate.
const { Vec3 } = require('vec3')
const { AIR, DANGER, SENSITIVE, FORBIDDEN } = require('./safety')

const soil = /^(?:dirt|grass_block|coarse_dirt|rooted_dirt|mycelium|podzol|mud|clay|sand|red_sand|gravel|snow_block|soul_soil|soul_sand)$/
const rock = /^(?:stone|granite|diorite|andesite|deepslate|tuff|calcite|dripstone_block|netherrack|basalt|blackstone|end_stone|sandstone|red_sandstone|terracotta)$/
const ore = /_ore$|^(?:ancient_debris|raw_iron_block|raw_copper_block|amethyst_cluster)$/
const plants = /^(?:grass|short_grass|tall_grass|fern|large_fern|vine|snow|dead_bush|hanging_roots|nether_sprouts|crimson_roots|warped_roots)$/
const gathered = /^(?:sugar_cane|bamboo|kelp|kelp_plant|pumpkin|melon|brown_mushroom|red_mushroom|cocoa|glowstone|crimson_stem|warped_stem|ice|packed_ice|blue_ice|moss_block)$/
const engineered = /(?:^|_)(?:planks|stairs|slab|fence|wall|bricks?|tiles|glass|pane|concrete|concrete_powder|carpet|wool|polished|cut|chiseled|stripped|wood|trapdoor|torch|lantern|ladder|rail|button|lever|pressure_plate|wire|redstone|piston|repeater|comparator|observer|tripwire|scaffolding|iron_bars|chain|candle|flower_pot|potted|path|farmland|wheat|carrots|potatoes|beetroots|crafting_table|stonecutter|loom|grindstone|enchanting_table|cauldron|composter|bell|campfire|hay_block|copper_block|iron_block|gold_block|diamond_block|emerald_block)(?:_|$)/
const cheap = ['dirt', 'cobblestone', 'cobbled_deepslate', 'netherrack', 'andesite', 'diorite', 'granite']
const axes = [[1, 0, 0], [0, 0, 1]]
const faces = [[0, 1, 0], [0, -1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]]
const natural = b => !!b && (rock.test(b.name) || soil.test(b.name) || ore.test(b.name))
const foliage = b => b?.name.endsWith('_leaves') && String(b.getProperties?.()?.persistent) === 'false'
const hazard = b => !b || DANGER.has(b.name) || b.name === 'water' || b.getProperties?.()?.waterlogged === true
const key = (bot, p) => bot.game?.dimension + ':' + p.x + ',' + p.y + ',' + p.z
const livingSoil = /^(?:dirt|grass_block|mycelium|podzol|dirt_path|farmland)$/
const builds = new WeakMap()
const dirty = new WeakMap()
const maxAge = 30 * 86400000
const capacity = 8192

// Persist only placement evidence, never a player identity, work order, right to
// build on a scaffold or ownership of a door frame. A save can only add caution.
function rememberConstruction (bot, cfg, home, warn) {
  if (!home) return
  const fs = require('node:fs')
  const path = require('node:path')
  const world = [cfg.host.toLowerCase(), cfg.port, cfg.username.toLowerCase(), cfg.auth]
  const id = require('node:crypto').createHash('sha256').update(JSON.stringify(world)).digest('hex')
  const dir = path.join(home, 'terrain'), file = path.join(dir, id + '.json')
  const entries = new Map()
  let timer, pending = false, warned = false
  try {
    if (fs.existsSync(file)) {
      if (fs.statSync(file).size > 2 * 1024 * 1024) throw new Error()
      const rows = JSON.parse(fs.readFileSync(file, 'utf8'))
      if (!Array.isArray(rows) || rows.length > capacity) throw new Error()
      const now = Date.now()
      for (const row of rows) {
        if (!Array.isArray(row) || row.length !== 3) throw new Error()
        const [k, name, time] = row
        if (typeof k !== 'string' || !/^[a-z0-9_.:/-]{1,96}:-?\d{1,9},-?\d{1,9},-?\d{1,9}$/.test(k) ||
            typeof name !== 'string' || !/^[a-z0-9_]{1,80}$/.test(name) || !Number.isSafeInteger(time)) throw new Error()
        if (time >= now - maxAge && time <= now) entries.set(k, { name, time })
        else pending = true
      }
    }
  } catch {
    warn('施工记录读取失败，已保留原文件，本次仅使用现场观察')
    return
  }
  builds.set(bot, entries)
  function flush () {
    clearTimeout(timer)
    timer = null
    if (!pending) return
    const tmp = file + '.' + process.pid + '.tmp'
    try {
      const rows = [], cutoff = Date.now() - maxAge
      for (const [k, e] of entries) {
        if (e.time >= cutoff && !e.scaffold) rows.push([k, e.name, e.time])
      }
      fs.mkdirSync(dir, { recursive: true, mode: 0o700 })
      fs.writeFileSync(tmp, JSON.stringify(rows), { mode: 0o600 })
      fs.renameSync(tmp, file)
      pending = false
    } catch {
      try { fs.unlinkSync(tmp) } catch {}
      if (!warned) warn('施工记录保存失败，本次仍使用现场观察')
      warned = true
    }
  }
  function changed () {
    pending = true
    if (!timer) timer = setTimeout(flush, 15000).unref()
  }
  dirty.set(bot, changed)
  if (pending) changed()
  return flush
}

// A player swing and a new solid block can arrive in either packet order.
// Remember the block, never the player. A chunk load alone is not a placement.
function watchConstruction (bot) {
  const swings = [], changes = []
  function match (change, swing) {
    if (swing.dimension !== change.dimension || Math.abs(swing.time - change.time) > 600 ||
        swing.eye.distanceTo(change.pos.offset(0.5, 0.5, 0.5)) > 6) return
    if (bot.blockAt(change.pos, false)?.name === change.name) recordPlacement(bot, change.pos, change.name)
  }
  bot.on('entitySwingArm', entity => {
    if (entity?.type !== 'player' || !entity.position || entity === bot.entity) return
    const swing = { eye: entity.position.offset(0, entity.eyeHeight || 1.62, 0),
      time: Date.now(), dimension: bot.game.dimension }
    for (const change of changes) match(change, swing)
    swings.push(swing)
    if (swings.length > 16) swings.shift()
  })
  bot.on('blockUpdate', (before, after) => {
    if (!before || !after?.position || after.name === before.name) return
    const entries = builds.get(bot), k = key(bot, after.position)
    const old = entries?.get(k)
    // Chunk resync may replay our saved block as air -> stone after login.
    if (old && old.name === after.name) return
    if (old?.name === before.name && livingSoil.test(before.name) && livingSoil.test(after.name)) {
      old.name = after.name
      dirty.get(bot)?.()
      return
    }
    if (entries?.delete(k)) dirty.get(bot)?.()
    if (!(AIR.has(before.name) || plants.test(before.name) || before.name === 'water') ||
        !(natural(after) || gathered.test(after.name) || after.name.endsWith('_log'))) return
    const change = { pos: after.position, name: after.name, time: Date.now(), dimension: bot.game.dimension }
    for (const swing of swings) match(change, swing)
    changes.push(change)
    if (changes.length > 64) changes.shift()
  })
}

function recordPlacement (bot, pos, name, scaffold = false, batch = null) {
  // One bounded map per login. A trip through a portal must not erase evidence
  // in the original dimension or protect an unrelated block at the same XYZ.
  let blocks = builds.get(bot)
  if (!blocks) builds.set(bot, (blocks = new Map()))
  const k = key(bot, pos)
  blocks.delete(k)
  blocks.set(k, { name, scaffold, batch, time: Date.now() })
  if (blocks.size > capacity) blocks.delete(blocks.keys().next().value)
  dirty.get(bot)?.()
}

function placed (bot, block) {
  if (!block?.position) return null
  const entry = builds.get(bot)?.get(key(bot, block.position))
  return entry && entry.name === block.name && entry.time >= Date.now() - maxAge ? entry : null
}

function builtByBot (bot, block) {
  const entry = placed(bot, block)
  return !!entry?.batch && !entry.scaffold
}

function made (bot, block) {
  if (!block || AIR.has(block.name)) return false
  const ours = placed(bot, block)
  if (ours) return !ours.scaffold
  const n = block.name
  if (ore.test(n)) return false // redstone ore is not redstone wiring
  return SENSITIVE.test(n) || engineered.test(n) || n === 'cobblestone' || n === 'cobbled_deepslate' ||
    (n.endsWith('_leaves') && !foliage(block)) || (n.endsWith('_log') && block.getProperties?.()?.axis !== 'y')
}

// Shared within one A* expansion or site survey only. Never cache between ticks.
function terrainAt (bot) {
  const cache = new Map()
  return (x, y, z) => {
    const k = x + ',' + y + ',' + z
    if (!cache.has(k)) cache.set(k, bot.blockAt(new Vec3(x, y, z), false))
    return cache.get(k)
  }
}

function nearStructure (bot, pos, at = terrainAt(bot), radius = 2, batch = null, top = 2) {
  for (let x = -radius; x <= radius; x++) {
    for (let z = -radius; z <= radius; z++) {
      if (Math.abs(x) + Math.abs(z) > radius + 1) continue
      for (let y = -1; y <= top; y++) {
        const b = at(pos.x + x, pos.y + y, pos.z + z)
        if (made(bot, b) && !(batch && placed(bot, b)?.batch === batch)) return true
      }
    }
  }
  return false
}

// A wall can be several blocks thick. Follow its exposed plane, not just
// the radius around the pick. A window, lamp or witnessed placement belongs
// to that same face only while the intervening masonry stays continuous.
// Without fittings, require a repeated cross section with both faces exposed.
// Use geometry for alternating materials, not just matching block names.
function facade (bot, block, at = terrainAt(bot)) {
  if (!natural(block)) return ''
  const p = block.position
  const open = b => b && (AIR.has(b.name) || plants.test(b.name))
  for (const [nx, , nz] of faces.slice(2)) {
    const cell = (side, y, depth = 0) => at(p.x + side * nz - depth * nx, p.y + y, p.z + side * nx - depth * nz)
    if (!open(cell(0, 0, -1))) continue
    let base = 0
    while (base > -2 && natural(cell(0, base - 1)) && open(cell(0, base - 1, -1))) base--
    // Check the adjacent level too when a previous route has already
    // removed the head block. Ground with no raised face isn't a wall.
    const band = side => natural(cell(side, base)) && natural(cell(side, base + 1))
    if (!band(0) && !band(1) && !band(-1)) continue
    let depth = 1
    while (depth <= 8 && natural(cell(0, base, depth))) depth++
    const height = natural(cell(0, base + 2)) ? 3 : 2
    const panel = side => {
      if (depth > 8 || !band(side)) return false
      if (height === 2 && (!open(cell(side, base + 2)) || !open(cell(side, base + 2, depth - 1)))) return false
      for (let h = 0; h < height; h++) {
        const dy = base + h
        if (!open(cell(side, dy, -1)) || !open(cell(side, dy, depth))) return false
        for (let d = 0; d < depth; ++d) {
          if (!natural(cell(side, dy, d))) return false
        }
      }
      return true
    }
    let panels = Number(panel(0))
    for (const dir of [-1, 1]) {
      let continuous = true
      for (let i = 1; i <= 7; i++) {
        const side = dir * i
        let solid = 0
        for (let h = base; h <= base + 2; h++) {
          const part = cell(side, h)
          if (made(bot, part) || made(bot, cell(side, h, -1))) return '连续墙面连接门窗、设施或施工记录'
          if (natural(part) && open(cell(side, h, -1))) solid++
        }
        if (solid < 2) break
        continuous = continuous && panel(side)
        if (continuous && ++panels >= 5) return '等厚且两面外露的规则墙体'
      }
    }
  }
  return ''
}

// The top of a thick suspended floor looks solid to the normal neighbor
// check. Require a flat, repeated 4x4 patch and a matching air gap below it.
// Never assume an unloaded block is air, or scan down a solid mountainside.
function suspendedFloor (block, at) {
  if (!natural(block)) return false
  const { x, z } = block.position
  let y = block.position.y
  const clear = b => AIR.has(b?.name) || !!(b && plants.test(b.name))
  if (natural(at(x, y + 1, z))) y++
  if (!clear(at(x, y + 1, z))) return false
  const surface = at(x, y, z)
  if (!natural(surface)) return false
  const layers = [surface.name]
  for (let h = 1; h <= 3; h++) {
    const part = at(x, y - h, z)
    if (!natural(part)) break
    layers.push(part.name)
  }
  const depth = layers.length
  if (depth < 2 || depth > 3 || !clear(at(x, y - depth, z))) return false
  // At an edge or a corner the patch extends inward, not through the drop.
  function matches (i, k) {
    if (!clear(at(i, y + 1, k)) || !clear(at(i, y - depth, k))) return false
    for (let h = 0; h < depth; ++h) {
      if (at(i, y - h, k)?.name !== layers[h]) return false
    }
    return true
  }
  // On a thin world floor, a bank also has air underneath. Distinguish it
  // from a deck by tracing the lowest layer out to a broad exposed apron.
  function widerGround () {
    const bottom = y - depth + 1
    for (let h = 2; h <= 5; ++h) {
      if (!clear(at(x, bottom - h, z))) return false
    }
    const base = (i, k) => at(i, bottom, k)?.name === layers[depth - 1]
    const exposed = (i, k) => base(i, k) && clear(at(i, bottom + 1, k))
    for (const [dx, , dz] of faces.slice(2)) {
      let run = 0
      for (let d = 1; d <= 7; ++d) {
        const i = x + d * dx, k = z + d * dz
        if (!base(i, k)) break
        if (exposed(i, k) && exposed(i - dz, k - dx) && exposed(i + dz, k + dx)) {
          if (++run === 3) return true
        } else run = 0
      }
    }
    return false
  }
  const offsets = [-1, -2, 0, -3]
  for (const dx of offsets) {
    candidate: for (const dz of offsets) {
      for (let i = x + dx; i <= x + dx + 3; ++i) {
        for (let k = z + dz; k <= z + dz + 3; ++k) {
          if (!matches(i, k)) continue candidate
        }
      }
      return !widerGround()
    }
  }
  return false
}

function onWall (bot, floor, at) {
  if (!natural(floor)) return false
  if (suspendedFloor(floor, at) || facade(bot, floor, at)) return true
  // A roof can be approached from above. Only probe its edges at a drop.
  const p = floor.position
  for (const [x, , z] of faces.slice(2)) {
    for (let d = 1; d <= 3; d++) {
      const edge = at(p.x + d * x, p.y, p.z + d * z)
      if (!natural(edge)) break
      if (AIR.has(at(p.x + (d + 1) * x, p.y, p.z + (d + 1) * z)?.name) && facade(bot, edge, at)) return true
    }
  }
  return false
}

// Opposing exposed faces and a continuous sheet are common on dirt huts,
// stone walls, pillars and suspended floors. Dig into a bank, not a partition.
function embedded (pos, at, travel) {
  const side = (dx, dy, dz) => at(pos.x + dx, pos.y + dy, pos.z + dz)
  const ring = faces.map(d => side(...d))
  if (ring.some(hazard)) return false
  const [, down, east, west, south, north] = ring.map(natural)
  if (!down || (!east && !west) || (!north && !south)) return false
  const solid = ring.filter(natural).length
  if (solid < (travel ? 4 : 3)) return false
  // A two-block-thick, free-standing wall may have a solid neighbour, but
  // it has no depth behind it. Look one block further into the bank.
  for (const [x, y, z] of axes) {
    const a = natural(side(x, y, z)), b = natural(side(-x, -y, -z))
    if (a === b) continue
    const dir = a ? 1 : -1
    if (!natural(side(2 * x * dir, 0, 2 * z * dir))) return false
    // A* breaks the head block first. The foot block still has a solid
    // foundation behind it even though its top is now open.
    if (travel && !natural(side(x * dir, -1, z * dir))) return false
  }
  return true
}

// Stone or dirt can be a deep foundation. Trace its actual load-bearing
// column above the normal neighborhood, stopping at the first gap.
function supportsStructure (bot, pos, at) {
  for (let dy = 1; dy <= 5; ++dy) {
    const above = at(pos.x, pos.y + dy, pos.z)
    if (made(bot, above)) return true
    if (!above || above.boundingBox !== 'block') break
  }
  return false
}

function canClear (bot, block, at = terrainAt(bot), skipped) {
  if (!block?.position || block.diggable === false || hazard(block) || placed(bot, block) || made(bot, block)) return false
  if (!foliage(block) && !plants.test(block.name)) {
    if (!(rock.test(block.name) || soil.test(block.name)) || !embedded(block.position, at, true)) return false
  }
  const reason = supportsStructure(bot, block.position, at) ? '上方有建筑承重' :
    nearStructure(bot, block.position, at) ? '紧邻建筑或设施' :
      suspendedFloor(block, at) ? '规则悬空楼板或屋面' : facade(bot, block, at)
  if (reason) skipped?.(reason)
  return !reason
}

// Called for both candidate selection and the final check after walking/equipping.
// A specific log without a canopy is only loose timber if it stands alone.
function resource (bot, block, { canopy = false, loose = false } = {}, at = terrainAt(bot)) {
  if (!block?.position || block.diggable === false || hazard(block) || placed(bot, block) || made(bot, block) ||
      FORBIDDEN.test(block.name) || supportsStructure(bot, block.position, at) || nearStructure(bot, block.position, at, loose && !canopy && block.name.endsWith('_log') ? 1 : 2)) return false
  const n = block.name, p = block.position
  if (n.endsWith('_log')) {
    if (block.getProperties?.()?.axis !== 'y') return false
    if (canopy) {
      // Don't mistake a palisade touching a tree crown for the tree itself.
      return !axes.some(([x, y, z]) => [-2, -1, 0].some(i => [i, i + 1, i + 2].every(k =>
        at(p.x + x * k, p.y, p.z + z * k)?.name?.endsWith('_log'))))
    }
    return loose && faces.every(([x, y, z]) => {
      const b = at(p.x + x, p.y + y, p.z + z)
      return b && (AIR.has(b.name) || (y === -1 && natural(b)))
    })
  }
  if (soil.test(n) || rock.test(n) || n.startsWith('raw_')) {
    return embedded(p, at, false) && !suspendedFloor(block, at) && !facade(bot, block, at)
  }
  return ore.test(n) || plants.test(n) || foliage(block) || gathered.test(n)
}

function isOrdinary (item) {
  return !!item && !item.nbt && !item.components?.length && !item.componentMap?.size
}

function intersects (bot, pos, includeBot = true) {
  const entities = Object.values(bot.entities || {})
  if (includeBot && bot.entity) entities.push(bot.entity)
  return entities.some(e => {
    if (!e?.position || e.isValid === false || (!includeBot && e === bot.entity) || e.name === 'item') return false
    const d = e.position.minus(pos)
    const r = 0.5 + Math.max(0.3, (e.width || 0) / 2)
    return d.y < 1 && d.y + (e.height || 1.8) > 0 && Math.abs(d.x - 0.5) < r && Math.abs(d.z - 0.5) < r
  })
}

// Final, live check after walking and tool selection. Even a deliberate
// demolition order is scoped to the target, not to a newly arrived player.
function digRisk (bot, block, ordered = false) {
  const p = block.position
  if (bot.entity.position.floored().offset(0, -1, 0).equals(p)) return '不能挖脚下支撑'
  if (intersects(bot, p.offset(0, 1, 0), false)) return '目标上方有玩家或生物，暂不采掘'
  for (const [x, y, z] of faces) {
    const adj = bot.blockAt(p.offset(x, y, z), false)
    if (hazard(adj)) return '附近有流体或风险方块'
    if (y === 1) {
      const sameDoor = ordered && block.name.endsWith('_door') && adj.name === block.name
      if (/^(?:sand|red_sand|gravel|suspicious_sand|suspicious_gravel|dragon_egg)$|concrete_powder$|anvil$/.test(adj.name) ||
          (!sameDoor && SENSITIVE.test(adj.name))) return '上方有落沙或受保护的方块'
    }
  }
  return ''
}

function canScaffold (bot, ref, dest, at = terrainAt(bot), planned = false) {
  if (!ref || !dest || !AIR.has(dest.name) || hazard(ref)) return false
  const p = dest.position
  if (!planned && !natural(ref) && !placed(bot, ref)?.scaffold) return false
  if (!planned && (ref.boundingBox !== 'block' || made(bot, ref) || supportsStructure(bot, ref.position, at) || onWall(bot, ref, at))) return false
  if (nearStructure(bot, p, at) || intersects(bot, p, false)) return false
  for (const [x, y, z] of faces) {
    const b = at(p.x + x, p.y + y, p.z + z)
    if (hazard(b) || b.name.endsWith('_log')) return false
  }
  // Leave headroom. Don't block a passage under a roof.
  for (let h = 1; h <= 2; h++) {
    const b = at(p.x, p.y + h, p.z)
    if (!b || (b.boundingBox !== 'empty' && !foliage(b))) return false
  }
  return true
}

function buildingSite (bot, foot, at, height, bridge, batch = null) {
  const floor = at(foot.x, foot.y - 1, foot.z)
  const sound = ((natural(floor) && !onWall(bot, floor, at)) || (batch && placed(bot, floor)?.batch === batch)) &&
    !hazard(floor) && floor.boundingBox === 'block'
  return (sound || (bridge && floor?.name === 'water')) &&
    !nearStructure(bot, foot, at, 2, batch, Math.max(2, height - 1))
}

function openGround (bot, p, at = terrainAt(bot), batch = null) {
  return buildingSite(bot, p, at, 2, false, batch) && !intersects(bot, p)
}

module.exports = { buildingSite, builtByBot, canClear, canScaffold, cheap, digRisk, intersects, isOrdinary, nearStructure, openGround, recordPlacement, rememberConstruction, resource, terrainAt, watchConstruction }
