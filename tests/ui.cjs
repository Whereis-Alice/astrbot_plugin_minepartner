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
      window.mock = data
      window.AstrBotPluginView = {
        ready: async () => {},
        apiGet: async (key, params) => {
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
          if (payload.op === 'save') Object.assign(data.settings.settings, payload.settings)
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
      for (const key of ['home', 'server', 'chat', 'brain', 'report', 'build', 'rules']) {
        await nav(key)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, key + ' ' + width)
        if ([1280, 840, 620, 390, 320].includes(width) && ['home', 'build', 'brain', 'server', 'report', 'chat'].includes(key)) await shot(key + width)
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
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 930 })
      for (const key of ['home', 'server', 'chat', 'brain', 'report', 'rules', 'build']) {
        await nav(key)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, key + ' dark ' + width)
        if (width === 1280) await shot(key + 'dark')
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
    await page.locator('#templates [data-name="cabin"]').click()
    await page.locator('#startBuild').click()
    await page.locator('#cancel').click()
    assert.equal(await page.evaluate(() => actions.at(-1).op), 'site')
    await page.locator('#startBuild').click()
    await page.locator('#confirm').click()
    assert.equal(await page.evaluate(() => actions.at(-1).action), 'build cabin 6 64 8')
    await page.locator('#panic').click()
    assert.equal(await page.evaluate(() => actions.at(-1).op), 'stop')
    assert.deepEqual(errors, [])
    console.log('7 sections, 10 widths, dark mode, usage filters, CSV, errors, settings, safe rendering, plans, confirmation and stop passed.')
  } finally { await browser.close() }
}
run().catch(e => { console.error(e); process.exitCode = 1 })
