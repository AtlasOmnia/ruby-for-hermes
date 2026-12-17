// Ruby Controls · control7: where the model permission is granted. The Choices tab shows the permission state of a
// chosen model and, when Ruby has none for that route, the exact owner command that previews and grants it. The page
// itself never grants it and sends nothing for it. jsdom with the host Desktop's own React; invented data only.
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
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC4 = fx4('describe')
const state4 = { ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256,
  scope: SCOPE, describe: DESC4, status: fx4('status-v4-after') }
const OPT = [{ key: 'on-device', features: ['chat'], location: 'local', provider: 'custom', endpoint: 'http://127.0.0.1:8181/v1' }]
const row = (over = {}) => ({ selected: null, state: 'off', changed: [], options: [], ...over })
let fpn = 0
const view = (perm) => ({ ok: true, host: 'supplied', legacy: { tasks: [], model: 'hermes' }, model_permission: perm,
  roles: { tasks: row(), messages: row(), model: row({ selected: 'on-device', state: 'selected', options: OPT }) },
  fingerprint: (fpn++).toString(16).padStart(64, '0') })
const pstate = (p) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, providers: p })

function makeCtx(script) {
  const calls = []
  return { source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: () => () => {}, setTimeout: (f, ms) => { const t = setTimeout(f, ms); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET' })
      const r = script[path]
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return JSON.parse(JSON.stringify(r))
    } }
}
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function open(perm) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } },
    '/providers/state': pstate(view(perm)) })
  const el = document.createElement('div')
  document.body.appendChild(el)
  await act(async () => { createRoot(el).render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'setup')
  return { ctx, card: el.querySelector('[data-rc="provider-model"]') }
}

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

test('a chosen model without its permission names the exact owner command that previews and grants it', async () => {
  for (const perm of ['missing', 'stale', 'outdated', 'other_route']) {
    document.body.innerHTML = ''
    const { ctx, card } = await open(perm)
    const how = card.querySelector('[data-rc="model-permission-how"]')
    assert.ok(how, perm)
    // controls11: the option is --label (kept in Ruby); --auth-profile is only Ruby's old alias and is not shown.
    assert.match(how.textContent, /rubyctl\.py providers permit model on-device --label \u2026 --model \u2026 --scope judge --daily-requests \u2026 --daily-tokens \u2026\u201d/)
    assert.doesNotMatch(how.textContent, /--auth-profile|--daily-cost-usd/, 'a local route has no cost flags')
    assert.match(how.textContent, /--label is your own name for this permission, kept in Ruby; it is not a Hermes auth profile and is not sent\./)
    assert.match(how.textContent, /exact data-sharing and cost disclosure, naming the provider and endpoint, and a code, and grants nothing until you repeat it with that code\. This page does not grant it\./)
    assert.doesNotMatch(card.textContent, /Ruby may use/)
    const pill = card.querySelector('[data-rc="provider-state"]')
    assert.deepEqual([pill.textContent, pill.dataset.tone], ['Chosen', 'warn'], 'not named as in use')
    assert.deepEqual(ctx.calls.filter((c) => c.method !== 'GET'), [], 'nothing is sent for the permission')
  }
})

test('granted, unverified and unreadable states show no grant instructions', async () => {
  for (const perm of ['granted', 'unverified', 'unreadable', null]) {
    document.body.innerHTML = ''
    const { card } = await open(perm)
    assert.equal(card.querySelector('[data-rc="model-permission-how"]'), null, String(perm))
  }
  assert.equal(mod.providerGrantHow('on-device', 'granted'), null)
  assert.match(mod.providerGrantHow('on-device', 'missing'), /permit model on-device /)
  assert.match(mod.providerGrantHow('hermes-cloud', 'outdated', true), /--daily-tokens \u2026 --daily-cost-usd \u2026 --reserve-usd \u2026\u201d/)
})

test('a permission from before provider and endpoint binding is outdated, never active', async () => {
  const { card } = await open('outdated')
  const note = card.querySelector('[data-rc="model-permission"]')
  assert.equal(note.dataset.tone, 'warn')
  assert.match(note.textContent, /now names the provider and endpoint, and the one you gave earlier does not\. Review the new disclosure and confirm it again outside this page; Ruby uses no model until then\./)
  assert.doesNotMatch(card.textContent, /Ruby may use|permission: granted/)
  assert.equal(card.querySelector('[data-rc="provider-state"]').textContent, 'Chosen', 'not named as in use')
})
