import { reviewNews } from './news-review.mjs'
// Ruby Spaces phone page, the Tech News reader: the lasting #tech-news link, this phone's time, interests and reasons,
// pictures, and what happens after set-up. node:test + jsdom; the shipped script runs unmodified in a fresh window.
// The stand-in service is written from the shared contract. It is NOT Ruby: passing here does not prove they agree.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { JSDOM, VirtualConsole } from 'jsdom'

const SOURCE = readFileSync(new URL('../../dashboard/spaces_mobile.js', import.meta.url), 'utf8')
const PAGE = 'https://ruby.example.test/api/plugins/ruby-controls/spaces/mobile'
const LINK = `${PAGE}#tech-news`
const OLDER = 'https://ruby.example.test:9443/mobile'   // the separate private server this page was first made for
const TICKET = '0123456789abcdef0123456789abcdef'
const OPEN = { op: 'assistant', intent: { action: 'open', target: 'Tech News' } }
const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone
const OTHER = ZONE === 'Asia/Tokyo' ? 'Europe/Paris' : 'Asia/Tokyo'
const clone = (x) => JSON.parse(JSON.stringify(x))
const now = () => Math.floor(Date.now() / 1000)
const sid = (n) => n.toString(16).padStart(64, '0')
const story = (n, extra) => ({ id: sid(n), title: `Headline ${n}`, summary: `Summary ${n}`, category: 'tech', source: 'Example Wire', url: `https://news.example.org/${n}`, published: now() - n * 3600, ...extra })
const STORIES = [story(1), story(2, { category: 'ai' }), story(3, { category: 'funding' }), story(4, { category: 'ai' })]
const news = (focus = 'top') => ({ schema: 'ruby-spaces/v1', title: 'Tech News', fields: [{ key: `tech_news_${focus}`, label: 'Coverage', type: 'text' }], widgets: [{ type: 'table', title: 'Headlines' }] })
const LISTS = { schema: 'ruby-spaces/v1', title: 'Packing', fields: [{ key: 'name', label: 'Name', type: 'text' }], widgets: [{ type: 'table', title: 'All' }, { type: 'form', title: 'Add item' }] }
const why = (n, reason) => ({ id: sid(n), reason })
// A real 1x1 JPEG header and end around filler: enough for the page's own check, which never decodes the picture.
const jpeg = (n = 30, fill = 1) => Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0]), Buffer.alloc(n, fill), Buffer.from([0xff, 0xd9])]).toString('base64')
const DENIED = [403, { ok: false, code: 'not_enrolled' }]

function service({ spaces = { n: news() }, feed = {}, drop = [] } = {}) {
  const s = { spaces: new Map(), hooks: {}, n: 0, tokens: new Map() }
  s.put = (id, definition, extra = {}) => s.spaces.set(id, { id, title: definition.title, rev: 1, archived: false, pinned: false, visibility: 'always', definition, rows: [], updated: 1800000000, projection: null, ...extra })
  for (const [id, d] of Object.entries(spaces)) s.put(id, d)
  s.feed = { focus: 'top', daily: false, brief: false, zone: 'UTC', zone_set: true, version: 1, updated: now() - 600, pending: false, error: '', stories: clone(STORIES), saved: [], interests: [], highlights: [], thumbnails: {}, ...feed }
  for (const k of drop) delete s.feed[k]
  const bad = (code) => { throw Object.assign(new Error(code), { code }) }
  const get = (id) => s.spaces.get(id) || bad('not_found')
  const live = () => [...s.spaces.values()].filter((x) => !x.archived)
  s.assistant = (r) => {
    if (r.ticket) return bad('unknown_ticket')
    const { action, target, focus } = r.intent
    if (action === 'open') {
      const found = live().filter((x) => x.id === target || x.title === target)
      if (!found.length) bad('not_found')
      return found.length === 1 ? { type: 'open', id: found[0].id } : { type: 'choose', question: 'Which Space do you mean?', choices: found.map((x, i) => ({ label: `Tech News (${i + 1})`, intent: { action: 'open', target: x.id } })) }
    }
    if (action === 'news' && focus) { const token = `tok${++s.n}`, change = { kind: 'create', definition: news(focus) }; s.tokens.set(token, change); return { type: 'review', review: { ok: true, token, summary: 'Ruby will create this.', change, expires: now() + 120 } } }
    return { type: 'choose', question: 'What should Tech News cover?', choices: [{ label: 'AI only', intent: { action: 'news', focus: 'ai_only' } }] }
  }
  const OPS = {
    list: (r) => ({ spaces: [...s.spaces.values()].filter((x) => x.archived === (r.archived === true)).map(({ id, title, rev, archived, pinned, visibility }) => ({ id, title, rev, archived, pinned, visibility })) }),
    show: (r) => ({ space: { ...clone(get(r.id)), total: 0, offset: 0 } }),
    cancel: () => ({}),
    confirm: (r) => { const c = s.tokens.get(r.token) || bad('unknown_token'); s.put('made', c.definition); Object.assign(s.feed, { focus: 'ai_only', stories: [], updated: 0 }); return { id: 'made', rev: 1 } },
    assistant: (r) => ({ result: s.assistant(r) }),
    news: (r) => {
      get(r.id)
      if (r.action.startsWith('settings')) return reviewNews(s, s.feed, r, bad)
      if (r.action !== 'read') {
        if (r.version !== s.feed.version) bad('stale')
        if (r.action === 'refresh') s.feed.pending = true
        if (r.action === 'save') s.feed.saved.push(s.feed.stories.find((x) => x.id === r.story))
        s.feed.version += 1
      }
      return { result: clone(s.feed) }
    }
  }
  s.handle = (r) => { try { return [200, { ok: true, ...OPS[r.op](r) }] } catch (e) { if (!e.code) throw e; return [409, { ok: false, code: e.code }] } }
  return s
}

const open = []
async function boot(svc, { url = PAGE, state, copy } = {}) {
  const errors = [], calls = [], copied = [], timers = new Map()
  const dom = new JSDOM('<!doctype html><html><head></head><body><main id="spaces"></main></body></html>', { url, runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: new VirtualConsole() })
  const win = dom.window
  win.addEventListener('error', (e) => { if (e.target === win) errors.push(e.message) })
  win.addEventListener('unhandledrejection', (e) => errors.push(String(e.reason)))
  win.scrollTo = () => {}
  win.HTMLDialogElement.prototype.showModal ||= function () { this.setAttribute('open', '') }
  win.HTMLDialogElement.prototype.close ||= function () { this.removeAttribute('open') }
  Object.defineProperty(win.navigator, 'clipboard', { value: { writeText: async (x) => { if (copy === false) throw new Error('no'); copied.push(x) } } })
  let skew = 0, ids = 1e6
  const real = win.performance.now.bind(win.performance), later = win.setTimeout.bind(win), clear = win.clearTimeout.bind(win)
  win.performance.now = () => real() + skew
  win.setTimeout = (fn, ms) => { if (!(ms >= 3000)) return later(fn, ms); timers.set(++ids, fn); return ids }
  win.clearTimeout = (id) => { if (!timers.delete(id)) clear(id) }
  win.fetch = async (path, init) => {
    const request = JSON.parse(init.body)
    calls.push({ path: String(path), request })
    const hook = svc.hooks[request.op]
    const [status, body] = (hook ? await hook(request, () => svc.handle(request)) : undefined) || svc.handle(request)
    return { type: 'basic', status, ok: status === 200, text: async () => JSON.stringify(body) }
  }
  if (state) win.history.replaceState(state, '')
  win.eval(SOURCE)
  const p = {
    win, svc, calls, copied, errors, doc: win.document,
    page: () => win.document.querySelector('.sp-page'), sheet: () => win.document.querySelector('dialog[open]'),
    text: () => p.page().textContent, said: () => p.sheet() ? p.sheet().textContent : '', title: () => win.document.querySelector('h1').textContent,
    wait: async () => { await new Promise((r) => setTimeout(r, 25)); for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0)) },
    ops: (op, action) => calls.map((c) => c.request).filter((r) => r.op === op && (!action || r.action === action)),
    find: (label) => [...(p.sheet() || p.page()).querySelectorAll('button')].find((b) => !b.closest('[hidden]') && ((b.getAttribute('aria-label') || '') === label || b.textContent.trim() === label)),
    key: (k) => [...win.document.querySelectorAll('[data-k]')].find((e) => e.dataset.k === k),
    click: async (what) => { const b = typeof what === 'string' ? p.find(what) : what; assert.ok(b, `"${what}" is on screen; ${(p.sheet() || p.page()).textContent.slice(0, 300)}`); b.click(); await p.wait() },
    confirm: async (label) => { skew += 1000; await p.click(label) },
    field: (label) => { const l = [...p.sheet().querySelectorAll('label')].find((x) => x.textContent.trim() === label); assert.ok(l, `field "${label}"`); return win.document.getElementById(l.htmlFor) || l.querySelector('input') },
    type: (el, value) => { el.value = value; el.dispatchEvent(new win.Event('input', { bubbles: true })) },
    follow: async (hash) => { win.location.hash = hash; await p.wait() },
    story: (n) => [...win.document.querySelectorAll('.sp-story')].find((x) => x.querySelector(`a[href$="/${n}"]`)),
    mine: () => win.document.querySelector('.sp-mine')
  }
  open.push(p)
  await p.wait()
  return p
}
test.afterEach(() => { for (const p of open.splice(0)) { assert.deepEqual(p.errors, []); p.win.close() } })
const front = (options) => boot(service(options), { url: LINK })

// ---- The lasting link ----
test('#tech-news: opens the front page after sign-in through one read-only request, and the address keeps working', async () => {
  for (const [url, path] of [[LINK, '/api/plugins/ruby-controls/spaces/request'], [`${OLDER}?profile=ruby#tech-news`, '/request?profile=ruby'], [`${OLDER}#tech-news`, '/request']]) {
    const p = await boot(service(), { url })
    assert.deepEqual(p.calls.map((c) => c.request), [{ op: 'list' }, OPEN, { op: 'show', id: 'n' }, { op: 'news', id: 'n', action: 'read' }])
    assert.ok(p.calls.every((c) => c.path === path), url)
    assert.equal(p.title(), 'Tech News')
    assert.equal(p.sheet(), null)
    assert.equal(p.win.location.href, url)
    await p.click('All spaces')
    assert.equal(p.win.location.hash, '', 'the list is not Tech News')
    await p.click(p.key('space:n'))
    assert.equal(p.win.location.hash, '#tech-news', 'opened from the list it can be bookmarked too')
  }
})

test('#tech-news on a dashboard address that names a profile: refused, with nothing sent', async () => {
  const p = await boot(service(), { url: `${PAGE}?profile=ruby#tech-news` })
  assert.match(p.text(), /names a Hermes profile/)
  await p.follow('#tech-news')
  assert.equal(p.calls.length, 0)
  assert.equal(p.sheet(), null)
})

test('#tech-news on other pages: only the exact word counts, and an ordinary space never gets it', async () => {
  for (const hash of ['#tech-news-x', '#Tech-News', '#tech-news=1', '#tech']) assert.equal((await boot(service(), { url: PAGE + hash })).ops('assistant').length, 0, hash)
  const p = await boot(service({ spaces: { a: LISTS } }))
  await p.click(p.key('space:a'))
  assert.equal(p.win.location.hash, '')
})

test('#tech-news in the same tab: from the list, from another space, behind typed words, and while it is already open', async () => {
  const p = await boot(service({ spaces: { n: news(), a: LISTS } }))
  await p.follow('#tech-news')
  assert.equal(p.title(), 'Tech News')
  const asked = p.ops('assistant').length
  // The same link tapped once more. Browsers report it with no state, and WebKit leaves history.state as it was.
  for (const fresh of [true, false]) {
    if (fresh) p.win.history.pushState(null, '', '#tech-news')
    p.win.dispatchEvent(new p.win.PopStateEvent('popstate', { state: null }))
    await p.wait()
    assert.equal(p.title(), 'Tech News')
    assert.equal(p.win.location.hash, '#tech-news')
  }
  assert.equal(p.ops('assistant').length, asked, 'already open: it is only read again')
  assert.ok(p.ops('news', 'read').length > 1)
  await p.click('All spaces')
  await p.click(p.key('space:a'))
  await p.click('Add entry')
  p.type(p.field('Name'), 'Socks')
  await p.follow('#tech-news')
  assert.equal(p.field('Name').value, 'Socks')
  assert.equal(p.ops('assistant').length, asked)
  await p.click('Close'); await p.click('Discard')
  assert.equal(p.title(), 'Tech News')
  assert.equal(p.win.location.hash, '#tech-news')
})

test('#tech-news after a reload: the space that was open comes back; one that is gone falls back to the list and looks again', async () => {
  const two = { n: news(), m: news('gadgets') }
  const kept = await boot(service({ spaces: two }), { url: LINK, state: { v: 'space', id: 'm' } })
  assert.equal(kept.ops('assistant').length, 0)
  assert.deepEqual(kept.ops('show'), [{ op: 'show', id: 'm' }])
  const gone = await boot(service(), { url: LINK, state: { v: 'space', id: 'old' } })
  assert.deepEqual(gone.ops('assistant'), [OPEN])
  assert.equal(gone.title(), 'Tech News')
  const none = await boot(service({ spaces: {} }), { url: LINK, state: { v: 'space', id: 'old' } })
  assert.equal(none.title(), 'Spaces')
  assert.match(none.said(), /no Tech News space yet/)
})

test('#tech-news with several or none: a choice, or an offer, and nothing is made without the person', async () => {
  const p = await boot(service({ spaces: { n: news(), m: news('gadgets') } }), { url: LINK })
  assert.match(p.said(), /Which Space do you mean/)
  await p.click('Tech News (2)')
  assert.deepEqual(p.ops('show').at(-1), { op: 'show', id: 'm' })
  const none = await boot(service({ spaces: {} }), { url: LINK })
  assert.match(none.said(), /No Tech News to open/)
  assert.deepEqual(none.ops('assistant'), [OPEN])
  await none.click('Open my Spaces')
  assert.equal(none.title(), 'Spaces')
  assert.equal(none.win.location.hash, '')
  for (const x of [p, none]) assert.equal(x.ops('preview').length + x.ops('confirm').length, 0)
})

test('#tech-news never accepts a change: a review in the answer is refused and cancelled', async () => {
  const svc = service()
  svc.assistant = () => ({ type: 'review', review: { ok: true, token: 'tok', summary: '', change: { kind: 'create', definition: news() }, expires: now() + 120 } })
  const p = await boot(svc, { url: LINK })
  assert.equal(p.find('Create space'), undefined)
  assert.deepEqual(p.ops('cancel'), [{ op: 'cancel', token: 'tok' }])
  assert.equal(p.ops('confirm').length, 0)
})

test('#tech-news while access is refused or Ruby is on hold: it waits in the address and opens afterwards', async () => {
  for (const [at, answer] of [['list', DENIED], ['assistant', DENIED], ['list', [409, { ok: false, code: 'hold' }]]]) {
    const svc = service()
    svc.hooks[at] = () => answer
    const p = await boot(svc, { url: LINK })
    assert.doesNotMatch(p.text(), /Headline/)
    assert.equal(p.win.location.hash, '#tech-news', 'a reload after signing in follows it again')
    svc.hooks = {}
    await p.click('Try again')
    assert.equal(p.title(), 'Tech News')
  }
})

test('a one-use link that ran out leads to the list; the lasting one is not touched by it', async () => {
  const p = await boot(service(), { url: `${PAGE}#request=${TICKET}` })
  assert.match(p.said(), /run out or was already used/)
  await p.click('Open my Spaces')
  assert.equal(p.title(), 'Spaces')
  assert.equal(p.win.location.hash, '')
})

test('copied link: https, this page and #tech-news, with nothing else from the address', async () => {
  // Only the older server's page also keeps a well-formed profile.
  for (const [url, want] of [[`${PAGE}?next=secret`, LINK], [`${PAGE}/`, LINK], [`${OLDER}?profile=ruby&next=secret`, `${OLDER}?profile=ruby#tech-news`], [`${OLDER}?profile=a%2Fb`, `${OLDER}#tech-news`]]) {
    const p = await boot(service(), { url: `${url}#request=${TICKET}` })
    await p.click('Open my Spaces')
    await p.click(p.key('space:n'))
    await p.click('Copy link')
    assert.deepEqual(p.copied, [want])
    assert.match(p.text(), /Tap Done.*go back to Ruby/)
    // Opened again from the bookmark, twice.
    for (let i = 0; i < 2; i++) assert.equal((await boot(service(), { url: want })).title(), 'Tech News', want)
  }
  const refused = await boot(service(), { url: LINK, copy: false })
  await refused.click('Copy link')
  assert.equal(refused.doc.activeElement.value, LINK)
  const http = await boot(service(), { url: LINK.replace('https', 'http') })
  assert.equal(http.find('Copy link'), undefined)
  assert.match(http.text(), /over HTTPS/)
})

// ---- Time ----
test('times are this phone’s own, whatever the schedule zone is, and say so', async () => {
  const at = Date.UTC(2027, 0, 15, 12, 2) / 1000
  const local = (o) => new Date(at * 1000).toLocaleString(undefined, o)
  for (const zone of ['UTC', OTHER]) {
    const p = await front({ feed: { zone, updated: at, stories: [story(1, { published: at })] } })
    const line = `Updated ${local({ month: 'short', day: 'numeric' })}, ${local({ hour: 'numeric', minute: '2-digit', timeZoneName: 'short' })} (local)`
    assert.ok(p.text().includes(line), `${line} in ${p.text().slice(0, 200)}`)
    const time = p.story(1).querySelector('time')
    assert.equal(time.getAttribute('datetime'), new Date(at * 1000).toISOString())
    assert.ok(time.title.includes(local({ hour: 'numeric', minute: '2-digit', timeZoneName: 'short' })))
  }
  const fresh = await front({ feed: { stories: [story(2)] } })
  assert.match(fresh.story(2).querySelector('time').textContent, /^2 hr ago, \d/)
})

test('schedule zone: a UTC nobody chose offers this phone’s zone, unsaved; a chosen or running one is left alone', async () => {
  for (const drop of [[], ['zone_set', 'interests', 'highlights', 'thumbnails']]) {
    const p = await front({ feed: { zone_set: false }, drop })
    await p.click('Coverage and updates')
    assert.equal(p.field('Time zone').value, ZONE)
    assert.match(p.said(), ZONE === 'UTC' ? /Time zone/ : /Filled in from this phone; save to keep it/)
    await p.click('Close')
    assert.equal(p.sheet(), null, 'looking is not a change that has to be discarded')
    assert.equal(p.ops('news', 'settings_confirm').length, 0)
  }
  for (const feed of [{ zone_set: true }, { zone_set: false, daily: true }, { zone_set: false, brief: true }, { zone_set: false, zone: OTHER }]) {
    const p = await front({ feed })
    await p.click('Coverage and updates')
    assert.equal(p.field('Time zone').value, feed.zone || 'UTC', JSON.stringify(feed))
  }
})

// ---- Interests and reasons ----
test('reasons: beside their own headline, the lead’s with the lead, the rest folded, and their basis is said', async () => {
  const p = await front({ feed: { interests: ['iOS'], highlights: [why(1, 'Lead reason'), why(3, 'Second reason'), why(4, 'Third reason')] } })
  assert.match(p.story(1).textContent, /Why it matters to you: Lead reason/)
  assert.equal(p.doc.querySelectorAll(`[data-k="save:${sid(3)}"]`).length, 1)
  assert.doesNotMatch(p.mine().textContent, /Headline 1\b|Lead reason/)
  assert.match(p.mine().textContent, /What matters to you today.*Headline 3.*Second reason.*Show 1 more for you.*Headline 4.*Third reason.*interests you chose and stories you saved here/s)
  const more = p.mine().querySelector('details')
  assert.equal(more.open, false)
  assert.doesNotMatch(more.textContent, /Second reason/)
  for (const a of p.mine().querySelectorAll('a')) { assert.equal(a.rel, 'noopener noreferrer'); assert.equal(a.target, '_blank') }
  await p.click('AI')
  assert.equal(p.mine(), null, 'only on the whole front page')
})

test('reasons: odd ones are dropped, hostile text stays text, and only the lead’s needs no section', async () => {
  const evil = '<img src=x onerror="window.pwned=1">'
  const p = await front({ feed: { highlights: [why(99, 'not here'), why(2, 7), why(3, ' '), { id: sid(3) }, null, why(4, evil), why(4, 'twice'), why(2, 'x'.repeat(401))] } })
  assert.match(p.mine().textContent, /Headline 4.*<img src=x/s)
  assert.doesNotMatch(p.mine().textContent, /Headline [123]\b|twice|not here|Show/)
  assert.equal(p.doc.querySelectorAll('img').length, 0)
  assert.equal(p.win.pwned, undefined)
  const lead = await front({ feed: { highlights: [why(1, 'Only this')] } })
  assert.equal(lead.mine(), null)
  assert.match(lead.story(1).textContent, /Only this/)
})

test('reasons: no match is said plainly with a way to personalize; an older Ruby shows no empty promise', async () => {
  for (const [feed, words] of [[{}, /Name your projects or topics/], [{ interests: ['iOS'] }, /None of these headlines match your interests/], [{ saved: [story(9)] }, /None of these headlines relate to what you saved/]]) {
    const p = await front({ feed })
    assert.match(p.mine().textContent, words)
    await p.click('Personalize')
    assert.ok(p.field('Your interests'))
  }
  const old = await front({ drop: ['interests', 'highlights', 'thumbnails', 'zone_set'] })
  assert.equal(old.mine(), null)
  assert.equal(old.doc.querySelectorAll('.sp-story').length, 4)
})

test('interests: reviewed, sent once as a list with every other setting, and nowhere else', async () => {
  const p = await front({ feed: { interests: ['iOS'], daily: true } })
  await p.click('Coverage and updates')
  const field = p.field('Your interests')
  assert.equal(field.value, 'iOS')
  p.type(field, ' ios,  Local   models , Zebra tooling,')
  assert.equal(p.find('Local models').getAttribute('aria-pressed'), 'true')
  await p.click('Robotics')
  await p.click('Local models')
  await p.click('Review')
  assert.match(p.said(), /Your interests.*iOS.*ios, Zebra tooling, Robotics/s)
  await p.confirm('Save settings')
  assert.deepEqual(p.ops('news', 'settings_confirm'), [{ op: 'news', id: 'n', action: 'settings_confirm', token: 'review-1' }])
  assert.deepEqual(p.ops('news', 'settings'), [])
  assert.deepEqual(p.ops('news', 'settings_preview'), [{ op: 'news', id: 'n', action: 'settings_preview', focus: 'top', daily: true, brief: false, zone: 'UTC', interests: ['ios', 'Zebra tooling', 'Robotics'], version: 1 }])
  await p.click('Refresh')
  await p.click('All spaces')
  const others = p.calls.filter((c) => c.request.action !== 'settings_preview')
  assert.doesNotMatch(JSON.stringify(others), /Zebra/)
  assert.doesNotMatch(p.win.location.href + p.doc.title + JSON.stringify(p.win.history.state), /Zebra/)
})

test('interests: links, keys, commands and too many are refused before anything is sent, and the words stay', async () => {
  const p = await front()
  await p.click('Coverage and updates')
  const field = p.field('Your interests')
  for (const text of ['AI + robotics', 'C / C++', 'https://a.example', 'www.a.example', 'example.com', 'me@example', '/reset', 'x', 'y'.repeat(49), `sk-${'a1'.repeat(14)}`, '<b>', 'aa,bb,cc,dd,ee,ff,gg,hh,ii']) {
    p.type(field, text)
    await p.click('Review')
    assert.match(p.said(), /plain project or topic name|between 2 and 48|up to 8/, text)
    assert.equal(field.value, text)
    assert.equal(field.getAttribute('aria-invalid'), 'true')
  }
  for (const text of ['C++, C#, .NET, Node.js, AI/ML, R&D', '로봇, 人工知能, Künstliche Intelligenz']) {
    p.type(field, text)
    await p.click('Review')
    assert.match(p.said(), /Save these settings/, text)
    await p.click('Back')
  }
  assert.equal(p.ops('news', 'settings_confirm').length, 0)
})

// ---- Coverage and set-up ----
test('coverage: AI only is its own choice; changing it fetches nothing until Refresh is tapped', async () => {
  const p = await front({ feed: { saved: [story(3)] } })
  await p.click('Coverage and updates')
  for (const label of ['Daily top headlines', 'AI only', 'AI and startups', 'Big Tech, gadgets and deals']) assert.equal(p.field(label).type, 'radio')
  p.field('AI only').checked = true
  await p.click('Review')
  assert.match(p.said(), /Daily top headlines.*AI only.*Saved stories stay.*until you tap Refresh/s)
  await p.confirm('Save settings')
  assert.equal(p.ops('news', 'settings_preview')[0].focus, 'ai_only')
  assert.match(p.text(), /Coverage is now AI only/)
  assert.equal(p.ops('news', 'refresh').length, 0)
  await p.click('Saved')
  assert.ok(p.story(3), 'saved stories stay')
  await p.click('All')
  await p.click('Get headlines')
  assert.equal(p.ops('news', 'refresh').length, 1)
  assert.match(p.text(), /Refresh queued.*up to an hour.*worker.*publisher images/i)
  const only = await front({ spaces: { n: news('ai_only') }, feed: { focus: 'ai_only', stories: [STORIES[1], STORIES[3]] } })
  assert.match(only.text(), /AI only/)
  assert.deepEqual([...only.doc.querySelectorAll('.sp-filter button')].map((b) => b.textContent), ['All', 'Saved'], 'one topic needs no filter')
  assert.ok(only.find('Search headlines'))
})

test('after set-up: the new space says what is next, and sends nothing by itself', async () => {
  const p = await boot(service({ spaces: {} }), { url: LINK })
  await p.click('Make a tech news page')
  await p.click('AI only')
  await p.confirm('Create space')
  assert.match(p.text(), /Tech News is ready.*only when you ask.*“open Tech News” brings you back/s)
  assert.ok(p.find('Get headlines') && p.find('Personalize'))
  assert.deepEqual(p.ops('news'), [{ op: 'news', id: 'made', action: 'read' }])
  assert.equal(p.win.location.hash, '#tech-news')
})

test('daily headlines and the morning brief: both shown, separately, with the brief kept here', async () => {
  const p = await front({ feed: { brief: true, inbox: { text: 'Tech News, 2027-01-15\n- <b>One</b>' } } })
  assert.match(p.text(), /Daily headlines Off · Morning brief On/)
  assert.match(p.text(), /Latest morning brief.*<b>One<\/b>/s)
  await p.click('Change daily headlines and morning brief')
  assert.equal(p.field('Get new headlines every day at 7:00 AM').checked, false)
  assert.equal(p.field('Keep a short morning brief here').checked, true)
  assert.match(p.said(), /Two separate choices.*No chat or phone messages/s)
})

// ---- Pictures ----
test('pictures: a proper small JPEG is shown from the answer itself; anything else gets Ruby’s own drawing', async () => {
  const good = jpeg()
  const p = await front({ feed: { thumbnails: { [sid(1)]: good, [sid(99)]: good } } })
  const img = p.story(1).querySelector('img')
  assert.equal(img.getAttribute('src'), `data:image/jpeg;base64,${good}`)
  assert.equal(img.getAttribute('alt'), '')
  assert.equal(p.doc.querySelectorAll('img').length, 1)
  for (const n of [2, 3, 4]) assert.ok(p.story(n).querySelector('svg.sp-art path'), 'a drawing, not a letter')
  assert.ok(p.story(2).querySelector('.sp-art').classList.contains('is-ai'))
  img.dispatchEvent(new p.win.Event('error'))
  assert.equal(p.story(1).querySelector('img'), null)
  assert.ok(p.story(1).querySelector('svg.sp-art'), 'one that cannot be decoded is replaced')
  const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 1, 2]).toString('base64')
  assert.match(jpeg(31), /Q==$/)   // R== decodes to the same bytes, which no encoder writes
  const cut = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff]), Buffer.alloc(30)]).toString('base64')
  for (const bad of [`data:image/jpeg;base64,${good}`, 'https://evil.example/x.jpg', png, cut, `${good}\n`, good.slice(0, -1), jpeg(12000), jpeg(31).replace(/Q==$/, 'R=='), '" onerror="x', 7, null, {}]) {
    const q = await front({ feed: { thumbnails: { [sid(1)]: bad } } })
    assert.equal(q.doc.querySelectorAll('img').length, 0, String(bad).slice(0, 40))
    assert.ok(q.story(1).querySelector('svg.sp-art'))
  }
  for (const thumbnails of [null, [], 'x', { __proto__: null }]) assert.equal((await front({ feed: { thumbnails } })).doc.querySelectorAll('.sp-art').length, 4)
  const many = Array.from({ length: 12 }, (_, i) => story(i + 1))
  assert.equal((await front({ feed: { stories: many, thumbnails: Object.fromEntries(many.map((x) => [x.id, good])) } })).doc.querySelectorAll('img').length, 10)
})

test('pictures: the same element stays when the page is drawn again, and nothing is loaded from another site', async () => {
  const p = await front({ feed: { thumbnails: { [sid(1)]: jpeg() } } })
  const img = p.story(1).querySelector('img')
  await p.click(`Save Headline 2`)
  assert.equal(p.story(1).querySelector('img'), img)
  assert.equal(p.doc.querySelectorAll('#spaces :is(img:not([src^="data:image/jpeg;base64,"]),image,use,iframe,link)').length, 0)
  assert.ok(p.calls.every((c) => c.path === '/api/plugins/ruby-controls/spaces/request'))
  assert.doesNotMatch(SOURCE, /innerHTML|localStorage|sessionStorage|setAttribute\('style'/)
})

test('names and headings on the whole page, the settings and the bookmark sheet', async () => {
  const p = await front({ feed: { interests: ['iOS'], highlights: [why(1, 'a'), why(3, 'b'), why(4, 'c')], brief: true, inbox: { text: 'x' } } })
  const check = () => {
    for (const b of p.doc.querySelectorAll('#spaces :is(button,a,summary)')) assert.ok((b.getAttribute('aria-label') || b.textContent).trim(), b.outerHTML)
    for (const c of p.doc.querySelectorAll('#spaces :is(input,select)')) assert.ok(c.closest('label') || p.doc.querySelector(`label[for="${c.id}"]`), c.outerHTML)
    const seen = [...p.doc.querySelectorAll('#spaces [id]')].map((e) => e.id)
    assert.equal(new Set(seen).size, seen.length)
  }
  check()
  assert.equal(p.find('Search headlines').getAttribute('aria-expanded'), 'false')
  await p.click('Coverage and updates'); check(); await p.click('Close')
  await p.click('Space options'); await p.click([...p.sheet().querySelectorAll('button')].find((b) => /Bookmark or share/.test(b.textContent)))
  check()
  assert.match(p.said(), /Keep Tech News handy.*Tap Done/s)
})
