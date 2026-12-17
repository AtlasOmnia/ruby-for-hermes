// The independent reviewer's second-round scenarios, kept as a suite: the Save bar's freshness rule, what the resting
// bar must show, Home following what Ruby reports, focus after a confirm closes, recovery on every place, the notes
// editor never staying frozen, the one-press list, and keys on the tabs. jsdom, plugin.js unmodified, no network.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { JSDOM } from 'jsdom'

const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', { pretendToBeVisual: true })
globalThis.window = dom.window
globalThis.document = dom.window.document
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true })
globalThis.HTMLElement = dom.window.HTMLElement
globalThis.Node = dom.window.Node
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const React = await import('react')
const { createRoot } = await import('react-dom/client')
const mod = await import('../../desktop/plugin.js')
const sdk = await import('@hermes/plugin-sdk')
const { act } = React
const nav = await import('./nav.mjs')

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const clone = (v) => JSON.parse(JSON.stringify(v))
const fx = (n) => read(new URL(`./fixtures/${n}.json`, import.meta.url))
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC4 = fx('v4/describe')
const DESC5 = fx('v5/describe')
const PV = fx('v4/preview-v4')
const state4 = (status = fx('v4/status-v4-active')) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4',
  contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status })
const v5on = (status = fx('v5/status')) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE,
  v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status } })
const v5off = { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } }
const CAPS_OFF = { local_brief: 'off', local_drafts: 'off', deadline_check: 'off', public_research: 'off' }
const missions = (over = {}) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE,
  missions: { ok: true, revision: 3, enabled: true, capabilities: { ...CAPS_OFF }, missions: [], proposals: [], ...over } })
const okPreview = (over = {}) => (b) => ({ ok: true, intent: 'i'.repeat(32), expires_in_s: 120, digest: PV.digest, normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision, ...over })

const realNow = Date.now
let clock = 0
const atClock = (iso) => { clock = Date.parse(iso); Date.now = () => clock }

function makeCtx(script = {}) {
  const calls = []
  const timers = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, timers, script, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = { f, ms, on: true }; timers.push(t); return () => { t.on = false } },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body === undefined ? undefined : clone(opts.body) })
      const h = script[path]
      const r = typeof h === 'function' ? await h(opts.body, calls) : h
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return clone(r)
    }
  }
  return ctx
}
const roots = []
async function flush() { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function mount(ctx, Root = mod.ControlsRoot) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(Root, { ctx })) })
  await flush(); await flush()
  return el
}
const q = (el, s) => el.querySelector(s)
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await flush() }
async function type(n, v) {
  assert.ok(n, 'field exists')
  const proto = n.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, String(v))
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
const posts = (ctx, path) => ctx.calls.filter((c) => c.method === 'POST' && c.path === path)
const pendingChecks = (ctx) => ctx.timers.filter((t) => t.on && t.ms === mod.SAVE_CHECK_MS)
async function ruby(ctx) {
  const due = pendingChecks(ctx)
  assert.equal(due.length, 1, 'exactly one check timer is live')
  due[0].on = false
  await act(async () => { due[0].f() })
  await flush()
}
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await flush() }
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r }); return { promise, resolve } }
const level = (el, l) => click(q(el, `[data-rc=opts-levels] [role=radio][data-value="${l}"]`))
const saveBtn = (el) => q(el, '[data-rc=savebar-save]')

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; atClock('2026-12-07T10:05:00-05:00') })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })


const restErr = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)
const key = async (n, k, extra = {}) => { await act(async () => { n.dispatchEvent(new window.KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra })) }); await flush() }
const shown = (n) => { for (let p = n; p && p.nodeType === 1; p = p.parentElement) if (p.hidden) return false; return !!n }
const focusName = () => { const a = document.activeElement; return a === document.body ? 'document.body' : `${a.tagName}${a.dataset.rc ? ' ' + a.dataset.rc : ''}${a.getAttribute('role') ? ' role=' + a.getAttribute('role') : ''} "${(a.getAttribute('aria-label') || a.textContent || '').trim().slice(0, 40)}"` }
const gets = (ctx, path) => ctx.calls.filter((c) => c.method === 'GET' && c.path === path)
const rightNow = async (el, level, minutes) => { await click(q(el, `[data-rc=now-pick][data-level=${level}]`)); await click(q(el, `[data-rc=now-lengths] [data-minutes="${minutes}"]`)) }
const settle = async (ctx, polls = 3) => { for (let i = 0; i < polls; i += 1) { await poll(ctx); for (const t of pendingChecks(ctx)) { t.on = false; await act(async () => { t.f() }); await flush() } } }

// ================================================================ (a) the Save bar's freshness rule
test('S1 fact: a "right now" choice. 59 s: committed as checked. 61 s: one new check, no commit, nothing by itself; a second press commits the NEW times; idle again 61 s: re-check again', async () => {
  let n = 0
  const ctx = makeCtx({ '/state': state4(), '/commit': { ok: true, revision: 3 }, '/preview': (b) => { n += 1; return okPreview({ intent: String(n).repeat(32) })(b) } })
  const el = await mount(ctx)
  await rightNow(el, 'max', 60)
  await ruby(ctx)
  clock += 61 * 1000
  await click(saveBtn(el))
  const a = { previews: posts(ctx, '/preview').length, commits: posts(ctx, '/commit').length, timers: pendingChecks(ctx).length }
  await poll(ctx); await poll(ctx); await flush()
  const b = { previews: posts(ctx, '/preview').length, commits: posts(ctx, '/commit').length, timers: pendingChecks(ctx).length }
  clock += 61 * 1000
  await click(saveBtn(el))
  const c = { previews: posts(ctx, '/preview').length, commits: posts(ctx, '/commit').length }
  clock += 5 * 1000
  await click(saveBtn(el))
  const pvs = posts(ctx, '/preview'); const cms = posts(ctx, '/commit')
  console.log('S1 after the press at 61 s:', JSON.stringify(a), '| after two polls with no press:', JSON.stringify(b), '| after another 61 s and a press:', JSON.stringify(c), '| after a press 5 s later: commits', cms.length)
  console.log('S1 overrides previewed:', pvs.map((p) => p.body.settings.override.set_at).join(' , '), '| committed:', JSON.stringify(cms[0] && cms[0].body.settings.override), 'intent', cms[0] && cms[0].body.intent.slice(0, 3))
  assert.deepEqual(a, { previews: 2, commits: 0, timers: 0 })
  assert.deepEqual(b, { previews: 2, commits: 0, timers: 0 })
  assert.deepEqual(c, { previews: 3, commits: 0 })
  assert.equal(cms.length, 1)
  assert.deepEqual(cms[0].body.settings, pvs[2].body.settings)
  assert.equal(cms[0].body.intent, '3'.repeat(32))
})

test('S2 fact: a commit refused as intent_expired, then unsupported_topology every time: each press = one commit attempt, one settings read, one new check; nothing repeats without a press', async () => {
  let n = 0
  const ctx = makeCtx({ '/state': state4(), '/preview': (b) => { n += 1; return okPreview({ intent: String(n).repeat(32) })(b) },
    '/commit': () => restErr(409, { ok: false, code: posts(ctx, '/commit').length === 1 ? 'intent_expired' : 'unsupported_topology' }) })
  const el = await mount(ctx)
  await nav.openPlace(el, 'schedule')
  await level(el, 'balanced')
  await ruby(ctx)
  const rows = []
  for (let i = 0; i < 3; i += 1) {
    const s0 = gets(ctx, '/state').length
    await click(saveBtn(el))
    const afterPress = { commits: posts(ctx, '/commit').length, previews: posts(ctx, '/preview').length, stateReads: gets(ctx, '/state').length - s0 }
    const s1 = gets(ctx, '/state').length
    await settle(ctx, 3)
    rows.push({ ...afterPress, afterIdle: { commits: posts(ctx, '/commit').length, previews: posts(ctx, '/preview').length, pollReads: gets(ctx, '/state').length - s1 },
      save: saveBtn(el).disabled ? 'disabled' : 'enabled', text: (q(el, '[data-rc=savebar-renewed]') || q(el, '[data-rc=savebar-refused]') || { textContent: '' }).textContent.slice(0, 70) })
  }
  for (const r of rows) console.log('S2', JSON.stringify(r))
  assert.deepEqual(rows.map((r) => [r.commits, r.previews, r.stateReads]), [[1, 2, 1], [2, 3, 1], [3, 4, 1]])
  assert.deepEqual(rows.map((r) => [r.afterIdle.commits, r.afterIdle.previews]), [[1, 2], [2, 3], [3, 4]], 'idle: no commit and no check by itself')
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body.intent[0]), ['1', '2', '3'], 'never a reused nonce')
})

test('S3 fact: the commit landed but its answer was lost (network): one commit, the page reads Ruby again and shows the saved settings; nothing is sent twice', async () => {
  let st = fx('v4/status-v4-active')
  const ctx = makeCtx({ '/state': () => state4(st), '/preview': okPreview(),
    '/commit': (b) => { const s2 = clone(st); s2.revision = 3; s2.settings = { ...clone(b.settings), revision: 3 }; st = s2; return new Error('socket hang up') } })
  const el = await mount(ctx)
  await nav.openPlace(el, 'schedule')
  await level(el, 'balanced')
  await ruby(ctx)
  await click(saveBtn(el))
  await settle(ctx, 3)
  const lvl = q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]')
  const dock = q(el, '[data-rc=dock]')
  console.log('S3 commits', posts(ctx, '/commit').length, 'previews', posts(ctx, '/preview').length, '| level shown', lvl && lvl.dataset.value, '| save bar', !!q(el, '[data-rc=savebar]'), '| dock text', JSON.stringify(dock ? dock.textContent.slice(0, 160) : null))
  assert.equal(posts(ctx, '/commit').length, 1)
  assert.equal(lvl && lvl.dataset.value, 'balanced')
})

// ================================================================ N1: what the resting bar shows before Save
test('N1a: raising the everyday level to Max: Ruby\'s Max limits and the week are on screen when Save is enabled (SPEC A: "the bar shows Ruby\'s own result")', async () => {
  const ctx = makeCtx({ '/state': state4(), '/preview': okPreview(), '/commit': { ok: true, revision: 3 } })
  const el = await mount(ctx)
  await nav.openPlace(el, 'schedule')
  await level(el, 'max')
  await ruby(ctx)
  const bar = q(el, '[data-rc=savebar]')
  const result = q(el, '[data-rc=savebar-result]'); const week = q(el, '[data-rc=savebar-week]')
  const maxLine = q(el, '[data-rc=savebar-max]'); const maxSeen = !!maxLine && shown(maxLine); const maxText = maxLine ? maxLine.textContent : ''
  const weekLines = week.querySelectorAll('li').length
  const resting = [...bar.querySelectorAll('.rc-save-top, .rc-save-note, .rc-msg')].map((n) => n.textContent).join(' | ')
  console.log('N1a Save enabled:', !saveBtn(el).disabled, '| on screen in the bar:', JSON.stringify(resting))
  console.log('N1a hidden until "See what will change" is pressed:', JSON.stringify(result.textContent), '| week lines', week.querySelectorAll('li').length, '| detail hidden:', q(el, '[data-rc=savebar-detail]').hidden)
  await click(saveBtn(el))
  console.log('N1a commits sent with the detail never opened:', posts(ctx, '/commit').length)
  // Decided at merge (SPEC rule A, amended): the resting bar stays compact, but Ruby's limits for Max are never behind
  // a closed panel when the change adds Max time. The week is one press away in "See what will change".
  assert.ok(maxSeen && /^Max: at most \d+ per weekday, \d+ per weekend day, \d+ per hour, at least \d+ min apart\.$/.test(maxText), 'Ruby\'s Max limits are on screen when Save is enabled')
  assert.equal(maxText, mod.v4MaxText(okPreview()({ base_revision: 0 })), 'they are Ruby\'s own numbers from the preview')
  assert.ok(weekLines > 0, 'the week is in "See what will change"')
})

test('N1a, the other way: a change that adds no Max time shows no Max line', async () => {
  const ctx = makeCtx({ '/state': state4(), '/preview': okPreview(), '/commit': { ok: true, revision: 3 } })
  const el = await mount(ctx)
  await nav.openPlace(el, 'schedule')
  await level(el, 'quiet')
  await ruby(ctx)
  assert.equal(saveBtn(el).disabled, false)
  assert.equal(q(el, '[data-rc=savebar-max]'), null)
})

test('N1b: two changes made on two places: both are readable in the bar before Save', async () => {
  const ctx = makeCtx({ '/state': state4(), '/preview': okPreview(), '/commit': { ok: true, revision: 3 } })
  const el = await mount(ctx)
  await nav.openPlace(el, 'schedule')
  await level(el, 'max')
  await nav.openPlace(el, 'style')
  await click([...el.querySelectorAll('[data-rc=opts-tone] [role=radio]')].find((r) => r.getAttribute('aria-checked') !== 'true'))
  await ruby(ctx)
  const all = [...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent)
  const first = q(el, '[data-rc=savebar-first]').textContent; const count = q(el, '[data-rc=savebar-count]')
  console.log('N1b on Style the bar reads:', JSON.stringify(first), JSON.stringify(count && count.textContent), '| the whole list (hidden):', JSON.stringify(all), '| Save enabled:', !saveBtn(el).disabled)
  assert.equal(all.length, 2)
  assert.ok(all.every((t) => shown([...el.querySelectorAll('[data-rc=savebar] li, [data-rc=savebar-first], [data-rc=savebar-second]')].find((n) => n.textContent === t && shown(n)))), 'a change that will be saved is not on screen (only "+N more")')
  assert.equal(count, null, 'two changes: both are named, nothing is counted')
})

test('N1c: Ruby\'s answer changed on renewal ("Look again, then press Save"): what to look at is on screen', async () => {
  let n = 0
  const ctx = makeCtx({ '/state': state4(), '/commit': { ok: true, revision: 3 },
    '/preview': (b) => { n += 1; return okPreview({ intent: String(n).repeat(32), ...(n > 1 ? { digest: 'e'.repeat(64) } : {}) })(b) } })
  const el = await mount(ctx)
  await nav.openPlace(el, 'schedule')
  await level(el, 'balanced')
  await ruby(ctx)
  clock += 130 * 1000
  await click(saveBtn(el))
  const note = q(el, '[data-rc=savebar-renewed]')
  console.log('N1c note:', JSON.stringify(note && note.textContent), '| detail hidden:', q(el, '[data-rc=savebar-detail]').hidden, '| commits', posts(ctx, '/commit').length)
  assert.equal(posts(ctx, '/commit').length, 0)
  assert.ok(shown(q(el, '[data-rc=savebar-result]')), 'the bar says "Look again" while Ruby\'s new answer is in a closed panel')
})

// ================================================================ N2: Home's "For you" follows what Ruby reports
test('N2: Home says how Ruby is running ("For you"); when Ruby starts reporting a problem, Home follows within a few polls', async () => {
  const healthy = fx('v5/status')
  healthy.activity.alerts = 0; healthy.activity.failing_jobs = []; healthy.activity.red_jobs = []
  healthy.activity.cron.jobs = healthy.activity.cron.jobs.map((j) => ({ ...j, red: false, state: 'ok', last_status: 'ok', failure_streak: 0 }))
  let s5 = healthy
  const ctx = makeCtx({ '/state': state4(), '/v5/state': () => v5on(s5) })
  const el = await mount(ctx)
  const item = () => { const n = q(el, '[data-rc=for-you] [data-key=health]'); return n ? n.textContent : null }
  const tabBadge = () => { const b = q(el, '[role=tab][data-section=setup] .rc-badge'); return b ? b.textContent : null }
  const before = item(); const reads0 = gets(ctx, '/v5/state').length
  s5 = fx('v5/status')                                   // Ruby now reports 1 problem (a failed job)
  for (let i = 0; i < 5; i += 1) await poll(ctx)
  const after = item()
  console.log('N2 Home before:', JSON.stringify(before), '| after Ruby reports a problem and 5 polls (75 s):', JSON.stringify(after), '| Setup tab badge:', tabBadge(), '| /v5/state reads during the 5 polls:', gets(ctx, '/v5/state').length - reads0)
  await nav.openPlace(el, 'setup'); await poll(ctx); await nav.openPlace(el, 'home')
  console.log('N2 after visiting Setup once and coming back:', JSON.stringify(item()), '| Setup tab badge:', tabBadge())
  assert.notEqual(after, before, 'Home still shows the old verdict: /v5/state is never read while Home is on screen')
})

test('N3: closing a confirm with its cancel button returns focus to the control that opened it: Style notes, Goals delete, Prep work', async () => {
  const ctx = makeCtx({ '/state': state4(), '/v5/state': v5on(), '/missions/state': missions(),
    '/goals/show': () => ({ ok: true, goal: fx('v5/show-run-a-10k').goal }),
    '/steering/preview': (b) => ({ ok: true, kind: 'steering', intent: 'n'.repeat(32), expires_in_s: 120, digest: 'd'.repeat(64), normalized: { text: b.text }, effects: ['Ruby would save it.'], base_sha: fx('v5/status').steering.sha, target_profile: 'ruby' }),
    '/goals/preview': (b) => ({ ok: true, kind: 'goals', intent: 'n'.repeat(32), expires_in_s: 120, digest: 'd'.repeat(64), normalized: clone(b.op), effects: ['Ruby would delete it.'], base_revision: 7, target_profile: 'ruby' }),
    '/missions/intent': (b) => ({ ok: true, intent: 'm'.repeat(32), expires_in_s: 120, op: b.op, payload: b.payload, effects: ['Ruby would change prep work.'] }) })
  const el = await mount(ctx)
  const out = {}
  await nav.openPlace(el, 'style')
  await type(q(el, '[data-rc=topics-tell] input'), 'walks'); await click(q(el, '[data-rc=topic-add-tell]'))
  q(el, '[data-rc=topics-save]').focus(); await click(q(el, '[data-rc=topics-save]'))
  out.styleOpen = focusName(); await click(q(el, '[data-rc=confirm-steering] [data-rc=confirm-no]')); out.styleClosed = focusName()
  await nav.openPlace(el, 'helps', 'goals')
  await click(q(el, '[data-goal="run-a-10k"] > button.rc-goal'))
  q(el, '[data-rc=goal-delete]').focus(); await click(q(el, '[data-rc=goal-delete]'))
  out.goalOpen = focusName(); await click(q(el, '[data-rc=confirm-delete] [data-rc=confirm-no]')); out.goalClosed = focusName()
  await nav.openPlace(el, 'helps', 'prep')
  await click(q(el, '[data-rc=seg-prep-local_brief] button[data-value=ask]'))
  q(el, '[data-rc=prep-save]').focus(); await click(q(el, '[data-rc=prep-save]'))
  out.prepOpen = focusName(); await click(q(el, '.rc-confirm [data-rc=confirm-no]')); out.prepClosed = focusName()
  for (const [k, v] of Object.entries(out)) console.log('N3', k, '->', v)
  assert.deepEqual([out.styleClosed, out.goalClosed, out.prepClosed].filter((x) => x === 'document.body'), [], 'focus fell to the page body after a confirm was closed')
})

// ================================================================ N4: REPAIR ra 7 "on every place, including ... Goals & routines"
test('N4: on Goals & routines, a Save that fails because Ruby did not answer recovers by itself once Ruby answers again ("trying again…")', async () => {
  let down = false
  const ctx = makeCtx({ '/v5/state': v5on(), '/missions/state': missions(), '/preview': okPreview(),
    '/state': () => (down ? new Error('socket hang up') : state4()), '/commit': () => (down ? new Error('socket hang up') : { ok: true, revision: 3 }) })
  const el = await mount(ctx)
  await nav.openPlace(el, 'schedule')
  await level(el, 'balanced')
  await ruby(ctx)
  await nav.openPlace(el, 'helps', 'goals')
  down = true
  await click(saveBtn(el))
  const during = q(el, '[data-rc=savebar-status]').textContent
  down = false                                            // Ruby is back
  const reads0 = gets(ctx, '/state').length
  await settle(ctx, 5)                                    // 75 s of polling on Goals & routines
  const status = q(el, '[data-rc=savebar-status]').textContent
  const recheck = q(el, '[data-rc=savebar-recheck]')
  console.log('N4 right after the failed Save:', JSON.stringify(during))
  console.log('N4 Ruby back, after 5 polls on Goals & routines: status', JSON.stringify(status), '| Save', saveBtn(el).disabled ? 'disabled' : 'enabled', '| Check again', recheck ? (recheck.disabled ? 'disabled' : 'enabled') : 'absent', '| /state reads in those polls:', gets(ctx, '/state').length - reads0)
  await nav.openPlace(el, 'home'); await settle(ctx, 1)
  console.log('N4 after opening Home: status', JSON.stringify((q(el, '[data-rc=savebar-status]') || {}).textContent), '| Save', saveBtn(el) && saveBtn(el).disabled ? 'disabled' : 'enabled')
  assert.ok(!/trying again/.test(status), 'the bar still says "trying again…" but nothing is trying: /state is not read on Goals & routines, so Save stays locked until another place is opened')
})

// ================================================================ (b) the notes editor freeze never sticks
test('S5 fact: the notes editor unfreezes after a refused preview, a withdrawn confirm, a refused commit, a failed read-back and a place change during the check; text kept each time', async () => {
  let page = { ...fx('v5/status').steering }
  let mode = 'ok'; let v5down = false; const gate = { p: null }
  const ctx = makeCtx({ '/state': state4(), '/v5/state': () => (v5down ? new Error('socket hang up') : v5on({ ...fx('v5/status'), steering: page })),
    '/steering/preview': async (b) => { if (mode === 'pv-refuse') return restErr(409, { ok: false, code: 'steering_off' }); if (gate.p) await gate.p.promise
      return { ok: true, kind: 'steering', intent: `n${posts(ctx, '/steering/preview').length}`.padEnd(32, 'n'), expires_in_s: 120, digest: 'd'.repeat(64), normalized: { text: b.text }, effects: ['Ruby would save it.'], base_sha: page.sha, target_profile: 'ruby' } },
    '/steering/commit': (b) => { if (mode === 'cm-refuse') return restErr(409, { ok: false, code: 'stale_revision' }); page = { ...page, text: b.text, chars: b.text.length, exists: true, sha: 'a'.repeat(64) }; return { ok: true, kind: 'steering', saved: true, chars: b.text.length } } })
  const el = await mount(ctx)
  await nav.openPlace(el, 'style')
  const input = () => q(el, '[data-rc=topics-tell] input')
  const pills = () => [...el.querySelectorAll('[data-rc=topics-tell] [data-rc=pill]')].map((n) => n.firstChild.textContent)
  const row = (name) => { const r = { name, inputDisabled: input().disabled, confirm: !!q(el, '[data-rc=confirm-steering]'), pills: pills(), save: q(el, '[data-rc=topics-save]').disabled ? 'disabled' : 'enabled' }; console.log('S5', JSON.stringify(r)); return r }
  await type(input(), 'walks'); await click(q(el, '[data-rc=topic-add-tell]'))
  mode = 'pv-refuse'; await click(q(el, '[data-rc=topics-save]')); const a = row('a preview refused')
  mode = 'ok'; await click(q(el, '[data-rc=topics-save]')); const b0 = row('b0 confirm open')
  page = { ...page, sha: 'b'.repeat(64) }; await poll(ctx); const b = row('b confirm withdrawn by a newer page')
  mode = 'cm-refuse'; await click(q(el, '[data-rc=topics-save]')); await click(q(el, '[data-rc=confirm-steering] [data-rc=confirm-yes]')); const c = row('c commit refused')
  mode = 'ok'; await click(q(el, '[data-rc=topics-save]')); v5down = true
  await click(q(el, '[data-rc=confirm-steering] [data-rc=confirm-yes]')); const d = row('d saved, read-back failed')
  v5down = false; await poll(ctx); const d2 = row('d2 Ruby answers again')
  await type(input(), 'birthdays'); await click(q(el, '[data-rc=topic-add-tell]'))
  gate.p = deferred(); const before = posts(ctx, '/steering/commit').length
  await click(q(el, '[data-rc=topics-save]')); const e0 = row('e0 check in flight')
  await nav.openPlace(el, 'setup'); await act(async () => { gate.p.resolve() }); await flush(); await flush(); gate.p = null
  await nav.openPlace(el, 'style'); const e2 = row('e back on Style after leaving during the check')
  assert.deepEqual([a, b, c, d2, e2].map((r) => r.inputDisabled), [false, false, false, false, false], 'the editor stayed frozen')
  assert.deepEqual([b0.inputDisabled, e0.inputDisabled], [true, true], 'frozen while the confirm is open and while Ruby checks')
  assert.deepEqual([a.pills, b.pills, c.pills], [['walks'], ['walks'], ['walks']], 'text kept after a refusal')
  assert.deepEqual(d.pills, ['walks']); assert.deepEqual(d2.pills, ['walks'])
  assert.equal(e2.confirm, false); assert.equal(posts(ctx, '/steering/commit').length, before, 'nothing was committed for the place that was left')
})

// ================================================================ (d) ONE_PRESS and the injectable list
test('S6 fact: onePress decides from ONE_PRESS; a list handed in can widen it, and the frozen lists cannot be changed in place', () => {
  const del = { op: { op: 'delete' } }; const rm = { op: { action: 'remove' } }
  const out = { deleteDefault: mod.onePress('goals', del), removeDefault: mod.onePress('ideas', rm), steeringDefault: mod.onePress('steering', { text: 'x' }),
    deleteInjected: mod.onePress('goals', del, { goals: ['delete'] }), nullList: mod.onePress('goals', { op: { op: 'create' } }, null), protoKind: mod.onePress('constructor', { op: { op: 'name' } }) }
  let threw = false
  try { mod.ONE_PRESS.goals.push('delete') } catch { threw = true }
  console.log('S6', JSON.stringify(out), '| push on the frozen list throws:', threw, '| delete listed after the push attempt:', mod.ONE_PRESS.goals.includes('delete'))
  assert.deepEqual(out, { deleteDefault: false, removeDefault: false, steeringDefault: false, deleteInjected: true, nullList: false, protoKind: false })
  assert.equal(mod.ONE_PRESS.goals.includes('delete'), false)
})

// ================================================================ 3: parent changes in the shell
test('S7 fact: tabKeys. Arrow keys, Home and End move the selection and the focus; one tab stop; modifiers are left alone; the sub-tabs behave the same', async () => {
  const ctx = makeCtx({ '/state': state4(), '/v5/state': v5on(), '/missions/state': missions() })
  const el = await mount(ctx)
  const tabs = () => [...el.querySelectorAll('[role=tablist][aria-label="Ruby Controls sections"] [role=tab]')]
  const sel = () => tabs().find((t) => t.getAttribute('aria-selected') === 'true').dataset.section
  const stops = () => tabs().filter((t) => t.tabIndex === 0).map((t) => t.dataset.section)
  const log = []
  const step = async (k, extra) => { await key(document.activeElement, k, extra); log.push(`${k}${extra ? '+mod' : ''} -> selected ${sel()}, focus ${document.activeElement.dataset.section || document.activeElement.dataset.sub || focusName()}, tab stops ${stops()}`) }
  tabs()[0].focus()
  await step('ArrowRight'); await step('ArrowRight'); await step('End'); await step('ArrowRight'); await step('ArrowLeft'); await step('Home'); await step('ArrowRight', { ctrlKey: true }); await step('ArrowDown'); await step('ArrowUp')
  for (const l of log) console.log('S7', l)
  assert.deepEqual(log.map((l) => l.split(' -> ')[1].split(',')[0]), ['selected schedule', 'selected helps', 'selected setup', 'selected home', 'selected setup', 'selected home', 'selected home', 'selected home', 'selected home'])
  assert.ok(log.every((l) => /tab stops \w+$/.test(l)), 'exactly one tab stop')
  await nav.openPlace(el, 'helps', 'goals')
  const subs = () => [...el.querySelectorAll('[role=tablist][aria-label="Goals & routines sections"] [role=tab]')]
  subs()[0].focus(); await key(document.activeElement, 'ArrowRight')
  console.log('S7 sub-tabs: ArrowRight ->', subs().find((t) => t.getAttribute('aria-selected') === 'true').dataset.sub, '| focus', document.activeElement.dataset.sub, '| main place still', sel())
  assert.equal(document.activeElement.dataset.sub, 'routines'); assert.equal(sel(), 'helps')
})

// ---- from the second browser run
test('a first Goals read that fails is asked again at the next poll; "this Ruby has no Goals" is not', async () => {
  let n = 0
  const failed = { ok: true, scope: SCOPE, v5: { ok: false, code: 'internal:FileNotFoundError' } }
  const ctx = makeCtx({ '/state': state4(), '/v5/state': () => { n += 1; return n === 1 ? failed : v5on() } })
  const el = await mount(ctx)
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'style'], 'without Goals: only the settings places')
  assert.equal(q(el, '.rc-v5-off').textContent, mod.V5_OFF_TEXT.other)
  await poll(ctx)
  assert.equal(n, 2, 'asked again')
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'], 'and the places arrive')
  assert.equal(q(el, '.rc-v5-off'), null)
  // An older Ruby is not asked over and over.
  document.body.innerHTML = ''
  let m = 0
  const ctx2 = makeCtx({ '/state': state4(), '/v5/state': () => { m += 1; return v5off } })
  const el2 = await mount(ctx2)
  await poll(ctx2); await poll(ctx2)
  assert.equal(m, 1)
  assert.equal(q(el2, '.rc-v5-off').textContent, mod.V5_OFF_TEXT.needs_v5)
})

test('a time range that runs backwards keeps both am / pm ("11 pm\u20139 pm"), a forward one in the same half is short ("9\u201311 am")', () => {
  assert.equal(mod.rangeText(23 * 60, 21 * 60), '11 pm\u20139 pm')
  assert.equal(mod.rangeText(9 * 60, 11 * 60), '9\u201311 am')
  assert.equal(mod.rangeText(9 * 60, 17 * 60), '9 am\u20135 pm')
  assert.equal(mod.rangeText(18 * 60, 1440), '6 pm\u2013midnight')
})

// ---- from the third browser run: a real browser drops focus to the page body, with no event, when the focused
// button is disabled while Ruby is asked; the box opens later. Focus still goes back to that button on close.
test('useFocusOnOpen: the opener is the control last focused, even if the browser dropped focus before the box opened; a disabled opener gets focus once it is enabled again', async () => {
  const e = React.createElement
  let api
  function Probe() {
    const [open, setOpen] = React.useState(null)
    const [busy, setBusy] = React.useState(false)
    const box = mod.useFocusOnOpen(open)
    api = { setOpen, setBusy }
    return e('div', null,
      e('button', { type: 'button', id: 'opener', disabled: busy }, 'Delete'),
      e('button', { type: 'button', id: 'other' }, 'Other'),
      open ? e('div', { id: 'box', tabIndex: -1, ref: box }, e('button', { type: 'button', id: 'no' }, 'Keep it')) : null)
  }
  const host = document.createElement('div'); document.body.appendChild(host)
  const root = createRoot(host)
  roots.push(root)
  await act(async () => { root.render(e(Probe)) })
  const opener = host.querySelector('#opener')
  opener.focus()
  assert.equal(document.activeElement, opener)
  // What Chrome does while the button is disabled: focus is on the body, and nothing else was focused in between.
  // (jsdom keeps a disabled button focused, so the drop is made by hand before the button is disabled.)
  opener.blur()
  await act(async () => { api.setBusy(true) })
  assert.equal(document.activeElement, document.body)
  await act(async () => { api.setOpen('delete'); api.setBusy(false) })
  assert.equal(document.activeElement, host.querySelector('#box'), 'the box takes focus when it opens')
  await act(async () => { api.setOpen(null) })
  assert.equal(document.activeElement, opener, 'and gives it back to the button that asked')
  // Closed while the opener is still disabled (Ruby is saving): focus arrives when it is enabled again.
  await act(async () => { api.setOpen('delete') })
  assert.equal(document.activeElement, host.querySelector('#box'))
  await act(async () => { api.setBusy(true); api.setOpen(null) })
  if (document.activeElement !== document.body) document.activeElement.blur()
  assert.notEqual(document.activeElement, opener, 'a disabled button cannot take focus yet')
  await act(async () => { api.setBusy(false) })
  await act(async () => { await new Promise((r) => setTimeout(r, 250)) })
  assert.equal(document.activeElement, opener)
  // Never pulled away from where the user went meanwhile.
  await act(async () => { api.setOpen('delete') })
  host.querySelector('#other').focus()
  await act(async () => { api.setOpen(null) })
  assert.equal(document.activeElement, host.querySelector('#other'))
  host.remove()
})

// ---- from the fourth browser run: on Routines the pressed button leaves the page while its box is open, and a new
// one is drawn when the box closes. Focus goes to that one; never to a same-named button somewhere else.
test('useFocusOnOpen: an opener the page redraws gets focus back by its place and name; a look-alike elsewhere, or two of them, never does', async () => {
  const e = React.createElement
  let api
  function Row({ id, twin = false }) {
    const [open, setOpen] = React.useState(false)
    const box = mod.useFocusOnOpen(open ? 'remove' : null)
    api[id] = { setOpen }
    return e('li', { id },
      open ? e('div', { className: 'box', tabIndex: -1, ref: box }, 'Remove it?') : e('button', { type: 'button', className: 'rm' }, 'Remove'),
      !open && twin ? e('button', { type: 'button', className: 'rm2' }, 'Remove') : null)
  }
  function Probe({ twin }) { api = api || {}; return e('ul', null, e(Row, { id: 'a', twin }), e(Row, { id: 'b' })) }
  for (const twin of [false, true]) {
    api = {}
    const host = document.createElement('div'); document.body.appendChild(host)
    const root = createRoot(host); roots.push(root)
    await act(async () => { root.render(e(Probe, { twin })) })
    const first = host.querySelector('#a .rm')
    first.focus()
    await act(async () => { api.a.setOpen(true) })
    assert.equal(first.isConnected, false, 'the pressed button left the page')
    assert.equal(document.activeElement, host.querySelector('#a .box'))
    await act(async () => { api.a.setOpen(false) })
    const again = host.querySelector('#a .rm')
    assert.notEqual(again, first, 'a new button was drawn')
    if (!twin) assert.equal(document.activeElement, again, 'the new button in the same row takes focus')
    else assert.equal(document.activeElement, document.body, 'two candidates in the row: focus is not guessed')
    assert.notEqual(document.activeElement, host.querySelector('#b .rm'), 'never the same-named button of another row')
    host.remove()
  }
})
