// In-browser stand-in for @hermes/plugin-sdk for the Ideas render check (NOT shipped). ctx.rest is a CONTRACT DOUBLE
// of the Ruby Controls backend per contract/controls-contract-v5-ideas.md (GET /v5/state, POST /ideas/preview, POST /ideas/commit), in memory only,
// seeded from the test fixtures. It never makes a network request except fetching those local fixture files.
import * as React from 'react'

function atom(initial) {
  let value = initial
  const subs = new Set()
  return { get: () => value, set: (v) => { value = v; subs.forEach((f) => f(v)) },
    subscribe: (f) => { subs.add(f); return () => subs.delete(f) } }
}
const params = new URLSearchParams(location.search)
const vp = () => ({ width: innerWidth, height: innerHeight, narrow: innerWidth < 760 })
export const ROUTES_AREA = 'routes'
export const SIDEBAR_NAV_AREA = 'sidebar.nav'
export const PALETTE_AREA = 'palette'
export const gatewayActivationEpoch = () => 1
export const host = { state: { profile: atom('ruby'), viewport: atom(vp()) }, navigate: () => {}, notify: () => 1 }
addEventListener('resize', () => host.state.viewport.set(vp()))
export function useValue(a) { return React.useSyncExternalStore(a.subscribe, a.get, a.get) }

const get = async (u) => (await fetch(u)).json()
const [status5, describe5, engine, describe4, status4] = await Promise.all([
  get('/fx/v5/status.json'), get('/fx/v5/describe.json'), get('/fx/ideas/engine-v1.json'), get('/fx/v4/describe.json'), get('/fx/v4/status-v4-after.json')])
const scenario = params.get('scenario') || 'engine'
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const { _note, ...extra } = engine
const ideas = scenario === 'legacy' ? status5.ideas : { ...status5.ideas, ...extra, routines: scenario === 'empty' ? [] : extra.routines }
let rev = 7
const intents = new Map()
const used = new Set()
const DAY = { mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday' }
const daysText = (d) => (d === 'daily' ? 'every day' : d === 'weekdays' ? 'on weekdays (Mon\u2013Fri)' : `every ${DAY[d.split(':')[1]]}`)
const fail = (status, code) => { throw new Error(`${status}: ${JSON.stringify({ ok: false, code })}`) }
function effects(op) {
  const r = ideas.routines.find((x) => x.id === op.id)
  const time = op.time || (r && r.time); const days = op.days || (r && r.days); const recipe = op.recipe || (r && r.recipe)
  const what = ideas.capabilities[recipe] || 'unsupported'
  if (op.action === 'pause') return [`Stops \u201c${r.title}\u201d from running; its settings and latest result are kept.`, 'Nothing else changes.']
  if (op.action === 'remove') return [`Removes \u201c${r.title}\u201d and its schedule.`, 'Its latest result is deleted from this page.']
  return [`Runs ${daysText(days)} at ${time}, local time (America/New_York).`, `Purpose: ${what}`, 'Result: shown here in Ideas only. Sends no messages.']
}
async function rest(path, opts = {}) {
  await new Promise((r) => setTimeout(r, 30))
  const b = opts.body || {}
  if (path === '/state') return { ok: true, plugin: 'ruby-controls', version: '0.5.0', contract: 'ruby-controls/v4', scope: SCOPE, describe: describe4, status: status4 }
  if (path === '/v5/state') {
    ideas.revision = `r-${String(rev).padStart(4, '0')}`
    return { ok: true, scope: SCOPE, v5: { ok: true, contract: 'ruby-controls/v5', describe: describe5, status: { ...status5, ideas: structuredClone(ideas) } } }
  }
  if (path === '/ideas/preview') {
    if (b.target_profile !== 'ruby') fail(403, 'wrong_target')
    if (b.base_revision !== ideas.revision) return { ok: false, code: 'stale_revision' }
    if (params.get('fail') === 'preview') return { ok: false, code: 'invalid_time' }
    const intent = crypto.randomUUID().replaceAll('-', '')
    const digest = intent.repeat(2)
    intents.set(intent, { digest, op: JSON.stringify(b.op), base: b.base_revision })
    return { ok: true, intent, digest, expires_in_s: 300, effects: effects(b.op) }
  }
  if (path === '/ideas/commit') {
    const i = intents.get(b.intent)
    if (used.has(b.intent)) return { ok: false, code: 'intent_used' }
    if (!i || i.digest !== b.digest || i.op !== JSON.stringify(b.op)) return { ok: false, code: 'digest_mismatch' }
    if (params.get('fail') === 'commit') fail(409, 'stale_revision')
    used.add(b.intent)
    const op = b.op
    if (op.action === 'create') ideas.routines.push({ id: `rt-${rev}`, recipe: op.recipe, title: op.title, description: op.description, time: op.time, days: op.days, enabled: true })
    else {
      const r = ideas.routines.find((x) => x.id === op.id)
      if (op.action === 'edit') Object.assign(r, { title: op.title, description: op.description, time: op.time, days: op.days })
      if (op.action === 'pause') r.enabled = false
      if (op.action === 'resume') r.enabled = true
      if (op.action === 'remove') ideas.routines.splice(ideas.routines.indexOf(r), 1)
    }
    rev += 1
    return { ok: true }
  }
  fail(404, 'not_found')
}
window.__rcLog = []
export function makeCtx(id) {
  const registered = []
  return {
    source: `plugin:${id}`, registered,
    register: (c) => { registered.push(c); return () => {} },
    registerMany: (cs) => { cs.forEach((c) => registered.push(c)); return () => {} },
    onDispose: () => {},
    setInterval: (f, ms) => { const t = setInterval(f, ms); return () => clearInterval(t) },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => { window.__rcLog.push({ path, method: opts.method || 'GET', body: opts.body }); return structuredClone(await rest(path, opts)) }
  }
}
