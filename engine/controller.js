'use strict'

const { goals: G, Movements } = require('mineflayer-pathfinder')
const { Vec3 } = require('vec3')
const { DANGER, HOSTILE, ensure, findPlayer, readable, uuidOf, visible } = require('./safety')
const { Skills, food, inventory, tuple } = require('./skills')

function safeExit (bot, enemy, distance = 8) {
  const p = bot.entity.position.floored()
  let result = null
  let best = -Infinity
  const away = enemy ? p.minus(enemy.position) : new Vec3(0, 0, 0)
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
        const score = enemy ? t.distanceTo(enemy.position) + away.dot(t.minus(p)) * 0.06 - Math.abs(dy) : -radius - Math.abs(dy)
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
  }

  spawn () {
    const bot = this.bot
    const moves = new Movements(bot)
    moves.canDig = false
    moves.allow1by1towers = false
    moves.allowParkour = false
    moves.scafoldingBlocks = []
    moves.maxDropDown = 2
    moves.canOpenDoors = false
    for (const name of DANGER) {
      const block = bot.registry.blocksByName[name]
      if (block) moves.blocksToAvoid.add(block.id)
    }
    bot.pathfinder.setMovements(moves)
    bot.pathfinder.thinkTimeout = 2800
    bot.pathfinder.tickTimeout = 14
    bot.pathfinder.searchRadius = this.cfg.max_range
    this.ready = true
    this.state()
  }

  snapshot () {
    const b = this.bot
    if (!this.ready) return { online: false }
    const items = inventory(b)
    const near = this.threat(12)
    return {
      online: true, name: b.username, version: b.version, mode: b.game.gameMode,
      pos: tuple(b.entity.position), dimension: b.game.dimension, hp: b.health, food: b.food,
      oxygen: b.oxygenLevel ?? 20, time: b.time?.isDay ? '白天' : '夜晚', rain: !!b.isRaining,
      players: Object.keys(b.players).filter(n => n !== b.username).slice(0, 36),
      inventory: items, hand: b.heldItem?.name || '',
      danger: near ? near.name : '', reflex: this.reflex, suspended: this.suspended,
      escort: this.escort && { mode: this.escort.mode, player: this.escort.player, lost: !!this.escort.lost },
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
    if (b.usingHeldItem) b.deactivateItem()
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
    if (clearEscort) this.escort = null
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
    ensure(p?.entity && p.uuid && (!expected || uuidOf(p.uuid) === expected), '看不到跟随目标或身份已变化')
    this.escort = { mode, player: p.username, uuid: uuidOf(p.uuid), lost: 0 }
    this.followEntity = this.pursuing = null
    this.stillSince = 0
    this.lastPath = 0
  }

  start (args) {
    ensure(this.ready && Array.isArray(args.actions) && args.actions.length && args.actions.length <= 8, '无可用任务')
    const first = args.actions[0].op
    if (first === 'stop' || first === 'stay') { this.stop(first === 'stop'); return { stopped: true } }
    ensure(!this.eating && Date.now() >= this.escapeUntil, '正在避险或进食，稍后再试')
    this.cancel('被新任务接替', args.handover === true || ['follow', 'guard', 'go', 'come', 'sleep', 'ride'].includes(first))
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

  threat (range, origin = this.bot.entity.position, urgent = false) {
    let best = null
    let nearest = range
    for (const e of Object.values(this.bot.entities)) {
      if (!HOSTILE.has(e.name) || !e.isValid || e.type === 'player') continue
      if (urgent && !['creeper', 'warden'].includes(e.name)) continue
      const d = origin.distanceTo(e.position)
      if (d <= nearest) { best = e; nearest = d }
    }
    return best
  }

  async strike (e, check) {
    const b = this.bot
    if (!e || e.type === 'player' || !HOSTILE.has(e.name) || !e.isValid || Date.now() - this.lastAttack < 650) return
    const blades = ['netherite_sword', 'diamond_sword', 'iron_sword', 'stone_sword', 'golden_sword', 'wooden_sword', 'diamond_axe', 'iron_axe']
    const blade = blades.map(n => b.inventory.items().find(i => i.name === n)).find(Boolean)
    if (blade && b.heldItem?.name !== blade.name) await b.equip(blade, 'hand')
    check()
    await b.lookAt(e.position.offset(0, Math.min(e.height * 0.65 || 0.8, 1.45), 0), true)
    check()
    if (e.isValid && b.entity.position.distanceTo(e.position) < 3.05 && visible(b, e)) {
      b.attack(e)
      this.lastAttack = Date.now()
    }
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

  cue (kind, now) {
    if (!this.escort || this.suspended || now - (this.lastCue.get(kind) || 0) < 5000) return
    this.lastCue.set(kind, now)
    this.emit('reaction', { kind, uuid: this.escort.uuid, player: this.escort.player })
  }

  follow (now, target) {
    const b = this.bot
    const escort = this.escort
    if (!escort) return
    if (!target?.isValid || b.entity.position.distanceTo(target.position) > this.cfg.max_range) {
      if (!escort.lost) {
        this.clearMotion()
        escort.lost = now
        this.cue('lost', now)
        this.emit('notice', { text: '跟随目标暂时不可见，原地等候 90 秒' })
      } else if (now - escort.lost > 90000) { this.escort = null; this.emit('notice', { text: '等待超时，结束跟随' }) }
      return
    }
    if (escort.lost) this.cue('found', now)
    escort.lost = 0
    const distance = b.entity.position.distanceTo(target.position)
    const range = this.cfg.follow_distance
    if (distance > range + 1) {
      if (!this.lastPosition || this.lastPosition.distanceTo(b.entity.position) > 0.7) {
        this.lastPosition = b.entity.position.clone()
        this.stillSince = now
      }
      if (target !== this.followEntity || (now - this.stillSince > 3500 && now - this.lastPath > 3100)) {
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
        this.cue('danger', now)
        this.reflex = drowning ? '上浮' : burning ? '脱离火源' : '避险'
        const point = safeExit(b, hostile)
        if (point) b.pathfinder.setGoal(new G.GoalNear(...tuple(point), 1))
      }
      if (drowning || burning) { b.setControlState('jump', true); this.oxygenJump = true }
      return
    }
    if (this.oxygenJump) { b.setControlState('jump', false); this.oxygenJump = false }
    if (now < this.escapeUntil) return
    if (this.escapeUntil) { this.clearMotion(); this.escapeUntil = 0; this.reflex = '' }
    if (this.defending || this.eating || this.job?.actions[this.job.index].op === 'attack') return
    const p = this.escort && findPlayer(b, this.escort.player)
    const target = p && uuidOf(p.uuid) === this.escort.uuid ? p.entity : null
    const guarding = this.escort?.mode === 'guard' && target?.isValid
    const danger = (guarding && this.threat(5, target.position)) || hostile
    if (danger && (this.cfg.auto_defend || guarding) && !['creeper', 'warden'].includes(danger.name)) {
      const d = pos.distanceTo(danger.position)
      if (d <= 3 || (guarding && d < 10 && pos.distanceTo(target.position) < 12)) {
        if (this.job) this.cancel('正在保护队友，暂停原任务', false)
        if (d > 2.9) {
          if (this.pursuing !== danger || now - this.lastPath > 900) {
            b.pathfinder.setGoal(new G.GoalFollow(danger, 2), true)
            this.lastPath = now
            this.followEntity = null
            this.pursuing = danger
          }
          return
        }
        if (now - this.lastAttack >= 670) {
          this.clearMotion()
          this.defending = true
          this.cue('defend', now)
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
    }
    this.follow(now, target)
  }
}
module.exports = { Controller, safeExit }
