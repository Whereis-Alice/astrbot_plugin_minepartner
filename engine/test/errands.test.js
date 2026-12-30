'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { Vec3 } = require('vec3')
const { Skills } = require('../skills')
const { supplyDoor } = require('../doors')

function lab () {
  const position = new Vec3(0, 64, 0)
  const e = { position: position.offset(4, 0, 0), isValid: true, username: 'Alex', height: 1.8 }
  const bot = {
    entity: { position }, game: { gameMode: 'survival', minY: -64, height: 384 },
    registry: require('prismarine-registry')('1.20.1'), players: { Alex: { entity: e, username: 'Alex', uuid: 'a'.repeat(32) } },
    world: { raycast: () => null }, lookAt: async () => {}, findBlocks: () => []
  }
  const job = { id: 'test', until: Date.now() + 5000, controller: new AbortController(), actions: [], index: 0 }
  const owner = { bot, job, ready: true, cfg: { max_range: 64, allow_dig: true }, meet () { this.met = true } }
  const skills = new Skills(owner, job)
  return { bot, e, skills, owner }
}

test('come catches up to the new position before claiming arrival', async () => {
  const { bot, e, skills, owner } = lab()
  let walks = 0
  skills.walk = async () => {
    bot.entity.position = e.position.offset(-1, 0, 0)
    if (++walks === 1) e.position = e.position.offset(20, 0, 0)
  }
  await skills.perform({ op: 'come', player: 'Alex' })
  assert.equal(walks, 2)
  assert.equal(owner.met, true)
  owner.met = false
  skills.walk = async () => { e.position = e.position.offset(6, 0, 0) }
  e.position = e.position.offset(20, 0, 0)
  await assert.rejects(skills.perform({ op: 'come', player: 'Alex' }), /走远|距离|抵达|遮挡/)
  assert.equal(owner.met, false)
})

test('a stray oak plank does not force an oak door in a birch forest', async () => {
  for (const request of [undefined, 'wooden_door', 'oak_door']) {
    const { bot, skills } = lab()
    const stock = { crafting_table: 1, oak_planks: 1 }
    bot.inventory = { items: () => Object.entries(stock).map(([name, count]) => ({ name, count })) }
    skills.collect = async ({ item }) => {
      if (!['logs', 'birch_log'].includes(item)) throw new Error('没看到匹配树干')
      stock.birch_log = (stock.birch_log || 0) + 1
    }
    skills.produce = async ({ item }) => { assert.equal(stock.birch_log, 2); stock[item] = 3 }
    if (request === 'oak_door') await assert.rejects(supplyDoor(skills, request), /缺同种/)
    else assert.equal(await supplyDoor(skills, request), 'birch_door')
  }
})
