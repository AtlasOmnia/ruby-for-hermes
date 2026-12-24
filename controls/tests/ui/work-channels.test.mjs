// Optional full-text/private work-channel journey. Invented backend answers only.
import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'
const dom = new JSDOM('<!doctype html><html><body></body></html>', { pretendToBeVisual: true })
globalThis.window = dom.window
globalThis.document = dom.window.document
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true })
globalThis.HTMLElement = dom.window.HTMLElement
globalThis.Node = dom.window.Node
globalThis.IS_REACT_ACT_ENVIRONMENT = true
const React = await import('react')
const { createRoot } = await import('react-dom/client')
const { WorkChannelsSection } = await import('../../desktop/plugin.js')
const { act } = React
const settle = async () => { await act(async () => { await new Promise(r => setTimeout(r, 0)) }) }
const click = async n => { await act(async () => n.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))); await settle() }
const option = { platform: 'discord', destination: '34567', choice: 'a'.repeat(64), confirmation: 'b'.repeat(64),
  disclosure: 'Work text passes through discord. Your employer may have rules about using this service.', work_enabled: false, replies: false }

// The backend's two reads: GET = what is saved on this computer (no options, nothing contacted); POST check = fresh
// service and membership reads with the options.
const backend = state => async (path, opts = {}) => {
  assert.equal(path, '/work-channels')
  const view = checked => ({ ok: true, contract: 'ruby-work-channels/v1', revision: 1, checked,
    options: checked ? [{ ...option, work_enabled: state.enabled }] : [],
    personal: state.selected ? { platform: 'discord', destination: '34567', current: true } : null,
    work: state.enabled ? { platform: 'discord', destination: '34567', current: true } : null, unavailable: [], held: false })
  if (opts.method === 'POST') {
    state.calls.push(opts.body)
    assert.equal(opts.body.target_profile, 'ruby')
    if (state.fail) throw new Error('timeout')
    if (opts.body.op === 'check') { state.checks += 1; return view(true) }
    if (opts.body.op === 'select') state.selected = true
    if (opts.body.op === 'work_on') state.enabled = true
    if (opts.body.op === 'work_off') state.enabled = false
    return { ok: true, saved: true }
  }
  state.gets += 1
  return view(false)
}

test('channel selection and explicit work confirmation; off takes one press; unknown is not success', async () => {
  assert.equal(typeof WorkChannelsSection, 'function', 'missing Controls channel card')
  const state = { selected: false, enabled: false, fail: false, calls: [], checks: 0, gets: 0 }
  const ctx = { rest: backend(state) }
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(WorkChannelsSection, { ctx })))
  await settle()
  const q = key => el.querySelector(`[data-rc="work-${key}"]`)
  const pick = async () => { await act(async () => { q('pick').value = option.choice; q('pick').dispatchEvent(new window.Event('change', { bubbles: true })) }) }
  assert.equal(q('pick'), null, 'nothing to choose before Check my channels')
  await click(q('check'))
  assert.deepEqual(state.calls, [{ target_profile: 'ruby', op: 'check' }])
  await pick()
  await click(q('select'))
  assert.equal(state.calls.length, 1)
  assert.match(q('confirm').textContent, /discord.*34567/)
  await click(q('confirm-yes'))
  assert.equal(state.calls[1].op, 'select')
  assert.match(el.textContent, /Personal messages: discord/)
  await click(q('check')); await pick()
  await click(q('on'))
  assert.equal(state.calls.length, 3)
  assert.match(q('confirm').textContent, /Work text passes through discord.*employer/)
  await click(q('confirm-yes'))
  assert.deepEqual(state.calls.at(-1), { target_profile: 'ruby', op: 'work_on', choice: option.choice, confirmation: option.confirmation })
  assert.match(el.textContent, /Work messages: discord/)
  await click(q('off'))
  assert.equal(state.calls.at(-1).op, 'work_off')
  assert.equal(q('confirm'), null)
  await click(q('check')); await pick()
  state.fail = true
  await click(q('on')); await click(q('confirm-yes'))
  assert.match(el.textContent, /could not confirm/)
  await act(async () => root.unmount())
})

test('opening the card and the page polls ask no service: only the saved state is read until Check my channels', async () => {
  const state = { selected: true, enabled: false, fail: false, calls: [], checks: 0, gets: 0 }
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  let ctx = { rest: backend(state) }
  await act(async () => root.render(React.createElement(WorkChannelsSection, { ctx })))
  await settle()
  for (let i = 0; i < 3; i++) {   // the page's polls re-render the card (a new ctx object each time)
    ctx = { rest: backend(state) }
    await act(async () => root.render(React.createElement(WorkChannelsSection, { ctx })))
    await settle()
  }
  assert.equal(state.checks, 0)
  assert.deepEqual(state.calls, [])
  assert.ok(state.gets >= 1)
  assert.match(el.textContent, /Personal messages: discord · 34567/)
  assert.match(el.querySelector('[data-rc="work-not-checked"]').textContent, /has not asked Telegram, Discord or Matrix/)
  await click(el.querySelector('[data-rc="work-check"]'))
  assert.equal(state.checks, 1)
  assert.equal(el.querySelector('[data-rc="work-not-checked"]'), null)
  await act(async () => root.unmount())
})

test('older Ruby hides the optional card without breaking Setup', async () => {
  assert.equal(typeof WorkChannelsSection, 'function')
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(WorkChannelsSection, { ctx: { rest: async () => { throw new Error('404') } } })))
  await settle()
  assert.equal(el.textContent, '')
  await act(async () => root.unmount())
})

test('a separate full-text choice is not described as alerts-only', async () => {
  const { NoticesSection } = await import('../../desktop/plugin.js')
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  const ctx = { rest: async path => ({ state: 'active', selected: 'discord',
    options: [{ platform: 'discord', code: 'a'.repeat(64) }], revision: 'b'.repeat(64) }) }
  await act(async () => root.render(React.createElement(NoticesSection, { ctx, fullText: true })))
  await settle()
  assert.match(el.textContent, /separate full-text destination can carry supported daily messages/)
  assert.doesNotMatch(el.querySelector('[data-rc="notices-explain"]').textContent, /no other messages/)
  await act(async () => root.unmount())
})
