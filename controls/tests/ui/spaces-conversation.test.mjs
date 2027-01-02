import { reviewNews } from './news-review.mjs'
// Ruby Spaces phone page, conversational part: the "Ask Ruby" bar, a request handed over from chat in the address, and
// the tech news front page. node:test + jsdom; the shipped script runs unmodified in a fresh window for every test.
// The stand-in service below is written from the shared contract. It is NOT Ruby: passing here does not prove they agree.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { JSDOM, VirtualConsole } from 'jsdom'

const SOURCE = readFileSync(new URL('../../dashboard/spaces_mobile.js', import.meta.url), 'utf8')
const PAGE = 'https://ruby.example.test/api/plugins/ruby-controls/spaces/mobile'
const OLDER = 'https://ruby.example.test:9443/mobile'   // the separate private server this page was first made for
const TICKET = '0123456789abcdef0123456789abcdef'
const clone = (x) => JSON.parse(JSON.stringify(x))
const now = () => Math.floor(Date.now() / 1000)
const define = (title, fields, widgets) => ({ schema: 'ruby-spaces/v1', title, fields, widgets })
const F = (key, label, type) => ({ key, label, type })
const SUBS = define('Subscriptions', [F('name', 'Name', 'text'), F('cost', 'Cost', 'money')], [{ type: 'table', title: 'All subscriptions' }, { type: 'form', title: 'Add subscription' }])
const NEWS = (focus = 'top') => define('Tech News', [F(`tech_news_${focus}`, 'Coverage', 'text')], [{ type: 'table', title: 'Headlines' }])
const FOCUS = { top: 'Daily top headlines', ai_only: 'AI only', ai_startups: 'AI and startups focus', gadgets: 'Big Tech, gadgets and deals' }
const story = (n, extra) => ({ id: n.toString(16).padStart(64, '0'), title: `Headline ${n}`, summary: `Summary ${n}`, category: 'tech', source: 'Example Wire', url: `https://news.example.org/${n}`, published: now() - n * 3600, ...extra })
const STORIES = [story(1, { title: 'Chip maker opens plant', category: 'tech' }), story(2, { title: 'Model learns chess', category: 'ai', source: 'Other Daily' }), story(3, { title: 'Startup raises round', category: 'funding', summary: 'A chess app.' })]

function service(seed = {}, feed = {}) {
  const s = { spaces: new Map(), tokens: new Map(), log: [], n: 0, hooks: {}, assistant: () => bad('invalid_intent'),
    feed: { focus: 'top', daily: false, brief: false, zone: 'UTC', version: 1, updated: now() - 600, pending: false, error: '', stories: clone(STORIES), saved: [], interests: [], highlights: [], thumbnails: {}, zone_set: true, ...feed } }
  const bad = (code) => { throw Object.assign(new Error(code), { code }) }
  s.bad = bad
  s.put = (id, definition, rows = [], extra = {}) => s.spaces.set(id, { id, title: definition.title, rev: 1, archived: false, pinned: false, visibility: 'always', definition: clone(definition), rows: rows.map((values, i) => ({ id: `row_${i + 1}`, values: clone(values) })), updated: 1800000000, projection: null, ...extra })
  for (const [id, args] of Object.entries(seed)) s.put(id, ...args)
  const get = (id) => s.spaces.get(id) || bad('not_found')
  const at = (c) => { const x = get(c.id); if (x.rev !== c.rev) bad('stale'); return x }
  s.preview = (change) => {
    if (change.kind !== 'create') at(change)
    const token = `tok_${++s.n}`, expires = now() + 120
    s.tokens.set(token, clone(change))
    return { ok: true, token, summary: `Ruby will ${change.kind} this.`, change: clone(change), expires }
  }
  s.review = (change) => ({ type: 'review', review: s.preview(change) })
  const OPS = {
    list: (r) => ({ spaces: [...s.spaces.values()].filter((x) => x.archived === (r.archived === true)).map(({ id, title, rev, archived, pinned, visibility }) => ({ id, title, rev, archived, pinned, visibility })) }),
    show: (r) => { const x = get(r.id); return { space: { ...clone(x), total: x.rows.length, offset: 0 } } },
    preview: (r) => s.preview(r.change),
    cancel: (r) => { s.tokens.delete(r.token); return {} },
    confirm: (r) => {
      const c = s.tokens.get(r.token) || bad('unknown_token')
      s.tokens.delete(r.token)
      if (c.kind === 'create') { const id = `new${++s.n}`; s.put(id, c.definition); return { id, rev: 1 } }
      const x = at(c)
      if (c.kind === 'add') x.rows.push({ id: `row_${x.rows.length + 1}`, values: c.values })
      if (c.kind === 'update') Object.assign(x.rows.find((q) => q.id === c.row).values, c.values)
      if (c.kind === 'revise') { x.definition = c.definition; x.title = c.definition.title }
      return { id: x.id, rev: ++x.rev }
    },
    assistant: (r) => ({ result: s.assistant(r) }),
    news: (r) => {
      get(r.id)
      if (r.action.startsWith('settings')) return reviewNews(s, s.feed, r, bad)
      if (r.action !== 'read') {
        if (r.version !== s.feed.version) bad('stale')
        if (r.action === 'refresh') s.feed.pending = true
        if (r.action === 'save') s.feed.saved.push(s.feed.stories.find((x) => x.id === r.story) || bad('not_found'))
        if (r.action === 'unsave') s.feed.saved = s.feed.saved.filter((x) => x.id !== r.story)
        s.feed.version += 1
      }
      return { result: clone(s.feed) }
    }
  }
  s.handle = (request) => { try { return [200, { ok: true, ...OPS[request.op](request) }] } catch (e) { if (!e.code) throw e; return [409, { ok: false, code: e.code }] } }
  return s
}

const open = []
async function boot(svc, { url = PAGE } = {}) {
  const errors = []
  const dom = new JSDOM('<!doctype html><html><head></head><body><main id="spaces"></main></body></html>', { url, runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: new VirtualConsole() })
  const win = dom.window
  win.addEventListener('error', (e) => errors.push(e.message))
  win.addEventListener('unhandledrejection', (e) => errors.push(String(e.reason)))
  win.scrollTo = () => {}
  win.HTMLDialogElement.prototype.showModal ||= function () { this.setAttribute('open', '') }
  win.HTMLDialogElement.prototype.close ||= function () { this.removeAttribute('open') }
  let skew = 0
  const real = win.performance.now.bind(win.performance)
  win.performance.now = () => real() + skew
  // Long timers (request timeout, message, news polling) are held so a test can run the polling one by hand.
  const timers = new Map(), later = win.setTimeout.bind(win), clear = win.clearTimeout.bind(win)
  let ids = 1e6
  win.setTimeout = (fn, ms) => { if (!(ms >= 3000)) return later(fn, ms); timers.set(++ids, { fn, ms }); return ids }
  win.clearTimeout = (id) => { if (!timers.delete(id)) clear(id) }
  const calls = []
  win.fetch = async (path, init) => {
    const request = JSON.parse(init.body)
    calls.push({ path: String(path), href: win.location.href, request })
    const hook = svc.hooks[request.op]
    const [status, body] = (hook ? await hook(request, () => svc.handle(request)) : undefined) || svc.handle(request)
    return { type: 'basic', status, ok: status === 200, text: async () => JSON.stringify(body) }
  }
  win.eval(SOURCE)
  const p = {
    win, svc, calls, errors, timers, doc: win.document,
    page: () => win.document.querySelector('.sp-page'), sheet: () => win.document.querySelector('dialog[open]'),
    text: () => p.page().textContent, said: () => p.sheet() ? p.sheet().textContent : '',
    toast: () => win.document.querySelector('.sp-toast').textContent,
    settle: async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0)) },
    wait: async () => { await new Promise((r) => setTimeout(r, 20)); await p.settle() },
    ops: (op, action) => calls.map((c) => c.request).filter((r) => r.op === op && (!action || r.action === action)),
    find: (label, scope) => [...(scope || p.sheet() || p.page()).querySelectorAll('button')].find((b) => !b.closest('[hidden]') && ((b.getAttribute('aria-label') || '') === label || b.textContent.trim() === label)),
    key: (k) => [...win.document.querySelectorAll('[data-k]')].find((e) => e.dataset.k === k),
    click: async (what) => { const b = typeof what === 'string' ? p.find(what) : what; assert.ok(b, `"${what}" is on screen; ${(p.sheet() || p.page()).textContent.slice(0, 300)}`); b.click(); await p.settle() },
    confirm: async (label) => { skew += 1000; await p.click(label); await p.wait() },
    pass: (ms) => { skew += ms },
    type: (el, value) => { el.value = value; el.dispatchEvent(new win.Event('input', { bubbles: true })) },
    ask: async (text) => { p.type(p.key('ask'), text); await p.click('Ask') },
    field: (label) => { const l = [...p.sheet().querySelectorAll('label')].find((x) => x.textContent.trim() === label); assert.ok(l, `field "${label}"`); return win.document.getElementById(l.htmlFor) || l.querySelector('input') },
    escape: async () => { win.document.querySelector('dialog').dispatchEvent(new win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await p.wait() },
    space: async (id) => { await p.click(p.key(`space:${id}`)) },
    returned: async () => { win.document.dispatchEvent(new win.Event('visibilitychange')); await p.settle() },
    poll: async () => { const [id, t] = [...timers].find(([, x]) => x.ms !== 5000 && x.ms !== 20000) || []; if (!t) return false; timers.delete(id); t.fn(); await p.settle(); return true },
    headlines: () => [...win.document.querySelectorAll('.sp-story h2 bdi')].map((a) => a.textContent),
    held: () => win.document.documentElement.outerHTML + [...win.document.querySelectorAll('input,textarea,select')].map((e) => e.value).join('\n')
  }
  open.push(p)
  await p.settle()
  return p
}
test.afterEach(() => { for (const p of open.splice(0)) { assert.deepEqual(p.errors, []); p.win.close() } })

const chooser = (svc) => (r) => {
  const i = r.intent || { action: 'news' }
  if (i.action === 'news' && i.focus) return svc.review({ kind: 'create', definition: NEWS(i.focus) })
  return { type: 'choose', question: 'What should it cover?', choices: Object.entries(FOCUS).map(([focus, label]) => ({ label, intent: { action: 'news', focus } })) }
}
const DENIED = [403, { ok: false, code: 'not_enrolled' }]
const lose = () => { throw new TypeError('network') }

// ---- From chat ----
test('chat link: leaves the address before any request, is sent once after access is proven, and saves nothing by itself', async () => {
  for (const url of [`${OLDER}?profile=ruby`, OLDER]) {
    const p = await boot(service(), { url: `${url}#request=${TICKET}` })
    assert.deepEqual(p.calls.map((c) => [c.href, c.path]), Array(2).fill([url, url.replace(/^.*\/mobile/, '/request')]))
  }
  const svc = service()
  svc.assistant = chooser(svc)
  const p = await boot(svc, { url: `${PAGE}#request=${TICKET}` })
  assert.deepEqual(p.calls.map((c) => c.href), Array(p.calls.length).fill(PAGE))
  assert.deepEqual(p.calls.map((c) => c.request), [{ op: 'list' }, { op: 'assistant', ticket: TICKET }])
  assert.equal(p.win.location.hash, '')
  assert.match(p.said(), /What should it cover\?/)
  for (const label of Object.values(FOCUS)) assert.ok(p.find(label), label)
  await p.click(FOCUS.ai_startups)
  assert.deepEqual(p.ops('assistant')[1], { op: 'assistant', intent: { action: 'news', focus: 'ai_startups' } })
  assert.match(p.said(), /Create this space\?.*Tech News.*AI and startups/s)
  assert.match(p.said(), /7:00 AM.*off until you turn them on/s, 'explains daily updates and the brief')
  assert.equal(p.ops('confirm').length, 0)
  await p.confirm('Create space')
  assert.equal(p.ops('confirm').length, 1)
  assert.equal(p.doc.querySelector('h1').textContent, 'Tech News')
  assert.equal(p.ops('news', 'read').length, 1)
  assert.equal(p.ops('news').length, 1, 'opening the page turns nothing on')
})

test('chat link that names a profile on a dashboard: taken out of the address, never sent or kept', async () => {
  const other = TICKET.replace('0', 'f')
  for (const name of ['ruby', 'assistant', '']) {
    const url = `${PAGE}?profile=${name}`
    const p = await boot(service(), { url: `${url}#request=${TICKET}` })
    const gone = () => {
      assert.equal(p.calls.length, 0)
      assert.equal(p.win.location.href, url)
      assert.doesNotMatch(p.held() + JSON.stringify(p.win.history.state), /123456789abcdef/)
      assert.match(p.text(), /names a Hermes profile/)
    }
    gone()
    p.win.location.hash = `#request=${other}`
    await p.wait()
    gone()
    await p.returned()
    gone()
  }
})

test('chat link: a malformed one is removed and explained, never sent', async () => {
  for (const hash of ['#request=', '#request=xyz', `#request=${TICKET}0`, `#request=${TICKET.toUpperCase()}`, `#request=${TICKET}&x=1`]) {
    const p = await boot(service(), { url: PAGE + hash })
    assert.equal(p.win.location.href, PAGE)
    assert.equal(p.ops('assistant').length, 0, hash)
    assert.match(p.toast(), /link is not complete/)
  }
})

test('chat link: not used up while access is refused, and kept across the reload that signs in again', async () => {
  const svc = service()
  svc.assistant = chooser(svc)
  svc.hooks.list = () => DENIED
  const p = await boot(svc, { url: `${PAGE}#request=${TICKET}` })
  assert.match(p.text(), /can’t open Spaces/)
  assert.equal(p.ops('assistant').length, 0)
  svc.hooks.list = undefined
  svc.hooks.assistant = () => DENIED
  await p.click('Try again')
  assert.match(p.text(), /can’t open Spaces/)
  svc.hooks.assistant = undefined
  await p.wait()
  await p.click('Try again')
  assert.match(p.said(), /What should it cover/)
  assert.deepEqual(p.ops('assistant').map((r) => r.ticket), [TICKET, TICKET])
  const out = service()
  out.hooks.list = () => [401, {}]
  const q = await boot(out, { url: `${PAGE}#request=${TICKET}` })
  assert.equal(q.win.location.hash, '')
  await q.click('Reload page')   // jsdom does not navigate; the address it would reload is what matters
  assert.equal(q.win.location.hash, `#request=${TICKET}`)
})

test('chat link: run out or used says so; a lost answer can be tried again', async () => {
  for (const code of ['unknown_ticket', 'expired', 'invalid_request']) {
    const svc = service()
    svc.assistant = () => svc.bad(code)
    const p = await boot(svc, { url: `${PAGE}#request=${TICKET}` })
    assert.match(p.said(), /has run out or was already used.*Nothing was saved/s, code)
    assert.equal(p.find('Try again'), undefined, code)
  }
  const svc = service()
  svc.assistant = chooser(svc)
  svc.hooks.assistant = lose
  const p = await boot(svc, { url: `${PAGE}#request=${TICKET}` })
  assert.match(p.said(), /No connection.*Nothing was saved/s)
  svc.hooks.assistant = undefined
  await p.click('Try again')
  assert.match(p.said(), /What should it cover/)
})

test('chat link tapped while a form is open: the typed words stay, and the request opens once the form is closed', async () => {
  const svc = service({ a: [SUBS, []] })
  svc.assistant = chooser(svc)
  const p = await boot(svc)
  await p.space('a')
  await p.click('Add entry')
  p.type(p.field('Name'), 'Draft')
  p.win.location.hash = `#request=${TICKET}`
  await p.wait()
  assert.equal(p.win.location.hash, '')
  assert.equal(p.field('Name').value, 'Draft')
  assert.equal(p.ops('assistant').length, 0)
  await p.escape()
  await p.click('Discard')
  await p.wait()
  assert.deepEqual(p.ops('assistant'), [{ op: 'assistant', ticket: TICKET }])
  assert.match(p.said(), /What should it cover/)
  await p.escape()
  assert.equal(p.doc.querySelector('h1').textContent, 'Subscriptions')
  // The same with nothing open.
  p.win.location.hash = `#request=${TICKET.replace('0', 'f')}`
  await p.wait()
  assert.equal(p.ops('assistant').length, 2)
  assert.match(p.said(), /What should it cover/)
})

// ---- Ask Ruby ----
test('ask bar: words go as they are, once; an empty one asks for words; refused words stay', async () => {
  const p = await boot(service({ a: [SUBS, []] }))
  await p.click('Ask')
  assert.match(p.text(), /Say what you want/)
  assert.equal(p.doc.activeElement, p.key('ask'))
  assert.equal(p.ops('assistant').length, 0)
  p.type(p.key('ask'), '  Frobnicate <b>it</b>  ')
  const go = p.find('Ask')
  go.click(); go.click()
  await p.settle()
  assert.deepEqual(p.ops('assistant'), [{ op: 'assistant', intent: { action: 'ask', text: 'Frobnicate <b>it</b>' } }])
  assert.match(p.said(), /could not tell what to do.*Nothing was saved/s)
  await p.escape()
  assert.equal(p.key('ask').value, '  Frobnicate <b>it</b>  ')
  assert.equal(p.doc.activeElement, p.key('ask'))
})

test('ask bar: a list or a space it names is simply opened', async () => {
  const svc = service({ a: [SUBS, [{ name: 'Netflix', cost: 1599 }]] })
  const p = await boot(svc)
  svc.assistant = () => ({ type: 'open', id: 'a' })
  await p.ask('show my subscriptions')
  assert.equal(p.sheet(), null)
  assert.equal(p.doc.querySelector('h1').textContent, 'Subscriptions')
  await p.click('All spaces'); await p.wait()
  assert.equal(p.key('ask').value, '', 'done words are gone')
  svc.assistant = () => ({ type: 'list', spaces: [] })
  await p.ask('show my spaces')
  assert.equal(p.sheet(), null)
  assert.ok(p.key('space:a'), 'the list is read from Ruby, not from the reply')
})

test('a change to a space: opens it, shows was and now, saves only after the tap', async () => {
  const svc = service({ a: [SUBS, [{ name: 'Netflix', cost: 1599 }]], b: [NEWS()] })
  svc.assistant = () => svc.review({ kind: 'update', id: 'a', rev: 1, row: 'row_1', values: { cost: 2999 } })
  const p = await boot(svc)
  await p.ask('change Netflix to $29.99 in Subscriptions')
  assert.equal(p.doc.querySelector('h1').textContent, 'Subscriptions')
  assert.match(p.said(), /Change this entry\?.*Netflix.*15.99.*29.99/s)
  await p.click('Save changes')
  assert.equal(p.ops('confirm').length, 0, 'a tap within 400 ms is ignored')
  await p.confirm('Save changes')
  assert.equal(p.sheet(), null)
  assert.match(p.text(), /29.99/)
  assert.match(p.toast(), /Changes saved/)
  // Leaving instead cancels.
  svc.assistant = () => svc.review({ kind: 'add', id: 'a', rev: 2, values: { name: 'Hulu', cost: 999 } })
  await p.click('All spaces'); await p.wait()
  await p.ask('Add Hulu at $9.99 to Subscriptions')
  assert.match(p.said(), /Add this entry\?.*Hulu.*9.99/s)
  await p.escape()
  assert.equal(p.ops('cancel').length, 1)
  assert.equal(svc.spaces.get('a').rows.length, 1)
})

test('a review for a space that could not be opened yet waits for it, and goes when another page is opened', async () => {
  for (const leave of [false, true]) {
    const svc = service({ a: [SUBS, []] })
    svc.assistant = () => svc.review({ kind: 'add', id: 'a', rev: 1, values: { name: 'Hulu' } })
    const p = await boot(svc)
    svc.hooks.show = lose
    await p.ask('Add Hulu to Subscriptions')
    assert.match(p.text(), /No connection/)
    svc.hooks.show = undefined
    await p.click(leave ? 'All spaces' : 'Try again')
    if (leave) { assert.equal(p.sheet(), null); assert.equal(p.ops('cancel').length, 1) } else assert.match(p.said(), /Add this entry\?.*Hulu/s)
    assert.equal(p.ops('confirm').length, 0)
  }
})

test('a review that ran out or went stale is made again from the same change; a layout is never put over a newer one', async () => {
  const chart = { ...SUBS, widgets: [...SUBS.widgets, { type: 'chart', title: 'Cost', field: 'cost' }] }
  for (const [change, ok] of [[{ kind: 'add', values: { name: 'Hulu' } }, true], [{ kind: 'revise', definition: chart }, false]]) {
    const svc = service({ a: [SUBS, []] })
    svc.assistant = () => svc.review({ ...change, id: 'a', rev: 1 })
    const p = await boot(svc)
    await p.ask('do it')
    svc.spaces.get('a').rev = 5
    await p.confirm(change.kind === 'add' ? 'Add entry' : 'Save changes')
    assert.match(p.said(), /changed on another device.*Nothing was saved/s)
    await p.click('Use the latest version')
    if (ok) {
      assert.deepEqual(p.ops('preview')[0].change, { ...change, id: 'a', rev: 5 })
      await p.confirm('Add entry')
      assert.equal(svc.spaces.get('a').rows.length, 1)
    } else {
      assert.equal(p.ops('preview').length, 0)
      assert.match(p.said(), /Ask for it again/)
    }
  }
})

test('answers that do not fit are refused, and a review inside them is cancelled', async () => {
  const svc = service({ a: [SUBS, [{ name: 'Netflix' }]] })
  const review = (c, extra) => () => { const r = svc.review({ id: 'a', rev: 1, ...c }); Object.assign(r.review, extra); return r }
  const cases = [
    [() => ({ type: 'done' }), 0], [() => null, 0], [() => ({ type: 'open', id: 7 }), 0], [() => ({ type: 'choose', question: 'Q', choices: [] }), 0],
    [() => ({ type: 'choose', question: 'Q', choices: [{ label: 'x', intent: 'run' }] }), 0],
    [review({ kind: 'grant' }), 1], [review({ kind: 'update', row: 'row_1' }), 1], [review({ kind: 'add', values: {} }, { ok: false }), 1], [review({ kind: 'revise' }), 1]
  ]
  for (const [answer, cancelled] of cases) {
    svc.assistant = answer
    const p = await boot(svc)
    await p.ask('hm')
    assert.match(p.said(), /unexpected.*Nothing was saved/s, String(answer))
    assert.equal(p.ops('cancel').length, cancelled, String(answer))
    assert.equal(p.ops('confirm').length, 0)
  }
  // A picked choice may not come back as a different kind of change.
  svc.assistant = (r) => r.intent.action === 'ask' ? { type: 'choose', question: 'Which?', choices: [{ label: 'Add it', intent: { action: 'add', target: 'Subscriptions', values: {} } }] } : svc.review({ kind: 'remove', id: 'a', rev: 1, row: 'row_1' })
  const p = await boot(svc)
  await p.ask('add')
  await p.click('Add it')
  assert.match(p.said(), /unexpected/)
  assert.equal(p.ops('cancel').length, 1)
})

test('closed while Ruby is still working it out: the late review is cancelled, not shown', async () => {
  const svc = service()
  svc.assistant = () => svc.review({ kind: 'create', definition: SUBS })
  let release
  svc.hooks.assistant = (r, run) => new Promise((ok) => { release = () => ok(run()) })
  const p = await boot(svc)
  await p.ask('track subscriptions')
  await p.escape()
  release(); await p.settle()
  assert.equal(p.sheet(), null)
  assert.equal(p.ops('cancel').length, 1)
  assert.equal(svc.tokens.size, 0)
})

test('access lost while asking, or with a review waiting: words, choices and review all go', async () => {
  for (const at of ['assistant', 'choice', 'show', 'confirm']) {
    const svc = service({ a: [SUBS, [{ name: 'Netflix' }]] })
    svc.assistant = at === 'choice' ? chooser(svc) : () => svc.review({ kind: 'update', id: 'a', rev: 1, row: 'row_1', values: { name: 'Netflix HD' } })
    const p = await boot(svc)
    if (at !== 'choice') svc.hooks[at] = () => DENIED
    await p.ask('secretwords about Netflix')
    if (at === 'choice') { svc.hooks.assistant = () => DENIED; await p.click(FOCUS.top) }
    if (at === 'confirm') await p.confirm('Save changes')
    assert.match(p.text(), /can’t open Spaces/, at)
    assert.equal(p.sheet(), null, at)
    assert.doesNotMatch(p.held(), /secretwords|Netflix|Subscriptions/, at)
    svc.hooks = {}
    await p.wait()
    await p.click('Try again')
    assert.equal(p.sheet(), null, `${at}: nothing comes back by itself`)
    assert.doesNotMatch(p.held(), /secretwords/, at)
  }
})

test('a lost answer to the final tap: never sent again, and the space is read before it is shown', async () => {
  const svc = service({ a: [SUBS, []] })
  svc.assistant = () => svc.review({ kind: 'add', id: 'a', rev: 1, values: { name: 'Hulu' } })
  svc.hooks.confirm = (r, run) => { run(); return lose() }
  const p = await boot(svc)
  await p.ask('Add Hulu')
  await p.confirm('Add entry')
  assert.match(p.said(), /may or may not have been saved/)
  assert.equal(p.find('Add entry'), undefined)
  await p.click('Check now'); await p.wait()
  assert.match(p.text(), /Hulu/)
  assert.equal(p.ops('confirm').length, 1)
  await p.click('All spaces'); await p.wait()
  assert.equal(p.key('ask').value, '', 'not left ready to be sent a second time')
})

test('words typed in the bar survive a slow list, a request from chat that is saved, and a review that is left', async () => {
  const svc = service()
  svc.assistant = (r) => svc.review({ kind: 'create', definition: SUBS })
  let release
  svc.hooks.list = (r, run) => new Promise((ok) => { release = () => ok(run()) })
  const p = await boot(svc)
  const el = p.key('ask')
  el.focus()
  p.type(el, 'half a sentence')
  release(); await p.settle()
  assert.equal(p.key('ask'), el)
  assert.equal(p.doc.activeElement, el)
  svc.hooks.list = undefined
  p.win.location.hash = `#request=${TICKET}`
  await p.wait()
  await p.confirm('Create space')
  await p.click('All spaces'); await p.wait()
  assert.equal(p.key('ask').value, 'half a sentence')
  await p.click('Ask')
  await p.escape()
  assert.equal(p.key('ask').value, 'half a sentence')
  await p.click('Ask')
  await p.confirm('Create space')
  await p.click('All spaces'); await p.wait()
  assert.equal(p.key('ask').value, '')
})

// ---- The front page ----
async function front(feed, seed) {
  const svc = service({ n: [NEWS(), [], ...(seed ? [seed] : [])] }, feed)
  const p = await boot(svc)
  await p.space('n')
  return p
}

test('front page only for the exact news layout; anything else stays an ordinary space and asks for no news', async () => {
  const d = NEWS()
  const near = [{ ...d, title: 'Tech news' }, { ...d, fields: [...d.fields, F('x', 'X', 'text')] }, { ...d, fields: [F('tech_news_other', 'Coverage', 'text')] }, { ...d, fields: [F('tech_news_constructor', 'Coverage', 'text')] },
    { ...d, fields: [F('tech_news_top', 'Coverage', 'note')] }, { ...d, fields: [F('tech_news_top', 'Topic', 'text')] }, { ...d, widgets: [{ type: 'table', title: 'Stories' }] }, { ...d, widgets: [...d.widgets, { type: 'form', title: 'Add' }] }]
  for (const def of near) {
    const p = await boot(service({ n: [def] }))
    await p.space('n')
    assert.equal(p.ops('news').length, 0, JSON.stringify(def))
    assert.ok(p.find('Add entry'))
  }
  const p = await front()
  assert.equal(p.find('Add entry'), undefined)
  assert.deepEqual(p.ops('news'), [{ op: 'news', id: 'n', action: 'read' }])
  const archived = await boot(service({ n: [d, [], { archived: true }] }))
  await archived.click('Archived')
  await archived.space('n')
  assert.equal(archived.ops('news').length, 0)
  assert.match(archived.text(), /Restore/)
})

test('front page: dated, a lead and compact stories with source, time and an outside link that carries nothing', async () => {
  const p = await front({ updated: Date.UTC(2027, 0, 15, 7, 2) / 1000 })
  assert.match(p.text(), /Updated (Jan 1[45]|1[45] Jan).*\(local\)/)
  assert.deepEqual(p.headlines(), STORIES.map((s) => s.title))
  assert.equal(p.doc.querySelectorAll('.sp-story.is-lead').length, 1)
  const lead = p.doc.querySelector('.sp-story.is-lead')
  assert.match(lead.textContent, /Tech.*Example Wire.*1 hr ago.*Chip maker opens plant.*Summary 1/s)
  assert.ok(lead.querySelector('time[datetime]'))
  for (const a of p.doc.querySelectorAll('#spaces a')) {
    assert.match(a.getAttribute('href'), /^https:\/\/news\.example\.org\/\d$/)
    assert.equal(a.target, '_blank')
    assert.equal(a.rel, 'noopener noreferrer')
    assert.equal(a.getAttribute('referrerpolicy'), 'no-referrer')
    assert.match(a.textContent, /opens in a new tab/)
  }
})

test('front page: hostile stories stay text, and one with an unsafe address or shape is left out and counted', async () => {
  const evil = '<img src=x onerror="window.pwned=1">'
  const bad = ['javascript:alert(1)', 'http://news.example.org/1', 'https://user:pw@news.example.org/1', 'https://news.example.org:8443/1', '//news.example.org/1', 'https://ruby.example.test/api/x', 'https://127.0.0.1/x', 'https://localhost/x', 'data:text/html,x', 7]
  const stories = [story(1, { title: evil, summary: evil, source: evil }), ...bad.map((url, i) => story(i + 10, { url })), story(40, { id: 'short' }), story(41, { category: '__proto__' }), story(42, { published: 'x' }), null]
  const p = await front({ stories, error: evil })
  assert.deepEqual(p.headlines(), [evil])
  assert.match(p.text(), /14 stories were left out/)
  assert.equal(p.doc.querySelectorAll('#spaces :is(img,script,iframe)').length, 0)
  assert.equal(p.win.pwned, undefined)
  assert.doesNotMatch(SOURCE, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|DOMParser|localStorage|sessionStorage|document\.cookie|window\.open/)
})

test('search and topics: narrow what is there without asking Ruby, keep the typed words through a refresh', async () => {
  const p = await front()
  const box = () => p.doc.querySelector('input[type=search]')
  await p.click('Search headlines')
  assert.equal(p.doc.activeElement, box())
  assert.deepEqual([...p.doc.querySelectorAll('.sp-filter button')].map((b) => b.textContent), ['All', 'AI', 'Tech', 'Funding', 'Saved'])
  await p.click('AI')
  assert.deepEqual(p.headlines(), ['Model learns chess'])
  assert.equal(p.find('AI').getAttribute('aria-pressed'), 'true')
  await p.click('All')
  const el = box()
  el.focus()
  p.type(el, 'CHESS')
  assert.deepEqual(p.headlines(), ['Model learns chess', 'Startup raises round'], 'title, summary and source are searched')
  assert.match(p.text(), /2 matches/)
  assert.equal(p.doc.querySelectorAll('.is-lead').length, 0)
  p.type(el, 'other daily chess')
  assert.deepEqual(p.headlines(), ['Model learns chess'])
  p.svc.feed.stories.push(story(9, { title: 'Chess at other daily' })); p.svc.feed.version++
  await p.returned()
  assert.equal(box(), el, 'the same field, so the caret and a half-typed word survive')
  assert.equal(p.doc.activeElement, el)
  assert.equal(p.headlines().length, 2)
  p.type(el, 'zzz')
  assert.match(p.text(), /No headlines match/)
  await p.click('Clear search')
  assert.equal(p.headlines().length, 4)
  assert.equal(p.ops('news').length, 2)
})

test('saving: one versioned request per tap, shown only once Ruby has it, and kept when the story leaves the page', async () => {
  const p = await front()
  const id = STORIES[1].id, key = `save:${id}`
  p.key(key).focus()
  const b = p.key(key)
  b.click(); b.click()
  await p.settle()
  assert.deepEqual(p.ops('news').slice(1), [{ op: 'news', id: 'n', action: 'save', story: id, version: 1 }])
  assert.equal(p.key(key).getAttribute('aria-pressed'), 'true')
  assert.equal(p.doc.activeElement, p.key(key))
  p.svc.feed.stories = [STORIES[0]]; p.svc.feed.version++
  await p.returned()
  await p.click('Saved')
  assert.deepEqual(p.headlines(), ['Model learns chess'])
  await p.click(p.key(key))
  assert.deepEqual(p.ops('news').at(-1), { op: 'news', id: 'n', action: 'unsave', story: id, version: 3 })
  assert.match(p.text(), /Nothing saved yet/)
})

test('saving after a change elsewhere: refused, the latest is read, and the tap is not repeated', async () => {
  const p = await front()
  p.svc.feed.version = 9
  await p.click(p.key(`save:${STORIES[0].id}`))
  assert.match(p.text(), /changed before this was saved/)
  assert.equal(p.ops('news', 'save').length, 1)
  assert.equal(p.ops('news', 'read').length, 2)
  await p.click(p.key(`save:${STORIES[0].id}`))
  assert.equal(p.ops('news', 'save')[1].version, 9)
  assert.doesNotMatch(p.text(), /changed before/)
})

test('a lost answer: said plainly, nothing is sent again, and nothing more can be changed until Ruby has been read', async () => {
  for (const committed of [true, false]) {
    const p = await front()
    const key = `save:${STORIES[0].id}`
    let offline = true
    p.svc.hooks.news = (r, run) => { if (r.action === 'save') { if (committed) run(); return lose() } if (offline) return lose() }
    await p.click(p.key(key))
    assert.match(p.text(), /may or may not have been saved/)
    for (const b of [p.key(key), p.key('news:refresh'), p.key('news:settings')]) { assert.equal(b.getAttribute('aria-disabled'), 'true'); await p.click(b) }
    assert.equal(p.sheet(), null)
    assert.equal(p.ops('news').filter((r) => r.action !== 'read').length, 1)
    offline = false
    await p.click('Check now')
    assert.doesNotMatch(p.text(), /may or may not/)
    assert.equal(p.key(key).getAttribute('aria-pressed'), String(committed))
    assert.equal(p.key(key).getAttribute('aria-disabled'), null)
    assert.equal(p.ops('news', 'save').length, 1)
  }
})

test('an older answer never undoes a newer one, whichever arrives last', async () => {
  const p = await front()
  const key = `save:${STORIES[0].id}`
  let late
  p.svc.hooks.news = (r, run) => { if (r.action === 'read') { const a = run(); return new Promise((ok) => { late = () => ok(a) }) } }
  await p.returned()
  await p.click(p.key(key))
  assert.equal(p.key(key).getAttribute('aria-pressed'), 'true')
  late(); await p.settle()
  assert.equal(p.key(key).getAttribute('aria-pressed'), 'true')
  // A store that started over has lower versions: a read asked for afterwards is believed.
  p.svc.hooks.news = undefined
  Object.assign(p.svc.feed, { version: 1, saved: [] })
  await p.returned()
  assert.equal(p.key(key).getAttribute('aria-pressed'), 'false')
})

test('refresh: queued once, followed until it is done, and it gives up quietly instead of asking for ever', async () => {
  const p = await front({ daily: true })
  await p.click('Refresh')
  assert.deepEqual(p.ops('news').at(-1), { op: 'news', id: 'n', action: 'refresh', version: 1 })
  assert.match(p.text(), /Refresh queued.*up to an hour.*worker.*publisher images/i)
  await p.click(p.key('news:refresh'))
  assert.equal(p.ops('news', 'refresh').length, 1)
  Object.assign(p.svc.feed, { pending: false, version: 3, stories: [story(7, { title: 'Fresh news' })] })
  assert.equal(await p.poll(), true)
  assert.deepEqual(p.headlines(), ['Fresh news'])
  assert.equal(await p.poll(), false, 'nothing more is asked')
  await p.click('Refresh')
  let n = 0
  while (await p.poll()) assert.ok(++n < 50)
  assert.match(p.text(), /Still waiting/)
  await p.click('Check now')
  assert.equal(await p.poll(), true)
  // Leaving the page stops it.
  await p.click('All spaces'); await p.wait()
  const reads = p.ops('news').length
  await p.poll()
  assert.equal(p.ops('news').length, reads)
})

test('honest states: first visit, a failed update and an unreachable feed each say what is on screen', async () => {
  const empty = await front({ stories: [], updated: 0 })
  assert.match(empty.text(), /No headlines yet/)
  await empty.click('Refresh')
  assert.match(empty.text(), /No headlines yet.*worker|worker.*No headlines yet/is)
  assert.doesNotMatch(empty.text(), /on their way/i)
  const failed = await front({ error: 'fetch_failed' })
  assert.match(failed.text(), /last update did not finish.*may be out of date.*fetch_failed/s)
  assert.equal(failed.headlines().length, 3)
  const svc = service({ n: [NEWS()] })
  svc.hooks.news = lose
  const p = await boot(svc)
  await p.space('n')
  assert.match(p.text(), /No connection/)
  svc.hooks.news = undefined
  await p.click('Try again')
  assert.equal(p.headlines().length, 3)
  svc.hooks.news = lose
  await p.returned()
  assert.match(p.text(), /Could not check for headlines.*out of date/s)
  assert.equal(p.headlines().length, 3)
})

test('coverage and updates: reviewed in full, then one request with every setting', async () => {
  const p = await front()
  await p.click('Coverage and updates')
  await p.click('Review')
  assert.match(p.said(), /Nothing has changed yet/)
  p.field('AI and startups').checked = true
  p.field('Get new headlines every day at 7:00 AM').checked = true
  const zone = p.field('Time zone')
  assert.ok([...zone.options].some((o) => o.value === 'America/New_York'))
  zone.value = 'America/New_York'
  await p.click('Review')
  assert.match(p.said(), /Save these settings\?.*Daily top headlines.*AI and startups.*Off.*On.*UTC.*America\/New York/s)
  assert.equal(p.ops('news', 'settings_confirm').length, 0)
  await p.click('Save settings')
  assert.equal(p.ops('news', 'settings_confirm').length, 0, 'a tap within 400 ms is ignored')
  p.pass(1000)
  const b = p.find('Save settings')
  b.click(); b.click()
  await p.wait()
  assert.deepEqual(p.ops('news', 'settings_confirm'), [{ op: 'news', id: 'n', action: 'settings_confirm', token: 'review-1' }])
  assert.deepEqual(p.ops('news', 'settings'), [])
  assert.deepEqual(p.ops('news', 'settings_preview'), [{ op: 'news', id: 'n', action: 'settings_preview', focus: 'ai_startups', daily: true, brief: false, zone: 'America/New_York', interests: [], version: 1 }])
  assert.equal(p.sheet(), null)
  assert.match(p.toast(), /Settings saved/)
  assert.match(p.text(), /AI and startups/)
  // The brief is its own choice and can be on without daily updates.
  await p.click('Coverage and updates')
  p.field('Get new headlines every day at 7:00 AM').checked = false
  p.field('Keep a short morning brief here').checked = true
  await p.click('Review')
  await p.confirm('Save settings')
  const { daily, brief } = p.ops('news', 'settings_preview')[1]
  assert.deepEqual([daily, brief], [false, true])
})

test('coverage and updates: changed elsewhere, answer lost, access lost, and leaving', async () => {
  const edit = async (p) => { await p.click('Coverage and updates'); p.field('Keep a short morning brief here').checked = true; await p.click('Review') }
  let p = await front()
  await edit(p)
  Object.assign(p.svc.feed, { version: 6, daily: true })
  await p.confirm('Save settings')
  assert.match(p.said(), /changed while you were reviewing.*Nothing was saved/s)
  await p.click('Use the latest version')
  assert.match(p.said(), /Daily updates.*On.*Off/s, 'what the older form would switch off is shown')
  await p.confirm('Save settings')
  assert.equal(p.ops('news', 'settings_preview')[1].version, 6)

  p = await front()
  await edit(p)
  p.svc.hooks.news = (r, run) => { if (r.action === 'settings_confirm') { run(); return lose() } }
  await p.confirm('Save settings')
  assert.match(p.said(), /may or may not have been saved/)
  assert.equal(p.find('Save settings'), undefined)
  await p.click('Check now'); await p.wait()
  assert.equal(p.sheet(), null)
  assert.equal(p.ops('news', 'settings_confirm').length, 1)
  await p.click('Coverage and updates')
  assert.equal(p.field('Keep a short morning brief here').checked, true, 'read back from Ruby')

  for (const own of [true, false]) {
    p = await front()
    await edit(p)
    p.svc.hooks.news = (r) => r.action === 'settings_confirm' ? own ? DENIED : new Promise(() => {}) : undefined
    await p.confirm('Save settings')
    if (!own) { p.svc.hooks.show = () => DENIED; await p.returned() }
    assert.match(p.text(), /can’t open Spaces/)
    assert.match(p.text(), own ? /Nothing in it was saved/ : /may or may not have been saved/)
    assert.equal(p.sheet(), null)
    assert.doesNotMatch(p.held(), /Headline|Chip maker|Tech News/)
  }

  p = await front()
  await edit(p)
  await p.escape()
  await p.escape()
  assert.match(p.said(), /Discard/)
  assert.equal(p.ops('news', 'settings_confirm').length, 0)
})

test('time zone: one this phone does not know is said, not guessed', async () => {
  const p = await front({ zone: 'Mars/Olympus' })
  assert.match(p.text(), /does not know the time zone Mars\/Olympus/)
  await p.click('Coverage and updates')
  assert.equal(p.field('Time zone').value, 'Mars/Olympus')
  assert.match(p.said(), /does not know the time zone Mars\/Olympus/)
})

test('news and lost access: a late answer brings nothing back, and an unanswered tap is not called unsaved', async () => {
  const p = await front()
  let late
  p.svc.hooks.news = (r, run) => new Promise((ok) => { late = () => ok(run()) })
  await p.click(p.key(`save:${STORIES[0].id}`))
  p.svc.hooks.show = () => DENIED
  await p.returned()
  assert.match(p.text(), /can’t open Spaces.*may or may not have been saved/s)
  late(); await p.settle()
  assert.match(p.text(), /can’t open Spaces/)
  assert.doesNotMatch(p.held(), /Chip maker|Tech News/)
  // Access is back: nothing from before is shown while Ruby is asked again.
  p.svc.hooks = { news: () => new Promise(() => {}) }
  await p.click('Try again')
  assert.match(p.text(), /Tech News.*Loading headlines/s)
  assert.doesNotMatch(p.held(), /Chip maker/)
  // Refused on the news request itself.
  const q = await front()
  q.svc.hooks.news = () => [409, { ok: false, code: 'hold' }]
  await q.click('Refresh')
  assert.match(q.text(), /on hold/)
  assert.doesNotMatch(q.held(), /Chip maker/)
  assert.equal(await q.poll(), false)
})

// Every way access is lost, for each request that can still be on its way. The loss is learned from another request; the
// late answer is a full success.
const LOSSES = [[[401, {}], /signed out/], [DENIED, /can’t open Spaces/], [[403, { ok: false, code: 'wrong_profile' }], /can’t open Spaces/], [[409, { ok: false, code: 'disabled' }], /turned off/], [[409, { ok: false, code: 'held' }], /on hold/]]
const LATE = {
  'chat request': ['assistant', (p) => { p.win.location.hash = `#request=${TICKET}`; return p.wait() }],
  'news read': ['news', (p) => p.returned()],
  'news refresh': ['news', (p) => p.click('Refresh')],
  'news save': ['news', (p) => p.click(p.key(`save:${STORIES[0].id}`))],
  'news preview': ['news', async (p) => { await p.click('Coverage and updates'); p.field('Keep a short morning brief here').checked = true; await p.click('Review') }],
  'news settings': ['news', async (p) => { await p.click('Coverage and updates'); p.field('Keep a short morning brief here').checked = true; await p.click('Review'); await p.confirm('Save settings') }]
}
test('access lost with news or a chat request on its way: the late success shows nothing and nothing is sent again', async () => {
  for (const [reply, words] of LOSSES) for (const [what, [op, start]] of Object.entries(LATE)) {
    const name = `${what} ${JSON.stringify(reply)}`
    const p = await front()
    p.svc.assistant = () => p.svc.review({ kind: 'create', definition: SUBS })
    let late
    p.svc.hooks[op] = (r, run) => what === 'news settings' && r.action === 'settings_preview' ? run() : new Promise((ok) => { late = () => ok(run()) })
    await start(p)
    assert.ok(late, name)
    p.svc.hooks.show = p.svc.hooks.list = () => reply
    await p.returned()
    assert.match(p.text(), words, name)
    const sent = p.calls.length
    late(); await p.wait()
    assert.match(p.text(), words, name)
    assert.equal(p.sheet(), null, name)
    assert.doesNotMatch(p.held(), /Chip maker|Tech News|Subscriptions|0123456789abcdef/, name)
    // Only a review nobody will see may still be cancelled.
    assert.deepEqual(p.calls.slice(sent).map((c) => c.request.op), op === 'assistant' ? ['cancel'] : [], name)
    assert.equal(p.ops('confirm').length, 0, name)
    assert.equal(p.svc.tokens.size, 0, name)
  }
})

test('names: every new control has one, ids are unique, and there is one main heading', async () => {
  const p = await front({ daily: false, error: 'x' })
  const check = () => {
    for (const b of p.doc.querySelectorAll('#spaces :is(button,a)')) assert.ok((b.getAttribute('aria-label') || b.textContent).trim())
    for (const c of p.doc.querySelectorAll('#spaces :is(input,select)')) assert.ok(c.closest('label') || p.doc.querySelector(`label[for="${c.id}"]`), c.outerHTML)
    const seen = [...p.doc.querySelectorAll('#spaces [id]')].map((e) => e.id)
    assert.equal(new Set(seen).size, seen.length)
    assert.equal(p.doc.querySelectorAll('#spaces h1').length, 1)
  }
  check()
  await p.click('Coverage and updates'); check()
  await p.click('Close'); await p.wait()
  await p.click('All spaces'); await p.wait(); check()
})
test('news reviews: direct writes refused, paused or expired reviews cannot save or retry', async () => {
  for (const mode of ['held', 'expired', 'clock']) {
    const p = await front()
    assert.equal(p.svc.handle({ op: 'news', id: 'n', action: 'settings', version: 1, daily: true, brief: false, zone: 'UTC', focus: 'top', interests: [] })[1].ok, false)
    await p.click('Coverage and updates')
    p.field('Keep a short morning brief here').checked = true
    await p.click('Review')
    assert.equal(p.ops('news', 'settings_preview').length, 1)
    assert.doesNotMatch(p.held(), /review-1/)
    if (mode === 'clock') p.pass(120000)
    else p.svc.hooks.news = () => [409, { ok: false, code: mode }]
    await p.confirm('Save settings')
    assert.equal(p.ops('news', 'settings_confirm').length, mode === 'clock' ? 0 : 1)
    assert.equal(p.ops('news', 'settings').length, 0)
    assert.equal(p.ops('news', 'settings_preview').length, 1)
    assert.equal(p.find('Save settings'), undefined)
    if (mode === 'held') { assert.equal(p.sheet(), null); assert.match(p.text(), /on hold/) }
    assert.equal(p.svc.feed.brief, false)
  }
})

test('news preview shows server-normalized interests, refuses incomplete or changed schedules', async () => {
  const p = await front()
  await p.click('Coverage and updates')
  p.field('Keep a short morning brief here').checked = true
  for (const changes of [{ token: '' }, { settings: { daily: true } }, { version: 2 }, { inbox: [] }, {}]) {
    p.svc.hooks.news = (r, run) => {
      const result = run()[1].result
      result.settings.interests = ['Normalized']
      if (changes.settings) changes.settings = { ...result.settings, ...changes.settings }
      return [200, { ok: true, result: { ...result, ...changes } }]
    }
    await p.click('Review')
    if (Object.keys(changes).length) assert.equal(p.find('Save settings'), undefined)
    else assert.match(p.said(), /Normalized/)
  }
  assert.deepEqual(p.ops('news', 'settings_confirm'), [])
})

test('late news preview cannot replace a newer review or save from a detached button', async () => {
  const p = await front()
  await p.click('Coverage and updates')
  p.field('Keep a short morning brief here').checked = true
  let finish
  p.svc.hooks.news = (r, run) => { const result = run(); return new Promise(ok => { finish = () => ok(result) }) }
  await p.click('Review'); assert.ok(finish)
  await p.escape()
  delete p.svc.hooks.news
  await p.click('Review'); finish(); await p.wait()
  const old = p.find('Save settings'); assert.ok(old)
  await p.click('Back'); await p.click('Review'); p.pass(1000); old.click(); await p.wait()
  assert.deepEqual(p.ops('news', 'settings_confirm'), [])
  await p.confirm('Save settings')
  assert.equal(p.ops('news', 'settings_confirm')[0].token, 'review-3')
})
