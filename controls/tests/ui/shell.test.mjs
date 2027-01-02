// The Beta 7 shell: five places (Home, Schedule, Goals & routines, Style, Setup), what each one is offered for, where
// the old cards and panels went, the moved badges, the one settings draft that survives every place, the polling each
// place needs, and the shared UI kit. jsdom with the host Desktop's own React, plugin.js unmodified. Fixtures are the
// frozen real Ruby outputs under tests/ui/fixtures; Missions and provider views are the synthetic shapes the Missions
// and Choices suites use. No network.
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
const SRC = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC3 = fx('v3/describe')
const DESC4 = fx('v4/describe')
const DESC5 = fx('v5/describe')
const state3 = () => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v3', contract_sha256: DESC3.contract_sha256,
  scope: SCOPE, describe: DESC3, status: fx('v3/status-schedule-active') })
const state4 = (status = fx('v4/status-v4-active')) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4',
  contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status })
const v5on = (status = fx('v5/status')) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE,
  v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status } })
const v5off = { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } }
const CAPS_OFF = { local_brief: 'off', local_drafts: 'off', deadline_check: 'off', public_research: 'off' }
const missions = (over = {}) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE,
  missions: { ok: true, revision: 1, enabled: false, capabilities: { ...CAPS_OFF }, missions: [], proposals: [], ...over } })
const prow = () => ({ selected: null, state: 'off', changed: [], options: [] })
let fpn = 0
const providers = () => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE,
  providers: { ok: true, host: 'supplied', roles: { tasks: prow(), model: prow(), messages: prow() }, legacy: { tasks: [], model: null },
    model_permission: null, fingerprint: (fpn++).toString(16).padStart(64, '0') } })
const PV = fx('v4/preview-v4')
const previewOk = (b) => ({ ok: true, intent: 'i'.repeat(32), digest: PV.digest, normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision })
const restError = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)

// Like the other suites' double (ctx.poll is the LAST interval registered), and it also counts the intervals that
// are running, so a test can prove the real host would have exactly one.
function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, running: 0, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; ctx.running += 1; let on = true; return () => { if (on) { on = false; ctx.running -= 1 } } },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (t.unref) t.unref(); return () => clearTimeout(t) },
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
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const roots = []
async function mount(script, Comp = mod.ControlsRoot, props = {}) {
  const ctx = script && script.rest ? script : makeCtx(script)
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(Comp, { ctx, ...props })) })
  await settle(); await settle()
  return { ctx, el, root }
}
// Never hand a DOM node to assert: a failing message would inspect the whole jsdom tree.
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const q = (el, s) => el.querySelector(s)
const byText = (n, t) => [...n.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function choose(el, name, value) {
  const s = q(el, `select[name="${name}"]`)
  assert.ok(s, `select ${name} exists`)
  await act(async () => { s.value = value; s.dispatchEvent(new window.Event('change', { bubbles: true })) })
}
async function slide(el, idx) {
  const s = el.querySelectorAll('[data-rc=opts-levels] [role=radio]')[idx]
  assert.ok(s, 'the level card exists')
  await click(s)
}
const level = (el) => { const r = q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]'); return r ? r.dataset.value : null }
const tone = (el) => { const r = q(el, '[data-rc=opts-tone] [role=radio][aria-checked=true]'); return r ? r.dataset.value : null }
// The Save bar asks Ruby to check the draft SAVE_CHECK_MS after the last edit (the host timer; real here).
const checked = async () => { await act(async () => { await new Promise((r) => setTimeout(r, mod.SAVE_CHECK_MS + 60)) }); await settle() }
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await settle() }
const posts = (ctx, path) => ctx.calls.filter((c) => c.method === 'POST' && c.path === path)
const reads = (ctx, from = 0) => ctx.calls.slice(from).filter((c) => c.method === 'GET' && c.path.endsWith('/state')).map((c) => c.path).sort()
const before = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
const regions = (el) => [...el.querySelectorAll('.rc-place > [role=region]')].map((r) => r.getAttribute('aria-label'))
const cards = (el) => [...el.querySelectorAll('[data-rc=settings] section[aria-label]')].map((s) => s.getAttribute('aria-label'))
const realNow = Date.now
const atClock = (iso) => { const ms = Date.parse(iso); Date.now = () => ms }
const ALL = () => ({ '/state': state4(), '/v5/state': v5on(), '/missions/state': missions(), '/providers/state': providers() })

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; atClock('2026-12-07T10:05:00-05:00') })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })

// ---------------------------------------------------------------- which places are offered

test('placesFor / helpSubsFor: the table of the five places as a pure rule', () => {
  assert.deepEqual(mod.PLACES, [['home', 'Home'], ['schedule', 'Schedule'], ['helps', 'Goals & routines'], ['style', 'Style'], ['setup', 'Setup']])
  assert.deepEqual(mod.HELP_SUBS.map(([id]) => id), ['goals', 'routines', 'prep'])
  assert.deepEqual(mod.placesFor({}), ['home'])
  assert.deepEqual(mod.placesFor({ v4: true }), ['home', 'schedule', 'style'])
  assert.deepEqual(mod.placesFor({ v5: true }), ['home', 'helps', 'style', 'setup'])
  assert.deepEqual(mod.placesFor({ missions: true }), ['home', 'helps'])
  assert.deepEqual(mod.placesFor({ providers: true }), ['home', 'setup'])
  assert.deepEqual(mod.placesFor({ v4: true, v5: true }), ['home', 'schedule', 'helps', 'style', 'setup'])
  assert.deepEqual(mod.placesFor({ v4: true, missions: true }), ['home', 'schedule', 'helps', 'style'])
  assert.deepEqual(mod.placesFor({ v4: true, providers: true }), ['home', 'schedule', 'style', 'setup'])
  assert.deepEqual(mod.placesFor({ v4: true, v5: true, missions: true, providers: true }), ['home', 'schedule', 'helps', 'style', 'setup'])
  assert.deepEqual(mod.helpSubsFor({}), [])
  assert.deepEqual(mod.helpSubsFor({ v5: true }), ['goals', 'routines'])
  assert.deepEqual(mod.helpSubsFor({ missions: true }), ['prep'])
  assert.deepEqual(mod.helpSubsFor({ v5: true, missions: true }), ['goals', 'routines', 'prep'])
})

test('older Ruby only: no tab bar at all, the v1-v3 page is the whole of Home, and it keeps its own poll', async () => {
  const { ctx, el } = await mount({ '/state': state3() })
  assert.deepEqual(nav.places(el), [])
  none(q(el, '[role=tablist]'))
  none(q(el, '.rc-shell'), 'the page is not restyled either')
  assert.equal(nav.currentPlace(el), 'home')
  assert.ok(q(el, 'section[aria-label="Max support hours"]'), 'the v1-v3 page')
  none(q(el, '[data-v4=true]'))
  none(q(el, '[data-rc=dock]'))
  assert.match(q(el, '.rc-v5-off').textContent, /^Goals, routines and topics (need a newer version of Ruby|are not available right now)\.$/)
  assert.equal(ctx.running, 1)
  const from = ctx.calls.length
  await poll(ctx)
  assert.deepEqual(reads(ctx, from), ['/state'])
})

test('v4 only: Home, Schedule and Style, as real tabs with icons; nothing of v5, Missions or providers', async () => {
  const { ctx, el } = await mount({ '/state': state4() })
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'style'])
  assert.deepEqual(nav.placeLabels(el), ['Home', 'Schedule', 'Style'])
  const bar = q(el, '[role=tablist]')
  assert.equal(bar.getAttribute('aria-label'), 'Ruby Controls sections')
  for (const b of bar.querySelectorAll('[role=tab]')) {
    assert.equal(b.tagName, 'BUTTON')
    assert.equal(b.querySelectorAll('svg.rc-icon[aria-hidden=true] path[d]').length, 1, `${b.dataset.section} has an inline SVG icon`)
  }
  assert.equal(new Set([...bar.querySelectorAll('path')].map((p) => p.getAttribute('d'))).size, 3, 'each place has its own icon')
  assert.deepEqual([...bar.querySelectorAll('[role=tab]')].map((b) => b.getAttribute('aria-selected')), ['true', 'false', 'false'])
  assert.equal(q(el, '.rc-shell').dataset.view, 'home')
  await nav.openPlace(el, 'style')
  assert.deepEqual([...bar.querySelectorAll('[role=tab]')].map((b) => b.getAttribute('aria-selected')), ['false', 'false', 'true'])
  assert.deepEqual(regions(el), ['Ruby Controls'], 'Follow-through only: no Steering without v5')
  assert.ok(!ctx.calls.some((c) => c.method === 'POST'))
  await assert.rejects(nav.openPlace(el, 'helps'), /place "helps" is not offered/)
  await assert.rejects(nav.openPlace(el, 'setup'), /place "setup" is not offered/)
})

test('v4 + v5: all five places; Goals & routines holds Goals and Routines, no Prep work', async () => {
  const { el } = await mount({ '/state': state4(), '/v5/state': v5on() })
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'])
  assert.deepEqual(nav.placeLabels(el), ['Home', 'Schedule', 'Goals & routines', 'Style', 'Setup'])
  assert.equal(new Set([...q(el, '[role=tablist]').querySelectorAll('path')].map((p) => p.getAttribute('d'))).size, 5)
  none(q(el, '.rc-v5-off'))
  assert.deepEqual(nav.subs(el), [], 'the sub-bar belongs to Goals & routines only')
  await nav.openPlace(el, 'helps')
  assert.deepEqual(nav.subs(el), ['goals', 'routines'])
  assert.deepEqual(nav.subLabels(el), ['Goals', 'Routines'])
  assert.equal(nav.currentSub(el), 'goals')
  assert.deepEqual(regions(el), ['Ruby Goals'])
  await nav.openSub(el, 'routines')
  assert.deepEqual(regions(el), ['Ruby Routines'])
  assert.equal(q(el, '.rc-shell').dataset.sub, 'routines')
  await assert.rejects(nav.openSub(el, 'prep'), /sub-section "prep" is not offered/)
  await nav.openPlace(el, 'setup')
  assert.deepEqual(regions(el), ['First goal and topics', 'Is everything working', 'Ruby Controls'])
  none(q(el, '.rc-shell').dataset.sub, 'data-sub only under Goals & routines')
})

test('+ Missions: Prep work joins the sub-bar; with Missions alone there is one sub-section and no sub-bar', async () => {
  let { el } = await mount({ '/state': state4(), '/v5/state': v5on(), '/missions/state': missions() })
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'])
  await nav.openPlace(el, 'helps')
  assert.deepEqual(nav.subs(el), ['goals', 'routines', 'prep'])
  const subBar = nav.subTab(el, 'prep').closest('[role=tablist]')
  assert.equal(subBar.getAttribute('aria-label'), 'Goals & routines sections')
  assert.notEqual(subBar, nav.placeTab(el, 'helps').closest('[role=tablist]'))
  await nav.openSub(el, 'prep')
  assert.deepEqual(regions(el), ['Ruby Prep work'])
  assert.deepEqual([...subBar.querySelectorAll('[role=tab]')].map((b) => b.getAttribute('aria-selected')), ['false', 'false', 'true'])
  await nav.openPlace(el, 'home')
  await nav.openPlace(el, 'helps')
  assert.equal(nav.currentSub(el), 'prep', 'the sub-section is remembered')

  document.body.innerHTML = '';
  ({ el } = await mount({ '/state': state4(), '/v5/state': v5off, '/missions/state': missions() }))
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style'])
  await nav.openPlace(el, 'helps')
  assert.deepEqual(nav.subs(el), [])
  assert.equal(q(el, '[role=tablist]').parentNode.querySelectorAll('[role=tablist]').length, 1, 'only the place bar')
  assert.equal(nav.currentSub(el), 'prep')
  assert.deepEqual(regions(el), ['Ruby Prep work'])
  await nav.openPlace(el, 'helps', 'prep')                 // nothing to press, already there
  assert.deepEqual(regions(el), ['Ruby Prep work'])
})

test('+ providers: Setup holds Activity, then Choices, then the limits and permissions; providers alone still offer Setup', async () => {
  let { el } = await mount(ALL())
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'])
  await nav.openPlace(el, 'setup')
  assert.deepEqual(regions(el), ['First goal and topics', 'Is everything working', 'Ruby Connections', 'Ruby Controls'])
  assert.deepEqual([...el.querySelectorAll('[data-rc=settings] details.rc-card.rc-fold[aria-label]')].map((s) => s.getAttribute('aria-label')), ['Limits that never change', 'Permissions'])
  assert.ok(q(el, '[data-rc=notices]') && q(el, '[data-rc=provider-limits]'), 'the Choices panel came whole')

  document.body.innerHTML = '';
  ({ el } = await mount({ '/state': state4(), '/v5/state': v5off, '/providers/state': providers() }))
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'style', 'setup'])
  await nav.openPlace(el, 'setup')
  assert.deepEqual(regions(el), ['Ruby Connections', 'Ruby Controls'])
})

test('older Ruby with v5, Missions and providers: the v1-v3 page only under Home; no Schedule; Style and Setup without v4 cards', async () => {
  const { ctx, el } = await mount({ ...ALL(), '/state': state3() })
  assert.deepEqual(nav.places(el), ['home', 'helps', 'style', 'setup'])
  none(nav.placeTab(el, 'schedule'))
  const legacy = () => q(el, 'section[aria-label="Max support hours"]')
  assert.ok(legacy())
  assert.deepEqual(regions(el), ['Ruby Controls'])
  for (const [place, sub, want] of [['helps', 'goals', ['Ruby Goals']], ['helps', 'routines', ['Ruby Routines']], ['helps', 'prep', ['Ruby Prep work']],
    ['style', null, ['What Ruby should bring up']], ['setup', null, ['First goal and topics', 'Is everything working', 'Ruby Connections']]]) {
    await nav.openPlace(el, place, sub)
    none(legacy(), `no v1-v3 page under ${place}`)
    none(q(el, '[data-v4=true]'))
    none(q(el, '[data-rc=dock]'))
    assert.deepEqual(regions(el), want, `${place}/${sub}`)
  }
  await nav.openPlace(el, 'home')
  assert.ok(legacy(), 'and back under Home')
  assert.equal(ctx.running, 1)
  assert.ok(!ctx.calls.some((c) => c.method === 'POST' && !['/goals/show'].includes(c.path)))
})

test('the tab bar is not drawn until v5 and the settings read have both answered, so it never grows', async () => {
  let release = null
  const { ctx, el } = await mount({ '/v5/state': v5on(), '/state': () => new Promise((r) => { release = () => r(state4()) }) })
  assert.ok(ctx.calls.some((c) => c.path === '/v5/state'))
  assert.deepEqual(nav.places(el), [], 'v5 answered, settings did not: no bar yet')
  assert.match(el.textContent, /Loading Ruby\u2019s controls/)
  await act(async () => { release() }); await settle()
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'], 'drawn once, complete')

  document.body.innerHTML = ''
  let release5 = null
  const b = await mount({ '/state': state4(), '/v5/state': () => new Promise((r) => { release5 = () => r(v5on()) }) })
  assert.deepEqual(nav.places(b.el), [], 'settings answered, v5 did not: no bar yet')
  assert.ok(q(b.el, '[data-v4=true]'), 'Home is usable meanwhile')
  assert.equal(b.ctx.running, 1)
  await act(async () => { release5() }); await settle()
  assert.deepEqual(nav.places(b.el), ['home', 'schedule', 'helps', 'style', 'setup'])
  assert.equal(b.ctx.running, 1, 'the page handed its interval to the shell')
})

// ---------------------------------------------------------------- where the cards and panels went

test('Home: status chips, Right now, Pause, Just for now and How it\u2019s going; nothing of Schedule, Style or Setup', async () => {
  const { el } = await mount({ ...ALL(), '/state': state4(fx('v4/status-v4-acceptance')) })
  const page = q(el, '[data-rc=settings]')
  assert.equal(page.getAttribute('aria-label'), 'Ruby Controls')
  assert.equal(q(page, '[data-v4=true]').dataset.place, 'home')
  assert.match(q(page, '.rc-v4 > [data-rc=hero]').dataset.state, /^(on|held|off)$/)
  assert.ok(q(page, '[data-rc=hero-title]').textContent.length > 0)
  assert.equal(q(page, '[data-rc=hero] [data-rc=pause]').textContent, 'Pause Ruby')
  assert.deepEqual(cards(el), ['Ruby right now', 'Feedback', 'Right now', 'Today', 'For you', 'How it\u2019s going'])
  assert.ok(before(q(page, '[data-rc=pause]'), q(page, 'section[data-rc=right-now]')))
  for (const gone of ['How closely', 'When is Ruby on', 'Day by hour', 'Follow-through style', 'Limits that never change', 'Permissions']) none(q(el, `section[aria-label="${gone}"]`), gone)
  none(q(el, 'details.rc-adv'), 'no Advanced disclosure')
})

test('Schedule: the level card, the hours card and Day by hour as a card of its own', async () => {
  const { el } = await mount(ALL())
  await nav.openPlace(el, 'schedule')
  assert.equal(q(el, '[data-v4=true]').dataset.place, 'schedule')
  assert.deepEqual(cards(el), ['How closely', 'When is Ruby on', 'Busier or calmer times'])
  const strip = q(el, 'section[aria-label="Busier or calmer times"]')
  assert.ok(strip.classList.contains('rc-card'))
  none(strip.closest('details'))
  assert.ok(strip.querySelectorAll('[data-rc=week] .rc-wk-seg').length > 0)
  none(q(el, '[data-rc=hero]'), 'the hero stays on Home')
  none(q(el, '[data-rc=pause]'))
  assert.deepEqual(regions(el), ['Ruby Controls'])
  assert.doesNotMatch(el.textContent, /under Advanced/)
})

test('Style: Follow-through style as a normal card, followed by the Steering page', async () => {
  const { el } = await mount(ALL())
  await nav.openPlace(el, 'style')
  assert.deepEqual(regions(el), ['Ruby Controls', 'What Ruby should bring up'])
  assert.deepEqual(cards(el), ['Tone', 'Follow-through style'])
  const follow = q(el, 'section[aria-label="Follow-through style"]')
  assert.ok(follow.classList.contains('rc-card'))
  assert.ok(q(el, 'section[aria-label="Tone"] [data-rc=opts-tone]') && q(follow, '[data-rc="switch-ft-one_thing"]'))
  const steering = q(el, '.rc[role=region][aria-label="What Ruby should bring up"]')
  assert.ok(before(follow, steering))
  assert.ok(q(steering, 'textarea[aria-label="Anything else Ruby should know"]') && q(steering, 'section[aria-label="What you have muted"]'))
})

test('Setup: Activity first, then Choices, then Limits that never change and Permissions and sources', async () => {
  const { el } = await mount(ALL())
  await nav.openPlace(el, 'setup')
  const [activity, choices, page] = ['Is everything working', 'Ruby Connections', 'Ruby Controls'].map((l) => q(el, `.rc-place > [aria-label="${l}"]`))
  assert.ok(before(activity, choices) && before(choices, page))
  assert.ok(q(activity, 'section[aria-label="Is everything working?"]') && q(activity, 'section[aria-label="Jobs"]') && q(activity, 'section[aria-label="Recent checks"]'))
  assert.match(q(page, 'details.rc-fold[aria-label="Limits that never change"]').textContent, new RegExp(`At most ${DESC4.hard_ceiling.weekday} texts a weekday`))
  assert.equal(q(page, 'details.rc-fold[aria-label="Permissions"] > summary > h2').textContent, 'Permissions and sources (read-only)')
  assert.match(q(page, 'details.rc-fold[aria-label="Permissions"]').textContent, /They never change what Ruby may read or do/)
  none(q(el, '.rc-now'))
})

// ---------------------------------------------------------------- badges

test('badges moved: Activity\u2019s problem count sits on Setup, Missions\u2019 ready count on Goals & routines and on Prep work', async () => {
  const st5 = fx('v5/status')
  assert.equal(st5.activity.alerts, 1)
  const ready = [{ id: 'm-1', state: 'complete', kind: 'meeting' }, { id: 'm-2', state: 'complete', kind: 'deadline' }, { id: 'm-3', state: 'ready', kind: 'meeting' }]
  const { el } = await mount({ ...ALL(), '/missions/state': missions({ revision: 3, enabled: true, missions: ready }) })
  const setup = nav.placeBadge(el, 'setup')
  assert.equal(setup.textContent, '1')
  assert.equal(setup.getAttribute('aria-label'), '1 problem')
  const helps = nav.placeBadge(el, 'helps')
  assert.equal(helps.textContent, '2')
  assert.equal(helps.getAttribute('aria-label'), '2 ready to read')
  assert.equal(helps.dataset.tone, 'ok')
  for (const id of ['home', 'schedule', 'style']) none(nav.placeBadge(el, id), `${id} carries no badge`)
  await nav.openPlace(el, 'helps')
  const prep = nav.subBadge(el, 'prep')
  assert.equal(prep.textContent, '2')
  assert.equal(prep.getAttribute('aria-label'), '2 ready to read')
  none(nav.subBadge(el, 'goals')); none(nav.subBadge(el, 'routines'))
  assert.equal(el.querySelectorAll('.rc-badge').length, 3)
})

test('badges: several problems are plural; nothing to report draws no badge', async () => {
  const st5 = fx('v5/status'); st5.activity.alerts = 3
  let { el } = await mount({ ...ALL(), '/v5/state': v5on(st5) })
  assert.equal(nav.placeBadge(el, 'setup').getAttribute('aria-label'), '3 problems')
  none(nav.placeBadge(el, 'helps'))
  document.body.innerHTML = ''
  const calm = fx('v5/status'); calm.activity.alerts = 0;
  ({ el } = await mount({ ...ALL(), '/v5/state': v5on(calm) }))
  assert.equal(el.querySelectorAll('.rc-badge').length, 0)
})

// ---------------------------------------------------------------- one settings draft, everywhere

const EVERYWHERE = [['style', null], ['helps', 'goals'], ['helps', 'routines'], ['helps', 'prep'], ['setup', null], ['home', null], ['schedule', null]]

test('the settings draft survives a round trip through all five places, with the unsaved bar visible everywhere', async () => {
  const { ctx, el } = await mount({ ...ALL(), '/preview': previewOk, '/commit': { ok: true, revision: 3, digest: PV.digest } })
  await nav.openPlace(el, 'schedule')
  assert.equal(level(el), 'close')
  none(q(el, '[data-unsaved]'))
  await slide(el, 1)                                                   // Close -> Balanced
  assert.equal(q(el, '[data-unsaved]').textContent, mod.UNSAVED_TEXT)
  await nav.openPlace(el, 'style')
  assert.equal(tone(el), 'default')
  await click(q(el, '[data-rc=opts-tone] [data-value=brief]'))         // a second edit, from another place, in the same draft
  assert.equal(posts(ctx, '/preview').length, 0, 'editing sends nothing by itself')
  await checked()                                                      // Ruby checks the draft once
  for (const [place, sub] of EVERYWHERE) {
    await nav.openPlace(el, place, sub)
    const where = `${place}${sub ? '/' + sub : ''}`
    assert.equal(nav.currentPlace(el), place)
    assert.equal(el.querySelectorAll('[data-rc=dock]').length, 1, `one dock under ${where}`)
    const dock = q(el, '[data-rc=dock]')
    assert.equal(q(dock, '[data-unsaved]').textContent, mod.UNSAVED_TEXT, `unsaved hint under ${where}`)
    assert.equal(q(dock, '[data-rc=savebar-save]').disabled, false, `Save under ${where}`)
    assert.equal(q(dock, '[data-rc=savebar-undo]').disabled, false, `Undo changes under ${where}`)
    assert.equal(dock.getAttribute('role'), 'group')
    assert.equal(dock.parentNode, q(el, '.rc-place'), 'the dock belongs to the place, not to one card')
  }
  assert.equal(level(el), 'balanced', 'the level edit is still there')
  await nav.openPlace(el, 'style')
  assert.equal(tone(el), 'brief', 'and so is the tone edit')
  assert.deepEqual(ctx.calls.filter((c) => c.method === 'POST').map((c) => c.path), ['/preview'], 'moving around sends nothing more than the one check')

  await nav.openPlace(el, 'home')
  assert.equal(posts(ctx, '/preview').length, 1)
  const sent = posts(ctx, '/preview')[0].body
  assert.deepEqual(Object.keys(sent).sort(), ['base_revision', 'settings', 'target_profile'])
  assert.equal(sent.target_profile, 'ruby')
  assert.equal(sent.base_revision, 2)
  assert.equal(sent.settings.intensity.default, 'balanced')
  assert.equal(sent.settings.follow_through.tone, 'brief')
  const saved = fx('v4/status-v4-active').settings
  assert.deepEqual(sent.settings.hours, saved.hours, 'what was not edited is sent as saved')
  assert.deepEqual(sent.settings.intensity.schedule, saved.intensity.schedule)
  assert.equal(posts(ctx, '/commit').length, 0, 'nothing is saved before Save')
})

test('an open Confirm is visible from every place and, pressed where no settings are drawn, commits exactly what was previewed', async () => {
  const { ctx, el } = await mount({ ...ALL(), '/preview': previewOk, '/commit': { ok: true, revision: 3, digest: PV.digest } })
  await nav.openPlace(el, 'schedule')
  await slide(el, 4)
  await checked()
  const confirmText = q(el, '[data-rc=savebar-result]').textContent
  assert.match(confirmText, /^Ruby checked these changes\./)
  for (const [place, sub] of EVERYWHERE) {
    await nav.openPlace(el, place, sub)
    const dlg = el.querySelectorAll('[data-rc=dock] [data-rc=savebar] [data-rc=savebar-result]')
    assert.equal(dlg.length, 1, `Ruby\u2019s result under ${place}${sub ? '/' + sub : ''}`)
    assert.equal(dlg[0].textContent, confirmText)
    assert.equal(q(el, '[data-unsaved]').textContent, mod.UNSAVED_TEXT)
  }
  assert.equal(posts(ctx, '/preview').length, 1, 'moving around does not review again')
  assert.equal(posts(ctx, '/commit').length, 0)
  await nav.openPlace(el, 'helps', 'goals')
  await click(q(el, '[data-rc=dock] [data-rc=savebar-save]'))
  const pv = posts(ctx, '/preview')[0].body
  assert.deepEqual(posts(ctx, '/commit').map((c) => c.body), [{ target_profile: 'ruby', intent: 'i'.repeat(32), base_revision: pv.base_revision, digest: PV.digest, settings: pv.settings }])
  none(q(el, '[data-rc=savebar]'), 'saved: nothing unsaved is left under Goals & routines')
  const said = [...el.querySelectorAll('.rc-msg[role=status]')].map((m) => m.textContent)
  assert.equal(said.length, 1)
  assert.match(said[0], /^Saved\./)
  assert.ok(q(el, '[data-rc=dock] .rc-msg[role=status]'), 'Saved is said in the dock, where Save was pressed, also under Goals & routines')
  await nav.openPlace(el, 'home')
  assert.equal(el.querySelectorAll('.rc-msg[role=status]').length, 0, 'read: it does not follow to the next place')
  none(q(el, '[data-rc=dock]'), 'nothing is left to show')
})

test('a clean draft: the bar is under Home, Schedule and Style (disabled), and absent under Goals & routines and Setup', async () => {
  const { el } = await mount(ALL())
  for (const place of ['home', 'schedule', 'style']) {
    await nav.openPlace(el, place)
    none(q(el, '[data-rc=dock]'), `no Save bar under ${place} while nothing is changed`)
    none(q(el, '[data-unsaved]'))
  }
  for (const [place, sub] of [['helps', 'goals'], ['helps', 'routines'], ['helps', 'prep'], ['setup', null]]) {
    await nav.openPlace(el, place, sub)
    none(q(el, '[data-rc=dock]'), `no dock under ${place}`)
  }
})

test('Revert from another place drops the draft there and everywhere', async () => {
  const { ctx, el } = await mount(ALL())
  await nav.openPlace(el, 'schedule')
  await slide(el, 0)
  await nav.openPlace(el, 'setup')
  await click(q(el, '[data-rc=dock] [data-rc=savebar-undo]'))
  none(q(el, '[data-rc=dock]'))
  await nav.openPlace(el, 'schedule')
  assert.equal(level(el), 'close')
  none(q(el, '[data-unsaved]'))
  assert.equal(ctx.calls.filter((c) => c.method === 'POST').length, 0)
})

test('a newer settings revision arriving while Setup is open withdraws the Confirm there; the draft is kept and nothing is saved', async () => {
  let st = fx('v4/status-v4-active')
  const { ctx, el } = await mount({ ...ALL(), '/state': () => state4(st), '/preview': previewOk, '/commit': { ok: true, revision: 9, digest: PV.digest } })
  await nav.openPlace(el, 'schedule')
  await slide(el, 2)
  await checked()
  await nav.openPlace(el, 'setup')
  assert.equal(q(el, '[data-rc=dock] [data-rc=savebar-save]').disabled, false)
  await poll(ctx)
  assert.equal(q(el, '[data-rc=dock] [data-rc=savebar-save]').disabled, false, 'same revision: still savable')
  st = fx('v4/status-v4-active'); st.revision = 3; st.settings.revision = 3
  await poll(ctx)
  assert.equal(q(el, '[data-rc=dock] [data-rc=savebar-save]').disabled, true, 'withdrawn')
  assert.match(q(el, '[data-rc=dock] .rc-msg[data-tone=warn]').textContent, /settings changed while you were editing\. Nothing was saved; your changes are kept/)
  assert.equal(q(el, '[data-unsaved]').textContent, mod.UNSAVED_TEXT)
  assert.equal(posts(ctx, '/commit').length, 0)
  await checked()
  assert.equal(posts(ctx, '/preview').at(-1).body.base_revision, 3)
})

// ---------------------------------------------------------------- polling and re-reads

test('one interval for the whole shell, and each place polls exactly what it draws', async () => {
  const { ctx, el } = await mount(ALL())
  // The settings are read on every place (the Save bar is on all of them and must recover anywhere); Home also reads
  // v5, because its "For you" list says how Ruby is running now.
  const want = [['home', null, ['/state', '/v5/state']], ['schedule', null, ['/state']], ['helps', 'goals', ['/state', '/v5/state']], ['helps', 'routines', ['/state', '/v5/state']],
    ['helps', 'prep', ['/missions/state', '/state']], ['style', null, ['/state', '/v5/state']], ['setup', null, ['/providers/state', '/state', '/v5/state']], ['home', null, ['/state', '/v5/state']]]
  for (const [place, sub, paths] of want) {
    await nav.openPlace(el, place, sub)
    assert.equal(ctx.running, 1, `one interval under ${place}`)
    const from = ctx.calls.length
    await poll(ctx)
    assert.deepEqual(reads(ctx, from), paths, `${place}${sub ? '/' + sub : ''}`)
  }
  assert.equal(ctx.calls.filter((c) => c.method === 'POST').length, 0)
})

test('opening Prep work and Setup re-reads at once; the settings are polled on every place, so a place change reads nothing extra', async () => {
  const { ctx, el } = await mount(ALL())
  const count = (p) => ctx.calls.filter((c) => c.path === p).length
  assert.deepEqual(['/state', '/v5/state', '/missions/state', '/providers/state'].map(count), [1, 1, 1, 1], 'one read each at the start')
  await nav.openPlace(el, 'schedule'); await nav.openPlace(el, 'style')
  assert.equal(count('/state'), 1, 'between settings places the poll is enough')
  await nav.openPlace(el, 'helps')
  assert.deepEqual(['/state', '/v5/state', '/missions/state'].map(count), [1, 1, 1], 'Goals opens on what was read')
  await nav.openSub(el, 'prep')
  assert.equal(count('/missions/state'), 2, 'Prep work re-reads Missions')
  await nav.openSub(el, 'goals'); await nav.openSub(el, 'prep')
  assert.equal(count('/missions/state'), 3, 'every time it is opened')
  await nav.openPlace(el, 'setup')
  assert.equal(count('/providers/state'), 2, 'Setup re-reads provider choices')
  assert.equal(count('/state'), 1, 'the settings need no extra read: they are polled under Goals & routines too')
  await nav.openPlace(el, 'home')
  assert.deepEqual(['/state', '/providers/state'].map(count), [1, 2])
})

test('a failed settings read after v4 was seen keeps Schedule and says so there; recovery brings the cards back', async () => {
  let fail = false
  const { ctx, el } = await mount({ ...ALL(), '/state': () => (fail ? restError(503, { ok: false, code: 'ruby_unavailable' }) : state4()) })
  await nav.openPlace(el, 'schedule')
  fail = true; await poll(ctx)
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'], 'the bar does not shrink')
  assert.equal(nav.currentPlace(el), 'schedule')
  none(q(el, '[data-rc=opts-levels]'))
  assert.match(q(el, '.rc-msg[data-tone=bad]').textContent, /not available for this profile \(503: ruby_unavailable\)/)
  await nav.openPlace(el, 'setup')
  assert.deepEqual(regions(el), ['First goal and topics', 'Is everything working', 'Ruby Connections'], 'Setup keeps what does not need the settings')
  await nav.openPlace(el, 'schedule')
  fail = false; await poll(ctx)
  assert.equal(level(el), 'close')
})

test('another profile: no bar, nothing asked of Ruby; back on Ruby the shell starts again from Home', async () => {
  const { ctx, el } = await mount(ALL())
  await nav.openPlace(el, 'helps', 'routines')
  const from = ctx.calls.length
  await act(async () => { sdk.host.state.profile.set('assistant') }); await settle()
  assert.deepEqual(nav.places(el), [])
  assert.match(el.textContent, /This window is on the \u201cassistant\u201d profile/)
  assert.equal(ctx.calls.length, from)
  assert.equal(ctx.running, 0)
  await act(async () => { sdk.host.state.profile.set('ruby') }); await settle(); await settle()
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'])
  assert.equal(nav.currentPlace(el), 'home')
  assert.equal(ctx.running, 1)
  await nav.openPlace(el, 'helps')
  assert.equal(nav.currentSub(el), 'goals', 'the remembered sub-section was reset too')
})

test('ControlsPage alone (no shell) is Home, keeps its own interval, and takes the place as a prop', async () => {
  const { ctx, el, root } = await mount({ '/state': state4() }, mod.ControlsPage)
  assert.equal(q(el, '[data-v4=true]').dataset.place, 'home')
  assert.equal(ctx.running, 1)
  await act(async () => { root.render(React.createElement(mod.ControlsPage, { ctx, place: 'schedule' })) })
  assert.deepEqual(cards(el), ['How closely', 'When is Ruby on', 'Busier or calmer times'])
  assert.equal(ctx.calls.filter((c) => c.path === '/state').length, 1, 'changing place is not a reload')
  await act(async () => { root.render(React.createElement(mod.ControlsPage, { ctx, place: 'schedule', hosted: true })) })
  assert.equal(ctx.running, 0, 'hosted: the shell polls')
})

// ---------------------------------------------------------------- shared kit

test('time helpers: 12-hour words for display only', () => {
  assert.equal(mod.t12('17:00'), '5 pm')
  assert.equal(mod.t12('09:30'), '9:30 am')
  assert.equal(mod.t12('00:00'), '12 am')
  assert.equal(mod.t12('12:00'), '12 pm')
  assert.equal(mod.t12('12:05'), '12:05 pm')
  assert.equal(mod.t12('23:59'), '11:59 pm')
  assert.equal(mod.t12('24:00'), 'midnight')
  assert.equal(mod.t12('25:00'), '25:00', 'not a time: returned as it came')
  assert.equal(mod.t12('9:30'), '9:30')
  assert.equal(mod.t12(null), 'null')
  assert.equal(mod.t12Range('09:00', '17:00'), '9 am\u20135 pm')
  assert.equal(mod.t12Range('17:00', '19:00'), '5\u20137 pm')
  assert.equal(mod.t12Range('07:30', '09:00'), '7:30\u20139 am')
  assert.equal(mod.t12Range('19:00', '24:00'), '7 pm\u2013midnight')
  assert.equal(mod.t12Range('x', '17:00'), 'x\u201317:00')
  assert.equal(mod.t12Range('08:00', '22:00'), mod.rangeText(480, 1320), 'the same words the week summary uses')
})

test('kit: switch, segmented control, pills, option cards, confirm box and dock keep their roles and report changes', async () => {
  const log = []
  function Kit() {
    const [on, setOn] = React.useState(false)
    const [seg, setSeg] = React.useState('ask')
    const [opt, setOpt] = React.useState('b')
    const [open, setOpen] = React.useState(false)
    const box = mod.useFocusOnOpen(open ? 'k1' : null)
    return React.createElement('div', { className: 'rc' },
      mod.uiSwitchRow({ checked: on, onChange: (v) => { log.push(['switch', v]); setOn(v) }, label: 'Weekdays', hint: 'Ruby is on', name: 'wk' }),
      mod.uiSwitch({ checked: true, onChange: () => log.push(['locked']), label: 'Locked', disabled: true, name: 'locked' }),
      mod.uiSegmented({ label: 'Mode', value: seg, options: [['off', 'Off'], ['ask', 'Ask me first'], ['auto', 'Automatic']], onChange: (v) => { log.push(['seg', v]); setSeg(v) }, name: 'mode' }),
      React.createElement('div', { className: 'rc-pills' }, mod.uiPill('On track', { tone: 'ok', key: 'a' }), mod.uiPill('Travel', { key: 'b', onRemove: () => log.push(['remove']) })),
      mod.uiOptionCards({ label: 'Level', value: opt, options: [{ value: 'a', title: 'Quiet', hint: 'Only the essentials' }, { value: 'b', title: 'Balanced' }, { value: 'c', title: 'Max' }],
        onChange: (v) => { log.push(['opt', v]); setOpt(v) }, name: 'level', columns: 3 }),
      React.createElement('button', { type: 'button', id: 'ask', onClick: () => setOpen(true) }, 'Ask'),
      open ? mod.uiConfirm({ label: 'Remove routine', title: 'Remove it?', lines: ['Ruby says: one', 'Ruby says: two'], confirmLabel: 'Remove', cancelLabel: 'Keep it', danger: true, tone: 'bad',
        onConfirm: () => log.push(['yes']), onCancel: () => { log.push(['no']); setOpen(false) }, boxRef: box, name: 'remove' }, React.createElement('p', { key: 'x', id: 'extra' }, 'extra')) : null,
      mod.uiDock({ 'aria-label': 'Save' }, React.createElement('span', null, 'docked')))
  }
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(Kit)) })

  const sw = q(el, '[data-rc=switch-wk]')
  assert.deepEqual([sw.tagName, sw.getAttribute('role'), sw.getAttribute('aria-checked'), sw.getAttribute('aria-label')], ['BUTTON', 'switch', 'false', 'Weekdays'])
  assert.equal(document.getElementById(sw.getAttribute('aria-describedby')).textContent, 'Ruby is on')
  assert.match(q(el, '[data-rc=switch-row-wk]').textContent, /^WeekdaysRuby is on$/)
  await click(sw)
  assert.equal(sw.getAttribute('aria-checked'), 'true')
  await click(sw)
  assert.equal(sw.getAttribute('aria-checked'), 'false')
  assert.equal(q(el, '[data-rc=switch-locked]').disabled, true)
  await click(q(el, '[data-rc=switch-locked]'))

  const segc = q(el, '[data-rc=seg-mode]')
  assert.deepEqual([segc.getAttribute('role'), segc.getAttribute('aria-label')], ['group', 'Mode'])
  assert.deepEqual([...segc.querySelectorAll('button')].map((b) => b.getAttribute('aria-pressed')), ['false', 'true', 'false'])
  await click(q(segc, '[data-value=ask]'))                               // already chosen: no change reported
  await click(q(segc, '[data-value=auto]'))
  assert.deepEqual([...segc.querySelectorAll('button')].map((b) => b.getAttribute('aria-pressed')), ['false', 'false', 'true'])

  const pills = [...el.querySelectorAll('[data-rc=pill]')]
  assert.equal(pills[0].dataset.tone, 'ok')
  assert.equal(pills[0].querySelector('button'), null)
  assert.equal(pills[1].querySelector('button').getAttribute('aria-label'), 'Remove Travel')
  await click(pills[1].querySelector('button'))

  const group = q(el, '[data-rc=opts-level]')
  assert.deepEqual([group.getAttribute('role'), group.getAttribute('aria-label')], ['radiogroup', 'Level'])
  const radios = () => [...group.querySelectorAll('[role=radio]')]
  assert.deepEqual(radios().map((b) => [b.tagName, b.getAttribute('aria-checked'), b.tabIndex]), [['BUTTON', 'false', -1], ['BUTTON', 'true', 0], ['BUTTON', 'false', -1]])
  assert.equal(radios()[0].textContent, 'QuietOnly the essentials')
  await click(radios()[0])
  assert.deepEqual(radios().map((b) => b.getAttribute('aria-checked')), ['true', 'false', 'false'])
  radios()[0].focus()
  await act(async () => { radios()[0].dispatchEvent(new window.KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })) })   // wraps to the last
  assert.deepEqual(radios().map((b) => b.getAttribute('aria-checked')), ['false', 'false', 'true'])
  assert.equal(document.activeElement, radios()[2])
  await act(async () => { radios()[2].dispatchEvent(new window.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })) })  // and round to the first
  assert.equal(document.activeElement, radios()[0])
  assert.deepEqual(radios().map((b) => b.tabIndex), [0, -1, -1], 'one tab stop: the checked card')

  none(q(el, '[data-rc=confirm-remove]'))
  await click(q(el, '#ask'))
  const box = q(el, '[data-rc=confirm-remove]')
  assert.deepEqual([box.getAttribute('role'), box.getAttribute('aria-label'), box.dataset.tone], ['group', 'Remove routine', 'bad'])
  assert.equal(document.activeElement, box, 'focus moves to the opened confirm box')
  assert.deepEqual([...box.querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent), ['Ruby says: one', 'Ruby says: two'])
  assert.ok(before(q(box, '[data-rc=confirm-lines]'), q(box, '#extra')) && before(q(box, '#extra'), q(box, '[data-rc=confirm-yes]')))
  assert.deepEqual([q(box, '[data-rc=confirm-yes]').textContent, q(box, '[data-rc=confirm-yes]').dataset.kind, q(box, '[data-rc=confirm-no]').textContent], ['Remove', 'danger', 'Keep it'])
  await click(q(box, '[data-rc=confirm-yes]'))
  await click(q(box, '[data-rc=confirm-no]'))
  none(q(el, '[data-rc=confirm-remove]'))

  const dock = q(el, '[data-rc=dock]')
  assert.ok(dock.classList.contains('rc-dock') && dock.classList.contains('rc'))
  assert.equal(dock.getAttribute('aria-label'), 'Save')
  assert.deepEqual(log, [['switch', true], ['switch', false], ['seg', 'auto'], ['remove'], ['opt', 'a'], ['opt', 'c'], ['opt', 'a'], ['yes'], ['no']])
})

test('kit: a blocked or busy confirm box cannot be confirmed', async () => {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  const hits = []
  const box = (over) => mod.uiConfirm({ label: 'Review', onConfirm: () => hits.push('yes'), onCancel: () => hits.push('no'), ...over })
  await act(async () => { root.render(React.createElement('div', { className: 'rc' }, box({ blocked: true }))) })
  assert.deepEqual([q(el, '[data-rc=confirm-yes]').disabled, q(el, '[data-rc=confirm-no]').disabled], [true, false])
  assert.deepEqual([q(el, '[data-rc=confirm-yes]').textContent, q(el, '[data-rc=confirm-no]').textContent, q(el, '[data-rc=confirm]').dataset.tone], ['Confirm', 'Cancel', 'warn'])
  await click(q(el, '[data-rc=confirm-yes]'))
  await act(async () => { root.render(React.createElement('div', { className: 'rc' }, box({ busy: true }))) })
  assert.deepEqual([q(el, '[data-rc=confirm-yes]').disabled, q(el, '[data-rc=confirm-no]').disabled], [true, true])
  await click(q(el, '[data-rc=confirm-yes]')); await click(q(el, '[data-rc=confirm-no]'))
  assert.deepEqual(hits, [])
})

test('style sheet: five tabs and the sub-bar never wrap, the kit uses host theme variables only, and the three lane markers end it', () => {
  const css = /const CSS = `([^`]*)`/.exec(SRC)[1]
  assert.equal(css.includes('${'), false, 'a plain string')
  assert.deepEqual(css.split('\n').filter((l) => /^\/\* lane:[abc] \*\/$/.test(l)), ['/* lane:a */', '/* lane:b */', '/* lane:c */'])
  for (const lane of ['a', 'b', 'c']) assert.equal(css.split(`/* lane:${lane} */`).length, 2, `one lane:${lane} marker`)
  // 390px and 900px panes: the place bar is one grid row of equal columns that may shrink, at every width.
  const rule = (sel) => { const m = css.split('\n').find((l) => l.startsWith(`${sel}{`)); assert.ok(m, `rule ${sel}`); return m.slice(sel.length) }
  assert.match(rule('.rc-shell .rc-tabs'), /display:grid;grid-auto-flow:column;grid-auto-columns:minmax\(0,1fr\)/)
  assert.doesNotMatch(rule('.rc-shell .rc-tabs'), /wrap|grid-template-columns/)
  assert.match(rule('.rc-shell .rc-subtabs'), /display:flex/)
  assert.doesNotMatch(rule('.rc-shell .rc-subtabs'), /wrap/)
  assert.match(rule('.rc-shell .rc-subtabs .rc-seg button'), /flex:1 1 0/)
  assert.match(rule('.rc-seg button'), /min-width:0/)
  assert.match(css, /@container rcpane \(max-width:610px\)\{\n\.rc-shell \.rc-tabs\{[^}]*\}\.rc-shell \.rc-tabs button\{flex-direction:column/, 'narrow panes stack icon over label')
  // The dock is ordered last in its place and sticks to the bottom of it.
  assert.match(rule('.rc-shell .rc-place'), /display:flex;flex-direction:column/)
  assert.match(rule('.rc.rc-dock'), /position:sticky;bottom:0;[^}]*order:1/)
  // No colour outside the host theme: no hex, rgb/hsl or named colour as a value (Highlight / ButtonText are the
  // forced-colours system colours the sheet already used).
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b/)
  assert.doesNotMatch(css, /\b(rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(/)
  const named = /:\s*(white|black|red|green|blue|gray|grey|orange|yellow|purple|silver|navy|teal)\b/
  assert.doesNotMatch(css, named)
  const kit = css.slice(css.indexOf('/* Five places (Beta 7).'))
  assert.ok(kit.length > 2000)
  for (const m of kit.matchAll(/(?:color|background|background-color|border-color|outline|box-shadow|border|border-top|border-left)\s*:\s*([^;}]+)/g)) {
    const v = m[1]
    if (/^(0|none|inherit|transparent)$/.test(v.trim())) continue
    assert.match(v, /var\(--(ui|rc|ink)[\w-]*|^(0|inherit|transparent|none)\b|^1px solid transparent$/, `themed value: ${m[0]}`)
  }
  for (const m of kit.matchAll(/var\(--([\w-]+)/g)) assert.match(m[1], /^(ui-|rc-|ink$)/, `known variable --${m[1]}`)
})

const feedbackPath = '/output-feedback'
const output = { kind: 'suggestion', key: 's:1', revision: 'a'.repeat(64), at: '2026-12-07T10:05:00-05:00',
  text: '<img src=x> synthetic note', state: 'confirmed', rating: null }
const firstPage = { items: [output, { ...output, kind: 'digest', key: 'd:2', text: null, state: 'unconfirmed' }], next: 'older' }
const listBody = { target_profile: 'ruby', op: 'list', before: null }

test('Feedback on Home: explicit reads only, plain text, hidden content, paging and revision-bound ratings', async () => {
  let rating = null
  const { el, ctx } = await mount({ ...ALL(), [feedbackPath]: (b) => {
    if (b.op === 'rate') { rating = b.rating; return { saved: true } }
    return !b.before ? firstPage : { items: ['brief', 'midday', 'wrap'].map((kind, i) => ({ ...output, kind, key: `r:${i + 3}`, text: kind, rating })), next: null }
  } })
  const card = q(el, 'section[aria-label="Feedback"]')
  assert.ok(card && !card.closest('details, [hidden]'), 'Feedback visible on Home')
  const calls = () => ctx.calls.filter(c => c.path === feedbackPath).map(c => { assert.equal(c.method, 'POST'); return c.body })
  await poll(ctx); assert.deepEqual(calls(), [])
  await click(byText(card, 'Review outputs'))
  assert.ok(card.textContent.includes(output.text)); none(q(card, 'img'))
  assert.match(card.textContent, /Text unavailable or private/); assert.match(card.textContent, /Delivery unconfirmed/)
  await poll(ctx); assert.deepEqual(calls(), [listBody])
  await click(byText(card, 'Older outputs'))
  assert.equal(card.querySelectorAll('article').length, 3)
  const row = () => card.querySelectorAll('article')[1]
  await click(byText(row(), 'Useful'))
  const older = { ...listBody, before: 'older' }
  const rate = { target_profile: 'ruby', op: 'rate', key: 'r:4', revision: output.revision, rating: 'useful' }
  assert.deepEqual(calls(), [listBody, older, rate, older])
  assert.equal(byText(row(), 'Useful').getAttribute('aria-pressed'), 'true')
  await click(byText(row(), 'Not useful'))
  assert.deepEqual(calls().slice(4), [{ ...rate, rating: 'not_useful' }, older])
  await click(byText(card, 'Latest outputs')); assert.ok(card.textContent.includes(output.text))
  await click(byText(card, 'Hide outputs')); assert.ok(!el.textContent.includes(output.text))
  await poll(ctx); assert.equal(calls().length, 7)
})

test('Feedback discards malformed pages and stale saves without echoing errors or retrying', async () => {
  let page = { ...firstPage, items: [{ ...output, revision: 'bad' }] }
  const { el, ctx } = await mount({ ...ALL(), [feedbackPath]: b => b.op === 'list' ? page : new Error('409: private failure') })
  await click(byText(el, 'Review outputs'))
  assert.ok(!el.textContent.includes(output.text)); none(byText(el, 'Useful'))
  page = firstPage
  await click(byText(el, 'Reload outputs')); await click(byText(el, 'Useful'))
  assert.doesNotMatch(el.textContent, /synthetic note|private failure/); none(byText(el, 'Useful'))
  assert.match(el.textContent, /could not confirm/i)
  await poll(ctx); assert.equal(posts(ctx, feedbackPath).length, 3)
})

test('Feedback never reopens from late data or refreshes after leaving during a save', async () => {
  let finish
  const pending = () => new Promise(resolve => { finish = resolve })
  const script = { ...ALL(), [feedbackPath]: pending }
  const { el, ctx } = await mount(script)
  await click(byText(el, 'Review outputs')); await click(byText(el, 'Hide outputs'))
  await act(async () => finish(firstPage)); assert.ok(!el.textContent.includes(output.text))
  script[feedbackPath] = b => b.op === 'list' ? firstPage : pending()
  await click(byText(el, 'Review outputs')); await click(byText(el, 'Useful'))
  await nav.openPlace(el, 'schedule'); await act(async () => finish({ saved: true }))
  await nav.openPlace(el, 'home'); assert.ok(!el.textContent.includes(output.text))
  assert.equal(posts(ctx, feedbackPath).length, 3)
  await act(async () => sdk.host.state.profile.set('other')); none(byText(el, 'Review outputs'))
})

test('Feedback drops a displayed row on gateway change before a rating can be sent', async () => {
  const { el, ctx } = await mount({ ...ALL(), [feedbackPath]: firstPage })
  await click(byText(el, 'Review outputs'))
  sdk.__bumpEpoch()
  await click(byText(el, 'Useful'))
  assert.ok(!el.textContent.includes(output.text)); assert.equal(posts(ctx, feedbackPath).length, 1)
})

test('Quote comparisons are read again by the one interval, only while Goals shows them', async () => {
  const { ctx, el } = await mount({ ...ALL(), '/assignments': { ok: true, items: [], scheduled: true } })
  const asked = () => ctx.calls.filter((c) => c.path === '/assignments').length
  await poll(ctx); assert.equal(asked(), 0)
  await nav.openPlace(el, 'helps', 'goals'); assert.equal(asked(), 1)
  await poll(ctx); assert.equal(asked(), 2); assert.equal(ctx.running, 1)
  await nav.openPlace(el, 'home'); await poll(ctx); assert.equal(asked(), 2)
})

test('the shell asks nothing new of the backend: only reads until something is pressed', async () => {
  const { ctx, el } = await mount(ALL())
  for (const [place, sub] of EVERYWHERE) await nav.openPlace(el, place, sub)
  await poll(ctx)
  // Beta 8: Prep work also reads Ruby's personal meeting briefs state (GET only until something is pressed).
  // Issue #40: Setup also reads the Notes block's state (GET only until something is pressed).
  // #37: Today's tasks reads Ruby's remembered undated tasks (GET only until something is pressed).
  // Quote comparisons: Goals reads the saved ones (GET only until something is pressed).
  // Goal help: Home and Routines read the "About your goals" list (GET only until something is pressed).
  // Phase 1: Style reads proactive check-in mode state (GET only until something is pressed).
  const known = ['/conversation-memory', '/adaptive-goals', '/autonomy-mode', '/checkin-mode', '/research-mode', '/triage-mode', '/goal-notes', '/state', '/v5/state', '/missions/state', '/providers/state', '/notices', '/practice', '/proactive/state', '/ticktick', '/prep/state', '/collectors-setup', '/notes-setup', '/dayplan/picks', '/work-channels', '/calendar/state', '/relay', '/assignments', '/spaces/status']
  assert.deepEqual([...new Set(ctx.calls.map((c) => `${c.method} ${c.path}`))].filter((x) => !known.map((p) => `GET ${p}`).includes(x)), [])
  assert.match(SRC, /'\/state'/)
  const paths = [...new Set([...SRC.matchAll(/ctx\.rest\((?:'([^']+)'|`([^`]+)`)/g)].map((m) => m[1] || m[2]))].sort()
  assert.deepEqual(paths, ['/${kind}/commit', '/${kind}/preview', '/adaptive-goals', '/assignments', '/autonomy-mode', '/calendar/commit', '/calendar/preview', '/calendar/state', '/checkin-mode', '/collectors-setup', '/commit', '/control', '/control/intent', '/conversation-memory', '/conversation-memory/confirm', '/conversation-memory/preview', '/conversations/save', '/conversations/state', '/dayplan/picks', '/goal-notes', '/goals/check', '/goals/commit', '/goals/preview', '/goals/show', '/missions/commit', '/missions/intent',
    '/missions/state', '/notes-setup', '/notices', '/output-feedback', '/practice', '/prep/offers', '/prep/review', '/prep/state', '/preview', '/proactive/commit', '/proactive/intent', '/proactive/state', '/providers/commit', '/providers/intent', '/providers/state', '/relay', '/research-mode', '/spaces/request', '/spaces/status', '/state', '/ticktick', '/triage-mode', '/v5/state', '/work-channels'])
})

// ---- merge wiring (parent): Home's "For you" list and its links come from what the other places already read ----
test('forYouItems: prep work ready, then the Setup verdict; nothing for a section Ruby did not report', () => {
  const act5 = fx('v5/status').activity
  assert.deepEqual(mod.forYouItems({}), [])
  assert.deepEqual(mod.forYouItems({ ready: 0, activity: null }), [])
  const one = mod.forYouItems({ ready: 1 })
  assert.deepEqual(one.map((x) => [x.key, x.tone, x.tag, x.text, x.actionLabel]), [['prep', 'ok', 'Ready', 'Something Ruby prepared is ready to read.', 'Open']])
  assert.equal(one[0].onAction, null, 'no link without a way to go there')
  assert.equal(mod.forYouItems({ ready: 3 })[0].text, '3 things Ruby prepared are ready to read.')
  const night = mod.forYouItems({ night: 1, activity: act5 })
  assert.deepEqual([night[0].key, night[0].tone, night[0].tag, night[0].text, night[0].actionLabel], ['night', null, 'To review', 'Ruby has 1 overnight idea for you to review.', 'Review'])
  const went = []
  const both = mod.forYouItems({ ready: 2, activity: act5, go: (p, s) => went.push([p, s]) })
  assert.deepEqual(both.map((x) => x.key), ['prep', 'health'])
  both[0].onAction(); both[1].onAction()
  assert.deepEqual(went, [['helps', 'prep'], ['setup', undefined]])
  // The health line is the verdict Setup shows, in the same three cases.
  const verdict = mod.healthVerdict(act5, mod.healthLines(act5))
  const want = { ok: ['ok', 'All good'], bad: ['bad', 'Needs a look'], none: [null, 'Not sure'] }[verdict.tone]
  assert.deepEqual([both[1].tone, both[1].tag], want)
  const bad = mod.forYouItems({ activity: { ...clone(act5), alerts: 2 } })[0]
  assert.deepEqual([bad.tone, bad.tag, bad.actionLabel], ['bad', 'Needs a look', 'See what'])
  assert.equal(mod.forYouItems({ activity: { ...clone(act5), alerts: 2 } }).some((x) => /all good/i.test(x.tag + x.text)), false)
})

test('Home: "For you" and "Change schedule" are wired by the shell and take you to the right place', async () => {
  const ready = { id: 'm-2', state: 'complete', kind: 'deadline' }
  const script = { ...ALL(), '/missions/state': missions({ enabled: true, missions: [ready] }) }
  const { el } = await mount(script)
  const count = mod.missionReadyCount(missions({ enabled: true, missions: [ready] }).missions)
  const card = q(el, '[data-rc=for-you]')
  assert.ok(card, 'the card is shown: Ruby reported how it is running')
  const keys = [...card.querySelectorAll('li')].map((li) => li.getAttribute('data-key'))
  assert.equal(count, 1, 'the fixture has one piece of prep work ready to read')
  assert.deepEqual(keys, ['prep', 'health'])
  await click(q(card, 'li[data-key=health] button'))
  assert.equal(nav.currentPlace(el), 'setup')
  await nav.openPlace(el, 'home')
  if (count) {
    await click(q(el, '[data-rc=for-you] li[data-key=prep] button'))
    assert.deepEqual([nav.currentPlace(el), nav.currentSub(el)], ['helps', 'prep'])
    await nav.openPlace(el, 'home')
  }
  await click(q(el, '[data-rc=go-schedule]'))
  assert.equal(nav.currentPlace(el), 'schedule')
})

test('Home with settings only (no Goals, no Prep work, no Setup): no "For you" card, the schedule link still works', async () => {
  const { el } = await mount({ '/state': state4(), '/v5/state': v5off })
  assert.equal(q(el, '[data-rc=for-you]'), null)
  await click(q(el, '[data-rc=go-schedule]'))
  assert.equal(nav.currentPlace(el), 'schedule')
})

test('tabs: arrow keys, Home and End move between places and sub-sections; only the selected tab is in the Tab order', async () => {
  const { el } = await mount({ ...ALL() })
  const key = async (node, k) => { await act(async () => { node.dispatchEvent(new window.KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })) }); await settle() }
  const tabIdx = () => nav.places(el).map((id) => nav.placeTab(el, id).tabIndex)
  assert.deepEqual(tabIdx(), [0, -1, -1, -1, -1])
  nav.placeTab(el, 'home').focus()
  await key(nav.placeTab(el, 'home'), 'ArrowRight')
  assert.equal(nav.currentPlace(el), 'schedule')
  assert.equal(document.activeElement, nav.placeTab(el, 'schedule'), 'focus follows the selection')
  assert.deepEqual(tabIdx(), [-1, 0, -1, -1, -1])
  await key(nav.placeTab(el, 'schedule'), 'End')
  assert.equal(nav.currentPlace(el), 'setup')
  await key(nav.placeTab(el, 'setup'), 'ArrowRight')
  assert.equal(nav.currentPlace(el), 'home', 'wraps')
  await key(nav.placeTab(el, 'home'), 'ArrowLeft')
  assert.equal(nav.currentPlace(el), 'setup')
  await key(nav.placeTab(el, 'setup'), 'Home')
  assert.equal(nav.currentPlace(el), 'home')
  await key(nav.placeTab(el, 'home'), 'a')
  assert.equal(nav.currentPlace(el), 'home', 'other keys do nothing')
  await nav.openPlace(el, 'helps')
  nav.subTab(el, 'goals').focus()
  await key(nav.subTab(el, 'goals'), 'ArrowRight')
  assert.equal(nav.currentSub(el), 'routines')
  assert.equal(document.activeElement, nav.subTab(el, 'routines'))
  assert.equal(nav.currentPlace(el), 'helps', 'a key in the sub-bar does not move the place')
})

test('Goals & routines and Setup open with a heading; Home, Schedule and Style keep their own', async () => {
  const { el } = await mount({ ...ALL() })
  const head = () => { const h = q(el, '[data-rc=place-head]'); return h ? [h.querySelector('h1').textContent, h.querySelector('p').textContent] : null }
  assert.equal(head(), null, 'Home opens with the status card')
  await nav.openPlace(el, 'schedule'); assert.equal(head(), null)
  await nav.openPlace(el, 'style'); assert.equal(head(), null)
  await nav.openPlace(el, 'helps'); assert.deepEqual(head(), mod.PLACE_HEAD.helps)
  assert.equal(head()[0], 'What Ruby helps with')
  await nav.openPlace(el, 'setup'); assert.deepEqual(head(), mod.PLACE_HEAD.setup)
  assert.equal(el.querySelectorAll('h1').length, 1, 'one page heading')
})
