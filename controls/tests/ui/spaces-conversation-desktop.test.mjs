import { reviewNews } from './news-review.mjs'
// Asking for Spaces in plain words, and the Tech News page, on the Desktop (Spaces v2).
// jsdom with the host Desktop's own React, plugin.js unmodified. `service` is a TEST DOUBLE of the shared contract
// (assistant + news beside ruby-spaces/v1), not Ruby: its answers to words are scripted, its headlines are invented and
// its addresses are example hosts. It keeps versions, tokens and news state so stale, lost and refused answers are real
// to the page. No network.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { JSDOM } from 'jsdom'

process.env.TZ = 'America/New_York'   // the computer's own zone: news times are shown in it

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

const clone = (v) => JSON.parse(JSON.stringify(v))
const SRC = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
const NOW = Date.parse('2026-12-31T15:00:00Z')
const SEC = NOW / 1000
const S = 'ruby-spaces/v1'

// ---- the double ----
const F = (key, label, type) => ({ key, label, type })
const W = (type, title, field) => ({ type, title, ...(field ? { field } : {}) })
const def = (title, fields, widgets) => ({ schema: S, title, fields, widgets })
const SUBS = def('Subscriptions', [F('name', 'Name', 'text'), F('cost', 'Cost', 'money')], [W('table', 'All'), W('form', 'Add')])
const newsDef = (focus = 'top') => def('Tech News', [F(`tech_news_${focus}`, 'Coverage', 'text')], [W('table', 'Headlines')])
const hex = (n) => n.toString(16).padStart(64, '0')
const story = (n, title, category, over = {}) => ({ id: hex(n), title, summary: `Summary ${n}`, category, source: `Source ${n}`, url: `https://news${n}.example.com/a?x=${n}`, published: SEC - n * 3600, ...over })
const STORIES = [story(1, 'Chip maker opens a lab', 'tech'), story(2, 'Small model runs on a watch', 'ai'), story(3, 'Startup raises a round', 'funding'), story(4, 'Folding phone returns', 'gadgets')]
const feed = (over = {}) => ({ focus: 'top', daily: false, brief: false, zone: 'UTC', version: 3, updated: SEC - 600, pending: false, error: '', stories: clone(STORIES), saved: [], interests: [], highlights: [], zone_set: true, ...over })
const no = (code) => ({ ok: false, code })
const http = (status, code) => new Error(`${status}: ${JSON.stringify({ ok: false, code })}`)

function service({ spaces = [], says = null, news = null } = {}) {
  const db = new Map()
  const tokens = new Map()
  let n = 0
  const add = (definition, rows = [], id = `spc_${++n}`) => { db.set(id, { id, rev: 1, archived: false, pinned: false, visibility: 'always', definition: clone(definition), rows: clone(rows) }); return id }
  for (const [d, rows, id] of spaces) add(d, rows, id)
  const sum = (s) => ({ id: s.id, title: s.definition.title, rev: s.rev, archived: s.archived, pinned: s.pinned, visibility: s.visibility })
  const api = { db, tokens, calls: [], hook: null, says, news }
  api.list = () => [...db.values()].map(sum)
  api.review = (change) => {
    const token = `tok_${String(++n).padStart(28, '0')}`
    tokens.set(token, clone(change))
    return { ok: true, token, summary: `Ruby would ${change.kind} this.`, change: clone(change), expires: Math.floor(Date.now() / 1000) + 120 }
  }
  api.handle = (q) => {
    api.calls.push(clone(q))
    const hooked = api.hook && api.hook(q)
    if (hooked) return hooked
    if (q.op === 'assistant') {
      assert.deepEqual(Object.keys(q), ['op', 'intent'])
      const r = api.says(q.intent, api)
      return r && r.ok === false ? r : { ok: true, result: r }
    }
    if (q.op === 'news') {
      const f = api.news
      if (q.action === 'read') { assert.deepEqual(Object.keys(q), ['op', 'id', 'action']); return { ok: true, result: clone(f) } }
      if (q.action.startsWith('settings')) return { ok: true, ...reviewNews(api, f, q, no) }
      const keys = { refresh: [], save: ['story'], unsave: ['story'] }[q.action]
      assert.deepEqual(Object.keys(q).sort(), ['op', 'id', 'action', 'version', ...keys].sort(), 'the exact body')
      if (q.version !== f.version) return no('stale')
      if (q.action === 'refresh') f.pending = true
      if (q.action === 'save') f.saved = [...f.saved, [...f.stories, ...f.saved].find((s) => s.id === q.story)]
      if (q.action === 'unsave') f.saved = f.saved.filter((s) => s.id !== q.story)
      f.version += 1
      return { ok: true, result: clone(f) }
    }
    if (q.op === 'list') return { ok: true, spaces: api.list().filter((s) => s.archived === !!q.archived) }
    if (q.op === 'show') {
      const s = db.get(q.id)
      const offset = q.offset || 0
      return s ? { ok: true, space: { ...sum(s), definition: s.definition, rows: s.rows.slice(offset, offset + 50), total: s.rows.length, offset, updated: SEC, projection: null } } : no('not_found')
    }
    if (q.op === 'preview') return db.get(q.change.id) && db.get(q.change.id).rev !== q.change.rev ? no('stale') : api.review(q.change)
    const c = tokens.get(q.token)
    if (!c) return no('unknown_token')
    tokens.delete(q.token)
    if (q.op === 'cancel') return { ok: true }
    assert.equal(q.op, 'confirm')
    if (c.kind === 'create') return { ok: true, id: add(c.definition), rev: 1 }
    const s = db.get(c.id)
    if (s.rev !== c.rev) return no('stale')
    if (c.kind === 'add') s.rows.push({ id: `rec_${++n}`, values: c.values })
    if (c.kind === 'update') Object.assign(s.rows.find((r) => r.id === c.row).values, c.values)
    if (c.kind === 'remove') s.rows = s.rows.filter((r) => r.id !== c.row)
    if (c.kind === 'revise') s.definition = c.definition
    s.rev += 1
    return { ok: true, id: s.id, rev: s.rev }
  }
  return api
}
const subs = (over = {}) => service({ spaces: [[SUBS, [{ id: 'rec_n', values: { name: 'Netflix', cost: 1999 } }], 'spc_s'], [def('Books', [F('name', 'Name', 'text')], [W('table', 'All')]), [], 'spc_b']], ...over })
const paper = (over = {}, more = {}) => service({ spaces: [[newsDef(), [], 'spc_n']], news: feed(over), ...more })

// ---- mounting ----
const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const roots = []
async function mount(svc) {
  const api = { current: null }
  const ctx = { opened: [], os: { openExternal: async (u) => { ctx.opened.push(u); return true } },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (t.unref) t.unref(); return () => clearTimeout(t) },
    rest: async (path, { method, body }) => { assert.deepEqual([path, method], ['/spaces/request', 'POST']); const r = await svc.handle(body); if (r instanceof Error) throw r; return clone(r) } }
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.SpacesPanel, { ctx, api })) }); await settle()
  return { ctx, el, poll: async () => { await act(async () => { await api.current.poll() }); await settle() } }
}
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const q = (el, s) => el.querySelector(s)
const all = (el, s) => [...el.querySelectorAll(s)]
const btn = (n, t) => { const b = all(n, 'button').filter((x) => (x.getAttribute('aria-label') || x.textContent).trim() === t); assert.equal(b.length, 1, `one button "${t}"`); return b[0] }
const click = async (n) => { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true, cancelable: true })) }); await settle() }
async function type(n, value) {
  const proto = n.tagName === 'SELECT' ? window.HTMLSelectElement : window.HTMLInputElement
  await act(async () => { Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(n, value); n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) }); await settle()
}
const bar = (el) => q(el, '[data-rc=spaces-ask]')
const line = (el) => q(bar(el), 'input')
const tell = async (el, text) => { await type(line(el), text); await click(btn(bar(el), 'Ask Ruby')) }
const box = (el) => q(el, '[data-rc=confirm-spaces]')
const lines = (el) => all(el, '[data-rc=spaces-change] li').map((x) => x.textContent)
const yes = (el) => click(q(box(el), '[data-rc=confirm-yes]'))
const say = (el) => { const m = q(el, '[data-rc=spaces-msg] span'); return m ? m.textContent : null }
const pick = (el) => q(el, '[data-rc=spaces-choose]')
const sent = (svc, op) => svc.calls.filter((c) => c.op === op)
const page = (el) => q(el, '[data-rc=news]')
const titles = (el) => all(page(el), '[data-story] [role=link]').map((x) => x.textContent)
const nsay = (el) => { const m = q(el, '[data-rc=news-msg] span'); return m ? m.textContent : null }
const newsCalls = (svc) => sent(svc, 'news').filter((c) => c.action !== 'read').map(({ op, id, ...c }) => c)
async function openNews(svc) { const m = await mount(svc); await click(q(m.el, '[data-space=spc_n]')); return m }
async function clean() { for (const r of roots.splice(0)) await act(async () => r.unmount()); document.body.innerHTML = '' }

const realNow = Date.now
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; Date.now = () => NOW })
test.afterEach(async () => { await clean(); Date.now = realNow })

// ---------------------------------------------------------------- plain words

test('add in plain words: the words go as typed, the exact review names the Space, and only the press saves', async () => {
  const svc = subs({ says: (i, s) => ({ type: 'review', review: s.review({ kind: 'add', id: 'spc_s', rev: 1, values: { name: 'Hulu', cost: 2499 } }) }) })
  const { el } = await mount(svc)
  await tell(el, '  Add Hulu at $24.99 a month to Subscriptions ')
  assert.deepEqual(sent(svc, 'assistant'), [{ op: 'assistant', intent: { action: 'ask', text: 'Add Hulu at $24.99 a month to Subscriptions' } }])
  assert.equal(q(el, 'h1').textContent, 'Subscriptions', 'the Space it is about is on screen')
  assert.ok(document.activeElement === box(el))
  assert.match(box(el).textContent, /Space: Subscriptions/)
  assert.deepEqual(lines(el), ['Name: Hulu', 'Cost: 24.99'])
  assert.equal(svc.db.get('spc_s').rows.length, 1); assert.deepEqual(sent(svc, 'confirm'), [])
  assert.equal(line(el).disabled, true, 'one thing at a time')
  await yes(el)
  assert.equal(sent(svc, 'confirm').length, 1); assert.equal(say(el), 'Added.')
  assert.match(q(el, '[data-widget=table]').textContent, /Hulu/)
  assert.equal(line(el).value, '')
})

test('cancel withdraws the review, changes nothing and keeps the words', async () => {
  const svc = subs({ says: (i, s) => ({ type: 'review', review: s.review({ kind: 'update', id: 'spc_s', rev: 1, row: 'rec_n', values: { cost: 2999 } }) }) })
  const { el } = await mount(svc)
  await tell(el, 'change Netflix to $29.99 in Subscriptions')
  assert.deepEqual(lines(el), ['Entry: Netflix', 'Cost: 19.99 \u2192 29.99'])
  await click(q(box(el), '[data-rc=confirm-no]'))
  none(box(el)); assert.equal(sent(svc, 'cancel').length, 1); assert.equal(svc.tokens.size, 0)
  assert.equal(svc.db.get('spc_s').rows[0].values.cost, 1999)
  assert.equal(line(el).value, 'change Netflix to $29.99 in Subscriptions')
})

test('an entry past the first page is read before it is reviewed, so the old value is always shown', async () => {
  const svc = service({ spaces: [[SUBS, Array.from({ length: 120 }, (_, i) => ({ id: `rec_${i}`, values: { name: `n${i}`, cost: i } })), 'spc_s']],
    says: (i, s) => ({ type: 'review', review: s.review({ kind: 'update', id: 'spc_s', rev: 1, row: 'rec_70', values: { cost: 100 } }) }) })
  const { el } = await mount(svc)
  await tell(el, 'change n70 to $1 in Subscriptions')
  assert.deepEqual(sent(svc, 'show').map((c) => c.offset || 0), [0, 50])
  assert.deepEqual(lines(el), ['Entry: n70', 'Cost: 0.70 \u2192 1.00'])
})

test('show and list: they open what Ruby found, and leave nothing to confirm', async () => {
  const svc = subs({ says: (i, s) => (/all|Spaces/.test(i.text) ? { type: 'list', spaces: s.list() } : { type: 'open', id: 'spc_s' }) })
  const { el } = await mount(svc)
  await tell(el, 'show my subscriptions')
  assert.equal(q(el, 'h1').textContent, 'Subscriptions'); assert.ok(document.activeElement === q(el, 'h1')); assert.equal(line(el).value, '')
  await click(q(bar(el), 'input')); await tell(el, 'show my Spaces')
  assert.equal(q(el, 'h1').textContent, 'Spaces')
  assert.deepEqual(all(el, '[data-space] strong').map((x) => x.textContent), ['Subscriptions', 'Books'])
  none(box(el)); assert.deepEqual(sent(svc, 'confirm'), [])
})

test('tech news: four choices, the choice goes back whole, the review explains what starts off, then its page opens', async () => {
  const choices = [['Daily top headlines', 'top'], ['AI only', 'ai_only'], ['AI and startups focus', 'ai_startups'], ['Big Tech, gadgets and deals', 'gadgets']].map(([label, focus]) => ({ label, intent: { action: 'news', focus } }))
  const svc = service({ news: feed({ focus: 'ai_startups', updated: 0, stories: [] }),
    says: (i, s) => (i.focus ? { type: 'review', review: s.review({ kind: 'create', definition: newsDef(i.focus) }) } : { type: 'choose', question: 'What should it cover?', choices }) })
  const { el } = await mount(svc)
  await click(btn(bar(el), 'Make a Space about tech news')); await click(btn(bar(el), 'Ask Ruby'))
  assert.ok(document.activeElement === pick(el)); assert.equal(pick(el).getAttribute('aria-label'), 'What should it cover?')
  assert.deepEqual(all(pick(el), 'li').map((x) => x.textContent), choices.map((c) => c.label))
  none(box(el))
  await click(btn(pick(el), 'AI and startups focus'))
  assert.deepEqual(sent(svc, 'assistant')[1], { op: 'assistant', intent: { action: 'news', focus: 'ai_startups' } })
  none(pick(el)); assert.match(q(box(el), '[data-rc=news-about]').textContent, /nothing is fetched or sent yet.*Refresh.*7:00 am daily update.*brief start off/)
  assert.equal(svc.db.size, 0); assert.deepEqual(sent(svc, 'news'), [])
  await yes(el)
  assert.equal(q(el, 'h1').textContent, 'Tech News'); assert.ok(page(el)); none(q(el, '[data-widget=table]'))
  assert.match(q(el, '[data-rc=news-off]').textContent, /Daily updates are off/)
  assert.deepEqual(newsCalls(svc), [], 'opening it asks for nothing to be fetched')
})

test('"Never mind" closes the question; nothing is sent', async () => {
  const svc = subs({ says: () => ({ type: 'choose', question: 'Which one?', choices: [{ label: 'Books', intent: { action: 'open', target: 'Books' } }] }) })
  const { el } = await mount(svc)
  await tell(el, 'open it'); const n = svc.calls.length
  await click(btn(pick(el), 'Never mind'))
  none(pick(el)); assert.equal(svc.calls.length, n); assert.equal(line(el).value, 'open it')
})

test('a chart by words is an ordinary layout review; an undo shows Ruby\u2019s whole description', async () => {
  const chart = { ...SUBS, widgets: [...SUBS.widgets, W('chart', 'Cost', 'cost')] }
  const svc = subs({ says: (i, s) => ({ type: 'review', review: s.review(/undo/.test(i.text) ? { kind: 'undo', id: 'spc_s', rev: 2 } : { kind: 'revise', id: 'spc_s', rev: 1, definition: chart }) }) })
  const { el } = await mount(svc)
  await tell(el, 'add a chart of cost to Subscriptions')
  assert.deepEqual(lines(el), ['New part: Chart \u201cCost\u201d, using Cost'])
  await yes(el); assert.ok(q(el, '[data-widget=chart]')); assert.equal(say(el), 'Saved.')
  await tell(el, 'undo that in Subscriptions')
  assert.equal(q(box(el), '[data-rc=spaces-summary]').textContent, 'Ruby would undo this.')
})

test('a refusal says what to do and keeps the words; no answer claims nothing', async () => {
  const svc = subs({ says: () => no('ambiguous') })
  const { el } = await mount(svc)
  await tell(el, 'do the thing')
  assert.match(say(el), /Name the Space and say one thing at a time/); assert.equal(line(el).value, 'do the thing')
  svc.says = () => no('not_found'); await click(btn(bar(el), 'Ask Ruby')); assert.match(say(el), /no Space by that name/)
  svc.says = () => no('unknown_op'); await click(btn(bar(el), 'Ask Ruby')); assert.match(say(el), /same version/, 'an older Ruby')
  svc.hook = () => new Error('socket closed'); await click(btn(bar(el), 'Ask Ruby'))
  assert.equal(say(el), 'Ruby did not answer. Try again in a moment.')
  await type(line(el), 'x'.repeat(2001)); const n = svc.calls.length; await click(btn(bar(el), 'Ask Ruby'))
  assert.match(q(bar(el), 'form [role=alert]').textContent, /under 2,000/); assert.equal(svc.calls.length, n)
})

test('an answer that is not one of the four, or a review that does not fit, can never be confirmed and is withdrawn', async () => {
  const good = { kind: 'update', id: 'spc_s', rev: 1, row: 'rec_n', values: { cost: 1 } }
  const rv = (c, over = {}) => (i, s) => ({ type: 'review', review: { ...s.review(c), ...over } })
  for (const [says, want] of [[() => ({ type: 'run' }), /could not be read/], [() => null, /could not be read/], [() => ({ type: 'open', id: '../x' }), /could not be read/], [() => ({ type: 'list', spaces: [{}] }), /could not be read/],
    [() => ({ type: 'choose', question: 'Q', choices: [] }), /could not be read/], [() => ({ type: 'choose', question: 'Q', choices: [{ label: 'a', intent: { action: 'enable' } }] }), /could not be read/],
    [() => ({ type: 'choose', question: 'Q', choices: [{ label: 'a', intent: { action: 'open', token: 'x' } }] }), /could not be read/],
    [rv(good, { ok: false }), /could not be read/], [rv(good, { expires: null }), /cannot be confirmed/], [rv({ kind: 'archive', id: 'spc_s', rev: 1 }), /cannot be confirmed/],
    [rv({ ...good, values: { cost: 'x' } }), /cannot be confirmed/], [rv({ ...good, row: undefined }), /cannot be confirmed/], [rv({ ...good, rev: 9 }), /changed somewhere else/], [rv({ ...good, row: 'rec_x' }), /no such entry/], [rv({ ...good, id: 'spc_x' }), /no Space by that name/]]) {
    const svc = subs({ says })
    const { el } = await mount(svc)
    await tell(el, 'something')
    none(box(el)); none(pick(el)); assert.match(say(el), want); assert.equal(svc.tokens.size, 0, 'the review is withdrawn'); assert.deepEqual(sent(svc, 'confirm'), [])
    await clean()
  }
  const svc = subs({ says: (i, s) => (i.action === 'ask' ? { type: 'choose', question: 'Which?', choices: [{ label: 'Remove it', intent: { action: 'remove', target: 'Subscriptions', row: 'Netflix' } }] } : { type: 'review', review: s.review(good) }) })
  const { el } = await mount(svc)
  await tell(el, 'remove it'); await click(btn(pick(el), 'Remove it'))
  none(box(el)); assert.match(say(el), /cannot be confirmed/, 'a choice to remove never becomes an update')
})

test('a review from words runs out like any other, and asking again checks the same change', async () => {
  const change = { kind: 'add', id: 'spc_s', rev: 1, values: { name: 'Hulu' } }
  const svc = subs({ says: (i, s) => ({ type: 'review', review: s.review(change) }) })
  const { el } = await mount(svc)
  await tell(el, 'add Hulu to Subscriptions')
  Date.now = () => NOW + 120000
  await yes(el); assert.deepEqual(sent(svc, 'confirm'), [])
  await click(btn(box(el), 'Review it again'))
  assert.deepEqual(sent(svc, 'preview'), [{ op: 'preview', change }]); assert.match(box(el).textContent, /Space: Subscriptions/)
  await yes(el); assert.equal(svc.db.get('spc_s').rows.length, 2)
})

test('an unanswered confirm is never repeated, and the same change by form carries the warning', async () => {
  const svc = subs({ says: (i, s) => ({ type: 'review', review: s.review({ kind: 'add', id: 'spc_s', rev: svc.db.get('spc_s').rev, values: { cost: 2499, name: 'Hulu' } }) }) })
  const { el } = await mount(svc)
  await tell(el, 'add Hulu at 24.99 to Subscriptions')
  svc.hook = (b) => { if (b.op !== 'confirm') return null; svc.hook = null; svc.handle(b); return new Error('socket closed') }
  await yes(el)
  assert.match(say(el), /may or may not be saved/); assert.equal(svc.db.get('spc_s').rows.length, 2)
  assert.match(q(el, '[data-widget=table]').textContent, /Hulu/, 'what Ruby has now is shown')
  const form = q(el, '[data-widget=form] form')
  await type(all(form, 'input')[0], 'Hulu'); await type(all(form, 'input')[1], '24.99'); await click(btn(form, 'Review entry'))
  assert.match(q(box(el), '[role=alert]').textContent, /may already be saved/)
})

test('HOLD, a 401 or another connection while asking clears words, question, review and everything private', async () => {
  for (const refusal of [http(409, 'held'), new Error('401: Unauthorized'), no('disabled')]) {
    for (const stage of ['ask', 'choose', 'confirm', 'show']) {
      const svc = subs({ says: (i, s) => (stage === 'choose' && i.action === 'ask' ? { type: 'choose', question: 'Secret question', choices: [{ label: 'Secret choice', intent: { action: 'open', target: 'Subscriptions' } }] }
        : { type: 'review', review: s.review({ kind: 'add', id: 'spc_s', rev: 1, values: { name: 'Hidden' } }) }) })
      const { el } = await mount(svc)
      if (stage === 'ask') svc.hook = () => refusal
      if (stage === 'show') svc.hook = (b) => (b.op === 'show' ? refusal : null)
      await tell(el, 'Private words')
      if (stage === 'choose') { svc.hook = () => refusal; await click(btn(pick(el), 'Secret choice')) }
      if (stage === 'confirm') { svc.hook = () => refusal; await yes(el) }
      assert.ok(q(el, '[data-rc=spaces-fail]'), stage)
      none(bar(el)); none(box(el)); none(pick(el))
      assert.doesNotMatch(el.innerHTML, /Private words|Secret|Hidden|Netflix|Subscriptions/, stage)
      svc.hook = null; await click(btn(el, 'Try again'))
      if (bar(el)) assert.equal(line(el).value, '', 'the words do not come back')
      await clean()
    }
  }
  let finish = null
  const svc = subs({ says: (i, s) => ({ type: 'review', review: s.review({ kind: 'add', id: 'spc_s', rev: 1, values: { name: 'Late' } }) }) })
  const { el } = await mount({ handle: (b) => (b.op === 'assistant' ? new Promise((r) => { finish = () => r(svc.handle(b)) }) : svc.handle(b)) })
  await tell(el, 'add Late to Subscriptions')
  sdk.__bumpEpoch(); await act(async () => finish()); await settle()
  none(box(el)); assert.deepEqual(sent(svc, 'confirm'), [])
})

// ---------------------------------------------------------------- the news page

test('only the exact shape is a news page; a Space that looks like one keeps its table', async () => {
  assert.ok(['top', 'ai_only', 'ai_startups', 'gadgets'].every((f) => mod.spaceIsNews(newsDef(f))))
  const d = newsDef()
  for (const x of [{ ...d, title: 'Tech news' }, newsDef('other'), newsDef('toString'), { ...d, fields: [...d.fields, F('x', 'X', 'text')] }, { ...d, widgets: [...d.widgets, W('form', 'Add')] }, { ...d, fields: [{ ...d.fields[0], label: 'Name' }] }, { ...d, widgets: [W('table', 'All')] }]) assert.equal(mod.spaceIsNews(x), false)
  const svc = service({ spaces: [[{ ...d, title: 'Tech news' }, [], 'spc_n']] })
  const { el } = await openNews(svc)
  none(page(el)); assert.ok(q(el, '[data-widget=table]')); assert.deepEqual(sent(svc, 'news'), [])
})

test('the front page: dated, one lead, the rest with kind, source, time and summary; articles open through the host', async () => {
  const svc = paper()
  const { el, ctx } = await openNews(svc)
  assert.equal(q(el, '.rc-news-date').textContent, 'Thursday, December 31, 2026')
  assert.deepEqual(all(el, '.rc-news-lead').map((x) => x.dataset.story), [hex(1)])
  assert.deepEqual(titles(el), STORIES.map((s) => s.title))
  const two = q(el, `[data-story="${hex(2)}"]`)
  assert.match(two.textContent, /^AISmall model runs on a watchSummary 2Source 2 \u00b7 2 h ago/)
  await click(q(two, '[role=link]')); assert.deepEqual(ctx.opened, [STORIES[1].url])
  ctx.os.openExternal = async () => false; await click(q(two, '[role=link]')); assert.ok(nsay(el).includes(STORIES[1].url))
  none(q(el, 'a[href]')); none(all(el, 'button').some((b) => b.textContent === 'Customize'), 'a changed layout would stop being the news page')
})

test('search and filters work on the page alone, and combine', async () => {
  const svc = paper({ saved: [story(9, 'Kept from last week', 'ai')] })
  const { el } = await openNews(svc)
  const n = svc.calls.length
  assert.deepEqual(all(q(el, '[data-rc=seg-news]'), 'button').map((b) => b.textContent), ['All', 'AI', 'Tech', 'Gadgets', 'Funding', 'Saved (1)'])
  await click(q(el, '[data-value=gadgets]')); assert.deepEqual(titles(el), ['Folding phone returns'])
  await click(q(el, '[data-value=all]'))
  const find = q(el, 'input[type=search]')
  await type(find, '  WATCH source '); assert.deepEqual(titles(el), ['Small model runs on a watch']); none(q(el, '.rc-news-lead')); assert.equal(q(el, '[data-rc=news-count]').textContent, '1 headline found.')
  await type(find, 'nothing like it'); assert.equal(q(el, '[data-rc=news-count]').textContent, '0 headlines found.')
  await type(find, ''); await click(q(el, '[data-value=saved]')); assert.deepEqual(titles(el), ['Kept from last week'])
  assert.equal(svc.calls.length, n)
})

test('save and unsave: one request each with the version on screen; Saved survives a refresh', async () => {
  const svc = paper()
  const { el, poll } = await openNews(svc)
  const b = () => btn(el, 'Save Small model runs on a watch')
  await act(async () => { for (let i = 0; i < 2; i++) b().dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle()
  assert.deepEqual(newsCalls(svc), [{ action: 'save', story: hex(2), version: 3 }], 'two presses, one request')
  assert.deepEqual([b().getAttribute('aria-pressed'), b().textContent, nsay(el)], ['true', 'Saved', 'Saved.'])
  svc.news.stories = [STORIES[0]]; svc.news.version += 1; await poll()
  await click(q(el, '[data-value=saved]')); assert.deepEqual(titles(el), ['Small model runs on a watch'])
  b().focus(); await click(b())
  assert.deepEqual(newsCalls(svc)[1], { action: 'unsave', story: hex(2), version: 5 })
  assert.match(page(el).textContent, /Nothing saved yet/)
  assert.ok(document.activeElement === q(el, '[data-rc=news-msg]'), 'the button is gone, so focus goes to what came of it')
})

test('refresh only asks: it waits visibly, is not asked twice, and the page follows Ruby', async () => {
  const svc = paper()
  const { el, poll } = await openNews(svc)
  await click(btn(el, 'Refresh')); await click(btn(el, 'Refresh'))
  assert.deepEqual(newsCalls(svc), [{ action: 'refresh', version: 3 }])
  assert.match(q(el, '[data-rc=news-pending]').textContent, /waiting.*up to an hour.*worker.*publisher images/i); assert.deepEqual(titles(el), STORIES.map((s) => s.title))
  Object.assign(svc.news, { pending: false, version: 9, stories: [story(7, 'Fresh one', 'ai')], updated: SEC }); await poll()
  none(q(el, '[data-rc=news-pending]')); assert.deepEqual(titles(el), ['Fresh one'])
  Object.assign(svc.news, { error: 'fetch_failed' }); await poll()
  assert.match(q(el, '[data-rc=news-error]').textContent, /headlines from before it.*Code: fetch_failed/)
  Object.assign(svc.news, { error: '', updated: SEC - 3 * 86400 }); await poll()
  assert.match(q(el, '[data-rc=news-old]').textContent, /more than a day old/)
})

test('settings: daily and brief are separate and off, every change is reviewed, and only the press saves the full set', async () => {
  const svc = paper()
  const { el } = await openNews(svc)
  await click(btn(el, 'News settings'))
  const form = () => q(el, '[data-rc=news-settings]')
  assert.deepEqual(all(form(), '[role=switch]').map((x) => x.getAttribute('aria-checked')), ['false', 'false'])
  await click(btn(form(), 'Review settings')); assert.equal(nsay(el), 'Nothing is different yet.')
  await click(btn(form(), 'Daily update at 7:00 am'))
  assert.equal(btn(form(), 'Short morning brief').getAttribute('aria-checked'), 'false', 'the brief is its own choice')
  await click(q(form(), '[data-value=ai_startups]')); await type(q(form(), 'select'), 'America/New_York')
  await click(btn(form(), 'Review settings'))
  assert.deepEqual(all(form(), '[data-rc=confirm-lines] li').map((x) => x.textContent), ['Coverage: Daily top headlines \u2192 AI and startups', 'Daily update at 7:00 am: Off \u2192 On', 'Schedule time zone: UTC \u2192 America/New_York'])
  const expected = { action: 'settings_preview', focus: 'ai_startups', daily: true, brief: false, zone: 'America/New_York', interests: [], version: 3 }
  assert.deepEqual(newsCalls(svc), [expected])
  await click(btn(form(), 'Save settings'))
  assert.deepEqual(newsCalls(svc), [expected, { action: 'settings_confirm', token: 'review-1' }])
  none(form()); assert.equal(nsay(el), 'Settings saved.'); none(q(el, '[data-rc=news-off]'))
  assert.match(page(el).textContent, /daily at 7:00 am, America\/New_York/)
})

test('an unknown schedule zone is said, times stay this computer\u2019s own, and it cannot be saved again', async () => {
  const svc = paper({ zone: 'Mars/Base' })
  const { el } = await openNews(svc)
  assert.match(q(el, '[data-rc=news-meta]').textContent, /9:50 AM EST, your local time/)
  await click(btn(el, 'News settings'))
  const form = q(el, '[data-rc=news-settings]')
  assert.match(q(form, '[role=alert]').textContent, /does not know the time zone Mars\/Base/)
  await click(btn(form, 'Short morning brief')); await click(btn(form, 'Review settings'))
  none(q(el, '[data-rc=confirm-news]')); assert.match(nsay(el), /Choose a time zone/); assert.deepEqual(newsCalls(svc), [])
})

test('settings changed elsewhere under a review are not overwritten; even a story save requires a new version-bound review', async () => {
  const svc = paper()
  const { el, poll } = await openNews(svc)
  const start = async () => { await click(btn(q(el, '[data-rc=news-settings]'), 'Review settings')) }
  await click(btn(el, 'News settings')); await click(btn(el, 'Daily update at 7:00 am')); await start()
  Object.assign(svc.news, { brief: true, version: 4 }); await poll()
  none(q(el, '[data-rc=confirm-news]'))
  assert.match(nsay(el), /changed somewhere else in the meantime/); assert.deepEqual(newsCalls(svc).map(x => x.action), ['settings_preview'])
  assert.deepEqual(all(el, '[role=switch]').map((x) => x.getAttribute('aria-checked')), ['true', 'true'], 'my change stays, theirs shows')
  await start(); svc.news.saved = [STORIES[0]]; svc.news.version = 5; await poll()
  none(q(el, '[data-rc=confirm-news]'))
  await start(); await click(btn(el, 'Save settings'))
  assert.deepEqual(newsCalls(svc).map(x => x.action), ['settings_preview', 'settings_preview', 'settings_preview', 'settings_confirm'])
  assert.deepEqual(newsCalls(svc).slice(-2), [{ action: 'settings_preview', focus: 'top', daily: true, brief: true, zone: 'UTC', interests: [], version: 5 }, { action: 'settings_confirm', token: 'review-3' }])
})

test('stale is refused and read again, never resent; a lost answer says only what Ruby now shows', async () => {
  const svc = paper()
  const { el } = await openNews(svc)
  const save = () => click(btn(el, 'Save Chip maker opens a lab'))
  svc.news.version = 8; await save()
  assert.match(nsay(el), /changed somewhere else/); assert.equal(newsCalls(svc).length, 1)
  const lose = (applied) => { svc.hook = (b) => { if (b.action !== 'save') return null; svc.hook = null; if (applied) { svc.handle(b); svc.calls.pop() } return new Error('socket closed') } }
  lose(false); await save()
  assert.match(nsay(el), /did not confirm this.*she has now/); assert.equal(newsCalls(svc).length, 2); assert.equal(btn(el, 'Save Chip maker opens a lab').textContent, 'Save')
  lose(true); await save(); assert.equal(nsay(el), 'Saved.'); assert.equal(newsCalls(svc).length, 3)
  svc.hook = () => new Error('socket closed'); await click(btn(el, 'Save Startup raises a round'))
  assert.match(nsay(el), /may or may not be saved/); assert.match(q(el, '[data-rc=news-fail]').textContent, /last sent/)
  assert.equal(btn(el, 'Refresh').disabled, true); assert.equal(titles(el).length, 4)
  svc.hook = null; await click(btn(el, 'Read the news again')); none(q(el, '[data-rc=news-fail]')); assert.equal(btn(el, 'Refresh').disabled, false)
})

test('a read still on its way never redraws over a newer press', async () => {
  const svc = paper()
  let hold = false
  let finish = null
  const { el, poll } = await openNews({ handle: (b) => { const r = svc.handle(b); if (hold && b.action === 'read') { hold = false; return new Promise((ok) => { finish = () => ok(r) }) } return r } })
  hold = true; const p = poll(); await settle(); assert.ok(finish)
  await click(btn(el, 'Save Folding phone returns'))
  await act(async () => finish()); await p
  assert.equal(btn(el, 'Save Folding phone returns').textContent, 'Saved')
})

test('HOLD or lost access on any news request clears the page; a refused read takes the headlines away', async () => {
  for (const refusal of [http(409, 'held'), http(403, 'not_enrolled'), new Error('401: Unauthorized')]) {
    for (const act2 of ['save', 'refresh', 'poll', 'settings']) {
      const svc = paper({ saved: [STORIES[3]] })
      const { el, poll } = await openNews(svc)
      if (act2 === 'settings') { await click(btn(el, 'News settings')); await click(btn(el, 'Short morning brief')); await click(btn(el, 'Review settings')) }
      svc.hook = (b) => (b.op === 'news' ? refusal : null)
      if (act2 === 'poll') await poll(); else await click(btn(el, { save: 'Save Chip maker opens a lab', refresh: 'Refresh', settings: 'Save settings' }[act2]))
      assert.ok(q(el, '[data-rc=spaces-fail]'), act2); none(page(el)); none(bar(el))
      assert.doesNotMatch(el.innerHTML, /Chip maker|Folding|Tech News/, act2)
      await clean()
    }
  }
  const svc = paper()
  const { el, poll } = await openNews(svc)
  svc.hook = (b) => (b.op === 'news' ? no('news_unavailable') : null); await poll()
  assert.ok(q(el, '[data-rc=news-fail]')); assert.doesNotMatch(el.innerHTML, /Chip maker/)
})

test('a malformed page is never half drawn, and unsafe addresses are refused whole', async () => {
  assert.ok(mod.spaceFeed(feed()))
  const bad = (over) => feed({ stories: [story(1, 'x', 'tech', over)] })
  for (const f of [null, feed({ focus: 'all' }), feed({ daily: 1 }), feed({ version: '3' }), feed({ updated: -1 }), feed({ zone: '' }), feed({ error: 'Bad <b>' }), feed({ saved: null }), feed({ stories: [STORIES[0], STORIES[0]] }), bad({ id: 'A'.repeat(64) }), bad({ title: ' ' }), bad({ category: 'deals' }), bad({ category: 'constructor' }), bad({ published: 1.5 }),
    ...['http://a.example.com/', 'javascript:alert(1)', 'https://u:***@a.example.com/', 'https://a.example.com:8443/', 'https://localhost/', 'https://a.example.com/ x', 'https:\\\\a.example.com', 'file:///etc/passwd', ''].map((url) => bad({ url }))]) assert.equal(mod.spaceFeed(f), null, JSON.stringify(f && f.stories[0]))
  const svc = paper(); svc.news = bad({ url: 'javascript:alert(1)' })
  const { el } = await openNews(svc)
  assert.match(q(el, '[data-rc=news-fail]').textContent, /could not be read/); assert.deepEqual(titles(el), [])
})

test('an archived news Space asks for no news; entries it already holds stay reachable', async () => {
  const svc = paper(); svc.db.get('spc_n').archived = true
  svc.says = () => ({ type: 'open', id: 'spc_n' })
  const { el } = await mount(svc)
  await tell(el, 'open Tech News')
  assert.match(el.textContent, /Restore this Space to see its news/); assert.deepEqual(sent(svc, 'news'), [])
  await clean()
  const two = paper(); two.db.get('spc_n').rows = [{ id: 'r1', values: { tech_news_top: 'My own line' } }]
  const m = await openNews(two); assert.ok(page(m.el)); assert.match(q(m.el, '[data-widget=table]').textContent, /My own line/)
})

// ---------------------------------------------------------------- safety and access

test('hostile text is only text in questions, choices, headlines and sources', async () => {
  const X = '<img src=x onerror=alert(1)>'
  const svc = paper({ stories: [story(1, X, 'tech', { summary: X, source: X })] })
  svc.says = () => ({ type: 'choose', question: X, choices: [{ label: X, intent: { action: 'list' } }] })
  const { el } = await openNews(svc)
  await tell(el, 'anything')
  assert.ok(pick(el).textContent.includes(X)); assert.ok(page(el).textContent.includes(X)); none(q(el, 'img, script, iframe, a[href]'))
})

test('every control has a name, every id is used once', async () => {
  const { el } = await openNews(paper())
  await click(btn(el, 'News settings'))
  assert.deepEqual(all(el, 'input,select,textarea,button').filter((n) => !(n.getAttribute('aria-label') || (n.id && el.querySelector(`label[for="${n.id}"]`)) || n.textContent.trim())).map((n) => n.outerHTML), [])
  const ids = all(el, '[id]').map((n) => n.id); assert.equal(new Set(ids).size, ids.length)
})

test('the new section: two request bodies, no route, link, storage, HTML or operator request of its own', () => {
  const own = SRC.slice(SRC.indexOf('- Asking in plain words, and Tech News (Spaces v2)'), SRC.indexOf('- Spaces (ruby-spaces/v1)'))
  assert.ok(own.length > 10000)
  assert.deepEqual([...own.matchAll(/\bop: '([a-z]+)'/g)].map((m) => m[1]), ['assistant', 'news'])
  assert.deepEqual([...new Set([...SRC.matchAll(/ctx\.rest\('(\/spaces[^']*)'/g)].map((m) => m[1]))].sort(), ['/spaces/request', '/spaces/status'])
  assert.doesNotMatch(own, /innerHTML|dangerously|insertAdjacent|document\.write|eval\(|new Function|fetch\(|localStorage|href|window\.open|ctx\.storage|ctx\.rest|console\./)
})
test('closing a pending news preview ignores late success; double confirmation spends only the next token', async () => {
  const svc = paper()
  const { el } = await openNews(svc)
  let finish
  svc.hook = b => {
    if (b.action !== 'settings_preview') return null
    svc.hook = null
    const result = svc.handle(b); svc.calls.pop()
    return new Promise(ok => { finish = () => ok(result) })
  }
  const start = async () => {
    await click(btn(el, 'News settings')); await click(btn(el, 'Short morning brief')); await click(btn(el, 'Review settings'))
  }
  await start(); assert.ok(finish)
  await click(btn(q(el, '[data-rc=news-settings]'), 'Close'))
  await act(async () => finish()); await settle()
  none(q(el, '[data-rc=news-settings]'))
  await start()
  const save = btn(el, 'Save settings')
  await act(async () => { save.click(); save.click() }); await settle()
  assert.deepEqual(newsCalls(svc).map(x => x.action), ['settings_preview', 'settings_preview', 'settings_confirm'])
  assert.equal(newsCalls(svc).at(-1).token, 'review-2')
})

test('news review requires a fresh server reply, renders normalized values and never retries a refused token', async () => {
  for (const mode of ['expired', 'clock', 'bad', 'held']) {
    const svc = paper()
    assert.equal(svc.handle({ op: 'news', id: 'spc_n', action: 'settings', version: 3, focus: 'top', daily: true, brief: false, zone: 'UTC', interests: [] }).ok, false)
    svc.calls.pop()
    const { el } = await openNews(svc)
    await click(btn(el, 'News settings')); await click(btn(el, 'Short morning brief'))
    svc.hook = b => b.action === 'settings_preview' ? mode === 'held' ? http(409, 'held') : { ok: true, result: { version: mode === 'bad' ? 2 : 3, token: 'private-test', settings: { focus: 'top', daily: false, brief: true, zone: 'UTC', interests: ['Normalized'] } } } : null
    await click(btn(el, 'Review settings'))
    assert.deepEqual(newsCalls(svc).map(x => x.action), ['settings_preview'])
    assert.doesNotMatch(el.innerHTML, /private-test/)
    if (mode === 'bad' || mode === 'held') { none(q(el, '[data-rc=confirm-news]')); if (mode === 'held') none(page(el)) }
    else {
      assert.match(q(el, '[data-rc=confirm-news]').textContent, /Normalized/)
      svc.hook = b => b.action === 'settings_confirm' ? http(409, 'expired') : null
      if (mode === 'clock') Date.now = () => NOW + 120000
      await click(btn(el, 'Save settings'))
      none(q(el, '[data-rc=confirm-news]'))
      assert.deepEqual(newsCalls(svc).map(x => x.action), mode === 'clock' ? ['settings_preview'] : ['settings_preview', 'settings_confirm'])
    }
    await clean()
  }
})
