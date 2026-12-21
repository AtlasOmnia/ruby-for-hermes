// Synthetic Setup journeys through ControlsRoot. Only the host transport is scripted.
// ctx.rest double with the contract's shapes. Invented data only.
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
const v5off = { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } }
function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (t.unref) t.unref(); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body === undefined ? undefined : JSON.parse(JSON.stringify(opts.body)) })
      const h = script[path]
      const r = typeof h === 'function' ? await h(opts.body, calls) : h
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return JSON.parse(JSON.stringify(r))
    }
  }
  return ctx
}
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const roots = []
async function open(script) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, '/providers/state': { scope: SCOPE, providers: { ok: false } }, ...script })
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'setup')
  await settle()
  return { ctx, el }
}
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })
test.afterEach(async () => { while (roots.length) { const r = roots.pop(); await act(async () => { r.unmount() }) } })

const empty = { preferences: [], can_undo: false }
const proposal = { rule: 'family_work', summary: 'Defer routine work and meetings during family time, except deadlines.', threshold_cents: null }
const pref = { ...proposal, id: 'r1', source: 'conversation', kind: 'explicit', topics: ['work'], contexts: ['family'],
  enabled: true, active: true, confidence: 1, evidence: {}, created_at: 1700000000, updated_at: 1700000000, last_confirmed: null, review_at: 1740000000 }
const config = { days: 2, min_cents: 0 }
const pkg = { schema: 1, engine: 1, topic: 'meeting', id: 'meeting-ready', version: 1, permissions: ['calendar'],
  require: ['meeting'], triggers: ['near'], complete: 'prepared', approval: 'always', stop: 'verified', interval: 900, limit: 8, defaults: config }
const newer = { ...pkg, version: 2, permissions: ['calendar', 'documents'], require: ['meeting', 'research', 'documents', 'talking_points'] }
const library = { catalog: [pkg], installed: [], activity: [] }
const installed = (p = pkg, patch = {}) => ({ ...library, installed: [{ package: p, rollback: null, config, enabled: false, status: 'disabled', last_scan: null, ...patch }],
  activity: [{ id: p.id, at: 1700000000, event: 'install', count: 0 }] })
const review = 'a'.repeat(48)
const preview = (p, action, added) => ({ package: p, action, review, permissions: p.permissions, added })
const simulation = { facts: [], grants: ['calendar'], findings: [{ topic: 'meeting', status: 'ready', due: 1700000000, evidence: ['meeting'], cents: null }] }
const button = name => [...document.querySelectorAll('button')].find(b => b.textContent === name)
const press = async name => { const b = button(name); assert.ok(b && !b.disabled, name); await click(b) }
const field = name => [...document.querySelectorAll('label')].find(l => l.textContent.startsWith(name))?.control
async function type(name, value) {
  const input = field(name); assert.ok(input, name)
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value').set.call(input, value)
    input.dispatchEvent(new window.Event('input', { bubbles: true }))
  })
}
const text = () => document.body.textContent
async function journey(feature, initial, ...steps) {
  const seen = []
  const { ctx } = await open({ '/preview': async body => {
    if (body.feature !== feature) return { ok: false, error: 'unavailable' }
    seen.push(body)
    const result = await [initial, ...steps][seen.length - 1]
    return result instanceof Error ? result : { ok: true, revision: `rev${seen.length}`, result }
  } })
  const calls = () => ctx.calls.filter(x => x.path === '/preview')
  assert.equal(calls().length, 0)
  await press('Explore fictional practice')
  assert.deepEqual(calls().map(x => x.method), ['POST', 'POST'])
  assert.equal(button(feature === 'personal' ? 'Community capabilities' : 'Personal preferences'), undefined)
  return (...requests) => assert.deepEqual(seen, [{ op: 'state' }, ...requests].map((request, i) => ({ target_profile: 'ruby', feature, request, revision: request.op === 'state' ? '' : `rev${i}` })))
}

test('Personal only: review before saving, edit, disable, undo and permanent delete', async () => {
  const saved = { preferences: [pref], can_undo: true }
  const check = await journey('personal', empty, proposal, saved, proposal, saved,
    { ...saved, preferences: [{ ...pref, enabled: false, active: false }] }, saved, empty)
  const phrase = "Don't interrupt me with routine work matters during family time."
  await press('Family time'); await press('Review preference')
  assert.ok(text().includes(proposal.summary)); check({ op: 'propose', text: phrase })
  await press('Save preference'); assert.match(text(), /100%/); assert.match(text(), /conversation/i)
  await press('Edit preference'); await type('What should Ruby remember?', phrase)
  await press('Review preference'); await press('Save changes'); await press('Disable preference')
  assert.match(text(), /Disabled/); await press('Undo last change'); await press('Delete preference')
  assert.match(text(), /cannot be undone/); await press('Delete permanently'); assert.ok(!text().includes(pref.summary))
  check({ op: 'propose', text: phrase }, { op: 'confirm', proposal }, { op: 'propose', text: phrase },
    { op: 'edit', id: pref.id, proposal }, { op: 'disable', id: pref.id }, { op: 'undo' }, { op: 'delete', id: pref.id })
})

test('Community only: simulate, review, configure, enable, disable, export, import update, rollback and uninstall', async () => {
  const id = pkg.id, cfg = { days: 7, min_cents: 1250 }
  const check = await journey('community', library, simulation, preview(pkg, 'install', ['calendar']), installed(),
    installed(pkg, { config: cfg }), installed(pkg, { enabled: true, status: 'missing_grants' }), installed(), { package: pkg },
    preview(newer, 'update', ['documents']), installed(newer, { rollback: pkg }), preview(pkg, 'rollback', []), installed(), library)
  await press('Simulate'); assert.match(text(), /Watch match · meeting/); await press('Back to library')
  await press('Review installation'); assert.match(text(), /Added: calendar/)
  check({ op: 'simulate', package: pkg }, { op: 'preview', raw: JSON.stringify(pkg) })
  await press('Install disabled'); assert.match(text(), /Activity/)
  await press('Configure'); await type('Look ahead', '7'); await type('Minimum', '12.50'); await press('Save configuration')
  await press('Enable for practice'); assert.match(text(), /missing permissions/i); await press('Disable for practice')
  await press('Export'); assert.deepEqual(JSON.parse(field('Exported definition').value), pkg); await press('Back to library')
  const raw = '  ' + JSON.stringify(newer)
  await press('Import definition'); await type('Paste', raw); await press('Review import')
  assert.match(text(), /Added: documents/); await press('Update disabled'); await press('Review rollback')
  assert.match(text(), /Removed: documents/); await press('Roll back disabled'); await press('Uninstall'); await press('Confirm uninstall')
  assert.ok(button('Review installation'))
  check({ op: 'simulate', package: pkg }, { op: 'preview', raw: JSON.stringify(pkg) }, { op: 'install', package: pkg, review },
    { op: 'configure', id, config: cfg }, { op: 'enable', id }, { op: 'disable', id }, { op: 'export', id },
    { op: 'preview', raw }, { op: 'update', package: newer, review }, { op: 'preview', raw: JSON.stringify(pkg) }, { op: 'rollback', id, review }, { op: 'uninstall', id })
})

const privateState = { preferences: [{ ...pref, summary: 'Private test pattern', kind: 'inferred', source: 'feedback', confidence: 0.75, evidence: { accepted: 3 } }], can_undo: false }
const answer = result => ({ ok: true, revision: 'read', result })

test('Both: switches discard private state, use a fresh revision, and polling does not query previews', async () => {
  let count = 0
  const { ctx } = await open({ '/preview': ({ feature }) => {
    if (feature === 'community') return answer(library)
    return answer(++count === 1 ? privateState : empty)
  } })
  await press('Explore fictional practice'); assert.match(text(), /Private test pattern/); assert.match(text(), /accepted: 3/)
  await act(async () => { await ctx.poll() }); await settle()
  assert.equal(ctx.calls.filter(c => c.path === '/preview').length, 2)
  await press('Community capabilities'); assert.doesNotMatch(text(), /Private test pattern/); assert.ok(button('Simulate'))
  await press('Personal preferences'); assert.match(text(), /No preferences yet/); assert.equal(count, 2)
  for (const c of ctx.calls.filter(c => c.path === '/preview')) assert.deepEqual(c.body, { feature: c.body.feature, request: { op: 'state' }, revision: '', target_profile: 'ruby' })
})

test('Unavailable and malformed state hide both tools without exposing a server message', async () => {
  await open({ '/preview': b => b.feature === 'personal' ? answer({ preferences: [null], can_undo: true }) : new Error('secret path') })
  await press('Explore fictional practice')
  assert.match(text(), /Fictional practice is not available/)
  assert.doesNotMatch(text(), /secret path|Community capabilities|Personal preferences/)
})

test('No-code template: invalid limits cannot preview; valid edit sends full definition and no grants', async () => {
  const custom = { ...pkg, defaults: { days: 10, min_cents: 1200 } }
  const check = await journey('community', library, preview(custom, 'install', ['calendar']))
  await press('Customize template'); await type('Look ahead', '91'); await press('Review definition'); check()
  assert.match(text(), /whole days/); await type('Look ahead', '10'); await type('Minimum', '12'); await press('Review definition')
  assert.match(text(), /10 days ahead/); assert.ok(button('Install disabled')); check({ op: 'preview', raw: JSON.stringify(custom) })
})

test('Expired review rejected at press even without a render; inconsistent permission diff cannot install', async () => {
  const check = await journey('community', library, preview(pkg, 'install', ['calendar']), preview(pkg, 'install', []))
  await press('Review installation')
  const clock = Date.now
  try { Date.now = () => clock() + 901000; await press('Install disabled') } finally { Date.now = clock }
  assert.match(text(), /Review expired/); await press('Back to library'); await press('Review installation')
  assert.ok(!button('Install disabled')); assert.match(text(), /Could not review/)
  check({ op: 'preview', raw: JSON.stringify(pkg) }, { op: 'preview', raw: JSON.stringify(pkg) })
})

test('Unknown write: no private state or auto-retry; explicit read reconciles', async () => {
  const check = await journey('personal', privateState, new Error('private stack'), empty)
  await press('Disable preference'); assert.match(text(), /result is unknown/); assert.doesNotMatch(text(), /Private test pattern|private stack/)
  check({ op: 'disable', id: pref.id }); await press('Reload practice'); assert.match(text(), /No preferences yet/)
  check({ op: 'disable', id: pref.id }, { op: 'state' })
})

test('Same-frame duplicate click and abandoned late response cannot overwrite a reopened panel', async () => {
  let release, reads = 0
  const pending = new Promise(resolve => { release = resolve })
  await open({ '/preview': b => b.feature === 'personal' ? (++reads === 1 ? pending : answer(empty)) : answer(library) })
  const opener = button('Explore fictional practice')
  await act(async () => { opener.click(); opener.click() }); assert.equal(reads, 1)
  await press('Close practice'); await press('Explore fictional practice'); assert.match(text(), /No preferences yet/)
  await act(async () => { release(answer(privateState)) }); assert.doesNotMatch(text(), /Private test pattern/)
})

test('Profile switch clears private state; late proposal cannot revive review', async () => {
  let release
  const pending = new Promise(resolve => { release = resolve })
  await journey('personal', privateState, pending)
  await press('Family time'); await press('Review preference')
  await act(async () => { sdk.host.state.profile.set('other') }); await act(async () => { release(proposal) })
  assert.doesNotMatch(text(), /Private test pattern|Save preference|Fictional practice/)
})

test('A changed gateway cannot confirm an old proposal', async () => {
  const check = await journey('personal', empty, proposal)
  await press('Family time'); await press('Review preference'); sdk.__bumpEpoch(); await press('Save preference')
  check({ op: 'propose', text: "Don't interrupt me with routine work matters during family time." })
  assert.ok(!button('Save preference'))
})

test('Exact learned scope: review, cancel, save and correct again without changing context', async () => {
  const row = { ...pref, rule: 'pattern', kind: 'inferred', source: 'feedback', topics: ['warranty'],
    contexts: ['personal', 'travel'], summary: 'Defer routine warranty without a deadline.' }
  const corrected = { ...row, rule: 'exact', kind: 'explicit', source: 'edit', summary: 'Prioritize routine warranty without a deadline.' }
  const check = await journey('personal', { preferences: [row], can_undo: false },
    { preferences: [corrected], can_undo: true }, { preferences: [row], can_undo: true })
  await press('Edit preference'); await press('Prioritize')
  assert.match(text(), /routine warranty without a deadline/); assert.match(text(), /personal, travel/)
  await press('Cancel'); check()
  await press('Edit preference'); await press('Prioritize'); await press('Save changes')
  const first = { op: 'edit', id: row.id, proposal: { choice: 'prioritize' } }
  check(first)
  await press('Edit preference'); await press('Lower priority'); await press('Save changes')
  check(first, { ...first, proposal: { choice: 'lower' } })
})

const pause = { ...pref, kind: 'inferred', rule: 'pattern', source: 'feedback', active: false, confidence: 0,
  summary: 'No consistent pattern for routine work without a deadline.', evidence: { rejected: 1 },
  pause_until: 1700086400 }

test('Temporary pause shows its own end, scope and disable effect, not trend confidence', async () => {
  const state = row => ({ preferences: [row], can_undo: false })
  await journey('personal', state(pause), state({ ...pause, enabled: false }))
  assert.ok(text().includes(`Temporary pause until ${new Date(pause.pause_until * 1000).toLocaleString()}`))
  assert.match(text(), /routine work without a deadline/); assert.match(text(), /family/)
  assert.match(text(), /No lasting preference learned/); assert.match(text(), /entire preference/)
  assert.doesNotMatch(text(), /Inactive|0% confidence/)
  await press('Disable preference'); assert.match(text(), /Disabled/); assert.doesNotMatch(text(), /Temporary pause|0% confidence/)
})

test('Legacy feedback without a pause timestamp does not invent an end or call the pause inactive', async () => {
  const row = { ...pause, pause_until: undefined, summary: pause.summary + ' Pause repeats for 24 hours after rejection.' }
  await journey('personal', { preferences: [row], can_undo: false })
  assert.match(text(), /24 hours/); assert.doesNotMatch(text(), /Inactive|0% confidence|pause until/i)
})

const price = { ...pkg, id: 'price-protection', topic: 'price', permissions: ['purchases', 'prices'],
  require: ['eligible'], triggers: ['price_drop'], complete: 'adjusted' }
const saving = /Minimum saving.*old price.*new price.*without a due date.*personal preferences/i

test('Price simulation and installation explain the watch cutoff before personal filtering', async () => {
  await journey('community', { ...library, catalog: [price] },
    { ...simulation, findings: [{ status: 'ready', evidence: ['eligible', 'price_drop'], cents: 1200, due: null }] },
    preview(price, 'install', price.permissions))
  await press('Simulate'); assert.match(text(), saving); assert.match(text(), /Watch match.*\$12.00/)
  await press('Back to library'); await press('Review installation'); assert.match(text(), saving)
})

test('Activity counts watch results including resolutions, not final previews', async () => {
  const state = installed(price, { enabled: true, status: 'ready' })
  state.activity = [{ id: price.id, event: 'ready', count: 3, at: 1700000000 }]
  await journey('community', state)
  await click([...document.querySelectorAll('summary')].find(s => s.textContent.startsWith('Activity (')))
  assert.match(text(), /3 watch results before personal preferences/)
  assert.match(text(), /include resolved items/); assert.doesNotMatch(text(), /ready \(3\)|On for practice · ready/i)
  await press('Configure'); assert.match(text(), saving); assert.ok(field('Minimum saving'))
})
