// #43 Speak through your main assistant: the optional Controls journey. Invented backend answers only.
import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'
const dom = new JSDOM('<!doctype html><html><body></body></html>', { pretendToBeVisual: true })
globalThis.window = dom.window
globalThis.document = dom.window.document
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true })
globalThis.HTMLElement = dom.window.HTMLElement
globalThis.Node = dom.window.Node
globalThis.IS_REACT_ACT_ENVIRONMENT = true
const React = await import('react')
const { createRoot } = await import('react-dom/client')
const { RelaySection } = await import('../../desktop/plugin.js')
const { act } = React
const settle = async () => { await act(async () => { await new Promise(r => setTimeout(r, 0)) }) }
const click = async n => { await act(async () => n.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))); await settle() }
const pick = async (n, value) => { await act(async () => { n.value = value; n.dispatchEvent(new window.Event('change', { bubbles: true })) }); await settle() }
const CHAT = 'c'.repeat(64)
const EARLIER = "Ruby's own Telegram chat"

function backend() {
  const s = { plugin: 'absent', pairing: null, relay: 'off', assistant: 'running', fail: false, approvals: 'off', blocked: null }
  const calls = []
  const doc = () => ({ ok: true, contract: 'ruby-relay-assistant/v1',
    assistants: [{ profile: 'aide', plugin: s.plugin, chats: s.plugin === 'enabled' ? [{ platform: 'telegram', chat: CHAT, name: 'Sam' }] : [] }],
    pairing: s.pairing, full_text_selected: false, excluded: 'Work and local-only items never go through the assistant.',
    relay: { state: s.relay, assistant: s.assistant, bound: s.relay !== 'off', profile: s.relay !== 'off' ? 'aide' : '',
      platform: 'telegram', chat_name: 'Sam', person: 'Sam', texts: { sent: 2, not_sent: 1, unknown: 1 },
      ...(s.relay !== 'off' ? { approvals: s.approvals, approvals_blocked: s.blocked } : {}),
      earlier: s.relay !== 'off' ? EARLIER : null } })
  const rest = async (path, opts = {}) => {
    assert.equal(path, '/relay')
    if (opts.method !== 'POST') return doc()
    calls.push(opts.body)
    assert.equal(opts.body.target_profile, 'ruby')
    if (s.fail) throw new Error('timeout')
    const b = opts.body
    if (b.op === 'install') { s.plugin = 'enabled'; return { ok: true, installed: true, enabled: true, profile: 'aide', restart: true } }
    if (b.op === 'pair') { s.pairing = { profile: 'aide', platform: 'telegram', chat_name: 'Sam', test: 'sent', person: null }; return { ok: true, pairing: s.pairing } }
    if (b.op === 'on' && !b.confirm) return { ok: true, confirm: 'a'.repeat(12), earlier: EARLIER }
    if (b.op === 'on') { s.relay = 'active'; s.pairing = null; return { ok: true, on: true, earlier: EARLIER } }
    if (b.op === 'off' && !b.confirm) return { ok: true, confirm: 'b'.repeat(12), earlier: EARLIER, restores: true }
    if (b.op === 'off') { s.relay = 'off'; s.approvals = 'off'; return { ok: true, off: true, restored: EARLIER } }
    if (b.op === 'approvals' && !b.confirm) return { ok: true, confirm: 'c'.repeat(12), approvals: b.on ? 'on' : 'off',
      says: b.on ? 'Sam can then approve Ruby\u2019s suggested changes from Sam through aide.' : 'Approvals through your assistant stop now.' }
    if (b.op === 'approvals') { s.approvals = b.on ? 'on' : 'off'; return { ok: true, approvals: s.approvals } }
    return { ok: false, code: 'relay:invalid_request' }
  }
  return { s, calls, ctx: { rest } }
}

test('install, test message, turn on with the earlier way named, then turn off back to it', async () => {
  assert.equal(typeof RelaySection, 'function', 'missing Controls relay card')
  const b = backend()
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(RelaySection, { ctx: b.ctx })))
  await settle()
  const q = key => el.querySelector(`[data-rc="relay-${key}"]`)
  assert.match(el.textContent, /each starting with \u201cRuby:\u201d/)
  assert.match(q('excluded').textContent, /Work and local-only items never/)
  assert.equal(q('install'), null)                                   // nothing offered until an assistant is chosen
  await pick(q('profile'), 'aide')
  assert.equal(b.calls.length, 0)                                     // choosing writes nothing
  await click(q('install'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'install', profile: 'aide' })
  assert.match(q('message').textContent, /Restart aide/)
  await pick(q('chat'), CHAT)
  await click(q('test'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'pair', profile: 'aide', platform: 'telegram', chat: CHAT })
  assert.match(q('test-state').textContent, /Reply to it in that chat/)
  assert.equal(q('on'), null)                                         // not before the person replied
  b.s.pairing = { ...b.s.pairing, person: 'Sam' }
  await click([...el.querySelectorAll('button')].find(x => x.textContent === 'Refresh'))
  assert.match(q('test-state').textContent, /received from Sam/)
  await click(q('on'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'on' })
  assert.match(q('confirm').textContent, /goes back to: Ruby's own Telegram chat/)
  assert.equal(b.s.relay, 'off')                                      // the preview changes nothing
  await click(q('confirm-yes'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'on', confirm: 'a'.repeat(12) })
  assert.match(q('where').textContent, /Through aide · Sam · replies from Sam/)
  assert.match(q('counts').textContent, /2 delivered, 1 not sent, 1 unknown/)
  assert.equal(q('assistant-off'), null)
  await click(q('off'))
  assert.match(q('confirm').textContent, /Turn off and go back to: Ruby's own Telegram chat/)
  assert.equal(b.s.relay, 'active')
  await click(q('confirm-yes'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'off', confirm: 'b'.repeat(12) })
  assert.match(q('message').textContent, /Messages go back to: Ruby's own Telegram chat/)
  await act(async () => root.unmount())
})

test('the assistant being off is said plainly and an unknown POST is not success', async () => {
  const b = backend()
  b.s.relay = 'active'; b.s.assistant = 'off'; b.s.plugin = 'enabled'
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(RelaySection, { ctx: b.ctx })))
  await settle()
  const q = key => el.querySelector(`[data-rc="relay-${key}"]`)
  assert.match(q('assistant-off').textContent, /Nothing is being delivered, and Ruby does not count those messages as sent/)
  b.s.fail = true
  await click(q('off'))
  assert.match(q('message').textContent, /could not confirm/)
  assert.equal(q('confirm'), null)
  await act(async () => root.unmount())
})

test('older Ruby hides the optional card', async () => {
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(RelaySection, { ctx: { rest: async () => ({ ok: false, code: 'relay_unavailable' }) } })))
  await settle()
  assert.equal(el.textContent, '')
  await act(async () => root.unmount())
})

test('approvals through the assistant: off by default, allowed only after a confirm, and stopped again', async () => {
  const b = backend()
  b.s.plugin = 'enabled'; b.s.relay = 'active'
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(RelaySection, { ctx: b.ctx })))
  await settle()
  const q = key => el.querySelector(`[data-rc="relay-${key}"]`)
  assert.match(q('approvals').textContent, /Approvals through your assistant: off\. Ruby sends only plain suggestions/)
  assert.match(el.textContent, /The assistant itself can never approve anything/)
  assert.equal(q('approvals-off'), null)
  await click(q('approvals-on'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'approvals', on: true })
  assert.equal(b.s.approvals, 'off')                                 // a preview changes nothing
  assert.match(q('confirm').textContent, /Sam can then approve/)
  await click(q('confirm-yes'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'approvals', on: true, confirm: 'c'.repeat(12) })
  await settle()
  assert.match(q('approvals').textContent, /Approvals through your assistant: on\. Sam can approve/)
  assert.equal(q('approvals-on'), null)
  await click(q('approvals-off'))
  await click(q('confirm-yes'))
  assert.deepEqual(b.calls.at(-1), { target_profile: 'ruby', op: 'approvals', on: false, confirm: 'c'.repeat(12) })
  await settle()
  assert.match(q('approvals').textContent, /: off\./)
  act(() => root.unmount()); el.remove()
})

test('approvals cannot be allowed without ruby-hands, and a removed Hands entry is said plainly', async () => {
  const b = backend()
  b.s.plugin = 'enabled'; b.s.relay = 'active'; b.s.blocked = 'relay:hands_not_installed'
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(RelaySection, { ctx: b.ctx })))
  await settle()
  const q = key => el.querySelector(`[data-rc="relay-${key}"]`)
  assert.match(q('approvals-blocked').textContent, /Set up ruby-hands first/)
  b.s.blocked = 'relay:unsafe_folder:profiles'
  await click([...el.querySelectorAll('button')].find(x => x.textContent === 'Refresh'))
  assert.match(q('approvals-blocked').textContent, /Your Hermes profiles folder can be changed by other users of this computer, so Ruby adds no approvals.*chmod go-w/)
  assert.equal([...el.querySelectorAll('button')].find(x => /^Allow approvals/.test(x.textContent))?.disabled, true)
  b.s.blocked = 'relay:hands_not_installed'
  await click([...el.querySelectorAll('button')].find(x => x.textContent === 'Refresh'))
  assert.equal(q('approvals-on').disabled, true)
  b.s.blocked = null; b.s.approvals = 'hands_missing'
  act(() => root.unmount()); el.remove()
  const el2 = document.createElement('div'); document.body.appendChild(el2)
  const root2 = createRoot(el2)
  await act(async () => root2.render(React.createElement(RelaySection, { ctx: b.ctx })))
  await settle()
  assert.match(el2.querySelector('[data-rc="relay-approvals"]').textContent, /no longer lists them, so nothing can be approved/)
  assert.ok(el2.querySelector('[data-rc="relay-approvals-off"]'))
  act(() => root2.unmount()); el2.remove()
})

test('day-plan calendar blocks through the assistant: Controls says which part is on, and removal can be repeated', async () => {
  // #43 with #45 (combine): Allow approvals also adds an entry to the Ruby calendar profile; a part can fail alone
  const s = { approvals: 'off', calendar: 'off', failAdd: true, failRemove: true }
  const calls = []
  const doc = () => ({ ok: true, contract: 'ruby-relay-assistant/v1', pairing: null, full_text_selected: false,
    assistants: [{ profile: 'aide', plugin: 'enabled', chats: [] }], excluded: 'Work and local-only items never go through the assistant.',
    relay: { state: 'active', assistant: 'running', bound: true, profile: 'aide', platform: 'telegram', chat_name: 'Sam', person: 'Sam',
      texts: { sent: 0, not_sent: 0, unknown: 0 }, approvals: s.approvals, approvals_blocked: null, calendar: s.calendar, earlier: EARLIER } })
  const rest = async (path, opts = {}) => {
    if (opts.method !== 'POST') return doc()
    const b = opts.body; calls.push(b)
    if (!b.confirm) return { ok: true, confirm: 'd'.repeat(12), calendar: b.on, says: b.on
      ? 'Sam can then approve Ruby\u2019s suggested changes from Sam through aide. Ruby adds one entry for exactly that chat and person to ruby-hands, and one to your Ruby calendar profile (ruby-calendar), so day plans you accept there can add blocks to your Ruby calendar; nothing else changes.'
      : 'Approvals through your assistant stop now.' }
    if (b.on) {
      s.approvals = 'on'; s.calendar = s.failAdd ? 'missing' : 'on'
      return { ok: true, approvals: 'on', calendar: s.calendar, calendar_entry: s.failAdd ? 'failed' : 'added' }
    }
    s.approvals = 'off'; s.calendar = s.failRemove ? 'left' : 'off'
    return { ok: true, approvals: 'off', hands_entry_removed: true, calendar_entry_removed: !s.failRemove }
  }
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(RelaySection, { ctx: { rest } })))
  await settle()
  const q = key => el.querySelector(`[data-rc="relay-${key}"]`)
  await click(q('approvals-on'))
  assert.match(q('confirm').textContent, /Ruby calendar profile \(ruby-calendar\)/)       // the confirm names the calendar
  await click(q('confirm-yes'))
  assert.match(q('message').textContent, /on for suggested changes\. Ruby could not add its entry to your Ruby calendar profile/)
  assert.match(q('calendar').textContent, /does not list this chat, so day plans you accept there add nothing/)
  await click(q('approvals-off')); await click(q('confirm-yes'))
  assert.match(q('message').textContent, /could not remove its entry from your Ruby calendar profile; press Stop approvals again/)
  assert.match(q('calendar').textContent, /still in your Ruby calendar profile/)
  assert.ok(q('approvals-off'), 'removal can be repeated')
  s.failRemove = false
  await click(q('approvals-off')); await click(q('confirm-yes'))
  assert.equal(calls.at(-1).on, false)
  assert.match(q('message').textContent, /^Approvals through your assistant are off\.$/)
  assert.equal(q('calendar'), null)
  s.failAdd = false
  await click(q('approvals-on')); await click(q('confirm-yes'))
  assert.match(q('calendar').textContent, /Day plans you accept there can add blocks to your Ruby calendar/)
  act(() => root.unmount()); el.remove()
})

test('#43 review: the assistant\u2019s own refusals are said in plain words, and leftovers after Turn off can be removed again', async () => {
  const s = { relay: 'active', refused: 'not_private', cleanup: [], failRemove: true, pairing: null }
  const calls = []
  const doc = () => ({ ok: true, contract: 'ruby-relay-assistant/v1', pairing: s.pairing, full_text_selected: false,
    assistants: [{ profile: 'aide', plugin: 'enabled', chats: [] }], excluded: 'Work and local-only items never go through the assistant.',
    relay: { state: s.relay, assistant: 'running', bound: s.relay !== 'off', profile: 'aide', platform: 'matrix', chat_name: 'Pine', person: 'Sam',
      texts: { sent: 1, not_sent: 1, unknown: 0 }, approvals: 'on', approvals_blocked: null, calendar: 'on', earlier: EARLIER,
      refused: s.refused, cleanup: s.cleanup } })
  const rest = async (path, opts = {}) => {
    if (opts.method !== 'POST') return doc()
    const b = opts.body; calls.push(b)
    if (b.op === 'off' && !b.confirm) return { ok: true, confirm: 'e'.repeat(12), earlier: EARLIER, restores: true }
    if (b.op === 'off') { s.relay = 'off'; s.cleanup = ['calendar']
      return { ok: true, off: true, restored: EARLIER, hands_entry_removed: true, calendar_entry_removed: false, cleanup: ['calendar'] } }
    if (!b.confirm) return { ok: true, confirm: 'f'.repeat(12), approvals: 'off', says: 'Ruby removes the entry it left in your Ruby calendar profile; nothing else changes.' }
    s.cleanup = s.failRemove ? ['calendar'] : []
    return { ok: true, approvals: 'off', calendar_entry_removed: !s.failRemove, cleanup: s.cleanup }
  }
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => root.render(React.createElement(RelaySection, { ctx: { rest } })))
  await settle()
  const q = key => el.querySelector(`[data-rc="relay-${key}"]`)
  assert.match(q('platforms').textContent, /Telegram, Discord and unencrypted Matrix.*Other chat services are not supported yet/)
  assert.match(q('refused').textContent, /no longer a private chat between you and your assistant.*nothing was sent/)
  for (const [code, said] of [['late', /could no longer reach you in time.*Ruby never sends it later/],
    ['check_failed', /could not ask Ruby whether a message may still go out.*nothing was sent/]]) {
    s.refused = code
    await click([...el.querySelectorAll('button')].find(x => x.textContent === 'Refresh'))
    assert.match(q('refused').textContent, said)
  }
  s.refused = 'not_private'
  await click(q('off')); await click(q('confirm-yes'))
  assert.match(q('message').textContent, /could not remove its entry from your Ruby calendar profile; press Remove Ruby\u2019s leftover entries to try again/)
  assert.match(q('cleanup').textContent, /still in your Ruby calendar profile\. It allows nothing/)
  await click(q('cleanup-retry'))
  assert.deepEqual(calls.at(-1), { target_profile: 'ruby', op: 'approvals', on: false })
  assert.match(q('confirm').textContent, /removes the entry it left in your Ruby calendar profile/)
  await click(q('confirm-yes'))
  assert.match(q('message').textContent, /could not remove its entry from your Ruby calendar profile yet/)
  assert.ok(q('cleanup-retry'), 'it can be pressed again')
  s.failRemove = false
  await click(q('cleanup-retry')); await click(q('confirm-yes'))
  assert.deepEqual(calls.at(-1), { target_profile: 'ruby', op: 'approvals', on: false, confirm: 'f'.repeat(12) })
  assert.match(q('message').textContent, /^Ruby removed its leftover entries\. Nothing else changed\.$/)
  assert.equal(q('cleanup'), null)
  s.pairing = { profile: 'aide', platform: 'matrix', chat_name: 'Pine', test: 'not_sent', person: null, reason: 'matrix_encrypted' }
  await click([...el.querySelectorAll('button')].find(x => x.textContent === 'Refresh'))
  assert.match(q('test-state').textContent, /Test message to Pine: Not sent\. This Matrix room is encrypted/)
  act(() => root.unmount()); el.remove()
})
