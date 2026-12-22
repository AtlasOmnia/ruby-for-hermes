// Harness stand-in for @hermes/plugin-sdk (documented subset used by plugin.js). ctx.rest mirrors the documented
// contract: JSON body, plugin-namespaced path, errors thrown as "<status>: <json body>".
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
let epoch = 1
export const gatewayActivationEpoch = () => epoch
export const host = {
  state: { profile: atom(params.get('profile') || 'ruby'), viewport: atom(vp()) },
  navigate: () => {}, notify: () => 1
}
addEventListener('resize', () => host.state.viewport.set(vp()))
window.__rcHarness = { host, bumpEpoch: () => { epoch += 1 } }
export function useValue(a) { return React.useSyncExternalStore(a.subscribe, a.get, a.get) }
export function makeCtx(id) {
  const disposers = []
  const registered = []
  return {
    source: `plugin:${id}`, registered,
    register: (c) => { registered.push(c); return () => {} },
    registerMany: (cs) => { cs.forEach((c) => registered.push(c)); return () => {} },
    onDispose: (f) => disposers.push(f),
    storage: { get: (k, d) => { const raw = localStorage.getItem(`hermes.plugin.${id}.${k}`); return raw === null ? d : JSON.parse(raw) },
      set: (k, v) => localStorage.setItem(`hermes.plugin.${id}.${k}`, JSON.stringify(v)), remove: (k) => localStorage.removeItem(`hermes.plugin.${id}.${k}`) },
    setInterval: (f, ms) => { const t = setInterval(f, ms); return () => clearInterval(t) },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      const r = await fetch(`/api/plugins/${id}${path}`, { method: opts.method || 'GET',
        headers: { 'content-type': 'application/json' }, body: opts.body === undefined ? undefined : JSON.stringify(opts.body) })
      const text = await r.text()
      if (!r.ok) throw new Error(`${r.status}: ${text}`)
      return JSON.parse(text)
    }
  }
}
