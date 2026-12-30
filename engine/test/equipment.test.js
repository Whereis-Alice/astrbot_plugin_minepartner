'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { harvestTool, liveMiningTime, weaponFor, upgrades } = require('../equipment')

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
  test(v + ' food fits hunger and health without consuming a pending handover', () => {
    const { food } = require('../skills')
    const { beginProduct, endProduct } = require('../delivery')
    const { bot, add } = kit(v)
    const bread = add('bread')
    const steak = add('cooked_beef')
    bot.food = 15
    bot.health = 20
    assert.equal(food(bot), bread)
    bot.health = 11
    assert.equal(food(bot), steak)
    const step = { product: 'meal', item: 'golden_carrot', count: 1 }
    beginProduct(bot, step)
    add('golden_carrot')
    endProduct(bot, step)
    assert.equal(food(bot), steak)
  })
  test(v + ' pending tools and armor are not used before handover', () => {
    const { beginProduct, endProduct } = require('../delivery')
    const { bot, block, add } = kit(v)
    const old = add('iron_pickaxe')
    for (const item of ['diamond_pickaxe', 'diamond_helmet', 'netherite_sword']) {
      const step = { product: item, item, count: 1 }
      beginProduct(bot, step)
      add(item)
      endProduct(bot, step)
    }
    assert.equal(weaponFor(bot, 'zombie').item, old)
    assert.equal(harvestTool(bot, block('stone')), old)
    assert.deepEqual(upgrades(bot), [])
  })
  test(v + ' armor uses protection and durability; preserves elytra, binding and nether gold', () => {
    const { bot, add } = kit(v)
    bot.getEquipmentDestSlot = slot => ({ head: 5, torso: 6, legs: 7, feet: 8, 'off-hand': 45 })[slot]
    const current = bot.inventory.slots
    current[5] = { name: 'golden_helmet' }
    current[6] = { name: 'elytra' }
    current[8] = { name: 'iron_boots' }
    add('diamond_helmet')
    add('netherite_chestplate')
    add('netherite_leggings', { binding_curse: 1 })
    add('netherite_boots', {}, 2)
    add('iron_boots', { protection: 4 })
    assert.deepEqual(upgrades(bot).map(ch => ch.item.name), ['diamond_helmet', 'iron_boots'])
    bot.game.dimension = 'the_nether'
    assert.deepEqual(upgrades(bot).map(ch => ch.slot), ['feet'])
  })
  test(v + ' crafted gear is delivered by verified slot without losing a worn, enchanted duplicate', async () => {
    const { beginProduct, endProduct, selectStacks, tossSelected } = require('../delivery')
    const { bot, add, items } = kit(v)
    const { Vec3 } = require('vec3')
    const old = add('iron_pickaxe', { fortune: 3 }, 69)
    old.slot = 9
    const step = { product: 'lot-1', item: old.name, count: 1, player: 'Alex' }
    beginProduct(bot, step)
    const made = add('iron_pickaxe')
    made.slot = 36
    endProduct(bot, step)
    const rows = selectStacks(bot, step)
    assert.deepEqual(rows.map(r => r.slot), [36])
    assert.equal(selectStacks(bot, { ...step, product: null, select: 'fortune' })[0].slot, 9)
    assert.throws(() => selectStacks(bot, { ...step, product: null, select: 'plain' }), /等待交付/)
    const spare = add('iron_pickaxe')
    spare.slot = 40
    assert.equal(selectStacks(bot, { ...step, product: null, select: 'plain' })[0].slot, 40)
    items.pop()
    items.pop()
    assert.throws(() => selectStacks(bot, step), /新制物品/)
    items.push(made)
    bot.inventory.slots[9] = old
    bot.inventory.slots[36] = made
    bot.entity.position = new Vec3(0, 64, 0)
    bot.world = { raycast: () => null }
    const target = { position: new Vec3(1, 64, 0), isValid: true }
    bot.players = { Alex: { username: 'Alex', entity: target } }
    const clicks = []
    bot.clickWindow = async (...args) => clicks.push(args)
    target.position.x = 8
    await assert.rejects(tossSelected({ check () {}, bot, wait: p => p }, step, rows, target), /接收人/)
    assert.deepEqual(clicks, [])
    assert.throws(() => selectStacks(bot, { ...step, product: null, select: 'plain' }), /等待交付/)
    target.position.x = 1
    await tossSelected({ check () {}, bot, wait: p => p }, step, rows, target)
    assert.deepEqual(clicks, [[36, 1, 4]])
    assert.throws(() => selectStacks(bot, step), /核对/)
    beginProduct(bot, step)
    old.slot = 22
    endProduct(bot, step)
    assert.throws(() => selectStacks(bot, step), /新制物品/)
  })

  test(v + ' a second player or a container cannot take the pending pick, but spare stock still works', async () => {
    const { beginProduct, endProduct, selectStacks } = require('../delivery')
    const { Skills } = require('../skills')
    const { bot, add } = kit(v)
    const a = { op: 'give', product: 'a', item: 'iron_pickaxe', count: 1, player: 'Alex' }
    const b = { op: 'give', item: a.item, count: 1, player: 'Steve' }
    beginProduct(bot, a)
    const pick = add(a.item)
    endProduct(bot, a)
    assert.throws(() => selectStacks(bot, b), /等待交付/)
    assert.equal(selectStacks(bot, a)[0].slot, pick.slot)
    bot.currentWindow = { inventoryStart: 54 }
    const shifted = Object.assign(Object.create(pick), { slot: 54 + pick.slot - 9 })
    assert.throws(() => selectStacks(bot, { ...b, op: 'store' }, [shifted]), /等待交付/)
    assert.equal(selectStacks(bot, { ...b, op: 'take' }, [pick])[0].slot, pick.slot)
    bot.currentWindow = null
    const spare = add(a.item)
    assert.equal(selectStacks(bot, b)[0].slot, spare.slot)
    bot.heldItem = pick
    let selected
    bot.equip = async i => { selected = i }
    await Skills.prototype.equip.call({ bot, check () {}, wait: p => p }, pick.name)
    assert.equal(selected, spare)
  })
  test(v + ' merged stack requires both current slot growth and a live net increase', () => {
    const { beginProduct, endProduct, selectStacks } = require('../delivery')
    const { bot, add } = kit(v)
    const step = { op: 'give', item: 'torch', count: 8, product: 'torches' }
    const stack = add('torch')
    stack.count = 16
    beginProduct(bot, step)
    stack.count += 8
    endProduct(bot, step)
    assert.equal(selectStacks(bot, step)[0].count, 8)
    stack.count -= 1
    assert.throws(() => selectStacks(bot, step), /新制物品/)
    stack.count = 16
    add('torch').count = 8
    assert.throws(() => selectStacks(bot, step), /新制物品/)
    const another = { ...step, product: 'more' }
    beginProduct(bot, another)
    stack.count += 8
    endProduct(bot, another)
    bot.inventory.items().pop()
    assert.throws(() => selectStacks(bot, another), /新制物品/)
  })
  test(v + ' storing spare stock from a merged stack keeps the reserved handover verifiable', async () => {
    const { beginProduct, endProduct, selectStacks } = require('../delivery')
    const { Skills } = require('../skills')
    const { bot } = kit(v)
    const step = { op: 'give', item: 'torch', count: 8, product: 'torches' }
    const windows = require('prismarine-windows')(bot.registry)
    const Item = require('prismarine-item')(bot.registry)
    bot.inventory = windows.createWindow(0, 'minecraft:inventory', 'Inventory')
    const stack = new Item(bot.registry.itemsByName.torch.id, 16)
    bot.inventory.updateSlot(36, stack)
    beginProduct(bot, step)
    stack.count += 8
    endProduct(bot, step)
    // Mineflayer copies a container's inventory back to the player on close.
    const window = windows.createWindow(1, 'minecraft:generic_9x6', 'Chest', 54)
    const live = Item.fromNotch(Item.toNotch(stack))
    window.updateSlot(window.inventoryStart + stack.slot - 9, live)
    window.close = () => {
      stack.count = live.count
      bot.currentWindow = null
    }
    bot.openContainer = async () => (bot.currentWindow = window)
    const skills = { bot, findVisible: async () => ({}), reach: p => p, check () {}, wait: p => p }
    const store = count => Skills.prototype.station.call(skills, { op: 'store', item: step.item, count })
    await assert.rejects(store(17), /等待交付/)
    bot.transfer = async () => {}
    await assert.rejects(store(16), /没有核实/)
    assert.equal(stack.count, 24)
    bot.transfer = async ({ sourceStart, count }) => {
      assert.equal(sourceStart, live.slot)
      live.count -= count
    }
    await store(16)
    assert.equal(stack.count, 8)
    assert.equal(selectStacks(bot, step)[0].count, 8)
  })
  test(v + ' independent deliveries from the same stack can finish in either order', async () => {
    const { beginProduct, endProduct, selectStacks, tossSelected } = require('../delivery')
    const { Vec3 } = require('vec3')
    for (const order of [[0, 1], [1, 0]]) {
      const { bot, add } = kit(v)
      const stack = add('torch')
      bot.inventory.slots[stack.slot] = stack
      bot.entity.position = new Vec3(0, 64, 0)
      bot.world = { raycast: () => null }
      bot.players = {}
      bot.clickWindow = async (slot, button, mode) => {
        assert.deepEqual([slot, button, mode], [stack.slot, 0, 4])
        stack.count--
      }
      const steps = ['Alex', 'Steve'].map((player, i) => {
        const step = { op: 'give', item: stack.name, player, count: (i + 1) * 4, product: 'lot-' + i }
        bot.players[player] = { username: player, entity: { position: new Vec3(1, 64, 0), isValid: true } }
        beginProduct(bot, step)
        stack.count += step.count
        endProduct(bot, step)
        return step
      })
      assert.throws(() => selectStacks(bot, { op: 'give', item: stack.name, count: 2 }), /等待交付/)
      for (const i of order) {
        const s = steps[i]
        await tossSelected({ bot, check () {}, wait: p => p }, s, selectStacks(bot, s), bot.players[s.player].entity)
      }
      assert.equal(stack.count, 1)
    }
  })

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
