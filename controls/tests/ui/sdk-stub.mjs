// Minimal stand-in for @hermes/plugin-sdk in node UI tests: only the documented exports plugin.js uses.
import * as React from 'react'

function atom(initial) {
  let value = initial
  const subs = new Set()
  return {
    get: () => value,
    set: (v) => { value = v; subs.forEach((f) => f(v)) },
    subscribe: (f) => { subs.add(f); return () => subs.delete(f) }
  }
}

export const ROUTES_AREA = 'routes'
export const SIDEBAR_NAV_AREA = 'sidebar.nav'
export const PALETTE_AREA = 'palette'
let epoch = 1
export const gatewayActivationEpoch = () => epoch
export const __bumpEpoch = () => { epoch += 1 }
export const host = {
  state: { profile: atom('ruby'), viewport: atom({ width: 1200, height: 900, narrow: false }) },
  notify: () => 1,
  navigate: () => {}
}
export function useValue(a) {
  return React.useSyncExternalStore(a.subscribe, a.get, a.get)
}
