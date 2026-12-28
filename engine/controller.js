'use strict'

const { goals: G, Movements } = require('mineflayer-pathfinder')
const { Vec3 } = require('vec3')
const { DANGER, HOSTILE, HUNTABLE, SENSITIVE, ensure, findPlayer, readable, uuidOf, visible } = require('./safety')
const { resetSight, glance } = require('./perception')
const { Skills, food, inventory, tuple } = require('./skills')

function safeExit (bot, enemy, distance = 8, dead = null) {
  const p = bot.entity.position.floored()
  let result = null
  let best = -Infinity
  const away = enemy ? p.minus(enemy.position) : new Vec3(0, 0, 0)
  // A retreat from one creeper can lead straight into the next. Score both the
  // destination and the initial direction, using a bounded list of visible mobs.
  const others = Object.values(bot.entities || {}).filter(e => e && e !== enemy && e.isValid &&
    e.type !== 'player' && HOSTILE.has(e.name) && !dead?.has(e) && p.distanceTo(e.position) <= distance + 8)
    .sort((a, b) => p.distanceTo(a.position) - p.distanceTo(b.position)).slice(0, 16)
    .filter(e => visible(bot, e)).map(e => ({
      pos: e.position, radius: ['creeper', 'warden'].includes(e.name) ? 6 : 3,
      start: p.distanceTo(e.position), delta: e.position.minus(p)
    }))
  for (const radius of [distance, Math.floor(distance / 2), 2]) {
    for (let i = 0; i < 12; i++) {
      const theta = i * Math.PI / 6
      const v = p.offset(Math.round(radius * Math.sin(theta)), 0, Math.round(radius * Math.cos(theta)))
      for (const dy of [0, 1, -1]) {
        const t = v.offset(0, dy, 0)
        const floor = bot.blockAt(t.offset(0, -1, 0))
        if (!floor || floor.boundingBox !== 'block' || DANGER.has(floor.name)) continue
        const feet = bot.blockAt(t)
        const head = bot.blockAt(t.offset(0, 1, 0))
        if (!feet || !head || [feet, head].some(b => b.boundingBox !== 'empty' || DANGER.has(b.name) || b.name === 'water')) continue
        const move = t.minus(p)
        let score = enemy ? t.distanceTo(enemy.position) + away.dot(move) * 0.06 - Math.abs(dy) : -radius - Math.abs(dy)
        for (const other of others) {
          const end = t.distanceTo(other.pos)
          const along = Math.min(1, Math.max(0, move.dot(other.delta) / move.dot(move)))
          const closest = move.scaled(along).distanceTo(other.delta)
          score -= Math.max(0, other.radius + 1 - end) * 4
          score -= Math.max(0, Math.min(other.start, other.radius) - closest) * 5
        }
        if (score > best) { result = t; best = score }
        break
      }
    }
  }
  return result
}

class Controller {
  constructor (bot, cfg, emit) {
    this.bot = bot
    this.cfg = cfg
    this.emit = emit
    this.ready = false
    this.job = null
    this.escort = null
    this.sequence = 0
    this.reflex = ''
    this.lastAttack = this.lastExit = this.lastEat = this.lastLook = this.lastPath = this.lastState = this.lastProgress = 0
    this.defending = false
    this.eating = false
    this.escapeUntil = 0
    this.suspended = false
    this.oxygenJump = false
    this.followEntity = this.pursuing = null
    this.stillSince = 0
    this.lastPosition = null
    this.tickN = 0
    this.lastError = 0
    this.lastCue = new Map()
    this.dead = new WeakSet()
    this.battle = null
    this.peaceUntil = 0
    this.attackCooldown = 660
    this.blocking = false
    this.scene = null
    this.lastScene = 0
    this.escapedAt = 0
    this.attacker = null
    this.pursuit = null
    bot.on('entityHurt', (victim, source) => this.onHurt(victim, source))
    bot.on('entityDead', entity => { if (entity) this.dead.add(entity) })
  }

  onHurt (victim, source) {
    const b = this.bot
    if (!this.ready || this.suspended || !this.escort || !victim || !b.isAlive) return
    const player = findPlayer(b, this.escort.player)
    if (!player || player.entity !== victim || uuidOf(player.uuid) !== this.escort.uuid ||
        b.entity.position.distanceTo(victim.position) > 12 || !visible(b, victim)) return
    const now = Date.now()
    // A damage animation alone says nothing about the attacker. Never infer a player target.
    if (this.escort.mode === 'guard' && this.liveMob(source) && visible(b, source)) {
      this.attacker = { entity: source, until: now + 3500 }
    }
    this.cue('hurt', now)
  }

  spawn () {
    const bot = this.bot
    resetSight(bot)
    const moves = new Movements(bot)
    moves.canDig = !!this.cfg.allow_dig
    moves.allow1by1towers = !!this.cfg.allow_build
    moves.allowParkour = true
    moves.canSwim = true
    moves.maxDropDown = 4
    moves.canOpenDoors = true
    moves.scafoldingBlocks = []
    if (moves.allow1by1towers) {
      for (const name of ['dirt', 'cobblestone', 'cobbled_deepslate', 'netherrack', 'oak_planks', 'spruce_planks', 'birch_planks']) {
        const block = bot.registry.blocksByName[name]
        if (block) moves.scafoldingBlocks.push(block.id)
      }
    }
    if (moves.blocksCantBreak) {
      for (const [name, block] of Object.entries(bot.registry.blocksByName || {})) {
        if (block && (name === 'bedrock' || name === 'obsidian' || name === 'crying_obsidian' || SENSITIVE.test(name))) {
          moves.blocksCantBreak.add(block.id)
        }
      }
    }
    for (const name of DANGER) {
      const block = bot.registry.blocksByName[name]
      if (block) moves.blocksToAvoid.add(block.id)
    }
    bot.pathfinder.setMovements(moves)
    bot.pathfinder.thinkTimeout = 4000
    bot.pathfinder.tickTimeout = 25
    bot.pathfinder.searchRadius = this.cfg.max_range
    this.ready = true
    this.state()
  }

  snapshot () {
    const b = this.bot
    if (!this.ready) return { online: false }
    const items = inventory(b)
    const near = this.threat(12)
    const companion = this.escort && findPlayer(b, this.escort.player)
    const together = companion && uuidOf(companion.uuid) === this.escort.uuid && companion.entity?.isValid &&
      b.entity.position.distanceTo(companion.entity.position) <= 12 && visible(b, companion.entity)
    return {
      online: true, name: b.username, version: b.version, mode: b.game.gameMode,
      pos: tuple(b.entity.position), dimension: b.game.dimension, hp: b.health, food: b.food,
      oxygen: b.oxygenLevel ?? 20, time: b.time?.isDay ? '白天' : '夜晚', rain: !!b.isRaining,
      players: Object.keys(b.players).filter(n => n !== b.username).slice(0, 36),
      inventory: items, hand: b.heldItem?.name || '',
      danger: near ? near.name : '', reflex: this.reflex, suspended: this.suspended,
      escort: this.escort && { mode: this.escort.mode, player: this.escort.player, near: !!together, lost: !!this.escort.lost, searching: !!this.escort.searching },
      task: this.job && { id: this.job.id, op: this.job.actions[this.job.index]?.op, step: this.job.index + 1,
        total: this.job.actions.length, progress: this.job.progress, origin: this.job.actions[this.job.index]?.pos },
      ping: b.player?.ping ?? null
    }
  }

  state () { this.lastState = Date.now(); this.emit('state', this.snapshot()) }

  progress (done, total, note) {
    if (!this.job) return
    this.job.progress = { done, total, note }
    if (done === total || Date.now() - this.lastProgress > 600) {
      this.lastProgress = Date.now()
      this.state()
    }
  }

  clearMotion () {
    const b = this.bot
    this.followEntity = this.pursuing = null
    this.oxygenJump = false
    b.pathfinder?.setGoal(null)
    b.clearControlStates()
    if (b.targetDigBlock) b.stopDigging()
    if (b.usingHeldItem || this.blocking) b.deactivateItem()
    this.blocking = false
    if (b.currentWindow) b.currentWindow.close()
  }

  cancel (reason, clearEscort = true) {
    ++this.sequence
    const old = this.job
    this.job = null
    if (old) {
      old.controller.abort(new Error(reason))
      if (old.actions[old.index]?.op === 'fish' && this.ready) this.bot.activateItem()
      this.emit('result', { id: old.id, ok: false, cancelled: true, detail: reason, index: old.index, origin: old.actions[old.index]?.pos })
    }
    this.pursuit = null
    if (clearEscort) {
      this.escort = this.scene = this.battle = this.attacker = null
      this.escapedAt = 0
      this.lastCue.clear()
    }
    this.clearMotion()
    this.defending = this.eating = false
    this.reflex = ''
    this.escapeUntil = 0
  }

  stop (hard = true) {
    this.cancel('已停止')
    this.suspended = hard
    this.state()
  }

  setEscort (mode, name, expected) {
    const p = findPlayer(this.bot, name)
    ensure(p?.uuid && (!expected || uuidOf(p.uuid) === expected) && p.entity?.isValid, '找不到跟随目标或身份已变化')
    this.scene = this.battle = this.attacker = this.pursuit = null
    this.escapedAt = 0
    this.lastScene = 0
    if (mode === 'guard') this.peaceUntil = 0
    this.escort = { mode, player: p.username, uuid: uuidOf(p.uuid), lost: 0 }
    this.followEntity = this.pursuing = null
    this.stillSince = 0
    this.lastPath = 0
  }

  meet (name, expected) {
    // Arriving together allows conversation but does not grant permission to follow.
    if (!expected || (this.escort && this.escort.mode !== 'nearby')) return
    const p = findPlayer(this.bot, name)
    if (!p?.entity || uuidOf(p.uuid) !== expected || !visible(this.bot, p.entity) ||
        this.bot.entity.position.distanceTo(p.entity.position) > 4) return
    this.setEscort('nearby', name, expected)
    this.escort.until = Date.now() + 300000
  }

  start (args) {
    ensure(this.ready && Array.isArray(args.actions) && args.actions.length && args.actions.length <= 8, '无可用任务')
    const first = args.actions[0].op
    if (first === 'stop' || first === 'stay') { this.stop(first === 'stop'); return { stopped: true } }
    ensure(!this.eating && Date.now() >= this.escapeUntil, '正在避险或进食，稍后再试')
    this.cancel('被新任务接替', args.handover === true || ['follow', 'guard', 'go', 'come', 'sleep', 'ride', 'retreat', 'revisit'].includes(first))
    this.suspended = false
    const job = { id: args.id, admin: args.admin === true, actions: args.actions, index: 0,
      progress: null, controller: new AbortController(), until: Date.now() + 900000 }
    this.job = job
    this.state()
    void this.run(job)
    return { accepted: job.id }
  }

  async run (job) {
    const skills = new Skills(this, job)
    let ok = false
    const notes = []
    try {
      for (let i = 0; i < job.actions.length; i++) {
        skills.check()
        job.index = i
        job.progress = null
        const result = await skills.perform(job.actions[i])
        skills.check()
        if (result) notes.push(result)
        this.clearMotion()
      }
      ok = true
    } catch (e) { notes.push(readable(e)) }
    if (this.job !== job) return
    this.job = null
    this.clearMotion()
    this.state()
    this.emit('result', { id: job.id, index: job.index, ok, detail: notes.join('；').slice(-420),
      origin: job.actions[job.index]?.pos })
  }

  liveMob (e, allowHunt = false) {
    return !!e?.isValid && e.type !== 'player' && (HOSTILE.has(e.name) || (allowHunt && HUNTABLE.has(e.name))) && !this.dead.has(e)
  }

  threat (range, origin = this.bot.entity.position, urgent = false, select = null) {
    let best = null
    let nearest = range
    for (const e of Object.values(this.bot.entities)) {
      if (!this.liveMob(e) || (select && !select(e))) continue
      if (urgent && !['creeper', 'warden'].includes(e.name)) continue
      const d = origin.distanceTo(e.position)
      if (d <= nearest && visible(this.bot, e)) { best = e; nearest = d }
    }
    return best
  }

  // Never aim through a teammate or a wall. Recheck after awaiting item swaps and turns.
  canStrike (e) {
    const b = this.bot
    if (!this.liveMob(e, true) || ['creeper', 'warden'].includes(e.name) || b.health <= this.cfg.retreat_hp ||
        b.entity.position.distanceTo(e.position) >= 3.35 || !visible(b, e)) return false
    const from = b.entity.position.offset(0, 1.55, 0)
    const aim = e.position.offset(0, Math.min(e.height * 0.65 || 0.8, 1.45), 0).minus(from)
    const len = aim.norm()
    if (len < 0.01) return false
    const dir = aim.normalize()
    for (const p of Object.values(b.players)) {
      if (!p.entity?.isValid || p.entity === b.entity) continue
      const relative = p.entity.position.offset(0, 1, 0).minus(from)
      const along = dir.dot(relative)
      if (along <= 0 || along > len + 0.25) continue
      const off = relative.minus(dir.scaled(along))
      if (Math.abs(off.y) < 1.1 && Math.hypot(off.x, off.z) < 0.56) return false
    }
    return true
  }

  lowerShield () {
    if (!this.blocking) return
    this.blocking = false
    this.bot.deactivateItem()
  }

  async strike (e, check) {
    const b = this.bot
    if (!this.canStrike(e) || Date.now() - this.lastAttack < this.attackCooldown) return false
    this.lowerShield()
    const blades = ['netherite_sword', 'diamond_sword', 'iron_sword', 'stone_sword', 'golden_sword', 'wooden_sword',
      'netherite_axe', 'diamond_axe', 'iron_axe', 'stone_axe', 'golden_axe', 'wooden_axe']
    const items = b.inventory.items()
    const blade = blades.map(n => items.find(i => i.name === n)).find(Boolean)
    if (blade && b.heldItem?.name !== blade.name) await b.equip(blade, 'hand')
    check()
    if (!this.canStrike(e)) return false
    await b.lookAt(e.position.offset(0, Math.min(e.height * 0.65 || 0.8, 1.45), 0), true)
    check()
    if (!this.canStrike(e)) return false
    b.attack(e)
    const weapon = b.heldItem?.name || blade?.name || ''
    this.attackCooldown = weapon.endsWith('_axe') ? (/^(stone|wooden)_/.test(weapon) ? 1300 : 1150) : 660
    this.lastAttack = Date.now()
    if (this.escort) {
      this.escapedAt = 0
      this.battle = { mob: e.name, at: this.lastAttack }
      this.cue('defend', this.lastAttack, { mob: e.name })
    }
    if (b.inventory.slots?.[45]?.name === 'shield' && b.activateItem) {
      b.activateItem(true)
      this.blocking = true
    }
    return true
  }

  async retreat (skills) {
    const b = this.bot
    this.peaceUntil = Date.now() + 20000
    const enemy = this.threat(16)
    if (!enemy) return '已停止追击，附近暂未发现敌怪'
    const next = safeExit(b, enemy, Math.min(8, this.cfg.max_range), this.dead)
    ensure(next && next.distanceTo(enemy.position) > b.entity.position.distanceTo(enemy.position), '未找到安全退路')
    await skills.walk(new G.GoalNear(...tuple(next), 1), 8500)
    return '已后撤至 ' + tuple(b.entity.position).join(' ')
  }

  async fight (skills, step) {
    const b = this.bot
    const limit = step.op === 'clear' ? step.count : 1
    ensure(Number.isInteger(limit) && limit >= 1 && limit <= 5, '清理目标数超限')
    const anchor = b.entity.position.clone()
    const radius = Math.min(14, this.cfg.max_range)
    const seen = new Set()
    const end = Date.now() + 45000
    let deaths = 0, hits = 0
    for (let i = 0; i < limit && Date.now() < end; i++) {
      skills.check()
      const mob = this.threat(radius, b.entity.position, false, e => !seen.has(e) &&
        anchor.distanceTo(e.position) <= radius && !['creeper', 'warden'].includes(e.name) && (!step.mob || step.mob === e.name))
      if (!mob) break
      seen.add(mob)
      const deadline = Math.min(end, Date.now() + 16500)
      this.cue('engage', Date.now(), { mob: mob.name })
      let path = false, blocked = 0
      try {
        while (this.liveMob(mob) && Date.now() < deadline) {
          skills.check()
          ensure(b.health > this.cfg.retreat_hp && !this.threat(6, b.entity.position, true), '需要先避险，停止追击')
          ensure(anchor.distanceTo(mob.position) <= radius && anchor.distanceTo(b.entity.position) <= radius + 1,
            '目标已离开防守区域，不再追赶')
          if (!visible(b, mob)) {
            if (path) { b.pathfinder.setGoal(null); path = false }
            this.lowerShield()
            if (++blocked >= 10) break
            await skills.wait(new Promise(resolve => setTimeout(resolve, 100)), 600)
            continue
          }
          const distance = b.entity.position.distanceTo(mob.position)
          if (distance > 2.9) {
            if (!path) {
              this.lowerShield()
              b.pathfinder.setGoal(new G.GoalFollow(mob, 2), true)
              path = true
            }
          } else {
            if (path) { b.pathfinder.setGoal(null); path = false }
            if (Date.now() - this.lastAttack >= this.attackCooldown) {
              if (await skills.wait(this.strike(mob, () => skills.check()), 3000)) { hits++; blocked = 0 }
              else if (++blocked >= 12) throw new Error('队友或方块挡住攻击路线，已停手')
            }
          }
          await skills.wait(new Promise(resolve => setTimeout(resolve, 100)), 600)
        }
      } finally {
        if (this.job === skills.job) { this.lowerShield(); if (path) b.pathfinder.setGoal(null) }
      }
      ensure(!this.liveMob(mob) || !visible(b, mob), '目标仍在附近，已到追击时间上限')
      if (this.dead.has(mob)) deaths++
      this.progress(seen.size, limit, mob.name)
    }
    ensure(seen.size, '附近没有符合条件的普通敌怪')
    return '交手 ' + seen.size + ' 只，出手 ' + hits + ' 次，确认死亡 ' + deaths + ' 只' +
      (deaths < seen.size ? '，其余离开视野' : '')
  }

  react (kind, work) {
    const epoch = this.sequence
    const check = () => ensure(this.ready && epoch === this.sequence && !this.suspended, '动作已过期')
    this.reflex = kind
    void work(check).catch(() => {}).finally(() => {
      if (epoch === this.sequence) {
        this.eating = this.defending = false
        this.reflex = ''
        this.followEntity = null
      }
    })
  }

  cue (kind, now, detail = {}) {
    if (!this.escort || this.suspended || now - (this.lastCue.get(kind) || 0) < 5000) return
    this.lastCue.set(kind, now)
    // Do not let a stale 2.5 s snapshot suppress a reunion or announce safety mid-fight.
    if (['found', 'calm', 'rescue', 'diamond', 'dusk', 'dawn', 'rain', 'journey'].includes(kind)) this.state()
    this.emit('reaction', { ...detail, kind, uuid: this.escort.uuid, player: this.escort.player })
  }

  observeScene (now, target, hostile) {
    const b = this.bot
    if (!this.escort || !target?.isValid || b.entity.position.distanceTo(target.position) > 12 ||
        now - this.lastScene < 4500) return
    this.lastScene = now
    const old = this.scene
    const point = b.entity.position.clone()
    const stock = inventory(b)
    const scene = this.scene = { point, day: b.time?.isDay, rain: b.isRaining,
      diamond: stock.diamond || 0, distance: 0, at: old?.at ?? now }
    if (!old || hostile) return
    // Horizontal travel only, ignore teleports and never chatter on an idle timer.
    const d = Math.hypot(point.x - old.point.x, point.z - old.point.z)
    scene.distance = old.distance + (d > 1 && d < 50 ? d : 0)
    if (scene.diamond > old.diamond) this.cue('diamond', now)
    else if (old.day === true && scene.day === false) this.cue('dusk', now)
    else if (old.day === false && scene.day === true) this.cue('dawn', now)
    else if (old.rain === false && scene.rain === true) this.cue('rain', now)
    else if (scene.distance > 110 && now - scene.at > 100000) {
      scene.at = now; scene.distance = 0
      this.cue('journey', now)
    }
  }

  follow (now, target) {
    const b = this.bot
    const escort = this.escort
    if (!escort) return
    if (!target?.isValid || b.entity.position.distanceTo(target.position) > this.cfg.max_range) {
      if (!escort.lost) {
        this.clearMotion()
        escort.lost = now
        escort.searching = false
        this.cue('lost', now, { last: escort.lastSeen && tuple(escort.lastSeen) })
        this.emit('notice', { text: '跟随目标暂时不可见，原地等候 90 秒' })
      } else if (now - escort.lost > 90000) { this.escort = null; this.emit('notice', { text: '等待超时，结束跟随' }) }
      return
    }
    const reunited = !!escort.lost
    escort.lost = 0
    escort.searching = false
    if (reunited) this.cue('found', now)
    const distance = b.entity.position.distanceTo(target.position)
    const range = this.cfg.follow_distance
    if (distance > range + 1) {
      if (!this.lastPosition || this.lastPosition.distanceTo(b.entity.position) > 0.7) {
        this.lastPosition = b.entity.position.clone()
        this.stillSince = now
      }
      const stuck = now - this.stillSince > 2800 && now - this.lastPath > 2600
      if (target !== this.followEntity || !b.pathfinder.goal || stuck) {
        if (stuck) {
          b.setControlState('jump', true)
          setTimeout(() => { try { b.setControlState('jump', false) } catch {} }, 250)
        }
        b.pathfinder.setGoal(new G.GoalFollow(target, range), true)
        this.followEntity = target
        this.lastPath = now
      }
    } else if (distance <= range + 0.25) {
      if (this.followEntity) this.clearMotion()
      if (now - this.lastLook > 1350) {
        this.lastLook = now
        void b.lookAt(target.position.offset(0, 1.4, 0), false).catch(() => {})
      }
    }
  }

  tick () {
    const now = Date.now()
    const b = this.bot
    if (!this.ready || !b.entity || !b.isAlive) return
    if (now - this.lastState >= 2500) this.state()
    if (this.suspended || b.isSleeping || b.vehicle || ++this.tickN % 2) return
    if (this.job && now >= this.job.until) this.cancel('任务超时', false)
    const pos = b.entity.position
    const urgent = this.threat(6, pos, true)
    const hostile = urgent || this.threat(9)
    const hp = b.health
    const burning = b.entity.isInLava || DANGER.has(b.blockAt(pos)?.name) ||
      DANGER.has(b.blockAt(pos.offset(0, -0.1, 0))?.name)
    const drowning = b.entity.isInWater && (b.oxygenLevel ?? 20) < 12
    const dangerous = burning || drowning || urgent || (hostile && hp <= this.cfg.retreat_hp)
    if (dangerous) {
      if (now - this.lastExit > 1450) {
        this.cancel('遇到危险，已中断任务并避险', false)
        this.lastExit = now
        this.escapeUntil = now + 2400
        this.escapedAt = this.escort ? now : 0
        this.battle = this.attacker = null
        this.cue('danger', now, { mob: hostile?.name, reason: drowning ? 'water' : burning ? 'heat' : urgent ? 'mob' : 'health' })
        this.reflex = drowning ? '上浮' : burning ? '脱离火源' : '避险'
        const point = safeExit(b, hostile, Math.min(8, this.cfg.max_range), this.dead)
        if (point) b.pathfinder.setGoal(new G.GoalNear(...tuple(point), 1))
      }
      if (drowning || burning) { b.setControlState('jump', true); this.oxygenJump = true }
      return
    }
    if (this.oxygenJump) { b.setControlState('jump', false); this.oxygenJump = false }
    if (now < this.escapeUntil) return
    if (this.escapeUntil) { this.clearMotion(); this.escapeUntil = 0; this.reflex = '' }
    if (this.blocking && now - this.lastAttack >= this.attackCooldown - 80) this.lowerShield()
    if (this.defending || this.eating || ['attack', 'clear', 'retreat'].includes(this.job?.actions[this.job.index].op)) return
    const p = this.escort && findPlayer(b, this.escort.player)
    const partner = p && uuidOf(p.uuid) === this.escort.uuid ? p.entity : null
    const inRange = partner?.isValid && pos.distanceTo(partner.position) <= this.cfg.max_range
    const target = inRange && (this.escort?.mode !== 'nearby' || visible(b, partner)) ? partner : null
    if (this.escort?.mode === 'nearby' && (!target || now >= this.escort.until || pos.distanceTo(target.position) > 12)) {
      this.escort = this.scene = this.battle = this.attacker = null
      this.escapedAt = 0
      this.state()
    }
    if (target && this.escort) {
      this.escort.lastSeen = target.position.floored()
      this.escort.seenAt = now
      if (this.escort.searching) { this.clearMotion(); this.escort.searching = false }
    }
    const guarding = (this.escort?.mode === 'guard' || (this.escort?.mode === 'follow' && this.cfg.auto_defend && hp > this.cfg.retreat_hp + 2)) && target?.isValid
    const imminent = guarding && this.threat(6, target.position, true)
    if (imminent) {
      this.cue('warning', now, { mob: imminent.name })
      if (this.pursuing || this.followEntity) this.clearMotion()
      if (!hostile || ['creeper', 'warden'].includes(hostile.name)) return
    }
    const ordinary = e => !['creeper', 'warden'].includes(e.name)
    if (this.attacker && (now > this.attacker.until || !this.liveMob(this.attacker.entity))) this.attacker = null
    const recent = this.attacker?.entity
    // Self-defence never chases. A guard only closes on threats to the protected player.
    const close = this.threat(3, pos, false, ordinary)
    const guarded = !imminent && guarding && pos.distanceTo(target.position) < 12 &&
      ((recent && ordinary(recent) && target.position.distanceTo(recent.position) <= 5 && visible(b, recent))
        ? recent : this.threat(5, target.position, false, ordinary))
    const danger = close || guarded
    if (!guarded || this.pursuit?.entity !== guarded) this.pursuit = null
    if (danger && now >= this.peaceUntil && (this.cfg.auto_defend || guarding)) {
      const d = pos.distanceTo(danger.position)
      if (d <= 3 || (guarded && d < 10)) {
        if (this.job) this.cancel('正在防御，原任务已中断', false)
        if (d > 2.9 && danger === guarded) {
          if (!this.pursuit) this.pursuit = { entity: danger, since: now }
          // Give up a blocked chase and return to the companion before trying again.
          if (now - this.pursuit.since > 8000) {
            if (this.pursuing) this.clearMotion()
            if (now - this.pursuit.since > 16000) this.pursuit = null
            this.follow(now, target)
            return
          }
          if (this.pursuing !== danger || now - this.lastPath > 900) {
            b.pathfinder.setGoal(new G.GoalFollow(danger, 2), true)
            this.lastPath = now
            this.followEntity = null
            this.pursuing = danger
          }
          return
        }
        if (this.pursuing || this.followEntity) this.clearMotion()
        if (now - this.lastAttack >= this.attackCooldown && this.canStrike(danger)) {
          this.clearMotion()
          this.defending = true
          this.react('防御', check => this.strike(danger, check))
        }
        return
      }
    }
    if (this.pursuing) this.clearMotion()
    if (this.job) return
    if (this.cfg.auto_eat && b.food <= (hp < 16 ? 17 : 14) && now - this.lastEat > 6500 && !hostile) {
      const item = food(b)
      if (item) {
        this.lastEat = now
        this.clearMotion()
        this.eating = true
        this.react('进食', async check => { await b.equip(item, 'hand'); check(); await b.consume() })
        return
      }
      if (b.food <= 6 && target && pos.distanceTo(target.position) < 12) this.cue('hungry', now)
    }
    if (this.escapedAt && now - this.escapedAt > 60000) this.escapedAt = 0
    if (this.escapedAt && !hostile && hp > this.cfg.retreat_hp && !this.battle &&
        target && !this.escort.lost && pos.distanceTo(target.position) < 8 && now - this.escapedAt > 20000) {
      this.escapedAt = 0
      this.cue('rescue', now)
    }
    if (this.battle && !hostile && now - this.battle.at > 3800) {
      if (target?.isValid && pos.distanceTo(target.position) < 18 && now - this.battle.at < 30000) {
        this.cue('calm', now, { mob: this.battle.mob })
      }
      this.battle = null
    }
    if (!hostile) glance(b, now)
    this.observeScene(now, target, hostile)
    if (this.escort?.mode === 'nearby') return
    // A turn around a corner is common. Check the last visible location briefly,
    // without tracking through walls, changing dimensions or following a replacement account.
    const e = this.escort
    if (!target && partner && e?.lastSeen && !e.lost && now - e.seenAt < 6500 &&
        pos.distanceTo(e.lastSeen) <= Math.min(24, this.cfg.max_range) && pos.distanceTo(e.lastSeen) > 1.8) {
      if (!e.searching || !b.pathfinder.goal) {
        this.clearMotion()
        b.pathfinder.setGoal(new G.GoalNear(...tuple(e.lastSeen), 1))
        e.searching = true
      }
      return
    }
    this.follow(now, target)
  }
}
module.exports = { Controller, safeExit }
