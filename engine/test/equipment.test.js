'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { harvestTool, liveMiningTime, weaponFor } = require('../equipment')

function kit (version) {
  const registry = require('prismarine-registry')(version)
  const Block = require('prismarine-block')(registry)
  const Item = require('prismarine-item')(registry)
  const items = []
  const bot = { registry, game: { gameMode: 'survival' }, entity: { onGround: true, effects: {} },
    inventory: { items: () => items, slots: [] }, _getBlockAtEyeLevel: () => null, getEquipmentDestSlot: () => 5 }
  function add (name, effects = {}, left) {
    const item = new Item(registry.itemsByName[name].id, 1)
    if (item.componentMap) {
      const enchantments = Object.entries(effects).map(([key, level]) => ({ id: registry.enchantmentsByName[key].id, level }))
      item.componentMap.set('enchantments', { data: { enchantments } })
      if (left) item.componentMap.set('damage', { data: item.maxDurability - left })
    } else {
      item.enchants = Object.entries(effects).map(([name, lvl]) => ({ name, lvl }))
      if (left) item.durabilityUsed = item.maxDurability - left
    }
    item.slot = 36 + items.length
    items.push(item)
    return item
  }
  const block = name => Block.fromStateId(registry.blocksByName[name].defaultState, 0)
  return { bot, block, add, items }
}

for (const v of ['1.20.1', '1.21.1', '1.21.11', '26.1']) {
  test(v + ' melee chooses a useful axe over a weak sword; same-name enchanted weapons depend on the target', () => {
    const { bot, add, items } = kit(v)
    assert.equal(weaponFor(bot, 'zombie'), null)
    add('bow')
    add('wooden_sword')
    const axe = add('netherite_axe')
    assert.equal(weaponFor(bot, 'zombie').item, axe)
    assert.ok(weaponFor(bot, 'zombie').cooldown >= 1000)
    bot.heldItem = add('diamond_sword')
    assert.equal(weaponFor(bot, 'zombie').item, bot.heldItem)
    const sharp = add('diamond_sword', { sharpness: 4 })
    const bane = add('diamond_sword', { bane_of_arthropods: 5 })
    const smite = add('diamond_sword', { smite: 5 })
    add('netherite_sword', { sharpness: 5 }, 1)
    assert.equal(weaponFor(bot, 'zombie').item, smite)
    assert.equal(weaponFor(bot, 'cave_spider').item, bane)
    assert.equal(weaponFor(bot, 'pillager').item, sharp)
    assert.ok(weaponFor(bot, 'pillager').cooldown >= 625)
    items.splice(items.indexOf(sharp), 1)
    assert.equal(weaponFor(bot, 'cow').item, bot.heldItem)
  })
  test(v + ' melee avoids consuming a two-durability axe when a working sword is present', () => {
    const { bot, add } = kit(v)
    const axe = add('netherite_axe', { sharpness: 5 }, 2)
    assert.equal(weaponFor(bot, 'zombie').item, axe)
    const sword = add('iron_sword')
    assert.equal(weaponFor(bot, 'zombie').item, sword)
  })
  test(v + ' mining checks harvest tiers, efficiency, fortune, silk touch, and actual dig timing', () => {
    const { bot, block, add, items } = kit(v)
    const ore = block('diamond_ore')
    add('golden_pickaxe', { efficiency: 5 })
    assert.equal(harvestTool(bot, ore), null)
    add('iron_pickaxe')
    const diamond = add('diamond_pickaxe')
    assert.equal(harvestTool(bot, ore), diamond)
    const fast = add('iron_pickaxe', { efficiency: 4 })
    assert.equal(harvestTool(bot, ore), fast)
    bot.heldItem = fast
    const delay = liveMiningTime(bot, ore)
    bot.heldItem = diamond
    assert.ok(delay < liveMiningTime(bot, ore))
    const fortune = add('iron_pickaxe', { fortune: 3 })
    const silk = add('netherite_pickaxe', { silk_touch: 1, efficiency: 5 })
    assert.equal(harvestTool(bot, ore, { requested: 'diamond' }), fortune)
    assert.equal(harvestTool(bot, ore, { requested: 'diamond_ore' }), silk)
    // Both fast picks take two ticks on stone. Keep the more durable one.
    assert.equal(harvestTool(bot, block('stone'), { requested: 'cobblestone' }), fast)
    items.splice(0, items.length, silk)
    assert.throws(() => harvestTool(bot, ore, { requested: 'diamond' }), /精准采集/)
    assert.equal(harvestTool(bot, ore, { ordered: true }), silk)
  })
  test(v + ' tools match wood, dirt, leaves and path clearing; ordinary items do not displace a suitable tool', () => {
    const { bot, block, add } = kit(v)
    add('bread')
    bot.heldItem = add('diamond_sword')
    const axe = add('iron_axe')
    const shovel = add('stone_shovel')
    const shears = add('shears')
    assert.equal(harvestTool(bot, block('oak_log')), axe)
    assert.equal(harvestTool(bot, block('oak_door'), { ordered: true }), axe)
    assert.equal(harvestTool(bot, block('dirt'), { travel: true }), shovel)
    assert.equal(harvestTool(bot, block('oak_leaves'), { travel: true }), shears)
    assert.equal(harvestTool(bot, block('glass')).name, 'bread')
  })
}
