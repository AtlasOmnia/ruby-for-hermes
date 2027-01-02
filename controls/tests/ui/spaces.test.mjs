// Spaces on the Desktop page: the optional sixth place, every part, and preview -> confirm for every change.
// jsdom with the host Desktop's own React, plugin.js unmodified. `service` below is a TEST DOUBLE of the frozen
// ruby-spaces/v1 contract (core/docs/design/controls-spaces-v1.md), not Ruby's service: it keeps synthetic records in
// memory, and its "describe" answers are fixed. No network.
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
const nav = await import('./nav.mjs')
const { act } = React

const clone = (v) => JSON.parse(JSON.stringify(v))
const fx = (n) => JSON.parse(readFileSync(new URL(`./fixtures/${n}.json`, import.meta.url), 'utf8'))
const SRC = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
// The Spaces section of the page's source.
const OWN = SRC.slice(SRC.indexOf('- Spaces (ruby-spaces/v1)'), SRC.lastIndexOf('export default {'))
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state4 = () => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4', scope: SCOPE, describe: fx('v4/describe'), status: fx('v4/status-v4-active') })
const v5on = () => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, v5: { ok: true, contract: 'ruby-controls/v5', describe: fx('v5/describe'), status: fx('v5/status') } })
const FIVE = ['home', 'schedule', 'helps', 'style', 'setup']
const NOW = Date.parse('2026-12-30T15:00:00-05:00')   // a Wednesday
const S = 'ruby-spaces/v1'

// ---- the double ----
const F = (key, label, type, options) => ({ key, label, type, ...(options ? { options } : {}) })
const W = (type, title, field, group) => ({ type, title, ...(field ? { field } : {}), ...(group ? { group } : {}) })
const def = (title, fields, widgets) => ({ schema: S, title, fields, widgets })
// The five frozen example answers (show), byte-equal in shape to the shared fixtures.
const CANON = {
  business: def('Client pipeline', [F('name', 'Name', 'text'), F('stage', 'Stage', 'enum', ['New', 'Won'])], [W('board', 'Client pipeline', 'stage'), W('form', 'Add entry')]),
  custom: def('Pack list', [F('name', 'Name', 'text'), F('packed', 'Packed', 'bool')], [W('checklist', 'Pack list', 'packed'), W('form', 'Add entry')]),
  game: def('Scorekeeper', [F('name', 'Name', 'text'), F('points', 'Points', 'number')], [W('counter', 'Scorekeeper', 'points'), W('form', 'Add entry')]),
  research: def('Research watch', [F('name', 'Name', 'text'), F('insight', 'Insight', 'note')], [W('note', 'Research watch', 'insight'), W('form', 'Add entry')]),
  subscription: def('Subscriptions', [F('name', 'Name', 'text'), F('cost', 'Cost', 'money')], [W('chart', 'Subscriptions', 'cost'), W('form', 'Add entry')])
}
const ALL_FIELDS = [F('name', 'Name', 'text'), F('answer', 'Answer', 'text'), F('stage', 'Stage', 'enum', ['New', 'Talking', 'Won']), F('worth', 'Worth', 'money'),
  F('points', 'Points', 'number'), F('due', 'Due', 'date'), F('paid', 'Paid', 'bool'), F('memo', 'Memo', 'note')]
const ALL_PARTS = [W('table', 'Everything'), W('form', 'New one'), W('checklist', 'Paid up', 'paid'), W('note', 'Memos', 'memo'), W('board', 'Stages', 'stage'),
  W('chart', 'Worth by stage', 'worth', 'stage'), W('summary', 'Total worth', 'worth'), W('counter', 'Scores', 'points'), W('progress', 'How many paid', 'paid'), W('quiz', 'Practise', 'name', 'answer')]
const ROWS = [
  { id: 'r1', values: { name: 'Ada', answer: 'Lovelace', stage: 'New', worth: 125050, points: 3, due: '2027-01-05', paid: true, memo: 'First line\nSecond line' } },
  { id: 'r2', values: { name: 'Grace', answer: 'Hopper', stage: 'Won', worth: 29, points: 1.5, paid: false } },
  { id: 'r3', values: { name: 'Edsger' } }]

function service(spaces = []) {
  const db = new Map()
  const tokens = new Map()
  let n = 0
  const add = (definition, rows = [], over = {}) => {
    const id = over.id || `spc_${String(++n).padStart(12, '0')}`
    db.set(id, { id, rev: 1, archived: false, pinned: false, visibility: 'always', definition: clone(definition), rows: clone(rows), updated: Math.floor(NOW / 1000), projection: null, last: null, ...over })
    return id
  }
  const api = { db, tokens, add, calls: [], built: null, hook: null }
  const sum = (s) => ({ id: s.id, title: s.definition.title, rev: s.rev, archived: s.archived, pinned: s.pinned, visibility: s.visibility })
  const no = (code) => ({ ok: false, code })
  const apply = (c) => {
    if (c.kind === 'create') { const id = add(c.definition); return { ok: true, id, rev: 1 } }
    const s = db.get(c.id)
    if (c.kind === 'duplicate') { const id = add({ ...s.definition }, s.rows.map((r, i) => ({ id: `c${i}`, values: r.values }))); return { ok: true, id, rev: 1 } }
    const before = clone(s.rows)
    if (c.kind === 'revise') s.definition = clone(c.definition)
    if (c.kind === 'add') s.rows.push({ id: `n${++n}`, values: clone(c.values) })
    if (c.kind === 'update') { const r = s.rows.find((x) => x.id === c.row); for (const [k, v] of Object.entries(c.values)) { if (v === null) delete r.values[k]; else r.values[k] = v } }
    if (c.kind === 'remove') s.rows = s.rows.filter((x) => x.id !== c.row)
    if (c.kind === 'archive') s.archived = true
    if (c.kind === 'restore') s.archived = false
    if (c.kind === 'preferences') { s.pinned = c.pinned; s.visibility = c.visibility }
    if (c.kind === 'undo') { s.rows = s.last; s.last = null } else if (['add', 'update', 'remove'].includes(c.kind)) s.last = before
    s.rev += 1
    return { ok: true, id: s.id, rev: s.rev }
  }
  const KEYS = { list: ['archived'], show: ['id', 'offset'], export: ['id'], preview: ['change'], confirm: ['token'], cancel: ['token'],
    first_preview: ['change'], first_confirm: ['token'], first_cancel: ['token'] }
  api.handle = (q) => {
    api.calls.push(clone(q))
    assert.ok(Object.hasOwn(KEYS, q.op), `an operation the page may use: ${q.op}`)
    assert.deepEqual(Object.keys(q).filter((k) => k !== 'op' && !KEYS[q.op].includes(k)), [], 'no unknown keys')
    const hooked = api.hook && api.hook(q)
    if (hooked) return hooked
    if (q.op === 'list') return { ok: true, spaces: [...db.values()].filter((s) => s.archived === !!q.archived).map(sum) }
    if (q.op === 'show' || q.op === 'export') {
      const s = db.get(q.id)
      if (!s) return no('not_found')
      if (q.op === 'export') return { ok: true, definition: clone(s.definition) }
      const offset = q.offset || 0
      return { ok: true, space: { ...sum(s), definition: s.definition, rows: s.rows.slice(offset, offset + 50), total: s.rows.length, offset, updated: s.updated, projection: s.projection } }
    }
    if (q.op === 'preview' || q.op === 'first_preview') {
      let c = clone(q.change)
      if (c.kind === 'describe') c = { kind: 'create', definition: clone(api.built) }
      else if (c.kind === 'redesign') c = { kind: 'revise', id: c.id, rev: c.rev, definition: clone(api.built) }
      if (c.kind !== 'create') { const s = db.get(c.id); if (!s) return no('not_found'); if (s.rev !== c.rev) return no('stale'); if (c.kind === 'undo' && !s.last) return no('nothing_to_undo') }
      const token = `tok_${String(++n).padStart(28, '0')}`
      tokens.set(token, c)
      return { ok: true, token, summary: `Ruby would ${c.kind} this.`, change: clone(c), expires: Math.floor(Date.now() / 1000) + 120 }
    }
    const c = tokens.get(q.token)
    if (!c) return no('unknown_token')
    tokens.delete(q.token)
    if (q.op === 'cancel' || q.op === 'first_cancel') return { ok: true }
    if (c.kind !== 'create' && db.get(c.id).rev !== c.rev) return no('stale')
    return apply(c)
  }
  for (const [d, rows, over] of spaces) add(d, rows, over)
  return api
}
const lived = () => service([[def('Everything', ALL_FIELDS, ALL_PARTS), ROWS, { id: 'spc_all' }]])

// ---- mounting ----
function makeCtx(script) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, running: 0, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; ctx.running += 1; let on = true; return () => { if (on) { on = false; ctx.running -= 1 } } },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (t.unref) t.unref(); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body === undefined ? undefined : clone(opts.body) })
      const h = script[path]
      const r = typeof h === 'function' ? await h(opts.body) : h
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return clone(r)
    }
  }
  return ctx
}
const settle = async () => { for (let i = 0; i < 3; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const roots = []
async function mount(script, Comp = mod.ControlsRoot, props = {}) {
  const ctx = makeCtx(script)
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(Comp, { ctx, ...props })) })
  await settle()
  return { ctx, el, root }
}
const BASE = () => ({ '/state': state4(), '/v5/state': v5on() })
const withSpaces = (svc, over = {}) => ({ ...BASE(), '/spaces/status': { ok: true, enabled: true, contract: S }, '/spaces/request': (b) => svc.handle(b), ...over })
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const q = (el, s) => el.querySelector(s)
const all = (el, s) => [...el.querySelectorAll(s)]
const btn = (n, t) => { const b = all(n, 'button').filter((x) => (x.getAttribute('aria-label') || x.textContent).trim() === t); assert.equal(b.length, 1, `one button "${t}"`); return b[0] }
const click = async (n) => { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true, cancelable: true })) }); await settle() }
async function type(n, value) {
  assert.ok(n, 'control exists')
  const proto = n.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement : n.tagName === 'SELECT' ? window.HTMLSelectElement : window.HTMLInputElement
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(n, value)
    n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }))
  })
  await settle()
}
const labelled = (n, t) => { const l = all(n, 'label').filter((x) => x.textContent.trim() === t); assert.ok(l.length, `label "${t}"`); return document.getElementById(l.at(-1).htmlFor) }
const part = (el, t) => q(el, `[data-widget=${t}]`)
const box = (el) => q(el, '[data-rc=confirm-spaces]')
const lines = (el) => all(el, '[data-rc=spaces-change] li').map((x) => x.textContent)
const yes = (el) => click(q(box(el), '[data-rc=confirm-yes]'))
const say = (el) => { const m = q(el, '[data-rc=spaces-msg]'); return m ? m.querySelector('span').textContent : null }
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await settle() }
const ops = (svc, from = 0) => svc.calls.slice(from).map((c) => c.op)
const previews = (svc) => svc.calls.filter((c) => c.op === 'preview').map((c) => c.change)
async function openSpaces(svc, over) { const m = await mount(withSpaces(svc, over)); await nav.openPlace(m.el, 'spaces'); return m }
async function openOne(svc, id = 'spc_all', over) { const m = await openSpaces(svc, over); await click(q(m.el, `[data-space=${id}]`)); return m }

const realNow = Date.now
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; Date.now = () => NOW })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })

// ---------------------------------------------------------------- offered or not

test('PLACES and the default places are unchanged; spaces adds exactly one, only when asked for', () => {
  assert.deepEqual(mod.PLACES.map(([id]) => id), FIVE)
  assert.deepEqual(mod.placesFor({ v4: true, v5: true }), FIVE)
  assert.deepEqual(mod.placesFor({ v4: true, v5: true, spaces: true }), ['home', 'schedule', 'helps', 'spaces', 'style', 'setup'])
  assert.deepEqual(mod.placesFor({ spaces: true }), ['home', 'spaces'])
})

test('older backend, Spaces off, another contract or a refused read: the page is as before and no Space is asked for', async () => {
  for (const status of [undefined, { ok: true, enabled: false, contract: S }, { ok: true, enabled: 'true', contract: S }, { ok: true, enabled: true, contract: 'ruby-spaces/v2' }, { ok: false, code: 'disabled' }, null,
    ...[{ first_use: 'true' }, { enabled: true }, { contract: 'ruby-spaces/v2' }, { ok: false }, { enabled: null }, { held: true }].map((over) => ({ ...FIRST, ...over })),
    new Error('409: {"ok":false,"code":"disabled"}'), new Error('502: {"detail":"other profile"}')]) {
    const { ctx, el, root } = await mount({ ...BASE(), '/spaces/status': status })
    assert.deepEqual(nav.places(el), FIVE)
    assert.deepEqual(ctx.calls.filter((c) => c.path.startsWith('/spaces')).map((c) => `${c.method} ${c.path}`), ['GET /spaces/status'])
    await poll(ctx)
    assert.equal(ctx.calls.filter((c) => c.path.startsWith('/spaces')).length, 1, 'and not asked again at each poll')
    await act(async () => root.unmount()); roots.pop(); document.body.innerHTML = ''
  }
})

test('Spaces on: one more tab with its own icon; nothing private is read until it is opened, then only while it is open', async () => {
  const svc = lived()
  const { ctx, el } = await mount(withSpaces(svc))
  assert.deepEqual(nav.placeLabels(el), ['Home', 'Schedule', 'Goals & routines', 'Spaces', 'Style', 'Setup'])
  assert.equal(new Set(all(q(el, '[role=tablist]'), 'path').map((p) => p.getAttribute('d'))).size, 6)
  await poll(ctx)
  assert.deepEqual(svc.calls, [])
  await nav.openPlace(el, 'spaces')
  assert.deepEqual(svc.calls, [{ op: 'list' }])
  assert.equal(q(el, '.rc-shell').dataset.view, 'spaces')
  assert.equal(all(el, 'h1').length, 1)
  await poll(ctx)
  assert.deepEqual(ops(svc), ['list', 'list'])
  await nav.openPlace(el, 'home'); await poll(ctx)
  assert.equal(svc.calls.length, 2)
  assert.equal(ctx.running, 1, 'still the one interval')
})

test('switching Spaces off takes the place and its contents away at the next poll', async () => {
  const script = withSpaces(lived())
  const { ctx, el } = await mount(script)
  await nav.openPlace(el, 'spaces')
  script['/spaces/status'] = { ok: true, enabled: false, contract: S }
  script['/spaces/request'] = { ok: false, code: 'disabled' }
  await poll(ctx)
  assert.deepEqual(nav.places(el), FIVE)
  none(q(el, '[data-rc=spaces]'))
})

// ---------------------------------------------------------------- the desktop owner's first local tracker

const FIRST = { ok: true, contract: S, enabled: false, first_use: true }
const firstScript = (svc) => withSpaces(svc, { '/spaces/status': () => svc.db.size ? { ok: true, contract: S, enabled: true } : FIRST })
const firstWords = (el) => labelled(el, 'What would you like to keep track of?')
const pack = (el) => btn(el, 'Review Packing list template: Tick things off before you go')
async function openFirst(svc, script = firstScript(svc)) {
  const m = await mount(script)
  await nav.openPlace(m.el, 'spaces')
  assert.equal(q(m.el, 'h1').textContent, 'Create your first Space')
  return m
}
const unmountLast = async () => { await act(async () => roots.pop().unmount()); document.body.innerHTML = '' }

test('first use: a contextual suggestion can be dismissed for this visit, and examples, decline and polls save nothing', async () => {
  const svc = service()
  const { el, ctx } = await mount(firstScript(svc))
  const tip = () => q(el, 'aside[aria-label="Spaces suggestion"]')
  assert.deepEqual(nav.placeLabels(el), ['Home', 'Schedule', 'Goals & routines', 'Spaces', 'Style', 'Setup'])
  none(tip())
  await nav.openPlace(el, 'helps'); await click(btn(tip(), 'Not now'))
  await poll(ctx); await nav.openPlace(el, 'home'); await nav.openPlace(el, 'helps'); none(tip())
  await nav.openPlace(el, 'spaces'); await poll(ctx)
  assert.equal(q(el, 'h1').textContent, 'Create your first Space')
  assert.equal(btn(el, 'Review Space').disabled, true)
  assert.equal(firstWords(el).getAttribute('autocomplete'), 'off')
  assert.match(document.getElementById(firstWords(el).getAttribute('aria-describedby')).textContent, /paste one from chat/)
  await click(btn(el, 'A packing checklist for my trip'))
  assert.equal(firstWords(el).value, 'A packing checklist for my trip')
  none(q(el, '[data-rc=spaces-ask], [data-rc=spaces-new], [data-rc=confirm-yes]'))
  await click(btn(el, 'Not now'))
  assert.equal(nav.placeTab(el, 'home').getAttribute('aria-selected'), 'true')
  await nav.openPlace(el, 'spaces'); assert.equal(firstWords(el).value, '')
  assert.deepEqual(svc.calls, []); assert.equal(svc.db.size, 0)
  assert.equal(ctx.running, 1)
})

test('first use: templates are named buttons; review shows the exact layout and Cancel withdraws only that token', async () => {
  const svc = service()
  const { el, ctx } = await mount(firstScript(svc))
  await nav.openPlace(el, 'helps'); await click(btn(el, 'Explore Spaces'))
  const tiles = all(el, 'ul[aria-label="Space templates"] button')
  assert.deepEqual(tiles.map((b) => q(b, 'strong').textContent), ['Client pipeline', 'Subscriptions', 'Research watch', 'Packing list', 'Scorekeeper', 'Quiz cards'])
  for (const b of tiles) {
    assert.equal(b.tabIndex, 0); assert.equal(b.disabled, false); assert.equal(b.type, 'button')
    assert.ok(b.getAttribute('aria-label').includes(`Review ${q(b, 'strong').textContent} template:`))
  }
  assert.deepEqual(svc.calls, [])
  pack(el).focus(); await click(pack(el)); await poll(ctx)
  const definition = def('Packing list', [F('name', 'Item', 'text'), F('packed', 'Packed', 'bool')],
    [W('progress', 'Packed so far', 'packed'), W('checklist', 'To pack', 'packed'), W('form', 'Add an item')])
  assert.deepEqual(svc.calls, [{ op: 'first_preview', change: { kind: 'create', definition } }])
  assert.equal(document.activeElement, box(el))
  assert.deepEqual(lines(el), ['Name: Packing list', 'Field: Item (short text)', 'Field: Packed (yes or no)', 'Part: Progress “Packed so far”, using Packed', 'Part: Checklist “To pack”, using Packed', 'Part: Form “Add an item”'])
  assert.equal(q(box(el), '[aria-label="Changes to review"]').tabIndex, 0)
  assert.ok(tiles.every((b) => b.disabled)); assert.equal(firstWords(el).disabled, true)
  const token = [...svc.tokens.keys()][0]
  await click(btn(box(el), 'Cancel'))
  none(box(el)); assert.equal(document.activeElement, pack(el))
  assert.deepEqual(svc.calls.slice(1), [{ op: 'first_cancel', token }])
  assert.equal(svc.tokens.size, 0); assert.equal(svc.db.size, 0)
  await click(pack(el)); await nav.openPlace(el, 'helps')
  none(q(el, 'aside[aria-label="Spaces suggestion"]'))
  assert.deepEqual(ops(svc), ['first_preview', 'first_cancel', 'first_preview', 'first_cancel'])
  assert.equal(svc.tokens.size, 0); assert.equal(svc.db.size, 0)
})

test('first use: paste a chat description, review the normalized answer, explicitly Create Space once, open its id', async () => {
  const svc = service()
  // The pure builder's normalized answer for the two lines below, not the user's original words.
  svc.built = def('Clients', [F('name', 'Name', 'text'), F('stage', 'Stage', 'enum', ['New', 'Won'])], [W('board', 'Stage board', 'stage'), W('form', 'Add entry')])
  const { el, ctx } = await openFirst(svc)
  const description = 'Track clients with name and stage (New, Won).\nShow a board by stage.'
  const field = firstWords(el)
  await act(async () => {
    Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set.call(field, description)
    field.dispatchEvent(new window.InputEvent('input', { bubbles: true, inputType: 'insertFromPaste', data: description }))
  })
  assert.deepEqual(svc.calls, [])
  await click(btn(el, 'Review Space'))
  assert.deepEqual(svc.calls, [{ op: 'first_preview', change: { kind: 'describe', text: description } }])
  assert.match(box(el).textContent, /Ruby would create this\./)
  assert.deepEqual(lines(el), ['Name: Clients', 'Field: Name (short text)', 'Field: Stage (choice: New, Won)', 'Part: Board “Stage board”, using Stage', 'Part: Form “Add entry”'])
  assert.equal(svc.db.size, 0)
  const token = [...svc.tokens.keys()][0]
  const save = btn(box(el), 'Create Space')
  await act(async () => { save.click(); save.click() }); await settle()
  const [id] = svc.db.keys()
  assert.deepEqual(svc.calls.slice(1), [{ op: 'first_confirm', token }, { op: 'show', id }])
  assert.equal(q(el, 'h1').textContent, 'Clients'); assert.equal(say(el), 'Created.')
  assert.ok(part(el, 'form')); assert.equal(svc.db.size, 1); assert.equal(svc.db.get(id).rows.length, 0)
  await poll(ctx); assert.equal(q(el, 'h1').textContent, 'Clients')
  await nav.openPlace(el, 'home'); await nav.openPlace(el, 'spaces')
  assert.equal(q(el, 'h1').textContent, 'Spaces'); assert.ok(q(el, `[data-space="${id}"]`))
  assert.deepEqual(ops(svc), ['first_preview', 'first_confirm', 'show', 'show', 'list'])
})

test('first use: a mismatched template, extra authority, or a different operation cannot be confirmed', async () => {
  const svc = service(); const { el } = await openFirst(svc)
  for (const change of [{ kind: 'create', definition: CANON.game }, { kind: 'create', definition: mod.SPACE_TEMPLATES[3][1], entries: [] }, { kind: 'archive' }]) {
    const token = 't'.repeat(32)
    svc.hook = b => b.op === 'first_preview' ? { ok: true, token, change, expires: NOW / 1000 + 120, summary: 'Unexpected' } : null
    await click(pack(el))
    none(box(el)); assert.match(say(el), /cannot be confirmed/)
    assert.deepEqual(svc.calls.at(-1), { op: 'first_cancel', token })
  }
  assert.equal(svc.db.size, 0); none(ops(svc).includes('first_confirm'))
})

test('first use: refusal preserves editable wording, expired review needs another press, uncertain save never replays', async () => {
  const svc = service(); svc.built = CANON.game
  const { ctx, el } = await openFirst(svc)
  await type(firstWords(el), 'Scores')
  svc.hook = () => http(409, 'needs_fields'); await click(btn(el, 'Review Space'))
  assert.match(say(el), /what each entry should remember/); assert.equal(firstWords(el).value, 'Scores'); none(box(el))
  svc.hook = null; await click(btn(el, 'Review Space'))
  Date.now = () => NOW + 120000; await poll(ctx); await yes(el)
  assert.equal(btn(box(el), 'Create Space').disabled, true); assert.deepEqual(ops(svc), ['first_preview', 'first_preview'])
  await click(btn(el, 'Review it again'))
  svc.hook = () => new Error('lost receipt'); await yes(el); await poll(ctx)
  assert.match(say(el), /may already be saved/); none(box(el))
  assert.deepEqual(ops(svc), ['first_preview', 'first_preview', 'first_cancel', 'first_preview', 'first_confirm'])
})

test('first use: HOLD, loss of admission or a new connection clears the review and cannot approve the old draft', async () => {
  for (const step of ['preview', 'confirm', 'cancel', 'status', 'epoch', 'profile']) {
    const svc = service(); svc.built = CANON.game
    const script = firstScript(svc); const { el, ctx } = await openFirst(svc, script)
    await type(firstWords(el), 'My private words')
    svc.hook = b => b.op === `first_${step}` ? http(409, 'held') : null
    await click(btn(el, 'Review Space'))
    if (step === 'confirm') await yes(el)
    if (step === 'cancel') await click(btn(box(el), 'Cancel'))
    if (step === 'status') { script['/spaces/status'] = { ...FIRST, first_use: false }; await poll(ctx) }
    if (step === 'epoch') { sdk.__bumpEpoch(); await yes(el) }
    if (step === 'profile') { await act(async () => sdk.host.state.profile.set('other')); await settle() }
    none(box(el)); assert.doesNotMatch(el.innerHTML, /My private words|Ruby would create this/)
    if (['preview', 'confirm', 'cancel'].includes(step)) assert.match(q(el, '[data-rc=spaces-fail]').textContent, /paused or stopped/)
    if (['epoch', 'profile'].includes(step)) assert.deepEqual(ops(svc), ['first_preview'])
    assert.equal(svc.db.size, 0); none(ops(svc).some((op) => !op.startsWith('first_')))
    await unmountLast(); sdk.host.state.profile.set('ruby')
  }
})

test('first use: leaving while preview is pending withdraws that answer, not a later review', async () => {
  const svc = service(); const { el } = await openFirst(svc)
  let finish
  svc.hook = b => {
    svc.hook = null; svc.calls.pop(); const reply = svc.handle(b)
    return new Promise(resolve => { finish = () => resolve(reply) })
  }
  await click(pack(el)); const [old] = svc.tokens.keys()
  await click(btn(el, 'Not now')); await nav.openPlace(el, 'spaces'); await click(q(el, '[data-template=Subscriptions]'))
  await act(async () => finish()); await settle()
  assert.deepEqual(svc.calls.at(-1), { op: 'first_cancel', token: old })
  assert.equal(lines(el)[0], 'Name: Subscriptions'); assert.equal(svc.tokens.size, 1); assert.equal(svc.db.size, 0)
})

test('first use: a pending preview or receipt cannot move a draft, token or id across connections', async () => {
  for (const hold of ['first_preview', 'first_confirm']) {
    const svc = service(); svc.built = CANON.game
    const { el } = await openFirst(svc)
    await type(firstWords(el), 'Private scores')
    let finish
    svc.hook = b => {
      if (b.op !== hold) return null
      return new Promise(resolve => { finish = () => resolve(hold === 'first_confirm' ? { ok: true, id: 'spc_123456789abc', rev: 1 }
        : { ok: true, token: 'a'.repeat(32), change: { kind: 'create', definition: CANON.game }, summary: 'Private review', expires: NOW / 1000 + 120 }) })
    }
    await click(btn(el, 'Review Space'))
    if (hold === 'first_confirm') await yes(el)
    sdk.__bumpEpoch(); await act(async () => finish()); await settle()
    none(box(el)); assert.doesNotMatch(el.innerHTML, /Private scores|Private review/)
    assert.deepEqual(ops(svc), hold === 'first_preview' ? ['first_preview'] : ['first_preview', 'first_confirm'])
    await unmountLast()
  }
})

test('first use: status may see the save before its receipt, or a stale first-use status may arrive afterward', async () => {
  const svc = service(); const script = firstScript(svc); const { el, ctx } = await openFirst(svc, script)
  let receipt, status
  await click(pack(el))
  svc.hook = b => {
    svc.hook = null; svc.calls.pop(); const reply = svc.handle(b)
    return new Promise(resolve => { receipt = () => resolve(reply) })
  }
  await yes(el); await poll(ctx)
  assert.equal(btn(box(el), 'Create Space').disabled, true)
  assert.deepEqual(ops(svc), ['first_preview', 'first_confirm'])
  script['/spaces/status'] = () => new Promise(resolve => { status = () => resolve(FIRST) })
  let pending
  await act(async () => { pending = ctx.poll() })
  await act(async () => receipt()); await settle()
  await act(async () => { status(); await pending }); await settle()
  assert.equal(q(el, 'h1').textContent, 'Packing list')
  assert.deepEqual(ops(svc), ['first_preview', 'first_confirm', 'show']); assert.equal(svc.db.size, 1)
})

// ---------------------------------------------------------------- the list

test('the list: pinned first, day rules, hidden and archived kept apart, and an empty start', async (t) => {
  // The list uses new Date().getDay(), which the suite's Date.now stub alone does not freeze.
  t.mock.timers.enable({ apis: ['Date'], now: NOW })
  const d = (t) => def(t, [F('name', 'Name', 'text')], [W('table', 'All')])
  const svc = service([[d('Plain')], [d('Pinned'), [], { pinned: true }], [d('Work days'), [], { visibility: 'weekdays' }], [d('Days off'), [], { visibility: 'weekends' }], [d('Tucked'), [], { visibility: 'hidden' }], [d('Old one'), [], { archived: true }]])
  const { el } = await openSpaces(svc)
  const names = (n) => all(n, '[data-space] strong').map((x) => x.textContent)
  assert.deepEqual(names(q(el, '[data-rc=spaces] > ul')), ['Pinned', 'Plain', 'Work days'])
  assert.deepEqual(names(q(el, '[data-rc=spaces-later]')), ['Days off'])
  assert.deepEqual(names(q(el, '[data-rc=spaces-hidden]')), ['Tucked'])
  assert.doesNotMatch(el.textContent, /Old one/)
  const old = q(el, '[data-rc=spaces-archived]')
  await act(async () => { old.open = true; old.dispatchEvent(new window.Event('toggle')) }); await settle()
  assert.deepEqual(names(old), ['Old one'])
  assert.deepEqual(svc.calls.at(-1), { op: 'list', archived: true })
  assert.deepEqual([0, 1, 5, 6].map((day) => [mod.spaceToday({ visibility: 'weekdays' }, day), mod.spaceToday({ visibility: 'weekends' }, day)]), [[false, true], [true, false], [true, false], [false, true]])
  await act(async () => roots.pop().unmount()); document.body.innerHTML = ''
  const empty = await openSpaces(service())
  assert.match(empty.el.textContent, /Nothing here yet/)
  assert.ok(q(empty.el, '[data-rc=spaces-new]'))
})

// ---------------------------------------------------------------- creating

test('describe -> exact review -> confirm: the words go to Ruby, nothing is made before the press, and it opens', async () => {
  const svc = service()
  svc.built = CANON.business
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]'))
  assert.equal(document.activeElement.textContent, 'New Space', 'focus goes to the new heading')
  await type(labelled(el, 'What do you want to keep track of?'), '  Track clients by stage ')
  await click(btn(el, 'Review Space'))
  assert.deepEqual(previews(svc), [{ kind: 'describe', text: 'Track clients by stage' }])
  assert.equal(svc.db.size, 0)
  assert.equal(document.activeElement, box(el))
  assert.match(box(el).textContent, /Ruby would create this\./)
  assert.deepEqual(lines(el), ['Name: Client pipeline', 'Field: Name (short text)', 'Field: Stage (choice: New, Won)', 'Part: Board \u201cClient pipeline\u201d, using Stage', 'Part: Form \u201cAdd entry\u201d'])
  const token = [...svc.tokens.keys()][0]
  const go = q(box(el), '[data-rc=confirm-yes]')
  await act(async () => { for (let i = 0; i < 2; i++) go.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle()
  assert.deepEqual(svc.calls.filter((c) => c.op === 'confirm'), [{ op: 'confirm', token }], 'two presses, one confirm')
  assert.equal(svc.db.size, 1)
  assert.equal(q(el, 'h1').textContent, 'Client pipeline')
  assert.equal(say(el), 'Created.')
})

test('cancel tells Ruby, changes nothing, keeps the words and gives focus back', async () => {
  const svc = service()
  svc.built = CANON.game
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]'))
  await type(labelled(el, 'What do you want to keep track of?'), 'Scores')
  btn(el, 'Review Space').focus()
  await click(btn(el, 'Review Space'))
  await click(q(box(el), '[data-rc=confirm-no]'))
  none(box(el))
  assert.deepEqual(ops(svc).slice(-2), ['preview', 'cancel'])
  assert.equal(svc.db.size, 0)
  assert.equal(labelled(el, 'What do you want to keep track of?').value, 'Scores')
  assert.equal(document.activeElement, btn(el, 'Review Space'))
})

test('leaving with a review open withdraws it', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  await click(btn(el, 'Pin'))
  assert.equal(svc.tokens.size, 1)
  await nav.openPlace(el, 'home')
  assert.equal(svc.tokens.size, 0)
  assert.equal(svc.db.get('spc_all').rev, 1)
})

test('templates: every one is a valid definition, together they use all ten parts, and one is made through a review', async () => {
  for (const [about, d] of mod.SPACE_TEMPLATES) { assert.equal(mod.spaceProblem(d), null, d.title); assert.ok(about) }
  assert.deepEqual([...new Set(mod.SPACE_TEMPLATES.flatMap(([, d]) => d.widgets.map((w) => w.type)))].sort(), Object.keys(mod.SPACE_PARTS).sort())
  const svc = service()
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]')); await click(q(el, '[data-value=templates]'))
  await click(q(el, '[data-template=Subscriptions]'))
  assert.deepEqual(previews(svc), [{ kind: 'create', definition: mod.SPACE_TEMPLATES[1][1] }])
  await yes(el)
  assert.equal(q(el, 'h1').textContent, 'Subscriptions')
  assert.deepEqual(all(el, '[data-widget]').map((x) => x.dataset.widget), ['summary', 'chart', 'form', 'table'])
})

test('build by hand: fields, choices, parts and order become one definition; mistakes are said before Ruby is asked', async () => {
  const svc = service()
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]')); await click(q(el, '[data-value=build]'))
  await click(btn(el, 'Review Space'))
  assert.match(q(el, '[role=alert]').textContent, /name of up to 100/)
  await type(labelled(el, 'Name of the Space'), 'Trips')
  await click(btn(el, 'Add a field'))
  const line = () => all(el, '[data-rc=space-field]').at(-1)
  await type(labelled(line(), 'Field name'), 'Class')
  await type(labelled(line(), 'Kind'), 'enum')
  await click(btn(el, 'Review Space'))
  assert.match(q(el, '[role=alert]').textContent, /needs at least one choice/)
  await type(labelled(line(), 'Choices, one on each line'), 'Train\n Plane \n')
  await click(btn(el, 'Add a part'))
  const p = () => all(el, '[data-rc=space-part]').at(-1)
  await type(labelled(p(), 'Part'), 'board')
  await type(labelled(p(), 'Title'), 'By class')
  await click(btn(el, 'Review Space'))
  assert.match(q(el, '[role=alert]').textContent, /needs a field of type choice/)
  assert.deepEqual(previews(svc), [])
  const uses = labelled(p(), 'Uses the field')
  await type(uses, [...uses.options].find((o) => o.textContent === 'Class').value)
  await click(btn(p(), 'Move By class up'))
  await click(btn(el, 'Review Space'))
  assert.deepEqual(previews(svc), [{ kind: 'create', definition: def('Trips', [F('name', 'Name', 'text'), F('class_field', 'Class', 'enum', ['Train', 'Plane'])], [W('table', 'All entries'), W('board', 'By class', 'class_field'), W('form', 'Add an entry')]) }])
})

test('field keys: safe, unique, never a reserved word', () => {
  const taken = new Set(['name'])
  assert.deepEqual([mod.spaceKey('Name', taken), mod.spaceKey('Caf\u00e9 bill!', taken), mod.spaceKey('2nd try', taken), mod.spaceKey('\u540d\u524d', taken), mod.spaceKey('constructor', taken)], ['name_2', 'cafe_bill', 'nd_try', 'field', 'constructor_field'])
  assert.match(mod.spaceKey('x'.repeat(100), new Set(['x'.repeat(28)])), /^[a-z][a-z0-9_]{0,31}$/)
})

test('paste: a template is checked whole before Ruby sees it; anything extra, broken or too large is refused', async () => {
  const svc = service()
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]')); await click(q(el, '[data-value=paste]'))
  const area = () => labelled(el, 'Template text')
  for (const [text, want] of [['not json', /not a Space template/], [JSON.stringify({ ...CANON.game, rows: [] }), /cannot contain/], [JSON.stringify({ ...CANON.game, widgets: [{ type: 'html', title: 'x' }] }), /not one this page knows/],
    [JSON.stringify({ ...CANON.game, widgets: [{ ...W('table', 'x'), url: 'https://example.com' }] }), /not one this page knows/], [JSON.stringify(CANON.game) + ' '.repeat(33000), /not a Space template/]]) {
    await type(area(), text); await click(btn(el, 'Review template'))
    assert.match(q(el, '[role=alert]').textContent, want)
  }
  assert.deepEqual(previews(svc), [])
  await type(area(), JSON.stringify(CANON.game)); await click(btn(el, 'Review template'))
  assert.deepEqual(previews(svc), [{ kind: 'create', definition: CANON.game }])
})

// ---------------------------------------------------------------- the parts

test('the five frozen example Spaces open, empty, with an add form and a way to reach every entry', async () => {
  for (const [name, d] of Object.entries(CANON)) {
    const { el } = await openOne(service([[d, [], { id: 'spc_0123456789ab' }]]), 'spc_0123456789ab')
    assert.equal(q(el, 'h1').textContent, d.title, name)
    assert.deepEqual(all(el, '[data-widget]').map((x) => x.dataset.widget), d.widgets.map((w) => w.type))
    assert.ok(q(part(el, 'form'), 'form'))
    assert.ok(q(el, '[data-rc=spaces-entries]'), 'no table part: All entries stands in')
    await act(async () => roots.pop().unmount()); document.body.innerHTML = ''
  }
})

test('all ten parts draw the same entries', async () => {
  const { el } = await openOne(lived())
  assert.deepEqual(all(el, '[data-widget]').map((x) => x.dataset.widget), ALL_PARTS.map((w) => w.type))
  assert.deepEqual(all(part(el, 'table'), 'tr[data-row=r1] td').slice(0, 8).map((x) => x.textContent), ['Ada', 'Lovelace', 'New', '1,250.50', '3', 'Jan 5, 2027', 'Yes', 'First line\nSecond line'])
  assert.deepEqual(all(part(el, 'table'), 'tr[data-row=r3] td').slice(0, 4).map((x) => x.textContent), ['Edsger', '\u2014', '\u2014', '\u2014'])
  assert.deepEqual(all(part(el, 'checklist'), 'input').map((x) => x.checked), [true, false, false])
  assert.equal(q(part(el, 'note'), 'article p').textContent, 'First line\nSecond line')
  assert.deepEqual(all(part(el, 'board'), '.rc-sp-col').map((c) => [c.getAttribute('aria-label'), ...all(c, 'strong').map((s) => s.textContent)]), [['New, 1', 'Ada'], ['Talking, 0'], ['Won, 1', 'Grace'], ['Not set, 1', 'Edsger']])
  assert.deepEqual(all(part(el, 'chart'), 'li').map((x) => [x.querySelector('.rc-sp-bar-name').textContent, x.querySelector('strong').textContent]), [['New', '1,250.50'], ['Won', '0.29']])
  assert.match(part(el, 'summary').textContent, /1,250\.79 total.*2 entries/)
  assert.deepEqual(all(part(el, 'counter'), 'output').map((x) => x.textContent), ['3', '1.5', '0'])
  const bar = q(part(el, 'progress'), '[role=progressbar]')
  assert.deepEqual([bar.getAttribute('aria-valuenow'), bar.getAttribute('aria-valuemax'), bar.getAttribute('aria-valuetext')], ['1', '3', '1 of 3 done'])
  assert.match(part(el, 'quiz').textContent, /Question 1 of 2/)
  none(q(el, '[data-rc=spaces-entries]'), 'a table and a form are there already')
})

test('chart rules: dates by month past twelve, the largest eleven and the rest together, minus amounts keep their sign', () => {
  const field = F('worth', 'Worth', 'money')
  const make = (extra, rows) => ({ definition: def('x', [F('name', 'Name', 'text'), field, ...extra], [W('table', 'x')]), rows: rows.map((values, i) => ({ id: i + 1, values })) })
  const many = mod.spaceChart(make([], Array.from({ length: 14 }, (_, i) => ({ name: `n${i}`, worth: (i + 1) * 100 }))), W('chart', 'c', 'worth'))
  assert.deepEqual([many.bars.length, many.bars[0].label, many.bars[11]], [12, 'n13', { label: '3 others', value: 600 }])
  const due = F('due', 'Due', 'date')
  const months = mod.spaceChart(make([due], Array.from({ length: 14 }, (_, i) => ({ worth: 1, due: `2026-${i < 7 ? '01' : '02'}-${String(i + 1).padStart(2, '0')}` }))), W('chart', 'c', 'worth', 'due'))
  assert.deepEqual(months.bars, [{ label: 'Jan 2026', value: 7 }, { label: 'Feb 2026', value: 7 }])
  assert.deepEqual(mod.spaceChart(make([due], [{ worth: 5, due: '2026-02-01' }, { worth: 7, due: '2026-01-31' }]), W('chart', 'c', 'worth', 'due')).bars.map((b) => b.label), ['Jan 31, 2026', 'Feb 1, 2026'])
  assert.equal(mod.spaceText(field, -5), '\u22120.05')
})

test('typed values: money is whole cents without rounding; bad input is named', () => {
  const p = (type, raw, options) => mod.spaceParse(F('x', 'X', type, options), raw)
  assert.deepEqual(['19.99', '1,234.5', '0.29', '-0.05', '12', ''].map((x) => p('money', x).v), [1999, 123450, 29, -5, 1200, null])
  for (const x of ['1.999', '1,5', '$5', '1e3', 'NaN', '99999999999999999']) assert.ok(p('money', x).error, x)
  assert.deepEqual(['3.5', '-2', '1,000', '1e3'].map((x) => p('number', x).v), [3.5, -2, 1000, 1000])
  for (const x of ['abc', 'Infinity', '1e999', '9007199254740993']) assert.ok(p('number', x).error, x)
  assert.equal(p('date', '2026-02-28').v, '2026-02-28')
  assert.ok(p('date', '2026-02-30').error)
  assert.ok(p('enum', 'c', ['a', 'b']).error)
  assert.ok(p('text', 'x'.repeat(2001)).error)
  assert.equal(p('note', ' keep\n spaces ').v, ' keep\n spaces ')
  assert.deepEqual([mod.spaceMoney(123456789), mod.spaceMoney(5)], ['1,234,567.89', '0.05'])
})

test('add: only what was filled in is sent, typed; the form empties once saved and bad input stays put', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  const form = () => q(part(el, 'form'), 'form')
  await click(btn(form(), 'Review entry'))
  assert.match(q(form(), '[role=alert]').textContent, /at least one field/)
  await type(labelled(form(), 'Name'), 'Alan'); await type(labelled(form(), 'Worth'), '12.345')
  await click(btn(form(), 'Review entry'))
  const worth = labelled(form(), 'Worth')
  assert.equal(worth.getAttribute('aria-invalid'), 'true')
  assert.match(document.getElementById(worth.getAttribute('aria-describedby')).textContent, /Enter an amount/)
  assert.deepEqual(previews(svc), [])
  await type(worth, '19.99'); await type(labelled(form(), 'Stage'), 'Talking')
  await click(btn(form(), 'Review entry'))
  assert.deepEqual(previews(svc), [{ kind: 'add', values: { name: 'Alan', stage: 'Talking', worth: 1999, paid: false }, id: 'spc_all', rev: 1 }])
  assert.deepEqual(lines(el), ['Name: Alan', 'Stage: Talking', 'Worth: 19.99', 'Paid: No'])
  assert.equal(labelled(form(), 'Name').disabled, true, 'what is reviewed cannot be edited underneath')
  await yes(el)
  assert.equal(say(part(el, 'form')), 'Added.')
  assert.equal(labelled(form(), 'Name').value, '')
  assert.match(part(el, 'board').textContent, /Alan/)
})

test('a saved change in one part never empties what is typed in another', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  const name = () => labelled(q(part(el, 'form'), 'form'), 'Name')
  await type(name(), 'One'); await click(btn(part(el, 'form'), 'Review entry')); await yes(el)
  await type(name(), 'Half typed')
  await click(btn(el, 'Pin')); await yes(el)
  assert.equal(name().value, 'Half typed')
})

test('table: edit sends only the difference, clearing sends null, remove asks first, sorting saves nothing', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  const table = () => part(el, 'table')
  await click(btn(table(), 'Edit Ada'))
  const form = q(table(), 'form')
  await click(btn(form, 'Review change'))
  assert.match(q(form, '[role=alert]').textContent, /Nothing is different/)
  await type(labelled(form, 'Points'), '4'); await type(labelled(form, 'Due'), '')
  await click(btn(form, 'Review change'))
  assert.deepEqual(previews(svc).at(-1), { kind: 'update', row: 'r1', values: { points: 4, due: null }, id: 'spc_all', rev: 1 })
  assert.deepEqual(lines(el), ['Entry: Ada', 'Points: 3 \u2192 4', 'Due: Jan 5, 2027 \u2192 empty'])
  await yes(el)
  none(q(table(), 'form'), 'the editor closes once saved')
  await click(btn(table(), 'Remove Grace'))
  assert.deepEqual([box(el).textContent.includes('Remove this entry?'), lines(el)[0]], [true, 'Name: Grace'])
  assert.equal(svc.db.get('spc_all').rows.length, 3)
  await yes(el)
  assert.deepEqual(all(table(), 'tr[data-row]').map((r) => r.dataset.row), ['r1', 'r3'])
  assert.equal(say(table()), 'Removed.')
  btn(table(), 'Remove Edsger').focus()
  await click(btn(table(), 'Remove Edsger')); await yes(el); await act(async () => { await new Promise((r) => setTimeout(r, 300)) })
  assert.ok(document.activeElement === q(table(), '[data-rc=spaces-msg]'), 'the button is gone, so focus goes to what came of it')
  await click(btn(el, 'Undo last change')); await yes(el)
  const before = svc.calls.length
  const sort = q(table(), 'th button')
  await click(sort); await click(sort)
  assert.deepEqual([all(table(), 'tr[data-row]').map((r) => r.dataset.row), q(table(), 'th').getAttribute('aria-sort')], [['r3', 'r1'], 'descending'])
  assert.equal(svc.calls.length, before)
})

test('checklist, board (list and drag), counter and notes all go through the same review', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  await click(all(part(el, 'checklist'), 'input')[1])
  assert.deepEqual(lines(el), ['Entry: Grace', 'Paid: No \u2192 Yes'])
  assert.equal(all(part(el, 'checklist'), 'input')[1].checked, false, 'not ticked before it is saved')
  await yes(el)
  assert.equal(all(part(el, 'checklist'), 'input')[1].checked, true)
  await type(q(part(el, 'board'), 'select[aria-label="Move Ada to"]'), 'Won')
  assert.deepEqual(previews(svc).at(-1).values, { stage: 'Won' })
  await yes(el)
  const fire = async (n, kind) => { await act(async () => { n.dispatchEvent(new window.Event(kind, { bubbles: true, cancelable: true })) }); await settle() }
  await fire(q(part(el, 'board'), '[data-row=r2]'), 'dragstart')
  const col = all(part(el, 'board'), '.rc-sp-col')[1]
  await fire(col, 'dragover'); assert.equal(col.dataset.over, 'true')
  await fire(col, 'drop')
  assert.deepEqual(previews(svc).at(-1), { kind: 'update', row: 'r2', values: { stage: 'Talking' }, id: 'spc_all', rev: 3 })
  await yes(el)
  const c = () => part(el, 'counter')
  const before = svc.calls.length
  for (const x of ['One more for Ada', 'One more for Ada', 'One less for Ada']) await click(btn(c(), x))
  assert.equal(svc.calls.length, before, 'presses add up here')
  await click(btn(c(), 'Review change')); assert.deepEqual(previews(svc).at(-1).values, { points: 4 })
  await yes(el)
  assert.equal(q(c(), 'output').textContent, '4')
  await click(btn(part(el, 'note'), 'Write a note'))
  await type(labelled(part(el, 'note'), 'Memo'), 'New thought'); await click(btn(part(el, 'note'), 'Review note')); await yes(el)
  assert.match(part(el, 'note').textContent, /New thought/)
  none(q(part(el, 'note'), 'form'))
})

test('quiz: checks on the page, forgives case and spacing, counts, starts again, and never writes', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  const before = svc.calls.length
  const quiz = () => part(el, 'quiz')
  await type(q(quiz(), 'input'), '  LOVELACE. '); await click(btn(quiz(), 'Check'))
  assert.match(quiz().textContent, /Right\. The answer is Lovelace/)
  await click(btn(quiz(), 'Next question')); await click(btn(quiz(), 'Show the answer'))
  assert.match(quiz().textContent, /The answer is Hopper/)
  await click(btn(quiz(), 'See the result'))
  assert.match(quiz().textContent, /1 of 2 right/)
  await click(btn(quiz(), 'Start again'))
  assert.match(quiz().textContent, /Question 1 of 2/)
  assert.equal(svc.calls.length, before)
})

// ---------------------------------------------------------------- the Space itself

test('customize by words and by hand: the review lists the differences, keys survive renaming, the editor closes', async () => {
  const svc = service([[CANON.game, [{ id: 'r1', values: { name: 'Ada', points: 3 } }], { id: 'spc_g' }]])
  svc.built = { ...CANON.game, widgets: [...CANON.game.widgets, W('chart', 'Standings', 'points')] }
  const { el } = await openOne(svc, 'spc_g')
  await click(btn(el, 'Customize'))
  await type(labelled(el, 'Say what to change'), 'add a chart'); await click(btn(el, 'Review change'))
  assert.deepEqual(previews(svc), [{ kind: 'redesign', text: 'add a chart', id: 'spc_g', rev: 1 }])
  assert.deepEqual(lines(el), ['New part: Chart \u201cStandings\u201d, using Points'])
  await yes(el)
  assert.ok(part(el, 'chart')); assert.equal(say(el), 'Saved.')
  none(q(el, '[data-rc=space-editor]'))
  await click(btn(el, 'Customize'))
  const editor = () => q(el, '[data-rc=space-editor]')
  await click(btn(editor(), 'Review changes'))
  assert.match(q(editor(), '[role=alert]').textContent, /Nothing is different/)
  await type(labelled(all(editor(), '[data-rc=space-field]')[1], 'Field name'), 'Score')
  await click(btn(editor(), 'Remove Standings'))
  await click(btn(editor(), 'Review changes'))
  assert.equal(previews(svc).at(-1).definition.fields[1].key, 'points')
  assert.deepEqual(lines(el), ['Field: Points (number) \u2192 Score (number)', 'New part: Counter \u201cScorekeeper\u201d, using Score', 'Removed part: Counter \u201cScorekeeper\u201d, using Points', 'Removed part: Chart \u201cStandings\u201d, using Points'])
  await yes(el)
  assert.equal(svc.db.get('spc_g').rows[0].values.points, 3)
})

test('a layout changed elsewhere stops a hand edit until it starts from the current one', async () => {
  const svc = service([[CANON.game, [], { id: 'spc_g' }]])
  const { ctx, el } = await openOne(svc, 'spc_g')
  await click(btn(el, 'Customize'))
  const s = svc.db.get('spc_g'); s.definition = { ...s.definition, title: 'Renamed' }; s.rev += 1
  await poll(ctx)
  const editor = q(el, '[data-rc=space-editor]')
  assert.equal(btn(editor, 'Review changes').disabled, true)
  await click(btn(editor, 'Start from the current layout'))
  assert.equal(labelled(editor, 'Name of the Space').value, 'Renamed')
  assert.equal(btn(editor, 'Review changes').disabled, false)
})

test('pin, show, undo, copy, archive and restore are reviewed changes with the current id and version', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  await click(btn(el, 'Undo last change'))
  assert.equal(say(el), 'There is nothing to undo.')
  await click(btn(el, 'Pin')); assert.deepEqual(lines(el), ['Pinned: Yes', 'Shown: Every day']); await yes(el)
  await type(labelled(el, 'Show'), 'weekends'); await yes(el)
  assert.deepEqual(previews(svc).slice(1), [{ kind: 'preferences', pinned: true, visibility: 'always', id: 'spc_all', rev: 1 }, { kind: 'preferences', pinned: true, visibility: 'weekends', id: 'spc_all', rev: 2 }])
  await click(btn(part(el, 'table'), 'Remove Grace')); await yes(el)
  await click(btn(el, 'Undo last change')); await yes(el)
  assert.deepEqual([say(el), all(part(el, 'table'), 'tr[data-row]').length], ['Undone.', 3])
  await click(btn(el, 'Archive')); await yes(el)
  assert.deepEqual(all(q(el, '.rc-sp-tools'), 'button').map((b) => b.textContent), ['Restore', 'Make a copy', 'Template'])
  assert.ok(all(el, '[data-widget] input[type=checkbox]').every((x) => x.disabled))
  none(all(part(el, 'table'), 'td button').length, 'an archived Space is for reading')
  await click(btn(el, 'Restore')); await yes(el)
  await click(btn(el, 'Make a copy')); await yes(el)
  assert.equal(svc.db.size, 2); assert.equal(say(el), 'This is the copy.')
  assert.equal(svc.calls.filter((c) => c.op === 'show').at(-1).id, [...svc.db.keys()][1])
})

test('template: the layout only, copied through the host, with a plain word when copying fails', async () => {
  const svc = lived()
  const { ctx, el } = await openOne(svc)
  let copied = null
  ctx.os = { writeClipboard: async (t) => { copied = t; return true } }
  await click(btn(el, 'Template'))
  const text = q(el, 'textarea[aria-label="Template text"]').value
  assert.deepEqual(JSON.parse(text), svc.db.get('spc_all').definition)
  assert.doesNotMatch(text, /Lovelace/)
  await click(btn(el, 'Copy template')); assert.equal(copied, text); assert.match(el.textContent, /Copied\./)
  ctx.os.writeClipboard = async () => { throw new Error('no') }
  await click(btn(el, 'Copy template')); assert.match(el.textContent, /Could not copy/)
})

test('what Ruby adds is dated, sourced, read-only and goes away when Ruby withdraws it', async () => {
  const svc = lived()
  svc.db.get('spc_all').projection = { source: 'goals', as_of: Math.floor(NOW / 1000), items: [{ title: 'Run <b>5k</b>', status: 'On track' }] }
  const { ctx, el } = await openOne(svc)
  const card = q(el, '[data-rc=spaces-projection]')
  assert.match(card.textContent, /From your goals, as of .*Run <b>5k<\/b>On track/)
  none(q(card, 'button, input, b'))
  svc.db.get('spc_all').projection = null
  await poll(ctx)
  none(q(el, '[data-rc=spaces-projection]'))
})

test('more than fifty entries: said plainly, read page by page at one version', async () => {
  const rows = Array.from({ length: 120 }, (_, i) => ({ id: `r${i}`, values: { name: `n${i}`, points: 1 } }))
  const svc = service([[def('Big', CANON.game.fields, [W('summary', 'Sum', 'points'), W('table', 'All')]), rows, { id: 'spc_big' }]])
  const { ctx, el } = await openOne(svc, 'spc_big')
  assert.match(q(el, '[data-rc=spaces-pages]').textContent, /Showing 50 of 120.*Totals and charts cover only these/)
  assert.match(part(el, 'summary').textContent, /50 total.*Only the first 50 of 120/)
  let bumped = false
  svc.hook = (b) => { if (b.offset === 50 && !bumped) { bumped = true; svc.db.get('spc_big').rev += 1 } return null }
  await click(btn(el, 'Show all'))
  assert.deepEqual(svc.calls.slice(2).map((c) => c.offset || 0), [0, 50, 0, 50, 100], 'a change half-way starts over')
  none(q(el, '[data-rc=spaces-pages]'))
  assert.match(part(el, 'summary').textContent, /120 total/)
  await poll(ctx)
  assert.equal(all(part(el, 'table'), 'tr[data-row]').length, 120, 'a quiet poll keeps every page')
})

// ---------------------------------------------------------------- when things go wrong

test('a stale change is refused, the current version is read, typed text stays, and a clash is named before overwriting', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  await click(btn(part(el, 'table'), 'Edit Ada'))
  const form = () => q(part(el, 'table'), 'form')
  await type(labelled(form(), 'Points'), '10')
  const s = svc.db.get('spc_all'); s.rows[0].values.points = 7; s.rev += 1       // from a phone
  s.rows[0].values.stage = 'Won'
  await click(btn(form(), 'Review change'))
  none(box(el)); assert.match(say(el), /changed somewhere else/)
  assert.equal(labelled(form(), 'Stage').value, 'Won', 'a field nobody touched shows what Ruby has now')
  assert.equal(labelled(form(), 'Points').value, '10')
  const n = previews(svc).length
  await click(btn(form(), 'Review change'))
  assert.match(q(form(), '[role=alert]').textContent, /Points is now 7/)
  assert.equal(previews(svc).length, n)
  await click(btn(form(), 'Review change'))
  assert.deepEqual(lines(el), ['Entry: Ada', 'Points: 7 \u2192 10'])
  await yes(el)
  assert.equal(s.rows[0].values.points, 10)
})

test('a refused confirm says nothing was changed; an unanswered one never claims either way and is not repeated', async () => {
  const svc = lived()
  const { ctx, el } = await openOne(svc)
  await click(btn(el, 'Pin'))
  svc.db.get('spc_all').rev += 1
  await yes(el)
  none(box(el)); assert.match(say(el), /Nothing was changed/)
  await click(btn(el, 'Pin'))
  svc.hook = (b) => { if (b.op !== 'confirm') return null; svc.hook = null; svc.handle(b); return new Error('socket closed') }
  await yes(el)
  assert.match(say(el), /may or may not be saved/)
  assert.equal(ctx.calls.filter((c) => c.body && c.body.op === 'confirm').length, 2, 'one refused, one lost, none sent again')
  assert.ok(btn(el, 'Unpin'), 'and what Ruby has now is shown')
})

test('a review that is not of what was asked cannot be confirmed', async () => {
  const good = { ok: true, token: 't'.repeat(32), summary: 'Pin it.', expires: Math.floor(NOW / 1000) + 120 }
  const want = { kind: 'preferences', id: 'spc_all', rev: 1, pinned: true, visibility: 'always' }
  for (const over of [{ change: { ...want, kind: 'archive' } }, { change: { ...want, id: 'spc_other' } }, { change: { ...want, rev: 2 } }, { change: { ...want, visibility: 'hidden' } }, { change: null }, { change: want, token: 'short' }, { change: want, expires: null }]) {
    const svc = lived()
    svc.hook = (b) => (b.op === 'preview' ? { ...good, ...over } : null)
    const { el } = await openOne(svc)
    await click(btn(el, 'Pin'))
    none(box(el)); assert.match(say(el), /cannot be confirmed/)
    none(svc.calls.some((c) => c.op === 'confirm'))
    await act(async () => roots.pop().unmount()); document.body.innerHTML = ''
  }
  const d = { id: 'spc_all', rev: 1, definition: CANON.game, rows: [{ id: 'r1', values: {} }] }
  const asked = { kind: 'update', id: 'spc_all', rev: 1, row: 'r1', values: { points: 1 } }
  assert.ok(mod.spaceReview({ ...good, change: asked }, asked, d, NOW))
  for (const c of [{ ...asked, row: 'r2' }, { ...asked, values: { other: 1 } }, { ...asked, values: { points: 'x' } }]) assert.equal(mod.spaceReview({ ...good, change: c }, asked, d, NOW), null)
})

test('a review runs out after two minutes: it cannot be confirmed, and can be asked for again', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  await click(btn(el, 'Pin'))
  Date.now = () => NOW + 120000
  await yes(el)
  assert.deepEqual(svc.calls.filter((c) => c.op === 'confirm'), [])
  assert.equal(q(box(el), '[data-rc=confirm-yes]').disabled, true)
  await click(btn(box(el), 'Review it again'))
  assert.equal(q(box(el), '[data-rc=confirm-yes]').disabled, false)
  await yes(el)
  assert.equal(svc.db.get('spc_all').pinned, true)
})

test('no answer keeps the last view, locked; a refused read takes it off the page', async () => {
  const svc = lived()
  const { ctx, el } = await openOne(svc)
  svc.hook = () => new Error('socket closed')
  await poll(ctx)
  assert.match(q(el, '[data-rc=spaces-fail]').textContent, /did not answer/)
  assert.ok(part(el, 'table')); assert.equal(btn(el, 'Pin').disabled, true)
  svc.hook = null
  await poll(ctx)
  none(q(el, '[data-rc=spaces-fail]')); assert.equal(btn(el, 'Pin').disabled, false)
  svc.hook = () => ({ ok: false, code: 'forbidden' })
  await poll(ctx)
  assert.doesNotMatch(el.textContent, /Lovelace|Ada/)
  assert.match(q(el, '[data-rc=spaces-fail]').textContent, /did not accept this connection/)
})

test('a malformed answer is never half drawn', async () => {
  const good = lived().handle({ op: 'show', id: 'spc_all' }).space
  assert.ok(mod.spaceDetail(good, 'spc_all'))
  for (const over of [{ id: 'other' }, { rev: 0 }, { offset: 50 }, { total: -1 }, { visibility: 'sometimes' }, { projection: { source: 'goals' } }, { rows: [ROWS[0], ROWS[0]] }, { rows: [{ id: 'r1', values: { worth: 1.5 } }] },
    { rows: Array.from({ length: 51 }, (_, i) => ({ id: `r${i}`, values: {} })) }, { definition: { ...good.definition, widgets: [{ type: 'script', title: 'x' }] } }]) assert.equal(mod.spaceDetail({ ...good, ...over }, 'spc_all'), null, JSON.stringify(over).slice(0, 60))
  const svc = lived()
  svc.hook = (b) => (b.op === 'show' ? { ok: true, space: { ...good, rows: 'x' } } : null)
  const { el } = await openOne(svc)
  none(part(el, 'table')); assert.ok(q(el, '[data-rc=spaces-fail]'))
})

test('another profile or another connection: nothing private stays, nothing is sent, late answers are dropped', async () => {
  let svc = lived()
  let { el } = await openOne(svc)
  await click(btn(el, 'Pin'))
  const n = svc.calls.length
  await act(async () => sdk.host.state.profile.set('other')); await settle()
  assert.doesNotMatch(el.textContent, /Lovelace/); none(q(el, '[data-rc=spaces]'))
  assert.equal(svc.calls.length, n)
  sdk.host.state.profile.set('ruby')
  await act(async () => roots.pop().unmount()); document.body.innerHTML = ''

  svc = lived();
  ({ el } = await openOne(svc))
  await click(btn(el, 'Pin'))
  sdk.__bumpEpoch()
  await yes(el)
  assert.deepEqual(svc.calls.filter((c) => c.op === 'confirm'), [], 'a review never crosses to another connection')
  none(box(el)); assert.equal(q(el, 'h1').textContent, 'Spaces')

  let finish = null
  const script = withSpaces(svc, { '/spaces/request': (b) => (b.op === 'show' ? new Promise((r) => { finish = () => r(svc.handle(b)) }) : svc.handle(b)) })
  await act(async () => roots.pop().unmount()); document.body.innerHTML = '';
  ({ el } = await mount(script))
  await nav.openPlace(el, 'spaces')
  await click(q(el, '[data-space=spc_all]')); await click(btn(el, '\u2190 All Spaces'))
  await act(async () => finish()); await settle()
  assert.equal(q(el, 'h1').textContent, 'Spaces')
})

test('a check still on its way when the connection changes is never offered for confirming', async () => {
  const svc = lived()
  let finish = null
  const { el } = await openOne(svc, 'spc_all', { '/spaces/request': (b) => (b.op === 'preview' ? new Promise((r) => { finish = () => r(svc.handle(b)) }) : svc.handle(b)) })
  await click(btn(el, 'Pin'))
  sdk.__bumpEpoch()
  await act(async () => finish()); await settle()
  none(box(el))
  await click(btn(el, 'Pin'))
  assert.equal(q(el, 'h1').textContent, 'Spaces', 'the next press starts over on the new connection')
})

test('no poll runs under an open review, and unknown codes are shown as codes, not guessed', async () => {
  const svc = lived()
  const { ctx, el } = await openOne(svc)
  await click(btn(el, 'Pin'))
  const n = svc.calls.length
  await poll(ctx)
  assert.equal(svc.calls.length, n); assert.ok(box(el))
  await click(q(box(el), '[data-rc=confirm-no]'))
  svc.hook = (b) => (b.op === 'preview' ? { ok: false, code: 'brand_new_code' } : null)
  await click(btn(el, 'Pin'))
  assert.equal(say(el), 'Ruby did not accept this. Nothing was changed.')
  assert.match(q(el, '[data-rc=spaces-msg] details').textContent, /Code: brand_new_code/)
})

// ---------------------------------------------------------------- lengths, counted as Ruby counts them

const LEAF = '\u{1F343}'   // one character, two UTF-16 units
const http = (status, code) => new Error(`${status}: ${JSON.stringify({ ok: false, code })}`)   // how the host reports a refusal

test('names of 100 characters outside the BMP are valid in lists, details, reviews and templates; 101 are not', async () => {
  const long = LEAF.repeat(100)
  const wide = def(long, [F('name', long, 'text'), F('stage', 'Stage', 'enum', [long, 'Won'])], [W('table', long), W('form', 'Add')])
  assert.equal(mod.spaceProblem(wide), null)
  for (const [over, want] of [[{ title: long + LEAF }, /name of up to 100/], [{ fields: [F('name', long + LEAF, 'text')], widgets: [W('table', 'x')] }, /field name.*100 characters/],
    [{ fields: [F('s', 'Stage', 'enum', [long + LEAF])], widgets: [W('table', 'x')] }, /choice.*100 characters/], [{ widgets: [W('table', long + LEAF)] }, /title.*100 characters/]]) assert.match(mod.spaceProblem({ ...wide, ...over }), want)
  const svc = service([[CANON.game], [wide, [{ id: 'r1', values: { name: long } }], { id: 'spc_wide' }]])
  const { el } = await openSpaces(svc)
  assert.deepEqual(all(el, '[data-space] strong').map((x) => x.textContent), ['Scorekeeper', long], 'one such name does not hide the list')
  await click(q(el, '[data-space=spc_wide]'))
  assert.equal(q(el, 'h1').textContent, long)
  await click(btn(el, 'Customize'))
  const editor = q(el, '[data-rc=space-editor]')
  await type(labelled(editor, 'Name of the Space'), `${LEAF.repeat(98)}ok`)
  await click(btn(editor, 'Review changes'))
  assert.deepEqual(lines(el), [`Name: ${long} \u2192 ${LEAF.repeat(98)}ok`])
  await yes(el)
  assert.equal(q(el, 'h1').textContent, `${LEAF.repeat(98)}ok`)
})

test('typed text and notes are counted in characters, and no box cuts them short on the way', async () => {
  const p = (type, raw) => mod.spaceParse(F('x', 'X', type), raw)
  assert.equal(p('text', LEAF.repeat(2000)).v, LEAF.repeat(2000)); assert.ok(p('text', LEAF.repeat(2001)).error)
  assert.equal(p('note', LEAF.repeat(8000)).v, LEAF.repeat(8000)); assert.ok(p('note', LEAF.repeat(8001)).error)
  const svc = lived()
  const { el } = await openOne(svc)
  await click(btn(el, 'Customize'))
  assert.deepEqual(all(el, '[data-rc=spaces] [maxlength]').map((n) => n.outerHTML), [], 'maxlength counts UTF-16 units, so it would cut a valid name')
  const form = q(part(el, 'form'), 'form')
  await type(labelled(form, 'Name'), LEAF.repeat(2001)); await click(btn(form, 'Review entry'))
  assert.match(form.textContent, /Keep this under 2,000 characters/); assert.deepEqual(previews(svc), [])
  await type(labelled(form, 'Name'), LEAF.repeat(2000)); await click(btn(form, 'Review entry'))
  assert.equal(previews(svc)[0].values.name, LEAF.repeat(2000))
  await yes(el)
  assert.ok(all(el, '[data-widget=table] button').some((b) => b.getAttribute('aria-label') === `Edit ${LEAF.repeat(79)}\u2026`), 'a shortened name never ends in half a character')
})

test('a description is counted in characters and refused with a reason, not cut', async () => {
  const svc = service(); svc.built = CANON.game
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]'))
  const words = () => labelled(el, 'What do you want to keep track of?')
  await type(words(), LEAF.repeat(2001)); await click(btn(el, 'Review Space'))
  assert.match(q(el, '[role=alert]').textContent, /under 2,000 characters/); assert.deepEqual(previews(svc), [])
  await type(words(), LEAF.repeat(2000)); await click(btn(el, 'Review Space'))
  assert.deepEqual(previews(svc), [{ kind: 'describe', text: LEAF.repeat(2000) }]); none(q(el, '.rc-sp-words [role=alert]'))
})

// ---------------------------------------------------------------- Ruby's own refusal codes

test('every code Ruby really sends gets words that fit it; only an unknown one gets the general sentence', () => {
  const say = mod.spaceError
  const general = say('brand_new_code')
  const real = `stale expired unknown_token new_event_required cancelled already_applied held disabled secret private_content data_loss would_lose_data limit too_large
    space_limit row_limit storage_full response_too_large ambiguous unsupported needs_fields needs_options no_change not_found row_not_found archived not_archived nothing_to_undo source_unavailable
    forbidden not_enrolled caller_unknown session_unverified wrong_profile not_ruby_profile wrong_origin actor_not_allowed op_not_allowed bad_context invalid_context
    needs_spaces spaces_unpinned contract_mismatch ruby_not_installed invalid_definition invalid_values invalid_change invalid_request invalid:payload invalid:op bad_request bad_json wrong_type unknown_op
    store_corrupt unsupported_store unsafe_storage unsafe_path no_workspace storage_error internal unavailable spaces_unavailable busy unreachable unreadable_answer`.split(/\s+/)
  assert.deepEqual(real.filter((c) => say(c) === general), [])
  for (const [code, want] of [['would_lose_data', /lose/], ['data_loss', /lose/], ['needs_fields', /what each entry should remember/], ['needs_options', /choices/], ['no_change', /already/], ['archived', /archived/],
    ['already_applied', /already saved/], ['unsupported_store', /where she keeps Spaces/], ['storage_full', /disk/], ['row_limit', /2,000 entries/], ['space_limit', /50/], ['held', /paused or stopped/], ['unknown_token', /review it again/]]) assert.match(say(code), want, code)
  assert.doesNotMatch(say('already_applied'), /Nothing was changed/)
  for (const c of real.filter((x) => x !== 'stale')) assert.doesNotMatch(say(c), /changed somewhere else/, c)
  for (const c of ['unstable_thing', 'manifold', 'eventual', 'constructor']) assert.equal(say(c), general, 'no guessing from part of a code')
})

test('a refused description says what to do, keeps the words, and can be put right', async () => {
  const svc = service(); svc.built = CANON.game
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]'))
  const words = () => labelled(el, 'What do you want to keep track of?')
  await type(words(), 'Stuff')
  svc.hook = (b) => (b.op === 'preview' ? http(409, 'needs_fields') : null)
  await click(btn(el, 'Review Space'))
  assert.match(say(el), /what each entry should remember/); assert.equal(words().value, 'Stuff')
  svc.hook = null
  await click(btn(el, 'Review Space')); assert.ok(box(el))
})

test('HOLD or lost access, at any step, takes everything private off the page at once', async () => {
  const steps = {
    poll: async ({ ctx }) => poll(ctx), preview: async ({ el }) => click(btn(el, 'Pin')), export: async ({ el }) => click(btn(el, 'Template')),
    confirm: async ({ el }) => yes(el), cancel: async ({ el }) => click(q(box(el), '[data-rc=confirm-no]')) }
  for (const [refusal, want] of [[http(409, 'held'), /paused or stopped/], [http(403, 'not_enrolled'), /did not accept this connection/], [http(409, 'caller_unknown'), /did not accept this connection/],
    [new Error('401: {"detail":"Unauthorized"}'), /did not accept this connection/], [new Error('401: Unauthorized'), /did not accept this connection/], [http(501, 'spaces_unpinned'), /Update Ruby/], [{ ok: false, code: 'held' }, /paused or stopped/]]) {
    for (const [name, step] of Object.entries(steps)) {
      const svc = lived()
      svc.db.get('spc_all').projection = { source: 'goals', as_of: 1, items: [{ title: 'Secret goal', status: 'Open' }] }
      const m = await openOne(svc)
      const { ctx, el } = m
      await type(labelled(q(part(el, 'form'), 'form'), 'Name'), 'Half typed')
      if (['confirm', 'cancel'].includes(name)) await click(btn(el, 'Pin'))
      svc.hook = () => refusal
      await step(m)
      const at = `${name} ${refusal.message || refusal.code}`
      assert.match(q(el, '[data-rc=spaces-fail]').textContent, want, at)
      none(box(el), at); none(q(el, '[data-widget], h1, [data-rc=spaces-projection]'), at)
      assert.doesNotMatch(el.innerHTML, /Lovelace|Ada|Everything|Secret goal|Half typed/, at)
      assert.deepEqual(all(el, '[data-rc=spaces] :is(input,textarea)').map((n) => n.value), [], at)
      svc.hook = null
      await poll(ctx)
      assert.equal(q(el, 'h1').textContent, 'Everything', `${at}: read again once allowed`)
      assert.equal(labelled(q(part(el, 'form'), 'form'), 'Name').value, '', at)
      none(box(el), at)
      await act(async () => roots.pop().unmount()); document.body.innerHTML = ''
    }
  }
})

test('HOLD while making a new Space closes the draft and its review; the list comes back when allowed', async () => {
  const svc = lived(); svc.built = CANON.game
  const { ctx, el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]'))
  await type(labelled(el, 'What do you want to keep track of?'), 'Private words'); await click(btn(el, 'Review Space'))
  svc.hook = () => http(409, 'held')
  await yes(el)
  none(box(el)); none(q(el, 'textarea')); assert.doesNotMatch(el.innerHTML, /Private words|Scorekeeper|Everything/)
  svc.hook = null
  await poll(ctx)
  assert.ok(q(el, '[data-space=spc_all]'))
})

test('a review that ran out does not keep private entries on the page after HOLD', async () => {
  const svc = lived()
  const { ctx, el } = await openOne(svc)
  await click(btn(el, 'Pin'))
  Date.now = () => NOW + 120000
  await poll(ctx)
  assert.ok(box(el)); assert.ok(part(el, 'table'), 'still allowed: nothing is redrawn')
  svc.hook = () => http(409, 'held')
  await poll(ctx)
  none(box(el)); assert.doesNotMatch(el.innerHTML, /Lovelace/)
})

test('busy or broken is not a refusal: the last view stays, locked, with the reason', async () => {
  const svc = lived()
  const { ctx, el } = await openOne(svc)
  await type(labelled(q(part(el, 'form'), 'form'), 'Name'), 'Half typed')
  svc.hook = () => http(409, 'busy')
  await poll(ctx)
  assert.match(q(el, '[data-rc=spaces-fail]').textContent, /did not answer.*last sent/); assert.equal(btn(el, 'Pin').disabled, true)
  svc.hook = null; await poll(ctx)
  assert.equal(labelled(q(part(el, 'form'), 'form'), 'Name').value, 'Half typed')
})

// ---------------------------------------------------------------- an answer to a confirm that never came

const lose = (svc, answer = new Error('socket closed'), saved = true) => { svc.hook = (b) => { if (b.op !== 'confirm') return null; svc.hook = null; if (saved) svc.handle(b); return answer } }

test('counter: a step that may be saved is never counted, or offered, a second time', async () => {
  for (const [answer, saved] of [[new Error('socket closed'), true], [http(503, 'spaces_unavailable'), true], [http(409, 'internal'), true], [http(409, 'storage_error'), false]]) {
    const svc = lived()
    const { el } = await openOne(svc)
    const c = () => part(el, 'counter')
    await click(btn(c(), 'One more for Ada')); await click(btn(c(), 'Review change'))
    assert.deepEqual(lines(el), ['Entry: Ada', 'Points: 3 \u2192 4'])
    lose(svc, answer, saved)
    await yes(el)
    assert.match(say(el), /may or may not be saved/)
    assert.equal(q(c(), 'output').textContent, saved ? '4' : '3', 'exactly what Ruby has')
    assert.equal(q(c(), 'output').dataset.changed, 'false')
    none(all(c(), 'button').some((b) => b.textContent === 'Review change'))
    assert.equal(svc.calls.filter((x) => x.op === 'confirm').length, saved ? 2 : 1, 'the page sent one (the double counts its own)')
    await act(async () => roots.pop().unmount()); document.body.innerHTML = ''
  }
})

test('the same change after an unknown outcome carries a warning in its review; any other change does not', async () => {
  const svc = lived()
  const { ctx, el } = await openOne(svc)
  const form = () => q(part(el, 'form'), 'form')
  const sent = () => ctx.calls.filter((c) => c.body && c.body.op === 'confirm').length
  await type(labelled(form(), 'Name'), 'Alan'); await click(btn(form(), 'Review entry'))
  assert.doesNotMatch(box(el).textContent, /may already be saved/)
  lose(svc); await yes(el)
  assert.match(say(el), /may or may not be saved/); assert.equal(sent(), 1)
  assert.equal(svc.db.get('spc_all').rows.length, 4)
  assert.match(part(el, 'table').textContent, /Alan/, 'what Ruby has is shown')
  await click(btn(form(), 'Review entry'))
  assert.match(q(box(el), '[role=alert]').textContent, /may already be saved/); assert.equal(sent(), 1)
  await click(q(box(el), '[data-rc=confirm-no]'))
  await type(labelled(form(), 'Name'), 'Barbara'); await click(btn(form(), 'Review entry'))
  assert.doesNotMatch(box(el).textContent, /may already be saved/)
})

test('a new Space whose confirm got no answer: the list is read, and making it again is warned about', async () => {
  const svc = service(); svc.built = CANON.game
  const { el } = await openSpaces(svc)
  await click(q(el, '[data-rc=spaces-new]'))
  await type(labelled(el, 'What do you want to keep track of?'), 'Scores'); await click(btn(el, 'Review Space'))
  lose(svc); await yes(el)
  assert.match(say(el), /may or may not be saved/)
  await click(btn(el, 'Review Space'))
  assert.match(q(box(el), '[role=alert]').textContent, /may already be saved/)
})

test('unknown outcome, then HOLD: the entries go, the warning about the change stays', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  await click(btn(el, 'Pin'))
  svc.hook = (b) => (b.op === 'confirm' ? new Error('socket closed') : http(409, 'held'))
  await yes(el)
  assert.match(q(el, '[data-rc=spaces-fail]').textContent, /paused or stopped/)
  assert.match(say(el), /may or may not be saved/)
  assert.doesNotMatch(el.innerHTML, /Lovelace|Everything/)
})

test('a confirm Ruby had already applied counts as saved, once', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  const c = () => part(el, 'counter')
  await click(btn(c(), 'One more for Ada')); await click(btn(c(), 'Review change'))
  lose(svc, http(409, 'already_applied')); await yes(el)
  assert.equal(say(el), 'Saved.'); assert.equal(q(c(), 'output').textContent, '4')
  await click(btn(el, 'Make a copy'))
  lose(svc, http(409, 'already_applied')); await yes(el)
  assert.match(say(el), /already saved/); assert.equal(q(el, 'h1').textContent, 'Everything')
})

// ---------------------------------------------------------------- undo shows all of what it puts back

test('undo: Ruby\u2019s whole description is shown before confirming, line by line, up to 128 KiB and never cut', async () => {
  const inverse = { row: 'rec_0123456789ab', vals: { name: 'Ada <b>x</b>', memo: `${'same start '.repeat(40)}first\n  ${LEAF} \u540d\u524d` }, definition: CANON.business }
  const head = `Undo the last change to "Everything".\nRow: rec_0123456789ab\n${JSON.stringify(inverse, null, 2)}\n`
  const size = (t) => new TextEncoder().encode(t).length
  const full = `${head}${'x'.repeat(128 * 1024 - size(head) - 7)}THE END`
  assert.equal(size(full), 128 * 1024)
  for (const summary of [full, head, 'Undo the last change to "Everything": take it out of the archive.']) {
    const svc = lived()
    svc.db.get('spc_all').last = clone(ROWS)
    svc.hook = (b) => { if (b.op !== 'preview') return null; svc.hook = null; return { ...svc.handle(b), summary } }
    const { el } = await openOne(svc)
    await click(btn(el, 'Undo last change'))
    const text = q(box(el), '[data-rc=spaces-summary]')
    assert.equal(text.textContent, summary)
    none(q(text, '*'), 'plain text only')
    assert.deepEqual([text.tabIndex, text.getAttribute('role'), !!text.getAttribute('aria-label')], [0, 'group', true], 'it scrolls, so the keyboard can reach it')
    none(svc.calls.some((c) => c.op === 'confirm'))
    await yes(el)
    assert.equal(say(el), 'Undone.')
    assert.equal(svc.calls.filter((c) => c.op === 'confirm').length, 1)
    await act(async () => roots.pop().unmount()); document.body.innerHTML = ''
  }
  const rule = /\.rc \.rc-sp-summary\{([^}]*)\}/.exec(SRC)[1]
  assert.match(rule, /white-space:pre-wrap/); assert.match(rule, /overflow-wrap:anywhere/); assert.match(rule, /overflow:auto/)
  assert.doesNotMatch(rule, /line-clamp|ellipsis|hidden/)
})

test('an undo Ruby does not describe cannot be confirmed', async () => {
  const svc = lived()
  svc.db.get('spc_all').last = clone(ROWS)
  svc.hook = (b) => { if (b.op !== 'preview') return null; svc.hook = null; return { ...svc.handle(b), summary: ' \n' } }
  const { el } = await openOne(svc)
  await click(btn(el, 'Undo last change'))
  none(box(el)); assert.match(say(el), /cannot be confirmed/)
})

// ---------------------------------------------------------------- safety and access

test('hostile text is only text: titles, labels, choices, values, summaries and Ruby\u2019s items make no elements', async () => {
  const X = '<img src=x onerror=alert(1)>'
  const svc = service([[def(X, [F('name', `${X}n`, 'text'), F('stage', `${X}s`, 'enum', [X]), F('points', `${X}p`, 'number'), F('memo', `${X}m`, 'note'), F('ok', `${X}o`, 'bool')],
    [W('table', X), W('form', X), W('board', X, 'stage'), W('chart', X, 'points', 'name'), W('note', X, 'memo'), W('checklist', X, 'ok'), W('counter', X, 'points')]),
  [{ id: 'r1', values: { name: X, stage: X, points: 1, memo: X, ok: true } }], { id: 'spc_x', projection: { source: X, as_of: 1, items: [{ title: X, status: X }] } }]])
  svc.hook = (b) => { if (b.op !== 'preview') return null; svc.hook = null; return { ...svc.handle(b), summary: X } }
  const { el } = await openSpaces(svc)
  none(q(el, 'img'))
  await click(q(el, '[data-space=spc_x]')); await click(btn(el, 'Pin'))
  assert.ok(box(el).textContent.includes(X))
  none(q(el, 'img, script, iframe, a[href]'))
  assert.equal(q(el, 'h1').textContent, X)
  assert.doesNotMatch(OWN, /innerHTML|dangerously|insertAdjacent|document\.write|eval\(|new Function|fetch\(|localStorage|sessionStorage|indexedDB|href|ctx\.storage/)
})

test('every control has a name, every id is used once, and scrolling areas can be reached by keyboard', async () => {
  const svc = lived()
  const { el } = await openOne(svc)
  await click(btn(el, 'Customize')); await click(btn(part(el, 'table'), 'Edit Ada'))
  const unnamed = all(el, '[data-rc=spaces] :is(input,select,textarea,button)').filter((n) => !(n.getAttribute('aria-label') || (n.id && el.querySelector(`label[for="${n.id}"]`)) || n.closest('label') || n.textContent.trim()))
  assert.deepEqual(unnamed.map((n) => n.outerHTML), [])
  const ids = all(el, '[data-rc=spaces] [id]').map((n) => n.id)
  assert.equal(new Set(ids).size, ids.length)
  for (const s of all(el, '.rc-sp .rc-scroll, .rc-sp-board')) assert.deepEqual([s.tabIndex, !!s.getAttribute('aria-label')], [0, true])
})

test('two routes, the contract\u2019s own bodies, and no operator request in the source', () => {
  assert.deepEqual([...new Set([...SRC.matchAll(/ctx\.rest\('(\/spaces[^']*)'/g)].map((m) => m[1]))].sort(), ['/spaces/request', '/spaces/status'])
  assert.ok(OWN.length > 10000)
  assert.deepEqual([...new Set([...OWN.matchAll(/\bop: '([a-z_]+)'/g)].map((m) => m[1]))].sort(), ['cancel', 'confirm', 'export', 'first_cancel', 'first_confirm', 'first_preview', 'list', 'preview', 'show'])
})
