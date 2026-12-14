// Ideas render check (NOT shipped): renders the real desktop/plugin.js with the host Desktop's own React and built
// stylesheet in an isolated headless Chrome, drives the Ideas lifecycle against the in-browser contract double
// (sdk-double.mjs) and saves screenshots + a JSON summary.
//   node tests/ui/render/shoot.mjs <vendor-dir (from scripts/harness/build_vendor.sh)> <out-dir>
// Env: RC_PLAYWRIGHT_CORE (path to playwright-core), RC_CHROME (Chrome executable), RC_HOST_CSS (host built CSS).
// Only 127.0.0.1 is reachable from the page; every other request is aborted and counted.
import http from 'node:http'
import { readFileSync, mkdirSync, writeFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'

const [VENDOR, OUT] = process.argv.slice(2)
if (!VENDOR || !OUT) { console.error('usage: shoot.mjs <vendor-dir> <out-dir>'); process.exit(2) }
const HERE = path.dirname(fileURLToPath(import.meta.url))
const PLUGIN = path.resolve(HERE, '../../..')
const FX = path.resolve(HERE, '../fixtures')
const { chromium } = createRequire(import.meta.url)(process.env.RC_PLAYWRIGHT_CORE)
mkdirSync(OUT, { recursive: true })

const files = { '/': [path.join(HERE, 'index.html'), 'text/html'], '/sdk.mjs': [path.join(HERE, 'sdk-double.mjs'), 'text/javascript'],
  '/plugin.js': [path.join(PLUGIN, 'desktop/plugin.js'), 'text/javascript'], '/host.css': [process.env.RC_HOST_CSS, 'text/css'] }
for (const f of readdirSync(VENDOR)) files[`/vendor/${f}`] = [path.join(VENDOR, f), 'text/javascript']
const srv = http.createServer((req, res) => {
  const u = req.url.split('?')[0]
  let f = files[u]
  if (!f && u.startsWith('/fx/') && !u.includes('..')) f = [path.join(FX, u.slice(4)), 'application/json']
  try {
    const body = readFileSync(f[0])
    res.writeHead(200, { 'content-type': f[1], 'cache-control': 'no-store' }); res.end(body)
  } catch { res.writeHead(404); res.end('not found') }
})
await new Promise((r) => srv.listen(0, '127.0.0.1', r))
const BASE = `http://127.0.0.1:${srv.address().port}`

const browser = await chromium.launch({ executablePath: process.env.RC_CHROME, headless: true,
  args: ['--no-first-run', '--no-default-browser-check', '--disable-sync', '--disable-component-update', '--disable-features=MediaRouter,OptimizationHints'] })
const summary = { base: BASE, shots: [], checks: [], blocked: [], console_errors: [] }
const check = (name, ok, detail) => { summary.checks.push({ name, ok: !!ok, ...(detail ? { detail } : {}) }); if (!ok) console.error('CHECK FAILED', name, detail || '') }

async function page(theme, width, query = '') {
  const ctx = await browser.newContext({ viewport: { width, height: 900 }, deviceScaleFactor: 2, colorScheme: theme === 'dark' ? 'dark' : 'light' })
  const p = await ctx.newPage()
  await p.route('**/*', (route) => { const u = route.request().url(); if (u.startsWith(BASE)) return route.continue(); summary.blocked.push(u); return route.abort() })
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) summary.console_errors.push(`${theme}/${width}: ${m.text()}`) })
  p.on('pageerror', (e) => summary.console_errors.push(`${theme}/${width}: ${e.message}`))
  await p.goto(`${BASE}/?theme=${theme}${query}`)
  await p.waitForFunction(() => window.__rcReady)
  await p.getByRole('tab', { name: /Ideas/ }).click()
  await p.waitForSelector('.rc-ideas, .rc-grid .rc-idea')
  return { p, ctx }
}
const shot = async (p, name, el) => {
  const file = path.join(OUT, `${name}.png`)
  if (el) await el.screenshot({ path: file }); else await p.screenshot({ path: file, fullPage: true })
  summary.shots.push(`${name}.png`)
}
const noOverflow = async (p) => p.evaluate(() => document.scrollingElement.scrollWidth <= window.innerWidth + 1)
// Measured, not eyeballed: text contrast (alpha-composited over ancestors), cards that clip their content, small
// touch targets on narrow panes, overlapping buttons, and the amber hue actually in use on the Ideas surfaces.
const audit = (p, narrow) => p.evaluate((narrow) => {
  const parse = (s) => {
    let m = /^rgba?\(([^)]+)\)$/.exec(s)
    if (m) { const v = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [v[0], v[1], v[2], v[3] ?? 1] }
    m = /^color\(srgb ([^)]+)\)$/.exec(s)
    if (m) { const v = m[1].split(/[ /]+/).filter(Boolean).map(Number); return [v[0] * 255, v[1] * 255, v[2] * 255, v[3] ?? 1] }
    return null
  }
  const over = (top, bot) => { const a = top[3] + bot[3] * (1 - top[3]); return a ? [0, 1, 2].map((i) => (top[i] * top[3] + bot[i] * bot[3] * (1 - top[3])) / a).concat(a) : [0, 0, 0, 0] }
  const bgOf = (el) => {
    const chain = []
    for (let n = el; n; n = n.parentElement) chain.push(parse(getComputedStyle(n).backgroundColor) || [0, 0, 0, 0])
    let c = parse(getComputedStyle(document.documentElement).backgroundColor) || [255, 255, 255, 1]
    if (c[3] < 1) c = over(c, [255, 255, 255, 1])
    for (const x of chain.reverse()) c = over(x, c)
    return c
  }
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]) }
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05) }
  const out = { low_contrast: [], clipped: [], small_targets: [], overlaps: [], hue: {} }
  const textEls = [...document.querySelectorAll('.rc-ideas h2, .rc-ideas h3, .rc-ideas p, .rc-ideas li, .rc-ideas button, .rc-ideas label, .rc-ideas .rc-state')]
  for (const el of textEls) {
    if (!el.offsetParent || !el.textContent.trim()) continue
    const cs = getComputedStyle(el)
    const fg = parse(cs.color); if (!fg) continue
    const bg = bgOf(el)
    const r = ratio(over(fg, bg), bg)
    const min = el.disabled ? 0 : 4.5
    if (r < min) out.low_contrast.push(`${el.tagName.toLowerCase()}.${el.className || ''} "${el.textContent.trim().slice(0, 30)}" ${r.toFixed(2)}`)
  }
  for (const c of document.querySelectorAll('.rc-ideas .rc-card')) if (c.scrollWidth > c.clientWidth + 1) out.clipped.push(c.getAttribute('aria-label'))
  const btns = [...document.querySelectorAll('.rc-ideas button')].filter((b) => b.offsetParent)
  if (narrow) for (const b of btns) { const r = b.getBoundingClientRect(); if (r.height < 32) out.small_targets.push(`"${b.textContent.trim()}" ${Math.round(r.height)}px`) }
  for (let i = 0; i < btns.length; i++) for (let j = i + 1; j < btns.length; j++) {
    const a = btns[i].getBoundingClientRect(), b = btns[j].getBoundingClientRect()
    if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) out.overlaps.push(`${btns[i].textContent.trim()} / ${btns[j].textContent.trim()}`)
  }
  const hero = document.querySelector('.rc-ideas-hero')
  if (hero) {
    out.hue.rc_hue = getComputedStyle(hero).getPropertyValue('--rc-hue').trim()
    out.hue.ui_orange = getComputedStyle(document.documentElement).getPropertyValue('--ui-orange').trim()
    out.hue.hero_bg = bgOf(hero).slice(0, 3).map(Math.round)
    out.hue.hero_bar = getComputedStyle(hero.querySelector('h2'), '::before').backgroundColor
  }
  return out
}, narrow)
const auditCheck = async (p, tag, narrow) => {
  const a = await audit(p, narrow)
  summary.audits = summary.audits || {}
  summary.audits[tag] = a
  check(`${tag} text contrast >= 4.5`, a.low_contrast.length === 0, a.low_contrast.slice(0, 6))
  check(`${tag} no clipped cards`, a.clipped.length === 0, a.clipped)
  check(`${tag} no overlapping buttons`, a.overlaps.length === 0, a.overlaps.slice(0, 6))
  if (narrow) check(`${tag} touch targets >= 32px`, a.small_targets.length === 0, a.small_targets.slice(0, 6))
}

for (const theme of ['light', 'dark']) {
  for (const width of [390, 880, 1280]) {
    const { p, ctx } = await page(theme, width)
    const tag = `${theme}-${width}`
    check(`${tag} heading`, (await p.locator('.rc-ideas-hero h2').textContent()) === 'What would you like Ruby to help with?')
    check(`${tag} no horizontal overflow`, await noOverflow(p))
    check(`${tag} browse sends no writes`, (await p.evaluate(() => window.__rcLog.filter((c) => c.method === 'POST').length)) === 0)
    await auditCheck(p, `${tag} browse`, width < 610)
    await shot(p, `ideas-${tag}-browse`)
    if (width === 880) { await ctx.close(); continue }
    // custom: describe -> preview -> explicit approval -> result
    const custom = p.locator('[data-idea=custom]')
    await custom.getByRole('button', { name: /Describe it/ }).click()
    await custom.locator('input[name=routine_title]').fill('Evening wind-down')
    await custom.locator('textarea[name=routine_description]').fill('Ask me what went well today and one thing to let go of before bed.')
    await custom.locator('select[name=routine_days]').selectOption('weekly')
    await custom.locator('select[name=routine_weekday]').selectOption('wed')
    await custom.locator('input[name=routine_time]').fill('21:15')
    check(`${tag} form no overflow`, await noOverflow(p))
    await auditCheck(p, `${tag} form`, width < 610)
    await shot(p, `ideas-${tag}-custom-form`, custom)
    await custom.getByRole('button', { name: 'Preview', exact: true }).click()
    const review = custom.locator('.rc-review')
    await review.waitFor()
    const approve = review.getByRole('button', { name: /^Approve and turn on/ })
    check(`${tag} approve names schedule`, (await approve.textContent()) === 'Approve and turn on \u00b7 Every Wednesday at 21:15')
    check(`${tag} no commit before approval`, (await p.evaluate(() => window.__rcLog.filter((c) => c.path === '/ideas/commit').length)) === 0)
    await auditCheck(p, `${tag} preview`, width < 610)
    await shot(p, `ideas-${tag}-custom-preview`, custom)
    await approve.click()
    await p.locator('.rc-msg[data-tone=ok]').waitFor()
    await p.locator('[data-routine]', { hasText: 'Evening wind-down' }).waitFor()
    check(`${tag} commit sent once with intent+digest`, await p.evaluate(() => { const c = window.__rcLog.filter((x) => x.path === '/ideas/commit'); return c.length === 1 && !!c[0].body.intent && !!c[0].body.digest }))
    await p.evaluate(() => window.scrollTo(0, 0))
    await shot(p, `ideas-${tag}-after-approve`)
    // pause a routine: preview panel in the routine card
    const morning = p.locator('[data-routine=rt-morning-1]')
    await morning.getByRole('button', { name: 'Pause', exact: true }).click()
    await morning.locator('.rc-review').waitFor()
    await shot(p, `ideas-${tag}-pause-preview`, morning)
    await morning.getByRole('button', { name: 'Approve pause' }).click()
    await morning.locator('.rc-state', { hasText: 'Paused' }).waitFor()
    await auditCheck(p, `${tag} paused`, width < 610)
    await shot(p, `ideas-${tag}-paused`, morning)
    await ctx.close()
  }
}
// failure and fallback states (light, narrow + wide)
for (const width of [390, 1280]) {
  let { p, ctx } = await page('light', width, '&fail=commit')
  const m = p.locator('[data-routine=rt-morning-1]')
  await m.getByRole('button', { name: 'Remove', exact: true }).click()
  await m.getByRole('button', { name: 'Approve removal' }).click()
  await p.locator('.rc-msg[data-tone=bad]').waitFor()
  check(`commit refusal ${width} shows code`, /\(stale_revision\)$/.test(await p.locator('.rc-msg[data-tone=bad]').textContent()))
  check(`commit refusal ${width} routine kept`, (await p.locator('[data-routine=rt-morning-1]').count()) === 1)
  await shot(p, `ideas-light-${width}-commit-refused`, p.locator('.rc-ideas'))
  await ctx.close();
  ({ p, ctx } = await page('light', width, '&scenario=legacy'))
  check(`legacy ${width} read-only fallback`, (await p.locator('[data-engine=v1]').count()) === 0 && /Nothing on this page installs/.test(await p.textContent('body')))
  await shot(p, `ideas-light-${width}-older-backend`)
  await ctx.close();
  ({ p, ctx } = await page('dark', width, '&scenario=empty'))
  await shot(p, `ideas-dark-${width}-first-run`)
  await ctx.close()
}
check('no external requests', summary.blocked.length === 0, summary.blocked.slice(0, 5))
check('no console errors', summary.console_errors.length === 0, summary.console_errors.slice(0, 5))
summary.chrome = browser.version()
await browser.close()
srv.close()
writeFileSync(path.join(OUT, 'summary.json'), JSON.stringify(summary, null, 2))
const failed = summary.checks.filter((c) => !c.ok)
console.log(`shots ${summary.shots.length} checks ${summary.checks.length} failed ${failed.length} -> ${OUT}`)
process.exit(failed.length ? 1 : 0)
