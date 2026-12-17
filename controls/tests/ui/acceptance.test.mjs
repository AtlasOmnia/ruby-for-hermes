// Ruby Controls 0.4.1 — Phase A "How it's going" card (read only) in jsdom with the host Desktop's own React.
// status-v4-acceptance.json is REAL output of the Ruby Phase A candidate entry (scripts/make_ui_fixture_acceptance.py);
// the other v4 fixtures come from an earlier Ruby, which reports no acceptance (the card is then absent).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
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
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const fx3 = (n) => read(new URL(`./fixtures/v3/${n}.json`, import.meta.url))
const DESC4 = fx4('describe')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state4 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.4.0', contract: 'ruby-controls/v4',
  contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status: fx4(status) })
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
async function flush() { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }


const card = (el) => q(el, 'section[aria-label="How it\u2019s going"]')

test('acceptance fixture is real Phase A Ruby output', () => {
  const st = fx4('status-v4-acceptance')
  assert.equal(st.acceptance.schema, 'ruby-acceptance/v1')
  assert.equal(st.acceptance.nudges, 5)
})

test('plain acceptance sentence from Ruby\u2019s own summary, no rate below 10', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v4-acceptance') }))
  try {
    const c = card(el)
    assert.ok(c, 'card present')
    assert.equal(q(c, '[data-acceptance="summary"]').textContent, 'Last 7 days: 5 nudges, 2 useful, 1 acted on, 2 no response')
    assert.match(c.textContent, /Not enough yet for a rate/)
    assert.doesNotMatch(c.textContent, /%/)
    assert.equal(q(c, '[data-acceptance="rhythm"]').textContent, 'Daily messages: 3 sent, 1 useful, 2 no response')
    assert.equal(c.querySelectorAll('button, input, select').length, 0)   // read only
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('no card when Ruby reports no acceptance (installed Ruby before Phase A)', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v4-active') }))
  try { assert.equal(card(el), null) } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('How it\u2019s going without data: plain lines, never "Unknown (code)"; the code is inside a closed Technical details', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  for (const [code, line] of [['no_store', 'Nothing to show yet.'], ['store_unreadable', 'Ruby could not read this just now.']]) {
    const st = fx4('status-v4-active')
    st.acceptance = { ok: false, code }
    const { el, root } = await mount(makeCtx({ '/state': { ok: true, plugin: 'ruby-controls', version: '0.4.1', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status: st } }))
    try {
      const c = card(el)
      assert.equal(q(c, '[data-acceptance="summary"]').textContent, line)
      const det = q(c, 'details')
      assert.equal(det.open, false)
      assert.equal(q(det, 'summary').textContent, 'Technical details')
      assert.ok(det.textContent.includes(code))
      assert.ok(!c.textContent.replace(det.textContent, '').includes(code) && !/Unknown/.test(c.textContent), `${code}: no code and no "Unknown" on the card itself`)
    } finally { await act(async () => root.unmount()); Date.now = realNow }
  }
})

test('acceptanceText: rates from 10; errors and bad shapes are plain lines with the code kept apart', () => {
  const base = fx4('status-v4-acceptance').acceptance
  const ten = { ...base, nudges: 12, closed: 10, enough: true,
    counts: { ...base.counts, useful: 3, acted: 1, edited: 1, dismissed: 1, ignored: 4, pending: 2 },
    rates: { accepted_pct: 50, false_alarm_min_pct: 10, false_alarm_max_pct: 50 } }
  const t = mod.acceptanceText(ten)
  assert.equal(t.summary, 'Last 7 days: 12 nudges, 3 useful, 2 acted on, 1 didn\u2019t help, 4 no response, 2 still open')
  assert.equal(t.rate, 'Helped or acted on: 50% \u00b7 didn\u2019t help: 10\u201350% (no response counted as not helping at the top end)')
  assert.deepEqual(mod.acceptanceText({ ok: false, code: 'store_schema' }), { summary: 'Ruby could not read this just now.', rate: null, rhythm: null, code: 'store_schema' })
  assert.deepEqual(mod.acceptanceText({ ok: false, code: 'store_unreadable' }), { summary: 'Ruby could not read this just now.', rate: null, rhythm: null, code: 'store_unreadable' })
  assert.deepEqual(mod.acceptanceText({ ok: false, code: 'no_store' }), { summary: 'Nothing to show yet.', rate: null, rhythm: null, code: 'no_store' })
  assert.deepEqual(mod.acceptanceText({ ok: false }), { summary: 'Ruby could not read this just now.', rate: null, rhythm: null, code: 'not_reported' })
  assert.deepEqual(mod.acceptanceText({ ok: true, schema: 'other/v9' }), { summary: 'Ruby could not read this just now.', rate: null, rhythm: null, code: 'invalid_summary' })
  assert.equal(mod.acceptanceText({ ...base, nudges: 0, closed: 0, counts: Object.fromEntries(Object.keys(base.counts).map((k) => [k, 0])) }).summary, 'Last 7 days: no nudges sent')
  assert.equal(mod.acceptanceText(undefined), null)
})
