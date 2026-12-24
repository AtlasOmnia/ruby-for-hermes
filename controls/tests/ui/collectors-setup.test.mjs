import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'
const dom = new JSDOM('<!doctype html><html><body></body></html>', { pretendToBeVisual: true })
globalThis.window = dom.window; globalThis.document = dom.window.document
globalThis.HTMLElement = dom.window.HTMLElement
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true })
const React = await import('react')
const { createRoot } = await import('react-dom/client')
const mod = await import('../../desktop/plugin.js')
const { act } = React
const initial = () => ({ contract: 'ruby-collectors-setup/v1', revision: 'a'.repeat(64), weather: { enabled: false, lat: null, lon: null, city: '', temperature_unit: 'fahrenheit' }, bills: { enabled: false, path: '' } })
async function mount(rest) {
  assert.equal(typeof mod.CollectorsSetupSection, 'function', 'weather/bills Setup panel missing')
  const el = document.createElement('div'); document.body.append(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.CollectorsSetupSection, { ctx: { rest } })) })
  return { el, close: async () => { await act(async () => root.unmount()); el.remove() } }
}
const button = (el, text) => [...el.querySelectorAll('button')].find(b => b.textContent === text)
async function type(el, value) {
  await act(async () => { Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, 'value').set.call(el, value); el.dispatchEvent(new dom.window.Event('input', { bubbles: true })) })
}
async function click(el) { await act(async () => el.click()) }

test('explicit search, same-name choice, Celsius save, no automatic enable', async () => {
  const calls = []; let state = initial()
  const { el, close } = await mount(async (path, opts) => {
    calls.push([path, opts?.body])
    if (!opts) return state
    if (opts.body.op === 'search') return { contract: state.contract, places: [{ label: 'Exampleton, North', lat: 10, lon: 20 }, { label: 'Exampleton, South', lat: 30, lon: 40 }] }
    state = { ...state, revision: 'b'.repeat(64), weather: { ...opts.body } }; return state
  })
  try {
    assert.equal(calls.length, 1)
    await type(el.querySelector('input'), 'Exampleton')
    assert.equal(calls.length, 1)
    await click(button(el, 'Search cities'))
    assert.equal(calls.length, 2)
    assert.equal(button(el, 'Save weather').disabled, true)
    await click(el.querySelectorAll('input[type=radio]')[1])
    await act(async () => { const s = el.querySelector('select'); s.value = 'celsius'; s.dispatchEvent(new dom.window.Event('change', { bubbles: true })) })
    await click(button(el, 'Save weather'))
    assert.deepEqual(calls[2][1], { target_profile: 'ruby', op: 'weather', revision: 'a'.repeat(64), lat: 30, lon: 40, city: 'Exampleton, South', temperature_unit: 'celsius', enabled: false })
    assert.match(el.textContent, /Saved/)
  } finally { await close() }
})

test('invalid bills gives clear refusal and old core is unavailable, not Off', async () => {
  const { el, close } = await mount(async (p, opts) => !opts ? initial() : { ok: false, code: 'collectors_invalid', message: 'Bills file does not exist or is not a regular file.' })
  try {
    await type([...el.querySelectorAll('input')].find(i => i.parentNode.textContent === 'Bills file path'), '/fictional/bills.md')
    await click(button(el, 'Save bills'))
    assert.match(el.textContent, /Bills file does not exist/)
  } finally { await close() }
  const unavailable = await mount(async () => ({ ok: false, code: 'collectors_unavailable' }))
  try { assert.match(unavailable.el.textContent, /unavailable/); assert.equal(button(unavailable.el, 'Save bills').disabled, true) }
  finally { await unavailable.close() }
})

// Beta 11.14 review revA2 F1: a one-source save rebases only that source's draft; the other unsaved draft is kept
// and can then be saved against the new revision. Both save orders.
const savedState = () => ({ contract: 'ruby-collectors-setup/v1', revision: 'a'.repeat(64),
  weather: { enabled: true, lat: 12, lon: 34, city: 'Invented', temperature_unit: 'fahrenheit' }, bills: { enabled: false, path: '/fictional/old.md' } })
function backend() {
  let state = savedState(); let n = 0
  const calls = []
  const rest = async (path, opts) => {
    if (!opts) return state
    calls.push(opts.body)
    const { op, target_profile, revision, ...fields } = opts.body
    if (op === 'search') return { contract: state.contract, places: [{ label: 'Inventedville', lat: 1, lon: 2 }] }
    if (revision !== state.revision) return { ok: false, code: 'collectors_invalid', message: 'Collector settings changed. Review again.' }
    n += 1
    state = { ...state, revision: String(n + 1).repeat(64), [op]: { ...state[op], ...fields } }
    return state
  }
  return { rest, calls, now: () => state }
}
const billsField = (el) => [...el.querySelectorAll('input')].find(i => i.parentNode.textContent === 'Bills file path')
const unitSelect = (el) => el.querySelector('select')
async function choose(sel, value) {
  await act(async () => { Object.getOwnPropertyDescriptor(dom.window.HTMLSelectElement.prototype, 'value').set.call(sel, value); sel.dispatchEvent(new dom.window.Event('change', { bubbles: true })) })
}

test('saving weather keeps the unsaved bills draft, which can then be saved', async () => {
  const b = backend()
  const { el, close } = await mount(b.rest)
  try {
    await type(billsField(el), '/fictional/wanted.md')
    await click(button(el, 'Save weather'))
    assert.deepEqual(b.calls.map(c => c.op), ['weather'])
    assert.equal(billsField(el).value, '/fictional/wanted.md', 'the bills draft survives a weather save')
    assert.equal(b.now().bills.path, '/fictional/old.md')
    await click(button(el, 'Save bills'))
    assert.deepEqual(b.calls[1], { target_profile: 'ruby', op: 'bills', revision: '2'.repeat(64), path: '/fictional/wanted.md', enabled: false })
    assert.equal(b.now().bills.path, '/fictional/wanted.md')
    assert.match(el.textContent, /Saved/)
  } finally { await close() }
})

test('saving bills keeps the unsaved weather draft (place and unit), which can then be saved', async () => {
  const b = backend()
  const { el, close } = await mount(b.rest)
  try {
    await type(el.querySelector('input'), 'Inventedville')
    await click(button(el, 'Search cities'))
    await click(el.querySelectorAll('input[type=radio]')[0])
    await choose(unitSelect(el), 'celsius')
    await type(billsField(el), '/fictional/new.md')
    await click(button(el, 'Save bills'))
    assert.equal(unitSelect(el).value, 'celsius', 'the unit draft survives a bills save')
    assert.match(el.textContent, /Selected: Inventedville/)
    assert.equal(billsField(el).value, '/fictional/new.md')
    await click(button(el, 'Save weather'))
    assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'weather', revision: '2'.repeat(64), lat: 1, lon: 2, city: 'Inventedville', temperature_unit: 'celsius', enabled: true })
    assert.equal(b.now().weather.temperature_unit, 'celsius')
    assert.equal(b.now().bills.path, '/fictional/new.md')
  } finally { await close() }
})

// Beta 11.14 review revA1 F3: the bills file under a strict firewall that does not declare it.
test('strict firewall: the bills declaration is offered separately and sent only when confirmed', async () => {
  const b = backend()
  const offer = { source: 'bills', environment: 'production' }
  const rest = async (path, opts) => {
    if (opts && opts.body.op === 'bills' && !opts.body.declare) { b.calls.push(opts.body); return { ok: false, code: 'collectors_invalid', message: 'Not saved: the strict firewall does not declare bills.', declare: offer } }
    return b.rest(path, opts)
  }
  const { el, close } = await mount(rest)
  try {
    await type(billsField(el), '/fictional/wanted.md')
    await click(button(el, 'Save bills'))
    assert.ok(!('declare' in b.calls[0]))
    await click(button(el, 'Save bills'))                  // the ordinary save never carries the declaration
    assert.equal(b.calls.length, 2); assert.ok(!('declare' in b.calls[1]))
    const box = el.querySelector('[data-rc="collectors-declare"]')
    assert.ok(box.textContent.includes('bills') && box.textContent.includes('production'))
    assert.equal(b.now().bills.path, '/fictional/old.md')
    await click(box.querySelector('button'))
    assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'bills', revision: 'a'.repeat(64), path: '/fictional/wanted.md', enabled: false, declare: offer })
    assert.equal(b.now().bills.path, '/fictional/wanted.md')
    assert.ok(el.querySelector('[data-rc="collectors-declare"]') === null, 'offer withdrawn after the save')
  } finally { await close() }
})
