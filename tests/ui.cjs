'use strict'
// Optional Playwright test. The test page has no network access or live credentials.
const { chromium } = require('playwright-core')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const schema = require('../_conf_schema.json')
const templates = require('../engine/blueprints.json')
const out = process.env.MINEPARTNER_SCREENSHOTS
const settings = Object.fromEntries(Object.entries(schema).map(([key, v]) => [key, v.default]))
const date = n => new Date(Date.UTC(2026, 9, 18 - n)).toISOString().slice(0, 10)
const reportRows = []
for (let i = 6; i >= 0; i--) {
  const unit = [6, 3, 8, 2, 5, 7, 4][i]
  for (const [role, provider, model, count, per, cached] of [
    ['game', '对话模型', 'Orchid-Chat', unit - 2, 740, 310],
    ['visitor', '对话模型', 'Orchid-Chat', 1, 740, 310],
    ['autonomy', '任务模型', 'Forest-Plus', 1, 740, 310],
    ['native', 'QQ 主模型', 'Forest-Plus', 9 - unit, 1220, 470],
    ['plan', '任务模型', 'Forest-Plus', i % 3, 850, 150],
    ['scene', '轻量模型', 'Orchid-Mini', i % 2 + 1, 350, 180],
    ['build', '建筑模型', 'Rock-Design', i === 2 ? 2 : 0, 1820, 310]
  ]) {
    if (!count) continue
    reportRows.push({
      day: date(i), role, model, provider, records: count, reported: count, total: count * per,
      input: count * (per - 85), output: count * 85, cached: count * cached,
      input_reports: count, output_reports: count, cache_reports: count, turns: role === 'native' ? 1 : 0,
      total_only: 0, failed: 0, cancelled: 0, partial: 0, summaries: 0
    })
  }
}
const today = {day: date(0), revision: 'demo', records: 10, reported: 10, total: 8450, partial: 0}
const mock = {
  reportRows, today,
  state: {
    state: { online: false }, reason: '尚未连接', revision: 'abc', node: true, dependencies: true,
    rooms: [], pending: [], events: [], usage: { hour: 0, limit: -1, calls: {}, reported: 0, tokens: 0, today: {day: today.day, revision: 'empty', records: 0, reported: 0, total: 0} },
    goals: { revision: 'board1', items: [], recent: [] },
    tools: ['query', 'action', 'combat', 'gather', 'craft', 'items', 'interact', 'build', 'say', 'propose', 'session'].map((name, i) => ({ name: 'minepartner_' + name, title: ['观察与配方', '同行与组合行动', '战斗与护卫', '采掘与农作', '合成', '装备与分享', '容器、熔炉与交互', '建造', '发言', '指令建议', '进出游戏'][i], state: 'active', calls: 0 })),
    worldtree: { state: 'ready', version: 'v1.8.0', turns: 9, injected: 7, overrides: 3, reused: 1, errors: 0 },
    local: 0, thinking: 0, forwarded: 0, skipped: 0, login: {}
  },
  settings: { schema, templates, settings, revision: 'abc', profiles: {}, personas: ['示例人设'], providers: ['demo'] }
}
async function run () {
  const browser = await chromium.launch({
    ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' }),
    headless: true, args: ['--disable-background-networking', '--disable-component-update', '--disable-accelerated-2d-canvas']
  })
  try {
    const page = await browser.newPage({ locale: 'zh-CN', colorScheme: 'light' })
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    page.on('console', m => { if (m.type() === 'error') errors.push(m.text()) })
    await page.route(/^https?:/, route => { errors.push('unexpected network call'); return route.abort() })
    await page.addInitScript(data => {
      window.actions = []
      window.reports = []
      window.historyCalls = []
      data.state.log_world = 'demo'
      data.state.log_revision = 1
      data.logs = [
        ['control', '已加入待办 · 备齐 铁镐 ×1'],
        ['model', '待办拆解 · 主模型 · Forest-Plus · 已回复 · 1.52 秒 · 850 Token'],
        ['task', '引擎已接单 · 备齐 iron_pickaxe ×1'],
        ['progress', '采集原木 · 已补齐木棍'],
        ['progress', '制作石镐 · 1/1'],
        ['progress', '已采掘 iron_ore ×3'],
        ['warning', '附近有流体或风险方块，已更换路线'],
        ['progress', '烧炼铁锭 · 2/3'],
        ['success', '已完成 · 已备齐 iron_pickaxe ×1，目标 1'],
        ['receipt', 'QQ · 已提交任务回执']
      ].map(([kind, text], n) => ({id: n + 1, time: Math.floor(Date.now() / 1000) - 120 + n * 12,
        kind, level: kind === 'warning' ? 'warning' : 'info', trace: n ? 'T48e9d36a5ec9' : 'T998abc',
        goal: 31, text, model: kind === 'model' ? 'Forest-Plus' : '', role: kind === 'model' ? 'goal' : ''}))
      window.mock = data
      window.AstrBotPluginView = {
        ready: async () => {},
        apiGet: async (key, params) => {
          if (key === 'history') {
            window.historyCalls.push(params)
            if (data.historyFail) throw new Error('disk')
            const { q, level, kind, goal, trace, role, model, order, before, limit, since, until } = params
            const world = data.state.log_world
            const ceiling = params.ceiling || data.logs.at(-1)?.id || 0
            const matches = data.logs.filter(r => r.id <= ceiling && (!since || r.time >= since) && (!until || r.time < until) &&
              (!q || (r.text + r.trace).toLowerCase().includes(q.toLowerCase())) &&
              (kind === 'all' || r.kind === kind) && (level === 'all' || r.level === level || (level === 'issue' && r.level !== 'info')) &&
              (!goal || r.goal === Number(goal)) && (!trace || r.trace === trace) && (!role || r.role === role) && (!model || r.model === model))
            const rows = matches.filter(r => !before || (order === 'asc' ? r.id > before : r.id < before))
            if (order !== 'asc') rows.reverse()
            const items = rows.slice(0, limit)
            const counts = { total: matches.length, issues: matches.filter(r => r.level !== 'info').length,
              successes: matches.filter(r => r.kind === 'success').length, models: matches.filter(r => r.role).length }
            if (data.slowHistory) { data.slowHistory = false; await new Promise(resolve => { window.releaseHistory = resolve }) }
            const timeline = trace || goal ? [
              { goal: 31, updated: (data.logs[10] || data.logs[8]).time, request: data.logs[0], action: data.logs[8],
                decision: { text: '建筑保护 · 跳过 stone · 紧邻建筑或设施', level: 'info' },
                receipt: { text: '任务回报已补交 QQ 适配器', level: 'info' }, retries: 1 },
              ...(trace ? [{ goal: 32, updated: (data.logs[14] || data.logs[9]).time, request: { text: '已加入待办 · 交给我 铁镐 ×1' },
                action: { text: '已靠近玩家，正在核对拾取', level: 'info' },
                decision: { text: '交付核对 · iron_pickaxe ×1 · 本次新增 · 槽位 36', level: 'info' } }] : [])
            ] : []
            return { items, counts, timeline, world, models: ['Forest-Plus'], ceiling, next: rows.length > limit ? items.at(-1).id : 0 }
          }
          if (key !== 'usage') return data[key]
          const days = Number(params.days)
          window.reports.push(days)
          const day = data.today.day
          const start = new Date(Date.parse(day) - (days - 1) * 86400000).toISOString().slice(0, 10)
          if (data.failed) throw new Error('unavailable')
          if (data.slow === days) await new Promise(resolve => { window.releaseReport = resolve })
          const rows = data.state.usage.today?.revision === 'empty' ? [] : data.reportRows.filter(r => r.day >= start)
          return { days, day, start, rows, error: data.disk || '' }
        },
        apiPost: async (key, payload) => {
          window.actions.push(payload)
          if (payload.op === 'site') return { site: { origin: [6, 64, 8], dimension: 'overworld', total: 71, remaining: 71, missing: {}, grounded: 15 } }
          if (payload.op === 'save') {
            Object.assign(data.settings.settings, payload.settings)
            data.state.listening = data.settings.settings.transport !== 'local'
            data.state.revision = data.settings.revision += '1'
            if (payload.settings.host) data.settings.active_profile = Object.keys(data.settings.profiles).find(n =>
              Object.entries(data.settings.profiles[n]).every(([k, v]) => data.settings.settings[k] === v)) || ''
            return { revision: data.state.revision, active_profile:data.settings.active_profile, message: '已保存' }
          }
          if (payload.op === 'rotate') {
            data.state.paired = true
            return { token: 'demo'.repeat(11) }
          }
          if (['pair_forge', 'export_pc'].includes(payload.op)) {
            data.state.paired = true
            const { forge_route, username } = data.settings.settings
            return { ...(payload.op === 'pair_forge' && { server: { username, gameLink: { name: 'sample' } } }),
              ...(forge_route === 'pc' && { pc: { username, mode: 'minepartner-forge-1', token: 'private-pc-demo' } }) }
          }
          const { profiles, settings } = data.settings
          if (['bookmark', 'remove_bookmark', 'select_profile'].includes(payload.op)) {
            if (payload.op === 'bookmark') {
              if (payload.previous) delete profiles[payload.previous]
              profiles[payload.name] = payload.server
            } else if (payload.op === 'remove_bookmark') delete profiles[payload.name]
            else Object.assign(settings, profiles[payload.name])
            data.settings.active_profile = Object.keys(profiles).find(n => profiles[n].host === settings.host) || ''
            data.state.revision = data.settings.revision += '1'
            return { profiles, settings, revision: data.state.revision, active_profile: data.settings.active_profile }
          }
          return { message: '已收到' }
        }
      }
    }, mock)
    await page.goto(pathToFileURL(path.resolve(__dirname, '../pages/station/index.html')).href)
    await page.locator('#home').waitFor({ state: 'visible' })
    const shot = async name => {
      if (!out) return
      fs.mkdirSync(out, { recursive: true })
      await page.mouse.move(0, 0)
      await page.screenshot({ path: path.join(out, name + '.png'), fullPage: true, animations: 'disabled' })
    }
    const nav = async name => {
      await page.locator('[data-page="' + name + '"]').click()
      await page.locator('#' + name).waitFor({ state: 'visible' })
      await page.evaluate(() => window.scrollTo(0, 0))
    }
    const sizes = [1280, 1071, 981, 921, 840, 761, 620, 481, 390, 320]
    assert.equal(await page.evaluate(() => window.reports.length), 0)
    assert.equal(await page.evaluate(() => window.historyCalls.length), 0)
    await page.locator('#home [data-nav="report"]').click()
    await page.locator('#tokenSummary .blank').waitFor()
    assert.equal(await page.isDisabled('#exportCsv'), true)
    await page.evaluate(async () => { window.mock.state.usage.today = window.mock.today; await refresh(true) })
    await page.locator('#dailyBars .dayBar').first().waitFor()
    assert.equal(await page.locator('#dailyBars .dayBar').count(), 7)
    await page.evaluate(() => refresh(true))
    assert.equal(await page.evaluate(() => window.reports.length), 2)
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 930 })
      assert.ok(await page.locator('nav').evaluate(nav => nav.scrollWidth <= nav.clientWidth + 1), 'navigation ' + width)
      for (const key of ['home', 'goals', 'server', 'chat', 'brain', 'report', 'history', 'build', 'rules']) {
        await nav(key)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, key + ' ' + width)
        if ([1280, 840, 620, 390, 320].includes(width) && ['home', 'goals', 'build', 'brain', 'server', 'report', 'history', 'chat'].includes(key)) await shot(key + width)
      }
    }
    await nav('report')
    await page.locator('[data-by="role"]').click()
    assert.match(await page.textContent('#tokenTable'), /主动发言判断/)
    assert.match(await page.textContent('#tokenTable'), /自主决策/)
    assert.match(await page.textContent('#tokenTable'), /MC 访客对话/)
    await page.locator('[data-by="day"]').click()
    assert.equal(await page.locator('#tokenTable tbody tr').count(), 7)
    await page.locator('[data-by="model"]').click()
    await page.locator('.dayBar').first().click()
    assert.match(await page.textContent('#dayDetail'), /10\/12/)
    for (const days of [30, 90, 1]) {
      await page.selectOption('#reportDays', String(days))
      assert.equal(await page.locator('#dailyBars .dayBar').count(), days)
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320)
    }
    await page.selectOption('#reportSource', 'native')
    assert.equal(await page.locator('#tokenTable tbody tr').count(), 1)
    assert.match(await page.textContent('#tokenSummary'), /3,660/)
    assert.match(await page.textContent('#tokenSummary'), /1,410/)
    await page.selectOption('#reportSource', 'direct')
    assert.doesNotMatch(await page.textContent('#tokenTable'), /QQ 主模型/)
    await page.evaluate(() => {
      window.mock.reportRows.push({ day: window.mock.today.day, role: 'game', provider: '<img src=x>', model: '=2+3', records: 2, reported: 0, total: 0, partial: 1 })
      window.mock.disk = 'write'
      return loadReport(true)
    })
    assert.match(await page.textContent('#reportStatus'), /写入失败.*未报告.*部分请求/)
    assert.equal(await page.locator('#tokenTable img').count(), 0)
    const fileEvent = page.waitForEvent('download')
    await page.click('#exportCsv')
    const download = await fileEvent
    const raw = fs.readFileSync(await download.path(), 'utf8')
    assert.equal(raw.charCodeAt(0), 0xfeff)
    assert.match(raw, /"'=2\+3"/)
    assert.doesNotMatch(raw, /QQ 主模型|2026-10-17/)
    await download.delete()
    await page.evaluate(() => { window.mock.reportRows.pop(); window.mock.disk = ''; window.mock.failed = true; return loadReport(true) })
    assert.match(await page.textContent('#reportStatus'), /重新读取/)
    await page.evaluate(() => { window.mock.failed = false; window.mock.slow = 30 })
    await page.click('#reportStatus button')
    await page.selectOption('#reportDays', '30')
    await page.selectOption('#reportDays', '7')
    await page.evaluate(() => window.releaseReport())
    await page.selectOption('#reportSource', 'all')
    assert.equal(await page.locator('#dailyBars .dayBar').count(), 7)
    assert.equal(await page.locator('[name]').count() > Object.keys(schema).length, true)
    for (const key of Object.keys(schema)) assert.equal(await page.locator('form [name="' + key + '"]').count(), 1)
    assert.equal(await page.locator('#panic').isDisabled(), true)
    await nav('brain')
    assert.equal(await page.inputValue('[name="alias"]'), '')
    await page.locator('#brain [data-nav="chat"]').click()
    assert.equal(await page.inputValue('[name="private_public_mode"]'), 'public')
    for (const [mode, hint] of [['whisper', /只发游戏私信/], ['visitor', /访客聊天/], ['public', /独立的游戏记录/]]) {
      await page.selectOption('[name="private_public_mode"]', mode)
      assert.match(await page.textContent('#chatForm'), hint)
      await page.locator('#chatForm button[type="submit"]').click()
      assert.equal(await page.evaluate(() => window.actions.at(-1).settings.private_public_mode), mode)
    }
    await nav('brain')
    assert.equal(await page.inputValue('[name="model_timeout"]'), '0')
    assert.equal(await page.inputValue('[name="scene_timeout"]'), '10')
    assert.equal(await page.inputValue('[name="fallback_provider"]'), '')
    await page.fill('[name="model_timeout"]', '600')
    await page.fill('[name="scene_timeout"]', '0')
    await page.selectOption('[name="fallback_provider"]', 'demo')
    assert.equal(await page.isChecked('[name="native_tool"]'), true)
    assert.equal(await page.isChecked('[name="native_snapshot"]'), false)
    assert.match(await page.textContent('#toolStatus'), /离线/)
    assert.match(await page.textContent('#tools'), /minepartner_action/)
    assert.match(await page.textContent('#registered'), /11 \/ 11/)
    assert.match(await page.textContent('#tools'), /minepartner_craft/)
    assert.match(await page.textContent('#tools'), /minepartner_session/)
    assert.match(await page.textContent('[name="autonomy_provider"]'), /跟随任务规划/)
    assert.equal(await page.isChecked('[name="visitor_chat"]'), true)
    assert.equal(await page.getAttribute('[name="autonomy_interval"]', 'min'), '1')
    await page.selectOption('[name="autonomy_provider"]', 'demo')
    assert.match(await page.textContent('#routingMode'), /预览中/)
    assert.match(await page.textContent('#routing'), /普通 QQ 聊天AstrBot 当前会话/)
    assert.match(await page.textContent('#routing'), /自主决策demo主备相同/)
    assert.match(await page.textContent('#routing'), /任务规划跟随当前会话备用 · demo/)
    await page.uncheck('[name="goal_assist"]')
    await page.evaluate(() => refresh(true))
    assert.match(await page.textContent('#routing'), /待办拆解仅本地解析/)
    await page.check('[name="goal_assist"]')
    await page.fill('[name="autonomy_interval"]', '3')
    assert.equal(await page.inputValue('[name="worldtree_mode"]'), 'follow')
    assert.equal(await page.isChecked('[name="worldtree_visitors"]'), true)
    assert.match(await page.textContent('#loreStatus'), /已接入 · v1.8.0/)
    assert.match(await page.textContent('#loreStats'), /9 \/ 7/)
    await page.selectOption('[name="worldtree_mode"]', 'context')
    await page.uncheck('[name="worldtree_visitors"]')
    await page.uncheck('[name="visitor_chat"]')
    assert.equal(await page.inputValue('[name="companion_mode"]'), 'natural')
    assert.match(await page.textContent('[name="scene_provider"]'), /跟随角色对话/)
    assert.equal(await page.inputValue('[name="followup_seconds"]'), '60')
    assert.equal(await page.inputValue('[name="followup_turns"]'), '3')
    assert.equal(await page.inputValue('[name="scene_calls_hour"]'), '-1')
    assert.equal(await page.inputValue('[name="max_calls_hour"]'), '-1')
    await page.selectOption('[name="companion_mode"]', 'lively')
    await page.selectOption('[name="scene_provider"]', 'demo')
    await page.fill('[name="scene_calls_hour"]', '4')
    await page.fill('[name="max_calls_hour"]', '36')
    await page.fill('[name="max_reply_tokens"]', '360')
    await page.getByRole('button', { name: '恢复不限', exact: true }).click()
    assert.equal(await page.inputValue('[name="scene_calls_hour"]'), '-1')
    assert.equal(await page.inputValue('[name="max_calls_hour"]'), '-1')
    assert.equal(await page.inputValue('[name="max_reply_tokens"]'), '0')
    await page.fill('[name="scene_calls_hour"]', '6')
    await page.locator('#brainForm button[type="submit"]').click()
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.scene_calls_hour), 6)
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.model_timeout), 600)
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.scene_timeout), 0)
    assert.match(await page.textContent('#routingMode'), /已保存/)
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.fallback_provider), 'demo')
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.autonomy_interval), 3)
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.visitor_chat), false)
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.autonomy_provider), 'demo')
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.scene_provider), 'demo')
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.companion_mode), 'lively')
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.worldtree_mode), 'context')
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.worldtree_visitors), false)
    await nav('rules')
    assert.equal(await page.isChecked('[name="confirm_commands"]'), false)
    for (const key of ['allow_dig', 'allow_build', 'allow_path_dig', 'allow_path_build']) {
      assert.ok(await page.isChecked('[name="' + key + '"]'))
      await page.uncheck('[name="' + key + '"]')
    }
    await page.getByRole('button', { name: '全部开启', exact: true }).click()
    for (const key of ['allow_dig', 'allow_build', 'allow_path_dig', 'allow_path_build', 'allow_commands', 'allow_storage']) {
      assert.ok(await page.isChecked('[name="' + key + '"]'))
    }
    await page.uncheck('[name="allow_commands"]')
    await page.check('[name="confirm_commands"]')
    await page.locator('#rulesForm button[type="submit"]').click()
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.confirm_commands), true)
    await nav('server')
    await page.fill('input[name="host"]', 'mc.example.org')
    await page.locator('#serverForm button[type="submit"]').click()
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.host), 'mc.example.org')
    await page.getByRole('button', { name: '另存到列表' }).click()
    await page.fill('#profile', '生存服')
    await page.locator('#serverForm button[type="submit"]').click()
    await page.locator('#serverSelect').waitFor()
    await page.click('#addProfile')
    await page.fill('#profile', '测试服')
    await page.fill('[name="host"]', 'test.example.org')
    await page.fill('[name="port"]', '25569')
    await page.locator('#serverForm button[type="submit"]').click()
    await page.locator('#serverSelect option[value="测试服"]').waitFor({ state: 'attached' })
    assert.equal(await page.inputValue('[name="host"]'), 'mc.example.org')
    await page.locator('#profiles').getByRole('button', { name: '设为当前' }).click()
    await page.waitForFunction(() => document.querySelector('[name="host"]').value === 'test.example.org')
    assert.equal(await page.inputValue('[name="port"]'), '25569')
    await page.locator('#profiles').getByRole('button', { name: '编辑' }).click()
    await page.fill('#profile', '建筑服')
    await page.locator('#serverForm button[type="submit"]').click()
    await page.locator('#serverSelect option[value="建筑服"]').waitFor({ state: 'attached' })
    assert.equal(await page.locator('#serverSelect option').count(), 2)
    await page.selectOption('#serverSelect', '生存服')
    await page.locator('#profiles').getByRole('button', { name: '切换并加入' }).click()
    await page.click('#confirm')
    await page.locator('#home').waitFor({ state: 'visible' })
    assert.equal(await page.evaluate(() => window.actions.at(-1).join), true)
    assert.equal(await page.inputValue('[name="host"]'), 'mc.example.org')
    await nav('server')
    await page.evaluate(() => { document.getElementById('toast').hidden = true })
    await shot('servers-list')
    await page.setViewportSize({ width: 1280, height: 930 })
    await page.selectOption('#serverSelect', '建筑服')
    await shot('profiles1280')
    await page.locator('#profiles').getByRole('button', { name: '移除' }).click()
    await page.click('#confirm')
    await page.locator('#serverSelect option[value="建筑服"]').waitFor({ state: 'detached' })
    assert.equal(await page.locator('#serverSelect option').count(), 1)
    assert.equal(await page.inputValue('[name="host"]'), 'mc.example.org')
    await page.evaluate(() => {
      document.documentElement.dataset.theme = 'dark'
      document.getElementById('toast').hidden = true
      Object.assign(window.mock.state, {
        state: { online: true, name: 'MinePartner', food: 16, hp: 18, pos: [145, 68, -212], version: '1.21.4',
          dimension: 'overworld', time: '白天', inventory: { oak_log: 18, oak_planks: 32, cobblestone: 37, glass: 5, bread: 4 },
          players: ['Alex'], ping: 61, escort: { mode: 'guard', player: 'Alex' } },
        desired: true, rooms: [{ key: 'room', title: '演示 · 群聊', enabled: true, links: [{ uid: 'tester', name: '<img src=x>', player: 'Alex' }],
          platform: 'aiocqhttp', relay: 'prefix', control: 'bound', marks: {} }],
        usage: { today: window.mock.today, latest: [{ at: Date.now(), role: 'game', provider: '<img src=x>', model: 'Example', seconds: 2.5, fallback: false, result: '供应商返回 HTTP 503' }], scene_hour: 2, scene_limit: 6, social: { spoken: 1, silent: 1, instant: 3, followup: 5, merged: 2 }, calls: { chat: 2, plan: 6, scene: 2 }, hour: 10, limit: 36, tokens: 4352, reported: 10 },
        events: [
          {kind: 'success', trace: 'T123abc', level: 'info', time: Date.now() / 1000, text: '已完成 · 第 1/1 步 · 跟随 Alex'},
          {kind: 'task', trace: 'T123abc', level: 'info', time: Date.now() / 1000, text: '引擎已接单 · 跟随 Alex'},
          {kind: 'model', trace: 'T123abc', level: 'warning', time: Date.now() / 1000, text: '行动规划 · 供应商返回 HTTP 503'},
          {kind: 'chat', trace: 'Tdef321', time: Date.now() / 1000, text: 'MC 公屏 · 访客模式，仅聊天'},
          {kind: 'game', time: Date.now() / 1000, text: '<img src=x>'}
        ]
      })
      return refresh(true)
    })
    await page.setViewportSize({ width: 1280, height: 930 })
    assert.match(await page.textContent('#toolStatus'), /已在线/)
    await nav('home')
    await page.selectOption('#logFilter', 'issue')
    assert.equal(await page.locator('#events li').count(), 1)
    assert.match(await page.textContent('#events'), /HTTP 503/)
    await page.locator('#events .eventTrace').click()
    assert.equal(await page.locator('#events li').count(), 3)
    assert.equal(await page.inputValue('#logSearch'), 'T123abc')
    await page.fill('#logSearch', 'alex')
    assert.equal(await page.locator('#events li').count(), 2)
    await page.click('#logReset')
    await page.click('#logPause')
    await page.evaluate(() => { window.mock.state.events[4] = {kind: 'connection', time: Date.now() / 1000, text: '已加入世界'}; return refresh(true) })
    assert.equal(await page.locator('#events img[src="x"]').count(), 0)
    assert.ok((await page.textContent('#events')).includes('<img src=x>'))
    await page.click('#logPause')
    assert.match(await page.textContent('#events'), /已加入世界/)
    await page.evaluate(() => window.scrollTo(0, 0))
    assert.match(await page.textContent('#social'), /2 \/ 6 次/)
    assert.match(await page.textContent('#social'), /免点名接话5 句/)
    await page.evaluate(() => {
      window.mock.state.autonomy_mode = 'survival'
      window.mock.state.state.task = { op: 'obtain', progress: { done: 2, total: 3, note: '烧炼铁锭' } }
      window.mock.state.goals = {
        revision: 'board2',
        items: [
          { id: 31, title: '备齐 铁镐 ×1', status: 'active', source: 'QQ', authorized: true, trace: 'T48e9d36a5ec9' },
          { id: 32, title: '交给我 铁镐 ×1', status: 'waiting', source: 'QQ', authorized: true, dimension: 'overworld',
            trace: 'T48e9d36a5ec9', requires: 31, fresh_delivery: true, reason: '等待前置任务 #31 完成' },
          { id: 33, title: '寻找目标 钻石矿', status: 'blocked', source: '游戏', authorized: true, reason: '附近没有新的安全观察点' },
          { id: 34, title: '准备远行的食物', status: 'paused', source: '管理页', authorized: true }
        ],
        recent: [{ id: 30, title: '备齐 石镐 ×1', source: 'QQ', time: Date.now() / 1000 }]
      }
      return refresh(true)
    })
    await nav('goals')
    await page.click('#goalExamples button:first-child')
    await page.click('#goalExamples button:nth-child(2)')
    const draft = await page.inputValue('#goalLine')
    await page.evaluate(() => refresh(true))
    assert.equal(await page.inputValue('#goalLine'), draft)
    await page.click('#goalForm button[value="append"]')
    assert.equal(await page.evaluate(() => window.actions.at(-1).action), '备齐一把石镐 -> 备齐16根火把')
    await page.click('[data-goal="33"] [data-kind="top"]')
    assert.equal(await page.evaluate(() => window.actions.at(-1).goals_revision), 'board2')
    assert.equal(await page.evaluate(() => window.actions.at(-1).id), 33)
    await page.click('[data-goal="33"] [data-kind="remove"]')
    await page.click('#cancel')
    assert.equal(await page.evaluate(() => window.actions.at(-1).kind), 'top')
    assert.match(await page.textContent('#goalLive'), /烧炼铁锭/)
    assert.match(await page.textContent('#finishedGoals'), /石镐/)
    await page.focus('#goalLive [data-kind="history"]')
    await page.evaluate(() => refresh(true))
    assert.equal(await page.evaluate(() => document.activeElement.dataset.kind), 'history')
    assert.match(await page.textContent('[data-goal="32"]'), /等待前置任务 #31 完成.*仅交付本次新增/)
    await page.click('#goalLive [data-kind="cancel"]')
    assert.match(await page.textContent('#dialogText'), /一并移除.*#32/)
    await page.click('#cancel')
    await page.evaluate(() => { window.mock.state.awaiting = { goal: 31, trace: 'T48e9d36a5ec9', observed: true }; return refresh(true) })
    assert.match(await page.textContent('#goalLive'), /看到执行进度.*不会重复下单/)
    await page.evaluate(() => {
      window.mock.state.awaiting = null
      window.originalLogs = window.mock.logs
      const first = window.mock.logs[0]
      window.mock.logs = window.mock.logs.map(r => ({ ...r, trace: 'T48e9d36a5ec9' }))
      Object.assign(window.mock.logs[6], { kind: 'game', level: 'info', text: '建筑保护 · 跳过 stone · 紧邻建筑或设施' })
      Object.assign(window.mock.logs[9], { kind: 'receipt', level: 'warning', text: 'QQ 适配器未接收，稍后补发一次' })
      for (const [kind, text, goal] of [
        ['receipt', '任务回报已补交 QQ 适配器', 31],
        ['control', '已加入待办 · 交给我 铁镐 ×1', 32],
        ['task', '已接单 · 交付 Alex iron_pickaxe ×1', 32],
        ['game', '交付核对 · iron_pickaxe ×1 · 本次新增 · 槽位 36', 32],
        ['progress', '已靠近玩家，正在核对拾取', 32]
      ]) window.mock.logs.push({ ...first, kind, text, goal, trace: 'T48e9d36a5ec9', id: window.mock.logs.length + 1 })
      window.mock.logs.forEach((r, i) => { r.time = first.time + i * 8 })
      return refresh(true)
    })
    await page.click('#goalLive [data-kind="trace"]')
    await page.waitForSelector('#timeline .historyStage')
    assert.equal(await page.locator('#timeline .historyStage').count(), 2)
    assert.match(await page.textContent('#timeline'), /建筑保护.*补交 QQ 适配器.*#32.*本次新增/)
    await page.locator('#toast').waitFor({ state: 'hidden' })
    await shot('timeline')
    await page.setViewportSize({ width: 375, height: 800 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    await shot('timeline-mobile')
    await page.setViewportSize({ width: 1280, height: 900 })
    await nav('goals')
    await page.evaluate(() => {
      window.mock.logs = window.originalLogs
      window.originalGoals = window.mock.state.goals
      window.originalTask = window.mock.state.state.task
      window.mock.state.state.task = null
      window.mock.state.goals = { revision: 'wait', next_id: 9, items: [
        { id: 5, title: '找铁矿', status: 'waiting', source: 'QQ', authorized: true, reason: '避险后等待复查，4 秒后重试' },
        { id: 7, title: '做一把铁镐', status: 'waiting', source: 'QQ', authorized: true, reason: '等待 #5 完成或移除' },
        { id: 9, title: '找工作台', status: 'waiting', source: '游戏', authorized: true }
      ], recent: [] }
      return refresh(true)
    })
    assert.match(await page.textContent('#goalSummary'), /下一项 #9/)
    assert.match(await page.textContent('#goalLive'), /#9 找工作台/)
    assert.match(await page.textContent('[data-goal="5"]'), /4 秒后重试/)
    assert.match(await page.textContent('[data-goal="7"]'), /等待 #5/)
    await page.evaluate(() => {
      window.mock.state.goals = { revision: 'paused', items: [
        { id: 8, title: '找床', status: 'active', source: 'QQ', pause_after: true, authorized: true }
      ], recent: [] }
      return refresh(true)
    })
    assert.match(await page.textContent('#goalLive'), /完成后暂停/)
    assert.equal(await page.isDisabled('#resumeGoals'), false)
    assert.equal(await page.isDisabled('#pauseGoals'), true)
    await page.evaluate(() => {
      window.mock.state.goals = window.originalGoals
      window.mock.state.state.task = window.originalTask
      return refresh(true)
    })
    await page.click('#goalLive [data-kind="history"]')
    assert.equal(await page.locator('#historyRows li').count(), 10)
    assert.match(await page.textContent('#historyRows li:first-child'), /已加入待办/)
    assert.equal(await page.inputValue('#historyGoal'), '31')
    await page.locator('#historyRows li:last-child button').last().click()
    assert.equal(await page.locator('#historyRows li').count(), 9)
    await page.click('#historyFocus button:first-child')
    assert.equal(await page.inputValue('#historyGoal'), '31')
    await page.click('#historyReset')
    assert.equal(await page.isVisible('#timeline'), false)
    await page.selectOption('#historyLevel', 'issue')
    assert.equal(await page.locator('#historyRows li').count(), 1)
    await page.selectOption('#historyLevel', 'all')
    await page.selectOption('#historyKind', 'receipt')
    assert.match(await page.textContent('#historyRows'), /任务回执/)
    await page.click('#historyReset')
    await page.click('#historyMore')
    await page.selectOption('#historyRole', 'goal')
    await page.selectOption('#historyModel', 'Forest-Plus')
    assert.equal(await page.locator('#historyRows li').count(), 1)
    await page.click('#historyReset')
    await page.fill('#historySearch', 'not-found')
    await page.press('#historySearch', 'Enter')
    await page.waitForSelector('#historyRows .blank')
    assert.equal(await page.isDisabled('#historyExport'), true)
    await page.click('#historyReset')
    await page.click('#historyLive')
    await page.evaluate(() => {
      const rows = window.mock.logs
      for (let i = 11; i <= 511; i++) rows.push({ ...rows[0], id: i, goal: 40, text: i === 511 ? '=7+4<img src=x>' : '测试任务 · ' + i })
      window.mock.state.log_revision++
      return refresh(true)
    })
    assert.equal(await page.locator('#historyRows li').count(), 10)
    await page.click('#historyLive')
    assert.equal(await page.locator('#historyRows li').count(), 40)
    assert.equal(await page.locator('#historyRows img').count(), 0)
    assert.match(await page.textContent('#historyRows'), /<img src=x>/)
    await page.click('#historyNext')
    assert.match(await page.textContent('#historyPosition'), /41–80/)
    await page.evaluate(() => { window.mock.logs.push({ ...window.mock.logs[0], id: 512, text: '后来加入的记录' }); window.mock.state.log_revision++; return refresh(true) })
    await page.click('#historyPrev')
    assert.doesNotMatch(await page.textContent('#historyRows'), /后来加入/)
    const exportEvent = page.waitForEvent('download')
    await page.click('#historyExport')
    const journalDownload = await exportEvent
    const csv = fs.readFileSync(await journalDownload.path(), 'utf8')
    assert.equal(csv.trim().split('\n').length, 512)
    assert.match(csv, /"'=7\+4<img src=x>"/)
    assert.doesNotMatch(csv, /后来加入/)
    await journalDownload.delete()
    await page.evaluate(() => { window.mock.historyFail = true })
    await page.click('#historyRefresh')
    assert.match(await page.textContent('#historyStatus'), /未能读取/)
    await page.evaluate(() => { window.mock.historyFail = false; window.mock.slowHistory = true })
    await page.click('#historyStatus button')
    await page.evaluate(() => {
      window.mock.logs.splice(10)
      window.mock.state.log_world = 'new'
      return refresh(true)
    })
    await page.evaluate(() => window.releaseHistory())
    assert.equal(await page.locator('#historyRows li').count(), 10)
    assert.equal(await page.locator('#historyModel option').count(), 2)
    await page.evaluate(() => { window.mock.slowHistory = true })
    await page.click('#historyRefresh')
    await page.fill('#historySearch', '已加入待办')
    await nav('home')
    await page.evaluate(() => window.releaseHistory())
    await nav('history')
    await page.waitForFunction(() => document.querySelectorAll('#historyRows li').length === 1)
    assert.match(await page.textContent('#historyRows'), /已加入待办/)
    assert.equal(await page.isDisabled('#historyExport'), false)
    await page.click('#historyReset')
    await page.selectOption('#historyRange', 'custom')
    await page.fill('#historySince', '2026-01-01T13:00')
    await page.fill('#historyUntil', '2026-01-01T10:00')
    await page.locator('#historySearch').focus()
    assert.match(await page.textContent('#historyStatus'), /开始时间/)
    await page.click('#historyReset')
    await page.click('#historyMore')
    await page.evaluate(() => { document.getElementById('toast').hidden = true })
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 930 })
      assert.ok(await page.locator('nav').evaluate(nav => nav.scrollWidth <= nav.clientWidth + 1), 'navigation busy ' + width)
      for (const key of ['home', 'server', 'goals', 'chat', 'brain', 'report', 'history', 'rules', 'build']) {
        await nav(key)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, key + ' dark ' + width)
        if (width === 1280) await shot(key + 'dark')
        if (key === 'goals' && (width === 390 || width === 320)) await shot(key + 'dark' + width)
      }
    }
    await page.setViewportSize({ width: 1280, height: 930 })
    assert.equal(await page.locator('#rooms img[src="x"]').count(), 0)
    assert.equal(await page.locator('#modelResults img[src="x"]').count(), 0)
    assert.match(await page.textContent('#modelResults'), /HTTP 503 · 2.5 秒/)
    assert.ok((await page.locator('#rooms').textContent()).includes('<img src=x>'))
    const canvas = () => page.locator('canvas').evaluate(c => {
      const data = c.getContext('2d').getImageData(0, 0, c.width, c.height).data
      let painted = 0
      for (let i = 3; i < data.length; i += 4) if (data[i] > 150) painted++
      return painted
    })
    for (const name in templates) {
      await page.locator('#templates [data-name="' + name + '"]').click()
      const full = await canvas()
      await page.locator('#layers').press('Home')
      assert.ok(full !== await canvas(), 'layer slice ' + name)
      await page.locator('#layers').press('End')
      assert.equal(await canvas(),full, 'full drawing ' + name)
      for (let i = 0; i < 4; i++) await page.locator('#rotateView').click()
      assert.ok(full === await canvas(), 'rotate ' + name)
    }
    await page.locator('#templates [data-name="camp"]').click()
    await page.click('#supply')
    await page.click('#confirm')
    assert.equal(await page.evaluate(() => actions.at(-1).action), 'supply camp')
    await page.click('#queueBuild')
    await page.click('#confirm')
    await page.locator('#goals').waitFor({ state: 'visible' })
    assert.equal(await page.evaluate(() => actions.at(-1).action), 'supply camp -> build camp')
    await nav('build')
    await page.locator('#templates [data-name="cabin"]').click()
    await page.locator('#startBuild').click()
    await page.locator('#cancel').click()
    assert.equal(await page.evaluate(() => actions.at(-1).op), 'site')
    await page.locator('#startBuild').click()
    await page.locator('#confirm').click()
    assert.equal(await page.evaluate(() => actions.at(-1).action), 'build cabin 6 64 8')
    await page.locator('#panic').click()
    assert.equal(await page.evaluate(() => actions.at(-1).op), 'stop')
    await nav('server')
    await page.evaluate(async () => {
      Object.assign(window.mock.state, { desired: false, state: { online: false }, paired: false, connector: false })
      await refresh(true)
    })
    const saveServer = () => page.locator('#serverForm button[type="submit"]').click()
    await page.fill('[name="version"]', '1.21.4')
    await page.selectOption('[name="transport"]', 'forge')
    assert.equal(await page.isVisible('[name="auth"]'), false)
    assert.equal(await page.isVisible('[name="version"]'), false)
    assert.equal(await page.inputValue('[name="version"]'), '1.20.1')
    await page.selectOption('[name="transport"]', 'local')
    assert.equal(await page.inputValue('[name="version"]'), '1.21.4')
    await page.selectOption('[name="transport"]', 'forge')
    await page.fill('[name="username"]', 'Alice')
    await saveServer()
    await page.locator('#forgeUrl').waitFor({state:'visible'})
    const pair = page.locator('#runtime button')
    await page.fill('#forgeUrl', 'ws://public.example.org')
    await pair.click()
    assert.equal(await page.evaluate(() => window.actions.at(-1).op), 'save')
    await page.fill('#forgeUrl', 'wss://bot.example.org')
    await page.evaluate(() => refresh(true))
    assert.equal(await page.evaluate(() => document.activeElement.id), 'forgeUrl')
    await page.fill('[name="port"]', '25578')
    await pair.click()
    assert.equal(await page.evaluate(() => window.actions.at(-1).op), 'save')
    await saveServer()
    assert.equal(await page.inputValue('#forgeUrl'), '')
    await page.fill('#forgeUrl', 'wss://bot.example.org')
    await pair.click()
    await page.locator('#secret').waitFor()
    const cfg = JSON.parse(await page.inputValue('#secret'))
    assert.deepEqual(cfg, {host:'mc.example.org',port:25578,username:'Alice',url:'wss://bot.example.org/minepartner',token:'demo'.repeat(11)})
    await page.click('#confirm')
    await page.waitForFunction(() => !document.querySelector('#secret').value)
    await pair.click()
    await page.click('#cancel')
    assert.equal(await page.evaluate(() => actions.filter(a => a.op === 'rotate').length), 1)
    for (const route of ['pc', 'host']) {
      await page.selectOption('[name="forge_route"]', route)
      await page.fill('[name="username"]', 'Moss_24')
      await saveServer()
      assert.equal(await page.isVisible('#forgeUrl'), false)
      assert.equal(await page.isVisible('[name="relay_port"]'), route === 'pc')
      await page.locator('#runtime .compact').click()
      await page.click('#confirm')
      await page.locator('#pairFiles a').first().waitFor()
      const files = await page.locator('#pairFiles a').evaluateAll(list => list.map(a => a.download))
      assert.deepEqual(files, ['mp-server-Moss_24.json', ...(route === 'pc' ? ['forge-pc-Moss_24.json'] : [])])
      await page.locator('#pairFiles button').first().click()
      const file = await page.inputValue('#secret')
      assert.equal(JSON.parse(file).username, 'Moss_24')
      assert.ok(!file.includes('private-pc-demo'))
      await page.setViewportSize({ width: 320, height: 700 })
      assert.ok(await page.evaluate(() => document.querySelector('#dialog').scrollWidth <= document.querySelector('#dialog').clientWidth))
      await page.click('#confirm')
      await page.waitForFunction(() => !document.querySelector('#secret').value && !document.querySelector('#pairFiles a'))
      if (route === 'pc') {
        await page.locator('#runtime .link').click()
        await page.click('#confirm')
        await page.locator('#pairFiles a').first().waitFor()
        assert.equal(await page.locator('#pairFiles a').count(), 1)
        assert.equal(await page.locator('#pairFiles a').getAttribute('download'), 'forge-pc-Moss_24.json')
        await page.click('#confirm')
      }
      await page.setViewportSize({ width: 1280, height: 930 })
    }
    await page.evaluate(async () => {
      Object.assign(window.mock.state, { connector: true, desired: true, mod_version:'0.1.2',
        forge_actions:['follow','guard','enter','bedspawn','seek','collect','obtain','craft','activate','gear','door','dig','give','supply','build'],
        state: { online:true, version:'1.20.1', name:'Moss_24',food:18,hp:20, time:'白天',home_protected:false,
          forge:{version:'47.4.6',items:2800,blocks:1910,botania:'1.20.1-457-FORGE',ysm:'2.6.5',ftbultimine:'2001.1.8',
            aiotbotania:'1.20.1-4.0.8',mythicbotany:'1.20.1-4.0.4',libx:'1.20.1-5.0.14',
            sophisticatedbackpacks:'3.26.30.2331',sophisticatedcore:'1.5.54.2580',dynamiclights:'1.20.1.3',
            ftblibrary:'2001.2.13',architectury:'9.2.14',curios:'5.14.1+1.20.1',voicechat:'2.6.28',patchouli:'1.20.1-85-FORGE'} } })
      document.getElementById('toast').hidden = true
      await refresh(true)
    })
    assert.match(await page.textContent('#runtime'), /FTB Ultimine/)
    assert.match(await page.textContent('#runtime'), /2001\.2\.13/)
    for (const label of ['植物魔法全能工具', '神话植物学', 'LibX', '5.0.14', '精妙核心', '精妙背包', '3.26.30.2331', '动态光源', '1.20.1.3']) {
      assert.ok((await page.textContent('#runtime .forgeMods')).includes(label), label)
    }
    assert.ok(await pair.isDisabled())
    await page.click('#runtime summary')
    await page.evaluate(() => refresh(true))
    assert.ok(await page.isVisible('#runtime details p'))
    assert.match(await page.textContent('#runtime details'), /精妙背包/)
    assert.match(await page.textContent('#runtime details'), /用这张床设重生点/)
    assert.match(await page.textContent('#runtime details'), /mpmsg Moss_24 跟着我/)
    assert.match(await page.textContent('#runtime details'), /副手拿火把/)
    assert.match(await page.textContent('#runtime details'), /精灵凝聚板/)
    assert.match(await page.textContent('#runtime'), /范围外 · 自动识别建筑/)
    await page.evaluate(async () => { window.mock.state.state.home_protected = true; await refresh(true) })
    assert.match(await page.textContent('#runtime'), /家园保护范围内/)
    assert.match(await page.textContent('#runtime details'), /取消这里的保护/)
    assert.match(await page.textContent('#runtime'), /需要 Forge 伙伴 0\.1\.4/)
    assert.ok(await page.isDisabled('#quick [data-op="exit"]'))
    assert.ok(await page.isEnabled('#quick [data-op="enter"]'))
    await page.evaluate(async () => {
      const data = window.mock.state
      data.mod_version = '0.1.4'
      data.forge_actions.push('exit', 'organize', 'prospect')
      Object.assign(data.state, { sprinting: true, freeSlots: 0, indoors: true, dimension: '主世界' })
      await refresh(true)
    })
    assert.doesNotMatch(await page.textContent('#runtime'), /需要 Forge 伙伴 0\.1\.4/)
    assert.match(await page.textContent('#runtime details'), /自动疾跑/)
    assert.match(await page.textContent('#runtime details'), /阶梯矿道/)
    await nav('home')
    assert.match(await page.textContent('#place'), /有屋顶 · 疾跑中/)
    assert.match(await page.textContent('#hand'), /空位 0 格/)
    for (const op of ['enter', 'exit', 'organize']) {
      await page.click('#quick [data-op="' + op + '"]')
      const payload = await page.evaluate(() => window.actions.at(-1))
      assert.deepEqual([payload.op, payload.action], ['action', op])
    }
    await page.evaluate(async () => {
      Object.assign(window.mock.state.state, {
        sprinting: false, indoors: false, freeSlots: 18,
        task: { op: 'prospect', progress: { done: 2, total: 8, y: -11, mined: 1, advanced: 15 } }
      })
      await refresh(true)
    })
    assert.doesNotMatch(await page.textContent('#place'), /有屋顶|疾跑中/)
    assert.match(await page.textContent('#task'), /矿道推进 15 格 · 当前高度 -11 · 已开采 1 块矿石/)
    for (const width of [1280, 390, 320]) {
      await page.setViewportSize({ width, height: 930 })
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, 'prospect ' + width)
      await shot('prospect' + width)
    }
    await nav('server')
    assert.ok(await page.isVisible('#runtime details p'))
    await page.evaluate(() => window.scrollTo(0, 0))
    for (const width of [1280, 840, 390, 320]) {
      await page.setViewportSize({ width, height: 930 })
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, 'forge ' + width)
      if (width === 390) await page.evaluate(() => { document.documentElement.dataset.theme = 'light' })
      await shot('forge' + width)
    }
    assert.deepEqual(errors, [])
    console.log('9 sections, 10 widths, Forge pairing, dark mode, history, goals, usage filters, CSV, errors, settings, safe rendering, plans, confirmation and stop passed.')
  } finally { await browser.close() }
}
run().catch(e => { console.error(e); process.exitCode = 1 })
