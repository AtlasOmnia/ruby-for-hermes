// Quote comparisons (Goals & routines > Goals): create, review, start, pause, cancel. jsdom, the real plugin.js and a
// double that keeps state the way Ruby does. Every vendor and price is invented.
import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'
const dom = new JSDOM('<!doctype html><html><body></body></html>', { pretendToBeVisual: true })
globalThis.window = dom.window; globalThis.document = dom.window.document
globalThis.HTMLElement = dom.window.HTMLElement; globalThis.Node = dom.window.Node
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true })
globalThis.IS_REACT_ACT_ENVIRONMENT = true
const React = await import('react'); const { createRoot } = await import('react-dom/client')
const mod = await import('../../desktop/plugin.js'); const sdk = await import('@hermes/plugin-sdk')
const { act } = React
const tick = async () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
const GOALS = [{ id: 4, slug: 'studio', title: 'Furnish the studio', status: 'active' }, { id: 5, slug: 'old', title: 'Old goal', status: 'completed' }]
const Q = (id, vendor, over = {}) => ({ id, vendor, revision: 1, as_of: '2027-01-04', currency: 'USD', goods: '1200.00', delivery_fee: '60.00', tax: '75.60', delivers_by: '2027-01-19', ...over })
const row = (over = {}) => ({ id: 1, revision: 1, state: 'draft', title: 'Twelve task chairs', goal: null, currency: 'USD', budget: '1500.00', deadline: '2027-01-22',
  stop_on: '2027-01-15', max_checks: 10, past_stop: false, quotes: [Q('q1', 'Alder Supply'), Q('q2', 'Birch Works', { delivery_fee: null })], created_at: '2027-01-07T15:00:00+00:00', updated_at: '2027-01-07T15:00:00+00:00', ...over })
let open = null
async function mount(over = {}) {
  sdk.host.state.profile.set('ruby')
  const m = { items: over.items || [], posts: [], reads: 0, fail: null }
  const NEXT = { start: 'active', pause: 'paused', cancel: 'cancelled' }
  const ctx = { rest: async (path, opts = {}) => {
    assert.equal(path, '/assignments')
    if (opts.method !== 'POST') { m.reads++; if (over.error) throw new Error(over.error); return { ok: true, items: m.items } }
    m.posts.push(opts.body)
    if (m.fail) throw new Error(m.fail)
    const { op, target_profile: _, ...f } = opts.body
    m.items = op === 'create' ? [row({ ...f, budget: Number(f.budget).toFixed(2), goal: f.goal_id ? { id: f.goal_id, state: 'linked' } : null }), ...m.items]
      : m.items.map((x) => (x.id === f.id ? { ...x, state: NEXT[op], revision: x.revision + 1 } : x))
    return { ok: true, items: m.items }
  } }
  m.el = document.createElement('div'); document.body.append(m.el); const root = createRoot(m.el)
  m.render = async (goals = GOALS) => { await act(async () => root.render(React.createElement(mod.AssignmentsPanel, { ctx, goals }))); await tick() }
  open = async () => { await act(async () => root.unmount()); m.el.remove() }
  await m.render()
  return m
}
test.afterEach(async () => { if (open) await open(); open = null })
const click = async (n) => { assert.ok(n, 'the control exists'); await act(async () => n.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))); await tick() }
const button = (el, name) => [...el.querySelectorAll('button')].find((n) => n.textContent === name)
const type = async (el, label, value) => {
  const l = [...el.querySelectorAll('label')].find((n) => n.textContent === label)
  const n = l ? el.querySelector(`[id="${l.htmlFor}"]`) : el.querySelector(`[aria-label="${label}"]`)
  assert.ok(n, `field ${label}`)
  const proto = n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  await act(async () => { Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, value); n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
const state = (el) => el.querySelector('[data-assignment]').dataset.state

test('Create, review, start, pause and cancel; nothing starts before the review is confirmed', async () => {
  const m = await mount(); const { el, posts } = m
  await click(button(el, 'New comparison'))
  assert.ok(button(el, 'Save draft').disabled)
  await type(el, 'What are you comparing?', 'Twelve task chairs')
  await type(el, 'Part of a goal', '4')
  assert.ok(!/Old goal/.test(el.textContent), 'only active goals are offered')
  await type(el, 'Most you want to pay', '1500'); await type(el, 'Needed by', '2027-01-22'); await type(el, 'Stop working on this after', '2027-01-15')
  await click(button(el, 'Remove quote 3'))
  for (const [i, vendor] of [[1, 'Alder Supply'], [2, 'Birch Works']]) {
    await type(el, `Quote ${i}: vendor`, vendor); await type(el, `Quote ${i}: date of the quote`, '2027-01-04')
    await type(el, `Quote ${i}: goods`, '1200.00'); await type(el, `Quote ${i}: tax`, '75.60'); await type(el, `Quote ${i}: arrives by`, '2027-01-19')
  }
  await type(el, 'Quote 1: delivery fee', '60.00')
  await click(button(el, 'Save draft'))
  assert.deepEqual(posts, [{ target_profile: 'ruby', op: 'create', title: 'Twelve task chairs', goal_id: 4, currency: 'USD', budget: '1500', deadline: '2027-01-22',
    stop_on: '2027-01-15', max_checks: 10, quotes: [Q('q1', 'Alder Supply'), Q('q2', 'Birch Works', { delivery_fee: null })] }])
  assert.equal(state(el), 'draft'); assert.match(el.textContent, /Furnish the studio/); assert.match(el.textContent, /not stated/)

  await click(button(el, 'Review and start…'))
  const box = el.querySelector('[data-rc=confirm-assignment-start]').textContent
  assert.match(box, /only the 2 quotes you entered: Alder Supply, Birch Works/)       // permitted sources
  assert.match(box, /shortlist/)                                                       // result
  assert.match(box, /Jan 15, 2027/); assert.match(box, /10 checks/)                    // stop date and limit
  assert.match(box, /1500\.00 USD/); assert.match(box, /Jan 22, 2027/)
  assert.equal(posts.length, 1)
  await click(button(el, 'Not now')); assert.equal(posts.length, 1)
  await click(button(el, 'Review and start…')); await click(button(el, 'Start'))
  assert.deepEqual(posts[1], { target_profile: 'ruby', op: 'start', id: 1, revision: 1 }); assert.equal(state(el), 'active')
  await click(button(el, 'Pause'))
  assert.deepEqual(posts[2], { target_profile: 'ruby', op: 'pause', id: 1 }); assert.equal(state(el), 'paused')
  assert.ok(button(el, 'Review and continue…'))
  await click(button(el, 'Cancel comparison…')); assert.equal(posts.length, 3)
  await click(button(el, 'Yes, cancel it'))
  assert.deepEqual(posts[3], { target_profile: 'ruby', op: 'cancel', id: 1 }); assert.equal(state(el), 'cancelled')
  for (const gone of ['Pause', 'Review and start…', 'Review and continue…', 'Cancel comparison…']) assert.ok(!button(el, gone))
})

test('A deleted goal is named as gone, without its title; the comparison keeps working', async () => {
  const m = await mount({ items: [row({ goal: { id: 4, state: 'missing' } })] })
  assert.match(m.el.textContent, /linked goal no longer exists/); assert.ok(!/Furnish/.test(m.el.textContent))
  assert.ok(button(m.el, 'Review and start…'))
})

test('Goals that could not be read or are off: comparisons still work without a link', async () => {
  const m = await mount({ items: [row({ goal: { id: 4, state: 'linked' } })] })
  await m.render(null)
  assert.match(m.el.textContent, /Linked to goal 4/)
  await click(button(m.el, 'New comparison'))
  assert.ok(button(m.el, 'Save draft'))
})

test('An older Ruby or backend shows nothing and is not asked again', async () => {
  for (const error of ['404: {"detail":"Not Found"}', '501: {"code":"needs_assignments"}']) {
    const m = await mount({ error }); await m.render()
    assert.equal(m.el.textContent, ''); assert.equal(m.reads, 1); await open(); open = null
  }
})

test('Unreadable comparisons are unknown, never empty; retry reads again', async () => {
  const m = await mount({ error: '409: {"code":"contract_mismatch"}' })
  assert.match(m.el.textContent, /could not be read/); assert.ok(!button(m.el, 'New comparison'))
  await click(button(m.el, 'Try again')); assert.equal(m.reads, 2)
})

test('A refusal says nothing changed; an unknown outcome says so and reads Ruby again', async () => {
  const m = await mount({ items: [row({ state: 'active' })] })
  m.fail = '409: {"code":"stale_revision"}'
  await click(button(m.el, 'Pause'))
  assert.match(m.el.querySelector('[role=alert]').textContent, /Nothing was changed/); assert.equal(m.reads, 2)
  m.fail = '503: {"code":"assignments_unavailable"}'
  await click(button(m.el, 'Pause'))
  assert.match(m.el.querySelector('[role=alert]').textContent, /could not confirm/); assert.equal(m.reads, 3)
})

test('Past the stop date it cannot be started, only cancelled', async () => {
  const m = await mount({ items: [row({ past_stop: true })] })
  assert.ok(button(m.el, 'Review and start…').disabled); assert.match(m.el.textContent, /stop date has passed/)
  assert.ok(!button(m.el, 'Cancel comparison…').disabled)
})

test('Another profile sees nothing', async () => {
  const m = await mount({ items: [row()] })
  await act(async () => sdk.host.state.profile.set('other'))
  assert.equal(m.el.textContent, '')
})
