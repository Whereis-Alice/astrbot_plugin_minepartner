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
const key = p => p.x + ',' + p.y + ',' + p.z
const builds = new WeakMap()

// A player swing and a new solid block can arrive in either packet order.
// Remember the block, never the player. A chunk load alone is not a placement.
function watchConstruction (bot) {
  const swings = [], changes = []
  function match (change, swing) {
    if (swing.dimension !== change.dimension || Math.abs(swing.time - change.time) > 600 ||
        swing.eye.distanceTo(change.pos.offset(0.5, 0.5, 0.5)) > 6) return
    recordPlacement(bot, change.pos, change.name)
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
    const entries = builds.get(bot)
    if (entries && entries.dimension === bot.game.dimension) entries.blocks.delete(key(after.position))
    if (!AIR.has(before.name) || !(natural(after) || gathered.test(after.name) || after.name.endsWith('_log'))) return
    const change = { pos: after.position, name: after.name, time: Date.now(), dimension: bot.game.dimension }
    for (const swing of swings) match(change, swing)
    changes.push(change)
    if (changes.length > 64) changes.shift()
  })
}

function recordPlacement (bot, pos, name, scaffold = false, batch = null) {
  let entries = builds.get(bot)
  if (!entries || entries.dimension !== bot.game.dimension) {
    entries = { dimension: bot.game.dimension, blocks: new Map() }
    builds.set(bot, entries)
  }
  const blocks = entries.blocks
  blocks.delete(key(pos))
  blocks.set(key(pos), { name, scaffold, batch })
  if (blocks.size > 8192) blocks.delete(blocks.keys().next().value)
}

function placed (bot, block) {
  const entries = builds.get(bot)
  if (!block?.position || !entries || entries.dimension !== bot.game.dimension) return null
  const entry = entries.blocks.get(key(block.position))
  return entry?.name === block.name ? entry : null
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

function nearStructure (bot, pos, at = terrainAt(bot), radius = 2, batch = null) {
  for (let x = -radius; x <= radius; x++) {
    for (let z = -radius; z <= radius; z++) {
      if (Math.abs(x) + Math.abs(z) > radius + 1) continue
      for (let y = -1; y <= 2; y++) {
        const b = at(pos.x + x, pos.y + y, pos.z + z)
        if (made(bot, b) && !(batch && placed(bot, b)?.batch === batch)) return true
      }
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

function canClear (bot, block, at = terrainAt(bot)) {
  if (!block?.position || block.diggable === false || hazard(block) || placed(bot, block) || made(bot, block)) return false
  if (!foliage(block) && !plants.test(block.name)) {
    if (!(rock.test(block.name) || soil.test(block.name)) || !embedded(block.position, at, true)) return false
  }
  return !nearStructure(bot, block.position, at)
}

// Called for both candidate selection and the final check after walking/equipping.
// A specific log without a canopy is only loose timber if it stands alone.
function resource (bot, block, { canopy = false, loose = false } = {}, at = terrainAt(bot)) {
  if (!block?.position || block.diggable === false || hazard(block) || placed(bot, block) || made(bot, block) ||
      FORBIDDEN.test(block.name) || nearStructure(bot, block.position, at, loose && !canopy && block.name.endsWith('_log') ? 1 : 2)) return false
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
  if (soil.test(n) || rock.test(n) || n.startsWith('raw_')) return embedded(p, at, false)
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

function canScaffold (bot, ref, dest, at = terrainAt(bot), planned = false) {
  if (!ref || !dest || !AIR.has(dest.name) || hazard(ref)) return false
  const p = dest.position
  if (!planned && !natural(ref) && !placed(bot, ref)?.scaffold) return false
  if (!planned && (ref.boundingBox !== 'block' || made(bot, ref))) return false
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

function openGround (bot, p, at = terrainAt(bot), batch = null) {
  const floor = at(p.x, p.y - 1, p.z)
  return (natural(floor) || (batch && placed(bot, floor)?.batch === batch)) &&
    !hazard(floor) && floor.boundingBox === 'block' &&
    !nearStructure(bot, p, at, 2, batch) && !intersects(bot, p)
}

module.exports = { builtByBot, canClear, canScaffold, cheap, intersects, isOrdinary, nearStructure, openGround, recordPlacement, resource, terrainAt, watchConstruction }
