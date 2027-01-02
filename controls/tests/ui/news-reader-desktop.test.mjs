import { reviewNews } from './news-review.mjs'
// Reading Tech News on the Desktop: whose clock, what it covers, pictures, what matters to the reader, and settings.
// jsdom with the host Desktop's own React, plugin.js unmodified. `service` is a TEST DOUBLE of the news part of the
// shared contract, not Ruby: its headlines, reasons and picture are invented. What the page asks in general (versions,
// lost answers, HOLD) is in spaces-conversation-desktop.test.mjs. No network.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { JSDOM } from 'jsdom'

process.env.TZ = 'America/New_York'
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

const SRC = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
const NOW = Date.parse('2027-01-01T03:30:00Z')   // still December 31 in New York
const SEC = NOW / 1000
const clone = (v) => JSON.parse(JSON.stringify(v))
const hex = (n) => n.toString(16).padStart(64, '0')
const story = (n, title, category, over = {}) => ({ id: hex(n), title, summary: `Summary ${n}`, category, source: `Source ${n}`, url: `https://news${n}.example.com/a`, published: SEC - n * 3600, ...over })
const STORIES = [story(1, 'New model answers faster', 'ai'), story(2, 'Small model runs on a watch', 'ai'), story(3, 'Lab opens its weights', 'ai'), story(4, 'Robot folds laundry', 'ai')]
const SAVED = story(9, 'Kept from last week', 'tech')
const WHY = { 1: 'Covers local models, which you listed.', 2: 'Runs on a wearable, close to iOS.', 3: 'Open weights suit local models.' }
const match = (...n) => n.map((k) => ({ id: hex(k), reason: WHY[k] }))
// A real 8 by 6 JPEG, drawn for this test.
const PIC = '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABQODxIPDRQSEBIXFRQYHjIhHhwcHj0sLiQySUBMS0dARkVQWnNiUFVtVkVGZIhlbXd7gYKBTmCNl4x9lnN+gXz/2wBDARUXFx4aHjshITt8U0ZTfHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHz/wAARCAAGAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDNooor0DjP/9k='
const feed = (over = {}) => ({ focus: 'ai_only', daily: false, brief: false, zone: 'UTC', zone_set: false, version: 3, updated: SEC - 600, pending: false, error: '', stories: clone(STORIES), saved: [], interests: [], highlights: [], ...over })
const old = (over = {}) => { const { interests, highlights, zone_set, ...f } = feed(over); return f }

const SPACE = { id: 'spc_n', title: 'Tech News', rev: 1, archived: false, pinned: false, visibility: 'always' }
const DEF = { schema: 'ruby-spaces/v1', title: 'Tech News', fields: [{ key: 'tech_news_ai_only', label: 'Coverage', type: 'text' }], widgets: [{ type: 'table', title: 'Headlines' }] }
function service(news) {
  const svc = { news, calls: [] }
  svc.handle = (q) => {
    svc.calls.push(clone(q))
    if (q.op === 'list') return { ok: true, spaces: [SPACE] }
    if (q.op === 'show') return { ok: true, space: { ...SPACE, definition: DEF, rows: [], total: 0, offset: 0, updated: SEC, projection: null } }
    if (q.op === 'assistant') return { ok: false, code: 'ambiguous' }
    assert.equal(q.op, 'news')
    const f = svc.news
    if (q.action === 'read') return { ok: true, result: f }
    if (q.action.startsWith('settings')) return { ok: true, ...reviewNews(svc, f, q, (code) => ({ ok: false, code })) }
    if (q.version !== f.version) return { ok: false, code: 'stale' }
    if (q.action === 'refresh') f.pending = true
    f.version += 1
    return { ok: true, result: f }
  }
  return svc
}

const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const q = (el, s) => el.querySelector(s)
const all = (el, s) => [...el.querySelectorAll(s)]
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const btn = (n, t) => { const b = all(n, 'button').filter((x) => (x.getAttribute('aria-label') || x.textContent).trim() === t); assert.equal(b.length, 1, `one button "${t}"`); return b[0] }
const click = async (n) => { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true, cancelable: true })) }); await settle() }
async function type(n, value) {
  const proto = n.tagName === 'SELECT' ? window.HTMLSelectElement : window.HTMLInputElement
  await act(async () => { Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(n, value); n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) }); await settle()
}
const enter = async (n) => { const ev = new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }); await act(async () => { n.dispatchEvent(ev) }); await settle(); return ev.defaultPrevented }
const roots = []
async function open(news) {
  const svc = service(news)
  const api = { current: null }
  const ctx = { opened: [], os: { openExternal: async (u) => { ctx.opened.push(u); return true } }, setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (t.unref) t.unref(); return () => clearTimeout(t) },
    rest: async (path, { body }) => clone(svc.handle(body)) }
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el); roots.push(root)
  await act(async () => { root.render(React.createElement(mod.SpacesPanel, { ctx, api })) }); await settle()
  await click(q(el, '[data-space=spc_n]'))
  return { svc, ctx, el, poll: async () => { await act(async () => { await api.current.poll() }); await settle() } }
}
const clean = async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); document.body.innerHTML = '' }
const form = (el) => q(el, '[data-rc=news-settings]')
const field = (el) => q(el, '[data-rc=news-interests] input')
const pills = (el) => all(el, '[data-rc=news-interests] [data-rc=pill]').map((x) => x.firstChild.textContent)
const meta = (el) => q(el, '[data-rc=news-meta]').textContent
const match1 = (el) => q(el, '[data-rc=news-match]')
const lines = (el) => all(el, '[data-rc=confirm-lines] li').map((x) => x.textContent)
const saves = (svc) => svc.savedSettings || []
const art = (el, n) => q(el, `[data-story="${hex(n)}"] .rc-news-art`)

const realNow = Date.now
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); process.env.TZ = 'America/New_York'; Date.now = () => NOW })
test.afterEach(async () => { await clean(); Date.now = realNow })

// ---------------------------------------------------------------- whose clock

test('every date and time is this computer\u2019s own and says so, whatever zone the schedule has', async () => {
  const { el } = await open(feed({ zone: 'Asia/Tokyo', zone_set: true, daily: true }))
  assert.equal(q(el, '.rc-news-date').textContent, 'Thursday, December 31, 2026')
  assert.equal(meta(el), 'AI only \u00b7 updated Dec 31, 10:20 PM EST, your local time \u00b7 daily at 7:00 am, Asia/Tokyo \u00b7 5:00 PM EST here')
  assert.match(q(el, `[data-story="${hex(2)}"] .rc-news-foot`).textContent, /^Source 2 \u00b7 2 h ago \u00b7 Dec 31, 8:30 PM EST/)
  await clean()
  const same = await open(feed({ zone: 'America/New_York', zone_set: true, brief: true }))
  assert.match(meta(same.el), /your local time \u00b7 morning brief on, 7:00 am America\/New_York$/, 'the same zone is not said twice')
})

test('no zone was ever chosen: this computer\u2019s is filled in, reviewed, and saved only by the press', async () => {
  for (const news of [feed(), old()]) {
    const { el, svc } = await open(news)
    await click(btn(el, 'News settings'))
    assert.equal(q(form(el), 'select').value, 'America/New_York')
    assert.match(q(el, '[data-rc=news-zone-about]').textContent, /Only for the 7:00 am update.*local time \(EST\).*counts once you save/)
    await click(btn(el, 'Daily update at 7:00 am')); await click(btn(el, 'Review settings'))
    assert.deepEqual(lines(el), ['Daily update at 7:00 am: Off \u2192 On', 'Schedule time zone: not chosen yet \u2192 America/New_York'])
    assert.deepEqual(saves(svc), [])
    await click(btn(el, 'Save settings'))
    assert.deepEqual(saves(svc), [{ focus: 'ai_only', daily: true, brief: false, zone: 'America/New_York', interests: [] }])
    await clean()
  }
})

test('UTC can be chosen on purpose; a running or chosen UTC schedule is never changed by opening settings', async () => {
  const a = await open(feed())
  await click(btn(a.el, 'News settings')); await type(q(form(a.el), 'select'), 'UTC'); await click(btn(a.el, 'Review settings'))
  assert.deepEqual(lines(a.el), ['Schedule time zone: not chosen yet \u2192 UTC'])
  await click(btn(a.el, 'Save settings')); assert.equal(q(a.el, '[data-rc=news-msg] span').textContent, 'Settings saved.')
  await clean()
  for (const over of [{ daily: true }, { brief: true }, { zone_set: true }]) {
    const { el, svc } = await open(feed(over))
    await click(btn(el, 'News settings'))
    assert.equal(q(form(el), 'select').value, 'UTC')
    await click(btn(el, 'Review settings')); assert.equal(q(el, '[data-rc=news-msg] span').textContent, 'Nothing is different yet.'); assert.deepEqual(saves(svc), [])
    await click(btn(el, 'Use this computer\u2019s time zone (America/New_York)')); await click(btn(el, 'Review settings'))
    assert.deepEqual(lines(el), ['Schedule time zone: UTC \u2192 America/New_York'])
    await clean()
  }
})

// ---------------------------------------------------------------- coverage

test('four kinds of coverage; a new one is saved whole, fetches nothing, and offers Refresh', async () => {
  const { el, svc } = await open(feed({ focus: 'ai_startups', zone_set: true, interests: ['robotics'], saved: [SAVED] }))
  await click(btn(el, 'News settings'))
  assert.deepEqual(all(form(el), '[role=radio] .rc-opt-title').map((x) => x.textContent), ['Daily top headlines', 'AI only', 'AI and startups', 'Big Tech, gadgets and deals'])
  await click(q(form(el), '[data-value=ai_only]')); await click(btn(el, 'Review settings'))
  assert.match(q(el, '[data-rc=news-focus-about]').textContent, /old coverage go; saved ones stay/)
  await click(btn(el, 'Save settings'))
  assert.deepEqual(saves(svc), [{ focus: 'ai_only', daily: false, brief: false, zone: 'UTC', interests: ['robotics'] }])
  assert.equal(svc.calls.filter((c) => c.action === 'refresh').length, 0)
  assert.match(q(el, '[data-rc=news-next]').textContent, /Nothing was fetched yet for AI only/)
  await click(btn(el, 'Refresh now'))
  assert.equal(svc.calls.filter((c) => c.action === 'refresh').length, 1); none(q(el, '[data-rc=news-next]'))
  await click(q(el, '[data-value=saved]')); assert.match(q(el, '.rc-news-grid').textContent, /Kept from last week/)
})

test('a new page says what to do next, here and not in a message', async () => {
  const { el, svc } = await open(feed({ updated: 0, stories: [] }))
  assert.match(q(el, '[data-rc=news-start]').textContent, /Press Refresh above.*what matters to you/)
  await click(btn(el, 'Personalize'))
  assert.ok(document.activeElement === field(el), 'straight to the interests')
  assert.deepEqual(svc.calls.map((c) => c.action || c.op), ['list', 'show', 'read'])
})

// ---------------------------------------------------------------- what matters to the reader

test('one reason beside its headline, the others on request; the lead keeps its own instead of being repeated', async () => {
  const { el, ctx } = await open(feed({ interests: ['local models', 'iOS'], saved: [SAVED], highlights: match(1, 2, 3) }))
  assert.equal(q(el, '.rc-news-lead [data-rc=news-why]').textContent, `Why it matters to you: ${WHY[1]}`)
  const ids = () => all(match1(el), '[data-match]').map((x) => x.dataset.match)
  assert.equal(q(match1(el), 'h2').textContent, 'What matters to you today'); assert.deepEqual(ids(), [hex(2)])
  assert.ok(match1(el).textContent.includes(WHY[2]))
  assert.equal(q(el, '[data-rc=news-basis]').textContent, 'Based only on the interests you listed and the headlines you saved.')
  const more = btn(match1(el), 'Show 1 more'); assert.equal(more.getAttribute('aria-expanded'), 'false')
  await click(more); assert.deepEqual(ids(), [hex(2), hex(3)]); assert.equal(btn(match1(el), 'Show fewer').getAttribute('aria-expanded'), 'true')
  await click(q(match1(el), '[role=link]')); assert.deepEqual(ctx.opened, [STORIES[1].url])
  await click(q(el, '[data-value=ai]')); none(match1(el)); none(q(el, '[data-rc=news-why]'))
})

test('only the lead matches, nothing matches, nothing is known, and an older Ruby: each says just that', async () => {
  const say = async (news) => { const { el } = await open(news); const t = match1(el) ? match1(el).textContent : null; const p = all(el, 'button').some((b) => b.textContent === 'Personalize'); await clean(); return [t, p] }
  assert.deepEqual(await say(feed({ interests: ['iOS'], highlights: match(1) })), ['What matters to you todayYour match today is the top story.Based only on the interests you listed.', false])
  assert.deepEqual(await say(feed({ interests: ['gardening'] })), ['What matters to you todayNo headline today matches the interests you listed.Personalize', true])
  assert.deepEqual(await say(feed({ saved: [SAVED] })), ['What matters to you todayNo headline today matches the headlines you saved.Personalize', true])
  const [t, p] = await say(feed()); assert.match(t, /Name the projects and topics you follow/); assert.ok(p)
  assert.deepEqual(await say(old()), [null, false])
})

test('a highlight that does not fit is left out, the rest stand, and never more than three', async () => {
  const f = mod.spaceFeed(feed({ highlights: [{ id: hex(77), reason: 'not on the page' }, { id: hex(2), reason: ' ' }, { id: hex(3), reason: 'ok', url: 'x' }, { id: hex(4), reason: 'fourth' }] }))
  assert.deepEqual(f.highlights, [{ id: hex(3), reason: 'ok' }])
  assert.deepEqual(mod.spaceFeed(feed({ highlights: [...match(2), ...match(2), null] })).highlights, match(2))
  for (const highlights of ['x', null, {}]) assert.deepEqual(mod.spaceFeed(feed({ highlights })).highlights, [])
  const X = '<img src=x onerror=alert(1)>'
  const { el } = await open(feed({ highlights: [{ id: hex(2), reason: X }], interests: [X] }))
  assert.ok(match1(el).textContent.includes(X)); await click(btn(el, 'News settings')); assert.deepEqual(pills(el), [X]); none(q(el, 'img, script'))
})

test('interests: added one or several at a time, checked here, kept with everything else, and sent nowhere but settings', async () => {
  const { el, svc } = await open(feed({ zone_set: true, interests: ['Ruby'] }))
  await click(btn(el, 'News settings'))
  const before = svc.calls.length
  await type(field(el), ' local   models, iOS, ruby '); assert.equal(await enter(field(el)), true, 'Enter adds; it does not open the review')
  assert.deepEqual(pills(el), ['Ruby', 'local models', 'iOS']); assert.equal(field(el).value, ''); none(q(el, '[data-rc=confirm-news]'))
  for (const [bad, want] of [['AI + robotics', /No links/], ['C / C++', /No links/], ['x', /2 to 48/], ['y'.repeat(49), /2 to 48/], ['https://a.example.com', /No links/], ['www.example', /No links/], ['a.example.com/x', /No links/], ['/stop', /No links/], ['<b>hi</b>', /No links/], ['k9f8s7d6f5g4h3j2k1l0q9w8e7', /No links/], ['a1, a2, a3, a4, a5, a6', /up to 8/]]) {
    await type(field(el), bad); await click(btn(el, 'Add'))
    assert.match(q(el, '[data-rc=news-interests] [role=alert]').textContent, want, bad); assert.equal(field(el).getAttribute('aria-invalid'), 'true'); assert.equal(pills(el).length, 3)
  }
  await click(btn(el, 'Review settings')); none(q(el, '[data-rc=confirm-news]'), 'what is wrong in the field is not passed over'); assert.ok(document.activeElement === field(el))
  for (const ok of ['C++', 'Node.js', 'AI/ML', '\u65e5\u672c\u8a9e']) { await type(field(el), ok); await click(btn(el, 'Add')); none(q(el, '[data-rc=news-interests] [role=alert]'), ok) }
  for (const t of ['C++', 'Node.js', 'AI/ML', '\u65e5\u672c\u8a9e', 'Ruby']) await click(btn(el, `Remove ${t}`))
  assert.ok(document.activeElement === field(el), 'the pressed button is gone')
  await type(field(el), 'robotics'); assert.equal(svc.calls.length, before)
  await click(btn(el, 'Review settings'))
  assert.deepEqual(lines(el), ['Your interests: Ruby \u2192 local models, iOS, robotics'], 'what was still in the field counts')
  await click(btn(el, 'Save settings'))
  assert.deepEqual(saves(svc), [{ focus: 'ai_only', daily: false, brief: false, zone: 'UTC', interests: ['local models', 'iOS', 'robotics'] }])
  assert.equal(svc.calls.filter((c) => JSON.stringify(c).includes('robotics')).length, 1)
})

test('interests Ruby sent that cannot be read refuse the page, since saving would send them back', () => {
  for (const interests of [null, 'x', [1], [' '], ['a', 'A'], ['z'.repeat(49)], Array.from({ length: 9 }, (_, i) => `t${i}`)]) assert.equal(mod.spaceFeed(feed({ interests })), null, JSON.stringify(interests))
  const f = mod.spaceFeed(old()); assert.ok(f); assert.deepEqual([f.interests, f.highlights, f.thumbnails.size, f.zone_set], [undefined, [], 0, null])
})

// ---------------------------------------------------------------- pictures

test('a picture is drawn only from a whole JPEG in its one spelling; every other story gets Ruby\u2019s own artwork', async () => {
  const bin = atob(PIC)
  const no = [`data:image/jpeg;base64,${PIC}`, 'https://a.example.com/x.jpg', btoa('<svg onload=alert(1)>'), btoa(bin.slice(0, -2)), btoa(`\x89PNG${bin}`), PIC.replace('/', '_'), `${PIC}\n`, PIC.slice(0, -1), btoa(`${bin.slice(0, -2)}${'x'.repeat(12000)}\xff\xd9`), 7, null]
  for (const x of no) assert.equal(mod.spaceFeed(feed({ thumbnails: { [hex(1)]: x } })).thumbnails.size, 0, String(x).slice(0, 40))
  for (const thumbnails of [null, 'x', [PIC], { [hex(77)]: PIC }, { toString: PIC }]) assert.equal(mod.spaceFeed(feed({ thumbnails })).thumbnails.size, 0)
  const { el } = await open(feed({ thumbnails: { [hex(2)]: PIC, [hex(3)]: no[1] }, saved: [SAVED] }))
  const img = q(art(el, 2), 'img')
  assert.deepEqual([img.getAttribute('src'), img.getAttribute('alt')], [`data:image/jpeg;base64,${PIC}`, ''])
  assert.equal(all(el, 'img').length, 1)
  assert.deepEqual([1, 3, 4].map((n) => [!!q(art(el, n), 'svg'), art(el, n).textContent, art(el, n).getAttribute('aria-hidden')]), Array(3).fill([true, '', 'true']))
  assert.equal(art(el, 4).dataset.art, 'robot', 'the headline picks the subject')
  await act(async () => { img.dispatchEvent(new window.Event('error')) }); await settle()
  none(q(art(el, 2), 'img')); assert.ok(q(art(el, 2), 'svg'), 'a picture that will not draw is replaced')
  none(q(el, '[style]')); assert.equal(all(el, '.rc-news-art image, .rc-news-art use, .rc-news-art foreignObject, .rc-news-art text').length, 0)
})

// ---------------------------------------------------------------- finding the way

test('the news leads: the heading keeps the focus, asking and the Space\u2019s tools are folded but reachable', async () => {
  const { el } = await open(feed())
  assert.ok(document.activeElement === q(el, 'h1')); assert.equal(all(el, 'h1').length, 1)
  const ask = btn(el, 'Ask for a change'); const tools = btn(el, 'Space options')
  const shut = () => [q(el, '#rc-news-ask').hidden, q(el, '#rc-news-options').hidden]
  assert.deepEqual(shut(), [true, true])
  await click(tools); assert.deepEqual([shut(), tools.getAttribute('aria-expanded')], [[true, false], 'true']); assert.ok(btn(q(el, '#rc-news-options'), 'Archive')); assert.match(q(el, '#rc-news-options').textContent, /Version 1/)
  await click(ask); assert.deepEqual(shut(), [false, true])
  await type(q(el, '#rc-news-ask input'), 'hm'); await click(btn(q(el, '#rc-news-ask'), 'Ask Ruby')); await click(tools)
  assert.deepEqual(shut(), [false, false], 'an answer is never folded away'); await click(ask); assert.deepEqual(shut(), [true, false])
  await click(btn(el, '\u2190 All Spaces')); await click(q(el, '[data-space=spc_n]')); assert.deepEqual(shut(), [true, true])
})

test('from a topic, Saved or a search, one press leads back to the whole front page', async () => {
  const { el, svc } = await open(feed({ saved: [SAVED] }))
  const n = svc.calls.length
  none(all(el, 'button').some((b) => b.textContent === '\u2190 Front page'))
  await click(q(el, '[data-value=saved]')); await type(q(el, 'input[type=search]'), 'kept'); assert.equal(all(el, '[data-story]').length, 1)
  await click(btn(el, '\u2190 Front page'))
  assert.equal(all(el, '[data-story]').length, 4); assert.ok(q(el, '.rc-news-lead')); assert.equal(q(el, 'input[type=search]').value, '')
  assert.ok(document.activeElement === q(el, '[data-rc=seg-news] [data-value=all]')); assert.equal(svc.calls.length, n)
})

test('every control has a name, ids are used once, and the reader asks no one but Ruby', async () => {
  const { el } = await open(feed({ interests: ['iOS'], highlights: match(2, 3), thumbnails: { [hex(2)]: PIC } }))
  await click(btn(el, 'News settings'))
  assert.deepEqual(all(el, 'input,select,textarea,button').filter((n) => !(n.getAttribute('aria-label') || (n.id && el.querySelector(`label[for="${n.id}"]`)) || n.textContent.trim())).map((n) => n.outerHTML), [])
  const ids = all(el, '[id]').map((n) => n.id); assert.equal(new Set(ids).size, ids.length)
  for (const a of ['aria-controls', 'aria-describedby', 'aria-labelledby']) for (const n of all(el, `[${a}]`)) assert.ok(document.getElementById(n.getAttribute(a)), `${a} ${n.getAttribute(a)}`)
  const own = SRC.slice(SRC.indexOf('- Asking in plain words, and Tech News (Spaces v2)'), SRC.indexOf('- Spaces (ruby-spaces/v1)'))
  assert.deepEqual([...own.matchAll(/\bsrc: (`[^`]*`|[^,]+)/g)].map((m) => m[1]), ['`data:image/jpeg;base64,${pic}`'])
})
