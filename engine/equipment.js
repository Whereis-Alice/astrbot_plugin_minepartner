'use strict'

const { reserved } = require('./products')

// Java melee damage including the player's base point, and attacks per second.
// The order of the inventory must not decide between e.g. a wood sword and an axe.
const tier = { wooden: 0, golden: 0, stone: 1, copper: 1, iron: 2, diamond: 3, netherite: 4 }
const undead = new Set(('zombie husk zombie_villager drowned skeleton stray bogged ' +
  'wither_skeleton phantom zombified_piglin zoglin wither parched zombie_nautilus').split(' '))
const arthropods = new Set(['spider', 'cave_spider', 'silverfish', 'endermite', 'bee'])
const aquatic = new Set(['guardian', 'elder_guardian', 'squid', 'glow_squid', 'dolphin', 'cod', 'salmon', 'pufferfish', 'tropical_fish'])

function effectsOf (bot, item) {
  const levels = Object.create(null)
  let rows
  try { rows = item?.enchants } catch { return levels }
  // Old NBT is decoded by prismarine-item. Components on 1.20.5+ can
  // contain a variable-length array with numeric registry IDs (including 0).
  const entries = rows?.enchantments || rows
  if (Array.isArray(entries)) {
    for (const entry of entries) {
      const key = entry?.name ?? (typeof entry?.id === 'string' ? entry.id : bot.registry?.enchantments?.[entry?.id]?.name)
      const level = Number(entry?.lvl ?? entry?.level)
      if (key && Number.isFinite(level) && level > 0) levels[key.replace(/^minecraft:/, '')] = level
    }
  }
  return levels
}

function remaining (item) {
  if (!item?.maxDurability || item.componentMap?.has('unbreakable')) return Infinity
  return Math.max(0, item.maxDurability - (item.durabilityUsed || 0))
}

function sameStack (a, b) {
  return a === b || (a && b && a.name === b.name && Number.isInteger(a.slot) && a.slot === b.slot)
}

function melee (name) {
  if (name === 'trident') return [9, 1.1]
  if (name === 'mace') return [6, 0.6]
  const parts = /^(wooden|golden|stone|copper|iron|diamond|netherite)_(sword|axe|pickaxe|shovel)$/.exec(name)
  if (!parts) return null
  const level = tier[parts[1]]
  if (parts[2] === 'sword') return [4 + level, 1.6]
  if (parts[2] === 'pickaxe') return [2 + level, 1.2]
  if (parts[2] === 'shovel') return [2.5 + level, 1]
  const speed = parts[1] === 'golden' ? 1 : [0.8, 0.8, 0.9, 1, 1][level]
  return [[7, 9, 9, 9, 10][level], speed]
}

function weaponFor (bot, mob) {
  let best = null
  for (const item of bot.inventory.items()) {
    const stats = melee(item.name)
    if (!stats || remaining(item) < 1 || reserved(bot, item)) continue
    const ench = effectsOf(bot, item)
    let [damage, speed] = stats
    if (ench.sharpness) damage += 0.5 * (ench.sharpness + 1)
    if (undead.has(mob)) damage += (ench.smite || 0) * 2.5
    if (arthropods.has(mob)) damage += (ench.bane_of_arthropods || 0) * 2.5
    if (aquatic.has(mob)) damage += (ench.impaling || 0) * 2.5
    // Balance repeated damage with the first, fully charged hit. Prefer
    // equivalent looting gear and avoid breaking the last point if possible.
    const spare = remaining(item)
    const score = damage * (0.78 * speed + 0.22) + (ench.looting || 0) * 0.12 +
      (ench.fire_aspect || 0) * (bot.entity?.isInWater ? 0 : 0.15) +
      (sameStack(item, bot.heldItem) ? 0.03 : 0) + Math.min(1, spare / 100) * 0.02
    const last = spare <= (/_(?:axe|pickaxe|shovel)$/.test(item.name) ? 2 : 1)
    if (!best || (last !== best.last ? !last : score > best.score)) {
      best = { item, score, last, cooldown: Math.ceil(1000 / speed / 50) * 50 + 10 }
    }
  }
  return best
}

// Some Java registries expose the minimum tier tag instead of the mining
// material for ores. Keep the real harvest tiers; use the pick speed table.
function miningTime (bot, block, type, effects, live = false) {
  if (!block.digTime) return 1
  const source = block.material?.startsWith('incorrect_for_') && block.harvestTools &&
    Object.keys(block.harvestTools).every(id => bot.registry.items[id]?.name.endsWith('_pickaxe'))
    ? Object.create(block, { material: { value: 'mineable/pickaxe' } }) : block
  const levels = Object.entries(effects).map(([name, lvl]) => ({ name, lvl }))
  if (live) {
    const helmet = bot.inventory.slots[bot.getEquipmentDestSlot('head')]
    if (effectsOf(bot, helmet).aqua_affinity) levels.push({ name: 'aqua_affinity', lvl: 1 })
  }
  return source.digTime(type, bot.game?.gameMode === 'creative',
    live && ['water', 'flowing_water'].includes(bot._getBlockAtEyeLevel()?.name),
    live && !bot.entity.onGround, levels, bot.entity?.effects)
}

// Native Mineflayer expects an array for enchants even when a newer
// protocol returns a component object. Feed the same timing to dig and selection.
function liveMiningTime (bot, block) {
  return miningTime(bot, block, bot.heldItem?.type ?? null, effectsOf(bot, bot.heldItem), true)
}

const drops = /^(?:cobblestone|cobbled_deepslate|coal|raw_iron|raw_gold|raw_copper|lapis_lazuli|redstone|diamond|emerald)$/
const bonus = /_ore$|^(?:glowstone|melon|carrots|potatoes|nether_wart|wheat)$/
function harvestTool (bot, block, { requested, ordered = false, travel = false } = {}) {
  if (bot.game?.gameMode === 'creative') return null
  const can = type => !block.canHarvest || !!block.canHarvest(type)
  const free = can(null)
  const speed = (type, ench) => miningTime(bot, block, type, ench)
  const hand = speed(null, {})
  const needsDrop = drops.test(requested)
  const wantsBlock = !travel && !needsDrop && (requested === block.name || ordered) &&
    (/_ore$|glass|^(stone|deepslate|grass_block|ice|bookshelf|glowstone)$/.test(block.name))
  let best = null, plain = null, silkOnly = false
  for (const item of bot.inventory.items()) {
    if (reserved(bot, item)) continue
    if (!item.maxDurability && !plain) plain = item
    if (remaining(item) < 1) continue
    const ok = can(item.type)
    if (!ok && !ordered && !travel) continue
    const ench = effectsOf(bot, item)
    const time = speed(item.type, ench)
    const silk = !!ench.silk_touch
    if (silk && needsDrop && ok && !free) { silkOnly = true; continue }
    const yieldBonus = wantsBlock && silk ? 1000 : !travel && bonus.test(block.name) ? (ench.fortune || 0) : 0
    if (free && time >= hand && !yieldBonus) continue
    // Eligibility comes before speed. For a requested drop, prefer a
    // productive tool over a quicker one that would return the wrong block.
    const rank = [Number(ok), Number(remaining(item) > 1), yieldBonus, -time,
      Number(sameStack(item, bot.heldItem)), Math.min(10000, remaining(item))]
    const i = best ? rank.findIndex((n, i) => n !== best.rank[i]) : -1
    if (!best || (i >= 0 && rank[i] > best.rank[i])) best = { item, rank }
  }
  if (best) return best.item
  if (silkOnly && !ordered && !travel) throw new Error('只有精准采集工具，得不到 ' + requested + '，需要一把不带精准采集的合格工具')
  // Mineflayer's unequip can throw a stack out of a full inventory. Prefer
  // an ordinary stack for hand mining instead; never discard anything.
  return (free && bot.heldItem?.maxDurability) || reserved(bot, bot.heldItem) ? plain : null
}

const pieces = ['helmet', 'chestplate', 'leggings', 'boots', 'shield']
const armor = {
  leather: [1, 3, 2, 1], golden: [2, 5, 3, 1], chainmail: [2, 5, 4, 1], copper: [2, 4, 3, 1],
  iron: [2, 6, 5, 2], diamond: [3, 8, 6, 3], netherite: [3, 8, 6, 3], turtle: [2]
}
function rating (bot, item, piece) {
  if (!item || remaining(item) <= 1) return -1
  const [material, type] = item.name.split('_')
  const score = piece === 4 ? (item.name === 'shield' ? 1 : 0) :
    (type === pieces[piece] && armor[material]?.[piece])
  if (!score) return -1
  const effects = effectsOf(bot, item)
  // Unknown custom items and binding curses should never lock a slot.
  if (effects.binding_curse || effects.curse_of_binding || item.customName || item.customLore ||
      (item.nbt && !item.nbt.value) || (item.componentMap?.has('enchantments') && !item.componentMap.get('enchantments')?.data)) return -1
  const fraction = item.maxDurability ? Math.min(1, remaining(item) / item.maxDurability) : 1
  const bonus = (effects.protection || 0) * 0.46 + (effects.feather_falling || 0) * 0.18 +
    (effects.unbreaking || 0) * 0.07 + (effects.mending || 0) * 0.2 +
    (effects.projectile_protection || 0) * 0.12 + (effects.blast_protection || 0) * 0.13 +
    (effects.fire_protection || 0) * (bot.game?.dimension?.endsWith('the_nether') ? 0.45 : 0.12) +
    ((effects.respiration || 0) + (effects.depth_strider || 0)) * (bot.entity?.isInWater ? 0.6 : 0.1)
  return score + bonus + ({ diamond: 0.35, netherite: 0.62 }[material] || 0) + fraction * 0.27 -
    (fraction < 0.05 || remaining(item) <= 4 ? 2 : 0)
}

function upgrades (bot) {
  const changes = []
  const slots = ['head', 'torso', 'legs', 'feet', 'off-hand']
  for (const [piece, slot] of slots.entries()) {
    if (!bot.getEquipmentDestSlot || !bot.inventory.slots) break
    const dest = bot.getEquipmentDestSlot(slot)
    const current = bot.inventory.slots[dest]
    const protectedGold = current?.name.startsWith('golden_') && bot.game?.dimension?.endsWith('the_nether')
    if (current && (protectedGold || current.customName || current.customLore ||
        (piece === 4 && current.name !== 'shield') || (piece !== 4 && !current.name.endsWith('_' + pieces[piece])) ||
        effectsOf(bot, current).binding_curse || effectsOf(bot, current).curse_of_binding)) continue
    let best = current ? rating(bot, current, piece) + 0.12 : 0
    let item
    for (const candidate of bot.inventory.items()) {
      if (reserved(bot, candidate)) continue
      const score = rating(bot, candidate, piece)
      if (score > best) { best = score; item = candidate }
    }
    if (item) changes.push({ slot, dest, item, current })
  }
  return changes
}

module.exports = { effectsOf, harvestTool, liveMiningTime, remaining, sameStack, weaponFor, upgrades }
