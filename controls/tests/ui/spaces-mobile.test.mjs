// Ruby Spaces phone page (dashboard/spaces_mobile.js): node:test + jsdom. The script runs unmodified in a fresh window
// for every test and talks to a synthetic in-memory stand-in for the service, written from the shared contract
// (core/docs/design/controls-spaces-v1.md). The stand-in is NOT Ruby's service: passing here does not prove the two agree.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { JSDOM } from 'jsdom'

const SOURCE = readFileSync(new URL('../../dashboard/spaces_mobile.js', import.meta.url), 'utf8')
const PAGE = 'https://ruby.example.test/api/plugins/ruby-controls/spaces/mobile'
const OLDER = 'https://ruby.example.test:9443/mobile'   // the separate private server this page was first made for
const clone = (x) => JSON.parse(JSON.stringify(x))
const F = (key, label, type, options) => ({ key, label, type, ...(options ? { options } : {}) })
const W = (type, title, field, group) => ({ type, title, ...(field ? { field } : {}), ...(group ? { group } : {}) })
const define = (title, fields, widgets) => ({ schema: 'ruby-spaces/v1', title, fields, widgets })

export const DEFS = {
  business: define('Client pipeline', [F('name', 'Name', 'text'), F('stage', 'Stage', 'enum', ['New', 'Won']), F('value', 'Value', 'money'), F('due', 'Follow-up', 'date')],
    [W('board', 'Pipeline', 'stage'), W('table', 'Clients'), W('form', 'New client')]),
  subscription: define('Subscriptions', [F('name', 'Name', 'text'), F('cost', 'Cost', 'money'), F('renews', 'Renews', 'date')],
    [W('summary', 'Total cost', 'cost'), W('chart', 'Cost by month', 'cost', 'renews'), W('form', 'Add entry')]),
  custom: define('Pack list', [F('name', 'Name', 'text'), F('packed', 'Packed', 'bool')], [W('progress', 'Ready', 'packed'), W('checklist', 'Pack list', 'packed'), W('form', 'Add entry')]),
  game: define('Scorekeeper', [F('name', 'Name', 'text'), F('points', 'Points', 'number')], [W('counter', 'Scores', 'points'), W('form', 'Add entry')]),
  research: define('Research watch', [F('name', 'Name', 'text'), F('insight', 'Insight', 'note')], [W('note', 'Insights', 'insight'), W('form', 'Add entry')]),
  quiz: define('Capitals', [F('question', 'Question', 'text'), F('answer', 'Answer', 'text')], [W('quiz', 'Practice', 'question', 'answer'), W('summary', 'Cards')])
}

// The stand-in: compare-and-set revisions, single-use two-minute reviews, pages of 50, strict request keys.
export function service(seed = {}) {
  const s = { spaces: new Map(), tokens: new Map(), log: [], n: 0, now: () => Math.floor(Date.now() / 1000), hooks: {} }
  const bad = (code) => { throw Object.assign(new Error(code), { code }) }
  s.put = (id, definition, rows = [], extra = {}) => {
    s.spaces.set(id, { id, title: definition.title, rev: 1, archived: false, pinned: false, visibility: 'always', definition: clone(definition), rows: rows.map((values, i) => ({ id: `row_${i + 1}`, values: clone(values) })), updated: 1800000000, projection: null, ...extra })
    return s.spaces.get(id)
  }
  for (const [id, [def, rows, extra]] of Object.entries(seed)) s.put(id, def, rows, extra)
  const get = (id) => s.spaces.get(id) || bad('not_found')
  const at = (c) => { const x = get(c.id); if (x.rev !== c.rev) bad('stale'); return x }
  const summary = (x) => ({ id: x.id, title: x.title, rev: x.rev, archived: x.archived, pinned: x.pinned, visibility: x.visibility })
  function normalize(c) {
    if (c.kind === 'describe') return { kind: 'create', definition: /quiz/i.test(c.text) ? DEFS.quiz : /xyzzy/.test(c.text) ? bad('unsupported') : DEFS.business }
    if (c.kind === 'redesign') { const x = at(c); return { kind: 'revise', id: c.id, rev: c.rev, definition: { ...clone(x.definition), fields: [...clone(x.definition.fields), F('notes', 'Notes', 'note')] } } }
    if (c.kind !== 'create') { const x = at(c); if (c.row && !x.rows.some((r) => r.id === c.row)) bad('not_found') }
    return clone(c)
  }
  function apply(c) {
    if (c.kind === 'create') return s.put(`spc_new${++s.n}`, c.definition)
    const x = at(c)
    if (c.kind === 'duplicate') return s.put(`spc_new${++s.n}`, x.definition, x.rows.map((r) => clone(r.values)))
    if (c.kind === 'revise') { x.definition = c.definition; x.title = c.definition.title }
    if (c.kind === 'add') x.rows.push({ id: `row_${x.rows.length + 1}`, values: c.values })
    if (c.kind === 'update') Object.assign(x.rows.find((r) => r.id === c.row).values, c.values)
    if (c.kind === 'remove') x.rows = x.rows.filter((r) => r.id !== c.row)
    if (c.kind === 'archive' || c.kind === 'restore') x.archived = c.kind === 'archive'
    if (c.kind === 'preferences') Object.assign(x, { pinned: c.pinned, visibility: c.visibility })
    x.rev += 1
    return x
  }
  const OPS = {
    list: (r) => ({ spaces: [...s.spaces.values()].filter((x) => x.archived === (r.archived === true)).map(summary) }),
    show: (r) => { const x = get(r.id), offset = r.offset || 0; return { space: { ...clone(x), rows: clone(x.rows.slice(offset, offset + 50)), total: x.rows.length, offset } } },
    export: (r) => ({ definition: clone(get(r.id).definition) }),
    preview: (r) => { const change = normalize(r.change); const token = `tok_${++s.n}_0123456789abcdef`; s.tokens.set(token, { change, expires: s.now() + 120 }); return { token, summary: `Ruby will ${change.kind} this.`, change, expires: s.now() + 120 } },
    confirm: (r) => { const t = s.tokens.get(r.token); if (!t || t.expires <= s.now()) bad('expired'); s.tokens.delete(r.token); const x = apply(t.change); return { id: x.id, rev: x.rev } },
    cancel: (r) => { s.tokens.delete(r.token); return {} }
  }
  s.handle = (request) => {
    s.log.push(clone(request))
    try { return [200, { ok: true, ...(OPS[request.op] || (() => bad('invalid')))(request) }] } catch (e) { if (!e.code) throw e; return [e.code === 'stale' ? 409 : 400, { ok: false, code: e.code }] }
  }
  s.ops = (op) => s.log.filter((r) => r.op === op)
  return s
}

const open = []
async function boot(svc, { url = PAGE, state } = {}) {
  const dom = new JSDOM('<!doctype html><html><head></head><body><div id="spaces"></div></body></html>', { url, runScripts: 'outside-only', pretendToBeVisual: true })
  const win = dom.window
  const errors = []
  win.addEventListener('error', (e) => errors.push(e.message))
  win.scrollTo = () => {}
  // jsdom has no modal dialogs: only the parts the page uses.
  win.HTMLDialogElement.prototype.showModal ||= function () { this.setAttribute('open', '') }
  win.HTMLDialogElement.prototype.close ||= function () { this.removeAttribute('open') }
  const calls = []
  let skew = 0
  const real = win.performance.now.bind(win.performance)
  win.performance.now = () => real() + skew
  win.fetch = async (path, init) => {
    const request = JSON.parse(init.body)
    calls.push({ path: String(path), init, request })
    const hook = svc.hooks[request.op]
    let out = hook ? await hook(request, () => svc.handle(request)) : undefined
    if (out === undefined) out = svc.handle(request)
    if (out === 'redirect') return { type: 'opaqueredirect', status: 0, ok: false, text: async () => '' }
    const [status, body] = out
    return { type: 'basic', status, ok: status >= 200 && status < 300, text: async () => typeof body === 'function' ? body() : typeof body === 'string' ? body : JSON.stringify(body) }
  }
  if (state) win.history.replaceState(state, '')
  win.eval(SOURCE)
  const p = {
    win, svc, calls, errors, doc: win.document,
    page: () => win.document.querySelector('.sp-page'), sheet: () => win.document.querySelector('dialog[open]'),
    text: () => win.document.querySelector('.sp-page').textContent,
    wait: (ms) => new Promise((r) => setTimeout(r, ms)),
    settle: async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0)) },
    later: (ms) => { skew += ms },
    find: (label, scope) => [...(scope || p.sheet() || p.page()).querySelectorAll('button')].find((b) => !b.closest('[hidden]') && ((b.getAttribute('aria-label') || '') === label || b.textContent.trim() === label)),
    key: (k) => [...win.document.querySelectorAll('[data-k]')].find((e) => e.dataset.k === k),
    click: async (what, scope) => { const b = typeof what === 'string' ? p.find(what, scope) : what; assert.ok(b, `button "${what}" is on screen; page: ${(p.sheet() || p.page()).textContent.slice(0, 300)}`); b.click(); await p.settle() },
    field: (label) => { const l = [...p.sheet().querySelectorAll('label')].find((x) => x.textContent.trim() === label); assert.ok(l, `field "${label}"`); return win.document.getElementById(l.htmlFor) || l.querySelector('input') },
    type: (label, value) => { const el = p.field(label); el.value = value; el.dispatchEvent(new win.Event('input', { bubbles: true })); return el },
    // The review ignores taps in its first 400 ms (double-tap guard), so tests move the page clock instead of waiting.
    confirm: async (label) => { p.later(1000); await p.click(label) },
    escape: async () => { win.document.querySelector('dialog').dispatchEvent(new win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await p.wait(20) },
    back: async () => { win.history.back(); await p.wait(20) },
    // Coming back to the page: from another tab or app, or out of the browser's page cache.
    returned: async (how = 'visibilitychange') => {
      if (how === 'visibilitychange') win.document.dispatchEvent(new win.Event(how))
      else win.dispatchEvent(Object.assign(new win.Event('pageshow'), { persisted: true }))
      await p.settle()
    },
    space: async (id) => { await p.click(p.key(`space:${id}`)) }
  }
  open.push(p)
  await p.settle()
  return p
}
test.afterEach(() => { for (const p of open.splice(0)) { assert.deepEqual(p.errors, []); p.win.close() } })

const PEOPLE = [{ name: 'Acme', stage: 'New', value: 120050, due: '2027-01-15' }, { name: 'Birch', stage: 'Won', value: 99 }]

test('list: one same-origin JSON POST to /request, and nothing private in the address or title', async () => {
  const p = await boot(service({ a: [DEFS.business, PEOPLE] }))
  assert.match(p.text(), /Client pipeline/)
  const [c] = p.calls
  assert.equal(c.path, '/api/plugins/ruby-controls/spaces/request')
  assert.deepEqual(c.request, { op: 'list' })
  assert.equal(c.init.method, 'POST')
  assert.equal(c.init.credentials, 'same-origin')
  assert.equal(c.init.mode, 'same-origin')
  assert.equal(c.init.referrerPolicy, 'same-origin')
  assert.equal(c.init.cache, 'no-store')
  assert.equal(c.init.headers['Content-Type'], 'application/json')
  await p.space('a')
  assert.equal(p.win.location.href, PAGE)
  assert.equal(p.doc.title, '')
})

test('address: handles a prefix and a trailing slash, drops any query, refuses another page', async () => {
  for (const [url, want] of [
    [`${PAGE}?token=secret#x`, '/api/plugins/ruby-controls/spaces/request'],
    ['https://ruby.example.test/hermes/api/plugins/ruby-controls/spaces/mobile/', '/hermes/api/plugins/ruby-controls/spaces/request'],
    // Only the older server's own page still carries a well-formed ?profile=.
    [`${OLDER}?profile=ruby&token=secret#x`, '/request?profile=ruby'], [`${OLDER}/?profile=ruby`, '/request?profile=ruby'],
    [`${OLDER}?profile=../x`, '/request'], [OLDER, '/request']
  ]) assert.equal((await boot(service(), { url })).calls[0].path, want)
  const p = await boot(service(), { url: 'https://ruby.example.test/other' })
  assert.equal(p.calls.length, 0)
  assert.match(p.text(), /isn’t available/)
})

test('address on a dashboard: one that names a profile is refused whole, and nothing is sent then or later', async () => {
  const prefixed = PAGE.replace('/api/', '/hermes/api/')
  for (const url of [...['ruby', 'assistant', '', '../x', 'ruby&profile=ruby'].map((name) => `${PAGE}?profile=${name}`), `${PAGE}?next=1&%70rofile=ruby`, `${PAGE}/?profile=ruby`, `${prefixed}?profile=ruby`,
    'https://ruby.example.test/hermes/mobile?profile=ruby']) {
    const p = await boot(service({ a: [DEFS.business, PEOPLE] }), { url, state: { v: 'space', id: 'a' } })
    const quiet = () => { assert.equal(p.calls.length, 0, url); assert.match(p.text(), /names a Hermes profile/, url); assert.equal(p.sheet(), null, url) }
    quiet()
    assert.equal(p.doc.querySelectorAll('#spaces :is(button,a)').length, 0, 'nothing here can work')
    await p.returned(); quiet()
    await p.returned('pageshow'); quiet()
    p.win.dispatchEvent(new p.win.PopStateEvent('popstate', { state: { v: 'space', id: 'a' } })); await p.settle(); quiet()
  }
  // The same rule at the one place requests leave from.
  const p = await boot(service({ a: [DEFS.business, PEOPLE] }))
  const sent = p.calls.length
  p.win.history.replaceState(p.win.history.state, '', '?profile=ruby')
  await p.click('New space')
  p.type('What do you want to keep track of?', 'Track my clients')
  await p.click('Review')
  assert.equal(p.calls.length, sent)
  assert.match(p.sheet().textContent, /Nothing was saved/)
})

test('closed doors: signed out, redirect, off, hold and not approved each say so and show nothing else', async () => {
  for (const [reply, words] of [
    [[401, { error: 'unauthenticated', login_url: '/login?next=x' }], /signed out/], ['redirect', /signed out/], [[403, { ok: false, code: 'owner_required' }], /can’t open Spaces/],
    [[200, { ok: false, code: 'disabled' }], /turned off/], [[200, { ok: false, code: 'hold' }], /on hold/],
    [[409, { ok: false, code: 'held' }], /on hold/], [[404, { detail: 'Not Found' }], /isn’t available/],
    [[200, '<html>login</html>'], /unexpected/], [[502, 'bad gateway'], /isn’t available/]
  ]) {
    const svc = service({ a: [DEFS.business, PEOPLE] })
    svc.hooks.list = () => reply
    const p = await boot(svc)
    assert.match(p.text(), words)
    assert.equal(p.doc.querySelectorAll('#spaces a').length, 0, 'no account or sign-in links')
    assert.doesNotMatch(p.doc.body.textContent, /login_url|\/login/)
  }
})

test('hostile text stays text everywhere, and the script has no HTML, storage or outside address', async () => {
  const evil = '<img src=x onerror="window.pwned=1"><script>window.pwned=1</script>'
  const def = define(evil, [F('name', evil, 'text'), F('stage', evil, 'enum', [evil, 'B']), F('body', evil, 'note')], [W('board', evil, 'stage'), W('table', evil), W('note', evil, 'body')])
  const p = await boot(service({ a: [def, [{ name: evil, stage: evil, body: evil }], { projection: { source: evil, as_of: 1800000000, items: [{ title: evil, status: evil }] } }] }))
  await p.space('a')
  await p.click(p.key('tile0:row_1'))
  p.type(evil, `${evil}!`)
  await p.click('Review')
  assert.match(p.sheet().textContent, /<img src=x/)
  assert.equal(p.doc.querySelectorAll('#spaces :is(img,script,iframe,a)').length, 0)
  assert.equal(p.win.pwned, undefined)
  assert.doesNotMatch(SOURCE, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|DOMParser|localStorage|sessionStorage|indexedDB|document\.cookie|console\.(log|warn|error|info)/)
  assert.deepEqual([...SOURCE.matchAll(/https?:\/\/[^'"\s]+/g)].map((m) => m[0]), Array(2).fill('http://www.w3.org/2000/svg'))
})

test('create from words: shows the normalized space, saves only after the tap, then opens it', async () => {
  const p = await boot(service())
  assert.match(p.text(), /Make your first space/)
  await p.click('New space')
  await p.click('Review')
  assert.match(p.sheet().textContent, /Say what this space is for/)
  p.type('What do you want to keep track of?', 'Track my clients')
  await p.click('Review')
  assert.deepEqual(p.svc.ops('preview')[0].change, { kind: 'describe', text: 'Track my clients' })
  const t = p.sheet().textContent
  for (const w of ['Create this space?', 'Client pipeline', 'Stage (Choice: New, Won)', 'Value (Amount)', 'Board: Pipeline (Stage)', '"kind": "create"']) assert.ok(t.includes(w), w)
  assert.ok(!t.includes('tok_'), 'the confirmation token is not shown')
  assert.equal(p.svc.ops('confirm').length, 0)
  await p.confirm('Create space')
  assert.equal(p.svc.ops('confirm').length, 1)
  assert.equal(p.sheet(), null)
  assert.equal(p.doc.querySelector('h1').textContent, 'Client pipeline')
  assert.match(p.doc.querySelector('.sp-toast').textContent, /Space created/)
  assert.equal(p.svc.ops('cancel').length, 0)
  await p.click('All spaces'); await p.wait(20)
  assert.equal(p.doc.querySelector('.sp-toast').textContent, '', 'the message does not follow to another screen')
})

test('words Ruby cannot use: explains, and keeps what was typed', async () => {
  const p = await boot(service())
  await p.click('New space')
  p.type('What do you want to keep track of?', 'xyzzy')
  await p.click('Review')
  assert.match(p.sheet().textContent, /could not turn that into a space/)
  assert.equal(p.field('What do you want to keep track of?').value, 'xyzzy')
  assert.equal(p.find('Review').getAttribute('aria-disabled'), null)
})

test('add an entry: typed values, exact cents, blanks left out', async () => {
  const p = await boot(service({ a: [DEFS.business, []] }))
  await p.space('a')
  await p.click('Add entry')
  assert.equal(p.sheet().querySelector('h2').textContent, 'New client', 'the form widget names the sheet')
  await p.click('Review')
  assert.match(p.sheet().textContent, /at least one field/)
  p.type('Name', 'Cedar')
  p.type('Value', '1,234.50')
  await p.click('Review')
  assert.match(p.sheet().textContent, /Enter an amount like 1234.50/)
  assert.equal(p.field('Value').getAttribute('aria-invalid'), 'true')
  assert.equal(p.doc.activeElement, p.field('Value'))
  p.type('Value', '4.35')
  assert.equal(p.field('Value').getAttribute('aria-invalid'), null, 'the error clears once the value is right')
  p.type('Follow-up', '2027-02-03')
  await p.click('Review')
  assert.deepEqual(p.svc.ops('preview')[0].change, { kind: 'add', id: 'a', rev: 1, values: { name: 'Cedar', value: 435, due: '2027-02-03' } })
  await p.confirm('Add entry')
  assert.equal(p.svc.spaces.get('a').rows.length, 1)
  assert.match(p.text(), /Cedar/)
})

test('number and amount entry: exact, and unclear input is refused instead of guessed', async () => {
  const p = await boot(service({ a: [define('N', [F('m', 'Money', 'money'), F('n', 'Num', 'number')], [W('table', 'T')]), []] }))
  await p.space('a')
  await p.click('Add entry')
  const tries = async (label, key, cases) => {
    for (const [text, want] of cases) {
      p.type('Money', ''); p.type('Num', ''); p.type(label, text)
      const n = p.svc.ops('preview').length
      await p.click('Review')
      const sent = p.svc.ops('preview')[n]
      assert.deepEqual(sent ? sent.change.values[key] : 'refused', want, `${label} ${text}`)
      if (sent) await p.click('Back')
    }
  }
  await tries('Money', 'm', [['0.29', 29], ['1.1', 110], ['12,5', 1250], ['-3', -300], ['\u22120.05', -5], ['１２', 1200], ['90071992547409.91', 9007199254740991], ['1.234', 'refused'], ['1,234', 'refused'], ['$5', 'refused'], ['90071992547409.92', 'refused']])
  await tries('Num', 'n', [['3', 3], ['-2.5', -2.5], ['0,5', 0.5], ['1,234', 'refused'], ['NaN', 'refused'], ['1e999', 'refused'], ['0x10', 'refused']])
  p.type('Num', '7')
  await p.click('Switch plus or minus for Num')
  assert.equal(p.field('Num').value, '-7')
})

test('edit an entry: sends only what changed and shows was and now from Ruby’s copy', async () => {
  const p = await boot(service({ a: [DEFS.business, PEOPLE] }))
  await p.space('a')
  await p.click(p.key('table1:row_1'))
  assert.equal(p.field('Value').value, '1200.50')
  await p.click('Review')
  assert.match(p.sheet().textContent, /Nothing has changed yet/)
  p.type('Name', '')
  p.type('Value', '1300')
  p.type('Follow-up', '')
  await p.click('Review')
  assert.deepEqual(p.svc.ops('preview')[0].change, { kind: 'update', id: 'a', rev: 1, row: 'row_1', values: { name: '', value: 130000, due: null } })
  assert.equal([...p.sheet().querySelectorAll('del')].some((d) => d.textContent.replace(/[^\d]/g, '') === '120050'), true)
  assert.equal([...p.sheet().querySelectorAll('ins')].some((d) => d.textContent.replace(/[^\d]/g, '') === '130000'), true)
  await p.click('Back')
  assert.equal(p.field('Value').value, '1300', 'going back keeps the form')
  assert.equal(p.svc.ops('cancel').length, 1)
  await p.click('Remove entry')
  assert.match(p.sheet().textContent, /Remove this entry\?.*Acme/s)
  await p.confirm('Remove entry')
  assert.equal(p.svc.spaces.get('a').rows.length, 1)
})

test('board, checklist: a tap proposes one change and the page moves only once it is saved', async () => {
  const p = await boot(service({ a: [DEFS.business, PEOPLE], b: [DEFS.custom, [{ name: 'Passport' }, { name: 'Charger', packed: true }]] }))
  await p.space('a')
  const pick = p.key('move0:row_1')
  pick.value = 'Won'
  pick.dispatchEvent(new p.win.Event('change', { bubbles: true }))
  await p.settle()
  assert.equal(pick.value, 'New')
  assert.deepEqual(p.svc.ops('preview')[0].change, { kind: 'update', id: 'a', rev: 1, row: 'row_1', values: { stage: 'Won' } })
  await p.confirm('Save changes')
  assert.equal(p.key('move0:row_1').value, 'Won')
  assert.equal(p.doc.activeElement, p.key('move0:row_1'), 'focus returns to the control')
  await p.click('All spaces')
  await p.wait(20)
  await p.space('b')
  assert.match(p.text(), /50%.*1 of 2/s)
  await p.click(p.key('check1:row_1'))
  assert.equal(p.key('check1:row_1').getAttribute('aria-checked'), 'false')
  assert.deepEqual(p.svc.ops('preview')[1].change.values, { packed: true })
  await p.confirm('Save changes')
  assert.equal(p.key('check1:row_1').getAttribute('aria-checked'), 'true')
  assert.match(p.text(), /100%/)
})

test('counter: taps add up locally, one review saves them, and a newer score is added to rather than replaced', async () => {
  const p = await boot(service({ a: [DEFS.game, [{ name: 'Ana', points: 3 }, { name: 'Bo' }]] }))
  await p.space('a')
  for (let i = 0; i < 3; i++) await p.click('Add 1 to Ana')
  await p.click('Take 1 from Ana')
  assert.equal(p.svc.ops('preview').length, 0)
  assert.match(p.text(), /Not saved: 3 to 5/)
  const other = p.svc.spaces.get('a')
  other.rows[0].values.points = 10; other.rev = 2
  await p.click('Review Ana')
  assert.match(p.sheet().textContent, /changed on another device/)
  await p.click('Use the latest version')
  assert.deepEqual(p.svc.ops('preview').at(-1).change, { kind: 'update', id: 'a', rev: 2, row: 'row_1', values: { points: 12 } })
  await p.confirm('Save changes')
  assert.equal(other.rows[0].values.points, 12)
  assert.doesNotMatch(p.text(), /Not saved/)
})

test('stale at confirm: a rename is rebuilt on the newer layout and never puts the old one back', async () => {
  const p = await boot(service({ a: [DEFS.business, PEOPLE] }))
  await p.space('a')
  await p.click('Space options')
  await p.click([...p.sheet().querySelectorAll('button')].find((b) => /^Rename/.test(b.textContent)))
  p.type('Name', 'Deals')
  await p.click('Review')
  const x = p.svc.spaces.get('a')
  x.definition.fields.push(F('phone', 'Phone', 'text')); x.rev = 5
  await p.confirm('Save changes')
  assert.match(p.sheet().textContent, /changed on another device while you were reviewing/)
  await p.click('Use the latest version')
  const change = p.svc.ops('preview').at(-1).change
  assert.equal(change.rev, 5)
  assert.ok(change.definition.fields.some((f) => f.key === 'phone'))
  await p.confirm('Save changes')
  assert.equal(x.title, 'Deals')
  assert.equal(p.sheet(), null)
})

test('an entry removed elsewhere: says so instead of proposing the edit', async () => {
  const p = await boot(service({ a: [DEFS.business, PEOPLE] }))
  await p.space('a')
  await p.click(p.key('table1:row_1'))
  p.type('Name', 'Acme Ltd')
  const x = p.svc.spaces.get('a')
  x.rows.shift(); x.rev = 2
  await p.click('Review')
  await p.click('Use the latest version')
  assert.match(p.sheet().textContent, /removed on another device/)
  assert.equal(p.svc.ops('preview').length, 1)
  assert.equal(p.field('Name').value, 'Acme Ltd')
})

test('lost answer to a confirm: never sent twice, says it may have been saved, then checks', async () => {
  for (const lose of [() => { throw new TypeError('network') }, () => [503, { ok: false, code: 'ruby_unavailable' }], () => [200, 'cut off']]) {
    const svc = service({ a: [DEFS.business, []] })
    svc.hooks.confirm = (r, run) => { run(); return lose() }
    const p = await boot(svc)
    await p.space('a')
    await p.click('Add entry')
    p.type('Name', 'Once')
    await p.click('Review')
    await p.confirm('Add entry')
    assert.match(p.sheet().textContent, /may or may not have been saved/)
    assert.equal(p.find('Add entry'), undefined)
    await p.click('Check now')
    assert.equal(svc.ops('confirm').length, 1)
    assert.equal(svc.spaces.get('a').rows.length, 1)
    assert.match(p.text(), /Once/)
    assert.doesNotMatch(p.doc.querySelector('.sp-toast').textContent, /added/)
  }
})

test('one at a time: double submit makes one preview, a double tap cannot confirm, two confirms send one', async () => {
  const p = await boot(service({ a: [DEFS.business, []] }))
  await p.space('a')
  await p.click('Add entry')
  p.type('Name', 'Solo')
  const go = p.find('Review')
  go.click(); go.click()
  await p.settle()
  assert.equal(p.svc.ops('preview').length, 1)
  await p.click('Add entry')
  assert.equal(p.svc.ops('confirm').length, 0, 'a tap within 400 ms of the review opening is ignored')
  p.later(1000)
  const yes = p.find('Add entry')
  yes.click(); yes.click()
  await p.settle()
  assert.equal(p.svc.ops('confirm').length, 1)
})

test('a review that is not the change asked for is refused and cancelled', async () => {
  for (const twist of [(c) => ({ ...c, kind: 'remove' }), (c) => ({ ...c, row: 'row_2' }), (c) => ({ ...c, id: 'b' }), (c) => ({ ...c, rev: 9 }), () => null]) {
    const svc = service({ a: [DEFS.custom, [{ name: 'One' }, { name: 'Two' }]] })
    svc.hooks.preview = (r, run) => { const [st, b] = run(); return [st, { ...b, change: twist(b.change) }] }
    const p = await boot(svc)
    await p.space('a')
    await p.click(p.key('check1:row_1'))
    assert.match(p.sheet().textContent, /unexpected.*Nothing was saved/s)
    assert.equal(p.find('Save changes'), undefined)
    assert.equal(svc.ops('cancel').length, 1)
  }
  const svc = service({ a: [DEFS.custom, [{ name: 'One' }]] })
  svc.hooks.preview = (r, run) => { const [st, b] = run(); return [st, { ...b, change: { ...b.change, notify: true } }] }
  const p = await boot(svc)
  await p.space('a')
  await p.click(p.key('check1:row_1'))
  assert.match(p.sheet().textContent, /also included: notify/)
})

test('a review runs out by itself, and a used-up one can be made again', async () => {
  const p = await boot(service({ a: [DEFS.custom, [{ name: 'One' }]] }))
  await p.space('a')
  await p.click(p.key('check1:row_1'))
  p.later(121000)
  await p.wait(1100)
  assert.match(p.sheet().textContent, /ran out. Nothing was saved/)
  assert.equal(p.find('Save changes'), undefined)
  await p.click('Review again')
  p.svc.tokens.clear()
  await p.confirm('Save changes')
  assert.match(p.sheet().textContent, /no longer valid/)
  await p.click('Review again')
  await p.confirm('Save changes')
  assert.equal(p.svc.spaces.get('a').rows[0].values.packed, true)
})

test('leaving: Escape and the phone’s Back cancel a review, typed words are not dropped without asking', async () => {
  const p = await boot(service({ a: [DEFS.custom, [{ name: 'One' }]] }))
  const esc = async () => { p.doc.querySelector('dialog').dispatchEvent(new p.win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await p.wait(20) }
  const back = async () => { p.win.history.back(); await p.wait(20) }
  await p.space('a')
  await p.click(p.key('check1:row_1'))
  await esc()
  assert.equal(p.sheet(), null)
  assert.equal(p.svc.ops('cancel').length, 1)
  assert.equal(p.doc.querySelector('h1').textContent, 'Pack list')
  await p.click(p.key('check1:row_1'))
  await back()
  assert.equal(p.sheet(), null)
  assert.equal(p.svc.ops('cancel').length, 2)
  assert.equal(p.doc.querySelector('h1').textContent, 'Pack list', 'Back closed the sheet, not the space')
  await p.click('Add entry')
  p.type('Name', 'Towel')
  await back()
  assert.match(p.sheet().textContent, /Discard what you typed/)
  await p.click('Keep editing')
  assert.equal(p.field('Name').value, 'Towel')
  await esc()
  await p.click('Discard')
  await p.wait(20)
  assert.equal(p.sheet(), null)
  await back()
  assert.equal(p.doc.querySelector('h1').textContent, 'Spaces')
})

test('closing while Ruby is still checking: the late review is cancelled, not shown', async () => {
  const svc = service({ a: [DEFS.custom, [{ name: 'One' }]] })
  let release
  svc.hooks.preview = (r, run) => new Promise((ok) => { release = () => ok(run()) })
  const p = await boot(svc)
  await p.space('a')
  await p.click(p.key('check1:row_1'))
  await p.click('Close')
  release()
  await p.wait(20)
  assert.equal(p.sheet(), null)
  assert.equal(svc.ops('cancel').length, 1)
  assert.equal(svc.tokens.size, 0)
})

// Everything the window still holds: markup, attributes, and what each field contains.
const held = (p) => p.doc.documentElement.outerHTML + [...p.doc.querySelectorAll('input,textarea,select')].map((e) => e.value).join('\n')
const PRIVATE = /Acme|Birch|Client pipeline|1200\.50|1300|Draft|row_1/
const LOSSES = [[[401, { error: 'session_expired' }], /signed out/], ['redirect', /signed out/], [[403, { ok: false, code: 'not_enrolled' }], /can’t open Spaces/],
  [[403, { ok: false, code: 'something_new' }], /can’t open Spaces/], [[409, { ok: false, code: 'caller_unknown' }], /can’t open Spaces/], [[409, { ok: false, code: 'held' }], /on hold/], [[409, { ok: false, code: 'disabled' }], /turned off/]]

// Until 2026-12 an edited form survived a sign-out so its words were not lost. That kept a saved record on screen after
// access was gone, so this expectation was reversed on purpose: private content wins over unsaved words.
test('access lost with an edited form or a review open: the sheet and its values go too, and nothing typed is kept', async () => {
  for (const [reply, words] of LOSSES) for (const at of ['preview', 'confirm', 'cancel']) {
    const svc = service({ a: [DEFS.business, PEOPLE] })
    const p = await boot(svc)
    await p.space('a')
    await p.click(p.key('table1:row_1'))
    p.type('Value', '1300')
    svc.hooks[at] = () => reply
    await p.click('Review')
    if (at === 'confirm') await p.confirm('Save changes')
    if (at === 'cancel') await p.click('Back')
    const name = `${at} ${JSON.stringify(reply)}`
    assert.match(p.text(), words, name)
    assert.match(p.text(), /was closed to keep it private. Nothing in it was saved/, name)
    assert.equal(p.sheet(), null, name)
    assert.equal(p.doc.querySelector('dialog').childNodes.length, 0, name)
    assert.doesNotMatch(held(p), PRIVATE, name)
    assert.equal(p.doc.activeElement, p.doc.querySelector('h1'), name)
    // Access is back: the entry is read again from Ruby, not from what the page had.
    svc.hooks[at] = undefined
    svc.spaces.get('a').rows[0].values.value = 777
    await p.wait(20)
    if (p.find('Reload page')) continue
    await p.click('Try again')
    await p.click(p.key('table1:row_1'))
    assert.equal(p.field('Value').value, '7.77', name)
    assert.equal(svc.spaces.get('a').rev, 1, name)
  }
})

test('access lost while adding: the typed words go with the rest', async () => {
  const svc = service({ a: [DEFS.business, PEOPLE] })
  const p = await boot(svc)
  await p.space('a')
  await p.click('Add entry')
  p.type('Name', 'Draft')
  svc.hooks.preview = () => [401, { error: 'session_expired' }]
  await p.click('Review')
  assert.match(p.text(), /signed out/)
  assert.equal(p.sheet(), null)
  assert.doesNotMatch(held(p), PRIVATE)
})

test('access lost after loading: a refresh, coming back, and a later page of entries each clear the open space', async () => {
  for (const [reply, words] of LOSSES) for (const how of ['refresh', 'back', 'back with a form open', 'page two']) {
    const rows = how === 'page two' ? Array.from({ length: 70 }, () => PEOPLE[0]) : PEOPLE
    const svc = service({ a: [DEFS.business, rows, { projection: { source: 'goals', as_of: 1800000000, items: [{ title: 'Birch goal', status: 'open' }] } }] })
    const p = await boot(svc)
    if (how === 'page two') svc.hooks.show = (r) => r.offset ? reply : undefined
    await p.space('a')
    if (how !== 'page two') {
      assert.match(p.text(), /Acme/)
      if (how === 'back with a form open') { await p.click(p.key('table1:row_1')); p.type('Value', '1300') }
      svc.hooks.show = () => reply
      if (how === 'refresh') await p.click('Refresh')
      else { p.doc.dispatchEvent(new p.win.Event('visibilitychange')); await p.settle() }
    }
    const name = `${how} ${JSON.stringify(reply)}`
    assert.match(p.text(), words, name)
    assert.equal(p.sheet(), null, name)
    assert.doesNotMatch(held(p), PRIVATE, name)
  }
})

test('access lost while a change is being saved: everything is cleared, and the late answer brings nothing back', async () => {
  for (const late of [(run) => run(), () => { throw new TypeError('network') }]) {
    const svc = service({ a: [DEFS.business, PEOPLE] })
    const p = await boot(svc)
    await p.space('a')
    await p.click(p.key('table1:row_1'))
    p.type('Value', '1300')
    let deny, answer
    svc.hooks.show = () => new Promise((ok) => { deny = () => ok([403, { ok: false, code: 'not_enrolled' }]) })
    p.key('refresh').click()
    await p.click('Review')
    svc.hooks.confirm = (r, run) => new Promise((ok) => { answer = () => ok() }).then(() => late(run))
    await p.confirm('Save changes')
    deny()
    await p.settle()
    assert.match(p.text(), /can’t open Spaces.*may or may not have been saved/s)
    answer()
    await p.settle()
    assert.match(p.text(), /can’t open Spaces/)
    assert.equal(p.sheet(), null)
    assert.equal(p.doc.querySelector('.sp-toast').textContent, '')
    assert.doesNotMatch(held(p), PRIVATE)
    assert.equal(p.calls.filter((c) => c.request.op === 'confirm').length, 1)
  }
})

test('the live section follows the newest page: items withdrawn while entries load are taken down at once', async () => {
  const item = (title) => ({ title, status: 'open' })
  const live = (...titles) => ({ source: 'goals', as_of: 1800000000, items: titles.map(item) })
  const rows = Array.from({ length: 120 }, (_, i) => ({ name: `Plan ${i + 1}` }))
  for (const [next, left] of [[null, []], [live('Kept'), ['Kept']]]) {
    const svc = service({ a: [DEFS.custom, rows, { projection: live('Kept', 'Withdrawn') }] })
    const p = await boot(svc)
    let release
    svc.hooks.show = (r, run) => {
      if (r.offset === 50) svc.spaces.get('a').projection = next
      if (r.offset === 100) return new Promise((ok) => { release = () => ok(run()) })
    }
    const titles = () => [...p.doc.querySelectorAll('[data-widget=projection] b')].map((b) => b.textContent)
    await p.space('a')
    assert.match(p.text(), /Loading entries/)
    assert.deepEqual(titles(), left, 'while the last page is still on its way')
    release()
    await p.settle()
    assert.deepEqual(titles(), left)
    assert.match(p.text(), /0 of 120/)
    // The same during a quiet refresh that then fails.
    svc.spaces.get('a').projection = live('Kept', 'Withdrawn')
    svc.hooks.show = undefined
    await p.click('Refresh')
    assert.deepEqual(titles(), ['Kept', 'Withdrawn'])
    svc.hooks.show = (r) => { if (r.offset === 50) svc.spaces.get('a').projection = next; if (r.offset === 100) throw new TypeError('offline') }
    await p.click('Refresh')
    assert.deepEqual(titles(), left)
    assert.match(p.text(), /Only 100 of 120/)
  }
})

test('counter with a lost answer: the step is never offered again, whichever way the review is left', async () => {
  const lost = [() => { throw new TypeError('network') }, () => [503, { ok: false, code: 'spaces_unavailable' }], () => [409, { ok: false, code: 'storage_error' }]]
  const leave = {
    check: (p) => p.click('Check now'), close: (p) => p.click('Close'),
    escape: async (p) => { p.doc.querySelector('dialog').dispatchEvent(new p.win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await p.wait(20) },
    back: async (p) => { p.win.history.back(); await p.wait(20) }
  }
  for (const committed of [true, false]) for (const lose of lost) for (const [how, go] of Object.entries(leave)) {
    const svc = service({ a: [DEFS.game, [{ name: 'Ana', points: 3 }, { name: 'Bo', points: 8 }]] })
    svc.hooks.confirm = (r, run) => { if (committed) run(); return lose() }
    const p = await boot(svc)
    await p.space('a')
    await p.click('Add 1 to Bo')
    await p.click('Add 1 to Ana')
    await p.click('Review Ana')
    await p.confirm('Save changes')
    assert.match(p.sheet().textContent, /may or may not have been saved/)
    await go(p)
    await p.settle()
    const now = committed ? 4 : 3, name = `${how} committed=${committed}`
    assert.equal(p.sheet(), null, name)
    assert.equal(p.doc.querySelector('output').textContent, String(now), name)
    assert.equal(p.find('Review Ana'), undefined, name)
    assert.ok(p.find('Review Bo'), 'a step that was never sent is still there')
    assert.equal(p.calls.filter((c) => c.request.op === 'confirm').length, 1, name)
    svc.hooks.confirm = undefined
    await p.click('Add 1 to Ana')
    await p.click('Review Ana')
    await p.confirm('Save changes')
    assert.equal(svc.spaces.get('a').rows[0].values.points, now + 1, name)
  }
})

test('a lost answer, then access lost before checking: still says it may have been saved', async () => {
  const svc = service({ a: [DEFS.game, [{ name: 'Ana', points: 3 }]] })
  svc.hooks.confirm = (r, run) => { run(); throw new TypeError('network') }
  const p = await boot(svc)
  await p.space('a')
  await p.click('Add 1 to Ana')
  await p.click('Review Ana')
  await p.confirm('Save changes')
  svc.hooks.show = () => [409, { ok: false, code: 'held' }]
  p.doc.dispatchEvent(new p.win.Event('visibilitychange'))
  await p.settle()
  assert.match(p.text(), /on hold.*may or may not have been saved/s)
  assert.doesNotMatch(p.text(), /Nothing in it was saved/)
  assert.doesNotMatch(held(p), /Ana|Scorekeeper/)
})

test('counter with a lost answer and no connection: no old score is shown as if it were current', async () => {
  const svc = service({ a: [DEFS.game, [{ name: 'Ana', points: 3 }]] })
  const p = await boot(svc)
  await p.space('a')
  await p.click('Add 1 to Ana')
  await p.click('Review Ana')
  svc.hooks.confirm = (r, run) => { run(); throw new TypeError('network') }
  svc.hooks.show = () => { throw new TypeError('network') }
  await p.confirm('Save changes')
  await p.click('Check now')
  assert.match(p.text(), /No connection/)
  assert.equal(p.doc.querySelector('output'), null)
  svc.hooks.show = undefined
  await p.wait(20)
  await p.click('Try again')
  assert.equal(p.doc.querySelector('output').textContent, '4')
  assert.doesNotMatch(p.text(), /Not saved/)
})

test('a change Ruby already applied is reported as saved, not offered again', async () => {
  const svc = service({ a: [DEFS.game, [{ name: 'Ana', points: 3 }]] })
  svc.hooks.confirm = (r, run) => { run(); return [409, { ok: false, code: 'already_applied' }] }
  const p = await boot(svc)
  await p.space('a')
  await p.click('Add 1 to Ana')
  await p.click('Review Ana')
  await p.confirm('Save changes')
  assert.equal(p.sheet(), null)
  assert.equal(p.doc.querySelector('output').textContent, '4')
  assert.doesNotMatch(p.text(), /Not saved/)
  assert.match(p.doc.querySelector('.sp-toast').textContent, /Changes saved/)
})

test('a refusal counts from its status alone: a denial whose body stalls or breaks clears everything at once', async () => {
  const bodies = { stalls: () => new Promise(() => {}), breaks: () => Promise.reject(new TypeError('terminated')) }
  for (const [status, words] of [[401, /signed out/], [403, /can’t open Spaces/]]) for (const [how, body] of Object.entries(bodies)) {
    for (const at of ['list', 'open', 'refresh', 'visibilitychange', 'pageshow', 'preview', 'confirm', 'cancel']) {
      const name = `${status} ${how} ${at}`
      const svc = service({ a: [DEFS.business, PEOPLE] })
      const deny = () => [status, body]
      if (at === 'list') svc.hooks.list = deny
      const p = await boot(svc)
      if (at === 'open') svc.hooks.show = deny
      if (at !== 'list') await p.space('a')
      if (at === 'refresh') { svc.hooks.show = deny; await p.click('Refresh') } else if (!['list', 'open'].includes(at)) {
        await p.click(p.key('table1:row_1'))
        p.type('Value', '1300')
        svc.hooks[at === 'visibilitychange' || at === 'pageshow' ? 'show' : at] = deny
        if (svc.hooks.show) await p.returned(at)
        else {
          await p.click('Review')
          if (at === 'confirm') await p.confirm('Save changes')
          if (at === 'cancel') await p.click('Back')
        }
        assert.match(p.text(), /was closed to keep it private. Nothing in it was saved/, name)
      }
      assert.match(p.text(), words, name)
      assert.equal(p.sheet(), null, name)
      assert.equal(p.doc.querySelector('dialog').childNodes.length, 0, name)
      assert.doesNotMatch(held(p), PRIVATE, name)
      assert.equal(svc.spaces.get('a').rev, 1, name)
    }
  }
})

const goals = (...titles) => ({ source: 'goals', as_of: 1800000000, items: titles.map((title) => ({ title, status: 'open' })) })
const liveTitles = (p) => [...p.doc.querySelectorAll('[data-widget=projection] b')].map((b) => b.textContent)

test('coming back with a sheet open: items withdrawn meanwhile go at once, the work in the sheet stays', async () => {
  for (const how of ['visibilitychange', 'pageshow']) for (const [next, left] of [[null, []], [goals('Kept'), ['Kept']]]) for (const at of ['options', 'entry', 'review']) {
    const name = `${how} ${at} ${left}`
    const svc = service({ a: [DEFS.business, PEOPLE, { projection: goals('Kept', 'Withdrawn') }] })
    const p = await boot(svc)
    await p.space('a')
    assert.deepEqual(liveTitles(p), ['Kept', 'Withdrawn'])
    if (at === 'options') await p.click('Space options')
    else { await p.click(p.key('table1:row_1')); p.type('Value', '1300') }
    if (at === 'review') await p.click('Review')
    svc.spaces.get('a').projection = next   // at the same revision
    await p.returned(how)
    assert.ok(p.sheet(), name)
    assert.doesNotMatch(held(p), /Withdrawn/, name)
    assert.deepEqual(liveTitles(p), left, name)
    if (at === 'review') await p.click('Back')
    if (at !== 'options') { assert.equal(p.field('Value').value, '1300', name); await p.click('Close'); await p.click('Discard') } else await p.click('Close')
    await p.wait(20)
    assert.equal(p.sheet(), null, name)
    assert.deepEqual(liveTitles(p), left, name)
    assert.doesNotMatch(held(p), /Withdrawn/, name)
  }
})

test('a higher revision withdrawing a goal wins over request order without losing the draft', async () => {
  for (const first of [0, 1]) {
    const svc = service({ a: [DEFS.business, PEOPLE, { projection: goals('Withdrawn') }] })
    const p = await boot(svc)
    await p.space('a')
    const reads = []
    svc.hooks.show = (_, snapshot) => new Promise((deliver) => reads.push({ snapshot, deliver }))
    await p.click('Refresh')
    await p.click(p.key('table1:row_1'))
    p.type('Value', '1300')
    await p.returned()
    assert.equal(reads.length, 2)
    // B captured the goal before revocation; A's second grant check finished after it.
    const before = reads[1].snapshot()
    const saved = svc.spaces.get('a')
    saved.rev++
    saved.projection = null
    const replies = [reads[0].snapshot(), before]
    for (const i of [first, 1 - first]) {
      reads[i].deliver(replies[i]); await p.settle()
      if (i === 0) assert.deepEqual(liveTitles(p), [])
    }
    assert.doesNotMatch(held(p), /Withdrawn/)
    assert.equal(p.field('Value').value, '1300')
    await p.click('Close'); await p.click('Discard'); await p.wait(20)
    assert.equal(p.sheet(), null)
    assert.doesNotMatch(held(p), /Withdrawn/)
  }
})

test('withdrawn items stay gone: an older answer that arrives late does not bring them back', async () => {
  // Each answer is made when it is asked for and delivered when the test says so.
  const slow = (svc) => { const out = []; svc.hooks.show = (r, run) => { const answer = run(); return new Promise((ok) => out.push(() => ok(answer))) }; return out }
  const rows = Array.from({ length: 70 }, (_, i) => ({ name: `Plan ${i + 1}` }))
  const cases = {
    'two checks': async (p, svc) => { await p.click('Space options'); const out = slow(svc); await p.returned(); return out },
    'a refresh, then a check': async (p, svc) => { const out = slow(svc); await p.click('Refresh'); await p.click('Space options'); return out },
    'a check, then the sheet is closed and the page refreshed': async (p, svc) => { await p.click('Space options'); const out = slow(svc); await p.returned(); await p.click('Close'); await p.wait(20); return out }
  }
  for (const [name, prepare] of Object.entries(cases)) {
    const svc = service({ a: [DEFS.custom, [{ name: 'One' }], { projection: goals('Kept', 'Withdrawn') }] })
    const p = await boot(svc)
    await p.space('a')
    const out = await prepare(p, svc)
    svc.spaces.get('a').projection = goals('Kept')
    await p.returned()
    assert.equal(out.length, 2, name)
    out[1](); await p.settle()
    assert.deepEqual(liveTitles(p), ['Kept'], name)
    out[0](); await p.settle()
    assert.deepEqual(liveTitles(p), ['Kept'], name)
    assert.doesNotMatch(held(p), /Withdrawn/, name)
  }
  // Still loading: the second page was asked for before the check, and arrives after it or not at all.
  for (const lost of [false, true]) {
    const svc = service({ a: [DEFS.custom, rows, { projection: goals('Kept', 'Withdrawn') }] })
    const p = await boot(svc)
    let release
    svc.hooks.show = (r, run) => { if (r.offset) { const answer = run(); return new Promise((ok, no) => { release = () => lost ? no(new TypeError('network')) : ok(answer) }) } }
    await p.space('a')
    await p.click('Space options')
    svc.spaces.get('a').projection = null
    await p.returned()
    assert.deepEqual(liveTitles(p), [])
    release(); await p.settle()
    assert.deepEqual(liveTitles(p), [], `lost=${lost}`)
    assert.match(p.text(), lost ? /Only 50 of 70/ : /0 of 70/)
  }
})

test('a check asked for before access was lost does not bring its items back afterwards', async () => {
  const svc = service({ a: [DEFS.custom, [{ name: 'One' }], { projection: goals('Withdrawn') }] })
  const p = await boot(svc)
  await p.space('a')
  await p.click('Space options')
  let release
  svc.hooks.show = (r, run) => { const answer = run(); return new Promise((ok) => { release = () => ok(answer) }) }
  await p.returned()
  svc.hooks.show = () => [403, { ok: false, code: 'not_enrolled' }]
  await p.returned()
  assert.match(p.text(), /can’t open Spaces/)
  svc.hooks.show = undefined
  svc.spaces.get('a').projection = null
  await p.wait(20)
  await p.click('Try again')
  release(); await p.settle()
  assert.deepEqual(liveTitles(p), [])
  assert.doesNotMatch(held(p), /Withdrawn/)
})

test('counter just saved: its step cannot be offered again before the new score arrives, other rows go on', async () => {
  for (const applied of [false, true]) for (const reread of ['slow', 'fails first']) {
    const name = `already_applied=${applied} ${reread}`
    const svc = service({ a: [DEFS.game, [{ name: 'Ana', points: 3 }, { name: 'Bo', points: 8 }]] })
    if (applied) svc.hooks.confirm = (r, run) => { run(); return [409, { ok: false, code: 'already_applied' }] }
    const p = await boot(svc)
    await p.space('a')
    await p.click('Add 1 to Bo')
    await p.click('Add 1 to Ana')
    await p.click('Review Ana')
    let release
    svc.hooks.show = (r, run) => new Promise((ok, no) => { release = () => reread === 'slow' ? ok(run()) : no(new TypeError('network')) })
    const old = p.key('plus0:row_1')
    await p.confirm('Save changes')
    assert.equal(p.sheet(), null, name)
    const locked = async () => {
      for (const b of [old, p.find('Add 1 to Ana'), p.find('Take 1 from Ana')]) await p.click(b)
      assert.equal(p.find('Add 1 to Ana').getAttribute('aria-disabled'), 'true', name)
      assert.equal(p.find('Review Ana'), undefined, name)
      assert.doesNotMatch(p.text(), /Not saved: [34] /, name)
    }
    await locked()
    await p.click('Add 1 to Bo')
    assert.match(p.text(), /Not saved: 8 to 10/, name)
    release(); await p.settle()
    if (reread !== 'slow') {
      assert.match(p.text(), /Could not refresh/)
      await locked()
      svc.hooks.show = undefined
      await p.click('Try again')
    }
    assert.equal(p.doc.querySelector('output').textContent, '4', name)
    assert.match(p.text(), /Not saved: 8 to 10/, name)
    svc.hooks.show = undefined
    await p.click('Add 1 to Ana')
    assert.match(p.text(), /Not saved: 4 to 5/, name)
    await p.click('Review Ana')
    assert.deepEqual(svc.ops('preview').at(-1).change.values, { points: 5 }, name)
  }
})

const LONG = 'A long note. '.repeat(40)
// Forms with typed words, up to the tap whose answer is lost. The last two lose the answer to a different change than the typed one.
const TYPED = {
  add: async (p) => { await p.click('Add entry'); p.type('Insight', LONG); await p.click('Review'); await p.confirm('Add entry'); return ['Insight', LONG] },
  edit: async (p) => { await p.click(p.key('note0:row_1')); p.type('Insight', LONG); await p.click('Review'); await p.confirm('Save changes'); return ['Insight', LONG] },
  words: async (p) => { await p.click('Space options'); await p.click([...p.sheet().querySelectorAll('button')].find((b) => b.textContent.startsWith('Change with words'))); p.type('What should change?', LONG); await p.click('Review'); await p.confirm('Save changes'); return ['What should change?', LONG] },
  'remove under an edit': async (p) => { await p.click(p.key('note0:row_1')); p.type('Insight', LONG); await p.click('Remove entry'); await p.confirm('Remove entry'); return ['Insight', LONG] }
}
const LEAVE = { check: (p) => p.click('Check now'), button: (p) => p.click('Back'), escape: (p) => p.escape(), history: (p) => p.back() }

// History traversal can take multiple event-loop turns (especially on Windows). Wait for the
// actual transition, not a fixed sleep, without retrying Back or synthesizing a popstate.
async function traverseOnce(p, action, name) {
  let timer, listener
  const popped = new Promise((resolve, reject) => {
    listener = resolve
    p.win.addEventListener('popstate', listener, { once: true })
    timer = setTimeout(() => reject(new Error(`No popstate: ${name}`)), 3000)
  })
  try {
    await Promise.all([popped, action()])
    await p.settle()
  } finally {
    clearTimeout(timer)
    p.win.removeEventListener('popstate', listener)
  }
}

test('a lost answer never costs typed words: they stay until discarded, and cannot be sent again', async () => {
  for (const [what, submit] of Object.entries(TYPED)) for (const [how, leave] of Object.entries(LEAVE)) for (const committed of [true, false]) for (const online of [true, false]) {
    const name = `${what} ${how} committed=${committed} online=${online}`
    const svc = service({ a: [DEFS.research, [{ name: 'Old', insight: 'x' }]] })
    svc.hooks.confirm = (r, run) => { if (committed) run(); throw new TypeError('network') }
    const p = await boot(svc)
    await p.space('a')
    const [label, text] = await submit(p)
    assert.match(p.sheet().textContent, /may or may not have been saved/, name)
    if (!online) svc.hooks.show = () => { throw new TypeError('network') }
    const shows = p.calls.filter((c) => c.request.op === 'show').length
    await leave(p); await p.settle()
    const still = () => {
      assert.ok(p.sheet(), name)
      assert.equal(p.field(label).value, text, name)
      assert.match(p.sheet().textContent, /may or may not have been saved/, name)
    }
    still()
    assert.ok(p.calls.filter((c) => c.request.op === 'show').length > shows, `${name}: read again`)
    if (!online) assert.match(p.text(), /No connection/, name)
    // Nothing here sends anything more, by a button or by the keyboard's Go key.
    const sent = () => p.calls.filter((c) => ['preview', 'confirm'].includes(c.request.op)).length
    assert.equal(sent(), 2, name)
    for (const b of ['Review', 'Remove entry', 'Save changes', 'Add entry']) assert.equal(p.find(b), undefined, `${name}: ${b}`)
    p.sheet().querySelector('form').dispatchEvent(new p.win.Event('submit', { bubbles: true, cancelable: true }))
    await p.settle()
    assert.equal(sent(), 2, name)
    // Every way out asks first.
    for (const out of [() => p.click(p.sheet().querySelector('.sp-head button')), () => p.escape(), () => p.back()]) {
      await out()
      assert.match(p.sheet().textContent, /Discard what you typed/, name)
      await p.click('Keep editing')
      still()
    }
    await p.returned()
    still()
    await p.escape()
    await traverseOnce(p, () => p.click('Discard'), name)
    assert.equal(p.sheet(), null, name)
    assert.doesNotMatch(p.doc.querySelector('.sp-toast').textContent, /added|saved|removed/i, name)
    svc.hooks.show = undefined
    if (!online) await p.click('Try again')
    assert.equal(p.doc.querySelector('h1').textContent, 'Research watch', name)
    assert.equal(svc.spaces.get('a').rev, committed ? 2 : 1, name)
    // The page works again, and Back still leads to the list.
    await p.click('Add entry')
    assert.ok(p.find('Review'), name)
    await traverseOnce(p, () => p.click('Close'), name)
    await traverseOnce(p, () => p.back(), name)
    assert.equal(p.doc.querySelector('h1').textContent, 'Spaces', name)
  }
})

test('a new space with a lost answer: the description or template is kept too, above the list read again', async () => {
  for (const template of [false, true]) {
    const svc = service()
    svc.hooks.confirm = () => { throw new TypeError('network') }
    const p = await boot(svc)
    await p.click('New space')
    const [label, text] = template ? ['Template', JSON.stringify(DEFS.game)] : ['What do you want to keep track of?', 'Track my clients']
    if (template) await p.click('Use a template instead')
    p.type(label, text)
    await p.click('Review')
    await p.confirm('Create space')
    const lists = svc.ops('list').length
    await p.click('Back')
    assert.ok(p.sheet(), 'the form is still open')
    assert.equal(p.field(label).value, text)
    assert.equal(p.find('Review'), undefined)
    assert.equal(p.find('Use a template instead'), undefined)
    assert.equal(svc.ops('list').length, lists + 1)
    await p.escape()
    await p.click('Discard'); await p.wait(20)
    assert.equal(p.sheet(), null, 'nothing typed is left, so the sheet closes')
    assert.match(p.text(), /Make your first space/)
  }
})

test('words kept after a lost answer still go when access is refused', async () => {
  for (const [reply, words] of [...LOSSES, [[403, () => new Promise(() => {})], /can’t open Spaces/]]) for (const when of ['on the first read', 'later']) {
    const name = `${when} ${JSON.stringify(reply)}`
    const svc = service({ a: [DEFS.business, PEOPLE] })
    svc.hooks.confirm = () => { throw new TypeError('network') }
    const p = await boot(svc)
    await p.space('a')
    await p.click(p.key('table1:row_1'))
    p.type('Name', 'Draft')
    await p.click('Review')
    await p.confirm('Save changes')
    if (when === 'later') { await p.escape(); assert.equal(p.field('Name').value, 'Draft') }
    svc.hooks.show = () => reply
    if (when === 'later') await p.returned(); else await p.escape()
    assert.match(p.text(), words, name)
    assert.match(p.text(), /may or may not have been saved/, name)
    assert.equal(p.sheet(), null, name)
    assert.equal(p.doc.querySelector('dialog').childNodes.length, 0, name)
    assert.doesNotMatch(held(p), PRIVATE, name)
  }
})

test('refusals: each of Ruby’s codes gets its own words, and only a real conflict offers the latest version', async () => {
  const cases = { data_loss: /lose details/, would_lose_data: /lose details/, nothing_to_undo: /no change left to undo/, no_change: /would not change anything/, archived: /is archived/, not_archived: /not archived/,
    needs_fields: /what each entry should hold/, needs_options: /choices/, secret: /password or key/, row_limit: /2,000 entries/, space_limit: /50 spaces/, storage_full: /out of storage/, too_large: /size limit/,
    row_not_found: /no longer exists/, busy: /Ruby is busy/, store_corrupt: /can’t open its saved spaces/, spaces_unavailable: /isn’t available/, needs_spaces: /isn’t available/, brand_new_code: /did not accept this change/ }
  const p = await boot(service({ a: [DEFS.custom, [{ name: 'One' }]] }))
  await p.space('a')
  const send = async (code) => { p.svc.hooks.preview = () => [409, { ok: false, code }]; await p.click(p.key('check1:row_1')); const t = p.sheet().textContent; const latest = p.find('Use the latest version'); await p.click('Close'); await p.wait(20); return [t, latest] }
  for (const [code, words] of Object.entries(cases)) {
    const [text, latest] = await send(code)
    assert.match(text, words, code)
    assert.match(text, /Nothing was saved/, code)
    assert.match(text, new RegExp(`Reference: ${code}`), code)
    assert.doesNotMatch(text, /another device/, code)
    assert.equal(latest, undefined, code)
  }
  const [text, latest] = await send('stale')
  assert.match(text, /changed on another device/)
  assert.ok(latest)
  // The same at the last step.
  p.svc.hooks.preview = undefined
  p.svc.hooks.confirm = () => [409, { ok: false, code: 'data_loss' }]
  await p.click(p.key('check1:row_1'))
  await p.confirm('Save changes')
  assert.match(p.sheet().textContent, /lose details.*Nothing was saved/s)
  assert.doesNotMatch(p.sheet().textContent, /another device/)
})

test('undo: Ruby’s whole description of what comes back is readable before confirming, up to 128 KiB', async () => {
  const old = { row: 'row_1', vals: { name: '한국어 😀 <b>', insight: 'same start '.repeat(700) + 'END-OF-NOTE' } }
  let summary = `Undo the last change to "Research watch".\nEntry row_1 goes back to:\n${JSON.stringify(old, null, 2)}\n`
  const size = (t) => Buffer.byteLength(t, 'utf8')
  summary += 'x'.repeat(128 * 1024 - size(summary) - 9) + '\nLAST-END'
  assert.equal(size(summary), 128 * 1024)
  const svc = service({ a: [DEFS.research, [{ name: 'Now', insight: 'n' }]] })
  svc.hooks.preview = (r, run) => { const [st, b] = run(); return [st, { ...b, summary }] }
  const p = await boot(svc)
  await p.space('a')
  await p.click('Space options')
  await p.click([...p.sheet().querySelectorAll('button')].find((b) => b.textContent.startsWith('Undo last change')))
  const el = p.sheet().querySelector('.sp-said')
  assert.equal(el.textContent, summary, 'every character, with its line breaks')
  assert.equal(el.closest('details,[hidden]'), null, 'not folded away')
  assert.equal(p.sheet().querySelector('.sp-said b'), null)
  const css = p.win.getComputedStyle(el)
  assert.equal(css.whiteSpace, 'pre-wrap')
  assert.equal(css.getPropertyValue('overflow-wrap'), 'anywhere')
  for (const k of ['-webkit-line-clamp', 'max-height', 'text-overflow']) assert.ok(['', 'none', 'clip'].includes(css.getPropertyValue(k)), k)
  assert.equal(p.win.getComputedStyle(el.closest('.sp-body')).getPropertyValue('overflow-y'), 'auto', 'the sheet scrolls, the button stays in view')
  assert.equal(svc.ops('confirm').length, 0)
  await p.confirm('Undo change')
  assert.equal(svc.ops('confirm').length, 1)
})

test('a failed refresh keeps the last copy and says it may be old', async () => {
  const svc = service({ a: [DEFS.business, PEOPLE] })
  const p = await boot(svc)
  await p.space('a')
  svc.hooks.show = () => { throw new TypeError('offline') }
  await p.click('Refresh')
  assert.match(p.text(), /Could not refresh. This may be out of date/)
  assert.match(p.text(), /Acme/)
  svc.hooks.show = undefined
  await p.click('Try again')
  assert.doesNotMatch(p.text(), /Could not refresh/)
})

test('many entries: every page counts towards totals, a change midway starts over, a gap is stated', async () => {
  const rows = Array.from({ length: 120 }, (_, i) => ({ name: `Plan ${i + 1}`, cost: 100 }))
  const svc = service({ a: [DEFS.subscription, rows] })
  let n = 0
  svc.hooks.show = () => { if (++n === 2) svc.spaces.get('a').rev += 1 }
  const p = await boot(svc)
  await p.space('a')
  assert.deepEqual(svc.ops('show').map((r) => r.offset), [undefined, 50, undefined, 50, 100])
  assert.equal(p.doc.querySelector('[data-widget=summary] .sp-big').textContent.replace(/\D/g, ''), '12000')
  assert.equal(p.doc.querySelectorAll('tbody tr').length, 25)
  await p.click('Show 25 more of 120')
  assert.equal(p.doc.querySelectorAll('tbody tr').length, 50)
  svc.hooks.show = (r) => { if (r.offset === 100) throw new TypeError('offline') }
  await p.click('Refresh')
  assert.match(p.text(), /Only 100 of 120 entries loaded, so totals are incomplete/)
})

test('chart and total: grouped by month over a long span, exact cents, no currency invented', async () => {
  const p = await boot(service({ a: [DEFS.subscription, [{ name: 'A', cost: 10, renews: '2027-01-03' }, { name: 'B', cost: 20, renews: '2027-01-20' }, { name: 'C', cost: 1005, renews: '2027-03-01' }, { name: 'D' }]] }))
  await p.space('a')
  const bars = [...p.doc.querySelectorAll('[data-widget=chart] li')].map((x) => x.textContent)
  assert.equal(bars.length, 2)
  assert.match(bars[0], /2027.*0\.30$/)
  assert.match(bars[1], /2027.*10\.05$/)
  assert.match(p.doc.querySelector('[data-widget=summary]').textContent, /10\.35.*3 entries/)
})

test('quiz: answer hidden until asked, score kept on the page only', async () => {
  const p = await boot(service({ a: [DEFS.quiz, [{ question: 'France?', answer: 'Paris' }, { question: 'Peru?', answer: 'Lima' }]] }))
  await p.space('a')
  const card = () => p.doc.querySelector('[data-widget=quiz]').textContent
  assert.doesNotMatch(card(), /Paris/)
  await p.click('Show answer')
  assert.match(card(), /Paris/)
  await p.click('Got it')
  assert.match(card(), /Peru/)
  await p.click('Show answer')
  await p.click('Missed it')
  assert.match(card(), /1 of 2/)
  assert.deepEqual(p.svc.log.map((r) => r.op), ['list', 'show'])
})

test('notes and the live section from Ruby: shown read only with its time', async () => {
  const p = await boot(service({ a: [DEFS.research, [{ name: 'Batteries', insight: 'Line one\nLine two' }], { projection: { source: 'research', as_of: 1800000000, items: [{ title: 'Solid state', status: 'watching' }] } }] }))
  await p.space('a')
  assert.match(p.doc.querySelector('[data-widget=note]').textContent, /Batteries.*Line one\nLine two/s)
  const card = p.doc.querySelector('[data-widget=projection]')
  assert.match(card.textContent, /From your research.*Solid state.*watching.*Read only, as of/s)
  assert.equal(card.querySelectorAll('button').length, 0)
})

test('options: words, pin and schedule, undo, duplicate, archive and restore send the contract’s changes', async () => {
  const p = await boot(service({ a: [DEFS.custom, [{ name: 'One' }]] }))
  const option = async (name) => { await p.click('Space options'); await p.click([...p.sheet().querySelectorAll('button')].find((b) => b.textContent.startsWith(name))) }
  await p.space('a')
  await option('Change with words')
  p.type('What should change?', 'add notes')
  await p.click('Review')
  assert.deepEqual(p.svc.ops('preview').at(-1).change, { kind: 'redesign', id: 'a', rev: 1, text: 'add notes' })
  assert.match(p.sheet().textContent, /New field.*Notes \(Long text\)/)
  await p.confirm('Save changes')
  await option('Pin and schedule')
  await p.click('Review')
  assert.match(p.sheet().textContent, /Nothing has changed yet/)
  p.field('Pin to the top').checked = true
  p.field('Weekdays').checked = true
  await p.click('Review')
  assert.deepEqual(p.svc.ops('preview').at(-1).change, { kind: 'preferences', id: 'a', rev: 2, pinned: true, visibility: 'weekdays' })
  await p.confirm('Save changes')
  await option('Undo last change')
  assert.deepEqual(p.svc.ops('preview').at(-1).change, { kind: 'undo', id: 'a', rev: 3 })
  await p.confirm('Undo change')
  await option('Archive')
  await p.confirm('Archive space')
  assert.equal(p.doc.querySelector('h1').textContent, 'Spaces')
  await p.click('Archived')
  assert.deepEqual(p.svc.ops('list').at(-1), { op: 'list', archived: true })
  await p.space('a')
  assert.equal(p.find('Add entry'), undefined, 'an archived space has no edit controls')
  await p.click(p.key('check1:row_1'))
  assert.equal(p.sheet(), null)
  await p.click('Restore space')
  await p.confirm('Restore space')
  assert.equal(p.svc.spaces.get('a').archived, false)
  assert.ok(p.find('Add entry'))
  await option('Duplicate')
  await p.confirm('Duplicate space')
  assert.equal(p.svc.spaces.size, 2)
  assert.equal(p.svc.ops('show').at(-1).id, 'spc_new' + p.svc.n)
})

test('templates: copied out by export, pasted in as an ordinary reviewed create', async () => {
  const p = await boot(service({ a: [DEFS.game, [{ name: 'Private Ana', points: 1 }]] }))
  await p.space('a')
  await p.click('Space options')
  await p.click([...p.sheet().querySelectorAll('button')].find((b) => /^Copy as template/.test(b.textContent)))
  const text = p.field('Template').value
  assert.deepEqual(JSON.parse(text), DEFS.game)
  let copied
  Object.defineProperty(p.win.navigator, 'clipboard', { value: { writeText: async (t) => { copied = t } }, configurable: true })
  await p.click('Copy template')
  assert.equal(copied, text)
  await p.click('Back'); await p.click('Close'); await p.wait(20)
  await p.click('All spaces'); await p.wait(20)
  await p.click('New space')
  await p.click('Use a template instead')
  p.type('Template', '{"schema":"other"}')
  await p.click('Review')
  assert.match(p.sheet().textContent, /not a Ruby Spaces template/)
  p.type('Template', text)
  await p.click('Review')
  assert.deepEqual(p.svc.ops('preview')[0].change, { kind: 'create', definition: DEFS.game })
})

test('list: pinned first, spaces not due today folded away, and a slow old answer never replaces the open space', async () => {
  const day = new Date().getDay(), today = day === 0 || day === 6 ? 'weekends' : 'weekdays', other = today === 'weekends' ? 'weekdays' : 'weekends'
  const svc = service({ a: [DEFS.game], b: [DEFS.custom, [], { pinned: true, visibility: today }], c: [DEFS.quiz, [], { visibility: other }], d: [DEFS.research, [], { visibility: 'hidden' }] })
  const p = await boot(svc)
  assert.deepEqual([...p.doc.querySelectorAll('main > .sp-list b')].map((b) => b.textContent), ['Pack list', 'Scorekeeper'])
  assert.match(p.doc.querySelector('details').textContent, /Not shown today \(2\).*Capitals.*Research watch/)
  let release
  svc.hooks.show = (r, run) => r.id === 'a' ? new Promise((ok) => { release = () => ok(run()) }) : undefined
  await p.space('a')
  await p.click('All spaces'); await p.wait(20)
  await p.space('b')
  release()
  await p.settle()
  assert.equal(p.doc.querySelector('h1').textContent, 'Pack list')
})

test('odd layouts: an unknown or broken widget is named as such, a newer format is not guessed at, and a reload reopens the space', async () => {
  const def = define('Odd', [F('name', 'Name', 'text')], [{ type: 'hologram', title: 'New thing' }, W('chart', 'Broken', 'nope'), W('checklist', 'Broken too', 'nope')])
  const p = await boot(service({ a: [def, [{ name: 'Row' }]] }), { state: { v: 'space', id: 'a' } })
  assert.equal([...p.doc.querySelectorAll('.sp-card')].filter((c) => /can’t be shown on this page/.test(c.textContent)).length, 3)
  assert.match(p.text(), /All entries \(1\).*Row/s)
  const q = await boot(service({ a: [{ ...def, schema: 'ruby-spaces/v2' }, []] }), { state: { v: 'space', id: 'a' } })
  assert.match(q.text(), /needs a newer page/)
})

test('names: every control, dialog and field has an accessible name', async () => {
  const p = await boot(service({ a: [DEFS.business, PEOPLE], b: [DEFS.game, [{ name: 'Ana' }]], c: [DEFS.custom, [{ name: 'Hat' }]] }))
  const check = () => {
    for (const b of p.doc.querySelectorAll('#spaces button')) assert.ok((b.getAttribute('aria-label') || b.textContent).trim(), b.className)
    for (const c of p.doc.querySelectorAll('#spaces :is(input,select,textarea)')) assert.ok(c.closest('label') || p.doc.querySelector(`label[for="${c.id}"]`), c.outerHTML)
    const seen = [...p.doc.querySelectorAll('#spaces [id]')].map((e) => e.id)
    assert.equal(new Set(seen).size, seen.length)
    const d = p.sheet()
    if (d) assert.ok(p.doc.getElementById(d.getAttribute('aria-labelledby')).textContent)
    assert.equal(p.doc.querySelectorAll('#spaces h1').length, 1)
  }
  check()
  for (const id of ['a', 'b', 'c']) {
    await p.space(id); check()
    await p.click('Add entry'); check()
    await p.click('Close'); await p.wait(20)
    await p.click('Space options'); check()
    await p.click('Close'); await p.wait(20)
    await p.click('All spaces'); await p.wait(20)
  }
})
