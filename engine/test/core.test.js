'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const { Vec3 } = require('vec3')
const { Controller, safeExit } = require('../controller')
const { demand, supplies } = require('../workshop')
const { checkTarget, validate } = require('../connector')
const { runCommand, safeChat, checkPoint, readable } = require('../safety')
const { templates, blueprint, buildOrder, survey } = require('../blueprints')
const { Skills, food } = require('../skills')
const { attachChat, CHANNEL } = require('../senses')
const uuid = 'ab'.repeat(16)
const cfg = {
  host: 'localhost', port: 25565, auth: 'offline', username: 'Scout',
  commands: ['weather','time','give','tp'], max_blocks: 160, max_range: 80,
  follow_distance: 3, auto_eat: true, retreat_hp: 7, auto_defend: true
}
const point = (x,z=0) => new Vec3(x, 64, z)
const entity = (x,name='zombie') => ({ name, height: 1.8, isValid: true, position: point(x) })
function setup () {
  const hist = []
  const items = ['bread','rotten_flesh','spider_eye'].map((name,i)=>({name,count:3+i}))
  const bot = Object.assign(new EventEmitter(), {
    _client: new EventEmitter(), entity: entity(0,'player'), entities: {}, game: { dimension:'overworld' },
    username:'Scout', players:{ Alex:{ username:'Alex', uuid, entity: entity(8,'player') } },
    inventory:{ items:()=>items }, health:20, food:20, isAlive:true, version:'1.20.4',
    registry:{ blocksByName:{ oak_log:{id:1} }, itemsByName:{ oak_log:{id:1} } },
    pathfinder:{setGoal:goal=>hist.push(['goal',goal])},
    blockAt: p => p.y < 64 ? {name:'stone',boundingBox:'block'} : {name:'air', boundingBox:'empty'},
    setControlState:(k,v)=>hist.push([k,v]), clearControlStates:()=>hist.push(['clear']),
    equip:async item=>hist.push(['equip',item.name]), consume:async()=>hist.push(['eat']),
    lookAt:async()=>{}, swingArm:()=>hist.push(['wave']), world:{raycast:()=>null},attack:e=>hist.push(['attack',e.name]),
    chat:t=>hist.push(['chat',t]),whisper:(to,t)=>hist.push(['dm',to,t])
  })
  const c = new Controller(bot,{ ...cfg },(k,v)=>hist.push([k,v]))
  c.ready = true
  const tick = () => { c.tick(); c.tick() }
  return {bot,c,hist,items,tick}
}
const settle = () => new Promise(resolve=>setImmediate(resolve))

test('real Java recipes expand bounded intermediate steps and protect reserved logs',()=>{
  const registry=require('prismarine-registry')('1.20.4')
  const R=require('prismarine-recipe')(registry).Recipe
  const items=[{name:'oak_log',count:20}]
  const bot={registry,recipesAll:(id)=>R.find(id,null),inventory:{items:()=>items}}
  const bridge=supplies(bot,cfg,'bridge')
  assert.deepEqual(bridge.missing,{});assert.ok(bridge.table)
  assert.deepEqual(bridge.summary.at(-1),['oak_fence',18])
  const pick=demand(bot,{wooden_pickaxe:1},true)
  assert.deepEqual(pick.summary.at(-1),['wooden_pickaxe',1])
  assert.ok(pick.summary.some(([item])=>item==='stick'))
  assert.deepEqual(supplies(bot,cfg,'cabin').missing,{glass:3,cobblestone:25})
  items[0].count=12
  assert.equal(supplies(bot,cfg,'cabin').missing.oak_planks,31)
  assert.throws(()=>demand(bot,{tnt:1},true))
})

test('offline safety reflexes prefer creeper escape over nearby combat',async()=>{
  const {c,bot,tick,hist} = setup()
  bot.entities = { one:entity(1), two:entity(5,'creeper') }
  tick(); await settle()
  assert.equal(c.reflex,'避险')
  assert.ok(hist.some(h=>h[0]==='goal' && h[1]))
  assert.ok(!hist.some(h=>h[0]==='attack'))
  assert.ok(safeExit(bot,bot.entities.two).x<0)
  c.stop(true); hist.length=0; tick()
  assert.equal(hist.length,0)
})
test('surface when air is low and release jump afterwards',()=>{
  const {bot,tick,hist,c}=setup()
  bot.entity.isInWater = true; bot.oxygenLevel = 7; tick()
  assert.equal(c.reflex,'上浮'); assert.deepEqual(hist.at(-1),['jump',true])
  bot.entity.isInWater=false; tick()
  assert.deepEqual(hist.at(-1),['jump',false])
})
test('defence is restricted to hostile mobs and attack has cooldown',async()=>{
  const {bot,tick,hist}=setup()
  bot.entities={player:{...entity(1),type:'player'},animal:entity(1.2,'cow'),mob:entity(2)}
  tick(); await settle(); tick(); await settle()
  assert.deepEqual(hist.filter(h=>h[0]==='attack'),[['attack','zombie']])
})
test('solid blocks between the bot and a mob prevent attacks',async()=>{
  const {bot,tick,hist}=setup()
  bot.entities={mob:entity(2)}
  bot.world.raycast=()=>({intersect:new Vec3(1,65.2,0)})
  tick(); await settle()
  assert.ok(!hist.some(h=>h[0]==='attack'))
})
test('eating uses safe foods and respects emergency stop while equipping',async()=>{
  const {bot,tick,hist,c,items}=setup()
  bot.food=8; tick(); await settle()
  assert.equal(hist.some(h=>h[0]==='eat'),true)
  items.shift(); assert.equal(food(bot),undefined)
  hist.length=0; items.push({name:'apple',count:1}); c.lastEat=0
  tick(); c.stop(); await settle()
  assert.equal(hist.some(h=>h[0]==='eat'),false)
})
test('escort does not follow the same name with a different UUID and expires',()=>{
  const {bot,c,tick,hist}=setup()
  assert.throws(()=>c.setEscort('guard','Alex','f'.repeat(32)))
  c.setEscort('follow','Alex',uuid);tick()
  assert.ok(c.followEntity)
  bot.players.Alex.uuid='f'.repeat(32);tick()
  assert.equal(c.followEntity,null); assert.ok(c.escort.lost)
  c.escort.lost-=91000; tick()
  assert.equal(c.escort,null);assert.equal(hist.filter(h=>h[0]==='notice').length,2)
})
test('persona cues identify the escorted player and stop with escort',async()=>{
  const {bot,c,tick,hist}=setup()
  c.setEscort('guard','Alex',uuid)
  const alex=bot.players.Alex
  delete bot.players.Alex;tick();tick()
  bot.players.Alex=alex;tick()
  bot.entities={mob:entity(2)};tick(); await settle()
  bot.entities={mob:entity(4,'creeper')};tick();tick()
  const cues=hist.filter(row=>row[0]==='reaction').map(row=>row[1])
  assert.deepEqual(cues.map(v=>v.kind),['lost','found','defend','danger'])
  assert.ok(cues.every(v=>v.uuid===uuid && v.player==='Alex'))
  c.stop();tick()
  assert.equal(hist.filter(row=>row[0]==='reaction').length,4)
})
test('guard stops pursuing a mob which leaves the protected area',()=>{
  const {bot,c,tick,hist}=setup()
  bot.players.Alex.entity.position=point(3)
  c.setEscort('guard','Alex'); bot.entities={mob:entity(6)};tick()
  assert.ok(c.pursuing);bot.entities={};tick()
  assert.equal(c.pursuing,null);assert.deepEqual(hist.filter(h=>h[0]==='goal').at(-1),['goal',null])
})
test('a cancelled asynchronous action never resumes the previous job',async()=>{
  const {hist,c}=setup()
  c.start({id:'cancel',actions:[{op:'wave',player:'Alex'},{op:'follow',player:'Alex'}]})
  c.stop();await settle()
  assert.equal(c.job,null);assert.equal(c.escort,null)
  assert.equal(hist.filter(h=>h[0]==='result').length,1)
  assert.ok(hist.find(h=>h[0]==='result')[1].cancelled)
})
test('storage, dimensions, item use and command grammar are checked in the engine',async()=>{
  const {bot,c,hist}=setup()
  const job=c.job={controller:new AbortController(),until:Date.now()+1000}
  const skills=new Skills(c,job)
  await assert.rejects(skills.perform({op:'take',item:'bread',count:1}),/关闭/)
  bot.game.dimension='the_nether'; await assert.rejects(skills.perform({op:'sleep'}),/主世界/)
  await assert.rejects(skills.perform({op:'give',player:'Alex',uuid:'f'.repeat(32),item:'bread',count:1}),/身份/)
  for(const p of [[1,320,2],[1000,64,2],[1,60,null],[0,0,0,0]]) assert.throws(()=>checkPoint(bot,cfg,p))
  for(const t of ['op Alex','tp @s Unknown','give @s tnt 1','weather clear\nstop','time set noon; stop','gamemode creative @s','give @s constructor 1']) assert.throws(()=>runCommand(bot,cfg,t,true))
  assert.throws(()=>runCommand(bot,cfg,'weather clear',false))
  runCommand(bot,cfg,'tp @s Alex',true);assert.deepEqual(hist.at(-1),['chat','/tp @s Alex'])
  safeChat(bot,' /op Alex'); assert.ok(!hist.at(-1)[1].startsWith('/'))
  assert.throws(()=>safeChat(bot,'hello','Alex','a'.repeat(32)))
  assert.ok(!readable(new Error('token=abcdef')).includes('abcdef'))
})
test('admin construction permits keep only, checks volume, loaded material, players and range', () => {
  const { bot, hist } = setup()
  const options = { ...cfg, commands: ['fill', 'setblock'], allow_build: true }
  const line = 'fill -4 64 1 0 64 3 oak_log keep'
  runCommand(bot, options, line, true)
  assert.deepEqual(hist.at(-1), ['chat', '/' + line])
  for (const t of ['fill -4 64 1 0 64 3 oak_log replace','fill -4 64 1 0 80 40 oak_log keep',
    'setblock 0 64 0 oak_log keep','setblock 8 65 0 oak_log keep','setblock 2 64 1 tnt keep',
    'setblock 2 64 1 glass keep','setblock 1 320 0 oak_log keep','setblock 90 64 0 oak_log keep']) {
    assert.throws(() => runCommand(bot, options, t, true))
  }
  assert.throws(() => runCommand(bot, { ...options, allow_build: false }, line, true))
  assert.throws(() => runCommand(bot, options, line, false))
})
test('gear fills empty armor slots from plain items without replacing existing gear', async () => {
  const { bot, c, items } = setup()
  const job = c.job = { controller: new AbortController(), until: Date.now() + 1500 }
  bot.getEquipmentDestSlot = name => ({ head: 5, torso: 6, legs: 7, feet: 8, 'off-hand': 45 })[name]
  bot.inventory.slots = { 6: { name: 'elytra' } }
  items.push({ name: 'iron_boots' }, { name: 'diamond_boots' }, { name: 'shield' },
    { name: 'netherite_chestplate' }, { name: 'iron_helmet', nbt: {} }, { name: 'diamond_leggings', componentMap: new Map([['enchantments', {}]]) })
  bot.equip = async (item, dest) => { bot.inventory.slots[bot.getEquipmentDestSlot(dest)] = item }
  await new Skills(c, job).perform({ op: 'gear' })
  assert.deepEqual(Object.values(bot.inventory.slots).map(item => item.name), ['elytra', 'diamond_boots', 'shield'])
})
test('a different controller cannot inherit an old escort', async () => {
  const { c } = setup()
  c.setEscort('follow', 'Alex')
  c.start({ id: 'next', handover: true, actions: [{ op: 'wave', player: 'Alex' }] })
  assert.equal(c.escort, null)
  c.stop(); await settle()
})
test('all template permutations preserve their exact placements and quotas',()=>{
  for(const name of Object.keys(templates)) {
    const d=blueprint({name},160),order=buildOrder(d.cells,d.height,name)
    const keys=xs=>xs.map(c=>[c.x,c.y,c.z,c.item].join()).sort()
    assert.deepEqual(keys(order),keys(d.cells))
    assert.equal(new Set(keys(order)).size,order.length)
    assert.equal(Object.values(d.totals).reduce((a,b)=>a+b),order.length)
    assert.throws(()=>blueprint({name},order.length-1))
  }
  for(const item of ['tnt','barrier','command_block','lava','constructor','end_crystal','water_bucket']) assert.throws(()=>blueprint({op:'design',design:{palette:{A:item},layers:[['A']]}},1))
})
test('survey checks loaded cells, skips existing blocks and computes shortages',()=>{
  const {bot}=setup()
  const step={op:'design',pos:[0,64,0],design:{palette:{A:'oak_log'},layers:[['AAA']]}}
  bot.blockAt=p=>({name:p.x===0?'oak_log':'air'})
  const plan=survey(bot,cfg,step)
  assert.deepEqual(plan.missing,{oak_log:2});assert.equal(plan.todo.length,2)
  bot.blockAt=()=>({name:'chest'});assert.throws(()=>survey(bot,cfg,step),/占用/)
  bot.blockAt=()=>null;assert.throws(()=>survey(bot,cfg,step),/加载/)
})
test('connector only permits encrypted or loopback transport and its pinned destination',()=>{
  const base={...cfg,url:'wss://example.org/minepartner',token:'a'.repeat(43)}
  validate(base); validate({...base,url:'ws://127.0.0.1:1234/minepartner'})
  for(const url of ['http://localhost/','ws://example.com/','wss://user@example.com/','wss://example.com/?token=x']) assert.throws(()=>validate({...base,url}))
  assert.throws(()=>checkTarget({...cfg,host:'other.example'},base))
  const panel={...cfg,allow_storage:true};checkTarget(panel,base)
  assert.deepEqual(panel.commands,[]);assert.equal(panel.allow_storage,false)
})
test('paper messages require a matching identity, typed chat beats formatted text',()=>{
  const {bot,hist}=setup()
  attachChat(bot,{paper_channel:true,legacy_chat:true},(k,d)=>hist.push(d))
  const send=id=>bot._client.emit('custom_payload',{channel:CHANNEL,data:Buffer.from(['dm',id,'Alex','hey'].join('\n'))})
  send('c'.repeat(32));assert.equal(hist.length,0)
  send(uuid); send(uuid);assert.equal(hist.length,1);assert.equal(hist[0].private,true)
  bot.emit('messagestr','<Alex> hello','system');assert.equal(hist.at(-1).uuid,'')
  bot.registry.chatFormattingById={0:{name:'minecraft:chat'}}
  const n=hist.length
  bot._client.emit('playerChat',{sender:uuid,type:0,plainMessage:'conflicting target',targetName:'Scout'})
  assert.equal(hist.length,n)
  bot._client.emit('playerChat',{sender:uuid,type:0,plainMessage:'come here'})
  assert.equal(hist.at(-1).uuid,uuid)
})
