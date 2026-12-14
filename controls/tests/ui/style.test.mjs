// Check-in style (follow_through.check_in_style) on the v4 page: Today > Advanced > Follow-through style, beside Tone.
// jsdom + the host Desktop's own React, plugin.js unmodified. Fixtures in tests/ui/fixtures/style are REAL outputs of
// the Ruby entry from this core (scripts/make_ui_fixtures_style.sh). The older v4 fixtures (no check_in_styles in the
// description) prove an older Ruby gets no new control and the request is unchanged.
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

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const fx = (n) => read(new URL(`./fixtures/style/${n}.json`, import.meta.url))
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const DESC = fx('describe')
const DESC_OLD = fx4('describe')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const stateOf = (status, desc = DESC) => ({ ok: true, plugin: 'ruby-controls', version: '0.4.0', contract: 'ruby-controls/v4',
  contract_sha256: desc.contract_sha256, scope: SCOPE, describe: desc, status })
const realNow = Date.now
const atClock = (iso) => { const ms = Date.parse(iso); Date.now = () => ms }

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body })
      const h = script[path]
      const r = typeof h === 'function' ? await h(opts.body, calls) : h
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return JSON.parse(JSON.stringify(r))
    }
  }
  return ctx
}
async function mount(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsPage, { ctx })) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  return { el, root }
}
const q = (el, s) => el.querySelector(s)
const byText = (el, t) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }) }
async function choose(el, name, value) {
  await act(async () => {
    const s = q(el, `select[name="${name}"]`)
    s.value = value
    s.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
}

test('fixtures are real Ruby output with the three styles', () => {
  assert.match(readFileSync(new URL('./fixtures/style/SOURCE.txt', import.meta.url), 'utf8'), /describe contract ruby-controls\/v4/)
  assert.ok(mod.isV4(DESC))
  assert.deepEqual(DESC.check_in_styles, ['adaptive', 'conversational', 'quick_replies'])
  assert.equal(DESC.check_in_style_default, 'adaptive')            // Ruby's approved default for an absent style
  assert.equal(DESC.contract_sha256, DESC_OLD.contract_sha256)      // same pinned v4 contract handshake
  assert.deepEqual(fx('save-field-drop'), { ok: false, code: 'field_drop', field: 'check_in_style' })
  assert.deepEqual(fx('preview-invalid'), { ok: false, code: 'invalid:check_in_style' })
})

test('Advanced > Follow-through style: Check-ins sits right after Tone; an older file shows the default (Adaptive)', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': stateOf(fx('status-absent')) }))
  try {
    const adv = q(el, 'details.rc-adv')
    assert.equal(q(adv, 'summary').textContent, 'Advanced')
    const sec = q(adv, 'section[aria-label="Follow-through style"]')
    assert.ok(sec)
    const selects = [...sec.querySelectorAll('select')].map((s) => s.name)
    assert.deepEqual(selects.slice(0, 2), ['tone', 'check-in-style'])
    const s = q(sec, 'select[name="check-in-style"]')
    assert.equal(s.value, 'adaptive')
    assert.equal(q(sec, 'label[for="rc-check-in-style"]').textContent.trim(), 'Check-ins')
    assert.equal(s.id, 'rc-check-in-style')
    assert.deepEqual([...s.options].map((o) => o.value), ['adaptive', 'conversational', 'quick_replies'])
    assert.match([...s.options][0].textContent, /^Adaptive/)
    assert.match([...s.options][2].textContent, /done \u00b7 \+30 \u00b7 later \u00b7 skip/)
    assert.match(q(sec, '[data-check-in-note]').textContent, /work in every style\. Wording only/)
    assert.equal(q(sec, 'select[name="tone"]').value, 'gentle')
    assert.ok(byText(el, 'Review changes').disabled)                  // nothing changed yet
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('an older file: editing only Tone keeps the style absent (Ruby resolves it to Adaptive), no key is filled in', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const ctx = makeCtx({ '/state': stateOf(fx('status-absent')),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: 'd'.repeat(64), normalized: {}, effects: {}, base_revision: 1 }) })
  const { el, root } = await mount(ctx)
  try {
    await choose(el, 'tone', 'brief')
    await click(byText(el, 'Review changes'))
    const ft = ctx.calls.find((c) => c.path === '/preview').body.settings.follow_through
    assert.equal(ft.tone, 'brief')
    assert.equal('check_in_style' in ft, false)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('choose Conversational -> Ruby previews it -> Confirm sends the previewed digest -> status shows it', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx('preview-conversational')
  const sv = fx('save-conversational')
  let after = false
  const ctx = makeCtx({ '/state': () => stateOf(fx(after ? 'status-conversational' : 'status-absent')),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 1 }),
    '/commit': () => { after = true; return sv } })
  const { el, root } = await mount(ctx)
  try {
    await choose(el, 'check-in-style', 'conversational')
    await click(byText(el, 'Review changes'))
    const sent = ctx.calls.find((c) => c.path === '/preview').body
    assert.equal(sent.base_revision, 1)
    assert.equal(sent.settings.schema, 'ruby-controls/v4')
    assert.equal(sent.settings.follow_through.check_in_style, 'conversational')
    assert.equal(sent.settings.follow_through.tone, 'gentle')         // the neighbour is kept
    assert.deepEqual(sent.settings.follow_through, pv.normalized.follow_through)   // same doc Ruby digested
    const dlg = q(el, '[role=alertdialog]')
    assert.match(dlg.textContent, /Check-ins: Conversational\./)
    assert.match(dlg.textContent, /Permissions change: no\./)
    assert.equal(ctx.calls.filter((c) => c.path === '/commit').length, 0)   // nothing saved before Confirm
    await click(byText(el, 'Confirm'))
    const c = ctx.calls.find((x) => x.path === '/commit').body
    assert.equal(c.digest, pv.digest)
    assert.equal(c.intent, 'i'.repeat(32))
    assert.match(el.textContent, new RegExp(`Saved rev ${sv.revision}`))
    await act(async () => { await ctx.poll() })
    await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
    assert.equal(q(el, 'select[name="check-in-style"]').value, 'conversational')   // round trip from Ruby's status
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('a v3 file with a style: the upgrade Ruby offers keeps it and the page shows it', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const st = fx('status-v3-quick')
  const up = fx('preview-v3-upgrade')
  assert.equal(up.effects.check_in_style, 'quick_replies')
  assert.equal(st.v4_upgrade.follow_through.check_in_style, 'quick_replies')
  const ctx = makeCtx({ '/state': stateOf(st),
    '/preview': () => ({ ok: true, intent: 'u'.repeat(32), digest: up.digest, normalized: up.normalized, effects: up.effects, base_revision: 1 }) })
  const { el, root } = await mount(ctx)
  try {
    assert.equal(q(el, 'select[name="check-in-style"]').value, 'quick_replies')
    await click(byText(el, 'Review changes'))
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.equal(sent.follow_through.check_in_style, 'quick_replies')
    assert.equal(sent.follow_through.tone, 'default')
    assert.match(q(el, '[role=alertdialog]').textContent, /Check-ins: Quick replies\./)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test("Ruby's refusals show their fixed code and plain words; nothing is committed", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  for (const [name, re] of [['preview-invalid', /Not saved: invalid:check_in_style \u2014 Ruby does not know that check-in style/],
    ['save-field-drop', /Not saved: field_drop \u2014 this page would drop your saved check-in style/]]) {
    const r = fx(name)
    const ctx = makeCtx({ '/state': stateOf(fx('status-conversational')), '/preview': new Error(`400: ${JSON.stringify(r)}`) })
    const { el, root } = await mount(ctx)
    try {
      await choose(el, 'check-in-style', 'adaptive')
      await click(byText(el, 'Review changes'))
      assert.match(el.textContent, re)
      assert.equal(ctx.calls.filter((x) => x.path === '/commit').length, 0)
    } finally { await act(async () => root.unmount()) }
  }
  Date.now = realNow
})

test('an older Ruby (no check_in_styles in its description) gets no new control and an unchanged request', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': stateOf(fx4('status-v4-before'), DESC_OLD),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }) })
  const { el, root } = await mount(ctx)
  try {
    assert.equal(q(el, 'select[name="check-in-style"]'), null)
    assert.equal(q(el, '[data-check-in-note]'), null)
    assert.ok(q(el, 'select[name="tone"]'))
    await choose(el, 'tone', 'brief')
    await click(byText(el, 'Review changes'))
    const ft = ctx.calls.find((c) => c.path === '/preview').body.settings.follow_through
    assert.equal('check_in_style' in ft, false)
    assert.doesNotMatch(q(el, '[role=alertdialog]').textContent, /Check-ins:/)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('helpers: label, default and value resolution', () => {
  assert.deepEqual(Object.keys(mod.CHECK_IN_STYLE_LABEL), ['adaptive', 'conversational', 'quick_replies'])
  assert.equal(mod.checkInStyleOf({}, DESC), 'adaptive')                     // absent: Ruby's described default
  assert.equal(mod.checkInStyleOf({ check_in_style: 'quick_replies' }, DESC), 'quick_replies')
  assert.equal(mod.checkInStyleOf(null, null), 'quick_replies')              // no description: legacy fail-safe
  assert.equal(mod.checkInStyleOf({}, { check_in_styles: ['adaptive'] }), 'quick_replies')
  assert.equal(mod.v4SettingsFromDraft({ intensity: {}, hours: {}, follow: { check_in_style: 'conversational' } }).follow_through.check_in_style, 'conversational')
})
