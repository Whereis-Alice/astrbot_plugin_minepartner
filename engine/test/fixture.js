'use strict'

// A protocol-only loopback fixture. No game executable, third-party server or account.
const mc = require('minecraft-protocol')
const nbt = require('prismarine-nbt')
const { Vec3 } = require('vec3')
const version = process.argv[2] || '1.20.4'
const data = require('minecraft-data')(version)
const Chunk = require('prismarine-chunk')(version)
const chunk = new Chunk()
for (let x = 0; x < 16; x++) for (let z = 0; z < 16; z++) chunk.setBlockStateId(new Vec3(x, 63, z), data.blocksByName.stone.defaultState)
const uuid = '00000001-2222-3333-4444-555555555555'
const server = mc.createServer({ 'online-mode': false, host: '127.0.0.1', port: 0, version })
const out = msg => process.stdout.write(JSON.stringify(msg) + '\n')
let peer
let stock = Array(46).fill(null)
let workshopOnly = false
let woodland = false
let quarry = false
const kiln = [null, null, null]
let heat = 0, smelting = false
let denied = false
const items = ['oak_log', 'oak_planks', 'glass', 'cobblestone', 'stone_bricks', 'oak_fence', 'iron_axe', 'iron_pickaxe']
const Item = require('prismarine-item')(version)
const stacks = items.map(name => new Item(data.itemsByName[name].id, data.itemsByName[name].stackSize))
const placed = new Map()
let door, recordRoute = false, bedAck, bedX = 10, bedZ = 5
function setDoor (open) {
  const Block = require('prismarine-block')(version)
  const { name, x, z } = door
  for (const half of ['lower', 'upper']) {
    const location = new Vec3(x, half === 'lower' ? 64 : 65, z)
    const block = Block.fromProperties(data.blocksByName[name].id, { facing: 'east', open, half, hinge: 'left', powered: false }, 0)
    placed.set(location.toString(), name)
    peer.write('block_change', { location, type: block.stateId })
  }
  door.open = open
}
const directions = [[0,-1,0],[0,1,0],[0,0,-1],[0,0,1],[-1,0,0],[1,0,0]]
function giveItems (raw = false) {
  const slots = Array(46).fill(null)
  stacks.forEach((item,index) => { slots[36+index] = item })
  if (raw) slots[37] = null
  stock = slots.map(i => i && new Item(i.type, i.count))
  peer.write('window_items', { windowId: 0, stateId: 1, items: slots.map(item => Item.toNotch(item)), carriedItem: Item.toNotch(null) })
  peer.write('held_item_slot', { slot: 0 })
}
server.on('listening', () => out({ port: server.socketServer.address().port }))
server.on('error', e => out({ error: e.message }))
const newVersion = data.version.version >= 767
const chatComponent = text => data.version.version >= 765 ? nbt.string(text) : JSON.stringify(text)
const position = { x: 8.5, y: 64, z: 5.5, yaw: 0, pitch: 0, flags: newVersion ? {} : 0, teleportId: 1, dx: 0, dy: 0, dz: 0 }
server.on('playerJoin', client => {
  peer = client
  const login = { ...data.loginPacket, entityId: 7, gameMode: 0, isHardcore: false, viewDistance: 2 }
  client.write('login', login)
  client.write('player_info', { action: { add_player: true, update_listed: true, update_game_mode: true }, data: [
    { uuid: client.uuid, player: { name: client.username, properties: [] }, listed: 1, gamemode: 0 },
    { uuid, player: { name: 'Alex', properties: [] }, listed: 1, gamemode: 0 }
  ] })
  client.write('map_chunk', { x: 0, z: 0, heightmaps: nbt.comp({}), chunkData: chunk.dump(), blockEntities: [], skyLightMask: [], blockLightMask: [], emptySkyLightMask: [], emptyBlockLightMask: [], skyLight: [], blockLight: [] })
  client.write('position', position)
  if (data.version.version < 764) client.write('named_entity_spawn', { entityId: 8, playerUUID: uuid, x: 14.5, y: 64, z: 5.5, yaw: 0, pitch: 0 })
  else client.write('spawn_entity', { entityId: 8, objectUUID: uuid, type: data.entitiesByName.player.id,
    x: 14.5, y: 64, z: 5.5, pitch: 0, yaw: 0, headPitch: 0, objectData: 0, velocity: { x: 0, y: 0, z: 0 } })
  client.write('update_health', { health: 20, food: 19, foodSaturation: 4 })
  // Recognise only the recipes under test. Derive output from the cells the
  // client actually clicked. Inventory and 3x3 workbench have different offsets.
  let xSelf = position.x
  client.on('position', p => { xSelf = p.x })
  client.on('position_look', p => { xSelf = p.x })
  let cursor
  let grid = Array(10).fill(null)
  const syncTable = () => client.write('window_items', { windowId: 1, stateId: 10,
    items: [...grid, ...stock.slice(9, 45)].map(i => Item.toNotch(i)), carriedItem: Item.toNotch(null) })
  function resolveRecipe (id) {
    const pattern = grid.slice(1).map(i => i?.name || '').join(',')
    if (!id && grid.filter(Boolean).length === 1) {
      const input = grid.find(Boolean).name
      if (['oak_log', 'spruce_log', 'birch_log'].includes(input)) return [input.replace('_log', '_planks'), 4]
    }
    if (!id && pattern === 'oak_planks,,oak_planks,,,,,,') return ['stick', 4]
    if (!id && pattern === 'oak_planks,oak_planks,oak_planks,oak_planks,,,,,') return ['crafting_table', 1]
    if (id === 1 && pattern === 'oak_planks,oak_planks,,oak_planks,oak_planks,,oak_planks,oak_planks,') return ['oak_door', 3]
    if (id === 1 && pattern === 'oak_planks,oak_planks,oak_planks,,stick,,,stick,') return ['wooden_pickaxe', 1]
    if (id === 1 && pattern === 'cobblestone,cobblestone,cobblestone,,stick,,,stick,') return ['stone_pickaxe', 1]
    if (id === 1 && pattern === 'iron_ingot,iron_ingot,iron_ingot,,stick,,,stick,') return ['iron_pickaxe', 1]
    if (id === 1 && pattern === 'cobblestone,cobblestone,cobblestone,cobblestone,,cobblestone,cobblestone,cobblestone,cobblestone') return ['furnace', 1]
    if (!id && pattern === 'coal,,stick,,,,,,') return ['torch', 4]
    return null
  }
  client.on('window_click', packet => {
    const id = packet.windowId
    if (id === 2) {
      for (const change of packet.changedSlots) {
        const item = Item.fromNotch(change.item)
        if (change.location >= 3) stock[change.location + 6] = item
        else if (change.location >= 0) kiln[change.location] = item
      }
      if (packet.slot === 2) out({ tookOutput: true })
      if (!smelting && ['raw_iron', 'deepslate_iron_ore', 'iron_ore'].includes(kiln[0]?.name) && !kiln[2]) {
        const n = kiln[0].count
        const fuel = heat + (kiln[1] && ['coal', 'charcoal', 'oak_planks'].includes(kiln[1].name)
          ? kiln[1].count * (kiln[1].name === 'oak_planks' ? 1.5 : 8) : 0)
        if (fuel < n) return
        smelting = true
        out({ smelting: n, fuel: kiln[1]?.name || 'heat' })
        setTimeout(() => {
          if (peer !== client) return
          smelting = false
          heat = fuel - n
          kiln[0] = kiln[1] = null
          kiln[2] = new Item(data.itemsByName.iron_ingot.id, n)
          for (let i = 0; i < 3; i++) client.write('set_slot', { windowId: 2, stateId: 12+i, slot: i, item: Item.toNotch(kiln[i]) })
        }, 600)
      }
      return
    }
    if (packet.slot === -999 && packet.mode === 5 && id === 1) return syncTable()
    const direct = !id && packet.mode === 4 && !cursor && packet.slot >= 9
    const drop = direct ? stock[packet.slot] : packet.slot === -999 && cursor
    if (drop) {
      const count = packet.mouseButton === (direct ? 0 : 1) ? 1 : drop.count
      out({ dropped: drop.name, count })
      if (version === '1.20.4') {
        client.write('spawn_entity', { entityId: 27, objectUUID: '00000003-2222-3333-4444-555555555555', type: data.entitiesByName.item.id,
          x: xSelf, y: 65.25, z: position.z, pitch: 0, yaw: 0, headPitch: 0, objectData: 0, velocity: { x: 0, y: 0, z: 0 } })
        client.write('entity_metadata', { entityId: 27, metadata: [{ key: 8, type: 'item_stack', value: Item.toNotch(new Item(drop.type, count, drop.metadata, drop.nbt)) }] })
        client.write('collect', { collectedEntityId: 27, collectorEntityId: 8, pickupItemCount: count })
        client.write('entity_destroy', { entityIds: [27] })
      }
    }
    cursor = Item.fromNotch(packet.cursorItem)
    const result = packet.slot === 0 ? resolveRecipe(id) : null
    for (const c of packet.changedSlots) {
      const item = Item.fromNotch(c.item)
      if (c.location >= (id ? 10 : 9)) stock[c.location - (id ? 1 : 0)] = item
      else if (c.location > 0 && c.location <= (id ? 9 : 4)) grid[c.location] = item
    }
    if (packet.slot < 0 || packet.slot > (id ? 9 : 4)) return
    if (packet.slot === 0) {
      if (result) out({ produced: result[0], count: result[1] })
      else out({ invalidRecipe: grid.slice(1).map(i => i?.name || null) })
      grid = Array(10).fill(null)
    }
    const next = resolveRecipe(id)
    const output = next ? new Item(data.itemsByName[next[0]].id, next[1]) : null
    client.write('set_slot', { windowId: id, stateId: 3, slot: 0, item: Item.toNotch(output) })
  })
  client.on('close_window', packet => { if (packet.windowId === 1) out({ closedTable: true }) })
  let hotbar = 0
  client.on('held_item_slot', packet => { hotbar = packet.slotId })
  client.on('entity_action', packet => {
    if (recordRoute && ['start_sprinting', 'stop_sprinting', 3, 4].includes(packet.actionId)) {
      out({ sprint: packet.actionId === 'start_sprinting' || packet.actionId === 3, xSelf })
    }
    if (packet.actionId === 'stop_sleeping' || packet.actionId === 2) {
      out({ woke: true })
      client.write('animation', { entityId: 7, animation: 2 })
    }
  })
  client.on('block_place', packet => {
    const loc = packet.location
    if (bedAck && loc.y === 64 && loc.z === bedZ && [bedX, bedX + 1].includes(loc.x)) {
      out({ clickedBed: true, xSelf })
      client.write('system_chat', {
        content: JSON.stringify(bedAck === 'plain' ? { text: 'Respawn point set' } : { translate: 'block.minecraft.set_spawn' }),
        isActionBar: false
      })
      if (bedAck === 'night') {
        const key = data.entitiesByName.player.metadataKeys.indexOf('pose')
        client.write('entity_metadata', { entityId: 7, metadata: [{ key, type: 'pose', value: 2 }] })
      }
      return
    }
    if (door && loc.x === door.x && loc.z === door.z && [64, 65].includes(loc.y)) {
      out({ clickDoor: door.name, open: door.open })
      if (!door.denied && door.name !== 'iron_door') setTimeout(() => { if (peer) setDoor(!door.open) }, 220)
      return
    }
    if (placed.get(new Vec3(loc.x, loc.y, loc.z).toString()) === 'crafting_table' && ['1.20.1', '1.20.4'].includes(version)) {
      out({ openedTable: true })
      client.write('open_window', { windowId: 1, inventoryType: version === '1.20.1' ? 11 : 12, windowTitle: chatComponent('Workbench') })
      return syncTable()
    }
    if (placed.get(new Vec3(loc.x, loc.y, loc.z).toString()) === 'furnace' && version === '1.20.1') {
      out({ openedFurnace: true })
      client.write('open_window', { windowId: 2, inventoryType: 13, windowTitle: chatComponent('Furnace') })
      client.write('window_items', { windowId: 2, stateId: 11, items: [...kiln, ...stock.slice(9, 45)].map(i => Item.toNotch(i)), carriedItem: Item.toNotch(null) })
      if (heat > 0) setTimeout(() => {
        if (peer !== client) return
        for (const [property, value] of [[1, 1600], [3, 200], [0, heat * 200]]) {
          client.write('craft_progress_bar', { windowId: 2, property, value })
        }
      }, 30)
      return
    }
    const [x,y,z] = directions[packet.direction]
    const position = new Vec3(loc.x + x,loc.y + y,loc.z + z)
    const it = workshopOnly ? stock[36 + hotbar] : stacks[hotbar]
    const material = it?.name
    if (!material || !data.blocksByName[material] || placed.has(position.toString()) || position.y < 63) return
    if (loc.y !== 63 && !placed.has(new Vec3(loc.x,loc.y,loc.z).toString())) return
    if (material.endsWith('_door')) {
      if (packet.direction !== 1 || position.y !== 64 || placed.has(position.offset(0, 1, 0).toString())) return
      door = { name: material, x: position.x, z: position.z }
      setDoor(false)
    } else {
      placed.set(position.toString(), material)
      client.write('block_change', { location: position, type: data.blocksByName[material].defaultState })
    }
    out({ put: material, pos: position.toString() })
    it.count--
    if (workshopOnly && !it.count) stock[36 + hotbar] = null
    client.write('set_slot', { windowId: 0, stateId: 2, slot: 36 + hotbar, item: Item.toNotch(it.count ? it : null) })
  })
  client.on('block_dig', packet => {
    const { x, y, z } = packet.location
    const key = new Vec3(x,y,z).toString()
    if (recordRoute && packet.status === 0) out({ attemptedDig: key })
    if (packet.status === 2 && placed.has(key)) {
      const block = placed.get(key)
      if (denied) {
        client.write('block_change', { location: packet.location, type: data.blocksByName[block].defaultState })
        return out({ refused: key })
      }
      placed.delete(key)
      client.write('block_change', { location: packet.location, type: 0 })
      out({ dug: key, tool: stock[36 + hotbar]?.name })
      if (quarry) {
        const drop = { stone: 'cobblestone', iron_ore: 'raw_iron', coal_ore: 'coal', oak_log: 'oak_log' }[block]
        const tool = stock[36 + hotbar]
        const valid = !data.blocksByName[block].harvestTools || data.blocksByName[block].harvestTools[tool?.type]
        if (drop && valid) {
          let slot = stock.findIndex(i => i?.name === drop)
          if (slot === -1) slot = stock.findIndex((i, k) => k >= 9 && k <= 44 && !i)
          if (slot !== -1) {
            stock[slot] = new Item(data.itemsByName[drop].id, (stock[slot]?.count || 0) + 1)
            client.write('set_slot', { windowId: 0, stateId: 3, slot, item: Item.toNotch(stock[slot]) })
          }
        }
      }
      if (block.endsWith('_door') && door?.x === x && door?.z === z) {
        const other = new Vec3(x, y === 64 ? 65 : 64, z)
        placed.delete(other.toString())
        client.write('block_change', { location: other, type: 0 })
        door = null
      }
      if (woodland && block === 'oak_log') {
        stock[37] = new Item(data.itemsByName.oak_log.id, (stock[37]?.count || 0) + 1)
        client.write('set_slot', { windowId: 0, stateId: 3, slot: 37, item: Item.toNotch(stock[37]) })
      }
      if (woodland && ['spruce_log', 'birch_log'].includes(block)) {
        const slot = block === 'birch_log' ? 37 : 38
        stock[slot] = new Item(data.itemsByName[block].id, 1)
        client.write('set_slot', { windowId: 0, stateId: 3, slot, item: Item.toNotch(stock[slot]) })
      }
    }
  })
  client.on('use_entity', p => { if (p.mouse === 1) out({ attack: p.target, weapon: stock[36 + hotbar]?.name, slot: hotbar }) })
  client.on('chat_message', p => out({ public: p.message }))
  client.on('chat_command', p => out({ command: p.command }))
  client.on('chat_command_signed', p => out({ command: p.command }))
  client.on('custom_payload', p => { if (p.channel === 'minecraft:register') out({ registration: p.data.toString() }) })
  client.on('position', p => { if (p.x > 9.5) out({ moved: p.x }) })
  client.on('position_look', p => { if (p.x > 9.5) out({ moved: p.x }) })
  for (const name of ['position', 'position_look']) client.on(name, p => {
    if (recordRoute) out({ step: [p.x, p.y, p.z], doorOpen: door?.open })
  })
  client.on('end', () => { if (peer === client) peer = null; out({ left: true }) })
  client.on('error', e => out({ error: e.message }))
  out({ joined: client.username })
})
const input = require('node:readline').createInterface({ input: process.stdin })
input.on('line', line => {
  const { op, text } = JSON.parse(line)
  if (!peer) return
  if (op === 'route') { recordRoute = true; return }
  if (op === 'food') return peer.write('update_health', { health: 20, food: Number(text), foodSaturation: 0 })
  if (op === 'alex') {
    return peer.write('entity_teleport', { entityId: 8, x: Number(text), y: 64, z: 5.5, yaw: 0, pitch: 0, onGround: true })
  }
  if (op === 'bed') {
    const [mode, x0 = '10', z0 = '5'] = text.split(' ')
    bedAck = mode
    bedX = Number(x0)
    bedZ = Number(z0)
    const Block = require('prismarine-block')(version)
    for (const [part, x] of [['foot', bedX], ['head', bedX + 1]]) {
      const block = Block.fromProperties(data.blocksByName.white_bed.id, { facing: 'east', occupied: mode === 'taken', part }, 0)
      peer.write('block_change', { location: new Vec3(x, 64, bedZ), type: block.stateId })
    }
    return
  }
  if (op === 'door') {
    const [name, mode] = text.split(' ')
    door = { name, x: 10, z: 5, denied: mode === 'deny' }
    recordRoute = true
    return setDoor(mode === 'open')
  }
  if (op === 'denyDig') { denied = true; return }
  if (op === 'quarry') {
    quarry = workshopOnly = true
    stock = Array(46).fill(null)
    for (const [i, pair] of text.split(' ').filter(Boolean).entries()) {
      const [name, count] = pair.split(':')
      stock[36 + i] = new Item(data.itemsByName[name].id, Number(count || 1))
    }
    return peer.write('window_items', { windowId: 0, stateId: 1, items: stock.map(item => Item.toNotch(item)), carriedItem: Item.toNotch(null) })
  }
  if (op === 'forest') {
    woodland = workshopOnly = true
    stock = Array(46).fill(null)
    stock[36] = new Item(data.itemsByName.iron_axe.id, 1)
    return peer.write('window_items', { windowId: 0, stateId: 1, items: stock.map(item => Item.toNotch(item)), carriedItem: Item.toNotch(null) })
  }
  if (op === 'kit') {
    workshopOnly = true
    stock = Array(46).fill(null)
    text.split(' ').forEach((spec, i) => {
      const [name, effect, level] = spec.split(':')
      const item = stock[36 + i] = new Item(data.itemsByName[name].id, 1)
      if (effect) {
        if (item.componentMap) {
          const component = { type: 'enchantments', data: {
            enchantments: [{ id: data.enchantmentsByName[effect].id, level: Number(level) }], showTooltip: true
          } }
          item.components = [component]
          item.componentMap.set(component.type, component)
        } else item.enchants = [{ name: effect, lvl: Number(level) }]
      }
    })
    return peer.write('window_items', { windowId: 0, stateId: 1, items: stock.map(item => Item.toNotch(item)), carriedItem: Item.toNotch(null) })
  }
  if (op === 'logs') {
    workshopOnly = true
    stock = Array(46).fill(null)
    if (Number(text)) stock[36] = new Item(data.itemsByName.oak_log.id, Number(text))
    return peer.write('window_items', { windowId: 0, stateId: 1, items: stock.map(item => Item.toNotch(item)), carriedItem: Item.toNotch(null) })
  }
  if (op === 'time') return peer.write('update_time', { age: 8000n, time: BigInt(text) })
  if (op === 'hurt') return peer.write('damage_event', { entityId: 8, sourceTypeId: 0, sourceCauseId: 14, sourceDirectId: 14 })
  if (op === 'dead') return peer.write('entity_status', { entityId: Number(text || 13), entityStatus: 3 })
  if (op === 'mob') {
    const [name, x, z] = text.split(' ')
    return peer.write('spawn_entity', { entityId: 13, objectUUID: '00000002-2222-3333-4444-555555555555', type: data.entitiesByName[name].id,
      x: Number(x), y: 64, z: Number(z), pitch: 0, yaw: 0, headPitch: 0, objectData: 0, velocity: { x: 0, y: 0, z: 0 } })
  }
  if (op === 'clearMob') return peer.write('entity_destroy', { entityIds: [13] })
  if (op === 'angry') {
    const key = data.entitiesByName[text].metadataKeys.indexOf('mob_flags')
    return peer.write('entity_metadata', { entityId: 13, metadata: [{ key, type: 'byte', value: 4 }] })
  }
  if (op === 'resource') {
    const [name, x, y, z] = text.split(' ')
    const location = new Vec3(Number(x), Number(y), Number(z))
    if (name === 'air') placed.delete(location.toString())
    else placed.set(location.toString(), name)
    return peer.write('block_change', { location, type: data.blocksByName[name].defaultState })
  }
  if (op === 'bread') {
    const slots = Array(46).fill(null)
    slots[37] = new Item(data.itemsByName.bread.id, 2)
    stock = slots
    return peer.write('window_items', { windowId: 0, stateId: 1, items: slots.map(item => Item.toNotch(item)), carriedItem: Item.toNotch(null) })
  }
  if (op === 'supply') return giveItems()
  if (op === 'raw') return giveItems(true)
  if (op === 'kick') return peer.end('fixture disconnected')
  if (op === 'bridge_group') return peer.write('custom_payload', { channel: 'minepartner:chat', data: Buffer.from('chat\n' + uuid + '\nAlex\n' + text) })
  if (op === 'paper') return peer.write('custom_payload', { channel: 'minepartner:chat', data: Buffer.from('dm\n' + uuid + '\nAlex\n' + text) })
  if (op === 'hp') return peer.write('update_health', { health: Number(text), food: 18, foodSaturation: 4 })
  if (op === 'player' || op === 'dm') {
    const id = op === 'player' ? 0 : 2
    peer.write('player_chat', { senderUuid: uuid, index: 0, plainMessage: text, timestamp: BigInt(Date.now()), salt: 0n,
      previousMessages: [], filterType: 0, type: newVersion ? { chatType: id } : id, networkName: chatComponent('Alex'),
      networkTargetName: op === 'dm' ? chatComponent(peer.username) : undefined })
  }
})
input.once('close', () => { server.close(); process.exit(0) })
