// Ruby Controls, Beta 7 layout: the Save bar (SPEC "Saving", rule A). jsdom + the host Desktop's own React, plugin.js
// unmodified. It pins WHEN /preview and /commit are sent and WHAT they carry: the debounced check, one preview in
// flight, an older answer dropped, the stale-nonce renewal, refusals, Undo, and every lock (busy, a newer revision,
// an upgrade Ruby refused, a zone the runtime cannot load). The debounce runs on the host timer (ctx.setTimeout); the
// double below captures it, so nothing here waits on a clock. Fixtures are REAL Ruby output (tests/ui/fixtures/v4).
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
const { act } = React
const nav = await import('./nav.mjs')

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const clone = (v) => JSON.parse(JSON.stringify(v))
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const DESC4 = fx4('describe')
const PV = fx4('preview-v4')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state4 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4',
  contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status })
const realNow = Date.now
let clock = 0
const atClock = (iso) => { clock = Date.parse(iso); Date.now = () => clock }
const restError = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)

function makeCtx(script = {}) {
  const calls = []
  const timers = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, timers, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    // The host timer, captured: a test runs it by hand (see ruby()).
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
async function mount(ctx, place = 'schedule') {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await flush(); await flush()
  await nav.openPlace(el, place)
  return { el, root }
}
const q = (el, s) => el.querySelector(s)
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
async function flush() { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await flush() }
async function choose(el, name, value) {
  const s = q(el, `select[name="${name}"]`)
  assert.ok(s, `select ${name} exists`)
  await act(async () => { s.value = value; s.dispatchEvent(new window.Event('change', { bubbles: true })) })
}
const level = (el, l) => click(q(el, `[data-rc=opts-levels] [role=radio][data-value="${l}"]`))
const bar = (el) => q(el, '[data-rc=savebar]')
const saveBtn = (el) => q(el, '[data-rc=savebar-save]')
const undoBtn = (el) => q(el, '[data-rc=savebar-undo]')
const posts = (ctx, path) => ctx.calls.filter((c) => c.method === 'POST' && c.path === path)
const writes = (ctx) => ctx.calls.filter((c) => c.method === 'POST').map((c) => c.path)
const pendingChecks = (ctx) => ctx.timers.filter((t) => t.on && t.ms === mod.SAVE_CHECK_MS)
// The debounce elapses: run the one live check timer (a test fails here if more than one is live).
async function ruby(ctx) {
  const due = pendingChecks(ctx)
  assert.equal(due.length, 1, 'exactly one check timer is live')
  due[0].on = false
  await act(async () => { due[0].f() })
  await flush()
}
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await flush() }
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r }); return { promise, resolve } }
const okPreview = (over = {}) => (b) => ({ ok: true, intent: 'i'.repeat(32), expires_in_s: 120, digest: PV.digest, normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision, ...over })
const ACTIVE = () => fx4('status-v4-active')   // revision 2, everyday Close, Every day 8 am-10 pm Max

test.beforeEach(() => { document.body.innerHTML = ''; atClock('2026-12-07T10:05:00-05:00') })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })

test('nothing is drawn and nothing is asked while the draft equals what is saved', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()) })
  const { el } = await mount(ctx)
  for (const place of ['home', 'schedule', 'style']) {
    await nav.openPlace(el, place)
    none(bar(el), `no Save bar under ${place}`)
    none(q(el, '[data-rc=dock]'), `no dock under ${place}`)
  }
  assert.equal(pendingChecks(ctx).length, 0)
  assert.deepEqual(writes(ctx), [])
})

test('an edit shows the bar at once (Not saved yet + what changed); Ruby is asked only when the 700 ms timer runs', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview() })
  const { el } = await mount(ctx)
  assert.equal(mod.SAVE_CHECK_MS, 700)
  await level(el, 'balanced')
  const b = bar(el)
  assert.ok(b, 'the bar appears as soon as the draft differs')
  assert.equal(b.getAttribute('role'), 'region')
  assert.equal(b.dataset.state, 'idle')
  assert.equal(q(b, '[data-unsaved]').textContent, 'Not saved yet')
  assert.equal(mod.UNSAVED_TEXT, 'Not saved yet')
  assert.deepEqual([...q(b, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), ['Everyday level: Close \u2192 Balanced'])
  assert.equal(saveBtn(el).disabled, true, 'nothing to save until Ruby has checked')
  assert.equal(undoBtn(el).disabled, false)
  assert.deepEqual(writes(ctx), [], 'no request before the timer')
  assert.deepEqual(pendingChecks(ctx).map((t) => t.ms), [700])
})

test('check then Save: the exact request sequence and bodies; Ruby\u2019s own result is shown without digest or revision', async () => {
  const pv = fx4('preview-commute')
  const gate = deferred()
  let seen = 0
  const ctx = makeCtx({ '/state': state4(ACTIVE()),
    '/preview': async (b) => { seen += 1; await gate.promise; return { ok: true, intent: 'n'.repeat(32), expires_in_s: 120, digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: b.base_revision } },
    '/commit': { ok: true, revision: 3, digest: pv.digest } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  assert.equal(seen, 1)
  assert.equal(bar(el).dataset.state, 'checking')
  assert.equal(q(el, '[data-rc=savebar-status]').textContent, 'Checking with Ruby\u2026')
  assert.equal(saveBtn(el).disabled, true, 'Save is disabled while Ruby checks')
  assert.equal(q(el, '[data-rc=opts-levels] [role=radio]').disabled, false, 'editing stays possible during a check')
  await act(async () => { gate.resolve() }); await flush()

  const sent = posts(ctx, '/preview')[0].body
  assert.deepEqual(Object.keys(sent).sort(), ['base_revision', 'settings', 'target_profile'])
  const saved = ACTIVE().settings
  assert.deepEqual(sent, { target_profile: 'ruby', base_revision: 2, settings: { schema: 'ruby-controls/v4', profile: 'ruby',
    intensity: { ...saved.intensity, default: 'balanced' }, override: null, hours: saved.hours, follow_through: saved.follow_through } })

  assert.equal(bar(el).dataset.state, 'ok')
  const result = q(el, '[data-rc=savebar-result]').textContent
  assert.equal(result, 'Ruby checked these changes.')
  assert.deepEqual([...q(el, '[data-rc=savebar-week]').querySelectorAll('li')].map((li) => li.textContent),
    ['Mon\u2013Fri: 8 am\u20135 pm: Max \u00b7 5\u20137 pm: Balanced \u00b7 7\u201310 pm: Max', 'Sat\u2013Sun: 8 am\u201310 pm: Max'])
  assert.doesNotMatch(bar(el).textContent, /digest|revision|\brev\b/i)
  assert.ok(!bar(el).textContent.includes(pv.digest.slice(0, 8)))
  assert.equal(saveBtn(el).disabled, false)
  assert.deepEqual(writes(ctx), ['/preview'], 'nothing is saved before Save is pressed')

  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body), [{ target_profile: 'ruby', intent: 'n'.repeat(32), base_revision: 2, digest: pv.digest, settings: sent.settings }])
  assert.deepEqual(ctx.calls.map((c) => `${c.method} ${c.path}`).filter((x) => !/^GET \/((v5|missions|providers)\/state|spaces\/status)$/.test(x)), ['GET /state', 'POST /preview', 'POST /commit', 'GET /state'])
  none(bar(el))
  assert.equal(q(el, '[data-rc=savebar-msg]').textContent, 'Saved. Ruby follows this from its next check-in.')
  assert.equal(q(el, '[data-rc=savebar-msg]').dataset.tone, 'ok')
})

test('debounce: quick edits keep ONE live timer and one preview, which carries the last draft', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview() })
  const { el } = await mount(ctx)
  await level(el, 'quiet')
  await level(el, 'balanced')
  await level(el, 'active')
  assert.equal(ctx.timers.filter((t) => t.ms === 700).length, 3, 'each edit restarted the timer')
  assert.equal(pendingChecks(ctx).length, 1, 'the earlier ones were cancelled')
  assert.deepEqual(writes(ctx), [])
  await ruby(ctx)
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.settings.intensity.default), ['active'])
})

test('an edit while a check is in flight: one preview at a time, the older answer is dropped, Save commits only the newer check', async () => {
  const first = deferred()
  const answers = [
    async (b) => { await first.promise; return { ok: true, intent: 'a'.repeat(32), expires_in_s: 120, digest: '1'.repeat(64), normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision } },
    (b) => ({ ok: true, intent: 'b'.repeat(32), expires_in_s: 120, digest: '2'.repeat(64), normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision })]
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': (b) => answers.shift()(b), '/commit': { ok: true, revision: 3 } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)                                             // check 1 is in flight
  assert.equal(posts(ctx, '/preview').length, 1)
  await level(el, 'quiet')                                    // a newer edit
  assert.equal(bar(el).dataset.state, 'idle')
  assert.equal(saveBtn(el).disabled, true)
  await ruby(ctx)                                             // its timer runs while check 1 is still out
  assert.equal(posts(ctx, '/preview').length, 1, 'one preview in flight at a time')
  assert.equal(bar(el).dataset.state, 'checking')
  await act(async () => { first.resolve() }); await flush(); await flush()
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.settings.intensity.default), ['balanced', 'quiet'], 'the newest draft is checked next')
  assert.equal(bar(el).dataset.state, 'ok')
  await click(saveBtn(el))
  const c = posts(ctx, '/commit')
  assert.equal(c.length, 1)
  assert.equal(c[0].body.intent, 'b'.repeat(32), 'never the dropped answer\u2019s nonce')
  assert.equal(c[0].body.digest, '2'.repeat(64))
  assert.deepEqual(c[0].body.settings, posts(ctx, '/preview')[1].body.settings)
  assert.equal(c[0].body.settings.intensity.default, 'quiet')
})

test('an older answer that arrives before the newer edit\u2019s timer is not shown and cannot be saved', async () => {
  const first = deferred()
  let n = 0
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
    '/preview': async (b) => { n += 1; if (n === 1) await first.promise; return okPreview({ intent: String(n).repeat(32) })(b) } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  await level(el, 'active')
  await act(async () => { first.resolve() }); await flush()
  assert.equal(bar(el).dataset.state, 'idle', 'the answer for Balanced is dropped')
  none(q(el, '[data-rc=savebar-result]'))
  assert.equal(saveBtn(el).disabled, true)
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 0)
  await ruby(ctx)
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.settings.intensity.default), ['balanced', 'active'])
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => [c.body.intent, c.body.settings.intensity.default]), [['2'.repeat(32), 'active']])
})

test('stale nonce, same digest: Save asks Ruby again with the identical body, then commits the NEW nonce', async () => {
  let n = 0
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
    '/preview': (b) => { n += 1; return okPreview({ intent: String(n).repeat(32), expires_in_s: 120 })(b) } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  clock += 119 * 1000
  assert.equal(saveBtn(el).disabled, false)
  clock += 1000                                               // exactly expires_in_s old: too old to present
  await click(saveBtn(el))
  const pvs = posts(ctx, '/preview')
  assert.equal(pvs.length, 2, 'Save asked Ruby again first')
  assert.deepEqual(pvs[1].body, pvs[0].body, 'with exactly the settings the bar showed')
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body), [{ target_profile: 'ruby', intent: '2'.repeat(32), base_revision: 2, digest: PV.digest, settings: pvs[0].body.settings }])
  assert.deepEqual(writes(ctx), ['/preview', '/preview', '/commit'])
  assert.match(q(el, '[data-rc=savebar-msg]').textContent, /^Saved\./)
})

test('a fresh nonce is committed as it is: no second preview inside expires_in_s', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': okPreview({ expires_in_s: 30 }) })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  clock += 29 * 1000
  await click(saveBtn(el))
  assert.deepEqual(writes(ctx), ['/preview', '/commit'])
})

test('stale nonce, digest changed: nothing is committed; the new result is shown and a second press commits it', async () => {
  const commute = fx4('preview-commute')
  let n = 0
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
    '/preview': (b) => { n += 1; return n === 1 ? okPreview({ intent: '1'.repeat(32) })(b)
      : { ok: true, intent: '2'.repeat(32), expires_in_s: 120, digest: commute.digest, normalized: commute.normalized, effects: commute.effects, base_revision: b.base_revision } } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  const before = q(el, '[data-rc=savebar-week]').textContent
  clock += 121 * 1000
  await click(saveBtn(el))
  assert.deepEqual(writes(ctx), ['/preview', '/preview'], 'a changed digest is never committed on that press')
  assert.ok(bar(el), 'still not saved')
  assert.match(q(el, '[data-rc=savebar-renewed]').textContent, /Ruby\u2019s answer is different from the one you saw\. It is shown below\. Look again, then press Save\./)
  assert.notEqual(q(el, '[data-rc=savebar-week]').textContent, before)
  assert.match(q(el, '[data-rc=savebar-week]').textContent, /Mon\u2013Fri: 8 am\u20135 pm: Max \u00b7 5\u20137 pm: Balanced/)
  assert.equal(saveBtn(el).disabled, false)
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body), [{ target_profile: 'ruby', intent: '2'.repeat(32), base_revision: 2, digest: commute.digest, settings: posts(ctx, '/preview')[0].body.settings }])
})

test('stale nonce, renewal refused: no commit, Ruby\u2019s reason in the bar, Save stays disabled', async () => {
  let n = 0
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
    '/preview': (b) => { n += 1; return n === 1 ? okPreview()(b) : restError(400, fx4('preview-outside-hours')) } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  clock += 300 * 1000
  await click(saveBtn(el))
  assert.deepEqual(writes(ctx), ['/preview', '/preview'])
  assert.equal(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, 'Not saved. One of your busier or calmer times falls outside that day\u2019s hours. Change the hours or that time.')
  assert.equal(q(el, '[data-rc=savebar-refused]').dataset.code, 'invalid:intensity_outside_hours')
  assert.equal(saveBtn(el).disabled, true)
})

test('a refusal from Ruby: its reason is in the bar, Save stays disabled until the draft changes, nothing is ever committed', async () => {
  let refuse = true
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
    '/preview': (b) => (refuse ? restError(400, fx4('preview-outside-hours')) : okPreview()(b)) })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  const b = bar(el)
  assert.equal(b.dataset.state, 'refused')
  const said = q(b, '[data-rc=savebar-refused]')
  assert.equal(said.getAttribute('role'), 'alert')
  assert.equal(q(said, '[data-rc=refused-text]').textContent, 'One of your busier or calmer times falls outside that day\u2019s hours. Change the hours or that time.')
  assert.equal(said.dataset.code, 'invalid:intensity_outside_hours')
  assert.equal(saveBtn(el).disabled, true)
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 0)
  assert.equal(pendingChecks(ctx).length, 0, 'no retry by itself')
  await poll(ctx)                                             // the same revision again: still refused
  assert.equal(bar(el).dataset.state, 'refused')
  assert.equal(posts(ctx, '/preview').length, 1)
  refuse = false
  await level(el, 'active')                                   // the draft changes: Ruby is asked again
  assert.equal(bar(el).dataset.state, 'idle')
  none(q(el, '[data-rc=savebar-refused]'))
  await ruby(ctx)
  assert.equal(saveBtn(el).disabled, false)
  assert.equal(posts(ctx, '/commit').length, 0)
})

test('a preview Ruby did not fully confirm (no week, or no plain "permissions do not change") can never be saved', async () => {
  for (const effects of [undefined, {}, { ...PV.effects, week: undefined }, { ...PV.effects, permissions_change: 'no' }, { ...PV.effects, permissions_change: undefined }]) {
    document.body.innerHTML = ''
    const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
      '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), digest: PV.digest, effects, base_revision: b.base_revision }) })
    const { el } = await mount(ctx)
    await level(el, 'balanced')
    await ruby(ctx)
    assert.equal(q(el, '[data-rc=savebar-refused]').textContent, 'Ruby did not confirm these settings in its preview, so they cannot be saved. Nothing was saved.')
    assert.equal(saveBtn(el).disabled, true)
    await click(saveBtn(el))
    assert.equal(posts(ctx, '/commit').length, 0)
  }
})

test('a commit Ruby refuses about the settings themselves: plain reason after "Not saved.", the nonce is not reused, Save disabled until the draft changes', async () => {
  for (const [code, sentence] of [['stale_revision', 'Not saved. Your settings were changed somewhere else in the meantime. Ruby checks your changes again as soon as it has read the new settings.'],
    ['schema_downgrade', 'Not saved. Your saved settings are newer than this page. Close and reopen this page.']]) {
    document.body.innerHTML = ''
    const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview(), '/commit': restError(409, { ok: false, code }) })
    const { el } = await mount(ctx)
    await level(el, 'balanced')
    await ruby(ctx)
    await click(saveBtn(el))
    assert.equal(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, sentence)
    assert.equal(q(el, '[data-rc=savebar-refused]').dataset.code, code)
    assert.equal(q(el, '[data-rc=savebar-refused] details[data-rc=refused-code]').open, false)
    assert.ok(q(el, '[data-unsaved]'), 'the draft is kept')
    assert.equal(saveBtn(el).disabled, true)
    none(q(el, '[data-rc=savebar-recheck]'), `${code}: not a reason to ask again as it is`)
    await click(saveBtn(el))
    assert.equal(posts(ctx, '/commit').length, 1, `${code}: one commit only`)
    assert.equal(posts(ctx, '/preview').length, 1)
  }
})

test('Undo changes restores the saved settings, cancels the pending check and drops an answer still in flight', async () => {
  const gate = deferred()
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': async (b) => { await gate.promise; return okPreview()(b) } })
  const { el } = await mount(ctx)
  const checked = () => q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]').dataset.value
  await level(el, 'quiet')
  assert.equal(checked(), 'quiet')
  await click(undoBtn(el))
  assert.equal(checked(), 'close')
  none(bar(el))
  assert.equal(pendingChecks(ctx).length, 0, 'the timer was cancelled')
  assert.deepEqual(writes(ctx), [])
  await level(el, 'max')
  await ruby(ctx)                                             // in flight
  await click(undoBtn(el))
  none(bar(el))
  await act(async () => { gate.resolve() }); await flush()
  none(bar(el), 'the late answer does not bring the bar back')
  assert.equal(checked(), 'close')
  assert.deepEqual(writes(ctx), ['/preview'])
})

test('editing back to what is saved removes the bar and cancels the check', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview() })
  const { el } = await mount(ctx)
  await level(el, 'quiet')
  assert.ok(bar(el))
  await level(el, 'close')
  none(bar(el))
  assert.equal(pendingChecks(ctx).length, 0)
  assert.deepEqual(writes(ctx), [])
})

test('lock: busy. While the commit is running, Save, Undo, the level cards and Pause are disabled and a second press sends nothing', async () => {
  const gate = deferred()
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview(), '/commit': async () => { await gate.promise; return { ok: true, revision: 3 } } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 1)
  assert.equal(saveBtn(el).disabled, true)
  assert.equal(saveBtn(el).textContent, 'Saving\u2026')
  assert.equal(undoBtn(el).disabled, true)
  for (const r of el.querySelectorAll('[data-rc=opts-levels] [role=radio]')) assert.equal(r.disabled, true)
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 1, 'no second commit')
  await nav.openPlace(el, 'home')
  assert.equal(q(el, '[data-rc=pause]').disabled, true, 'Pause waits for the save')
  await act(async () => { gate.resolve() }); await flush()
  assert.equal(q(el, '[data-rc=pause]').disabled, false)
  none(bar(el))
})

test('lock: a newer revision. A poll that brings one withdraws the check (nothing saved, draft kept) and Ruby checks again on the new revision', async () => {
  let st = ACTIVE()
  const ctx = makeCtx({ '/state': () => state4(st), '/preview': okPreview(), '/commit': (b) => ({ ok: true, revision: b.base_revision + 1 }) })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  assert.equal(saveBtn(el).disabled, false)
  await poll(ctx)
  assert.equal(saveBtn(el).disabled, false, 'the same revision keeps the check')
  assert.equal(posts(ctx, '/preview').length, 1)
  st = ACTIVE(); st.revision = 3; st.settings.revision = 3
  await poll(ctx)
  assert.equal(saveBtn(el).disabled, true, 'withdrawn')
  none(q(el, '[data-rc=savebar-result]'))
  assert.equal(q(el, '[data-rc=savebar-msg]').dataset.tone, 'warn')
  assert.equal(q(el, '[data-rc=savebar-msg]').textContent, 'Ruby\u2019s settings changed while you were editing. Nothing was saved; your changes are kept, and Ruby is checking them again.')
  assert.equal(q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]').dataset.value, 'balanced', 'the draft is kept')
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 0)
  await ruby(ctx)
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.base_revision), [2, 3])
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body.base_revision), [3])
})

test('lock: a newer revision while the check is in flight. The late answer is dropped and the new revision is checked', async () => {
  let st = ACTIVE()
  const gate = deferred()
  let n = 0
  const ctx = makeCtx({ '/state': () => state4(st), '/commit': { ok: true, revision: 4 },
    '/preview': async (b) => { n += 1; if (n === 1) await gate.promise; return okPreview({ intent: String(n).repeat(32) })(b) } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  st = ACTIVE(); st.revision = 3; st.settings.revision = 3
  await poll(ctx)
  await act(async () => { gate.resolve() }); await flush()
  assert.equal(saveBtn(el).disabled, true, 'the answer made on revision 2 is not offered')
  await ruby(ctx)
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.base_revision), [2, 3])
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => [c.body.intent, c.body.base_revision]), [['2'.repeat(32), 3]])
})

test('lock: an upgrade Ruby refused. Edits are never sent, Save stays disabled and the bar says so', async () => {
  const st = { ...fx4('status-v3'), v4_upgrade: null, v4_upgrade_refused: 'dnd_timezone_differs' }
  const ctx = makeCtx({ '/state': state4(st), '/preview': () => { throw new Error('must not preview') }, '/commit': () => { throw new Error('must not commit') } })
  const { el } = await mount(ctx)
  assert.equal(q(el, '[data-upgrade-refused]').dataset.upgradeRefused, 'dnd_timezone_differs')
  none(bar(el), 'nothing is offered while nothing was edited')
  await level(el, 'balanced')
  assert.equal(bar(el).dataset.state, 'locked')
  assert.equal(q(el, '[data-rc=savebar-status]').textContent, 'Nothing can be saved from this page. Home explains why.')
  for (const t of pendingChecks(ctx)) { t.on = false; await act(async () => { t.f() }) }
  await flush()
  assert.equal(saveBtn(el).disabled, true)
  await click(saveBtn(el))
  assert.deepEqual(writes(ctx), [])
  await click(undoBtn(el))
  none(bar(el))
})

test('lock: a zone this runtime cannot load is refused on the page, before any preview', async () => {
  const st = ACTIVE()
  st.settings.hours.timezone = 'Mars/Olympus'
  const ctx = makeCtx({ '/state': state4(st), '/preview': () => { throw new Error('must not preview') } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  assert.equal(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, 'Ruby cannot use that time zone. Pick another one, or keep the saved one.')
  assert.equal(q(el, '[data-rc=savebar-refused]').dataset.code, 'invalid:hours_timezone')
  assert.equal(saveBtn(el).disabled, true)
  assert.deepEqual(writes(ctx), [])
})

test('an older settings file: nothing is asked until Check with Ruby; then Ruby\u2019s own upgrade is previewed and Save stores it', async () => {
  const st = fx4('status-v3-dnd')
  const ctx = makeCtx({ '/state': state4(st), '/preview': okPreview(), '/commit': { ok: true, revision: 2 } })
  const { el } = await mount(ctx, 'home')
  const b = bar(el)
  assert.equal(b.dataset.state, 'upgrade')
  assert.match(b.textContent, /Your settings are still in the older format/)
  none(saveBtn(el))
  assert.equal(pendingChecks(ctx).length, 0)
  assert.deepEqual(writes(ctx), [], 'opening the page asks Ruby nothing')
  await click(q(el, '[data-rc=savebar-check]'))
  const sent = posts(ctx, '/preview')
  assert.equal(sent.length, 1)
  assert.deepEqual(sent[0].body.settings.hours, st.v4_upgrade.hours)
  assert.deepEqual(sent[0].body.settings.intensity, st.v4_upgrade.intensity)
  assert.deepEqual(sent[0].body.settings.override, st.v4_upgrade.override)
  assert.equal(bar(el).dataset.state, 'ok')
  assert.deepEqual([...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), ['Your settings move to the new format'])
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body), [{ target_profile: 'ruby', intent: 'i'.repeat(32), base_revision: 1, digest: PV.digest, settings: sent[0].body.settings }])
})

test('a "right now" choice is committed with exactly the times Ruby checked when Save is pressed a little later (inside SAVE_FRESH_S)', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview(), '/commit': { ok: true, revision: 3 } })
  const { el } = await mount(ctx, 'home')
  await click(q(el, '[data-rc=now-pick][data-level=max]'))
  await click(q(el, '[data-rc=now-lengths] [data-minutes="120"]'))
  assert.deepEqual([...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), ['Right now: Max for 2 hours'])
  clock += 5000
  await ruby(ctx)
  const o = posts(ctx, '/preview')[0].body.settings.override
  assert.deepEqual(o, { level: 'max', set_at: '2026-12-07T15:05:05+00:00', expires_at: '2026-12-07T17:05:05+00:00' })
  clock += 59 * 1000
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit')[0].body.settings.override, o, 'not recomputed at Save')
  assert.deepEqual(posts(ctx, '/commit')[0].body.settings, posts(ctx, '/preview')[0].body.settings)
})

test('stale nonce with a "right now" choice: the old times are never renewed or committed; Ruby is asked about new ones and the page waits for another press', async () => {
  let n = 0
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
    '/preview': (b) => { n += 1; return okPreview({ intent: String(n).repeat(32) })(b) } })
  const { el } = await mount(ctx, 'home')
  await click(q(el, '[data-rc=now-pick][data-level=quiet]'))
  await click(q(el, '[data-rc=now-lengths] [data-minutes="60"]'))
  await ruby(ctx)
  clock += 200 * 1000                                          // the nonce is too old now, and the clock has moved on
  await click(saveBtn(el))
  const pvs = posts(ctx, '/preview')
  assert.equal(pvs.length, 2)
  assert.deepEqual(pvs[0].body.settings.override, { level: 'quiet', set_at: '2026-12-07T15:05:00+00:00', expires_at: '2026-12-07T16:05:00+00:00' })
  assert.deepEqual(pvs[1].body.settings.override, { level: 'quiet', set_at: '2026-12-07T15:08:20+00:00', expires_at: '2026-12-07T16:08:20+00:00' }, 'an hour from the new check, not the 200-second-old times')
  assert.equal(posts(ctx, '/commit').length, 0, 'that press commits nothing')
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body), [{ target_profile: 'ruby', intent: '2'.repeat(32), base_revision: 2, digest: PV.digest, settings: pvs[1].body.settings }])
})

// ---------------------------------------------------------------- repair wave: time-limited choices, nonce age, refusals
// A "right now" choice is built from the clock at the moment Ruby checks it. Save may only ever commit exactly what
// Ruby checked and the bar showed, so a check that is too old for that is made again (from now) and never commits by
// itself. Review finding 1 (probes F1a / F1b), finding 7.
const rightNow = async (el, lv, minutes) => { await click(q(el, `[data-rc=now-pick][data-level=${lv}]`)); await click(q(el, `[data-rc=now-lengths] [data-minutes="${minutes}"]`)) }
const numbered = (over = {}) => { let n = 0; return (b) => { n += 1; return okPreview({ intent: String(n).repeat(32), ...over })(b) } }
const iso = (ms) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, '+00:00')
const HOUR = 3600 * 1000

test('F1a: "Stay close for 1 hour" pressed 50 minutes after the check is not committed; Ruby checks it again from now and only another press saves it, with the full hour', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': numbered() })
  const { el } = await mount(ctx, 'home')
  await rightNow(el, 'max', 60)
  await ruby(ctx)
  assert.deepEqual(posts(ctx, '/preview')[0].body.settings.override, { level: 'max', set_at: iso(clock), expires_at: iso(clock + HOUR) })
  clock += 50 * 60 * 1000
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 0, 'the hour that is 50 minutes old is never committed')
  const pvs = posts(ctx, '/preview')
  assert.equal(pvs.length, 2, 'Ruby is asked again')
  assert.deepEqual(pvs[1].body.settings.override, { level: 'max', set_at: iso(clock), expires_at: iso(clock + HOUR) }, 'one hour from THIS check')
  assert.deepEqual({ ...pvs[1].body.settings, override: null }, { ...pvs[0].body.settings, override: null }, 'nothing else in the draft changed')
  assert.equal(bar(el).dataset.state, 'ok')
  assert.equal(q(el, '[data-rc=savebar-renewed]').textContent, 'That was a while ago, so Ruby checked the timing again: it now counts from this moment. Nothing is saved yet. Press Save.')
  assert.equal(saveBtn(el).disabled, false)
  assert.equal(pendingChecks(ctx).length, 0)
  await flush(); await flush()
  assert.equal(posts(ctx, '/commit').length, 0, 'a re-check never commits by itself')
  await click(saveBtn(el))
  const commits = posts(ctx, '/commit')
  assert.deepEqual(commits.map((c) => c.body), [{ target_profile: 'ruby', intent: '2'.repeat(32), base_revision: 2, digest: PV.digest, settings: pvs[1].body.settings }])
  assert.equal((Date.parse(commits[0].body.settings.override.expires_at) - clock) / 60000, 60, 'the committed choice has the hour the bar shows')
})

test('F1b: the same choice 61 minutes later: no request ever carries a level that has already ended', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': numbered() })
  const { el } = await mount(ctx, 'home')
  await rightNow(el, 'max', 60)
  await ruby(ctx)
  clock += 61 * 60 * 1000
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 0)
  const later = posts(ctx, '/preview').slice(1)
  assert.equal(later.length, 1)
  for (const c of later) assert.ok(Date.parse(c.body.settings.override.expires_at) > clock, 'the re-check is about a level that is still to come')
})

test('SAVE_FRESH_S: inside the window a "right now" choice is committed exactly as Ruby checked it; at the window Ruby checks again instead', async () => {
  assert.equal(mod.SAVE_FRESH_S, 60)
  let ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': numbered() })
  let m = await mount(ctx, 'home')
  await rightNow(m.el, 'quiet', 60)
  await ruby(ctx)
  clock += 59 * 1000
  await click(saveBtn(m.el))
  assert.deepEqual(writes(ctx), ['/preview', '/commit'])
  assert.deepEqual(posts(ctx, '/commit')[0].body.settings, posts(ctx, '/preview')[0].body.settings, 'exactly what Ruby checked')
  assert.ok((Date.parse(posts(ctx, '/commit')[0].body.settings.override.expires_at) - clock) / 60000 >= 59)

  document.body.innerHTML = ''
  ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': numbered() })
  m = await mount(ctx, 'home')
  await rightNow(m.el, 'quiet', 60)
  await ruby(ctx)
  clock += 60 * 1000
  await click(saveBtn(m.el))
  assert.deepEqual(writes(ctx), ['/preview', '/preview'], 'checked again, not committed')
  assert.equal(saveBtn(m.el).disabled, false)
})

test('a level change without a "right now" choice is not time-limited: no re-check at SAVE_FRESH_S, the old renewal rule at expires_in_s', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': numbered() })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  clock += 100 * 1000
  await click(saveBtn(el))
  assert.deepEqual(writes(ctx), ['/preview', '/commit'])
})

test('"the rest of today" chosen, then today\u2019s hours end before Save: nothing is sent and the bar says the choice has ended', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': numbered() })
  const { el } = await mount(ctx, 'home')
  await rightNow(el, 'max', 'end')
  await ruby(ctx)
  assert.equal(posts(ctx, '/preview')[0].body.settings.override.expires_at, '2026-12-08T03:00:00+00:00')   // today's end, 10 pm in New York
  clock = Date.parse('2026-12-07T22:00:30-05:00')
  await click(saveBtn(el))
  assert.deepEqual(writes(ctx), ['/preview'], 'neither a commit nor a new check carries the ended choice')
  assert.equal(bar(el).dataset.state, 'refused')
  assert.equal(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, 'That \u201cright now\u201d choice has already ended. Choose it again.')
  assert.equal(saveBtn(el).disabled, true)
})

test('a running "right now" level that is kept, and ends before Save: it is never sent; Ruby checks the draft without it and waits for another press', async () => {
  const st = ACTIVE()
  st.settings.override = { level: 'max', set_at: '2026-12-07T14:06:00+00:00', expires_at: '2026-12-07T15:06:00+00:00' }   // one minute left
  const ctx = makeCtx({ '/state': state4(st), '/commit': { ok: true, revision: 3 }, '/preview': numbered() })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  assert.deepEqual(posts(ctx, '/preview')[0].body.settings.override, st.settings.override, 'a running level is kept as saved')
  clock += 90 * 1000                                          // the nonce is still good; the kept level has ended
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 0, 'never committed with the ended level')
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.settings.override), [st.settings.override, null])
  assert.equal(saveBtn(el).disabled, false)
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => [c.body.intent, c.body.settings.override]), [['2'.repeat(32), null]])
})

test('the nonce\u2019s age counts from BEFORE the preview request: a slow answer does not make an expired nonce look fresh', async () => {
  let n = 0
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 },
    '/preview': (b) => { n += 1; clock += 5000; return okPreview({ intent: String(n).repeat(32), expires_in_s: 120 })(b) } })   // each answer takes 5 s
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  clock += 116 * 1000                                          // 116 s after the answer, 121 s after the request
  await click(saveBtn(el))
  assert.deepEqual(writes(ctx), ['/preview', '/preview', '/commit'], 'renewed first')
  assert.equal(posts(ctx, '/commit')[0].body.intent, '2'.repeat(32))
})

test('a commit refused as expired / invalid / another dashboard process, or a network failure, is not a dead end: Ruby checks again and Save comes back; nothing commits by itself', async () => {
  for (const [failure, code] of [[restError(409, { ok: false, code: 'intent_expired' }), 'intent_expired'], [restError(409, { ok: false, code: 'intent_invalid' }), 'intent_invalid'],
    [restError(409, { ok: false, code: 'unsupported_topology' }), 'unsupported_topology'], [new Error('Failed to fetch'), 'unreachable']]) {
    document.body.innerHTML = ''
    let commits = 0
    const gate = deferred()
    let n = 0
    const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': () => { commits += 1; return commits === 1 ? failure : { ok: true, revision: 3 } },
      '/preview': async (b) => { n += 1; if (n === 2) await gate.promise; return okPreview({ intent: String(n).repeat(32) })(b) } })
    const { el } = await mount(ctx)
    await level(el, 'balanced')
    await ruby(ctx)
    await click(saveBtn(el))
    assert.equal(commits, 1, code)
    assert.equal(posts(ctx, '/preview').length, 2, `${code}: a fresh check runs`)
    assert.deepEqual(posts(ctx, '/preview')[1].body, posts(ctx, '/preview')[0].body)
    assert.equal(bar(el).dataset.state, 'checking')
    assert.equal(q(el, '[data-rc=savebar-status]').textContent, 'Ruby needs to check this again\u2026')
    assert.equal(saveBtn(el).disabled, true)
    none(q(el, '[data-rc=savebar-refused]'), `${code}: not a refusal`)
    await act(async () => { gate.resolve() }); await flush(); await flush()
    assert.equal(bar(el).dataset.state, 'ok')
    assert.equal(q(el, '[data-rc=savebar-renewed] [data-rc=refused-text]').textContent, 'Ruby needed to check this again, and has. Nothing is saved yet. Press Save.')
    const det = q(el, '[data-rc=savebar-renewed] details[data-rc=refused-code]')
    assert.equal(det.open, false)
    assert.match(det.textContent, new RegExp(code))
    assert.equal(saveBtn(el).disabled, false, `${code}: Save is available again`)
    assert.equal(commits, 1, `${code}: the re-check does not commit`)
    await click(saveBtn(el))
    assert.deepEqual(posts(ctx, '/commit').map((c) => c.body.intent), ['1'.repeat(32), '2'.repeat(32)], `${code}: the old nonce is not reused`)
    none(bar(el))
  }
})

test('refusals read as plain sentences; an automatic check never says "Not saved"; Ruby\u2019s code sits in a closed Technical details', async () => {
  for (const [body, sentence, code] of [
    [fx4('preview-outside-hours'), 'One of your busier or calmer times falls outside that day\u2019s hours. Change the hours or that time.', 'invalid:intensity_outside_hours'],
    [{ ok: false, code: 'invalid:hours' }, 'Each day needs a start time before its end time, at least 30 minutes apart. Change the hours.', 'invalid:hours'],
    [{ ok: false, code: 'invalid:override' }, 'That \u201cright now\u201d choice has already ended. Choose it again.', 'invalid:override'],
    [{ ok: false, code: 'invalid:intensity_schedule' }, 'Two of your busier or calmer times overlap, or one ends before it starts. Change or remove one.', 'invalid:intensity_schedule'],
    [{ ok: false, code: 'something_new' }, 'Ruby did not accept these changes.', 'something_new']]) {
    document.body.innerHTML = ''
    const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': restError(400, body) })
    const { el } = await mount(ctx)
    await level(el, 'balanced')
    await ruby(ctx)
    const box = q(el, '[data-rc=savebar-refused]')
    assert.equal(box.dataset.code, code)
    assert.equal(q(box, '[data-rc=refused-text]').textContent, sentence)
    const det = q(box, 'details[data-rc=refused-code]')
    assert.equal(det.open, false, 'closed')
    assert.equal(q(det, 'summary').textContent, 'Technical details')
    assert.ok(det.textContent.includes(code))
    const outside = bar(el).textContent.replace(det.textContent, '')
    assert.ok(!outside.includes(code) && !/Not saved[:.]/.test(outside), `${code}: no code and no "Not saved" outside the disclosure`)
  }
})

test('a check that fails because Ruby did not answer offers Check again (one press, one new check); it never retries by itself', async () => {
  let down = true
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': (b) => (down ? new Error('Failed to fetch') : okPreview()(b)) })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  assert.equal(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, 'Ruby did not answer.')
  assert.equal(pendingChecks(ctx).length, 0, 'no retry by itself')
  assert.equal(posts(ctx, '/preview').length, 1)
  down = false
  await click(q(el, '[data-rc=savebar-recheck]'))
  assert.equal(posts(ctx, '/preview').length, 2)
  assert.equal(saveBtn(el).disabled, false)
  assert.equal(posts(ctx, '/commit').length, 0)
  // a refusal about the draft itself has no such button: the draft has to change
  document.body.innerHTML = ''
  const ctx2 = makeCtx({ '/state': state4(ACTIVE()), '/preview': restError(400, { ok: false, code: 'invalid:hours' }) })
  const m2 = await mount(ctx2)
  await level(m2.el, 'balanced')
  await ruby(ctx2)
  none(q(m2.el, '[data-rc=savebar-recheck]'))
})

// ---------------------------------------------------------------- repair wave: a failed settings read (review 6, probe F5)
const DESC5 = read(new URL('./fixtures/v5/describe.json', import.meta.url))
const V5ON = { ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE,
  v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status: read(new URL('./fixtures/v5/status.json', import.meta.url)) } }
const STALE_TEXT = 'Ruby did not answer. Your changes are still here; trying again\u2026'
const failedRead = (kind) => (kind === 'network' ? new Error('Failed to fetch') : { ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, ruby: { ok: false, code: 'ruby_unavailable' } })

test('F5: a failed settings read keeps the unsaved draft and the Save bar on every place; Save is blocked while Ruby does not answer and comes back with the next good read', async () => {
  for (const kind of ['ruby_error', 'network']) {
    document.body.innerHTML = ''
    let fail = false
    const ctx = makeCtx({ '/v5/state': V5ON, '/preview': numbered(), '/commit': { ok: true, revision: 3 }, '/state': () => (fail ? failedRead(kind) : state4(ACTIVE())) })
    const { el } = await mount(ctx)
    await level(el, 'balanced')
    await ruby(ctx)
    assert.equal(saveBtn(el).disabled, false)
    for (const place of ['setup', 'home', 'style', 'schedule']) {
      await nav.openPlace(el, place)
      fail = true
      await poll(ctx)
      assert.ok(bar(el), `${kind}: the Save bar stays under ${place}`)
      assert.equal(q(el, '[data-rc=savebar-status]').textContent, STALE_TEXT, `${kind}: said in the bar under ${place}`)
      assert.equal(saveBtn(el).disabled, true, `${kind}: Save is blocked under ${place}`)
      await click(saveBtn(el))
      assert.equal(posts(ctx, '/commit').length, 0)
      assert.equal(undoBtn(el).disabled, false, 'Undo stays possible')
      fail = false
      await poll(ctx)
      assert.equal(q(el, '[data-rc=savebar-status]').textContent, 'Ruby checked these changes', `${kind}: back to normal under ${place}`)
      assert.equal(saveBtn(el).disabled, false)
    }
    // Goals & routines reads the settings too, so a failure is noticed there and recovers there by itself.
    await nav.openPlace(el, 'helps')
    fail = true
    await poll(ctx)
    assert.equal(q(el, '[data-rc=savebar-status]').textContent, STALE_TEXT, `${kind}: said in the bar under Goals & routines`)
    assert.equal(saveBtn(el).disabled, true)
    fail = false
    await poll(ctx)
    assert.equal(q(el, '[data-rc=savebar-status]').textContent, 'Ruby checked these changes', `${kind}: back to normal under Goals & routines, without leaving it`)
    assert.equal(saveBtn(el).disabled, false)
    await nav.openPlace(el, 'schedule')
    await flush()
    assert.equal(q(el, '[data-rc=savebar-status]').textContent, 'Ruby checked these changes')
    assert.equal(q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]').dataset.value, 'balanced', `${kind}: the edited level is still there`)
    assert.equal(posts(ctx, '/preview').length, 1, 'the check Ruby made is still the one on screen')
    await click(saveBtn(el))
    assert.deepEqual(posts(ctx, '/commit').map((c) => [c.body.intent, c.body.settings.intensity.default]), [['1'.repeat(32), 'balanced']])
  }
})

test('while Ruby does not answer: an edit is kept but not sent, Pause is locked; the check runs once Ruby answers again', async () => {
  let fail = false
  const ctx = makeCtx({ '/preview': numbered(), '/state': () => (fail ? failedRead('ruby_error') : state4(ACTIVE())) })
  const { el } = await mount(ctx)
  await level(el, 'balanced')                                  // its timer is live
  fail = true
  await poll(ctx)
  assert.equal(q(el, '[data-rc=savebar-status]').textContent, STALE_TEXT)
  await ruby(ctx)                                             // the debounce elapses while Ruby is not answering
  assert.deepEqual(writes(ctx), [], 'nothing is asked of a Ruby that does not answer')
  await level(el, 'quiet')                                    // editing still works
  for (const t of pendingChecks(ctx)) { t.on = false; await act(async () => { t.f() }) }
  assert.deepEqual(writes(ctx), [])
  await nav.openPlace(el, 'home')
  assert.equal(q(el, '[data-rc=pause]').disabled, true, 'Pause waits for a status Ruby actually sent')
  fail = false
  await poll(ctx)
  assert.equal(q(el, '[data-rc=pause]').disabled, false)
  await ruby(ctx)                                             // the deferred check
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.settings.intensity.default), ['quiet'])
  assert.equal(saveBtn(el).disabled, false)
})

test('a failed read with nothing unsaved still shows that Ruby did not answer (no stale page pretending to be current)', async () => {
  let fail = false
  const ctx = makeCtx({ '/state': () => (fail ? failedRead('ruby_error') : state4(ACTIVE())) })
  const { el } = await mount(ctx)
  fail = true
  await poll(ctx)
  none(q(el, '[data-rc=opts-levels]'))
  assert.match(el.textContent, /Ruby did not answer \(ruby_unavailable\)\. Nothing was changed\./)
})

// ---------------------------------------------------------------- repair wave: the compact bar (drive 1, 9)
test('the resting bar is compact: Not saved yet, the first two changes and "+N more", one state line, Undo changes and Save; everything else is inside a closed "See what will change"', async () => {
  const pv = fx4('preview-commute')
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview({ digest: pv.digest, normalized: pv.normalized, effects: pv.effects }) })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  none(q(el, '[data-rc=savebar-count]'), 'one change: no count')
  await choose(el, 'start-Weekdays', '09:00')
  await click(q(el, '[data-rc=switch-busy]'))
  const b = bar(el)
  assert.equal(q(b, '[data-unsaved]').textContent, 'Not saved yet')
  assert.equal(q(b, '[data-rc=savebar-first]').textContent, 'Everyday level: Close \u2192 Balanced')
  assert.ok(q(b, '[data-rc=savebar-second]').textContent.length > 0, 'the second change is named too')
  assert.equal(q(b, '[data-rc=savebar-count]').textContent, '+1 more')
  assert.equal(q(b, '[data-rc=savebar-status]').getAttribute('role'), 'status')
  assert.equal(q(b, '[data-rc=savebar-status]').textContent, 'Ruby checks this in a moment.')
  await ruby(ctx)
  assert.equal(q(b, '[data-rc=savebar-status]').textContent, 'Ruby checked these changes')
  const more = q(b, '[data-rc=savebar-more]')
  assert.equal(more.tagName, 'BUTTON')
  assert.equal(more.textContent, 'See what will change')
  assert.equal(more.getAttribute('aria-expanded'), 'false')
  const detail = q(b, '[data-rc=savebar-detail]')
  assert.equal(more.getAttribute('aria-controls'), detail.id)
  assert.equal(detail.hidden, true, 'closed at rest')
  assert.equal(q(detail, '[data-rc=savebar-changes]').querySelectorAll('li').length, 3, 'the whole list is inside')
  assert.ok(q(detail, '[data-rc=savebar-week]') && q(detail, '[data-rc=savebar-result]'), 'Ruby\u2019s week and result are inside')
  const resting = b.cloneNode(true)
  resting.querySelector('[data-rc=savebar-detail]').remove()
  assert.equal(resting.textContent, 'Not saved yetEveryday level: Close \u2192 BalancedWeekdays: 8 am\u201310 pm \u2192 9 am\u201310 pm+1 moreRuby checked these changesSee what will changeUndo changesSave')
  await click(more)
  assert.equal(more.getAttribute('aria-expanded'), 'true')
  assert.equal(detail.hidden, false)
  assert.equal(b.dataset.open, 'true')
  await click(more)
  assert.equal(detail.hidden, true)
})

test('Ruby\u2019s result never prints "Permissions change: no", and names the Max limits only when Max is part of the change', async () => {
  const run = async (place, edit) => {
    document.body.innerHTML = ''
    const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': okPreview() })   // Ruby's effects say above_close (the saved week already has Max)
    const { el } = await mount(ctx, place)
    await edit(el)
    await ruby(ctx)
    assert.doesNotMatch(bar(el).textContent, /Permissions/)
    return q(el, '[data-rc=savebar-result]').textContent
  }
  assert.equal(PV.effects.above_close, true)
  assert.equal(await run('style', (el) => click(q(el, '[data-rc=opts-tone] [role=radio][data-value=brief]'))), 'Ruby checked these changes.')
  assert.equal(await run('schedule', (el) => level(el, 'balanced')), 'Ruby checked these changes.')
  const MAX = ' Max: at most 16 per weekday, 8 per weekend day, 4 per hour, at least 20 min apart.'
  assert.equal(await run('home', (el) => rightNow(el, 'max', 60)), `Ruby checked these changes.${MAX}`)
  assert.equal(await run('schedule', (el) => level(el, 'max')), `Ruby checked these changes.${MAX}`)
  assert.equal(await run('schedule', async (el) => { await choose(el, 'rule-days', 'wk'); await choose(el, 'rule-level', 'quiet'); await click(q(el, '[data-rc=rule-add]')) }), 'Ruby checked these changes.', 'a calmer time is not about Max')
})

test('a preview that WOULD change permissions is refused in so many words and can never be saved', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/commit': { ok: true, revision: 3 }, '/preview': okPreview({ effects: { ...PV.effects, permissions_change: true } }) })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  assert.equal(q(el, '[data-rc=savebar-refused]').getAttribute('role'), 'alert')
  assert.equal(q(el, '[data-rc=savebar-refused]').textContent, 'These changes would also change what Ruby is allowed to do. That cannot be saved from this page.')
  assert.equal(saveBtn(el).disabled, true)
  await click(saveBtn(el))
  assert.equal(posts(ctx, '/commit').length, 0)
})

test('coveredBy: how far a control reaches under the dock (0 when it is clear)', () => {
  assert.equal(mod.coveredBy({ bottom: 500 }, 600), 0)
  assert.equal(mod.coveredBy({ bottom: 592 }, 600), 0, 'the gap is kept')
  assert.equal(mod.coveredBy({ bottom: 593 }, 600), 1)
  assert.equal(mod.coveredBy({ bottom: 640.2 }, 600), 49)
  assert.equal(mod.coveredBy({ bottom: 640 }, 600, 0), 40)
})

// ---------------------------------------------------------------- repair wave: day groups remember their hours (drive 3)
test('switching a day group off and on again restores the hours it had; with nothing else changed the Save bar goes away again', async () => {
  let st = ACTIVE()
  st.settings.intensity.schedule = []
  st.settings.hours.days.sat = { start: '09:00', end: '22:30' }
  st.settings.hours.days.sun = { start: '09:00', end: '22:30' }
  const ctx = makeCtx({ '/state': () => state4(st), '/preview': numbered(),
    '/commit': (b) => { st = clone(st); st.settings = { ...st.settings, ...b.settings, revision: 3 }; st.revision = 3; return { ok: true, revision: 3 } } })
  const { el } = await mount(ctx)
  const sw = () => q(el, '[data-rc="switch-on-Weekends"]')
  const hours = () => ['start-Weekends', 'end-Weekends'].map((n) => { const s = q(el, `select[name="${n}"]`); return s ? s.value : null })
  assert.deepEqual(hours(), ['09:00', '22:30'])
  await click(sw())
  assert.equal(sw().getAttribute('aria-checked'), 'false')
  assert.deepEqual([...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), ['Weekends: 9 am\u201310:30 pm \u2192 off'])
  await click(sw())
  assert.deepEqual(hours(), ['09:00', '22:30'], 'the hours it had, not 8 am\u201310 pm')
  none(bar(el), 'nothing is left to save')
  assert.equal(pendingChecks(ctx).length, 0)
  assert.deepEqual(writes(ctx), [])
  // the same after a SAVED "off": switching it back on proposes the hours it had
  await click(sw())
  await ruby(ctx)
  await click(saveBtn(el))
  assert.deepEqual(posts(ctx, '/commit').map((c) => [c.body.settings.hours.days.sat, c.body.settings.hours.days.sun]), [['off', 'off']])
  none(bar(el))
  assert.equal(sw().getAttribute('aria-checked'), 'false')
  await click(sw())
  assert.deepEqual(hours(), ['09:00', '22:30'])
  assert.deepEqual([...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), ['Weekends: off \u2192 9 am\u201310:30 pm'])
  // a single day in the per-day view remembers its own hours too
  await click(undoBtn(el))
  await click(q(el, '[data-rc=perday]'))
  await choose(el, 'end-Tue', '18:30')
  await click(q(el, '[data-rc="switch-on-Tue"]'))
  await click(q(el, '[data-rc="switch-on-Tue"]'))
  assert.equal(q(el, 'select[name="end-Tue"]').value, '18:30')
})

// ---------------------------------------------------------------- repair wave: focus after Save and after Undo changes (drive 5, review 11)
const focused = () => (document.activeElement === document.body ? 'the page body' : document.activeElement)
test('after Save and after Undo changes, focus goes back to the control that was changed, never to the page body', async () => {
  let st = ACTIVE()
  const ctx = makeCtx({ '/state': () => state4(st), '/v5/state': V5ON, '/preview': numbered(),
    '/commit': (b) => { st = clone(st); st.revision += 1; st.settings = { ...st.settings, intensity: b.settings.intensity, revision: st.revision }; return { ok: true, revision: st.revision } } })
  const { el } = await mount(ctx)
  const card = (l) => q(el, `[data-rc=opts-levels] [role=radio][data-value="${l}"]`)
  // Undo
  card('quiet').focus()
  await click(card('quiet'))
  undoBtn(el).focus()
  await click(undoBtn(el))
  none(bar(el))
  assert.ok(focused() === card('close'), 'Undo: the level cards, on the level that is saved (the one that can take Tab)')
  // Save
  card('balanced').focus()
  await click(card('balanced'))
  await ruby(ctx)
  saveBtn(el).focus()
  await click(saveBtn(el))
  none(bar(el))
  assert.ok(focused() === card('balanced'), 'Save: back on the changed control')
  // pressed in a place where the changed control is not drawn: the Saved message takes focus; after Undo, the place itself
  card('active').focus()
  await click(card('active'))
  await ruby(ctx)
  await nav.openPlace(el, 'setup')
  saveBtn(el).focus()
  await click(saveBtn(el))
  assert.ok(focused() === q(el, '[data-rc=savebar-msg]'), 'Save on Setup: the Saved message')
  await nav.openPlace(el, 'schedule')
  card('quiet').focus()
  await click(card('quiet'))
  await nav.openPlace(el, 'helps')
  undoBtn(el).focus()
  await click(undoBtn(el))
  assert.ok(focused() === nav.placeTab(el, 'helps'), 'Undo on Goals & routines: the tab of the place on screen')
})

test('the bar follows the draft to every place; Saved is said where Save was pressed and retires when Ruby has loaded it', async () => {
  let st = ACTIVE()
  const v5 = V5ON
  const ctx = makeCtx({ '/state': () => state4(st), '/v5/state': v5, '/preview': okPreview(), '/commit': { ok: true, revision: 3 } })
  const { el } = await mount(ctx)
  await level(el, 'balanced')
  await ruby(ctx)
  for (const place of ['home', 'style', 'helps', 'setup']) {
    await nav.openPlace(el, place)
    assert.equal(el.querySelectorAll('[data-rc=savebar]').length, 1, `one Save bar under ${place}`)
    assert.equal(bar(el).closest('[data-rc=dock]').parentNode, q(el, '.rc-place'))
    assert.equal(saveBtn(el).disabled, false, `Save under ${place}`)
  }
  assert.equal(posts(ctx, '/preview').length, 1, 'moving around does not ask again')
  st = ACTIVE(); st.revision = 3; st.settings.revision = 3; st.settings.intensity.default = 'balanced'
  await click(saveBtn(el))                                     // pressed under Setup
  none(bar(el))
  assert.match(q(el, '[data-rc=dock] [data-rc=savebar-msg]').textContent, /^Saved\./)
  await poll(ctx)
  assert.ok(q(el, '[data-rc=savebar-msg]'), 'still said while Ruby has not loaded it')
  st = clone(st); st.loaded = true; st.effective = { revision: 3 }
  await poll(ctx)
  none(q(el, '[data-rc=dock]'), 'retired once Ruby reports that revision loaded')
})

test('v4Changes and v4WeekLines: plain lines for the bar', () => {
  const saved = mod.v4DraftFrom(ACTIVE(), DESC4)
  const d = clone(saved)
  assert.deepEqual(mod.v4Changes(saved, d), [])
  d.intensity.default = 'quiet'
  for (const day of ['mon', 'tue', 'wed', 'thu', 'fri']) d.hours.days[day] = { start: '09:00', end: '17:30' }
  d.hours.days.sat = 'off'
  d.hours.busy_suppression = true
  d.hours.timezone = 'Asia/Kolkata'
  d.follow.tone = 'brief'
  d.follow.one_thing = true
  d.follow.timings = { ...d.follow.timings, reminder_after_min: 30 }
  d.justNow = { level: 'quiet', minutes: 'end' }
  assert.deepEqual(mod.v4Changes(saved, d), ['Everyday level: Close \u2192 Quiet', 'Weekdays: 8 am\u201310 pm \u2192 9 am\u20135:30 pm', 'Sat: 8 am\u201310 pm \u2192 off',
    'Time zone: America/New_York \u2192 Asia/Kolkata', 'Stay quiet while my calendar shows I\u2019m busy: on', 'Right now: Quiet for the rest of today\u2019s hours',
    'Tone: Brief', 'One thing at a time: on', 'Remind me again after 30 minutes'])
  const e2 = clone(saved)
  e2.intensity = mod.stepHour(e2.hours, e2.intensity, ['mon', 'tue', 'wed', 'thu', 'fri'], 17, -3)
  assert.deepEqual(mod.v4Changes(saved, e2), ['Weekdays 5\u20136 pm: Balanced'])
  assert.deepEqual(mod.v4WeekLines(PV.effects.week), ['Every day: 8 am\u201310 pm: Max'])
  assert.deepEqual(mod.v4WeekLines({ mon: ['a'], tue: ['a'], wed: [], thu: ['a'], sun: ['a'] }), ['Mon\u2013Tue: a', 'Wed: Off', 'Thu: a', 'Sun: a'])
})
