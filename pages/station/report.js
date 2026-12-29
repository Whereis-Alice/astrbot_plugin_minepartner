'use strict'

// This script is loaded before app.js. It only calls the host bridge on opening
// the usage tab, changing the range or observing a new counter revision.
let reportData, reportKey, reportEpoch = 0, reportMode = 'model', selectedDay
const numberKeys = 'records reported total input cached output input_reports cache_reports output_reports total_only failed cancelled turns partial summaries'.split(' ')
const fmt = n => n.toLocaleString('zh-CN')
const roleTitle = role => role === 'native' ? 'QQ 工具回合' : roles[role] || '其他用途'
const sourceTitle = row => row.role === 'native' ? 'QQ 工具回合' : '插件直调'
const readToken = (r, name, field) => r[field] ? fmt(r[name]) : '—'
const reported = r => readToken(r, 'total', 'reported')

function initReport () {
  $('reportDays').onchange = () => { selectedDay = null; loadReport() }
  $('reportSource').onchange = () => { selectedDay = null; if (reportData) renderReport() }
  $('exportCsv').onclick = exportReport
  for (const b of $('breakModes').children) {
    b.onclick = () => {
      reportMode = b.dataset.by
      if (reportData) drawTable(filteredRows())
    }
  }
}
async function loadReport (force = false) {
  const days = $('reportDays').value
  const today = state?.usage.today
  const key = [days, today?.day, today?.revision, today?.error].join('|')
  if (!force && key === reportKey) return
  const sequence = ++reportEpoch
  reportKey = key
  const notice = $('reportStatus')
  $('exportCsv').disabled = true
  if (String(reportData?.days) !== days) {
    reportData = null
    $('reportBody').hidden = true
    notice.textContent = '正在读取用量…'
    notice.hidden = false
    $('period').textContent = '按北京时间汇总所有服务器'
  }
  try {
    const result = await api.apiGet('usage', { days })
    if (sequence !== reportEpoch) return
    if (!result || String(result.days) !== days || !Array.isArray(result.rows)) throw new Error('invalid range')
    reportData = result
    renderReport()
  } catch {
    if (sequence !== reportEpoch) return
    $('reportBody').hidden = true
    reportData = null
    notice.replaceChildren('这次没能读取用量，请检查插件版本或稍后重试。', btn('重新读取', () => loadReport(true)))
    notice.hidden = false
  }
}
function filteredRows () {
  const source = $('reportSource').value
  return reportData.rows.filter(r => source === 'all' || (r.role === 'native') === (source === 'native'))
}
function emptyCounts () { return Object.fromEntries(numberKeys.map(k => [k, 0])) }
function addCounts (target, row) {
  for (const k of numberKeys) target[k] += row[k] || 0
  return target
}
function aggregate (rows, by) {
  const groups = new Map()
  for (const row of rows) {
    const key = by === 'model' ? JSON.stringify([row.provider, row.model]) : row[by]
    if (!groups.has(key)) groups.set(key, { ...row, ...emptyCounts(), direct: 0, native: 0 })
    const group = groups.get(key)
    addCounts(group, row)
    group[row.role === 'native' ? 'native' : 'direct'] += row.total
  }
  return [...groups.values()].sort((a, b) => by === 'day' ? b.day.localeCompare(a.day) : b.total - a.total || b.records - a.records)
}
function renderReport () {
  const rows = filteredRows()
  const t = rows.reduce(addCounts, emptyCounts())
  const { start, day, days, error } = reportData
  $('period').textContent = (days === 1 ? day : start + ' 至 ' + day) + ' · 北京时间 · 所有服务器'
  $('exportCsv').disabled = !rows.length
  const notices = []
  if (error === 'read') notices.push('无法读取历史文件，已保留原文件。当前只显示本次运行数据，重载会丢失新增记录。')
  if (error === 'write') notices.push('用量写入失败，将自动重试。重启前请检查插件数据目录的权限和剩余空间。')
  if (t.records > t.reported) notices.push((t.records - t.reported) + ' 条记录未报告总量。')
  if (t.total_only) notices.push(t.total_only + ' 条只有总量。')
  if (t.partial) notices.push(t.partial + ' 个 QQ 回合只能获取部分请求或末次回复。')
  if (t.summaries) notices.push(t.summaries + ' 个 QQ 回合只提供整轮汇总，分别按一条记录显示。')
  const status = $('reportStatus')
  status.textContent = notices.join(' ')
  status.hidden = !notices.length
  $('reportBody').hidden = false
  $('charts').hidden = !rows.length
  $('breakdown').hidden = !rows.length
  if (!rows.length) {
    $('tokenSummary').replaceChildren(blank('所选范围暂无模型记录。游戏里的跟随、打怪和避险可以在本地完成。', true))
    return
  }
  const percent = Math.floor(100 * t.reported / t.records)
  function metric (title, n, foot) { return div('metric', el('small', title), el('b', n), el('small', foot)) }
  const sub = [t.turns ? t.turns + ' 个 QQ 回合' : '', t.failed ? t.failed + ' 次失败' : '', t.cancelled ? t.cancelled + ' 次中断' : ''].filter(Boolean)
  $('tokenSummary').replaceChildren(
    metric('已报告 Token', reported(t), '总量覆盖率 ' + percent + '%'),
    metric('输入', readToken(t, 'input', 'input_reports'), '含已缓存输入'),
    metric('缓存命中', readToken(t, 'cached', 'cache_reports'), t.cache_reports + ' 条提供明细'),
    metric('输出', readToken(t, 'output', 'output_reports'), t.output_reports + ' 条提供明细'),
    metric(t.summaries ? '已报告 / 记录' : '已报告 / 请求', fmt(t.reported) + ' / ' + fmt(t.records), sub.join(' · ') || '插件直接调用'))
  drawDays(rows)
  const rolesByTotal = aggregate(rows, 'role')
  $('roleTotals').replaceChildren(...rolesByTotal.map(r => {
    const item = div('roleItem', line(roleTitle(r.role), reported(r)))
    const bar = progress(r.total, t.total || 1, roleTitle(r.role))
    bar.className = r.role === 'native' ? 'nativeBar' : ''
    item.append(bar)
    return item
  }))
  drawTable(rows)
}
function drawDays (rows) {
  const chart = $('dailyBars')
  const sums = new Map(aggregate(rows, 'day').map(r => [r.day, r]))
  const max = Math.max(1, ...[...sums.values()].map(r => r.total))
  const { start, days } = reportData
  const first = Date.parse(start + 'T00:00:00Z')
  const dates = Array.from({ length: days }, (_, i) => new Date(first + 86400000 * i).toISOString().slice(0, 10))
  const oldFocus = chart.contains(document.activeElement)
  const previousDay = selectedDay
  if (!sums.has(selectedDay)) selectedDay = [...sums.keys()][0]
  const choose = day => {
    selectedDay = day
    for (const b of chart.children) b.setAttribute('aria-pressed', String(b.dataset.day === day))
    const r = sums.get(day)
    $('dayDetail').replaceChildren(el('b', day.slice(5).replace('-', '/')), ...(r
      ? [el('strong', reported(r) + ' Token'), el('span', r.reported + '/' + r.records + ' 条已报告')]
      : [el('span', '没有模型记录')]))
    if (r) {
      for (const k of ['direct', 'native']) {
        const part = rows.filter(x => x.day === day && (x.role === 'native') === (k === 'native'))
        if (part.length) $('dayDetail').append(el('span', (k === 'direct' ? '插件直调 ' : 'QQ 工具回合 ') + reported(part.reduce(addCounts, emptyCounts())), 'legend ' + k))
      }
    }
  }
  chart.replaceChildren(...dates.map(day => {
    const r = sums.get(day)
    const b = btn('', () => choose(day), 'dayBar')
    b.dataset.day = day
    b.title = day + ' · ' + (r ? reported(r) + ' Token · ' + r.reported + '/' + r.records + ' 条已报告' : '无记录')
    b.setAttribute('aria-label', b.title)
    for (const k of ['direct', 'native']) {
      const part = el('span', null, k)
      part.style.height = ((r?.[k] || 0) / max * 100) + '%'
      if (r?.[k]) part.style.minHeight = '2px'
      b.append(part)
    }
    if (r?.native) b.classList.add('withNative')
    if (r && !r.reported) b.classList.add('missing')
    return b
  }))
  const ticks = days === 1 ? [0] : days === 90 ? [0, 15, 30, 45, 60, 75, 89] : [0, Math.floor((days - 1) / 2), days - 1]
  $('chartLabels').replaceChildren(...ticks.map(i => el('small', dates[i].slice(5).replace('-', '/'))))
  choose(selectedDay)
  if (previousDay !== selectedDay) {
    const scroll = $('chartScroll')
    scroll.scrollLeft = scroll.scrollWidth * (dates.indexOf(selectedDay) + 0.5) / days - scroll.clientWidth / 2
  }
  if (oldFocus) chart.querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true })
}
function drawTable (rows) {
  const by = reportMode
  for (const b of $('breakModes').children) b.setAttribute('aria-pressed', String(b.dataset.by === by))
  const headers = [{ model: '模型 / 供应商', role: '用途', day: '日期' }[by], '总量', '输入', '缓存命中', '输出', '报告 / 记录']
  const table = el('table')
  const header = table.createTHead().insertRow()
  for (const title of headers) {
    const th = el('th', title)
    th.scope = 'col'
    header.append(th)
  }
  const body = table.createTBody()
  for (const r of aggregate(rows, by)) {
    const tr = body.insertRow()
    const th = el('th')
    th.scope = 'row'
    if (by === 'model') th.append(el('strong', r.model || '未提供模型'), el('small', r.provider || '未提供供应商'))
    else th.textContent = by === 'role' ? roleTitle(r.role) : r.day
    tr.append(th)
    const values = [reported(r), readToken(r, 'input', 'input_reports'), readToken(r, 'cached', 'cache_reports'), readToken(r, 'output', 'output_reports'), fmt(r.reported) + ' / ' + fmt(r.records)]
    values.forEach((value, i) => {
      const cell = tr.insertCell()
      cell.dataset.name = headers[i + 1]
      cell.textContent = value
    })
  }
  $('tokenTable').replaceChildren(table)
}
function exportReport () {
  if (!reportData) return
  const csv = [['日期(UTC+8)', '来源', '用途', '供应商', '模型', '总量', '输入', '缓存命中', '输出', '记录数', '报告总量', '报告输入', '报告缓存', '报告输出', '只有总量', '失败', '中断', 'QQ回合', '不完整回合', '仅回合汇总']]
  for (const r of filteredRows()) {
    csv.push([r.day, sourceTitle(r), roleTitle(r.role), r.provider, r.model,
      r.reported ? r.total : '', r.input_reports ? r.input : '', r.cache_reports ? r.cached : '', r.output_reports ? r.output : '',
      r.records, r.reported, r.input_reports, r.cache_reports, r.output_reports, r.total_only, r.failed, r.cancelled, r.turns, r.partial, r.summaries])
  }
  downloadCSV(csv, ['MinePartner', reportData.start, reportData.day, $('reportSource').value].join('_'))
}
function csvText (csv) {
  const quote = value => {
    let s = String(value ?? '')
    if (/^\s*[=+\-@＝＋－＠\t\r\n]/.test(s)) s = "'" + s
    return '"' + s.replaceAll('"', '""') + '"'
  }
  return csv.map(line => line.map(quote).join(',')).join('\r\n') + '\r\n'
}
function downloadCSV (rows, name, chunks = []) {
  const file = URL.createObjectURL(new Blob(['\ufeff', csvText(rows), ...chunks], { type: 'text/csv;charset=utf-8' }))
  const a = el('a')
  a.href = file
  a.download = name + '.csv'
  document.body.append(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(file), 1500)
}
