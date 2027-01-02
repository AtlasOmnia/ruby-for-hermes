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
test('The same January deadline includes its year only across the year boundary', () => {
  assert.equal(mod.bDate('2027-01-15', new Date(2026, 11, 31, 12).getTime()), 'Jan 15, 2027')
  assert.equal(mod.bDate('2027-01-15', new Date(2027, 0, 1, 12).getTime()), 'Jan 15')
  assert.equal(mod.bStamp(new Date(2027, 0, 7, 10, 10).toISOString(), new Date(2027, 0, 7, 12).getTime()), '10:10 am')
})
const GOALS = [{ id: 4, slug: 'studio', title: 'Furnish the studio', status: 'active' }, { id: 5, slug: 'old', title: 'Old goal', status: 'completed' }]
const Q = (id, vendor, over = {}) => ({ id, vendor, revision: 1, as_of: '2027-01-04', currency: 'USD', goods: '1200.00', delivery_fee: '60.00', tax: '75.60', delivers_by: '2027-01-19', ...over })
const row = (over = {}) => ({ id: 1, revision: 1, state: 'draft', title: 'Twelve task chairs', goal: null, currency: 'USD', budget: '1500.00', deadline: '2027-01-22',
  stop_on: '2027-01-15', max_checks: 10, past_stop: false, checks_used: 0, checks_needed: 3, needs: [], quotes: [Q('q1', 'Alder Supply'), Q('q2', 'Birch Works', { delivery_fee: null })], created_at: '2027-01-07T15:00:00+00:00', updated_at: '2027-01-07T15:00:00+00:00', ...over })
let open = null
async function mount(over = {}) {
  sdk.host.state.profile.set('ruby')
  const m = { items: over.items || [], posts: [], reads: 0, fail: null }
  const NEXT = { start: 'active', answer: 'active', revise: 'active', pause: 'paused', close: 'closed', cancel: 'cancelled' }
  const api = m.api = { current: null }
  const ctx = { rest: async (path, opts = {}) => {
    assert.equal(path, '/assignments')
    if (opts.method !== 'POST') { m.reads++; await m.gate; if (over.error) throw new Error(over.error); return { ok: true, items: m.items, scheduled: over.scheduled } }
    m.posts.push(opts.body)
    if (m.fail) throw new Error(m.fail)
    const { op, target_profile: _, ...f } = opts.body
    m.items = op === 'create' ? [row({ ...f, budget: Number(f.budget).toFixed(2), goal: f.goal_id ? { id: f.goal_id, state: 'linked' } : null }), ...m.items]
      : m.items.map((x) => (x.id === f.id ? { ...x, state: NEXT[op], revision: x.revision + 1, result: op === 'close' ? x.result : null } : x))
    return { ok: true, items: m.items }
  } }
  m.el = document.createElement('div'); document.body.append(m.el); const root = createRoot(m.el)
  m.render = async (goals = GOALS) => { await act(async () => root.render(React.createElement(mod.AssignmentsPanel, { ctx, goals, api }))); await tick() }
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

test('Create, review, start, pause and cancel; nothing starts before the review is confirmed', async (t) => {
  t.mock.timers.enable({ apis: ['Date'], now: new Date(2026, 11, 20, 12).getTime() })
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

const fillNew = async (el, checks = '10') => {
  await click(button(el, 'New comparison')); await type(el, 'What are you comparing?', 'Chairs'); await type(el, 'Most you want to pay', '1500')
  await type(el, 'Needed by', '2027-01-22'); await type(el, 'Stop working on this after', '2027-01-15'); await type(el, 'Most checks Ruby may make', checks)
  await click(button(el, 'Remove quote 3'))
  for (const [i, vendor] of [[1, 'Alder Supply'], [2, 'Birch Works']]) for (const [k, v] of [['vendor', vendor], ['date of the quote', '2027-01-04'], ['goods', '1200.00'], ['delivery fee', '60.00'], ['tax', '75.60'], ['arrives by', '2027-01-19']]) await type(el, `Quote ${i}: ${k}`, v)
}

test('A quote keeps the currency typed for it, through the draft and the review', async () => {
  const { el, posts } = await mount()
  await fillNew(el)
  assert.equal(el.querySelector('[aria-label="Quote 2: currency"]').value, 'USD', 'starts as the currency of the comparison')
  assert.match(el.textContent, /does not convert/)
  await type(el, 'Quote 2: currency', ''); assert.ok(button(el, 'Save draft').disabled)
  await type(el, 'Quote 2: currency', 'eur'); await click(button(el, 'Save draft'))
  assert.deepEqual(posts[0].quotes, [Q('q1', 'Alder Supply'), Q('q2', 'Birch Works', { currency: 'EUR' })])
  assert.match(el.querySelector('table').textContent, /1200\.00 EUR/)
  await click(button(el, 'Review and start…'))
  assert.match(el.querySelector('[data-rc=confirm-assignment-start]').textContent, /Alder Supply, Birch Works \(in EUR\)\..*ranks nothing until you enter the amounts in USD for Birch Works/)
})

test('Changing the currency of the comparison never relabels amounts already typed', async () => {
  const { el, posts } = await mount()
  await fillNew(el); await click(button(el, 'Add a quote')); await type(el, 'Currency', 'CAD')
  assert.deepEqual([1, 2, 3].map((i) => el.querySelector(`[aria-label="Quote ${i}: currency"]`).value), ['USD', 'USD', 'CAD'])
  await click(button(el, 'Remove quote 3')); await click(button(el, 'Save draft'))
  assert.equal(posts[0].currency, 'CAD'); assert.deepEqual(posts[0].quotes.map((q) => q.currency), ['USD', 'USD'])
})

test('The form says how many checks are needed and does not save fewer', async () => {
  const { el, posts } = await mount()
  await fillNew(el, '2')
  assert.match(el.textContent, /needs 2 checks/); assert.ok(!button(el, 'Save draft').disabled, 'complete quotes need two')
  await type(el, 'Quote 2: delivery fee', '')
  assert.ok(button(el, 'Save draft').disabled); assert.match(el.querySelector('[data-rc=assignment-least]').textContent, /at least 3 checks/)
  await type(el, 'Quote 2: delivery fee', '0'); await type(el, 'Quote 2: currency', 'EUR'); assert.ok(button(el, 'Save draft').disabled)
  await type(el, 'Most checks Ruby may make', '3'); assert.ok(!el.querySelector('[data-rc=assignment-least]'))
  await click(button(el, 'Save draft')); assert.equal(posts[0].max_checks, 3)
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

const waiting = (over = {}) => row({ state: 'waiting', revision: 2, checks_used: 1, checks_needed: 2, needs: [{ quote: 'q2', field: 'delivery_fee' }], ...over })
const poll = async (m) => { await act(async () => m.api.current.poll()); await tick() }

test('A waiting comparison says what is missing and goes on with the answer', async () => {
  const m = await mount({ items: [waiting()] }); const { el, posts } = m
  assert.match(el.textContent, /Needs your answer/); assert.match(el.textContent, /Still missing: Birch Works \(delivery fee\)/); assert.match(el.textContent, /10 checks \(1 used\)/)
  assert.ok(!button(el, 'Pause'))
  await click(button(el, 'Answer…'))
  assert.equal(el.querySelectorAll('[data-rc=assignment-answer] fieldset input').length, 1, 'only what is missing is asked')
  assert.ok(button(el, 'Save and continue').disabled)
  await type(el, 'Birch Works: delivery fee', '95.50'); await type(el, 'When the vendor told you', '2027-01-06')
  await click(button(el, 'Save and continue'))
  assert.deepEqual(posts, [{ target_profile: 'ruby', op: 'answer', id: 1, revision: 2, quotes: [Q('q2', 'Birch Works', { revision: 2, as_of: '2027-01-06', delivery_fee: '95.50' })] }])
  assert.equal(state(el), 'active'); assert.ok(!el.querySelector('[data-rc=assignment-answer]'))
})

test('A quote in another currency needs all its amounts again; what is left empty stays not stated', async () => {
  const m = await mount({ items: [waiting({ quotes: [Q('q1', 'Alder Supply'), Q('q2', 'Birch Works', { currency: 'EUR' })], needs: [{ quote: 'q2', field: 'currency' }] })] })
  assert.match(m.el.textContent, /Birch Works \(amounts in USD\)/)
  await click(button(m.el, 'Answer…')); await type(m.el, 'Birch Works: goods', '1300'); await type(m.el, 'Birch Works: tax', '80'); await type(m.el, 'When the vendor told you', '2027-01-06')
  await click(button(m.el, 'Save and continue'))
  assert.deepEqual(m.posts[0].quotes, [Q('q2', 'Birch Works', { revision: 2, as_of: '2027-01-06', goods: '1300', delivery_fee: null, tax: '80' })])
})

test('An arrival date alone does not relabel a quote in another currency', async () => {
  const eur = Q('q2', 'Birch Works', { currency: 'EUR', delivers_by: null })
  const m = await mount({ items: [waiting({ quotes: [Q('q1', 'Alder Supply'), eur], needs: [{ quote: 'q2', field: 'currency' }, { quote: 'q2', field: 'delivers_by' }] })] })
  await click(button(m.el, 'Answer…')); await type(m.el, 'Birch Works: arrives by', '2027-01-20'); await type(m.el, 'When the vendor told you', '2027-01-06')
  await click(button(m.el, 'Save and continue'))
  assert.deepEqual(m.posts[0].quotes, [{ ...eur, revision: 2, as_of: '2027-01-06', delivers_by: '2027-01-20' }])
})

test('Stopped by its limit or its date: said, and only Cancel is left', async () => {
  for (const [over, why] of [[{ checks_used: 10 }, /used all 10 checks, so Ruby no longer works on this/], [{ past_stop: true }, /stop date has passed, so Ruby no longer works on this/]]) {
    for (const x of [waiting(over), row({ state: 'active', ...over })]) {
      const m = await mount({ items: [x] })
      assert.match(m.el.textContent, why); assert.match(m.el.textContent, /Stopped/)
      assert.ok(!button(m.el, 'Answer…')); assert.ok(button(m.el, 'Cancel comparison…')); await open(); open = null
    }
  }
  const m = await mount({ items: [row({ state: 'paused', checks_used: 10 })] })
  assert.ok(button(m.el, 'Review and continue…').disabled)
})

test('Too few checks for a result: said with both numbers, and nothing is offered that could not finish', async () => {
  const cases = [[waiting({ checks_used: 9 }), /1 check left and needs 2 for a result, so Ruby no longer works on this/, 'Answer…'],
    [row({ state: 'active', checks_used: 9, checks_needed: 2 }), /1 check left and needs 2 for a result, so Ruby no longer works on this/, null],
    [row({ max_checks: 2 }), /2 checks left and needs 3 for a result, so this can no longer be started/, 'Review and start…'],
    [row({ state: 'paused', checks_used: 9, checks_needed: 2 }), /1 check left and needs 2 for a result, so this can no longer be started/, 'Review and continue…']]
  for (const [x, why, off] of cases) {
    const m = await mount({ items: [x] })
    assert.match(m.el.textContent, why); assert.ok(!button(m.el, off) || button(m.el, off).disabled); assert.ok(button(m.el, 'Cancel comparison…')); await open(); open = null
  }
  for (const [x, on] of [[waiting({ checks_used: 8 }), 'Answer…'], [row({ state: 'paused', checks_used: 9, checks_needed: 1 }), 'Review and continue…'], [row({ max_checks: 2, checks_needed: 2 }), 'Review and start…']]) {
    const m = await mount({ items: [x] })
    assert.ok(!button(m.el, on).disabled); assert.ok(!/for a result, so/.test(m.el.textContent)); await open(); open = null
  }
})

test('With two checks left, an answer or a revised quote must leave nothing missing', async () => {
  const quotes = [Q('q1', 'Alder Supply', { tax: null }), Q('q2', 'Birch Works', { delivery_fee: null })]
  const m = await mount({ items: [waiting({ checks_used: 8, quotes, needs: [{ quote: 'q1', field: 'tax' }, { quote: 'q2', field: 'delivery_fee' }] })] })
  await click(button(m.el, 'Answer…')); await type(m.el, 'Birch Works: delivery fee', '95.50')
  assert.match(m.el.querySelector('[data-rc=assignment-answer]').textContent, /only 2 checks left/); assert.ok(button(m.el, 'Save and continue').disabled)
  await type(m.el, 'Alder Supply: tax', '70'); assert.ok(!button(m.el, 'Save and continue').disabled)
  await click(button(m.el, 'Not now')); await click(button(m.el, 'Revise a quote…')); await type(m.el, 'New version: tax', '70')
  assert.ok(button(m.el, 'Save and compare again').disabled, 'the other quote still lacks its fee'); await open(); open = null
  const n = await mount({ items: [compared({ checks_used: 8 })] })
  await click(button(n.el, 'Revise a quote…')); assert.ok(!button(n.el, 'Save and compare again').disabled)
  await type(n.el, 'New version: tax', ''); assert.ok(button(n.el, 'Save and compare again').disabled)
  await type(n.el, 'New version: tax', '70'); await type(n.el, 'New version: currency', 'EUR'); assert.ok(button(n.el, 'Save and compare again').disabled)
})

test('The scheduled checks being off is said, with the command; on or unknown says nothing', async () => {
  for (const scheduled of [false, true, undefined]) {
    const m = await mount({ items: [row({ state: 'active' })], scheduled })
    const note = m.el.querySelector('[data-rc=assignments-off]')
    assert.ok(!!note === (scheduled === false)); if (note) assert.match(note.textContent, /rubyctl\.py missions enable/)
    await open(); open = null
  }
  const m = await mount({ items: [row({ state: 'compared' }), row({ id: 2, state: 'cancelled' })], scheduled: false })
  assert.ok(!m.el.querySelector('[data-rc=assignments-off]'), 'nothing is left to move on')
})

test('A poll shows what Ruby did, keeps what is being typed, and says when it could not read', async () => {
  const over = { items: [row({ state: 'active' })] }; const m = await mount(over)
  await click(button(m.el, 'New comparison')); await type(m.el, 'What are you comparing?', 'Desks')
  m.items = [waiting()]; await poll(m)
  assert.equal(state(m.el), 'waiting'); assert.equal(m.el.querySelector('#rc-cq-title').value, 'Desks')
  over.error = '503: {"code":"assignments_unavailable"}'; await poll(m)
  assert.equal(state(m.el), 'waiting'); assert.match(m.el.querySelector('[role=status]').textContent, /may be out of date/)
  assert.equal(m.el.querySelector('#rc-cq-title').value, 'Desks')
  over.error = null; await poll(m); assert.ok(!m.el.querySelector('[role=status]'))
})

test('A poll that started before a press does not undo it, and polls do not stack', async () => {
  const m = await mount({ items: [row({ state: 'active' })] })
  let go; m.gate = new Promise((r) => { go = r })
  const old = m.items; const read = m.api.current.poll(); m.api.current.poll()
  assert.equal(m.reads, 2)
  await click(button(m.el, 'Pause')); assert.equal(state(m.el), 'paused')
  m.items = old; await act(async () => { go(); await read }); await tick()
  assert.equal(state(m.el), 'paused')
})

test('No card, no polling', async () => {
  const m = await mount({ error: '404: {"detail":"Not Found"}' })
  assert.equal(m.api.current, null)
})

test('Another profile sees nothing', async () => {
  const m = await mount({ items: [row()] })
  await act(async () => sdk.host.state.profile.set('other'))
  assert.equal(m.el.textContent, '')
})

const RESULT = { at: '2027-01-07T15:10:00+00:00', decision: 'choose', ranking: ['q2', 'q1'], totals: { q1: '1335.60', q2: '1320.23', q3: '1203.36' }, excluded: { q3: ['late'] },
  sources: { q1: { revision: 1, as_of: '2027-01-04' }, q2: { revision: 2, as_of: '2027-01-06' }, q3: { revision: 1, as_of: '2027-01-04' } }, checked: { q1: '2027-01-07T15:00:00+00:00', q2: '2027-01-07T15:00:00+00:00', q3: '2027-01-07T15:00:00+00:00' } }
const compared = (over = {}) => row({ state: 'compared', revision: 2, checks_used: 2, result: RESULT, goal: { id: 4, state: 'linked' },
  quotes: [Q('q1', 'Alder Supply'), Q('q2', 'Birch Works', { revision: 2, as_of: '2027-01-06', goods: '1150.00', delivery_fee: '95.50', tax: '74.73', delivers_by: '2027-01-22' }), Q('q3', 'Cedar Depot', { goods: '1090.00', delivery_fee: '45.25', tax: '68.11', delivers_by: '2027-01-28' })], ...over })
const result = (el) => el.querySelector('[data-rc=assignment-result]')

test('The result is dated, says where each figure is from, why a quote is out and what is left to decide', async (t) => {
  t.mock.timers.enable({ apis: ['Date'], now: new Date(2026, 11, 20, 12).getTime() })
  const { el } = await mount({ items: [compared()] })
  assert.equal(el.querySelectorAll('[data-rc=assignment-result]').length, 1)
  const text = result(el).textContent
  assert.match(text, /Result of Jan 7, 2027: 2 of 3 quotes within your limits, lowest total first/)
  const ranked = [...result(el).querySelectorAll('ol li')].map((n) => n.textContent)
  assert.match(ranked[0], /^Birch Works: 1320\.23 USD in total \(1150\.00 goods, 95\.50 delivery, 74\.73 tax\), arrives Jan 22, 2027\. From the quote of Jan 6, 2027, version 2, checked Jan 7, 2027/)
  assert.match(ranked[1], /^Alder Supply: 1335\.60 USD.*From the quote of Jan 4, 2027, checked/); assert.equal(ranked.length, 2)
  assert.match(result(el).querySelector(':scope > ul li').textContent, /^Cedar Depot: 1203\.36 USD.* It arrives too late\.$/)
  assert.match(el.querySelector('[data-rc=assignment-decision]').textContent, /Your decision: which quote to take/)
})

test('No match and no result are said as they are', async () => {
  const { el } = await mount({ items: [compared({ result: { ...RESULT, decision: 'no_match', ranking: [], excluded: { q1: ['over_budget'], q2: ['late'], q3: ['over_budget', 'late'] } } }), waiting({ id: 2, result: null })] })
  assert.match(result(el).textContent, /no quote is within your limits/); assert.ok(!result(el).querySelector('ol'))
  assert.match(result(el).textContent, /It costs more than you want to pay and arrives too late\./)
  assert.match(el.querySelector('[data-rc=assignment-decision]').textContent, /better version of a quote/)
  assert.equal(el.querySelectorAll('[data-rc=assignment-result]').length, 1)
})

test('Closing is asked for, sends the result that was read, and marks no goal as done', async () => {
  const { el, posts } = await mount({ items: [compared()] })
  assert.ok(!button(el, 'Cancel comparison…')); assert.ok(!button(el, 'Pause'))
  await click(button(el, 'Close comparison…')); assert.equal(posts.length, 0)
  assert.match(el.querySelector('[data-rc=confirm-assignment-close]').textContent, /does not mark a goal as done/)
  await click(button(el, 'Yes, close it'))
  assert.deepEqual(posts, [{ target_profile: 'ruby', op: 'close', id: 1, revision: 2 }]); assert.equal(state(el), 'closed')
  assert.ok(result(el)); assert.ok(!el.querySelector('[data-rc=assignment-decision]'))
  for (const gone of ['Close comparison…', 'Revise a quote…', 'Cancel comparison…', 'Review and start…']) assert.ok(!button(el, gone))
  assert.match(el.textContent, /Part of your goal: Furnish the studio/)
})

test('A revised quote starts from what is known, sends one newer version and takes the result back', async () => {
  const { el, posts } = await mount({ items: [compared()] })
  await click(button(el, 'Revise a quote…'))
  assert.match(el.querySelector('[data-rc=assignment-revise]').textContent, /the result you see is taken back/)
  await type(el, 'Which quote changed?', 'q2')
  assert.equal(el.querySelector('[aria-label="New version: goods"]').value, '1150.00')
  await type(el, 'New version: goods', '1100'); await type(el, 'New version: tax', ''); await type(el, 'New version: date of the quote', '2027-01-07')
  await click(button(el, 'Save and compare again'))
  assert.deepEqual(posts, [{ target_profile: 'ruby', op: 'revise', id: 1, revision: 2, quotes: [Q('q2', 'Birch Works', { revision: 3, as_of: '2027-01-07', goods: '1100', delivery_fee: '95.50', tax: null, delivers_by: '2027-01-22' })] }])
  assert.equal(state(el), 'active'); assert.ok(!result(el)); assert.ok(!el.querySelector('[data-rc=assignment-revise]'))
})

test('A revised quote keeps its own currency; a change of currency clears the old amounts', async () => {
  const { el, posts } = await mount({ items: [compared()] })
  await click(button(el, 'Revise a quote…')); await type(el, 'New version: goods', '1100'); await type(el, 'New version: currency', 'eur')
  const value = (k) => el.querySelector(`[aria-label="New version: ${k}"]`).value
  assert.deepEqual(['goods', 'delivery fee', 'tax'].map(value), ['1100', '', ''], 'only what was typed for the new version stays')
  await type(el, 'New version: delivery fee', '50'); await type(el, 'New version: tax', '70'); await type(el, 'New version: date of the quote', '2027-01-07')
  await click(button(el, 'Save and compare again'))
  assert.deepEqual(posts[0].quotes, [Q('q1', 'Alder Supply', { revision: 2, as_of: '2027-01-07', currency: 'EUR', goods: '1100', delivery_fee: '50', tax: '70' })])
  await open(); open = null
  const m = await mount({ items: [waiting({ quotes: [Q('q1', 'Alder Supply', { currency: 'EUR' }), Q('q2', 'Birch Works')], needs: [{ quote: 'q1', field: 'currency' }] })] })
  await click(button(m.el, 'Revise a quote…')); assert.equal(m.el.querySelector('[aria-label="New version: goods"]').value, '1200.00')
  await type(m.el, 'New version: date of the quote', '2027-01-07'); await click(button(m.el, 'Save and compare again'))
  assert.equal(m.posts[0].quotes[0].currency, 'EUR', 'a foreign quote is not relabelled by a new date')
})

test('A quote can be revised while Ruby works or waits, not without the two checks or days it needs', async () => {
  for (const [over, can] of [[{ state: 'active' }, true], [{ state: 'waiting', needs: [{ quote: 'q2', field: 'delivery_fee' }] }, true], [{ state: 'draft' }, false], [{ state: 'paused' }, false], [{ state: 'closed' }, false],
    [{ state: 'compared', checks_used: 8 }, true], [{ state: 'compared', checks_used: 9 }, false], [{ state: 'compared', past_stop: true }, false]]) {
    const m = await mount({ items: [compared({ result: null, ...over })] })
    assert.equal(!!button(m.el, 'Revise a quote…'), can, JSON.stringify(over))
    if (over.state === 'compared') { assert.equal(/cannot compare a revised quote here/.test(m.el.textContent), !can); assert.ok(button(m.el, 'Close comparison…')) }
    await open(); open = null
  }
})

test('A result that moved on while a box was open cannot be closed or revised from it', async () => {
  for (const [opens, yes] of [['Close comparison…', 'Yes, close it'], ['Revise a quote…', 'Save and compare again']]) {
    const m = await mount({ items: [compared()] })
    await click(button(m.el, opens)); m.items = [compared({ revision: 4 })]; await poll(m)
    assert.ok(button(m.el, yes).disabled); assert.equal(m.posts.length, 0); await open(); open = null
  }
})

test('A form left open while Ruby works says how many checks are left now, and one or none cannot save', async () => {
  for (const [kind, x, opens, save] of [['answer', waiting({ checks_used: 7 }), 'Answer…', 'Save and continue'], ['revise', compared({ checks_used: 7 }), 'Revise a quote…', 'Save and compare again']]) {
    const m = await mount({ items: [x] }); await click(button(m.el, opens))
    const said = () => (m.el.querySelector(`[data-rc=assignment-${kind}]`).textContent.match(/Ruby has (?:only \d+ checks?|no checks) left\.[^.]*\./) || [null])[0]
    if (kind === 'answer') await type(m.el, 'Birch Works: delivery fee', '95.50')
    assert.equal(said(), null, 'three left: nothing to warn about'); assert.ok(!button(m.el, save).disabled)
    for (const [used, line] of [[8, 'Ruby has only 2 checks left. That is enough only when no quote leaves anything out and all are in the currency of the comparison.'],
      [9, 'Ruby has only 1 check left. Comparing changed quotes takes at least 2, so this cannot be saved.'],
      [10, 'Ruby has no checks left. Comparing changed quotes takes at least 2, so this cannot be saved.']]) {
      m.items = [{ ...m.items[0], checks_used: used }]; await poll(m)     // same revision: only the count holds Save back
      assert.equal(said(), line, `${kind}, ${used} of 10 used`); assert.equal(button(m.el, save).disabled, used > 8)
    }
    assert.equal(m.posts.length, 0); await open(); open = null
  }
})

test('Equal totals: the arrival is named as the reason only where it decided the order', async () => {
  const ARRIVAL = /Where totals are equal, the earlier arrival comes first\./, SAME = /Quotes with the same total and arrival date are in no particular order\./
  const three = (q1, q2, q3, excluded = {}) => compared({ quotes: [['q1', 'Alder Supply', q1], ['q2', 'Birch Works', q2], ['q3', 'Cedar Depot', q3]].map(([id, vendor, [, by]]) => Q(id, vendor, { delivers_by: by })),
    result: { ...RESULT, ranking: ['q1', 'q2', 'q3'].filter((id) => !excluded[id]), totals: { q1: q1[0], q2: q2[0], q3: q3[0] }, excluded } })
  for (const [name, x, arrival, same] of [
    ['no tie', three(['10.00', '2027-01-19'], ['11.00', '2027-01-18'], ['12.00', '2027-01-17']), false, false],
    ['a tie the arrival decided', three(['10.00', '2027-01-18'], ['10.00', '2027-01-19'], ['12.00', '2027-01-17']), true, false],
    ['the same total and arrival', three(['10.00', '2027-01-18'], ['12.00', '2027-01-19'], ['12.00', '2027-01-19']), false, true],
    ['both', three(['10.00', '2027-01-18'], ['10.00', '2027-01-18'], ['10.00', '2027-01-19']), true, true],
    ['both, the arrival first', three(['10.00', '2027-01-18'], ['10.00', '2027-01-19'], ['10.00', '2027-01-19']), true, true],
    ['a tie with a quote that is left out', three(['10.00', '2027-01-18'], ['12.00', '2027-01-19'], ['10.00', '2027-01-28'], { q3: ['late'] }), false, false]]) {
    const { el } = await mount({ items: [x] }); const text = result(el).textContent
    assert.match(text, /lowest total first\./); assert.equal(ARRIVAL.test(text), arrival, name); assert.equal(SAME.test(text), same, name)
    await open(); open = null
  }
})