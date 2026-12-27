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
const mock = {
  state: {
    state: { online: false }, reason: '尚未连接', revision: 'abc', node: true, dependencies: true,
    rooms: [], pending: [], events: [], usage: { hour: 0, limit: 36, calls: {}, reported: 0, tokens: 0 },
    tools: ['query', 'action', 'combat', 'gather', 'craft', 'items', 'interact', 'build', 'say', 'propose'].map((name, i) => ({ name: 'minepartner_' + name, title: ['观察与配方', '同行与组合行动', '战斗与护卫', '采掘与农作', '合成', '装备与分享', '容器、熔炉与交互', '建造', '发言', '指令建议'][i], state: 'active', calls: 0 })),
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
      window.mock = data
      window.AstrBotPluginView = {
        ready: async () => {},
        apiGet: async key => data[key],
        apiPost: async (key, payload) => {
          window.actions.push(payload)
          if (payload.op === 'site') return { site: { origin: [6, 64, 8], dimension: 'overworld', total: 71, remaining: 71, missing: {}, grounded: 15 } }
          if (payload.op === 'save') Object.assign(data.settings.settings, payload.settings)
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
    const sizes = [1280, 840, 620, 390, 320]
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 930 })
      for (const key of ['home', 'server', 'chat', 'brain', 'build', 'rules']) {
        await nav(key)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, key + ' ' + width)
        if (['home', 'build', 'brain', 'server'].includes(key)) await shot(key + width)
      }
    }
    assert.equal(await page.locator('[name]').count() > Object.keys(schema).length, true)
    for (const key of Object.keys(schema)) assert.equal(await page.locator('form [name="' + key + '"]').count(), 1)
    assert.equal(await page.locator('#panic').isDisabled(), true)
    await nav('brain')
    assert.equal(await page.inputValue('[name="alias"]'), '')
    assert.equal(await page.isChecked('[name="native_tool"]'), true)
    assert.equal(await page.isChecked('[name="native_snapshot"]'), false)
    assert.match(await page.textContent('#toolStatus'), /离线/)
    assert.match(await page.textContent('#tools'), /minepartner_action/)
    assert.match(await page.textContent('#registered'), /10 \/ 10/)
    assert.match(await page.textContent('#tools'), /minepartner_craft/)
    assert.equal(await page.inputValue('[name="companion_mode"]'), 'natural')
    assert.match(await page.textContent('[name="scene_provider"]'), /跟随角色对话/)
    assert.equal(await page.inputValue('[name="followup_seconds"]'), '60')
    assert.equal(await page.inputValue('[name="followup_turns"]'), '3')
    assert.equal(await page.inputValue('[name="scene_calls_hour"]'), '4')
    await page.selectOption('[name="companion_mode"]', 'lively')
    await page.selectOption('[name="scene_provider"]', 'demo')
    await page.fill('[name="scene_calls_hour"]', '6')
    await page.locator('#brainForm button[type="submit"]').click()
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.scene_calls_hour), 6)
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.scene_provider), 'demo')
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.companion_mode), 'lively')
    await nav('server')
    await page.fill('input[name="host"]', 'mc.example.org')
    await page.locator('#serverForm button[type="submit"]').click()
    assert.equal(await page.evaluate(() => window.actions.at(-1).settings.host), 'mc.example.org')
    await page.evaluate(() => {
      document.documentElement.dataset.theme = 'dark'
      document.getElementById('toast').hidden = true
      Object.assign(window.mock.state, {
        state: { online: true, name: 'MinePartner', food: 16, hp: 18, pos: [145, 68, -212], version: '1.21.4',
          dimension: 'overworld', time: '白天', inventory: { oak_log: 18, oak_planks: 32, cobblestone: 37, glass: 5, bread: 4 },
          players: ['Alex'], ping: 61, escort: { mode: 'guard', player: 'Alex' } },
        desired: true, rooms: [{ key: 'room', title: '演示 · 群聊', enabled: true, links: [{ uid: 'tester', name: '<img src=x>', player: 'Alex' }],
          platform: 'aiocqhttp', relay: 'prefix', control: 'bound', marks: {} }],
        usage: { scene_hour: 2, scene_limit: 6, social: { spoken: 1, silent: 1, instant: 3, followup: 5, merged: 2 }, calls: { chat: 2, plan: 6, scene: 2 }, hour: 10, limit: 36, tokens: 4352, reported: 10 },
        events: [{ kind: 'success', time: Date.now() / 1000, text: '模拟 · 已进入世界' }]
      })
      return refresh(true)
    })
    await page.setViewportSize({ width: 1280, height: 930 })
    assert.match(await page.textContent('#toolStatus'), /已在线/)
    assert.match(await page.textContent('#social'), /2 \/ 6 次/)
    assert.match(await page.textContent('#social'), /免点名接话5 句/)
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 930 })
      for (const key of ['home', 'server', 'chat', 'brain', 'rules', 'build']) {
        await nav(key)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, key + ' dark ' + width)
        if (width === 1280) await shot(key + 'dark')
      }
    }
    await page.setViewportSize({ width: 1280, height: 930 })
    assert.equal(await page.locator('#rooms img[src="x"]').count(), 0)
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
    console.log('6 sections, 5 widths, dark mode, all settings, safe rendering, plans, confirmation and stop passed.')
  } finally { await browser.close() }
}
run().catch(e => { console.error(e); process.exitCode = 1 })
