// Ruby Controls — desktop control board (disk plugin; plain ESM, no JSX, no build step).
// Imports only the three specifiers the Hermes loader allows. Every colour is a host theme variable.
// The backend (dashboard/plugin_api.py) is authenticated by the host and only calls Ruby's own code; this page
// separates the last tick acknowledgement (ruby-controls/v1) from v2's clock-resolved current budget.
// A saved boost applies on save, not on acknowledgement; the runtime status, never the draft, supplies its caps.
// v3 (0.3.0): daily Max support hours (support_schedule), saved through the same preview -> confirm -> save path.
// v4 (0.4.0): when Ruby describes ruby-controls/v4 the page is V4Board (slider with Max, hours, just-for-now, the
// Advanced day-by-hour strip); with an older Ruby the v1-v3 page below is unchanged.
import * as React from 'react'
import * as J from 'react/jsx-runtime'
import { host, useValue, gatewayActivationEpoch, ROUTES_AREA, SIDEBAR_NAV_AREA, PALETTE_AREA } from '@hermes/plugin-sdk'

const ID = 'ruby-controls'
const PATH = '/ruby-controls'
const TARGET = 'ruby'
const SCHEMA = 'ruby-controls/v1'
const SCHEMA_V2 = 'ruby-controls/v2'
const SCHEMA_V3 = 'ruby-controls/v3'
const STYLE_ID = 'ruby-controls-style'
const POLL_MS = 15000
const LABEL = { current: 'Current (installed)', quiet: 'Quiet', balanced: 'Balanced', active: 'Active', close: 'Close support' }
const BAND = { weekday: 'weekdays', evening: 'evenings', weekend: 'weekends' }
const TONE_LABEL = { default: 'Default', brief: 'Brief', direct: 'Direct', gentle: 'Gentle' }
// Check-in style (Ruby follow_through.check_in_style; offered only when Ruby's v4 description lists check_in_styles).
export const CHECK_IN_STYLE_LABEL = {
  adaptive: 'Adaptive \u2014 everyday questions, a short reply hint only when it helps',
  conversational: 'Conversational \u2014 everyday questions, never a reply menu',
  quick_replies: 'Quick replies \u2014 the done \u00b7 +30 \u00b7 later \u00b7 skip menu every time'
}
export const CHECK_IN_STYLE_NOTE = 'How Ruby asks whether a planned task is done. Replies like done, +30, later and skip work in every style. Wording only: it never changes when or how often Ruby texts, or what it may do.'
export const checkInStyleOf = (ft, desc) => (ft && ft.check_in_style) || (desc && desc.check_in_style_default) || 'quick_replies'
const DEFAULT_WINDOWS = { weekday: { start: '22:00', end: '07:00' }, weekend: { start: '23:00', end: '08:00' } }
const BOOST_MINUTES = [30, 60, 120, 240, 480]
const CHANNEL_LABEL = { telegram: 'Telegram', imessage: 'iMessage' }
const KIND_LABEL = { checkin: 'agreed check-in', reminder: 'reminder', reset: 'reset', conversation: 'conversation reply' }
// Fixed suppression codes (contract v2 §3/§5); any other code is shown as the code itself, never guessed.
const REASON_LABEL = { quiet: 'quiet hours', held: 'paused or held', controls_dnd: 'do not disturb',
  controls_busy: 'busy calendar event', day_cap: 'daily limit reached', hour_cap: 'hourly limit reached',
  gap: 'too soon after the last text', reset_day_cap: 'reset limit for today', reset_gap: 'too soon after the last reset',
  checkin_day_cap: 'check-in limit for today', conversation_window: 'outside the reply window',
  conversation_hour_cap: 'conversation hourly limit', conversation_day_cap: 'conversation daily limit',
  unknown_channel: 'unknown channel' }
// Fail-closed backend refusals (dashboard/plugin_api.py) that can reach any write: the same plain words everywhere.
const TOPOLOGY_TEXT = 'This review was made by a different dashboard process (the dashboard restarted, or it runs more than one worker). Nothing was changed. Reload the page and review again; if it keeps happening, run the dashboard as a single process.'
const CONTRACT_TEXT = 'Ruby and Ruby Controls no longer agree on the controls contract. Nothing was changed. Update Ruby or Ruby Controls so they match, then reload the page.'
const CODE_TEXT = {
  unsupported_topology: () => `${TOPOLOGY_TEXT} (unsupported_topology)`,
  contract_mismatch: () => `${CONTRACT_TEXT} (contract_mismatch)`,
  digest_required: () => 'Ruby needs the previewed version before it saves Max support (digest_required). Review again.',
  'invalid:support_boost': (desc) => {
    const sb = (desc && desc.support_budget) || {}
    const dm = sb.duration_minutes || { min: 15, max: 480 }
    return `Ruby refused the Max support window (invalid:support_boost): it must last ${dm.min} min\u2013${dm.max / 60} h, start now, stay within today and end by ${sb.quiet_start || '22:00'}.`
  },
  'invalid:support_schedule': (desc) => {
    const a = (desc && desc.support_schedule && desc.support_schedule.allowed) || ['08:00', '22:00']
    return `Ruby refused the Max support hours (invalid:support_schedule): start and end must be between ${a[0]} and ${a[1]}, the start before the end, at least 15 min apart. Quiet hours (${a[1]}\u2013${a[0]}) never change.`
  }
}
const FOLLOW_ROWS = [
  ['one_thing', 'One thing at a time', 'Enforced by Ruby: no new nudge while the last one (3 h) is unanswered.'],
  ['starting_help', 'Help me get started', 'Guidance to Ruby\u2019s local model: suggest a tiny first step.'],
  ['transition_reminders', 'Transition reminders', 'Enforced by Ruby: Day Driver transition pings are held when off.'],
  ['no_reply_followup', 'Follow up when I don\u2019t reply', 'Enforced by Ruby: follow-up nudges are refused when off.'],
  ['dismissed_stay_dismissed', 'Dismissed reminders stay dismissed', 'Enforced by Ruby: a dismissed topic stays muted.']
]

const { useState, useEffect, useRef, useCallback } = React

function e(type, props, ...kids) {
  // Holes (null/false) are kept so sibling positions stay stable across renders (no remounts, focus kept).
  const children = kids.flat()
  const { key, ...p } = props || {}
  if (children.length === 0) return J.jsx(type, p, key)
  if (children.length === 1) return J.jsx(type, { ...p, children: children[0] }, key)
  return J.jsxs(type, { ...p, children }, key)
}

const CSS = `
.rc{max-width:880px;margin:0 auto;padding:20px 20px 96px;font-size:13px;line-height:1.45;color:var(--ui-text-primary)}
.rc h1{font-size:18px;font-weight:600;margin:0}
.rc h2{font-size:15px;font-weight:600;margin:0 0 8px}
.rc .rc-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:16px}
.rc .rc-chip{border:1px solid var(--ui-stroke-secondary);border-radius:999px;padding:2px 10px;font-size:12px;color:var(--ui-text-secondary)}
.rc .rc-chip[data-tone=ok]{border-color:var(--ui-success);color:var(--ui-success)}
.rc .rc-chip[data-tone=warn]{border-color:var(--ui-warning);color:var(--ui-warning)}
.rc .rc-chip[data-tone=bad]{border-color:var(--ui-danger);color:var(--ui-danger)}
.rc .rc-grid{display:grid;grid-template-columns:1fr;gap:12px}
.rc[data-wide=true] .rc-grid{grid-template-columns:1fr 1fr}
.rc .rc-card{border:1px solid var(--ui-stroke-secondary);border-radius:10px;padding:14px 16px;background:var(--ui-bg-card);min-width:0}
.rc .rc-grid>*{min-width:0}
.rc .rc-scroll{overflow-x:auto;max-width:100%}
.rc .rc-span{grid-column:1/-1}
.rc .rc-options{border:0;padding:0;margin:10px 0;display:grid;gap:6px;min-width:0}
.rc .rc-options legend{font-size:12px;color:var(--ui-text-secondary);padding:0;margin-bottom:4px}
.rc .rc-muted{color:var(--ui-text-secondary);font-size:12px}
.rc .rc-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:6px 0}
.rc label.rc-check{display:flex;gap:8px;align-items:flex-start;margin:8px 0}
.rc label.rc-check span{display:flex;flex-direction:column}
.rc input,.rc select,.rc button{font:inherit;color:inherit}
.rc input[type=range]{width:100%;accent-color:var(--ui-accent)}
.rc input[type=checkbox]{accent-color:var(--ui-accent);margin-top:3px}
.rc select,.rc input[type=time]{background:var(--ui-bg-elevated);color:var(--ui-text-primary);border:1px solid var(--ui-stroke-secondary);border-radius:6px;padding:3px 6px}
.rc .rc-win{display:grid;grid-template-columns:max-content minmax(0,1fr) auto minmax(0,1fr);max-width:420px;align-items:center;gap:6px 8px;margin:6px 0}
.rc .rc-win input[type=time]{min-width:0;width:100%;box-sizing:border-box}
.rc .rc-win label.rc-check{margin:0}
.rc button{background:transparent;border:1px solid var(--ui-stroke-secondary);border-radius:7px;padding:5px 12px;cursor:pointer}
.rc button:hover:not(:disabled){border-color:var(--ui-accent)}
.rc button[data-kind=primary]{border-color:var(--ui-accent);color:var(--ui-accent);font-weight:600}
.rc button[data-kind=danger]{border-color:var(--ui-danger);color:var(--ui-danger)}
.rc button:disabled{opacity:.5;cursor:default}
.rc :is(select,input):disabled{opacity:.5;cursor:not-allowed}
.rc :focus-visible{outline:2px solid var(--ui-accent);outline-offset:2px}
.rc .rc-stops{display:grid;grid-template-columns:repeat(var(--rc-n),minmax(0,1fr));gap:2px;font-size:11px;color:var(--ui-text-tertiary);margin-top:2px;text-align:center;overflow-wrap:anywhere}
.rc .rc-stops span:first-child{text-align:left}
.rc .rc-stops span:last-child{text-align:right}
.rc .rc-stops span[data-on=true]{color:var(--ui-text-primary);font-weight:600}
.rc table{width:100%;border-collapse:collapse;font-size:12px;margin-top:8px}
.rc td,.rc th{text-align:left;padding:3px 6px;border-bottom:1px solid var(--ui-stroke-tertiary)}
.rc th{color:var(--ui-text-tertiary);font-weight:500}
.rc td[data-changed=true]{color:var(--ui-accent);font-weight:600}
.rc .rc-note{border-left:3px solid var(--ui-accent);padding:6px 10px;margin-top:10px;color:var(--ui-text-secondary)}
.rc .rc-msg{padding:8px 12px;border-radius:8px;border:1px solid var(--ui-stroke-secondary);margin:10px 0}
.rc .rc-msg[data-tone=bad]{border-color:var(--ui-danger)}
.rc .rc-msg[data-tone=warn]{border-color:var(--ui-warning)}
.rc .rc-msg[data-tone=ok]{border-color:var(--ui-success)}
.rc .rc-bar{position:sticky;bottom:0;display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:flex-end;padding:10px 0;margin-top:12px;border-top:1px solid var(--ui-stroke-secondary);background:var(--ui-bg-editor)}
.rc dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 12px;margin:0}
.rc dt{color:var(--ui-text-tertiary)}
.rc dd{margin:0;min-width:0;overflow-wrap:anywhere}
.rc ul.rc-list{margin:4px 0 0;padding-left:18px;overflow-wrap:anywhere}
.rc ul.rc-list li{margin:2px 0}
.rc .rc-now{font-size:14px;margin:0 0 10px}
.rc .rc-in-force{margin:0 0 6px;font-weight:600}
.rc .rc-slider-label{display:block;margin:4px 0 2px;color:var(--ui-text-secondary)}
.rc .rc-unsaved{margin:10px 0 0;padding:6px 10px;border-left:3px solid var(--ui-warning);color:var(--ui-text-primary)}
.rc .rc-strip{display:flex;flex-wrap:wrap;gap:3px;align-items:stretch;margin:6px 0}
.rc .rc-strip-label{width:72px;font-weight:600;align-self:center}
.rc .rc-cell{display:flex;flex-direction:column;align-items:center;min-width:44px;border:1px solid var(--ui-stroke-tertiary);border-radius:6px;padding:2px;font-size:11px}
.rc .rc-cell[data-level=outside]{opacity:.35}
.rc .rc-cell[data-level=max]{border-color:var(--ui-accent);color:var(--ui-accent)}
.rc .rc-cell[data-level=off]{border-style:dashed;color:var(--ui-text-tertiary)}
.rc .rc-cell[data-mixed=true]{border-color:var(--ui-warning)}
.rc .rc-cell-h{color:var(--ui-text-tertiary)}
.rc .rc-cell-b button{padding:0 5px;margin:0 1px;font-size:11px}
.rc details.rc-adv>summary{cursor:pointer;font-weight:600}
.rc-tabs{display:flex;flex-wrap:wrap;gap:4px;max-width:880px;margin:0 auto;padding:12px 20px 0;border-bottom:1px solid var(--ui-stroke-secondary);font-size:13px}
.rc-tabs button{border:1px solid transparent;border-bottom:none;border-radius:8px 8px 0 0;background:transparent;color:var(--ui-text-secondary);padding:4px 12px;cursor:pointer}
.rc-tabs button[aria-selected=true]{border-color:var(--ui-stroke-secondary);color:var(--ui-text-primary);background:var(--ui-bg-card);font-weight:600}
.rc-tabs button:focus-visible{outline:2px solid var(--ui-accent)}
.rc-tabs .rc-badge{margin-left:6px;border-radius:999px;padding:0 6px;font-size:11px;border:1px solid var(--ui-danger);color:var(--ui-danger)}
.rc-tabs .rc-v5-off{color:var(--ui-text-tertiary);font-size:12px;align-self:center;margin-left:auto}
.rc .rc-form{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 10px;align-items:center;margin:8px 0}
.rc .rc-form input,.rc .rc-form select,.rc textarea{min-width:0;width:100%;box-sizing:border-box;background:var(--ui-bg-input);color:var(--ui-text-primary);border:1px solid var(--ui-stroke-secondary);border-radius:6px;padding:4px 6px;font:inherit}
.rc textarea{min-height:220px}
.rc pre.rc-notes{white-space:pre-wrap;overflow-wrap:anywhere;max-height:320px;overflow:auto;border:1px solid var(--ui-stroke-tertiary);border-radius:6px;padding:8px;font-size:12px}
.rc .rc-goal{display:block;width:100%;text-align:left;background:transparent;border:1px solid var(--ui-stroke-tertiary);border-radius:8px;padding:8px 10px;margin:6px 0;color:var(--ui-text-primary);cursor:pointer}
.rc .rc-goal[data-open=true]{border-color:var(--ui-accent)}
.rc .rc-job[data-red=true]{color:var(--ui-danger)}
.rc table.rc-table{border-collapse:collapse;width:100%;font-size:12px}
.rc table.rc-table td,.rc table.rc-table th{text-align:left;padding:3px 6px;border-bottom:1px solid var(--ui-stroke-tertiary)}

/* Quiet wayfinding. Text follows the host ink even when a skin has pale accents. */
.rc-shell{container:rcpane / inline-size;--rc-blue:var(--ui-blue,var(--ui-accent));--rc-green:var(--ui-green,var(--ui-success));--rc-amber:var(--ui-orange,var(--ui-warning));--rc-plum:var(--ui-purple,var(--ui-accent));--rc-red:var(--ui-red,var(--ui-danger));--rc-hue:var(--rc-blue);overflow-wrap:anywhere}
.rc-shell [data-section=goals],.rc-shell[data-view=goals]{--rc-hue:var(--rc-green)}
.rc-shell [data-section=ideas],.rc-shell[data-view=ideas]{--rc-hue:var(--rc-amber)}
.rc-shell [data-section=steering],.rc-shell[data-view=steering]{--rc-hue:var(--rc-plum)}
.rc-shell [data-section=activity],.rc-shell[data-view=activity]{--rc-hue:var(--ui-cyan,var(--ui-accent))}
.rc-shell [data-section=today]{--rc-hue:var(--rc-blue)}
.rc-shell .rc-tabs{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);border:none;gap:4px;padding:14px 20px 0}
.rc-shell .rc-tabs button{display:flex;position:relative;align-items:center;justify-content:center;gap:7px;font:inherit;font-size:14px;min-height:44px;padding:6px 2px;border:0;border-radius:9px;font-weight:500;color:var(--ui-text-secondary)}
.rc-shell .rc-icon{flex:none;color:color-mix(in srgb,var(--rc-hue) 80%,var(--ui-text-primary))}
.rc-shell .rc-tabs button:hover,.rc-shell .rc button:not(:disabled):hover{background-color:color-mix(in srgb,var(--rc-hue) 7%,transparent);color:var(--ui-text-primary)}
.rc-shell .rc-tabs button[aria-selected=true]{font-weight:650;background:color-mix(in srgb,var(--rc-hue) 13%,transparent);color:var(--ui-text-primary);box-shadow:inset 0 -2px color-mix(in srgb,var(--rc-hue) 80%,var(--ui-text-primary))}
.rc-shell .rc-tabs .rc-badge{display:inline-grid;place-items:center;min-width:17px;height:17px;padding:0 4px;margin:0;background:color-mix(in srgb,var(--rc-red) 15%,transparent);border:none;font-weight:650;color:color-mix(in srgb,var(--rc-red) 45%,var(--ui-text-primary))}
.rc-shell .rc{font-size:14px;line-height:1.48}
.rc-shell .rc h1{font-size:20px;letter-spacing:-.025em}
.rc-shell .rc h2{font-size:16px;line-height:1.35;letter-spacing:-.012em}
.rc-shell .rc .rc-head{margin-bottom:14px;gap:10px}
.rc-shell .rc-head>.rc-chip:first-of-type{border:none;margin-left:auto;padding-right:0;color:var(--ui-text-secondary)}
.rc-shell .rc-card{border-radius:12px;padding:16px 18px}
.rc-shell .rc-card>h2:first-child{display:flex;align-items:center;gap:9px}
.rc-shell .rc-card>h2:first-child:before{content:'';width:4px;height:16px;flex:none;background:var(--rc-hue);border-radius:3px}
.rc-shell .rc-card[aria-label='When is Ruby on']{--rc-hue:var(--rc-plum)}
.rc-shell .rc-card[aria-label='Just for now']{--rc-hue:var(--rc-amber)}
.rc-shell .rc-card[aria-label='How closely']{background:color-mix(in srgb,var(--rc-blue) 4%,var(--ui-bg-card))}
.rc-shell .rc .rc-note{border-color:var(--rc-hue);background:color-mix(in srgb,var(--rc-hue) 5%,transparent);border-radius:0 7px 7px 0;margin:6px 0;padding:9px 12px}
.rc-shell .rc .rc-muted{font-size:13px;line-height:1.5}
.rc-shell .rc .rc-chip[data-tone],.rc-shell .rc-state{--ink:var(--ui-text-secondary);display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:550;padding:3px 9px;border:0;border-radius:7px;background:color-mix(in srgb,var(--ink) 12%,transparent);color:color-mix(in srgb,var(--ink) 38%,var(--ui-text-primary))}
.rc-shell .rc [data-tone=ok]:is(.rc-chip,.rc-state){--ink:var(--rc-green)}
.rc-shell .rc [data-tone=warn]:is(.rc-chip,.rc-state){--ink:var(--rc-amber)}
.rc-shell .rc [data-tone=bad]:is(.rc-chip,.rc-state){--ink:var(--rc-red)}
.rc-shell .rc .rc-goal{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:12px;border-radius:10px;margin:10px 0 0;padding:12px;background:var(--ui-bg-editor);--rc-hue:var(--rc-blue)}
.rc-shell .rc-goal[data-category=health]{--rc-hue:var(--rc-green)}
.rc-shell .rc-goal[data-category=interests]{--rc-hue:var(--rc-plum)}
.rc-shell .rc .rc-goal[data-open=true]{border-color:var(--rc-hue);background:color-mix(in srgb,var(--rc-hue) 8%,transparent)}
.rc-shell .rc-mark{display:grid;place-items:center;width:36px;height:36px;border-radius:10px;background:color-mix(in srgb,var(--rc-hue) 12%,transparent)}
.rc-shell .rc-goal .rc-row{justify-content:space-between;margin:0 0 4px;gap:5px}
.rc-shell .rc-goal strong{font-size:15px;font-weight:620}
.rc-shell .rc .rc-form{gap:10px 14px}
.rc-shell .rc-form input,.rc-shell .rc-form select{min-height:34px}
.rc-shell .rc button[data-kind=primary],.rc-shell .rc-idea button{color:color-mix(in srgb,var(--rc-hue) 35%,var(--ui-text-primary));border-color:color-mix(in srgb,var(--rc-hue) 38%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue) 9%,transparent)}
.rc-shell .rc-idea{display:flex;flex-direction:column;gap:6px}
.rc-shell .rc-idea p,.rc-shell .rc-idea>h2{margin:0}
.rc-shell .rc-idea summary{cursor:pointer;font-size:13px;font-weight:550;color:var(--ui-text-secondary);padding:5px 0;list-style:revert}
.rc-shell .rc-idea summary:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc-shell .rc-idea details{margin:0 0 8px}.rc-shell .rc-idea details p{margin:6px 0}
.rc-shell .rc .rc-form input,.rc-shell .rc .rc-form select,.rc-shell .rc textarea{background:var(--ui-bg-editor);padding:7px 9px;color:var(--ui-text-primary)}
.rc-shell .rc :is(input,textarea)::placeholder{color:var(--ui-text-secondary);opacity:1}
.rc-shell .rc-tabs .rc-badge{color:var(--ui-text-primary);background:color-mix(in srgb,var(--rc-red) 24%,transparent)}
.rc-shell .rc-tabs .rc-badge[data-tone=ok]{background:color-mix(in srgb,var(--rc-green) 24%,transparent)}
.rc-shell .rc-idea>button{align-self:start;margin-top:auto}
.rc-shell .rc-idea>p:last-of-type{margin-bottom:6px}
.rc-shell .rc .rc-job[data-red=true]{color:var(--ui-text-primary);background:color-mix(in srgb,var(--rc-red) 5%,transparent)}
.rc-shell .rc table.rc-table td{padding:10px 6px;font-size:13px;font-variant-numeric:tabular-nums}
.rc-shell .rc table.rc-table td:first-child{font-weight:600}
.rc-shell :is(button,input,textarea,select):focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
@container rcpane (min-width:720px){.rc-shell[data-view=ideas] .rc-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
/* Ideas engine v1: calm amber, host ink for text; tints only. */
.rc-shell .rc-ideas{align-items:start}
.rc-shell .rc-ideas>.rc-card{background:color-mix(in srgb,var(--rc-hue) 3%,var(--ui-bg-editor));border-color:color-mix(in srgb,var(--rc-hue) 14%,var(--ui-stroke-secondary))}
.rc-shell .rc-ideas>.rc-section-title{margin:10px 0 -2px;font-size:13px;font-weight:600;letter-spacing:.01em;color:var(--ui-text-secondary)}
.rc-shell .rc-ideas>.rc-ideas-hero{background:color-mix(in srgb,var(--rc-hue) 10%,var(--ui-bg-editor));border-color:color-mix(in srgb,var(--rc-hue) 26%,var(--ui-stroke-secondary));padding:20px 22px}
.rc-shell .rc .rc-ideas-hero>h2:first-child{font-size:19px;letter-spacing:-.02em;margin-bottom:6px}
.rc-shell .rc .rc-ideas-hero>h2:first-child:before{height:20px}
.rc-shell .rc-ideas-hero p{margin:0;max-width:62ch}
.rc-shell .rc-cap{margin:2px 0;padding:8px 10px;border-radius:8px;background:color-mix(in srgb,var(--rc-hue) 8%,var(--ui-bg-editor));color:var(--ui-text-primary);font-size:13px}
.rc-shell .rc-cap strong{font-weight:600}
.rc-shell .rc-routine{display:flex;flex-direction:column;gap:8px}
.rc-shell .rc-ideas>.rc-routine[data-enabled=false]{background:var(--ui-bg-editor);border-style:dashed}
.rc-shell .rc-routine-top{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:10px}
.rc-shell .rc-routine-id h3{margin:0;font-size:15px;font-weight:620}
.rc-shell .rc-routine-id p{margin:0}
.rc-shell .rc-routine[data-enabled=false] .rc-mark{filter:grayscale(1);opacity:.7}
.rc-shell .rc-sched{margin:0;font-weight:600;font-variant-numeric:tabular-nums;color:var(--ui-text-primary)}
.rc-shell .rc-quote{margin:0;padding:2px 0 2px 10px;border-left:2px solid var(--ui-stroke-secondary);color:var(--ui-text-secondary);white-space:pre-wrap}
.rc-shell .rc-result{border-radius:9px;padding:9px 12px;background:var(--ui-bg-editor);border:1px solid color-mix(in srgb,var(--rc-hue) 18%,var(--ui-stroke-tertiary))}
.rc-shell .rc-result p{margin:0}
.rc-shell .rc-result-head{font-size:12px;font-weight:600;color:var(--ui-text-secondary);margin-bottom:3px!important}
.rc-shell .rc-result-body{white-space:pre-wrap;max-height:180px;overflow:auto}
.rc-shell .rc-actions{margin:2px 0 0}
.rc-shell .rc-routine-form{display:flex;flex-direction:column;gap:6px;margin-top:4px}
.rc-shell .rc-routine-form p{margin:0}
.rc-shell .rc textarea.rc-short{min-height:64px;resize:vertical}
.rc-shell .rc-days{margin:0;flex-wrap:nowrap}.rc-shell .rc-days select{flex:1 1 0}
.rc-shell .rc-review{display:flex;flex-direction:column;gap:6px;margin-top:4px;padding:12px 14px;border-radius:10px;border:1px solid color-mix(in srgb,var(--rc-hue) 45%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue) 8%,var(--ui-bg-editor))}
.rc-shell .rc-review:focus{outline:none}.rc-shell .rc-review:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc-shell .rc-review p,.rc-shell .rc-review ul{margin:0}
.rc-shell .rc-review-head{font-weight:650;font-size:14px}
.rc-shell .rc-review .rc-sched{display:inline-block;align-self:start;padding:3px 9px;border-radius:7px;background:color-mix(in srgb,var(--rc-hue) 16%,transparent)}
.rc-shell .rc-review button[data-kind=primary]{font-weight:650}
.rc-shell .rc button[data-kind=danger]{color:color-mix(in srgb,var(--rc-red) 55%,var(--ui-text-primary));border-color:color-mix(in srgb,var(--rc-red) 40%,var(--ui-stroke-secondary))}
.rc-shell .rc-chat-only .rc-chat-idea{padding:8px 0;border-top:1px solid var(--ui-stroke-tertiary);display:flex;flex-direction:column;gap:4px;align-items:start}
.rc-shell .rc-chat-only .rc-chat-idea .rc-row{margin:0;gap:4px 10px}
.rc-shell .rc-chat-only .rc-note{margin:2px 0 0;align-self:stretch}
@container rcpane (max-width:610px){
.rc-shell .rc-tabs{padding:8px 6px 0;gap:2px}.rc-shell .rc-tabs button{flex-direction:column;gap:4px;min-height:56px;font-size:12px}
.rc-shell .rc-tabs .rc-badge{position:absolute;top:1px;right:1px;font-size:10px}
.rc-shell .rc{padding:16px 12px 92px}.rc-shell .rc-card{padding:13px}.rc-shell .rc .rc-goal{align-items:start;gap:9px;padding:10px}.rc-shell .rc-mark{width:28px;height:28px}
.rc-shell .rc .rc-form{grid-template-columns:minmax(0,1fr);gap:5px}.rc-shell .rc .rc-form label{margin-top:4px}
.rc-shell .rc table:has(.rc-job) tr{display:grid;grid-template-columns:1fr 1fr;align-items:center;border-bottom:1px solid var(--ui-stroke-secondary);padding:6px 0}
.rc-shell .rc table:has(.rc-job) td{border:0;padding:4px;font-size:12px}.rc-shell .rc table:has(.rc-job) td:nth-child(2){text-align:right}
.rc-shell .rc-ideas>.rc-ideas-hero{padding:15px 14px}.rc-shell .rc .rc-ideas-hero>h2:first-child{font-size:17px}
.rc-shell .rc-review{padding:10px}.rc-shell .rc-review .rc-row>button,.rc-shell .rc-routine-form .rc-row>button{flex:1 1 100%;min-height:40px}
.rc-shell .rc-actions>button{flex:1 1 0;min-height:36px}}
@media(forced-colors:active){.rc-shell [aria-selected=true]{outline:2px solid Highlight}.rc-shell .rc-icon{color:ButtonText}}
`

// ---------- pure helpers (exported for tests) ----------

export function parseRestError(err) {
  const m = /^(\d{3}):\s*(\{.*\})\s*$/s.exec(String((err && err.message) || err || ''))
  if (!m) return { status: 0, code: 'unreachable' }
  try {
    const body = JSON.parse(m[2])
    return { status: Number(m[1]), code: body.code || body.detail || 'error', ...body }
  } catch {
    return { status: Number(m[1]), code: 'error' }
  }
}

export function valueText(desc, level) {
  const c = desc.checks[level]
  const n = desc.nudges[level]
  return `${LABEL[level]}: checks every ${c.weekday} min on weekdays, at most ${n.weekday} texts per weekday, ${n.hour} per hour`
}

export const isV2 = (desc) => !!(desc && (desc.schema === SCHEMA_V2 || desc.schema === SCHEMA_V3) && desc.support_budget && desc.support_budget.nudges)
export const isV3 = (desc) => !!(isV2(desc) && desc.schema === SCHEMA_V3 && desc.support_schedule && Array.isArray(desc.support_schedule.allowed))

const HHMM = /^([01]\d|2[0-3]):([0-5]\d)$/
const hm = (v) => { const m = HHMM.exec(String(v)); return m ? Number(m[1]) * 60 + Number(m[2]) : null }
// Ruby's own rule for daily Max hours (support_budget.validate_schedule), only to explain before sending; Ruby
// re-checks at preview and save. null = fine.
export function scheduleProblem(start, end, desc) {
  const a = (desc && desc.support_schedule && desc.support_schedule.allowed) || ['08:00', '22:00']
  const s = hm(start), e = hm(end), lo = hm(a[0]), hi = hm(a[1])
  if (s === null || e === null) return 'Choose a start and an end time.'
  if (s < lo || e > hi) return `Max support hours must stay between ${a[0]} and ${a[1]}; quiet hours (${a[1]}\u2013${a[0]}) never change.`
  if (e - s < 15) return 'The start must be before the end, at least 15 min apart.'
  return null
}

// "08:00" wall time of an ISO instant in Ruby's bands timezone (never the device zone), with today / tomorrow / weekday.
export function wallText(iso, tz, nowMs = Date.now()) {
  const f = zoneFormatter(tz)
  const ms = Date.parse(iso)
  if (!f || !Number.isFinite(ms)) return '\u2014'
  const w = wallAt(f, ms)
  const today = wallAt(f, nowMs)
  const tomorrow = wallAt(f, Date.UTC(today.y, today.mo - 1, today.d) + 36 * 3600000)
  const hh = String(Math.floor(w.dayMs / 3600000)).padStart(2, '0')
  const mm = String(Math.floor((w.dayMs % 3600000) / 60000)).padStart(2, '0')
  const day = w.date === today.date ? 'today' : w.date === tomorrow.date ? 'tomorrow'
    : new Date(ms).toLocaleDateString('en-US', { timeZone: tz, weekday: 'short' })
  return { time: `${hh}:${mm}`, day }
}

// The headline for daily Max hours from Ruby's status (support_budget.schedule), never from the draft.
export function scheduleNowText(st, tz, nowMs = Date.now()) {
  const sc = st && st.support_budget && st.support_budget.schedule
  if (!sc || typeof sc !== 'object') return 'Max support hours: off.'
  const until = sc.until ? wallText(sc.until, tz, nowMs) : null
  const next = sc.next_start ? wallText(sc.next_start, tz, nowMs) : null
  const nextT = next && next.time ? `next starts ${next.time}${next.day === 'today' ? '' : ` ${next.day}`}` : 'next start unknown'
  switch (sc.state) {
    case 'active': return until && until.time ? `Max on now until ${until.time}.` : 'Max on now.'
    case 'off_hours': return `Max off now \u2014 ${nextT}.`
    case 'held': return `Max paused while Ruby is paused or held \u2014 resumes inside today\u2019s hours when the hold ends; ${nextT}.`
    case 'stopped': return `Max off for the rest of today (Stop) \u2014 ${nextT}.`
    case 'superseded': return `Max not in use while a temporary change is active \u2014 ${nextT}.`
    default: return `Unknown (${String(sc.state)}) \u2014 treat Max support hours as not confirmed.`
  }
}

// Wall clock in a named zone, from Intl only (never the client's own offset). Formatters are cached per zone; an
// invalid or missing zone gives null so callers refuse instead of silently using the client's zone.
const ZONE_FMT = new Map()
function zoneFormatter(tz) {
  if (typeof tz !== 'string' || !tz) return null
  if (!ZONE_FMT.has(tz)) {
    if (ZONE_FMT.size > 16) ZONE_FMT.clear()
    let f = null
    try {
      f = new Intl.DateTimeFormat('en-US', { timeZone: tz, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', second: '2-digit' })
    } catch (_) { f = null }
    ZONE_FMT.set(tz, f)
  }
  return ZONE_FMT.get(tz)
}
function wallAt(f, ms) {
  const p = {}
  for (const x of f.formatToParts(new Date(ms))) p[x.type] = x.value
  const frac = ((ms % 1000) + 1000) % 1000
  const y = Number(p.year), mo = Number(p.month), d = Number(p.day)
  const dayMs = ((Number(p.hour) % 24) * 3600 + Number(p.minute) * 60 + Number(p.second)) * 1000 + frac
  return { y, mo, d, date: `${y}-${mo}-${d}`, dayMs, offset: Date.UTC(y, mo - 1, d) + dayMs - ms }
}
// The single instant at which the zone's wall clock reads <date> hh:mm, using the offset in force AT that instant
// (not now). Returns { ms } or { error: 'nonexistent' | 'ambiguous' } (DST gap / repeated hour): never a guess.
function instantAtWall(f, w, minuteOfDay) {
  const W = Date.UTC(w.y, w.mo - 1, w.d) + minuteOfDay * 60000
  const offsets = new Set([-36, -15, 0, 15, 36].map((h) => wallAt(f, W + h * 3600000).offset))
  const hits = [...new Set([...offsets].map((o) => W - o))].filter((t) => {
    const x = wallAt(f, t)
    return x.date === w.date && x.dayMs === minuteOfDay * 60000
  })
  if (hits.length === 1) return { ms: hits[0] }
  return { error: hits.length ? 'ambiguous' : 'nonexistent' }
}

// Durations a boost may have right now, with Ruby's own rule (support_budget.validate/check_save): 15 min-8 h of real
// time, ending on the same local date in the bands timezone at a wall time no later than quiet_start (22:00). "Until
// 22:00" is the instant 22:00 occurs today in that zone; on a day where it does not occur, or occurs twice, it is not
// offered. Ruby re-checks all of this at save; this only avoids offering or sending refusable choices.
export function boostOptions(desc, nowMs) {
  const sb = desc.support_budget
  const dm = sb.duration_minutes
  const qs = sb.quiet_start || '22:00'
  const tz = desc.bands_timezone
  const f = zoneFormatter(tz)
  const qm = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(qs)
  const label = (n) => (n < 60 ? `${n} min` : `${n / 60} hour${n === 60 ? '' : 's'}`)
  const fixed = BOOST_MINUTES.filter((n) => n >= dm.min && n <= dm.max)
  const refuse = (why) => ({
    available: false, remainingMs: null, why,
    options: [...fixed.map((n) => ({ value: String(n), minutes: n, ok: false, label: label(n) })),
      { value: 'eod', minutes: 0, ok: false, label: `Until ${qs} today` }],
    expiresFor: () => null
  })
  if (!f) return refuse(`Max support cannot be offered: Ruby\u2019s timezone \u201c${String(tz)}\u201d is not a valid time zone here (invalid_timezone).`)
  if (!qm) return refuse(`Max support cannot be offered: Ruby\u2019s end-of-day time \u201c${String(qs)}\u201d is not a valid HH:MM time (invalid_quiet_start).`)
  if (!Number.isFinite(nowMs)) return refuse('Max support cannot be offered: the current time is unknown (invalid_clock).')
  const quietMin = Number(qm[1]) * 60 + Number(qm[2])
  const today = wallAt(f, nowMs)
  const endsInWindow = (end) => { const w = wallAt(f, end); return w.date === today.date && w.dayMs <= quietMin * 60000 }
  const inRange = (ms) => ms >= dm.min * 60000 && ms <= dm.max * 60000
  const options = fixed.map((n) => ({ value: String(n), minutes: n, ok: endsInWindow(nowMs + n * 60000), label: label(n) }))
  const target = instantAtWall(f, today, quietMin)
  const remainingMs = target.error ? null : target.ms - nowMs
  const eodOk = remainingMs !== null && inRange(remainingMs)
  const note = target.error === 'nonexistent' ? ` (${qs} does not occur today in ${tz})`
    : target.error === 'ambiguous' ? ` (${qs} occurs twice today in ${tz})`
      : remainingMs > dm.max * 60000 ? ` (over ${dm.max / 60} h away)` : ''
  options.push({ value: 'eod', minutes: remainingMs === null ? 0 : Math.max(0, Math.floor(remainingMs / 60000)), ok: eodOk,
    label: `Until ${qs} today${note}` })
  const available = options.some((o) => o.ok)
  return {
    available, options, remainingMs,
    why: available ? null : `Max support must end by ${qs} (${tz}) and last at least ${dm.min} min, so it is not available again today.`,
    // Only a choice that is valid now has an expiry; anything else is refused (null), never sent.
    expiresFor: (v) => {
      const o = options.find((x) => x.value === v)
      if (!o || !o.ok) return null
      return v === 'eod' ? target.ms : nowMs + o.minutes * 60000
    }
  }
}

function boostInWindow(status) {
  const s = status && status.settings
  const sb = status && status.support_budget
  if (!s || !s.support_boost || !sb || !['active', 'held', 'superseded'].includes(sb.state)) return null
  const now = Date.parse(status.now) || Date.now()
  return Date.parse(s.support_boost.expires_at) > now ? { ...s.support_boost } : null
}

export function draftFrom(status, desc) {
  const s = status && status.settings
  const dnd = (s && s.dnd) || desc.dnd_default
  return {
    support: { ...((s && s.support) || desc.support_default) },
    customize: !!(s && s.support && s.support.preset === 'custom'),
    override: s && s.override && status.override && status.override.active ? { ...s.override } : null,
    overrideLevel: '',
    overrideDuration: '60',
    dnd: {
      enabled: !!dnd.enabled,
      timezone: dnd.timezone || desc.dnd_default.timezone,
      weekdayOn: dnd.weekday !== null || !s,
      weekday: { ...(dnd.weekday || DEFAULT_WINDOWS.weekday) },
      weekendOn: dnd.weekend !== null || !s,
      weekend: { ...(dnd.weekend || DEFAULT_WINDOWS.weekend) }
    },
    busy_suppression: !!(s && s.busy_suppression),
    follow_through: { ...desc.follow_defaults, ...((s && s.follow_through) || {}) },
    // v2 only: a saved boost still in its window is carried unchanged; a new one needs the explicit opt-in.
    boost: isV2(desc) ? boostInWindow(status) : null,
    boostOn: false,
    boostDuration: '60',
    // v3 only: daily Max support hours (default 08:00-22:00 until the user saves other hours).
    scheduleOn: !!(isV3(desc) && s && s.support_schedule),
    schedule: {
      start: (s && s.support_schedule && s.support_schedule.start) || (isV3(desc) && desc.support_schedule.default && desc.support_schedule.default.start) || '08:00',
      end: (s && s.support_schedule && s.support_schedule.end) || (isV3(desc) && desc.support_schedule.default && desc.support_schedule.default.end) || '22:00'
    }
  }
}

function overrideFromDraft(d, nowMs) {
  if (d.overrideLevel) {
    let end
    if (d.overrideDuration === 'eod') {
      const t = new Date(nowMs)
      t.setHours(22, 0, 0, 0)
      end = t.getTime()
    } else {
      end = nowMs + Number(d.overrideDuration) * 60000
    }
    return { level: d.overrideLevel, set_at: new Date(nowMs).toISOString(), expires_at: new Date(end).toISOString() }
  }
  return d.override ? { ...d.override } : null
}

export function settingsFromDraft(d, nowMs = Date.now(), desc = null) {
  let boost = null
  if (desc && isV2(desc)) {
    if (d.boostOn) {
      const opts = boostOptions(desc, nowMs)
      const exp = opts.expiresFor(d.boostDuration)
      if (exp === null) {
        const err = new Error('boost_window_unavailable')
        err.code = 'boost_window_unavailable'
        err.why = opts.why
        throw err
      }
      boost = { level: 'max', set_at: new Date(nowMs).toISOString(), expires_at: new Date(exp).toISOString() }
    } else if (d.boost) boost = { ...d.boost }
  }
  const schedule = desc && isV3(desc) && d.scheduleOn
    ? { level: 'max', start: String(d.schedule.start), end: String(d.schedule.end) } : null
  // Without daily hours the document is v2 with a boost, else an exact ruby-controls/v1 document (v1 digest, v1
  // rollback). Daily hours make it v3 (which also carries any boost).
  const out = {
    schema: schedule ? SCHEMA_V3 : boost ? SCHEMA_V2 : SCHEMA,
    profile: TARGET,
    support: { ...d.support },
    override: boost ? null : overrideFromDraft(d, nowMs),
    dnd: {
      enabled: d.dnd.enabled,
      timezone: d.dnd.timezone,
      weekday: d.dnd.weekdayOn ? { ...d.dnd.weekday } : null,
      weekend: d.dnd.weekendOn ? { ...d.dnd.weekend } : null
    },
    busy_suppression: d.busy_suppression,
    follow_through: { ...d.follow_through }
  }
  if (boost || schedule) out.support_boost = boost
  if (schedule) out.support_schedule = schedule
  return out
}

function fmtTime(iso) {
  if (!iso) return '\u2014'
  const t = new Date(iso)
  if (Number.isNaN(t.getTime())) return '\u2014'
  return t.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
}

function errText(code, desc) {
  return CODE_TEXT[code] ? CODE_TEXT[code](desc) : code
}

function backTo(sb) {
  const r = sb && sb.restores_to
  if (!r || !r.nudges) return 'back to your saved setting'
  return `back to ${LABEL[r.nudges_level] || r.nudges_level} (${r.nudges.weekday} per weekday, ${r.nudges.weekend} per weekend day, ${r.nudges.hour} per hour)`
}

// The settings revision a preview is based on (same rule as review()).
const settingsRevision = (st) => (typeof st.revision === 'number' ? st.revision : (st.settings ? st.settings.revision : 0))

// Current budget is independent of effective.json (the last tick's historical acknowledgement).
// Never fill an absent/invalid runtime budget with describe defaults or stale tick values.
function currentBudget(st) {
  const sb = st.support_budget
  const ef = sb && sb.effective
  const n = ef && ef.nudges
  if (!sb || sb.schema !== 'ruby-support-budget/v1' ||
      !['none', 'active', 'expired', 'held', 'stopped', 'superseded'].includes(sb.state) ||
      !ef || ef.active !== (sb.state === 'active') || !n ||
      !['weekday', 'weekend', 'hour', 'gap_min'].every((k) => Number.isInteger(n[k]) && n[k] >= 0)) return null
  return ef
}

// A boost Ruby reported as active whose end time has passed by this device's clock: the mounted response is stale.
// Ruby's next response decides what is in force; until then nothing is affirmed (no new policy is inferred here).
function boostPastExpiry(st, nowMs = Date.now()) {
  const sb = st && st.support_budget
  const end = sb && sb.state === 'active' ? Date.parse(sb.expires_at) : NaN
  return Number.isFinite(end) && end <= nowMs
}

// Counters are measured only when Ruby read its store: the native serializer marks anything else with a `state`
// discriminator (e.g. no_store) and zero-filled values, which must never read as known zero usage.
function countersText(c) {
  if (!c || typeof c !== 'object' || c.state !== undefined) {
    const why = c && typeof c === 'object' ? String(c.state) : 'not reported'
    return `Unknown (${why}) \u2014 Ruby could not read today\u2019s usage${c && c.day_cap != null ? `; limits ${c.day_cap} today \u00b7 ${c.hour_cap ?? '?'} this hour` : ''}`
  }
  return `${c.counted_today ?? 0} of ${c.day_cap ?? '?'} today \u00b7 ${c.counted_hour ?? 0} of ${c.hour_cap ?? '?'} this hour`
}

// Ruby resolves the saved policy on every budget check, including before the first tick acknowledgement.
// Anything unrecognised is "unknown", never "none".
export function boostStateText(st, nowMs = Date.now()) {
  const sb = st.support_budget
  if (!sb || typeof sb !== 'object') return 'Unavailable \u2014 Ruby did not report the support budget.'
  if (!currentBudget(st)) return `Unknown (${String(sb.state)}) \u2014 Ruby did not report a valid current budget.`
  switch (sb.state) {
    case 'none': return 'No temporary Max support is saved.'
    case 'active': return boostPastExpiry(st, nowMs)
      ? `Ended at ${fmtTime(sb.expires_at)} by this device\u2019s clock \u2014 waiting for Ruby to confirm it is ${backTo(sb)}.`
      : `In effect until ${fmtTime(sb.expires_at)}; then ${backTo(sb)}.`
    case 'held': return `Suspended while Ruby is paused or held; resumes only if the hold ends before ${fmtTime(sb.expires_at)}.`
    case 'stopped': return `Ended by Stop at ${fmtTime(sb.restored_at)}; ${backTo(sb)}.`
    case 'expired': return `Ended at ${fmtTime(sb.restored_at)}; ${backTo(sb)}.`
    case 'superseded': return 'Not in use while a temporary change is active.'
    default: return `Unknown (${String(sb.state)}) \u2014 treat Max support as not confirmed.`
  }
}

// Read-only behaviour view (contract v2 §5). Missing, invalid or failed providers are unknown with Ruby's code. A
// view Ruby reported without a code is a valid provider: a section it did not report is "not_reported"; an unknown
// next check-in whose open promises are ALL deferred with no send time is known — nothing is scheduled — and shows
// "No check-in scheduled" (with the deferred rows). Anything inconsistent stays invalid_provider.
function behaviorView(st) {
  const b = st.behavior && st.behavior.schema === 'ruby-controls-behavior/v1' ? st.behavior : null
  const code = (b && (b.code || 'not_reported')) || (st.behavior ? 'invalid_provider' : 'not_reported')
  const unknown = `Unknown (${code})`
  const nc = b && b.next_checkin
  const nstate = st.next_checkin_state || (nc && nc.state)
  const p = b && b.promises
  const promises = p && p.state === 'ok' && Array.isArray(p.items) ? p : null
  const s = b && b.suppression
  const supp = s && s.state === 'ok' && Array.isArray(s.last) ? s : null
  let next = unknown
  if (nstate === 'scheduled' && (st.next_checkin || (nc && nc.at))) {
    next = `${fmtTime(st.next_checkin || nc.at)} \u00b7 ${KIND_LABEL[nc && nc.kind] || 'check-in'}`
  } else if (nstate === 'none') next = 'None agreed'
  else if (b && !b.code && nstate === 'unknown' && p && p.state !== 'unknown') {
    const allDeferred = promises && promises.items.length > 0 &&
      promises.items.every((it) => it && it.state === 'deferred' && it.will_send_at === null)
    next = allDeferred ? 'No check-in scheduled' : 'Unknown (invalid_provider)'
  } else if (b && !b.code && nstate !== 'unknown') next = 'Unknown (invalid_provider)'
  return { next, unknown, promises, supp }
}

function zones(current) {
  let list = []
  try {
    list = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
  } catch {
    list = []
  }
  const set = new Set(list.length ? list : ['UTC', 'America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles', 'Europe/London'])
  if (current) set.add(current)
  return [...set].sort()
}

// ---------- page ----------

export function ControlsPage({ ctx }) {
  const profile = useValue(host.state.profile)
  const viewport = useValue(host.state.viewport)
  const [view, setView] = useState({ phase: 'loading' })
  const [draft, setDraft] = useState(null)
  const [dirty, setDirty] = useState(false)
  const [confirm, setConfirm] = useState(null)
  const [pendingAction, setPendingAction] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [conflict, setConflict] = useState(null)
  const seqs = useRef({ read: 0, write: 0 })
  const dirtyRef = useRef(false)
  dirtyRef.current = dirty

  const epoch = () => (typeof gatewayActivationEpoch === 'function' ? gatewayActivationEpoch() : 0)
  const ticket = (kind) => ({ kind, seq: ++seqs.current[kind], profile: host.state.profile.get(), epoch: epoch() })
  const alive = (t) => seqs.current[t.kind] === t.seq && host.state.profile.get() === t.profile && epoch() === t.epoch

  const load = useCallback(async (resetDraft = false) => {
    if (host.state.profile.get() !== TARGET) return
    const t = ticket('read')
    try {
      const r = await ctx.rest('/state')
      if (!alive(t)) return
      if (!r.scope || r.scope.state !== 'ruby') return setView({ phase: 'scope', scope: r.scope || {} })
      if (!r.describe || !r.status) return setView({ phase: 'ruby_error', code: (r.ruby && r.ruby.code) || 'ruby_unavailable' })
      setView({ phase: 'ready', describe: r.describe, status: r.status })
      // The "waiting" note is retired once Ruby's own acknowledgement covers that revision (the chip says Loaded).
      const ack = r.status.loaded && r.status.effective ? r.status.effective.revision : null
      setMsg((m) => (m && m.waitRev && typeof ack === 'number' && ack >= m.waitRev ? null : m))
      if (resetDraft || !dirtyRef.current) {
        setDraft(isV4(r.describe) ? { v4: true } : draftFrom(r.status, r.describe))
        setDirty(false)
      }
    } catch (err) {
      if (!alive(t)) return
      setView({ phase: 'error', error: parseRestError(err) })
    }
  }, [ctx])

  useEffect(() => {
    seqs.current.read += 1
    seqs.current.write += 1
    setConfirm(null)
    setPendingAction(null)
    setMsg(null)
    setConflict(null)
    setDraft(null)
    setDirty(false)
    setBusy(false)
    if (profile !== TARGET) {
      setView({ phase: 'not_ruby' })
      return undefined
    }
    setView({ phase: 'loading' })
    load(true)
    const stop = ctx.setInterval(() => load(false), POLL_MS)
    return () => { if (typeof stop === 'function') stop() }
  }, [profile, ctx, load])

  const edit = (fn) => {
    setDraft((d) => fn(structuredCloneSafe(d)))
    setDirty(true)
    setConfirm(null)
    setConflict(null)
  }

  // An open Confirm save is bound to the revision it was reviewed on: a poll that brings another one withdraws it.
  const curRev = view.phase === 'ready' && view.status ? settingsRevision(view.status) : null
  useEffect(() => {
    if (confirm && curRev !== null && curRev !== confirm.base_revision) {
      setConfirm(null)
      setMsg({ tone: 'warn', text: `Ruby\u2019s settings changed since you reviewed them (now rev ${curRev}). Nothing was saved; your draft is kept. Review again.` })
    }
  }, [curRev])

  const review = async () => {
    if (!draft || view.phase !== 'ready') return
    let settings
    try {
      settings = settingsFromDraft(draft, Date.now(), view.describe)
    } catch (err) {
      if (!err || err.code !== 'boost_window_unavailable') throw err
      setConfirm(null)
      setMsg({ tone: 'bad', text: `Not sent: the chosen Max support window is no longer available (boost_window_unavailable)${err.why ? ` \u2014 ${String(err.why).replace(/\.$/, '')}` : ''}. Choose again. Nothing was sent.` })
      return
    }
    const st = view.status
    const base = typeof st.revision === 'number' ? st.revision : (st.settings ? st.settings.revision : 0)
    const t = ticket('write')
    setBusy(true)
    setMsg(null)
    try {
      const pv = await ctx.rest('/preview', { method: 'POST', body: { target_profile: TARGET, base_revision: base, settings } })
      if (!alive(t)) return
      if (settings.support_boost) {
        const sb = pv.effects && pv.effects.support_budget
        if (!sb || !sb.nudges || sb.permissions_change !== false || sb.quiet_override !== false) {
          setMsg({ tone: 'bad', text: 'Ruby did not confirm the Max support numbers in its preview, so this cannot be saved. Nothing was saved.' })
          return
        }
      }
      if (settings.support_schedule) {
        const sc = pv.effects && pv.effects.support_schedule
        if (!sc || !sc.nudges || sc.permissions_change !== false || sc.quiet_override !== false ||
            sc.start !== settings.support_schedule.start || sc.end !== settings.support_schedule.end) {
          setMsg({ tone: 'bad', text: 'Ruby did not confirm the Max support hours in its preview, so this cannot be saved. Nothing was saved.' })
          return
        }
      }
      setConfirm({ ...pv, settings, base_revision: base, hadSchedule: !!(st.settings && st.settings.support_schedule) })
    } catch (err) {
      if (!alive(t)) return
      const x = parseRestError(err)
      setMsg({ tone: 'bad', text: `Not saved: ${errText(x.code, view.describe)}` })
    } finally {
      if (alive(t)) setBusy(false)
    }
  }

  const commit = async () => {
    if (!confirm) return
    const t = ticket('write')
    setBusy(true)
    try {
      const r = await ctx.rest('/commit', { method: 'POST', body: { target_profile: TARGET, intent: confirm.intent,
        base_revision: confirm.base_revision, digest: confirm.digest, settings: confirm.settings } })
      if (!alive(t)) return
      setConfirm(null)
      setDirty(false)
      setMsg({ tone: 'ok', waitRev: r.revision, text: isV2(view.describe)
        ? `Saved rev ${r.revision} \u2014 budget policy applies on save; waiting for Ruby's next tick acknowledgement. Current limits are reported below.`
        : `Saved rev ${r.revision} \u2014 waiting for Ruby to load it at its next check.` })
      await load(true)
    } catch (err) {
      if (!alive(t)) return
      const x = parseRestError(err)
      setConfirm(null)
      if (x.code === 'stale_revision') setConflict(x.current_revision)
      else setMsg({ tone: 'bad', text: `Not saved: ${errText(x.code, view.describe)}` })
    } finally {
      if (alive(t)) setBusy(false)
    }
  }

  const runControl = async (action) => {
    const t = ticket('write')
    setBusy(true)
    try {
      const it = await ctx.rest('/control/intent', { method: 'POST', body: { target_profile: TARGET, action } })
      if (!alive(t)) return
      const r = await ctx.rest('/control', { method: 'POST', body: { target_profile: TARGET, action, intent: it.intent } })
      if (!alive(t)) return
      const text = { hold_set: action === 'pause_1h' ? `Paused until ${fmtTime(r.expires_at)}.` : `Stopped until ${fmtTime(r.expires_at)}; pending asks cancelled.`,
        hold_kept: 'An operator hold is already on; nothing changed.', lifted: 'Resumed.', none: 'Ruby was not paused.',
        refused: 'Held by the operator \u2014 only rubyctl on the Mac can lift it.' }[r.outcome] || r.outcome
      setMsg({ tone: r.outcome === 'refused' || r.outcome === 'hold_kept' ? 'warn' : 'ok', text })
      setPendingAction(null)
      await load(false)
    } catch (err) {
      if (!alive(t)) return
      setMsg({ tone: 'bad', text: `Not done: ${errText(parseRestError(err).code, view.describe)}` })
    } finally {
      if (alive(t)) setBusy(false)
    }
  }

  const wide = viewport && typeof viewport.width === 'number' ? viewport.width >= 760 : true
  const shell = (...kids) => e('div', { className: 'rc', 'data-wide': String(wide), role: 'region', 'aria-label': 'Ruby Controls' },
    e('div', { className: 'rc-head' }, e('h1', null, 'Ruby Controls'), e('span', { className: 'rc-chip' }, `Profile: ${TARGET}`)), ...kids)

  if (view.phase === 'not_ruby') {
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'warn' },
      `This window is on the \u201c${profile}\u201d profile. Switch to the Ruby profile to change Ruby\u2019s controls. Nothing here can change another profile.`))
  }
  if (view.phase === 'loading' || (view.phase === 'ready' && !draft)) return shell(e('p', { className: 'rc-muted' }, 'Loading Ruby\u2019s controls\u2026'))
  if (view.phase === 'error') {
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'bad' },
      `The Ruby Controls backend is not available for this profile (${view.error.status || 'no answer'}: ${view.error.code}). It must be installed and enabled for the Ruby profile.`),
      e('button', { type: 'button', onClick: () => load(true) }, 'Retry'))
  }
  if (view.phase === 'scope') {
    const s = view.scope
    const text = s.state === 'not_ruby_profile' ? `This backend serves the \u201c${s.profile}\u201d profile. Switch to the Ruby profile to change Ruby\u2019s controls.`
      : s.state === 'ruby_not_installed' ? 'Ruby is not installed in this profile (no ruby_controls.py).' : `Refused: ${s.state}.`
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'warn' }, text))
  }
  if (view.phase === 'ruby_error') {
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'bad' }, `Ruby did not answer (${view.code}). Nothing was changed.`),
      e('button', { type: 'button', onClick: () => load(true) }, 'Retry'))
  }

  if (isV4(view.describe)) return shell(e(V4Board, { ctx, desc: view.describe, st: view.status, reload: load }))

  const desc = view.describe
  const st = view.status
  const stops = desc.dims
  const d = draft
  const eff = st.effective
  const saved = st.settings
  const hold = st.hold || { held: false }
  const disabled = busy

  const v2 = isV2(desc)
  // Header chips describe acknowledgement, not whether the current budget applies.
  const runtimeChip = hold.held
    ? (hold.by === 'operator' ? ['Held by the operator', 'bad']
      : [hold.command === 'stop_today' ? `Stopped until ${fmtTime(hold.expires_at)}` : `Paused until ${fmtTime(hold.expires_at)}`, 'warn'])
    : [`Running \u00b7 ${(st.permissions && st.permissions.mode && st.permissions.mode.mode) || 'mode unknown'}`, 'ok']
  let loadChip
  if (st.settings_state === 'invalid') loadChip = [`Settings unreadable (${st.settings_code}) \u2014 Ruby uses installed behaviour`, 'bad']
  else if (saved && st.loaded && eff) loadChip = [`Loaded rev ${eff.revision} \u00b7 ${fmtTime(eff.observed_at)}${v2 ? ' (last tick acknowledgement)' : ''}`, 'ok']
  else if (saved) loadChip = [`Saved rev ${saved.revision} \u00b7 waiting for Ruby${v2 ? "'s next tick acknowledgement" : ''}`, 'warn']
  else loadChip = [eff ? `Using installed behaviour \u00b7 seen ${fmtTime(eff.observed_at)}` : 'Using installed behaviour', null]

  // numbers
  const curC = eff && eff.applied ? eff.applied.checks_level : 'current'
  const curN = eff && eff.applied ? eff.applied.nudges_level : 'current'
  const sbEff = v2 ? currentBudget(st) : null
  const nowN = v2 ? (sbEff && sbEff.nudges) : desc.nudges[curN]
  const tag = sbEff && sbEff.active ? ' (Max support)' : ''
  const staleBoost = v2 && boostPastExpiry(st)
  const limit = (key, prefix, suffix = '') => staleBoost ? 'Unknown \u2014 Max support ended; awaiting Ruby'
    : nowN ? `${prefix}${nowN[key]}${suffix}${tag}` : 'Unknown (not reported)'
  const rows = [
    ...['weekday', 'evening', 'weekend'].map((b) => [`Check-ins, ${BAND[b]}`, v2 && !(eff && eff.applied) ? 'Not yet acknowledged' : `every ${desc.checks[curC][b]} min`, `every ${desc.checks[d.support.checks][b]} min`]),
    ['Texts per weekday', limit('weekday', 'at most '), `at most ${desc.nudges[d.support.nudges].weekday} per weekday`],
    ['Texts per weekend day', limit('weekend', 'at most '), `at most ${desc.nudges[d.support.nudges].weekend}`],
    ['Texts per hour', limit('hour', 'at most '), `at most ${desc.nudges[d.support.nudges].hour}`],
    ['Gap between texts', limit('gap_min', '', ' min'), `${desc.nudges[d.support.nudges].gap_min} min`]
  ]
  const presetIdx = Math.max(0, stops.indexOf(d.support.preset === 'custom' ? 'current' : d.support.preset))
  const setLevel = (key) => (ev) => {
    const lvl = stops[Number(ev.target.value)] || 'current'
    edit((x) => {
      if (key === 'intensity') x.support = { preset: lvl, checks: lvl, nudges: lvl }
      else {
        x.support[key] = lvl
        x.support.preset = x.support.checks === x.support.nudges ? x.support.checks : 'custom'
      }
      return x
    })
  }
  const slider = (name, idx, label) => e('div', null,
    e('label', { htmlFor: `rc-${name}`, className: 'rc-muted' }, label),
    e('datalist', { id: `rc-${name}-ticks` }, stops.map((s, i) => e('option', { key: s, value: String(i), label: LABEL[s] }))),
    e('input', { id: `rc-${name}`, type: 'range', name, list: `rc-${name}-ticks`, min: 0, max: stops.length - 1, step: 1, value: String(idx), disabled: disabled || (name === 'intensity' && d.customize),
      'aria-valuetext': valueText(desc, stops[idx]), onChange: setLevel(name) }),
    e('div', { className: 'rc-stops', 'aria-hidden': 'true', style: { '--rc-n': stops.length } }, stops.map((s, i) => e('span', { key: s, 'data-on': String(i === idx) }, LABEL[s]))))

  const check = (name, checked, onChange, title, note) => e('label', { className: 'rc-check' },
    e('input', { type: 'checkbox', name, checked: !!checked, disabled, onChange }),
    e('span', null, e('span', null, title), note ? e('span', { className: 'rc-muted' }, note) : null))

  const counters = st.counters || {}
  const ov = st.override || {}
  const perms = st.permissions || {}
  const boostChosen = v2 && !!(d.boostOn || d.boost)
  const overrideChosen = !!(d.overrideLevel || d.override)

  // ---------- v2: temporary Max support ----------
  let maxCard = null
  if (v2) {
    const pol = desc.support_budget
    const n = pol.nudges
    const hc = pol.hard_ceiling
    const dp = pol.dayplan || {}
    const kl = pol.kind_limits || {}
    const dm = pol.duration_minutes
    const sq = pol.support_quiet || []
    const savedBoost = saved && saved.support_boost
    const opts = boostOptions(desc, Date.now())
    const endedInDraft = !d.boost && boostInWindow(st)
    const channels = (pol.channels || []).map((c) => CHANNEL_LABEL[c] || c).join(' and ')
    let editor
    if (d.boost) {
      editor = e('div', { className: 'rc-row' },
        e('button', { type: 'button', disabled, onClick: () => edit((x) => { x.boost = null; return x }) }, 'End Max support now'),
        e('span', { className: 'rc-muted' }, `Saved until ${fmtTime(d.boost.expires_at)}; ending it takes a save.`))
    } else if (endedInDraft) {
      editor = e('div', { className: 'rc-row' },
        e('span', null, 'Max support ends when you save.'),
        e('button', { type: 'button', disabled, onClick: () => edit((x) => { x.boost = boostInWindow(st); return x }) }, 'Keep Max support'))
    } else {
      const offReason = overrideChosen ? 'Max support is not available while a temporary change is chosen; clear that first.'
        : (!opts.available ? opts.why : null)
      editor = e('div', null,
        e('div', { className: 'rc-row' },
          e('label', { className: 'rc-check' },
            e('input', { type: 'checkbox', name: 'boost_on', checked: !!d.boostOn, disabled: disabled || (!d.boostOn && !!offReason),
              onChange: () => edit((x) => {
                x.boostOn = !x.boostOn
                if (x.boostOn && !opts.options.some((o) => o.ok && o.value === x.boostDuration)) x.boostDuration = (opts.options.find((o) => o.ok) || {}).value || '60'
                return x
              }) }),
            e('span', null, e('span', null, 'Turn on temporary Max support'),
              e('span', { className: 'rc-muted' }, 'Off unless you turn it on here and confirm the save. Ends by itself.'))),
          e('label', { htmlFor: 'rc-bd' }, 'For'),
          e('select', { id: 'rc-bd', name: 'boost_duration', value: d.boostDuration, disabled: disabled || !d.boostOn,
            onChange: (ev) => { const v = ev.target.value; edit((x) => { x.boostDuration = v; return x }) } },
            opts.options.map((o) => e('option', { key: o.value, value: o.value, disabled: !o.ok }, o.label)))),
        offReason && !d.boostOn ? e('p', { className: 'rc-muted' }, offReason) : null,
        d.boostOn ? e('p', { className: 'rc-muted' }, opts.expiresFor(d.boostDuration) !== null
          ? `Would end at ${fmtTime(new Date(opts.expiresFor(d.boostDuration)).toISOString())} if saved now.`
          : 'This choice is not available now; choose another.') : null)
    }
    maxCard = e('section', { className: 'rc-card rc-span', 'aria-label': 'Temporary Max support' },
      e('h2', null, 'Temporary Max support'),
      e('p', { 'data-rc': 'boost-saved' }, savedBoost ? `Saved: Max support ${fmtTime(savedBoost.set_at)} \u2013 ${fmtTime(savedBoost.expires_at)}` : 'Saved: none'),
      e('p', { 'data-rc': 'boost-state' }, boostStateText(st)),
      editor,
      e('p', null, `While on: at most ${n.weekday} texts per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart` +
        (dp.weekday ? ` (Day Driver ${dp.weekday} per weekday, ${dp.weekend} per weekend day, ${dp.per_hour} per hour).` : '.')),
      e('p', { className: 'rc-muted' }, [
        kl.reset ? `Resets: ${kl.reset.day} a day, at least ${kl.reset.min_gap_min / 60} h apart.` : '',
        kl.checkin ? `Agreed check-ins: ${kl.checkin.day} a day.` : '',
        kl.conversation ? `Replies in a conversation: only within ${kl.conversation.window_min} min of your reply, ${kl.conversation.hour} per hour, ${kl.conversation.day} a day.` : '',
        `All of them count toward one shared daily and hourly limit${channels ? ` across ${channels}` : ''}.`].filter(Boolean).join(' ')),
      e('p', { className: 'rc-muted' }, `Hard ceiling: ${hc.weekday} per weekday, ${hc.weekend} per weekend day, ${hc.per_hour} per hour. Lasts ${dm.min} min to ${dm.max / 60} h and ends by ${pol.quiet_start || '22:00'} (${desc.bands_timezone}); then Ruby returns to your saved level by itself.`),
      e('div', { className: 'rc-note' }, `Never changes: quiet hours, check-in cadence, permissions, grants, privacy rules, pause and stop. Resets and check-ins are never sent ${sq[0] || '22:30'}\u2013${sq[1] || '08:00'}.`))
  }

  // ---------- v3: daily Max support hours ----------
  let hoursCard = null
  if (isV3(desc)) {
    const pol = desc.support_schedule
    const n = desc.support_budget.nudges
    const tz = desc.bands_timezone
    const savedSched = saved && saved.support_schedule
    const problem = d.scheduleOn ? scheduleProblem(d.schedule.start, d.schedule.end, desc) : null
    const setT = (k) => (ev) => { const v = ev.target.value; edit((x) => { x.schedule[k] = v; return x }) }
    hoursCard = e('section', { className: 'rc-card rc-span', 'aria-label': 'Max support hours' },
      e('h2', null, 'Max support hours'),
      e('p', { 'data-rc': 'hours-now' }, scheduleNowText(st, tz)),
      e('p', { className: 'rc-muted', 'data-rc': 'hours-saved' }, savedSched ? `Saved: every day ${savedSched.start}\u2013${savedSched.end} (${tz})` : 'Saved: off'),
      check('schedule_on', d.scheduleOn, () => edit((x) => { x.scheduleOn = !x.scheduleOn; return x }), 'Max support every day',
        'Repeats every day in these hours until you turn it off here and save.'),
      e('div', { className: 'rc-win' },
        e('span', null, 'From'),
        e('input', { type: 'time', name: 'schedule_start', 'aria-label': 'Max support start', value: d.schedule.start, min: pol.allowed[0], max: pol.allowed[1], step: 900,
          disabled: disabled || !d.scheduleOn, onChange: setT('start') }),
        e('span', null, 'to'),
        e('input', { type: 'time', name: 'schedule_end', 'aria-label': 'Max support end', value: d.schedule.end, min: pol.allowed[0], max: pol.allowed[1], step: 900,
          disabled: disabled || !d.scheduleOn, onChange: setT('end') })),
      problem ? e('p', { className: 'rc-muted', 'data-rc': 'hours-problem', role: 'alert' }, problem) : null,
      e('p', null, `In these hours: at most ${n.weekday} texts per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart; outside them Ruby uses your saved level.`),
      e('div', { className: 'rc-note' }, `Between ${pol.allowed[0]} and ${pol.allowed[1]} (${tz}) only: quiet hours never change, and Max never messages ${pol.allowed[1]}\u2013${pol.allowed[0]}. Pause and Stop always win (Stop ends Max for the rest of that day). Permissions never change.`))
  }

  // ---------- v2: behaviour view ----------
  let runtimeRows
  if (v2) {
    const bv = behaviorView(st)
    const kl = desc.support_budget.kind_limits || {}
    const sup = counters.support || {}
    runtimeRows = [
      e('dt', { key: 'a' }, 'Next check slot'), e('dd', { key: 'b', 'data-rc': 'next-slot' }, st.next_check ? `${fmtTime(st.next_check)} \u2014 when Ruby next looks; not a promised text` : (hold.held ? 'after the hold is lifted' : '\u2014')),
      e('dt', { key: 'c' }, 'Next promised check-in'), e('dd', { key: 'd', 'data-rc': 'next-promise' }, bv.next),
      e('dt', { key: 'e' }, 'Open promises'), e('dd', { key: 'f', 'data-rc': 'promises' }, bv.promises
        ? [bv.promises.items.length ? `${typeof bv.promises.open === 'number' ? bv.promises.open : bv.promises.items.length} open` : 'None open',
          bv.promises.items.length ? e('ul', { key: 'l', className: 'rc-list' }, bv.promises.items.map((it, i) => e('li', { key: i },
            `due ${fmtTime(it.due_at)} \u00b7 ${it.will_send_at ? `will send ${fmtTime(it.will_send_at)}` : 'send time not scheduled'} \u00b7 ${KIND_LABEL[it.kind] || it.kind} \u00b7 ${it.state}`))) : null]
        : bv.unknown),
      e('dt', { key: 'g' }, 'Recently held back'), e('dd', { key: 'h', 'data-rc': 'suppression' }, bv.supp
        ? (bv.supp.last.length ? e('ul', { className: 'rc-list' }, bv.supp.last.map((it, i) => e('li', { key: i },
          `${fmtTime(it.at)} \u00b7 ${KIND_LABEL[it.kind] || it.kind} \u00b7 ${REASON_LABEL[it.reason] || it.reason}`))) : 'Nothing held back recently')
        : bv.unknown),
      e('dt', { key: 'i' }, 'Texts'), e('dd', { key: 'j' }, `${countersText(st.counters)}${counters.boost ? (staleBoost ? ' (Max support caps as last reported; ended, awaiting Ruby)' : ' (Max support caps)') : ''}`),
      e('dt', { key: 'k' }, 'Support texts today'), e('dd', { key: 'l' }, counters.state !== undefined || !st.counters ? `Unknown (${st.counters ? String(counters.state) : 'not reported'})`
        : kl.reset && kl.checkin && kl.conversation
        ? `resets ${sup.reset ?? 0} of ${kl.reset.day} \u00b7 check-ins ${sup.checkin ?? 0} of ${kl.checkin.day} \u00b7 conversation ${sup.conversation ?? 0} of ${kl.conversation.day}` : 'unavailable'),
      e('dt', { key: 'm' }, 'Last tick acknowledgement'), e('dd', { key: 'n' }, eff ? `rev ${eff.revision} at ${fmtTime(eff.observed_at)} (${eff.source_state})` : 'not yet'),
      e('dt', { key: 'o' }, 'Quiet hours now'), e('dd', { key: 'p' }, st.dnd_active ? 'on' : 'off')]
  }

  return shell(
    e('div', { className: 'rc-head' },
      e('span', { className: 'rc-chip', 'data-tone': runtimeChip[1] }, runtimeChip[0]),
      e('span', { className: 'rc-chip', 'data-rc': 'load', 'data-tone': loadChip[1] || undefined }, loadChip[0])),
    msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: 'status' }, msg.text) : null,
    conflict !== null ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert' },
      `Changed elsewhere (now rev ${conflict}). Your draft is kept; reload to see the latest before saving again.`,
      ' ', e('button', { type: 'button', onClick: () => { setConflict(null); load(true) } }, 'Reload latest')) : null,
    e('div', { className: 'rc-grid' },
      e('section', { className: 'rc-card rc-span', 'aria-label': 'Pause and resume' },
        e('h2', null, 'Pause or stop'),
        e('div', { className: 'rc-row' },
          pendingAction ? [
            e('span', { key: 'q' }, { pause_1h: 'Pause Ruby for 1 hour?', stop_today: 'Stop Ruby until 04:00 tomorrow and cancel pending asks?', resume: 'Resume Ruby now?' }[pendingAction]),
            e('button', { key: 'y', type: 'button', 'data-kind': pendingAction === 'stop_today' ? 'danger' : 'primary', disabled, onClick: () => runControl(pendingAction) },
              { pause_1h: 'Confirm pause', stop_today: 'Confirm stop', resume: 'Confirm resume' }[pendingAction]),
            e('button', { key: 'n', type: 'button', disabled, onClick: () => setPendingAction(null) }, 'Cancel')
          ] : [
            e('button', { key: 'p', type: 'button', disabled: disabled || (hold.held && hold.by === 'operator'), onClick: () => setPendingAction('pause_1h') }, 'Pause 1 hour'),
            e('button', { key: 's', type: 'button', 'data-kind': 'danger', disabled: disabled || (hold.held && hold.by === 'operator'), onClick: () => setPendingAction('stop_today') }, 'Stop for today'),
            e('button', { key: 'r', type: 'button', disabled: disabled || !hold.held || !hold.liftable_from_ui, onClick: () => setPendingAction('resume') }, 'Resume')
          ]),
        hold.held && hold.by === 'operator' ? e('p', { className: 'rc-muted' }, 'Held by the operator (rubyctl or an automatic safety stop). Only rubyctl on the Mac can lift it.') : null),

      e('section', { className: 'rc-card rc-span', 'aria-label': 'Support intensity' },
        e('h2', null, 'Support intensity'),
        d.support.preset === 'current' ? e('p', { className: 'rc-muted' }, 'Current (installed) \u2014 Ruby\u2019s behaviour as installed. Move the slider to choose a level; nothing changes until you save.') : null,
        slider('intensity', presetIdx, 'How often Ruby checks in and how many texts it may send'),
        check('customize', d.customize, () => edit((x) => { x.customize = !x.customize; return x }), 'Adjust check-ins and nudges separately'),
        d.customize ? e('div', { className: 'rc-grid' },
          slider('checks', Math.max(0, stops.indexOf(d.support.checks)), 'Check-ins (observation cadence; each check is light, the local model runs only when something changed)'),
          slider('nudges', Math.max(0, stops.indexOf(d.support.nudges)), 'Nudges (texts Ruby may send)')) : null,
        e('div', { className: 'rc-scroll' }, e('table', null,
          e('thead', null, e('tr', null, e('th', null, ''), e('th', null, 'Now in effect'), e('th', null, 'Your draft'))),
          e('tbody', null, (v2 ? rows.slice(3) : rows).map(([k, a, b]) => e('tr', { key: k }, e('td', null, k), e('td', null, a), e('td', { 'data-changed': String(!b.startsWith(a)) }, b)))))),
        v2 ? e('p', { className: 'rc-muted' }, 'Current text limits are resolved by Ruby from saved policy now, independently of the last tick. Pause, quiet hours and other gates can still prevent sending. The gap applies to unsolicited texts; agreed check-ins and conversation replies skip only this gap.') : null,
        v2 ? e('div', { className: 'rc-scroll' }, e('table', { 'aria-label': 'Check-in cadence acknowledgement' },
          e('thead', null, e('tr', null, e('th', null, 'Check-in cadence'), e('th', null, 'Last tick acknowledgement'), e('th', null, 'Your draft'))),
          e('tbody', null, rows.slice(0, 3).map(([k, a, b]) => e('tr', { key: k }, e('td', null, k), e('td', null, a), e('td', null, b)))))) : null,
        e('p', { className: 'rc-muted' }, `Upper limit for every level: ${desc.envelope.weekday} texts per weekday, ${desc.envelope.weekend} per weekend day, ${desc.envelope.per_hour} per hour; the first morning brief, plan and digest stay as installed; overnight stays silent.${isV3(desc) ? ' Only Max support (below: your daily hours or a temporary window) goes above this.' : v2 ? ' Only temporary Max support (below) goes above this, for a few hours at most.' : ''}`),
        e('div', { className: 'rc-note' }, 'Write permissions never change here \u2014 sources, grants, action levels and privacy rules stay exactly as configured with rubyctl.')),

      hoursCard,

      maxCard,

      e('section', { className: 'rc-card', 'aria-label': 'Temporary change' },
        e('h2', null, 'Temporary change'),
        ov.active ? e('p', null, `Active: ${LABEL[ov.level]} until ${fmtTime(ov.expires_at)}, then back to your saved setting.`) : null,
        ov.expired ? e('p', { className: 'rc-muted' }, `Last temporary change ended ${fmtTime(ov.expires_at)}; your saved setting is back.`) : null,
        e('div', { className: 'rc-row' },
          e('label', { htmlFor: 'rc-ovl' }, 'Level'),
          e('select', { id: 'rc-ovl', name: 'override_level', value: d.overrideLevel, disabled: disabled || boostChosen, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.overrideLevel = v; return x }) } },
            e('option', { value: '' }, d.override ? 'Keep current temporary change' : 'None'),
            desc.presets.map((l) => e('option', { key: l, value: l }, LABEL[l]))),
          e('label', { htmlFor: 'rc-ovd' }, 'For'),
          e('select', { id: 'rc-ovd', name: 'override_duration', value: d.overrideDuration, disabled: disabled || !d.overrideLevel, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.overrideDuration = v; return x }) } },
            e('option', { value: '60' }, '1 hour'), e('option', { value: '180' }, '3 hours'), e('option', { value: 'eod' }, 'Until 22:00 today'))),
        d.override ? e('button', { type: 'button', disabled, onClick: () => edit((x) => { x.override = null; x.overrideLevel = ''; return x }) }, 'Clear temporary change') : null,
        boostChosen ? e('p', { className: 'rc-muted' }, 'Not available while temporary Max support is on or saved.') : null,
        e('p', { className: 'rc-muted' }, 'Returns to your saved setting automatically, also after a restart.')),

      e('section', { className: 'rc-card', 'aria-label': 'Quiet hours' },
        e('h2', null, 'Quiet hours'),
        check('dnd_enabled', d.dnd.enabled, () => edit((x) => { x.dnd.enabled = !x.dnd.enabled; return x }), 'Do not disturb', 'Only makes Ruby quieter; it never opens hours outside Ruby\u2019s schedule.'),
        e('div', { className: 'rc-row' },
          e('label', { htmlFor: 'rc-tz' }, 'Time zone'),
          e('select', { id: 'rc-tz', name: 'dnd_timezone', value: d.dnd.timezone, disabled: disabled || !d.dnd.enabled, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.dnd.timezone = v; return x }) } },
            zones(d.dnd.timezone).map((z) => e('option', { key: z, value: z }, z)))),
        ['weekday', 'weekend'].map((k) => e('div', { key: k, className: 'rc-win' },
          e('label', { className: 'rc-check' }, e('input', { type: 'checkbox', name: `dnd_${k}_on`, checked: d.dnd[`${k}On`], disabled: disabled || !d.dnd.enabled,
            onChange: () => edit((x) => { x.dnd[`${k}On`] = !x.dnd[`${k}On`]; return x }) }), e('span', null, k === 'weekday' ? 'Mon\u2013Fri nights' : 'Sat\u2013Sun nights')),
          e('input', { type: 'time', name: `dnd_${k}_start`, 'aria-label': `${k} quiet start`, value: d.dnd[k].start, disabled: disabled || !d.dnd.enabled || !d.dnd[`${k}On`],
            onChange: (ev) => { const v = ev.target.value; edit((x) => { x.dnd[k].start = v; return x }) } }),
          e('span', null, 'to'),
          e('input', { type: 'time', name: `dnd_${k}_end`, 'aria-label': `${k} quiet end`, value: d.dnd[k].end, disabled: disabled || !d.dnd.enabled || !d.dnd[`${k}On`],
            onChange: (ev) => { const v = ev.target.value; edit((x) => { x.dnd[k].end = v; return x }) } }))),
        e('p', { className: 'rc-muted' }, 'A window that ends earlier than it starts runs past midnight and belongs to the day it starts.'),
        check('busy_suppression', d.busy_suppression, () => edit((x) => { x.busy_suppression = !x.busy_suppression; return x }), 'Hold texts during busy calendar events', 'Enforced by Ruby from its calendar snapshot; no effect without a calendar source.')),

      e('section', { className: 'rc-card', 'aria-label': 'Follow-through' },
        e('h2', null, 'Follow-through'),
        FOLLOW_ROWS.map(([k, t, note]) => e('div', { key: k }, check(k, d.follow_through[k], () => edit((x) => { x.follow_through[k] = !x.follow_through[k]; return x }), t, note))),
        e('div', { className: 'rc-row' },
          e('label', { htmlFor: 'rc-tone' }, 'Tone'),
          e('select', { id: 'rc-tone', name: 'tone', value: d.follow_through.tone, disabled, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.follow_through.tone = v; return x }) } },
            desc.tones.map((t) => e('option', { key: t, value: t }, TONE_LABEL[t] || t)))),
        e('p', { className: 'rc-muted' }, 'Tone and starting help are guidance to Ruby\u2019s local model, not guarantees.')),

      e('section', { className: 'rc-card', 'aria-label': 'Runtime' },
        e('h2', null, 'Runtime'),
        v2 ? e('dl', null, runtimeRows) : e('dl', null,
          e('dt', null, 'Next check'), e('dd', null, st.next_check ? fmtTime(st.next_check) : (hold.held ? 'after the hold is lifted' : '\u2014')),
          e('dt', null, 'Texts'), e('dd', null, countersText(st.counters)),
          e('dt', null, 'Last seen by Ruby'), e('dd', null, eff ? `rev ${eff.revision} at ${fmtTime(eff.observed_at)} (${eff.source_state})` : 'not yet'),
          e('dt', null, 'Quiet hours now'), e('dd', null, st.dnd_active ? 'on' : 'off'))),

      e('section', { className: 'rc-card', 'aria-label': 'Permissions and sources (read only)' },
        e('h2', null, 'Permissions & sources (read only)'),
        e('dl', null,
          e('dt', null, 'Mode'), e('dd', null, perms.mode && perms.mode.state === 'ok' ? `${perms.mode.mode} \u00b7 ramp ${perms.mode.ramp}` : 'unavailable'),
          e('dt', null, 'Sources'), e('dd', null, perms.sources && perms.sources.state === 'ok' ? (perms.sources.configured.join(', ') || 'none configured') : 'unavailable (no collectors config readable)'),
          e('dt', null, 'Action levels'), e('dd', null, perms.actions && perms.actions.state === 'ok'
            ? (Object.entries(perms.actions.levels).map(([a, l]) => `${a}: ${l}`).join(', ') || 'none') : 'unavailable')),
        e('p', { className: 'rc-muted' }, perms.note || 'Read only. Change sources and permissions with rubyctl; consent is given per action in Ruby\u2019s own chat.'))),

    e('div', { className: 'rc-bar' },
      confirm ? [
        e('span', { key: 'c', className: 'rc-muted', 'data-rc': 'confirm' }, confirmText(confirm, v2 ? boostInWindow(st) : null)),
        e('button', { key: 'x', type: 'button', disabled, onClick: () => setConfirm(null) }, 'Cancel'),
        e('button', { key: 'y', type: 'button', 'data-kind': 'primary', disabled, onClick: commit }, 'Confirm save')
      ] : [
        dirty ? e('button', { key: 'r', type: 'button', disabled, onClick: () => { setDraft(draftFrom(st, desc)); setDirty(false) } }, 'Revert') : null,
        e('button', { key: 's', type: 'button', 'data-kind': 'primary', disabled, onClick: review }, 'Review changes')
      ]))
}


// ======================================================================================================
// v4 (0.4.0): one slider with Max, "When is Ruby on", "Just for now", Advanced with the day-by-hour strip.
// Rendered only when Ruby describes ruby-controls/v4 (an older Ruby keeps the v1-v3 page above).
// Every number comes from Ruby's describe / preview / status; every time is shown in Ruby's timezone.
// ======================================================================================================
const SCHEMA_V4 = 'ruby-controls/v4'

// W2: the v4 hours zone picker. ICU lists some zones under their old names (Asia/Calcutta, Asia/Katmandu, no UTC);
// the picker offers the current IANA names instead and keeps the saved zone even when it is not listed. Only names
// this runtime can format are offered; Ruby validates again on preview and save and refuses anything else.
const ZONE_RENAMED = { 'Asia/Calcutta': 'Asia/Kolkata', 'Asia/Katmandu': 'Asia/Kathmandu', 'Asia/Saigon': 'Asia/Ho_Chi_Minh',
  'Asia/Rangoon': 'Asia/Yangon', 'Europe/Kiev': 'Europe/Kyiv', 'America/Godthab': 'America/Nuuk', 'Atlantic/Faeroe': 'Atlantic/Faroe',
  'Asia/Ulan_Bator': 'Asia/Ulaanbaatar', 'Pacific/Enderbury': 'Pacific/Kanton', 'Pacific/Truk': 'Pacific/Chuuk',
  'Pacific/Ponape': 'Pacific/Pohnpei', 'Asia/Dacca': 'Asia/Dhaka', 'Asia/Thimbu': 'Asia/Thimphu' }
const formats = (z) => { try { new Intl.DateTimeFormat('en-US', { timeZone: z }); return true } catch { return false } }
let HOURS_ZONES = null
export function hoursZones(current) {
  if (!HOURS_ZONES) {
    let list = []
    try {
      list = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
    } catch {
      list = []
    }
    const set = new Set(['UTC', 'America/New_York'])
    for (const z of list.length ? list : ['America/Chicago', 'America/Denver', 'America/Los_Angeles', 'Europe/London']) {
      const name = ZONE_RENAMED[z] && formats(ZONE_RENAMED[z]) ? ZONE_RENAMED[z] : z
      set.add(name)
    }
    HOURS_ZONES = [...set].sort()
  }
  return typeof current === 'string' && current && !HOURS_ZONES.includes(current) ? [...HOURS_ZONES, current].sort() : HOURS_ZONES
}
// "22:00" today, "08:00 tomorrow", "09:00 Sat" — Ruby's timezone, never the device's.
export const rt = (iso, tz, nowMs = Date.now()) => { const w = wallText(iso, tz, nowMs); return typeof w === 'string' ? w : w.day === 'today' ? w.time : `${w.time} ${w.day}` }
export const LEVELS5 = ['quiet', 'balanced', 'active', 'close', 'max']
export const STRIP = ['off', 'quiet', 'balanced', 'active', 'close', 'max']
export const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
const WEEKDAYS = DAYS.slice(0, 5)
const WEEKENDS = DAYS.slice(5)
const DAY_LABEL = { mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun' }
export const NAME5 = { off: 'Off', current: 'Installed', quiet: 'Quiet', balanced: 'Balanced', active: 'Active', close: 'Close', max: 'Max', custom: 'Custom' }
const JUST_MINUTES = [60, 120, 180, 240]
const V4_CODE_TEXT = {
  'invalid:intensity_outside_hours': 'a level time sits outside that day\u2019s hours. Change the hours or the level times (Ruby refuses, never trims).',
  'invalid:intensity_schedule': 'two level times overlap, or one ends before it starts.',
  'invalid:hours': 'each day needs a start before its end, on the half hour, at least 30 min long.',
  'invalid:hours_timezone': 'Ruby did not accept that time zone (it must be a valid IANA zone this Ruby runs on). Pick another, or keep the saved one.',
  'invalid:hours_conflict': 'a daily message time (morning brief, midday, wrap-up or digest) would fall outside the new hours.',
  schema_downgrade: 'these settings are newer than this page. Reload the page.',
  field_drop: 'this page would drop your saved check-in style. Reload the page.',
  'invalid:check_in_style': 'Ruby does not know that check-in style. Reload the page.',
  digest_required: 'Ruby needs the previewed version before it saves anything above Close. Review again.',
  stale_revision: 'the settings changed since this page loaded. Reload and try again.',
  unsupported_topology: TOPOLOGY_TEXT,
  contract_mismatch: CONTRACT_TEXT
}

export const isV4 = (desc) => !!(desc && desc.schema === SCHEMA_V4 && desc.level_table && Array.isArray(desc.strip_levels))
export const mins = (s) => { const [h, m] = String(s).split(':'); return Number(h) * 60 + Number(m) }
export const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`

// Same words as Ruby's intensity.summary(): "8 am\u20135 pm: Max", "5\u20137 pm: Balanced".
export function clock12(m) {
  if (m === 1440) return 'midnight'
  const h = Math.floor(m / 60) % 24; const mm = m % 60
  const suf = h < 12 ? 'am' : 'pm'
  const h12 = h % 12 || 12
  return `${h12}${mm ? ':' + String(mm).padStart(2, '0') : ''} ${suf}`
}
export function rangeText(s, e) {
  let a = clock12(s); const b = clock12(e)
  if (a.split(' ').pop() === b.split(' ').pop() && e !== 1440) a = a.split(' ').slice(0, -1).join(' ')
  return `${a}\u2013${b}`
}

const dayWin = (hours, day) => { const v = hours.days[day]; return v === 'off' || !v ? null : [mins(v.start), mins(v.end)] }

// Half-hour plan of one day (what Ruby's preview summarises): [[start, end, level], ...] over the day's hours.
export function daySegments(hours, intensity, day) {
  const w = dayWin(hours, day)
  if (!w) return []
  const out = []
  for (let m = w[0]; m < w[1]; m += 30) {
    let lvl = intensity.default
    for (const r of intensity.schedule) if (r.days.includes(day) && mins(r.start) <= m && m < mins(r.end)) lvl = r.level
    const last = out[out.length - 1]
    if (last && last[2] === lvl && last[1] === m) last[1] = m + 30
    else out.push([m, m + 30, lvl])
  }
  return out
}
export const daySummary = (hours, intensity, day) => daySegments(hours, intensity, day).map(([s, e, l]) => `${rangeText(s, e)}: ${NAME5[l] || l}`)

// ---- the hour strip: grid <-> rules ----
// grid[day][i] = level of the half hour starting at i*30 min (i = 0..47; null = outside the day's hours: greyed,
// cannot be raised). The strip SHOWS 24 hour cells, but the grid and the compiler work in half hours (Ruby refuses
// rule and hours edges off the half hour), so compiling is lossless: a press on one hour never moves a half-hour edge
// (an hours edge or a rule edge such as 21:30) anywhere else in the week.
export const HALVES = 48
export function gridFromRules(hours, intensity) {
  const g = {}
  for (const day of DAYS) {
    const w = dayWin(hours, day)
    g[day] = Array.from({ length: HALVES }, (_, i) => {
      const at = i * 30
      if (!w || at < w[0] || at >= w[1]) return null
      let lvl = intensity.default
      for (const r of intensity.schedule) if (r.days.includes(day) && mins(r.start) <= at && at < mins(r.end)) lvl = r.level
      return lvl
    })
  }
  return g
}

// Compile: per day, merge adjacent equal half hours (null = outside the hours), drop runs equal to the default, then
// merge identical [start, end, level] segments across days into one rule {days, start, end, level}.
export function rulesFromGrid(hours, dflt, grid) {
  const segs = new Map()
  for (const day of DAYS) {
    const w = dayWin(hours, day)
    if (!w) continue
    let cur = null
    const flush = () => {
      if (cur && cur.level !== dflt) {
        const k = `${cur.s}|${cur.e}|${cur.level}`
        if (!segs.has(k)) segs.set(k, { days: [], start: hhmm(cur.s), end: hhmm(cur.e), level: cur.level })
        segs.get(k).days.push(day)
      }
      cur = null
    }
    for (let i = 0; i < HALVES; i++) {
      const lvl = grid[day][i]
      if (lvl === null || lvl === undefined) { flush(); continue }
      const s = i * 30; const e = s + 30
      if (cur && cur.level === lvl && cur.e === s) cur.e = e
      else { flush(); cur = { s, e, level: lvl } }
    }
    flush()
  }
  return [...segs.values()].sort((a, b) => mins(a.start) - mins(b.start) || DAYS.indexOf(a.days[0]) - DAYS.indexOf(b.days[0]) || STRIP.indexOf(a.level) - STRIP.indexOf(b.level))
}
export const canonRules = (hours, intensity) => rulesFromGrid(hours, intensity.default, gridFromRules(hours, intensity))

// The level an hour cell shows for one day: its first half hour inside the day's hours (null if neither is).
const hourLevel = (g, day, h) => (g[day][2 * h] !== null ? g[day][2 * h] : g[day][2 * h + 1])

// One -/+ press on hour h for every day in `days` (a row: weekdays, weekends or one day). Both half hours of that hour
// (those inside the day's hours) take the shown level one step up or down; nothing else in the grid changes.
export function stepHour(hours, intensity, days, h, delta) {
  const g = gridFromRules(hours, intensity)
  for (const day of days) {
    const cur = hourLevel(g, day, h)
    if (cur === null) continue
    const i = Math.max(0, STRIP.indexOf(cur === 'current' || cur === 'custom' ? 'close' : cur))
    const next = STRIP[Math.min(STRIP.length - 1, Math.max(0, i + delta))]
    for (const k of [2 * h, 2 * h + 1]) if (g[day][k] !== null) g[day][k] = next
  }
  return { ...intensity, schedule: rulesFromGrid(hours, intensity.default, g) }
}

export function rowCells(hours, intensity, days) {
  const g = gridFromRules(hours, intensity)
  return Array.from({ length: 24 }, (_, h) => {
    const halves = days.flatMap((d) => [g[d][2 * h], g[d][2 * h + 1]])
    if (halves.every((v) => v === null)) return { h, level: null, mixed: false }
    const vals = days.map((d) => hourLevel(g, d, h))
    const set = new Set(halves.filter((v) => v !== null))
    return { h, level: set.size === 1 ? [...set][0] : vals.find((v) => v !== null), mixed: set.size > 1 || vals.includes(null) }
  })
}
const sameDays = (hours, intensity, days) => {
  const g = gridFromRules(hours, intensity)
  return days.every((d) => JSON.stringify(g[d]) === JSON.stringify(g[days[0]]) && JSON.stringify(hours.days[d]) === JSON.stringify(hours.days[days[0]]))
}
export const needsPerDay = (hours, intensity) => !(sameDays(hours, intensity, WEEKDAYS) && sameDays(hours, intensity, WEEKENDS))

const daysText = (days) => {
  const k = DAYS.filter((d) => days.includes(d)).join(',')
  if (k === DAYS.join(',')) return 'Every day'
  if (k === WEEKDAYS.join(',')) return 'Weekdays'
  if (k === WEEKENDS.join(',')) return 'Weekends'
  return days.map((d) => DAY_LABEL[d]).join(', ')
}

// ---- draft <-> settings ----
export function v4DraftFrom(status, desc) {
  const s = status && status.settings
  if (s && s.schema === SCHEMA_V4) {
    return { intensity: structuredCloneSafe(s.intensity), hours: structuredCloneSafe(s.hours), keepOverride: s.override,
      justNow: null, clearOverride: false, follow: structuredCloneSafe(s.follow_through), perDay: needsPerDay(s.hours, s.intensity) }
  }
  // v1-v3 or no settings: Ruby's OWN upgrade (status {"contract": v4} -> v4_upgrade, made by controls.to_v4: DND
  // windows, a running override or boost included). The page never re-derives it.
  const up = status && status.v4_upgrade
  if (up && up.schema === SCHEMA_V4) {
    const follow = { ...up.follow_through }
    if (!follow.timings) follow.timings = { ...desc.timings_default }   // what Ruby fills in when absent
    return { intensity: structuredCloneSafe(up.intensity), hours: structuredCloneSafe(up.hours), keepOverride: up.override || null,
      justNow: null, clearOverride: false, follow, perDay: needsPerDay(up.hours, up.intensity), upgrading: true }
  }
  // Ruby gave no upgrade (refused, or did not offer one): a DISPLAY-ONLY approximation; nothing can be saved from it.
  const sup = s && s.support ? s.support : { preset: 'current', checks: 'current', nudges: 'current' }
  const rules = s && s.support_schedule ? [{ days: [...DAYS], start: s.support_schedule.start, end: s.support_schedule.end, level: 'max' }] : []
  let hours = structuredCloneSafe(desc.hours_default)
  if (rules.length) hours.days = Object.fromEntries(DAYS.map((d) => [d, { start: rules[0].start, end: rules[0].end }]))
  hours.busy_suppression = !!(s && s.busy_suppression)
  const follow = s && s.follow_through ? { ...s.follow_through } : { ...desc.follow_defaults }
  follow.timings = { ...desc.timings_default }
  return { intensity: { default: sup.preset, schedule: rules, custom: sup.preset === 'custom' ? { checks: sup.checks, nudges: sup.nudges } : null },
    hours, keepOverride: null, justNow: null, clearOverride: false, follow, perDay: false, upgrading: true,
    upgradeRefused: (status && status.v4_upgrade_refused) || 'not_offered' }
}

export function v4SettingsFromDraft(d, nowMs = Date.now(), todayEndIso = null) {
  let override = d.clearOverride ? null : d.keepOverride || null
  if (override && Date.parse(override.expires_at) <= nowMs) override = null
  if (d.justNow) {
    const end = d.justNow.minutes === 'end' && todayEndIso ? Date.parse(todayEndIso) : nowMs + Number(d.justNow.minutes) * 60000
    override = { level: d.justNow.level, set_at: new Date(nowMs).toISOString().replace(/\.\d{3}Z$/, '+00:00'),
      expires_at: new Date(end).toISOString().replace(/\.\d{3}Z$/, '+00:00') }
  }
  return { schema: SCHEMA_V4, profile: TARGET, intensity: d.intensity, override, hours: d.hours, follow_through: d.follow }
}

export function levelSentence(desc, level) {
  const t = desc.level_table && desc.level_table[level]
  if (!t) return level === 'current' ? 'Installed behaviour (Ruby\u2019s original settings). Pick a level to change it.' : 'Custom check and text limits (Advanced).'
  const c = t.checks; const n = t.nudges
  const looks = c.weekday === c.evening && c.evening === c.weekend ? `looks every ${c.weekday} min` : `looks every ${c.weekday} min on weekdays, ${c.evening} in the evening, ${c.weekend} at weekends`
  return `${NAME5[level]}: ${looks}, up to ${n.weekday} texts a weekday (${n.weekend} on a weekend day), at most ${n.hour} an hour, at least ${n.gap_min} min apart${t.follow_through ? '; agreed check-backs and resets on' : ''}.`
}

function v4ConfirmText(c) {
  const fx = c.effects || {}
  const yn = (v) => (v === false ? 'no' : v === true ? 'YES' : 'not reported')
  let t = `Ruby checked these settings (digest ${String(c.digest).slice(0, 8)}\u2026) for revision ${c.base_revision + 1}. Permissions change: ${yn(fx.permissions_change)}.`
  if (fx.check_in_style) t += ` Check-ins: ${(CHECK_IN_STYLE_LABEL[fx.check_in_style] || fx.check_in_style).split(' \u2014 ')[0]}.`
  if (fx.above_close) {
    const n = desc4Max(fx)
    if (n) t += ` Max: at most ${n.weekday} per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart.`
  }
  return t
}
const desc4Max = (fx) => fx.level_table && fx.level_table.max && fx.level_table.max.nudges

const timeOptions = (fromM, toM, step = 30) => { const o = []; for (let m = fromM; m <= toM; m += step) o.push(hhmm(m === 1440 ? 1440 : m)); return o }
const sel = (props, opts) => e('select', props, ...opts.map(([v, l]) => e('option', { key: v, value: v }, l)))

// 0.4.1 (Ruby Phase A): “How it’s going” — Ruby's own read-only acceptance summary (status {contract: v4}
// → acceptance, schema ruby-acceptance/v1). Counts only; a rate only from 10 finished nudges. Older Rubies send none.
const ACCEPT_PARTS = [['useful', 'useful'], [['acted', 'edited'], 'acted on'], ['replied', 'replied'],
  ['dismissed', 'didn\u2019t help'], ['unsure', 'unsure'], ['ignored', 'no response'], ['pending', 'still open'],
  ['unknown', 'unknown']]
function acceptanceParts(counts) {
  return ACCEPT_PARTS.map(([keys, label]) => [[].concat(keys).reduce((n, k) => n + (Number(counts[k]) || 0), 0), label])
    .filter(([n]) => n > 0).map(([n, label]) => `${n} ${label}`)
}
export function acceptanceText(a) {
  if (!a || typeof a !== 'object') return null
  if (a.ok === false) return { summary: `Unknown (${String(a.code || 'not_reported')})`, rate: null, rhythm: null }
  if (a.schema !== 'ruby-acceptance/v1' || !a.counts || typeof a.nudges !== 'number') {
    return { summary: 'Unknown (invalid_summary)', rate: null, rhythm: null }
  }
  const days = a.window_days || 7
  const summary = a.nudges === 0 ? `Last ${days} days: no nudges sent`
    : [`Last ${days} days: ${a.nudges} nudge${a.nudges === 1 ? '' : 's'}`, ...acceptanceParts(a.counts)].join(', ')
  const r = a.rates
  const rate = a.enough && r ? `Helped or acted on: ${r.accepted_pct}% \u00b7 didn\u2019t help: ${r.false_alarm_min_pct}\u2013${r.false_alarm_max_pct}% (no response counted as not helping at the top end)`
    : a.nudges > 0 ? 'Not enough yet for a rate (Ruby shows one after 10 finished nudges).' : null
  const rh = a.rhythm && a.rhythm.nudges > 0 && a.rhythm.counts
    ? [`Daily messages: ${a.rhythm.nudges} sent`, ...acceptanceParts(a.rhythm.counts)].join(', ') : null
  return { summary, rate, rhythm: rh }
}
function acceptanceCard(st) {
  const t = acceptanceText(st && st.acceptance)
  if (!t) return null
  return e('section', { className: 'rc-card', 'aria-label': 'How it\u2019s going' },
    e('h2', null, 'How it\u2019s going'),
    e('p', { 'data-acceptance': 'summary' }, t.summary),
    t.rate ? e('p', { className: 'rc-muted', 'data-acceptance': 'rate' }, t.rate) : null,
    t.rhythm ? e('p', { className: 'rc-muted', 'data-acceptance': 'rhythm' }, t.rhythm) : null,
    e('p', { className: 'rc-muted' }, 'From your reactions and what you did afterwards. Read only.'))
}

// 0.4.2 (Ruby R6): what is in force right now, next to the slider (the slider sets the level OUTSIDE the schedule
// and "Just for now", so the slider can show Close while Ruby runs on Max from the schedule). Every word and number
// comes from Ruby's own status (v4 view + R6 limits); an older Ruby without ``limits`` gets the line without numbers.
const SOURCE_TEXT = { schedule: 'from your schedule', override: 'Just for now', default: 'your everyday level' }
export function inForceText(st, tz, nowMs = Date.now()) {
  const v = st && st.v4
  if (!v) return null
  if (st.hold && st.hold.held) return 'Right now: on hold \u2014 Pause / Stop wins over every level.'
  if (v.off_now || !v.hours_open) return 'Right now: quiet (outside Ruby\u2019s hours or an Off hour).'
  const why = SOURCE_TEXT[v.source] || v.source
  const until = v.until ? `, until ${rt(v.until, tz, nowMs)}` : ''
  const lim = st.limits
  let nums = ''
  if (lim && typeof lim.cap === 'number') {
    nums = lim.source === 'controls'
      ? ` \u00b7 up to ${typeof lim.day_cap === 'number' ? lim.day_cap : lim.cap} texts ${lim.weekend ? 'on a weekend day' : 'today'}${reserveText(lim)}, ${lim.hour_cap} an hour, ${gapText(lim)}`
      : ` \u00b7 installed limits: up to ${lim.cap} texts in this part of the day, nudges usually at least ${lim.spacing_min} min apart`
  }
  return `Right now: ${NAME5[v.level] || v.level} (${why}${until})${nums}`
}

// 0.4.2: Ruby enforces the gap between every unprompted text only above the installed
// 30 min (Quiet, Balanced) and under Max; at Close / Active (30 min) it spaces the tick's nudges, but an urgent nudge or
// another kind of text can come sooner, so the line says "usually" there.
export function gapText(lim) {
  const hard = lim.level === 'max' || lim.spacing_min > 30
  return hard ? `at least ${lim.spacing_min} min apart` : `nudges usually at least ${lim.spacing_min} min apart`
}

// 0.4.2: Ruby keeps a share of the day for the day plan's nudges and agreed check-ins; the
// numbers are Ruby's own (``limits.cap`` = the nudges' share, ``limits.reserve`` = kept). Older Ruby: no clause.
export function reserveText(lim) {
  return typeof lim.reserve === 'number' && lim.reserve > 0 && typeof lim.day_cap === 'number'
    ? ` (nudges up to ${lim.cap}, ${lim.reserve} kept for your plan and check-ins)`
    : ''
}

export function sliderLabel(intensity) {
  return intensity && intensity.schedule && intensity.schedule.length ? 'Outside your schedule' : 'All day (no schedule set)'
}

export const UNSAVED_TEXT = 'Unsaved changes \u2014 click Review changes, then Confirm.'
export const UNSAVED_CONFIRM_TEXT = 'Unsaved changes \u2014 click Confirm to save them.'

// A dirty page asks before the browser leaves it. Not inside the Electron desktop app: there a cancelled
// beforeunload silently blocks closing / reloading the whole window (no dialog), so the visible hint is the warning.
export function beforeUnloadAllowed() {
  return typeof window !== 'undefined' && typeof navigator !== 'undefined' && !/Electron\//.test(navigator.userAgent || '')
}

// W2: the zone every time on the v4 page is shown in: the one Ruby reports it runs on now (status v4.timezone,
// from the effective hours), else the saved v4 hours zone, else Ruby's describe default. Never the device's zone,
// and never a draft zone that is not saved yet. Unknown / unloadable names fall through to the next source.
export function v4Zone(st, desc) {
  const saved = st && st.settings && st.settings.schema === SCHEMA_V4 && st.settings.hours ? st.settings.hours.timezone : null
  for (const z of [st && st.v4 ? st.v4.timezone : null, saved, desc && desc.runtime_timezone]) if (zoneFormatter(z)) return z
  return desc && desc.runtime_timezone
}

// W2: the hours card's time zone line. The draft zone is what the card's start/end times mean; when it differs from
// the zone Ruby runs on, say that it applies only after a save Ruby confirms and that scheduled jobs follow it only
// after the operator's explicit `rubyctl reschedule` (a save never moves jobs).
export function zoneNote(draftZone, runningZone) {
  if (!draftZone || draftZone === runningZone) return null
  return `Not saved yet: after you save, Ruby uses ${draftZone} for these hours (now ${runningZone}). Ruby\u2019s scheduled jobs keep ${runningZone} until the operator runs rubyctl reschedule on the Mac.`
}

export function V4Board({ ctx, desc, st, reload }) {
  const tz = v4Zone(st, desc)
  const [draft, setDraft] = useState(() => v4DraftFrom(st, desc))
  const [dirty, setDirty] = useState(false)
  const [confirm, setConfirm] = useState(null)
  const [ask, setAsk] = useState(null)         // { action, hours, hold }: Stop for today / Pause / Resume waiting for Confirm
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [pauseH, setPauseH] = useState(1)
  const [jn, setJn] = useState({ level: 'max', minutes: 120 })
  const [newRule, setNewRule] = useState({ days: 'all', start: '08:00', end: '17:00', level: 'max' })
  const live = useRef(true)
  useEffect(() => () => { live.current = false }, [])
  useEffect(() => { if (!dirty) setDraft(v4DraftFrom(st, desc)) }, [st, desc])
  useEffect(() => {
    if (!dirty || !beforeUnloadAllowed()) return undefined
    const onLeave = (ev) => { ev.preventDefault(); ev.returnValue = ''; return '' }
    window.addEventListener('beforeunload', onLeave)
    return () => window.removeEventListener('beforeunload', onLeave)
  }, [dirty])

  const edit = (fn) => { setDraft((x) => fn(structuredCloneSafe(x))); setDirty(true); setConfirm(null) }
  const err = (x) => `${x.code}${V4_CODE_TEXT[x.code] ? ' \u2014 ' + V4_CODE_TEXT[x.code] : ''}${x.conflicts ? ' (' + x.conflicts.join(', ') + ')' : ''}`
  const v = st.v4 || null
  const base = typeof st.revision === 'number' ? st.revision : (st.settings ? st.settings.revision : 0)
  // An open Confirm is bound to the revision it was reviewed on, and an open Stop/Pause/Resume question to the hold
  // state it was asked on: a poll that brings another one withdraws it (fail closed; the draft is kept).
  useEffect(() => {
    if (confirm && confirm.base_revision !== base) {
      setConfirm(null)
      setMsg({ tone: 'warn', text: `Ruby\u2019s settings changed since you reviewed them (now rev ${base}). Nothing was saved; your changes are kept. Review again.` })
    }
  }, [base])
  const holdKey = JSON.stringify(st.hold || null)
  useEffect(() => {
    if (ask && ask.hold !== holdKey) {
      setAsk(null)
      setMsg({ tone: 'warn', text: 'Ruby\u2019s pause state changed since you asked. Nothing was done; choose again.' })
    }
  }, [holdKey])

  const review = async () => {
    if (draft.upgradeRefused) return
    if (!zoneFormatter(draft.hours.timezone)) {
      setMsg({ tone: 'bad', text: `Not saved: ${err({ code: 'invalid:hours_timezone' })}` })
      return
    }
    const settings = v4SettingsFromDraft(draft, Date.now(), v && v.today ? v.today.end : null)
    setBusy(true); setMsg(null)
    try {
      const pv = await ctx.rest('/preview', { method: 'POST', body: { target_profile: TARGET, base_revision: base, settings } })
      if (!live.current) return
      if (!pv.effects || pv.effects.permissions_change !== false || !pv.effects.week) {
        setMsg({ tone: 'bad', text: 'Ruby did not confirm these settings in its preview, so they cannot be saved. Nothing was saved.' })
        return
      }
      setConfirm({ ...pv, settings, base_revision: base })
    } catch (ex) {
      if (live.current) setMsg({ tone: 'bad', text: `Not saved: ${err(parseRestError(ex))}` })
    } finally { if (live.current) setBusy(false) }
  }
  const commit = async () => {
    if (!confirm) return
    setBusy(true)
    try {
      const r = await ctx.rest('/commit', { method: 'POST', body: { target_profile: TARGET, intent: confirm.intent,
        base_revision: confirm.base_revision, digest: confirm.digest, settings: confirm.settings } })
      if (!live.current) return
      setConfirm(null); setDirty(false)
      setMsg({ tone: 'ok', text: `Saved rev ${r.revision}. Ruby applies it at its next look; this page says Loaded once Ruby confirms.` })
      await reload(true)
    } catch (ex) {
      if (!live.current) return
      setConfirm(null)
      setMsg({ tone: 'bad', text: `Not saved: ${err(parseRestError(ex))}` })
    } finally { if (live.current) setBusy(false) }
  }
  const runControl = async (action, hours) => {
    setAsk(null)
    setBusy(true)
    try {
      const body = { target_profile: TARGET, action, ...(action === 'pause' ? { hours } : {}) }
      const it = await ctx.rest('/control/intent', { method: 'POST', body })
      const r = await ctx.rest('/control', { method: 'POST', body: { ...body, intent: it.intent } })
      if (!live.current) return
      const text = { hold_set: action === 'stop_today' ? `Stopped until ${rt(r.expires_at, tz)}; pending asks cancelled.` : `Paused until ${rt(r.expires_at, tz)}.`,
        hold_kept: 'An operator hold is already on; nothing changed.', lifted: 'Resumed.', none: 'Ruby was not paused.',
        refused: 'Held by the operator \u2014 only rubyctl on the Mac can lift it.' }[r.outcome] || r.outcome
      setMsg({ tone: r.outcome === 'refused' || r.outcome === 'hold_kept' ? 'warn' : 'ok', text })
      await reload(false)
    } catch (ex) {
      if (live.current) setMsg({ tone: 'bad', text: `Not done: ${err(parseRestError(ex))}` })
    } finally { if (live.current) setBusy(false) }
  }

  const d = draft
  const hold = st.hold || { held: false }
  const c = st.counters || {}
  const lvlIdx = LEVELS5.indexOf(d.intensity.default)
  const rightNow = !v ? 'Right now: not reported.' : v.off_now && v.until
    ? `Right now: an Off hour \u2014 quiet until ${rt(v.today && v.until === v.today.end && v.next_start ? v.next_start : v.until, tz)}.`
    : !v.hours_open
    ? `Right now: outside Ruby\u2019s hours${v.next_start ? ` \u2014 back at ${rt(v.next_start, tz)}` : ''}.`
    : `Right now: ${NAME5[v.level] || v.level}${v.until ? ` until ${rt(v.until, tz)}` : ''} \u00b7 ${c.counted_today ?? '?'} of ${c.day_cap ?? '?'} texts today${st.next_check ? ` \u00b7 next look ${rt(st.next_check, tz)}` : ''}`
  const rowsSpec = d.perDay ? DAYS.map((x) => [DAY_LABEL[x], [x]]) : [['Weekdays', WEEKDAYS], ['Weekends', WEEKENDS]]
  const setHours = (days, key, val) => edit((x) => { for (const day of days) { const cur = x.hours.days[day] === 'off' ? { start: '08:00', end: '22:00' } : x.hours.days[day]; x.hours.days[day] = { ...cur, [key]: val } } return x })
  const setOff = (days, off) => edit((x) => { for (const day of days) x.hours.days[day] = off ? 'off' : { start: '08:00', end: '22:00' } ; return x })
  const firstOpen = (days) => days.map((x) => d.hours.days[x]).find((w) => w !== 'off')

  const hoursCard = e('section', { className: 'rc-card rc-span', 'aria-label': 'When is Ruby on' },
    e('h2', null, 'When is Ruby on?'),
    e('p', { className: 'rc-muted', 'data-rc': 'hours-zone' }, `Time zone: ${d.hours.timezone}. Outside these hours Ruby is fully quiet: no looks, no texts.`),
    e('div', { className: 'rc-row' },
      e('label', { htmlFor: 'rc-hours-tz' }, 'Change time zone '),
      sel({ id: 'rc-hours-tz', name: 'hours-timezone', value: d.hours.timezone, disabled: busy || !!d.upgradeRefused,
        onChange: (ev) => { const z = ev.target.value; edit((x) => { x.hours.timezone = z; return x }) } },
      hoursZones(d.hours.timezone).map((z) => [z, z]))),
    zoneNote(d.hours.timezone, tz) ? e('p', { className: 'rc-note', 'data-zone-note': 'true' }, zoneNote(d.hours.timezone, tz)) : null,
    ...rowsSpec.map(([label, days]) => {
      const w = firstOpen(days)
      const allOff = days.every((x) => d.hours.days[x] === 'off')
      return e('div', { key: label, className: 'rc-win', 'data-row': label },
        e('span', null, label),
        allOff ? e('span', { className: 'rc-muted' }, 'Off') : sel({ name: `start-${label}`, value: w ? w.start : '08:00', disabled: busy, onChange: (ev) => setHours(days, 'start', ev.target.value) }, timeOptions(0, 1410).map((t) => [t, t])),
        allOff ? e('span', null, '') : e('span', null, 'to'),
        e('span', { className: 'rc-row' },
          allOff ? null : sel({ name: `end-${label}`, value: w ? w.end : '22:00', disabled: busy, onChange: (ev) => setHours(days, 'end', ev.target.value) }, timeOptions(30, 1440).map((t) => [t, t])),
          e('label', { className: 'rc-check' }, e('input', { type: 'checkbox', name: `off-${label}`, checked: allOff, disabled: busy, onChange: (ev) => setOff(days, ev.target.checked) }), e('span', null, 'Off'))))
    }),
    e('button', { type: 'button', disabled: busy || (d.perDay && needsPerDay(d.hours, d.intensity)), onClick: () => edit((x) => { x.perDay = !x.perDay; return x }) }, d.perDay ? 'Weekdays and weekends' : 'Set each day separately'),
    d.perDay && needsPerDay(d.hours, d.intensity) ? e('p', { className: 'rc-muted', 'data-perday-why': 'true' }, 'Some days differ from the others in their row, so the per-day view stays on until they match again.') : null,
    e('label', { className: 'rc-check' }, e('input', { type: 'checkbox', name: 'busy', checked: d.hours.busy_suppression, disabled: busy, onChange: (ev) => edit((x) => { x.hours.busy_suppression = ev.target.checked; return x }) }),
      e('span', null, 'Hold texts while my calendar shows me busy')))

  const inForce = inForceText(st, tz)
  const sliderCard = e('section', { className: 'rc-card rc-span', 'aria-label': 'How closely' },
    e('h2', null, 'How closely should Ruby keep up with you?'),
    inForce ? e('p', { className: 'rc-in-force', 'data-in-force': 'true' }, inForce) : null,
    e('label', { className: 'rc-slider-label', htmlFor: 'rc-level', 'data-slider-label': 'true' }, sliderLabel(d.intensity),
      d.intensity.schedule.length ? e('span', { className: 'rc-muted' }, ' \u2014 your schedule and \u201cJust for now\u201d take over when they apply') : null),
    e('input', { type: 'range', id: 'rc-level', name: 'level', min: 0, max: 4, step: 1, value: lvlIdx < 0 ? 3 : lvlIdx, disabled: busy, 'aria-valuetext': NAME5[d.intensity.default],
      onChange: (ev) => edit((x) => { x.intensity.default = LEVELS5[Number(ev.target.value)]; x.intensity.custom = null; return x }) }),
    e('div', { className: 'rc-stops', style: { '--rc-n': 5 } }, ...LEVELS5.map((l) => e('span', { key: l, 'data-on': String(l === d.intensity.default) }, NAME5[l]))),
    e('p', { className: 'rc-level-text' }, levelSentence(desc, d.intensity.default)),
    e('div', { className: 'rc-rules', 'aria-label': 'Different level at certain times' },
      e('p', { className: 'rc-muted' }, d.intensity.schedule.length ? 'A different level at certain times:' : 'Use a different level at certain times (or use the hour strip under Advanced).'),
      e('ul', { className: 'rc-list' }, ...d.intensity.schedule.map((r, i) => e('li', { key: i, 'data-rule': i },
        `${daysText(r.days)} ${r.start}\u2013${r.end} ${NAME5[r.level]} `,
        e('button', { type: 'button', disabled: busy, onClick: () => edit((x) => { x.intensity.schedule.splice(i, 1); return x }) }, 'Remove')))),
      e('div', { className: 'rc-row' },
        sel({ name: 'rule-days', value: newRule.days, onChange: (ev) => setNewRule({ ...newRule, days: ev.target.value }) }, [['all', 'Every day'], ['wk', 'Weekdays'], ['we', 'Weekends']]),
        sel({ name: 'rule-start', value: newRule.start, onChange: (ev) => setNewRule({ ...newRule, start: ev.target.value }) }, timeOptions(0, 1380, 60).map((t) => [t, t])),
        sel({ name: 'rule-end', value: newRule.end, onChange: (ev) => setNewRule({ ...newRule, end: ev.target.value }) }, timeOptions(60, 1440, 60).map((t) => [t, t])),
        sel({ name: 'rule-level', value: newRule.level, onChange: (ev) => setNewRule({ ...newRule, level: ev.target.value }) }, STRIP.map((l) => [l, NAME5[l]])),
        e('button', { type: 'button', disabled: busy, onClick: () => edit((x) => {
          const days = newRule.days === 'wk' ? WEEKDAYS : newRule.days === 'we' ? WEEKENDS : DAYS
          const g = gridFromRules(x.hours, x.intensity)
          for (const day of days) for (let i = 0; i < HALVES; i++) if (g[day][i] !== null && i * 30 >= mins(newRule.start) && i * 30 < mins(newRule.end)) g[day][i] = newRule.level
          x.intensity.schedule = rulesFromGrid(x.hours, x.intensity.default, g)
          return x
        }) }, '+ Add a time'))))

  const ovr = d.clearOverride ? null : d.keepOverride
  const ovrLive = ovr && Date.parse(ovr.expires_at) > Date.now()
  const justCard = e('section', { className: 'rc-card rc-span', 'aria-label': 'Just for now' },
    e('h2', null, 'Just for now'),
    ovrLive && !d.justNow ? e('p', null, `${NAME5[ovr.level]} until ${rt(ovr.expires_at, tz)} (ends by itself). `,
      e('button', { type: 'button', disabled: busy, onClick: () => edit((x) => { x.clearOverride = true; return x }) }, 'End it now')) : null,
    e('div', { className: 'rc-row' }, 'Set level to ',
      sel({ name: 'jn-level', value: jn.level, disabled: busy, onChange: (ev) => setJn({ ...jn, level: ev.target.value }) }, LEVELS5.map((l) => [l, NAME5[l]])),
      ' for ',
      sel({ name: 'jn-minutes', value: String(jn.minutes), disabled: busy, onChange: (ev) => setJn({ ...jn, minutes: ev.target.value === 'end' ? 'end' : Number(ev.target.value) }) },
        [...JUST_MINUTES.map((m) => [String(m), `${m / 60} hour${m > 60 ? 's' : ''}`]), ['end', 'the rest of today\u2019s hours']]),
      e('button', { type: 'button', disabled: busy, onClick: () => edit((x) => { x.justNow = { ...jn }; x.clearOverride = false; return x }) }, d.justNow ? 'Chosen' : 'Choose'),
      d.justNow ? e('button', { type: 'button', disabled: busy, onClick: () => edit((x) => { x.justNow = null; return x }) }, 'Cancel') : null),
    e('p', { className: 'rc-muted' }, 'Ends by itself. Ruby\u2019s hours and Off hours still win.'))

  const stripRows = d.perDay ? DAYS.map((x) => [DAY_LABEL[x], [x]]) : [['Weekdays', WEEKDAYS], ['Weekends', WEEKENDS]]
  const strip = e('section', { className: 'rc-card rc-span', 'aria-label': 'Day by hour' },
    e('h3', null, 'Day by hour'),
    e('p', { className: 'rc-muted' }, 'Step any hour down or up. Off = quiet for that hour. Grey hours are outside Ruby\u2019s hours.'),
    ...stripRows.map(([label, days]) => {
      const cells = rowCells(d.hours, d.intensity, days)
      return e('div', { key: label, className: 'rc-strip', 'data-row': label },
        e('span', { className: 'rc-strip-label' }, label),
        ...cells.filter((cl) => cl.level !== null || (cl.h >= 6 && cl.h < 24)).map((cl) => e('div', { key: cl.h, className: 'rc-cell', 'data-hour': cl.h, 'data-level': cl.level || 'outside', 'data-mixed': String(cl.mixed) },
          e('span', { className: 'rc-cell-h' }, clock12(cl.h * 60).replace(':00', '')),
          e('span', { className: 'rc-cell-l' }, cl.level ? NAME5[cl.level] : '\u2014'),
          e('span', { className: 'rc-cell-b' },
            e('button', { type: 'button', 'aria-label': `${label} ${cl.h}:00 down`, disabled: busy || cl.level === null || cl.level === 'off', onClick: () => edit((x) => { x.intensity = stepHour(x.hours, x.intensity, days, cl.h, -1); return x }) }, '\u2212'),
            e('button', { type: 'button', 'aria-label': `${label} ${cl.h}:00 up`, disabled: busy || cl.level === null || cl.level === 'max', onClick: () => edit((x) => { x.intensity = stepHour(x.hours, x.intensity, days, cl.h, 1); return x }) }, '+')))))
    }),
    e('ul', { className: 'rc-list rc-strip-summary' }, ...(d.perDay ? DAYS : ['mon', 'sat']).map((x) => e('li', { key: x }, `${d.perDay ? DAY_LABEL[x] : (x === 'mon' ? 'Weekdays' : 'Weekends')}: ${daySummary(d.hours, d.intensity, x).join(' \u00b7 ') || 'Off'}`))))

  const ft = d.follow
  const tm = ft.timings || desc.timings_default
  const tb = desc.timings_bounds || {}
  const stepOpts = (k, unit) => { const [lo, hi, s] = tb[k] || [30, 720, 30]; const o = []; for (let m = lo; m <= hi; m += s) o.push([String(m), unit(m)]); return o }
  const advanced = e('details', { className: 'rc-card rc-span rc-adv' },
    e('summary', null, 'Advanced'),
    strip,
    e('section', { 'aria-label': 'Follow-through style' }, e('h3', null, 'Follow-through style'),
      ...FOLLOW_ROWS.map(([k, label, hint]) => e('label', { key: k, className: 'rc-check' },
        e('input', { type: 'checkbox', name: `ft-${k}`, checked: !!ft[k], disabled: busy, onChange: (ev) => edit((x) => { x.follow[k] = ev.target.checked; return x }) }),
        e('span', null, label, e('span', { className: 'rc-muted' }, k === 'one_thing' ? hint.replace('(3 h)', `(${tm.one_thing_window_min / 60} h)`) : hint)))),
      e('div', { className: 'rc-row' }, 'Tone ', sel({ name: 'tone', value: ft.tone, disabled: busy, onChange: (ev) => edit((x) => { x.follow.tone = ev.target.value; return x }) }, (desc.tones || []).map((t) => [t, TONE_LABEL[t] || t]))),
      Array.isArray(desc.check_in_styles) && desc.check_in_styles.length
        ? e('div', { className: 'rc-row', 'data-check-in-style': checkInStyleOf(ft, desc) }, e('label', { htmlFor: 'rc-check-in-style' }, 'Check-ins '),
          sel({ id: 'rc-check-in-style', name: 'check-in-style', value: checkInStyleOf(ft, desc), disabled: busy, onChange: (ev) => edit((x) => { x.follow.check_in_style = ev.target.value; return x }) },
            desc.check_in_styles.map((k) => [k, CHECK_IN_STYLE_LABEL[k] || k])))
        : null,
      Array.isArray(desc.check_in_styles) && desc.check_in_styles.length ? e('p', { className: 'rc-muted', 'data-check-in-note': 'true' }, CHECK_IN_STYLE_NOTE) : null,
      e('div', { className: 'rc-row' }, 'One-thing window ', sel({ name: 'one-thing-window', value: String(tm.one_thing_window_min), disabled: busy, onChange: (ev) => edit((x) => { x.follow.timings = { ...tm, one_thing_window_min: Number(ev.target.value) }; return x }) }, stepOpts('one_thing_window_min', (m) => `${m / 60} h`))),
      e('div', { className: 'rc-row' }, 'Remind me after ', sel({ name: 'reminder-after', value: String(tm.reminder_after_min), disabled: busy, onChange: (ev) => edit((x) => { x.follow.timings = { ...tm, reminder_after_min: Number(ev.target.value) }; return x }) }, stepOpts('reminder_after_min', (m) => `${m} min`)))),
    e('section', { 'aria-label': 'Limits that never change' }, e('h3', null, 'Limits that never change'),
      e('p', { className: 'rc-muted' }, `At most ${desc.hard_ceiling.weekday} texts a weekday, ${desc.hard_ceiling.weekend} a weekend day, ${desc.hard_ceiling.per_hour} an hour, at least ${desc.hard_ceiling.min_gap_min} min apart. Stop, Hold and Pause always win. Nothing is sent outside Ruby\u2019s hours. Controls never change what Ruby may read or do.`)),
    e('section', { 'aria-label': 'Permissions' }, e('h3', null, 'Permissions and sources (read-only)'),
      e('p', { className: 'rc-muted' }, (st.permissions && st.permissions.note) || 'Not reported.')))

  const heldText = hold.held ? (hold.by === 'operator' ? 'Held by the operator' : hold.command === 'stop_today' ? `Stopped until ${rt(hold.expires_at, tz)}` : `Paused until ${rt(hold.expires_at, tz)}`) : 'Running'
  const loadText = st.settings && st.loaded ? `Settings loaded (rev ${st.settings.revision})` : st.settings ? `Saved rev ${st.settings.revision} \u00b7 waiting for Ruby` : 'Using installed behaviour'
  return e('div', { className: 'rc-v4', 'data-v4': 'true' },
    e('div', { className: 'rc-head' }, e('span', { className: 'rc-chip', 'data-tone': hold.held ? 'warn' : 'ok' }, heldText), e('span', { className: 'rc-chip' }, loadText)),
    e('p', { className: 'rc-now' }, rightNow),
    msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: 'status' }, msg.text) : null,
    d.upgrading && !d.upgradeRefused ? e('div', { className: 'rc-msg', 'data-tone': 'warn' }, 'Your current settings are shown in the new layout, as Ruby itself converts them (Do-not-disturb times and a running temporary level included). Saving here stores them in the new format (Ruby previews it first).') : null,
    d.upgradeRefused ? e('div', { className: 'rc-msg', 'data-tone': 'bad', 'data-upgrade-refused': d.upgradeRefused }, `Ruby cannot move your current settings to the new format from this page (${d.upgradeRefused}), so nothing can be saved here. Use the installer's settings step (apply_v4.py --migrate-only) instead. What you see is only an approximation of your current settings.`) : null,
    e('div', { className: 'rc-row', 'aria-label': 'Pause' }, ...(ask ? [
      e('span', null, { pause: `Pause Ruby for ${ask.hours} h?`, stop_today: 'Stop Ruby for the rest of today and cancel pending asks?', resume: 'Resume Ruby now?' }[ask.action]),
      e('button', { type: 'button', 'data-kind': ask.action === 'stop_today' ? 'danger' : 'primary', disabled: busy, onClick: () => runControl(ask.action, ask.hours) },
        { pause: 'Confirm pause', stop_today: 'Confirm stop', resume: 'Confirm resume' }[ask.action]),
      e('button', { type: 'button', disabled: busy, onClick: () => setAsk(null) }, 'Cancel')
    ] : [
      sel({ name: 'pause-hours', value: String(pauseH), disabled: busy, onChange: (ev) => setPauseH(Number(ev.target.value)) }, (desc.pause_hours ? Array.from({ length: desc.pause_hours[1] - desc.pause_hours[0] + 1 }, (_, i) => i + desc.pause_hours[0]) : [1]).map((h) => [String(h), `${h} h`])),
      e('button', { type: 'button', disabled: busy, onClick: () => setAsk({ action: 'pause', hours: pauseH, hold: holdKey }) }, 'Pause'),
      e('button', { type: 'button', 'data-kind': 'danger', disabled: busy, onClick: () => setAsk({ action: 'stop_today', hold: holdKey }) }, 'Stop for today'),
      e('button', { type: 'button', disabled: busy || !hold.held || hold.liftable_from_ui === false, onClick: () => setAsk({ action: 'resume', hold: holdKey }) }, 'Resume')])),
    e('div', { className: 'rc-grid' }, sliderCard, hoursCard, justCard, acceptanceCard(st), advanced),
    confirm ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alertdialog', 'aria-label': 'Confirm' },
      e('p', null, v4ConfirmText(confirm)),
      e('ul', { className: 'rc-list rc-confirm-week' }, ...Object.entries(confirm.effects.week).map(([k, lines]) => e('li', { key: k }, `${DAY_LABEL[k]}: ${lines.join(' \u00b7 ') || 'Off'}`))),
      e('div', { className: 'rc-row' }, e('button', { type: 'button', 'data-kind': 'primary', disabled: busy, onClick: commit }, 'Confirm'),
        e('button', { type: 'button', disabled: busy, onClick: () => setConfirm(null) }, 'Back'))) : null,
    dirty ? e('p', { className: 'rc-unsaved', role: 'status', 'data-unsaved': 'true' }, confirm ? UNSAVED_CONFIRM_TEXT : UNSAVED_TEXT) : null,
    e('div', { className: 'rc-bar' },
      e('button', { type: 'button', disabled: busy || !dirty, onClick: () => { setDraft(v4DraftFrom(st, desc)); setDirty(false); setConfirm(null) } }, 'Revert'),
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || (!dirty && !d.upgrading) || !!d.upgradeRefused, onClick: review }, 'Review changes')))
}

function confirmText(c, runningBoost) {
  const fx = c.effects || {}
  const yn = (v) => (v === false ? 'no' : v === true ? 'YES' : 'not reported')
  let t = `Ruby checked these settings (digest ${String(c.digest).slice(0, 8)}\u2026) for revision ${c.base_revision + 1}. Permissions change: ${yn(fx.permissions_change)}.`
  const sb = fx.support_budget
  if (c.settings.support_boost && sb && sb.nudges) {
    const n = sb.nudges
    t += ` Max support until ${fmtTime(sb.expires_at)}: at most ${n.weekday} per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart; then ${backTo(sb)}. Quiet hours change: ${yn(sb.quiet_override)}.`
  } else if (runningBoost && !c.settings.support_boost) {
    t += ' Max support ends when this is saved.'
  }
  const sc = fx.support_schedule
  if (c.settings.support_schedule && sc && sc.nudges) {
    const n = sc.nudges
    t += ` Max support every day ${sc.start}\u2013${sc.end}: at most ${n.weekday} per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart; outside those hours ${backTo(sc)}. Quiet hours change: ${yn(sc.quiet_override)}.`
  } else if (c.hadSchedule && !c.settings.support_schedule) {
    t += ' Daily Max support hours end when this is saved.'
  }
  return t
}

function structuredCloneSafe(v) {
  return JSON.parse(JSON.stringify(v))
}

// ---------------------------------------------------------------- v5 (0.5.0): Goals, Ideas, Steering, Activity
// Served by Ruby's separate entry ruby_controls_goals.py through /v5/state; writes are preview -> nonce -> commit
// per kind (goals / steering). With a Ruby that has no v5 entry the page is exactly the v1-v4 page (no tabs).
function sectionIcon(id) {
  const paths = {
    today: 'M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
    goals: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 12h.1',
    ideas: 'M9 17c0-4-4-4-4-9a7 7 0 0 1 14 0c0 5-4 5-4 9zM9 20h6m-4 2h2',
    steering: 'M3 7h3m6 0h9M3 17h9m6 0h3M12 7a3 3 0 1 1-6 0 3 3 0 1 1 6 0M18 17a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    activity: 'M2 12h5l3-9 4 18 3-9h5',
    missions: 'M5 21V4m0 0h12l-2.5 4L17 12H5',
    providers: 'M4 6h16M4 12h16M4 18h16M8 4v4m8 2v4m-6 2v4',
    health: 'M12 21 4 13C-3 5 7-1 12 6c5-7 15-1 8 7Z',
    finance: 'M3 19h18M5 15l6-6 3 3 6-7m-6 0h6v6',
    completed: 'M4 12l5 5L20 6'
  }
  return e('svg', { className:'rc-icon', width:18, height:18, viewBox:'0 0 24 24', fill:'none', stroke:'currentColor', strokeWidth:2, strokeLinecap:'round', strokeLinejoin:'round', 'aria-hidden':true }, e('path',{d:Object.hasOwn(paths,id) ? paths[id] : paths.goals}))
}
const V5_TABS = [['today', 'Today'], ['goals', 'Goals'], ['ideas', 'Ideas'], ['steering', 'Steering'], ['activity', 'Activity']]
const V5_CODE_TEXT = {
  goals_off: 'Goals are off in Ruby (controls/goals.json). Nothing was changed.',
  stale_revision: 'Changed elsewhere since you reviewed it. Reload and review again.',
  digest_mismatch: 'What you confirmed is not what was previewed. Review again.',
  intent_expired: 'The review expired. Review again.', intent_invalid: 'The review is no longer valid. Review again.',
  steering_secret: 'The text looks like it contains a secret (password, key or token). Remove it.',
  work_content: 'The text echoes a protected work record. Keep work details out of it.',
  work_text: 'The text echoes a protected work record. Keep work details out of it.',
  not_found: 'Not found (it may have been deleted elsewhere).', needs_v5: 'Needs Ruby with Goals (v5).',
  goal_closed: 'This goal is closed.', title_too_long: 'Title is too long.', text_too_long: 'Text is too long.',
  unsupported_topology: TOPOLOGY_TEXT, contract_mismatch: CONTRACT_TEXT
}
const MOMENTUM_LABEL = { on_track: 'On track', at_risk: 'At risk', behind: 'Behind', unknown: 'No status yet' }
const MOMENTUM_TONE = { on_track: 'ok', at_risk: 'warn', behind: 'bad' }
export const v5ErrText = (x) => `${x.code}${V5_CODE_TEXT[x.code] ? ' \u2014 ' + V5_CODE_TEXT[x.code] : ''}${x.field ? ' (' + x.field + ')' : ''}`
const unknown = (code) => `Unknown (${code || 'not_reported'})`
const day = (iso) => (typeof iso === 'string' && iso.length >= 10 ? iso.slice(0, 10) : '\u2014')
const when = (iso) => (typeof iso === 'string' ? fmtTime(iso) : '\u2014')

export function goalLine(g) {
  const bits = [g.category]
  if (g.target_date) bits.push(`by ${g.target_date}`)
  if (g.milestones_total) bits.push(`${g.milestones_done}/${g.milestones_total} milestones`)
  bits.push(`${g.entries} update${g.entries === 1 ? '' : 's'}${g.entries ? ', last ' + day(g.last_entry_at) : ''}`)
  if (g.status !== 'active' && g.status !== 'completed') bits.push(g.status)
  if (g.notes_changed_outside) bits.push('notes edited outside Ruby')
  return bits.join(' \u00b7 ')
}

export function jobStateText(j) {
  if (j.state === 'paused') return 'paused'
  if (j.state === 'failed') return `failed (${j.last_status || 'error'})${j.failure_streak ? ` \u00b7 ${j.failure_streak} in a row` : ''}`
  if (j.state === 'ok') return 'ok'
  if (j.state === 'not_run') return 'not run yet'
  return unknown(j.state)
}

export function inboxText(ib) {
  if (!ib) return unknown()
  if (ib.state === 'ok') return `Scanned ${when(ib.last_check_at)} \u00b7 ${ib.items == null ? 'count unknown' : ib.items + ' item' + (ib.items === 1 ? '' : 's')}`
  if (ib.state === 'dark') return `Not scanned since ${ib.last_ok_at ? when(ib.last_ok_at) : 'any recent check'}${ib.code ? ' (' + ib.code + ')' : ''}`
  if (ib.state === 'failed') return `Last scan failed (${ib.code || 'error'}) at ${when(ib.last_check_at)}`
  if (ib.state === 'not_configured') return 'Mail is not among the sources Ruby checks'
  return unknown(ib.code)
}

export function ControlsRoot({ ctx }) {
  const profile = useValue(host.state.profile)
  const [tab, setTab] = useState('today')
  const [v5, setV5] = useState(null)
  const [ms, setMs] = useState(null)   // Missions: null = this backend has no missions route (older Controls)
  const seq = useRef(0)
  const mseq = useRef(0)
  const mflight = useRef(0)   // Missions reads still running: a poll never stacks another adapter run on a slow host
  const load5 = useCallback(async () => {
    if (host.state.profile.get() !== TARGET) return
    const n = ++seq.current
    const p = host.state.profile.get()
    try {
      const r = await ctx.rest('/v5/state')
      if (n !== seq.current || host.state.profile.get() !== p) return
      // A poll that fails (or answers without a usable v5) while the tabs are live keeps the last good state on
      // screen, marked stale: unsaved Goals/Steering text survives and writes stay blocked until Ruby answers again.
      setV5((cur) => (r && r.v5 && r.v5.ok ? { desc: r.v5.describe, st: r.v5.status }
        : cur && !cur.off ? { ...cur, stale: (r && r.v5 && r.v5.code) || 'needs_v5' } : { off: (r && r.v5 && r.v5.code) || 'needs_v5' }))
    } catch (err) {
      const code = parseRestError(err).code || 'needs_v5'
      if (n === seq.current) setV5((cur) => (cur && !cur.off ? { ...cur, stale: code } : { off: code }))
    }
  }, [ctx])
  // Missions: a separate section with its own route. A failed poll keeps the last good view, marked stale (writes
  // blocked); a backend without the route (404) shows no Missions tab at all.
  const loadMs = useCallback(async (poll = false) => {
    if (host.state.profile.get() !== TARGET || (poll === true && mflight.current > 0)) return
    const n = ++mseq.current
    const p = host.state.profile.get()
    mflight.current += 1
    try {
      const r = await ctx.rest('/missions/state')
      if (n !== mseq.current || host.state.profile.get() !== p) return
      const m = r && r.scope && r.scope.state === 'ruby' && r.missions && typeof r.missions === 'object' ? r.missions : null
      setMs((cur) => (m ? { m } : cur ? { ...cur, stale: (r && r.scope && r.scope.state) || 'unreachable' } : null))
    } catch (err) {
      if (n !== mseq.current) return
      const x = parseRestError(err)
      setMs((cur) => (cur ? { ...cur, stale: x.code || 'unreachable' } : null))
    } finally { mflight.current -= 1 }
  }, [ctx])
  // Provider choices: a separate section with its own route, like Missions. A backend without the route (404) shows
  // no Choices tab at all; a failed poll keeps the last good view, marked stale (changes blocked).
  const [pvs, setPvs] = useState(null)
  const pseq = useRef(0)
  const pflight = useRef(0)
  const loadPv = useCallback(async (poll = false) => {
    if (host.state.profile.get() !== TARGET || (poll === true && pflight.current > 0)) return
    const n = ++pseq.current
    const pr = host.state.profile.get()
    pflight.current += 1
    try {
      const r = await ctx.rest('/providers/state')
      if (n !== pseq.current || host.state.profile.get() !== pr) return
      const got = r && r.scope && r.scope.state === 'ruby' && r.providers && typeof r.providers === 'object' ? r.providers : null
      setPvs((cur) => (got ? { p: got } : cur ? { ...cur, stale: (r && r.scope && r.scope.state) || 'unreachable' } : null))
    } catch (err) {
      if (n !== pseq.current) return
      const x = parseRestError(err)
      setPvs((cur) => (cur ? { ...cur, stale: x.code || 'unreachable' } : null))
    } finally { pflight.current -= 1 }
  }, [ctx])
  useEffect(() => {
    seq.current += 1
    mseq.current += 1
    pseq.current += 1
    setTab('today')
    setV5(null)
    setMs(null)
    setPvs(null)
    if (profile === TARGET) { load5(); loadMs(); loadPv() }
    return undefined
  }, [profile, load5, loadMs, loadPv])
  // Opening Missions always re-reads Ruby: a Stop or Pause pressed on Today must show there at once, not at the
  // next poll (the backend refuses enabling either way; this keeps the page from looking more permissive).
  useEffect(() => { if (tab === 'missions') loadMs() }, [tab, loadMs])
  useEffect(() => { if (tab === 'providers') loadPv() }, [tab, loadPv])
  const live5 = !!(v5 && !v5.off)
  const liveMs = !!ms
  const livePv = !!pvs
  useEffect(() => {
    if (tab === 'today' || !(live5 || liveMs || livePv)) return undefined
    const stop = ctx.setInterval(() => (tab === 'missions' ? loadMs(true) : tab === 'providers' ? loadPv(true) : load5()), POLL_MS)
    return () => { if (typeof stop === 'function') stop() }
  }, [tab, live5, liveMs, livePv, ctx, load5, loadMs, loadPv])
  // Until v5 has answered (ok or not) the tab bar is not drawn, so it never grows under the pointer.
  if (profile !== TARGET || (!live5 && !liveMs && !livePv) || v5 === null) {
    const off = profile === TARGET && v5 && v5.off ? e('div', { className: 'rc-tabs' }, e('span', { className: 'rc-v5-off' },
      `Goals, Ideas, Steering: ${v5.off === 'needs_v5' ? V5_CODE_TEXT.needs_v5 : unknown(v5.off)}`)) : null
    return e('div', null, off, e(ControlsPage, { ctx }))
  }
  const alerts = live5 ? (v5.st.activity && v5.st.activity.alerts) || 0 : 0
  const readyMs = liveMs && ms.m && ms.m.ok === true ? missionReadyCount(ms.m) : 0
  const list = [...(live5 ? V5_TABS : [['today', 'Today']]), ...(liveMs ? [['missions', 'Missions']] : []),
    ...(livePv ? [['providers', 'Choices']] : [])]
  const shown = list.some(([id]) => id === tab) ? tab : 'today'
  const bar = e('div', { className: 'rc-tabs', role: 'tablist', 'aria-label': 'Ruby Controls sections' },
    ...list.map(([id, label]) => e('button', { key: id, type: 'button', role: 'tab', 'data-section': id, 'aria-selected': String(shown === id), onClick: () => setTab(id) },
      sectionIcon(id), label, id === 'activity' && alerts ? e('span', { className: 'rc-badge', 'aria-label': `${alerts} problem${alerts === 1 ? '' : 's'}` }, String(alerts))
        : id === 'missions' && readyMs ? e('span', { className: 'rc-badge', 'data-tone': 'ok', 'aria-label': `${readyMs} ready to read` }, String(readyMs)) : null)))
  const off5 = !live5 && v5 && v5.off ? e('span', { className: 'rc-v5-off' },
    `Goals, Ideas, Steering: ${v5.off === 'needs_v5' ? V5_CODE_TEXT.needs_v5 : unknown(v5.off)}`) : null
  const body = shown === 'today' ? e(ControlsPage, { ctx })
    : shown === 'missions' ? e(MissionsPanel, { ctx, m: ms.m, stale: ms.stale || null, reload: loadMs })
      : shown === 'providers' ? e(ProvidersPanel, { ctx, p: pvs.p, stale: pvs.stale || null, reload: loadPv })
      : e(V5Panel, { ctx, tab: shown, desc: v5.desc, st: v5.st, stale: v5.stale || null, reload: load5 })
  return e('div', { className:'rc-shell', 'data-view':shown }, bar, off5, body)
}

export function V5Panel({ ctx, tab, desc, st, stale = null, reload }) {
  const [confirm, setConfirm] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [open, setOpen] = useState(null)
  const [detail, setDetail] = useState(null)
  const [setup, setSetup] = useState(null)
  const live = useRef(true)
  useEffect(() => () => { live.current = false }, [])
  useEffect(() => { setConfirm(null); setMsg(null) }, [tab])
  // An open review is bound to what it was made on: a newer Goals revision or Steering page withdraws it, and so does
  // losing contact with Ruby (the text being edited stays; only the review goes).
  const goalsRev = st.goals ? st.goals.revision : null
  const steerSha = st.steering ? st.steering.sha : null
  const revOf = (kind) => (kind === 'goals' ? goalsRev : steerSha)
  useEffect(() => {
    if (confirm && revOf(confirm.kind) !== confirm.rev) {
      setConfirm(null)
      setMsg({ tone: 'warn', text: 'Changed in Ruby since you reviewed it, so this review can no longer be confirmed. Nothing was saved; your text is kept. Review again.' })
    }
  }, [goalsRev, steerSha])
  useEffect(() => {
    if (stale && confirm) {
      setConfirm(null)
      setMsg({ tone: 'warn', text: 'The open review was withdrawn because Ruby could not be reached. Nothing was saved; your text is kept.' })
    }
  }, [stale])

  const showGoal = async (slug) => {
    setOpen(slug)
    setDetail(null)
    try {
      const r = await ctx.rest('/goals/show', { method: 'POST', body: { target_profile: TARGET, goal: slug } })
      if (live.current) setDetail(r.goal)
    } catch (err) { if (live.current) setDetail({ error: parseRestError(err) }) }
  }
  const review = async (kind, body, label) => {
    if (stale) return
    const rev = revOf(kind)
    setBusy(true)
    setMsg(null)
    try {
      const pv = await ctx.rest(`/${kind}/preview`, { method: 'POST', body: { target_profile: TARGET, ...body } })
      if (live.current) setConfirm({ kind, pv, body, label, rev })
    } catch (err) {
      if (live.current) { setConfirm(null); setMsg({ tone: 'bad', text: `Not saved: ${v5ErrText(parseRestError(err))}` }) }
    } finally { if (live.current) setBusy(false) }
  }
  const commit = async () => {
    if (!confirm || stale) return
    const { kind, pv, body } = confirm
    setBusy(true)
    try {
      const base = kind === 'goals' ? { base_revision: pv.base_revision } : { base_sha: pv.base_sha }
      const r = await ctx.rest(`/${kind}/commit`, { method: 'POST', body: { target_profile: TARGET, intent: pv.intent, digest: pv.digest, ...base, ...body } })
      if (!live.current) return
      setConfirm(null)
      setMsg({ tone: 'ok', text: kind === 'goals' ? `Saved by Ruby: ${r.line || 'done'}` : `Saved by Ruby: steering page (${r.chars} characters).` })
      if (kind === 'goals' && body.op && body.op.op === 'delete') { setOpen(null); setDetail(null) }
      await reload()
      if (kind === 'goals' && open && !(body.op && body.op.op === 'delete')) await showGoal(open)
    } catch (err) {
      if (live.current) { setConfirm(null); setMsg({ tone: 'bad', text: `Not saved: ${v5ErrText(parseRestError(err))}` }) }
    } finally { if (live.current) setBusy(false) }
  }
  const confirmBox = confirm ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'group', 'aria-label': 'Review changes' },
    e('p', { className: 'rc-in-force' }, confirm.label || 'Review'),
    e('ul', { className: 'rc-list' }, ...confirm.pv.effects.map((t, i) => e('li', { key: String(i) }, t))),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', disabled: busy, onClick: commit }, confirm.body.op && confirm.body.op.op === 'delete' ? 'Confirm delete' : 'Confirm save'),
      e('button', { type: 'button', disabled: busy, onClick: () => setConfirm(null) }, 'Cancel'))) : null
  const msgBox = msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: 'status' }, msg.text) : null
  const staleBox = stale ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'stale' },
    `Ruby Controls could not refresh from Ruby (${stale}). What you see may be out of date; your unsaved text is kept, and saving is paused until Ruby answers again.`) : null
  const wrap = (label, ...kids) => e('div', { className: 'rc', role: 'region', 'aria-label': `Ruby ${label}` },
    e('div', { className: 'rc-head' }, e('h1', null, label), e('span', { className: 'rc-chip' }, `Profile: ${TARGET}`)), staleBox, msgBox, confirmBox, ...kids)

  const locked = busy || !!confirm || !!stale
  if (tab === 'goals') return wrap('Goals', e(GoalsTab, { desc, g: st.goals, open, detail, busy: locked, showGoal, review }))
  if (tab === 'ideas') return wrap('Ideas', e(IdeasTab, { ctx, ideas: st.ideas, setup, setSetup, reload, stale }))
  if (tab === 'steering') return wrap('Steering', e(SteeringTab, { desc, s: st.steering, busy: locked, review }))
  return wrap('Activity', e(ActivityTab, { a: st.activity }))
}

function useForm(init) {
  const [f, setF] = useState(init)
  const bind = (k, props = {}) => ({ value: f[k] == null ? '' : f[k], onChange: (ev) => { const v = ev.target.value; setF((x) => ({ ...x, [k]: v })) }, ...props })
  return [f, setF, bind]
}
const opBody = (op, fields) => {
  const o = { op }
  for (const [k, v] of Object.entries(fields)) if (v !== '' && v != null) o[k] = v
  return { op: o }
}

function GoalsTab({ desc, g, open, detail, busy, showGoal, review }) {
  const [c, setC, cb] = useForm({ title: '', category: 'health', why: '', target: '', parent: '' })
  if (!g || !g.ok) return e('div', { className: 'rc-msg', 'data-tone': 'bad' }, `Goals: ${unknown(g && g.code)}`)
  const cats = desc.goals.categories
  const ro = !g.writable
  const tops = g.goals.filter((x) => !x.parent && x.status === 'active')
  return e('div', { className: 'rc-grid' },
    ro ? e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn' }, g.switch === 'off'
      ? 'Goals are off in Ruby (controls/goals.json). You can read them here; changes are refused until goals are turned on in Ruby.'
      : `Goals switch unreadable (${g.switch}); changes are refused.`) : null,
    e('section', { className: 'rc-card', 'aria-label': 'Goal list' },
      e('h2', null, `Goals \u00b7 ${g.active} active, ${g.completed} completed`),
      e('p', { className: 'rc-muted' }, desc.mechanism.goals),
      g.goals.length ? null : e('p', { className: 'rc-muted' }, 'No goals yet.'),
      ...g.goals.map((x) => e('button', { key: x.slug, type: 'button', className: 'rc-goal', 'data-category': x.category, 'aria-expanded': open === x.slug, 'data-open': String(open === x.slug), onClick: () => showGoal(x.slug) },
        e('span', { className:'rc-mark' }, sectionIcon(x.status === 'completed' ? 'completed' : x.category)),
        e('div', null, e('div', { className: 'rc-row' }, e('strong', null, `${x.parent ? '\u21b3 ' : ''}${x.title}`),
          e('span', { className: 'rc-chip', 'data-tone': x.status === 'completed' ? 'ok' : MOMENTUM_TONE[x.momentum] || 'neutral' }, x.status === 'completed' ? 'Completed' : MOMENTUM_LABEL[x.momentum] || unknown(x.momentum))),
        e('div', { className: 'rc-muted' }, goalLine(x)))))),
    e('section', { className: 'rc-card', 'aria-label': 'New goal' },
      e('h2', null, 'New goal'),
      e('div', { className: 'rc-form' },
        e('label', { htmlFor: 'rc-g-title' }, 'Title'), e('input', { id: 'rc-g-title', maxLength: desc.goals.title_max, ...cb('title') }),
        e('label', { htmlFor: 'rc-g-cat' }, 'Category'), e('select', { id: 'rc-g-cat', ...cb('category') }, ...cats.map((k) => e('option', { key: k, value: k }, k))),
        e('label', { htmlFor: 'rc-g-why' }, 'Why'), e('input', { id: 'rc-g-why', maxLength: desc.goals.why_max, ...cb('why') }),
        e('label', { htmlFor: 'rc-g-target' }, 'Target date'), e('input', { id: 'rc-g-target', type: 'date', ...cb('target') }),
        e('label', { htmlFor: 'rc-g-parent' }, 'Subgoal of'), e('select', { id: 'rc-g-parent', ...cb('parent') }, e('option', { value: '' }, '(none)'), ...tops.map((x) => e('option', { key: x.slug, value: x.slug }, x.title)))),
      e('button', { type: 'button', disabled: busy || ro || !c.title.trim(), onClick: async () => { await review('goals', opBody('create', c), 'Create goal'); setC((x) => x) } }, 'Review new goal')),
    open ? e(GoalDetail, { key: `${open}:${detail && !detail.error ? detail.updated_at + ':' + detail.entries.length + ':' + detail.milestones.length : 'none'}`, desc, d: detail, ro, busy, review }) : null)
}

function GoalDetail({ desc, d, ro, busy, review }) {
  const [f, , fb] = useForm(d && !d.error ? { title: d.title, why: d.why || '', target: d.target_date || '', category: d.category, momentum: d.momentum } : {})
  const [p, setP, pb] = useForm({ text: '', note: '', mtitle: '', mdue: '' })
  if (!d) return e('section', { className: 'rc-card rc-span' }, e('p', { className: 'rc-muted' }, 'Loading goal\u2026'))
  if (d.error) return e('section', { className: 'rc-card rc-span' }, e('div', { className: 'rc-msg', 'data-tone': 'bad' }, v5ErrText(d.error)))
  const closed = d.status !== 'active'
  const off = busy || ro || closed
  const changed = {}
  for (const k of ['title', 'why', 'target', 'category', 'momentum']) {
    const cur = k === 'target' ? (d.target_date || '') : (d[k] || '')
    if ((f[k] || '') !== cur && f[k] !== undefined) changed[k] = f[k]
  }
  return e('section', { className: 'rc-card rc-span', 'aria-label': `Goal ${d.title}` },
    e('h2', null, d.title),
    e('p', { className: 'rc-muted' }, `${d.category} \u00b7 ${d.status}${d.target_date ? ' \u00b7 by ' + d.target_date : ''}${d.parent ? ' \u00b7 subgoal of ' + d.parent : ''}${d.subgoals.length ? ' \u00b7 subgoals: ' + d.subgoals.join(', ') : ''}`),
    d.why ? e('p', null, `Why: ${d.why}`) : null,
    e('h3', null, 'Milestones'),
    d.milestones.length ? e('ul', { className: 'rc-list' }, ...d.milestones.map((m) => e('li', { key: String(m.id) },
      `${m.done_at ? '\u2713 ' : ''}${m.title}${m.due ? ' (due ' + m.due + ')' : ''}${m.done_at ? ' \u2014 done ' + day(m.done_at) : ''} `,
      m.done_at ? null : e('button', { type: 'button', disabled: off, onClick: () => review('goals', opBody('milestone_done', { goal: d.slug, milestone: String(m.id) }), 'Mark milestone done') }, 'Mark done')))) : e('p', { className: 'rc-muted' }, 'No milestones.'),
    e('div', { className: 'rc-form' },
      e('label', { htmlFor: 'rc-m-title' }, 'New milestone'), e('input', { id: 'rc-m-title', maxLength: desc.goals.milestone_max, ...pb('mtitle') }),
      e('label', { htmlFor: 'rc-m-due' }, 'Due'), e('input', { id: 'rc-m-due', type: 'date', ...pb('mdue') })),
    e('button', { type: 'button', disabled: off || !p.mtitle.trim(), onClick: () => review('goals', opBody('milestone_add', { goal: d.slug, title: p.mtitle, due: p.mdue }), 'Add milestone') }, 'Review milestone'),
    e('h3', null, 'Progress'),
    d.entries.length ? e('ul', { className: 'rc-list' }, ...d.entries.map((x) => e('li', { key: String(x.id) }, `${day(x.at)} (${x.provenance === 'told' ? 'you said' : 'Ruby inferred'}): ${x.text}`))) : e('p', { className: 'rc-muted' }, 'No progress entries yet.'),
    e('div', { className: 'rc-form' }, e('label', { htmlFor: 'rc-p-text' }, 'Add progress'), e('input', { id: 'rc-p-text', maxLength: desc.goals.text_max, ...pb('text') })),
    e('button', { type: 'button', disabled: off || !p.text.trim(), onClick: async () => { await review('goals', opBody('progress', { goal: d.slug, text: p.text }), 'Add progress'); setP((x) => ({ ...x, text: x.text })) } }, 'Review progress'),
    e('h3', null, 'Edit'),
    e('div', { className: 'rc-form' },
      e('label', { htmlFor: 'rc-e-title' }, 'Title'), e('input', { id: 'rc-e-title', maxLength: desc.goals.title_max, ...fb('title') }),
      e('label', { htmlFor: 'rc-e-why' }, 'Why'), e('input', { id: 'rc-e-why', maxLength: desc.goals.why_max, ...fb('why') }),
      e('label', { htmlFor: 'rc-e-target' }, 'Target date'), e('input', { id: 'rc-e-target', type: 'date', ...fb('target') }),
      e('label', { htmlFor: 'rc-e-cat' }, 'Category'), e('select', { id: 'rc-e-cat', ...fb('category') }, ...desc.goals.categories.map((k) => e('option', { key: k, value: k }, k))),
      e('label', { htmlFor: 'rc-e-mom' }, 'Status'), e('select', { id: 'rc-e-mom', ...fb('momentum') }, ...desc.goals.momentum.map((k) => e('option', { key: k, value: k }, MOMENTUM_LABEL[k] || k)))),
    e('button', { type: 'button', disabled: off || !Object.keys(changed).length, onClick: () => review('goals', opBody('update', { goal: d.slug, ...changed }), 'Edit goal') }, 'Review edits'),
    e('h3', null, 'Notes page'),
    e('p', { className: 'rc-muted' }, `${d.notes_path}${d.notes_changed_outside ? ' \u00b7 edited outside Ruby' : ''}${d.notes_truncated ? ` \u00b7 showing the first part of ${d.notes_chars} characters` : ''}`),
    d.notes == null ? e('p', { className: 'rc-muted' }, 'Notes page missing.') : e('pre', { className: 'rc-notes' }, d.notes),
    e('div', { className: 'rc-form' }, e('label', { htmlFor: 'rc-n-text' }, 'Add a dated note'), e('input', { id: 'rc-n-text', maxLength: desc.goals.text_max, ...pb('note') })),
    e('button', { type: 'button', disabled: off || !p.note.trim(), onClick: () => review('goals', opBody('note', { goal: d.slug, text: p.note }), 'Add note') }, 'Review note'),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', disabled: off, onClick: () => review('goals', opBody('complete', { goal: d.slug }), 'Complete goal') }, 'Complete goal\u2026'),
      e('button', { type: 'button', disabled: busy || ro, onClick: () => review('goals', opBody('delete', { goal: d.slug }), 'Delete goal (two steps)') }, 'Delete goal\u2026')))
}

// ---------------------------------------------------------------- Ideas engine v1 (routines)
// Served by the same /v5/state (ideas.engine === 'v1', revision, routines, capabilities); writes go
// POST /ideas/preview -> explicit approval naming the schedule -> POST /ideas/commit with the previewed intent+digest.
// A Ruby without the engine (engine missing / 'none' / malformed) gets the read-only Ideas page below, unchanged.
export const ROUTINE_DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
const ROUTINE_DAY_NAME = { mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday' }
export const ROUTINE_TITLE_MAX = 80
export const ROUTINE_DESCRIPTION_MAX = 280   // Ruby's engine (ruby/ideas.py DESC_MAX); the bridge allows more
const IDEAS_CODE_TEXT = {
  stale_revision: 'Ruby\u2019s routines changed since this preview. Nothing was changed; preview again.',
  digest_mismatch: 'What you approved is not what Ruby previewed. Nothing was changed; preview again.',
  intent_expired: 'This preview expired. Nothing was changed; preview again.',
  intent_invalid: 'This approval is no longer valid. Nothing was changed; preview again.',
  intent_used: 'This approval was already used. Nothing was changed.',
  replay: 'This approval was already used. Nothing was changed.',
  unsupported_recipe: 'Ruby cannot run this idea as a routine yet.',
  invalid_time: 'Choose a time as HH:MM.',
  'invalid:time': 'Choose a time as HH:MM.',
  invalid_days: 'Choose every day, weekdays, or one day a week.',
  'invalid:days': 'Choose every day, weekdays, or one day a week.',
  invalid_title: 'The name is missing or too long.',
  'invalid:title': 'The name is missing, too long (80 characters at most) or contains line breaks.',
  invalid_description: 'The description is missing or too long.',
  'invalid:description': 'The description is missing, too long (280 characters at most) or contains unusual characters.',
  invalid_op: 'Ruby did not accept this change.',
  'invalid:op': 'Ruby did not accept this change.',
  'invalid:field': 'Ruby did not accept one of the fields. Nothing was changed.',
  'invalid:id': 'That routine is not one of Ruby\u2019s.',
  'invalid:base_revision': 'Ruby\u2019s routines could not be read. Reload and try again.',
  'invalid:digest': 'This approval is incomplete. Nothing was changed; preview again.',
  not_found: 'That routine no longer exists (it may have been removed elsewhere).',
  no_change: 'Nothing would change.',
  limit: 'Ruby already has the most routines she keeps (12). Remove one first.',
  job_missing: 'This routine\u2019s Hermes job is gone. Remove the routine and set it up again.',
  job_drift: 'This routine\u2019s Hermes job was changed outside Ruby, so Ruby leaves it alone. You can remove the routine.',
  runner_missing: 'Ruby\u2019s routine runner is not installed. Nothing was changed.',
  scheduler_unavailable: 'Hermes\u2019 scheduler is not reachable from Ruby right now. Nothing was changed.',
  scheduler_error: 'Hermes\u2019 scheduler refused the change. Nothing was changed.',
  busy: 'Ruby is busy with another change. Try again in a moment.',
  engine_unavailable: 'Ruby\u2019s routine engine is not available right now. Nothing was changed.',
  engine_error: 'Ruby\u2019s routine engine is not available right now. Nothing was changed.',
  needs_ideas: 'This Ruby does not support routines yet. Nothing was changed.',
  needs_ideas_engine: 'This Ruby does not support routines yet. Nothing was changed.',
  contract_mismatch: 'Ruby and Ruby Controls disagree on the routines contract. Nothing was changed. Update Ruby or Ruby Controls so they match, then reload the page.',
  unsupported_topology: TOPOLOGY_TEXT,
  needs_v5: 'Needs Ruby with Goals (v5).',
  steering_secret: 'The text looks like it contains a secret (password, key or token). Remove it.',
  ideas_secret: 'The text looks like it contains a secret (password, key or token). Remove it.',
  secret_content: 'The text looks like it contains a secret (password, key or token). Remove it.',
  work_content: 'The text echoes a protected work record. Keep work details out of it.',
  unreachable: 'Ruby Controls did not answer. Nothing was changed.'
}
// scheduler_incompatible:<name> (ruby/ideas.py cron_capability): this Hermes' cron.jobs.<name> has a call shape Ruby
// does not support. Only a plain identifier is woven into the sentence; anything else gets the generic wording.
function schedulerIncompatibleText(code) {
  const name = String(code).slice('scheduler_incompatible:'.length)
  const what = /^[a-z_][a-z0-9_]{0,63}$/.test(name) ? `Hermes\u2019 cron.jobs.${name}` : 'Hermes\u2019 scheduler'
  return `${what} has a call signature Ruby does not support, so routines cannot be set up, changed or turned back on from here. Nothing was changed. Install a Hermes version Ruby supports or update Ruby.`
}
export const ideasErrText = (code) => {
  const text = isStr(code) && (code === 'scheduler_incompatible' || code.startsWith('scheduler_incompatible:'))
    ? schedulerIncompatibleText(code) : IDEAS_CODE_TEXT[code] || 'Ruby refused this change. Nothing was changed.'
  return `${text} (${code || 'error'})`
}

const isStr = (v) => typeof v === 'string'
// The engine fields only count when all of them are present and well-formed; anything else is an older backend.
export function ideasEngine(ideas) {
  if (!ideas || ideas.engine !== 'v1' || !isStr(ideas.revision) || !Array.isArray(ideas.routines)) return false
  const caps = ideas.capabilities
  if (!caps || typeof caps !== 'object' || Array.isArray(caps)) return false
  if (!Object.values(caps).every(isStr)) return false
  return ideas.routines.every((r) => r && isStr(r.id) && isStr(r.recipe) && isStr(r.title) && isStr(r.time) && isStr(r.days) && typeof r.enabled === 'boolean')
}

const HHMM_RE = /^([01]\d|2[0-3]):([0-5]\d)$/
export function parseDays(days) {
  if (days === 'daily' || days === 'weekdays') return { kind: days, day: 'mon' }
  const m = /^weekly:([a-z]{3})$/.exec(String(days))
  if (m && ROUTINE_DAYS.includes(m[1])) return { kind: 'weekly', day: m[1] }
  return { kind: 'raw', day: 'mon', raw: String(days) }
}
export const composeDays = (f) => (f.kind === 'weekly' ? `weekly:${f.day}` : f.kind === 'raw' ? f.raw : f.kind)
export function routineDaysText(days) {
  const p = parseDays(days)
  if (p.kind === 'daily') return 'Every day'
  if (p.kind === 'weekdays') return 'Weekdays (Mon\u2013Fri)'
  if (p.kind === 'weekly') return `Every ${ROUTINE_DAY_NAME[p.day]}`
  return `Days: ${p.raw}`
}
export const routineScheduleText = (time, days) => `${routineDaysText(days)} at ${time}`

// Local checks only so the person is told before anything is sent; Ruby re-validates everything at preview/commit.
export function routineProblem(f, custom = f.recipe === 'custom') {
  if (!String(f.title || '').trim()) return 'Give it a name.'
  if (String(f.title).length > ROUTINE_TITLE_MAX) return `Keep the name under ${ROUTINE_TITLE_MAX} characters.`
  if (!String(f.description || '').trim()) {
    if (f.recipe === 'habit-nudge') return 'Describe the habit you want to check in on.'
    if (custom) return 'Describe in your own words what Ruby should check in with you about.'
  }
  if (String(f.description || '').length > ROUTINE_DESCRIPTION_MAX) return `Keep the description under ${ROUTINE_DESCRIPTION_MAX} characters.`
  if (!HHMM_RE.test(String(f.time))) return 'Choose a time (HH:MM).'
  const p = parseDays(composeDays(f))
  if (p.kind === 'raw') return 'Choose every day, weekdays, or one day a week.'
  return null
}

// Exactly the contract's op shapes: create/edit carry all fields (edit also the id); pause/resume/remove only action,id.
export function ideasOp(action, f) {
  if (action === 'create' || action === 'edit') {
    const op = { action, recipe: f.recipe, title: String(f.title).trim(), description: String(f.description || '').trim(), time: f.time, days: composeDays(f) }
    return action === 'edit' ? { action, id: f.id, recipe: op.recipe, title: op.title, description: op.description, time: op.time, days: op.days } : op
  }
  return { action, id: f.id }
}

// A preview is only approvable when Ruby returned everything the approval binds to.
export function previewUsable(pv) {
  return !!(pv && pv.ok === true && isStr(pv.intent) && pv.intent && isStr(pv.digest) && pv.digest &&
    Array.isArray(pv.effects) && pv.effects.length > 0 && pv.effects.every(isStr) &&
    typeof pv.expires_in_s === 'number' && pv.expires_in_s > 0)
}

// What the approve button says: activation always names the schedule it turns on.
export function approveLabel(op, routine) {
  const sched = op.time ? routineScheduleText(op.time, op.days) : routine ? routineScheduleText(routine.time, routine.days) : ''
  if (op.action === 'create') return `Approve and turn on \u00b7 ${sched}`
  if (op.action === 'resume') return `Approve and turn back on \u00b7 ${sched}`
  if (op.action === 'edit') return routine && !routine.enabled ? 'Approve changes \u00b7 stays paused' : `Approve changes \u00b7 ${sched}`
  if (op.action === 'pause') return 'Approve pause'
  if (op.action === 'remove') return 'Approve removal'
  return 'Approve'
}

async function ideasCall(ctx, path, body) {
  let r
  try {
    r = await ctx.rest(path, { method: 'POST', body })
  } catch (err) {
    const x = parseRestError(err)
    throw { code: x.code || 'error' }
  }
  if (!r || r.ok !== true) throw { code: (r && r.code) || 'invalid_response' }
  return r
}

const blankForm = (recipe, title) => ({ recipe, title: title || '', description: '', time: '08:00', kind: 'daily', day: 'mon', raw: '' })
const formFromRoutine = (r) => { const p = parseDays(r.days); return { id: r.id, recipe: r.recipe, title: r.title, description: r.description || '', time: r.time, kind: p.kind, day: p.day, raw: p.raw || '' } }
const whenText = (s) => (isStr(s) && Number.isFinite(Date.parse(s)) ? fmtTime(s) : isStr(s) && s ? s : '\u2014')

function RoutineForm({ form, setForm, custom, busy, onPreview, onCancel, capability, editing }) {
  const set = (k) => (ev) => { const v = ev.target.value; setForm((x) => ({ ...x, [k]: v })) }
  const habit = form.recipe === 'habit-nudge'
  const problem = routineProblem(form, custom)
  const idp = `rc-r-${editing ? 'e' : 'n'}-${form.recipe}`
  return e('div', { className: 'rc-routine-form', 'data-form': editing ? 'edit' : 'create' },
    capability ? e('p', { className: 'rc-cap' }, e('strong', null, 'What you get: '), capability) : null,
    e('div', { className: 'rc-form' },
      e('label', { htmlFor: `${idp}-title` }, 'Name'),
      e('input', { id: `${idp}-title`, name: 'routine_title', maxLength: ROUTINE_TITLE_MAX, value: form.title, disabled: busy, onChange: set('title') }),
      e('label', { htmlFor: `${idp}-desc` }, habit ? 'Your habit (required)' : custom ? 'In your own words (required)' : 'Note (optional)'),
      e('textarea', { id: `${idp}-desc`, name: 'routine_description', className: 'rc-short', required: habit || custom,
        maxLength: ROUTINE_DESCRIPTION_MAX, value: form.description, disabled: busy, onChange: set('description'),
        placeholder: habit ? 'e.g. Take a walk after lunch.' : custom ? 'e.g. How was my week? What do I want to focus on next?' : 'A note for yourself, not instructions for Ruby.' }),
      e('label', { htmlFor: `${idp}-time` }, 'Time'),
      e('input', { id: `${idp}-time`, name: 'routine_time', type: 'time', step: 60, value: form.time, disabled: busy, onChange: set('time') }),
      e('label', { htmlFor: `${idp}-days` }, 'Repeats'),
      e('div', { className: 'rc-row rc-days' },
        e('select', { id: `${idp}-days`, name: 'routine_days', value: form.kind, disabled: busy, onChange: set('kind') },
          e('option', { value: 'daily' }, 'Every day'), e('option', { value: 'weekdays' }, 'Weekdays (Mon\u2013Fri)'), e('option', { value: 'weekly' }, 'Once a week'),
          form.kind === 'raw' ? e('option', { value: 'raw' }, `Keep: ${form.raw}`) : null),
        form.kind === 'weekly' ? e('select', { name: 'routine_weekday', 'aria-label': 'Day of the week', value: form.day, disabled: busy, onChange: set('day') },
          ...ROUTINE_DAYS.map((d) => e('option', { key: d, value: d }, ROUTINE_DAY_NAME[d]))) : null)),
    custom ? e('p', { className: 'rc-muted' }, 'Ruby keeps these words as the topic of a recurring check-in for you. They are never run as commands or instructions.') : null,
    e('p', { className: 'rc-muted', 'data-rc': 'form-schedule' }, problem || `${routineScheduleText(form.time, composeDays(form))}, your local time. Nothing is set up until you approve the preview.`),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || !!problem, onClick: onPreview }, editing ? 'Preview changes' : 'Preview'),
      e('button', { type: 'button', disabled: busy, onClick: onCancel }, 'Cancel')))
}

function ReviewPanel({ pending, busy, blocked = false, expired, onApprove, onCancel }) {
  const ref = useRef(null)
  useEffect(() => { if (ref.current && typeof ref.current.focus === 'function') ref.current.focus() }, [pending.pv.intent])
  return e('div', { className: 'rc-review', role: 'group', 'aria-label': 'Review before Ruby changes anything', tabIndex: -1, ref, 'data-review': pending.op.action },
    e('p', { className: 'rc-review-head' }, pending.heading),
    pending.schedule ? e('p', { className: 'rc-sched', 'data-rc': 'review-schedule' }, pending.schedule) : null,
    e('p', { className: 'rc-muted' }, 'Ruby says this change will:'),
    e('ul', { className: 'rc-list', 'data-rc': 'effects' }, ...pending.pv.effects.map((t, i) => e('li', { key: String(i) }, t))),
    expired ? e('p', { className: 'rc-muted', role: 'alert', 'data-rc': 'expired' }, 'This preview expired. Cancel and preview again.')
      : e('p', { className: 'rc-muted' }, `Nothing changes unless you approve. This preview is valid for ${Math.max(1, Math.round(pending.pv.expires_in_s / 60))} min.`),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': pending.op.action === 'remove' ? 'danger' : 'primary', disabled: busy || blocked || expired, onClick: onApprove }, pending.approve),
      e('button', { type: 'button', disabled: busy, onClick: onCancel }, pending.op.action === 'create' || pending.op.action === 'edit' ? 'Back' : 'Cancel')))
}

function IdeasBoard({ ctx, ideas, reload, setup, setSetup, stale = null }) {
  const [form, setForm] = useState(null)       // { target: 'card:<recipe>' | 'routine:<id>', ... fields }
  const [pending, setPending] = useState(null) // { target, op, base_revision, pv, at, heading, schedule, approve, routine }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [, setTick] = useState(0)
  const live = useRef(true)
  const used = useRef(new Set())
  useEffect(() => () => { live.current = false }, [])
  // A preview is bound to the revision it was made on: a newer revision invalidates it (fail closed).
  useEffect(() => {
    if (pending && pending.base_revision !== ideas.revision) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'Ruby\u2019s routines changed since this preview, so it can no longer be approved. Nothing was changed; preview again.' })
    }
  }, [ideas.revision])
  useEffect(() => {
    if (!pending || typeof ctx.setTimeout !== 'function') return undefined
    const left = pending.at + pending.pv.expires_in_s * 1000 - Date.now()
    const stop = ctx.setTimeout(() => { if (live.current) setTick((n) => n + 1) }, Math.max(0, left) + 50)
    return () => { if (typeof stop === 'function') stop() }
  }, [pending])

  const caps = ideas.capabilities
  const byRecipe = Object.fromEntries((ideas.catalog || []).map((i) => [i.id, i]))
  const recipeName = (id) => (id === 'custom' ? 'Your own check-in' : (byRecipe[id] && byRecipe[id].title) || id)
  const locked = busy || !!pending || !!stale   // stale: the last poll failed, so nothing new is previewed or approved
  const expired = !!(pending && Date.now() >= pending.at + pending.pv.expires_in_s * 1000)

  const preview = async (target, op, routine) => {
    if (busy || stale) return
    const base = ideas.revision
    setBusy(true); setMsg(null)
    try {
      const pv = await ideasCall(ctx, '/ideas/preview', { target_profile: TARGET, base_revision: base, op })
      if (!live.current) return
      if (!previewUsable(pv)) {
        setMsg({ tone: 'bad', text: 'Ruby did not return a complete preview (schedule, purpose and where results go), so this cannot be approved. Nothing was changed.' })
        return
      }
      const sched = op.time ? routineScheduleText(op.time, op.days) : routine ? routineScheduleText(routine.time, routine.days) : null
      const heading = { create: `Turn on \u201c${op.title}\u201d`, edit: `Change \u201c${op.title}\u201d`, pause: `Pause \u201c${routine && routine.title}\u201d`,
        resume: `Turn \u201c${routine && routine.title}\u201d back on`, remove: `Remove \u201c${routine && routine.title}\u201d` }[op.action]
      setPending({ target, op, base_revision: base, pv, at: Date.now(), heading, routine,
        schedule: op.action === 'pause' || op.action === 'remove' ? null : `${sched}, your local time`, approve: approveLabel(op, routine) })
    } catch (x) {
      if (live.current) setMsg({ tone: 'bad', text: `Not previewed: ${ideasErrText(x && x.code)}` })
    } finally { if (live.current) setBusy(false) }
  }

  const approve = async () => {
    if (!pending || busy || stale) return
    const p = pending
    if (Date.now() >= p.at + p.pv.expires_in_s * 1000) return
    if (used.current.has(p.pv.intent)) return
    if (p.base_revision !== ideas.revision) { setPending(null); return }
    used.current.add(p.pv.intent)   // one approval, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      await ideasCall(ctx, '/ideas/commit', { target_profile: TARGET, base_revision: p.base_revision, op: p.op, intent: p.pv.intent, digest: p.pv.digest })
      if (!live.current) return
      setPending(null); setForm(null)
      const done = { create: `\u201c${p.op.title}\u201d is on: ${p.schedule}.`, edit: `\u201c${p.op.title}\u201d updated.`, pause: `\u201c${p.routine && p.routine.title}\u201d paused.`,
        resume: `\u201c${p.routine && p.routine.title}\u201d is back on: ${p.schedule}.`, remove: `\u201c${p.routine && p.routine.title}\u201d removed.` }[p.op.action]
      setMsg({ tone: 'ok', text: `Done by Ruby \u2014 ${done}` })
      await reload()
    } catch (x) {
      if (live.current) { setPending(null); setMsg({ tone: 'bad', text: `Not changed: ${ideasErrText(x && x.code)}` }) }
    } finally { if (live.current) setBusy(false) }
  }

  const cancel = () => { setPending(null) }
  const review = (target) => (pending && pending.target === target
    ? e(ReviewPanel, { key: pending.pv.intent, pending, busy, blocked: !!stale, expired, onApprove: approve, onCancel: cancel }) : null)
  const formFor = (target, opts) => (form && form.target === target && !(pending && pending.target === target)
    ? e(RoutineForm, { form, setForm, busy: locked, onCancel: () => setForm(null), ...opts }) : null)

  const routines = ideas.routines
  const catalog = (ideas.catalog || [])
  const supported = catalog.filter((i) => Object.hasOwn(caps, i.id))
  const chatOnly = catalog.filter((i) => !Object.hasOwn(caps, i.id))

  const routineCard = (r) => {
    const target = `routine:${r.id}`
    const editing = form && form.target === target
    return e('section', { key: r.id, className: 'rc-card rc-routine', 'data-routine': r.id, 'data-enabled': String(r.enabled), 'aria-label': `Routine ${r.title}` },
      e('div', { className: 'rc-routine-top' },
        e('span', { className: 'rc-mark' }, sectionIcon('ideas')),
        e('div', { className: 'rc-routine-id' },
          e('h3', null, r.title),
          e('p', { className: 'rc-muted' }, recipeName(r.recipe))),
        e('span', { className: 'rc-state', 'data-tone': r.enabled ? 'ok' : 'warn' }, r.enabled ? 'On' : 'Paused')),
      e('p', { className: 'rc-sched' }, `${routineScheduleText(r.time, r.days)}${r.enabled ? '' : ' \u00b7 paused'}`),
      r.description ? e('p', { className: 'rc-quote', 'data-rc': 'description' }, r.description) : null,
      e('div', { className: 'rc-result', 'data-rc': 'result' },
        e('p', { className: 'rc-result-head' }, isStr(r.last_result) && r.last_result ? `Latest result \u00b7 ${whenText(r.last_run)}` : 'Latest result'),
        isStr(r.last_result) && r.last_result ? e('p', { className: 'rc-result-body' }, r.last_result)
          : r.last_result_withheld ? e('p', { className: 'rc-muted', 'data-rc': 'withheld' }, `Ruby kept the latest result off this page because it looked like a password, key or token${r.last_run ? ` (ran ${whenText(r.last_run)})` : ''}.`)
          : e('p', { className: 'rc-muted' }, r.last_run ? `Last ran ${whenText(r.last_run)}; no result recorded.` : 'No result yet. It appears here after the first run.')),
      editing ? formFor(target, { custom: r.recipe === 'custom', capability: caps[r.recipe] || null, editing: true,
        onPreview: () => preview(target, ideasOp('edit', form), r) }) : null,
      review(target),
      editing || (pending && pending.target === target) ? null : e('div', { className: 'rc-row rc-actions' },
        e('button', { type: 'button', disabled: locked || !!form || !Object.hasOwn(caps, r.recipe), onClick: () => setForm({ target, ...formFromRoutine(r) }) }, 'Edit'),
        r.enabled
          ? e('button', { type: 'button', disabled: locked || !!form, onClick: () => preview(target, ideasOp('pause', r), r) }, 'Pause')
          : e('button', { type: 'button', disabled: locked || !!form || !Object.hasOwn(caps, r.recipe), onClick: () => preview(target, ideasOp('resume', r), r) }, 'Resume'),
        e('button', { type: 'button', 'data-kind': 'danger', disabled: locked || !!form, onClick: () => preview(target, ideasOp('remove', r), r) }, 'Remove')))
  }

  const ideaCard = (i) => {
    const target = `card:${i.id}`
    const open = form && form.target === target
    return e('section', { key: i.id, className: 'rc-card rc-idea', 'data-idea': i.id, 'data-supported': 'true', 'aria-label': `Idea ${i.title}` },
      // The chat catalog can describe a different schedule or outcome. Show the engine's actual offer.
      e('h2', null, i.title),
      open || (pending && pending.target === target) ? null : e('p', { className: 'rc-cap' }, e('strong', null, 'As a routine: '), caps[i.id]),
      formFor(target, { custom: false, capability: caps[i.id], editing: false, onPreview: () => preview(target, ideasOp('create', form)) }),
      review(target),
      open || (pending && pending.target === target) ? null
        : e('button', { type: 'button', 'data-kind': 'primary', disabled: locked || !!form, onClick: () => setForm({ target, ...blankForm(i.id, i.title) }) }, 'Set up\u2026'))
  }

  const customTarget = 'card:custom'
  const customOpen = form && form.target === customTarget
  const customCard = Object.hasOwn(caps, 'custom') ? e('section', { key: 'custom', className: 'rc-card rc-idea rc-custom', 'data-idea': 'custom', 'data-supported': 'true', 'aria-label': 'Idea Something else' },
    e('h2', null, 'Something else'),
    e('p', null, 'Describe a regular check-in in your own words.'),
    customOpen || (pending && pending.target === customTarget) ? null : e('p', { className: 'rc-cap' }, e('strong', null, 'As a routine: '), caps.custom),
    formFor(customTarget, { custom: true, capability: caps.custom, editing: false, onPreview: () => preview(customTarget, ideasOp('create', form)) }),
    review(customTarget),
    customOpen || (pending && pending.target === customTarget) ? null
      : e('button', { type: 'button', 'data-kind': 'primary', disabled: locked || !!form, onClick: () => setForm({ target: customTarget, ...blankForm('custom', '') }) }, 'Describe it\u2026')) : null

  return e('div', { className: 'rc-grid rc-ideas', 'data-engine': 'v1' },
    e('section', { className: 'rc-card rc-span rc-ideas-hero', 'aria-label': 'Welcome' },
      e('h2', null, 'What would you like Ruby to help with?'),
      e('p', { className: 'rc-muted' }, 'Pick an idea and a time. Ruby shows you exactly what it would set up \u2014 when it runs, what it does and where the result appears \u2014 and nothing starts until you approve it. Results stay here on this page; routines send no messages.')),
    msg ? e('div', { className: 'rc-msg rc-span', 'data-tone': msg.tone, role: 'status' }, msg.text) : null,
    e('h2', { className: 'rc-span rc-section-title' }, routines.length ? `Your routines \u00b7 ${routines.filter((r) => r.enabled).length} on${routines.some((r) => !r.enabled) ? `, ${routines.filter((r) => !r.enabled).length} paused` : ''}` : 'Your routines'),
    routines.length ? null : e('p', { className: 'rc-muted rc-span' }, 'None yet. Choose an idea below to set up your first one.'),
    ...routines.map(routineCard),
    e('h2', { className: 'rc-span rc-section-title' }, 'Ideas you can turn on'),
    ...supported.map(ideaCard),
    customCard,
    chatOnly.length ? e('section', { className: 'rc-card rc-span rc-chat-only', 'aria-label': 'Available in chat' },
      e('h2', null, 'Available in chat'),
      e('p', { className: 'rc-muted' }, 'These are not routines on this page yet. Ruby can talk them through with you in chat; nothing is sent or set up from here.'),
      ...chatOnly.map((i) => e('div', { key: i.id, className: 'rc-chat-idea', 'data-idea': i.id, 'data-supported': 'false' },
        e('div', { className: 'rc-row' }, e('strong', null, i.title), e('span', { className: 'rc-muted' }, i.one_liner)),
        e('button', { type: 'button', 'aria-expanded': String(setup === i.id), onClick: () => setSetup(setup === i.id ? null : i.id) }, 'Set up in chat'),
        setup === i.id ? e('div', { className: 'rc-note' }, 'Send Ruby this message in chat (nothing was sent or set up from here):', e('p', null, e('strong', null, i.setup_phrase)),
          i.invariant ? e('p', { className: 'rc-muted' }, i.invariant) : null) : null))) : null,
    ideas.installed && ideas.installed.length ? e('section', { className: 'rc-card rc-span', 'aria-label': 'Installed ideas' }, e('h2', null, 'Other scheduled jobs (read only)'),
      e('ul', { className: 'rc-list' }, ...ideas.installed.map((j) => e('li', { key: j.name, className: 'rc-job', 'data-red': String(!!j.red) }, `${j.name}: ${jobStateText(j)} \u00b7 last run ${when(j.last_run_at)}`)))) : null)
}

function IdeasTab({ ctx, ideas, setup, setSetup, reload, stale = null }) {
  if (!ideas) return e('div', { className: 'rc-msg', 'data-tone': 'bad' }, `Ideas: ${unknown()}`)
  if (ideasEngine(ideas)) return e(IdeasBoard, { ctx, ideas, reload, setup, setSetup, stale })
  return e(IdeasReadOnly, { ideas, setup, setSetup })
}

function IdeasReadOnly({ ideas, setup, setSetup }) {
  return e('div', { className: 'rc-grid' },
    ideas.engine === 'v1' ? e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', 'data-rc': 'engine-unreadable' }, 'Ruby reported routines in a form this page does not understand, so they are shown read-only and nothing can be changed here.') : null,
    e('div', { className: 'rc-note rc-span' }, `${ideas.mechanism || 'Read only'}. Nothing on this page installs, schedules or turns anything on.`),
    ...(ideas.catalog || []).map((i) => e('section', { key: i.id, className: 'rc-card rc-idea', 'aria-label': `Idea ${i.title}` },
      e('h2', null, i.title), e('p', null, i.one_liner),
      e('details', { key: setup === i.id ? 'setup' : 'info', open: setup === i.id || undefined },
        e('summary', null, 'Access & approvals'),
        e('p', { className: 'rc-muted' }, `Reads: ${i.reads.join(', ')}`),
        e('p', { className: 'rc-muted' }, `Would create: ${i.creates.join(', ')}`),
        e('p', { className: 'rc-muted' }, i.never_without_yes.length ? `Never without your yes (${i.approval}): ${i.never_without_yes.join(', ')}` : 'Sends nothing to anyone but you.'),
        i.invariant ? e('p', { className: 'rc-muted' }, i.invariant) : null),
      e('button', { type: 'button', 'aria-expanded': String(setup === i.id), onClick: () => setSetup(setup === i.id ? null : i.id) }, 'Set up in chat'),
      setup === i.id ? e('div', { className: 'rc-note' }, 'Send Ruby this message in chat (nothing was sent or set up from here):', e('p', null, e('strong', null, i.setup_phrase))) : null)),
    e('section', { className: 'rc-card rc-span', 'aria-label': 'Installed ideas' }, e('h2', null, 'Installed'),
      ideas.installed && ideas.installed.length ? e('ul', { className: 'rc-list' }, ...ideas.installed.map((j) => e('li', { key: j.name, className: 'rc-job', 'data-red': String(!!j.red) }, `${j.name}: ${jobStateText(j)} \u00b7 last run ${when(j.last_run_at)}`)))
        : e('p', { className: 'rc-muted' }, 'None installed.')))
}

function SteeringTab({ desc, s, busy, review }) {
  const [text, setText] = useState(s && s.ok ? s.text : '')
  const [dirty, setDirty] = useState(false)
  useEffect(() => { if (!dirty && s && s.ok) setText(s.text) }, [s && s.sha])
  if (!s || !s.ok) return e('div', { className: 'rc-msg', 'data-tone': 'bad' }, `Steering page: ${unknown(s && s.code)}`)
  const m = s.mutes || {}
  return e('div', { className: 'rc-grid' },
    e('section', { className: 'rc-card', 'aria-label': 'Steering page' },
      e('h2', null, 'Tell me about / Never tell me about / When / How'),
      e('p', { className: 'rc-muted' }, s.mechanism),
      s.too_long ? e('div', { className: 'rc-msg', 'data-tone': 'warn' }, `The page has ${s.chars} characters; only the first ${s.max_chars} are shown and a save keeps only what is here.`) : null,
      e('textarea', { 'aria-label': 'Steering page text', maxLength: desc.steering.max_chars, value: text, onChange: (ev) => { setText(ev.target.value); setDirty(true) } }),
      e('div', { className: 'rc-row' }, e('span', { className: 'rc-muted' }, `${text.length} / ${desc.steering.max_chars}${s.exists ? '' : ' \u00b7 page does not exist yet'}`),
        e('button', { type: 'button', disabled: busy || !dirty, onClick: () => { setText(s.text); setDirty(false) } }, 'Revert'),
        e('button', { type: 'button', disabled: busy || !dirty, onClick: () => review('steering', { text }, 'Save steering page') }, 'Review changes'))),
    e('section', { className: 'rc-card', 'aria-label': 'Mutes (read only)' },
      e('h2', null, 'Mutes and drops (read only)'),
      m.ok === false ? e('p', { className: 'rc-muted' }, unknown(m.code)) : null,
      m.ok ? e('p', { className: 'rc-muted' }, `${m.mutes_total} muted item${m.mutes_total === 1 ? '' : 's'} (enforced by Ruby). Items are not named here.`) : null,
      m.ok && m.mutes.length ? e('ul', { className: 'rc-list' }, ...m.mutes.map((x, i) => e('li', { key: String(i) }, `${x.kind} \u00b7 ${x.source} \u00b7 ${day(x.muted_at)}`))) : null,
      m.ok && m.rhythm_mutes.length ? e('p', null, `Muted check-in slots: ${m.rhythm_mutes.map((x) => x.slot).join(', ')}`) : null))
}

function ActivityTab({ a }) {
  if (!a) return e('div', { className: 'rc-msg', 'data-tone': 'bad' }, `Activity: ${unknown()}`)
  const mh = a.model_health || {}
  const jobs = (a.cron && a.cron.jobs) || []
  return e('div', { className: 'rc-grid' },
    e('section', { className: 'rc-card', 'aria-label': 'Health' }, e('h2', null, 'Health'),
      e('p', null, e('span', { className: 'rc-chip', 'data-tone': mh.state === 'ok' ? 'ok' : 'bad' }, `Local model: ${mh.summary || unknown(mh.code || mh.state)}`)),
      mh.state && mh.state !== 'ok' && mh.since ? e('p', { className: 'rc-muted' }, `Since ${when(mh.since)} \u00b7 ${mh.failed_checks} failed checks`) : null,
      e('p', null, e('span', { className: 'rc-chip', 'data-tone': a.inbox && a.inbox.state === 'ok' ? 'ok' : (a.inbox && ['dark', 'failed'].includes(a.inbox.state) ? 'bad' : null) }, `Inbox: ${inboxText(a.inbox)}`)),
      a.inbox && a.inbox.scope ? e('p', { className: 'rc-muted' }, `Scope: ${a.inbox.scope}`) : null),
    e('section', { className: 'rc-card', 'aria-label': 'Jobs' }, e('h2', null, 'Jobs'),
      a.cron && a.cron.ok === false ? e('p', { className: 'rc-muted' }, unknown(a.cron.code)) : null,
      jobs.length ? e('table', { className: 'rc-table' }, e('tbody', null, ...jobs.map((j) => e('tr', { key: j.name, className: 'rc-job', 'data-red': String(!!j.red) },
        e('td', null, j.name), e('td', null, e('span',{className:'rc-state','data-tone':j.red ? 'bad' : j.state === 'ok' ? 'ok' : 'neutral'},jobStateText(j))), e('td', null, `last ${when(j.last_run_at)}`), e('td', null, `next ${when(j.next_run_at)}`)))))
        : (a.cron && a.cron.ok ? e('p', { className: 'rc-muted' }, 'No jobs.') : null)),
    e('section', { className: 'rc-card rc-span', 'aria-label': 'Recent checks' }, e('h2', null, 'Recent checks'),
      a.ticks && a.ticks.ok && a.ticks.recent.length ? e('table', { className: 'rc-table' }, e('tbody', null, ...a.ticks.recent.map((t, i) => e('tr', { key: String(i) },
        e('td', null, when(t.at)), e('td', null, t.decision || '\u2014'), e('td', null, t.outcome || '\u2014')))))
        : e('p', { className: 'rc-muted' }, a.ticks && a.ticks.ok ? 'No checks recorded yet.' : unknown(a.ticks && a.ticks.code))))
}

// ---------------------------------------------------------------- Missions (Beta 5)
// Served by GET /missions/state (Ruby's mission adapter, summary only: ids, states, kinds, modes, revision). Every
// change goes POST /missions/intent (Ruby's current revision, plain effects, a single-use intent) -> explicit Confirm
// -> POST /missions/commit with exactly the reviewed op and payload. This page never shows mission text, titles or
// paths, and never approves prepared work: that happens only in Ruby's local tool with an interactive check.
export const MISSION_CAPS = ['local_brief', 'local_drafts', 'deadline_check', 'public_research']
export const MISSION_MODES = ['off', 'ask', 'auto']
export const MISSION_LABELS = ['useful', 'not_useful', 'too_late', 'incorrect']
const MISSION_CAP_TEXT = {
  local_brief: ['Local brief', 'A short brief for an upcoming event or deadline, made from what is on this Mac.'],
  local_drafts: ['Local drafts', 'Unsent drafts, such as two introductions for a conference. Ruby never sends them.'],
  deadline_check: ['Deadline check', 'A checklist of what is still open before a deadline.'],
  public_research: ['Public research', 'Reading public agenda and speaker pages of an event catalog you approved.']
}
const MISSION_MODE_TEXT = { off: 'Off', ask: 'Ask each time', auto: 'Automatic' }
const MISSION_LABEL_TEXT = { useful: 'Useful', not_useful: 'Not useful', too_late: 'Too late', incorrect: 'Incorrect' }
const MISSION_KIND_TEXT = { conference: 'Conference packet', meeting: 'Meeting packet', deadline: 'Deadline checklist',
  comparison: 'Options comparison' }
const MISSION_STATE_TEXT = {
  proposed: ['Proposed', 'neutral'], ready: ['Ready to prepare', 'neutral'], running: ['Preparing', 'neutral'],
  verifying: ['Checking the result', 'neutral'], complete: ['Ready to read', 'ok'],
  waiting_approval: ['Waiting for your approval in Ruby\u2019s local tool', 'warn'], blocked: ['Blocked', 'warn'],
  retry_at: ['Will try again later', 'warn'], needs_review: ['Needs your review in Ruby\u2019s local tool', 'warn'],
  cancelled: ['Cancelled', 'neutral'], expired: ['Expired', 'neutral'], failed: ['Failed', 'bad'],
  superseded: ['Replaced by a newer version', 'neutral'], undone: ['Undone', 'neutral']
}
const MISSION_PROPOSAL_TEXT = { raise_priority: 'Prepare missions like this one earlier',
  lower_priority: 'Prepare missions like this one later' }
const MISSION_ACTIVE = ['proposed', 'ready', 'running', 'verifying', 'waiting_approval', 'blocked', 'retry_at', 'needs_review']
const MISSION_CODE_TEXT = {
  needs_missions: 'This Ruby has no mission support yet: the checkout Ruby was installed from has no mission adapter. Nothing runs.',
  missions_unpinned: 'This Ruby Controls build does not trust any mission adapter yet. Missions stay unavailable until Ruby and Ruby Controls are updated together.',
  contract_mismatch: 'Ruby\u2019s mission adapter is not the version this Ruby Controls was built for, so it was not started. Update Ruby or Ruby Controls so they match.',
  unsafe_path: 'Ruby\u2019s install manifest or checkout failed the safety check (a link, another owner, or writable by others), so nothing was started.',
  crlf_checkout: 'Ruby\u2019s checkout has Windows (CRLF) line endings, so its mission files do not match what Ruby Controls trusts and nothing was started. Ruby itself is not out of date: clone it again with LF line endings (for example git -c core.autocrlf=false clone) or use the release ZIP, then reinstall.',
  checkout_group_writable: 'Ruby\u2019s checkout can be changed by your group or by other users (usual after a clone made with umask 002), so nothing was started. Use a fresh private clone with umask 077, then reload this page.',
  mission_unavailable: 'Ruby\u2019s mission adapter did not answer in time. Nothing was changed.',
  mission_bad_reply: 'Ruby\u2019s mission adapter answered in a form this page does not accept. Nothing was changed.',
  mission_denied: 'Ruby refused without a reason this page can show. Nothing was changed.',
  stale_revision: 'Mission settings changed elsewhere since you reviewed them. Nothing was changed; review again.',
  no_change: 'Nothing would change.',
  not_found: 'That mission or suggestion is no longer there (it may have changed elsewhere).',
  disclosure_required: 'Automatic public research needs its sources set up and the disclosure accepted in Ruby\u2019s own local setup first. Nothing was changed.',
  intent_expired: 'This review expired. Nothing was changed; review again.',
  intent_invalid: 'This review is no longer valid. Nothing was changed; review again.',
  unsupported_topology: TOPOLOGY_TEXT,
  not_ruby_profile: 'Missions belong to the Ruby profile. Switch to it to see them.',
  not_set_up: 'Missions are not set up yet. Set them up with Ruby\u2019s own local mission setup on this computer first; this page cannot do that.',
  missions_held: 'Ruby is paused, so Missions cannot be turned on now. Turning them off or cancelling a mission still works. Nothing was changed.',
  missions_stopped: 'Your STOP pauses Missions, and saving with Missions on cannot resume them. To resume, turn Missions off and save, then turn them on and save. Nothing was changed.',
  invalidate_failed: 'Ruby could not confirm that the mission approvals it handed to Hands were withdrawn, so it refused this change. Nothing was changed.',
  bridge_unavailable: 'Ruby\u2019s mission approval bridge did not answer, so Ruby refused this change. Nothing was changed.',
  unreachable: 'Ruby Controls did not answer. Nothing was changed.'
}
// Ruby's own gate codes (optional in the summary) that mean the user paused Ruby or its control state is unreadable.
const MISSION_HELD_GATES = ['held', 'stop_invalid', 'control_unavailable']
export const missionErrText = (code) => `${MISSION_CODE_TEXT[code] || 'Ruby refused this change. Nothing was changed.'} (${isStr(code) && code ? code : 'error'})`
export const missionStateText = (s) => (Object.hasOwn(MISSION_STATE_TEXT, s) ? MISSION_STATE_TEXT[s][0] : 'Unknown state')
export const missionKindText = (k) => (Object.hasOwn(MISSION_KIND_TEXT, k) ? MISSION_KIND_TEXT[k] : 'Unrecognised kind')

// The summary only counts when every field has the frozen shape; anything else is read-only and unusable.
export function missionsUsable(m) {
  if (!m || m.ok !== true || !Number.isInteger(m.revision) || m.revision < 0 || typeof m.enabled !== 'boolean') return false
  const c = m.capabilities
  if (!c || typeof c !== 'object' || Array.isArray(c) || Object.keys(c).length !== MISSION_CAPS.length) return false
  if (!MISSION_CAPS.every((k) => MISSION_MODES.includes(c[k]))) return false
  if (!Array.isArray(m.missions) || !Array.isArray(m.proposals)) return false
  if (Object.hasOwn(m, 'gate') && m.gate !== null && !isStr(m.gate)) return false
  for (const k of ['hold', 'stop', 'held', 'revocations_pending']) if (Object.hasOwn(m, k) && typeof m[k] !== 'boolean') return false
  return m.missions.every((x) => x && isStr(x.id) && isStr(x.state) && isStr(x.kind)) &&
    m.proposals.every((x) => x && isStr(x.id) && isStr(x.kind))
}

// One plain line for the activity count: what Ruby is doing, by state, never by content.
export function missionCountsText(list) {
  if (!list.length) return 'No missions.'
  const n = {}
  for (const x of list) n[x.state] = (n[x.state] || 0) + 1
  const parts = Object.entries(n).map(([s, k]) => `${k} ${missionStateText(s).toLowerCase()}`)
  return `${list.length} mission${list.length === 1 ? '' : 's'}: ${parts.join(', ')}.`
}

// What Ruby actually does. Held: Ruby's gate reports a hold, or the backend's reading of the markers by Ruby's own
// rule (`held`; an expired Pause no longer holds). A HOLD marker alone counts only when neither says otherwise.
// Stopped: Ruby reports that its STOP pauses Missions; they resume only by turning them off, saving, and turning them
// on again (never by a mode change).
export function missionGate(m) {
  const gate = m && Object.hasOwn(m, 'gate') ? m.gate : undefined
  const rubyClear = gate === null || gate === 'stopped'   // Ruby's gate looked at its HOLD and found none in force
  return {
    notSetUp: m.revision === 0,
    held: MISSION_HELD_GATES.includes(gate) || (typeof m.held === 'boolean' ? m.held : m.hold === true && !rubyClear),
    stopped: gate === 'stopped',
    stopOnRecord: m.stop === true && gate === undefined,
    // any other closing code Ruby reports while Missions are on (environment_changed, firewall_refused, ...)
    blocked: m.enabled && isStr(gate) && !['disabled', 'not_set_up', 'stopped', ...MISSION_HELD_GATES].includes(gate) ? gate : null,
    on: m.enabled && gate !== 'stopped'
  }
}
// The switch shows Ruby's own setting; a STOP that pauses Missions is shown beside it.
const draftOf = (m) => ({ base: m.revision, enabled: m.enabled, capabilities: { ...m.capabilities } })
const draftDirty = (d, m) => d.enabled !== m.enabled || MISSION_CAPS.some((k) => d.capabilities[k] !== m.capabilities[k])
const SAFE_ID = /^[A-Za-z0-9._:-]{1,128}$/
// Short labels that tell missions of the same kind apart: the id without its `m-` / `p-` prefix, cut to the shortest
// length (at least 6) at which every label in the list is different. Ids are Ruby's random codes, never content.
export function missionShortIds(list) {
  const ids = list.map((x) => String(x.id))
  const base = ids.map((id) => id.replace(/^[a-z]-/, ''))
  const distinct = new Set(ids).size
  let n = 6
  while (n < 128 && new Set(base.map((b, i) => `${ids[i].slice(0, 2)}${b.slice(0, n)}`)).size < distinct) n += 1
  return new Map(ids.map((id, i) => [id, base[i].slice(0, n)]))
}
export const missionReadyCount = (m) => (missionsUsable(m) ? m.missions.filter((x) => x.state === 'complete').length : 0)
const PENDING_TEXT = 'Ruby has not confirmed that the mission approvals it handed to Hands were withdrawn. What this page shows is Ruby\u2019s state on this computer; nothing outside this computer is confirmed as cancelled.'

export function MissionsPanel({ ctx, m, stale = null, reload }) {
  const usable = missionsUsable(m)
  const [draft, setDraft] = useState(usable ? draftOf(m) : null)
  const [pending, setPending] = useState(null)   // { op, payload, pv, at, label, done }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [labels, setLabels] = useState({})
  const [, setTick] = useState(0)
  const live = useRef(true)
  const used = useRef(new Set())
  const reviewRef = useRef(null)
  useEffect(() => () => { live.current = false }, [])
  useEffect(() => { if (pending && reviewRef.current && typeof reviewRef.current.focus === 'function') reviewRef.current.focus() }, [pending && pending.pv.intent])
  const rev = usable ? m.revision : null
  // Ruby's revision moved (another tab, the worker, the CLI): an open review is withdrawn; an untouched draft follows.
  useEffect(() => {
    if (!usable) return
    if (pending && pending.payload.revision !== rev) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'Mission settings changed in Ruby since you reviewed them, so this review can no longer be confirmed. Nothing was changed; review again.' })
    }
    setDraft((d) => (!d || !draftDirty(d, m) ? draftOf(m) : d))   // edits in progress are kept (they stay bound to their base)
  }, [rev, usable])
  useEffect(() => {
    if (stale && pending) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'The open review was withdrawn because Ruby could not be reached. Nothing was changed.' })
    }
  }, [stale])
  useEffect(() => {
    if (!pending || typeof ctx.setTimeout !== 'function') return undefined
    const left = pending.at + pending.pv.expires_in_s * 1000 - Date.now()
    const stop = ctx.setTimeout(() => { if (live.current) setTick((n) => n + 1) }, Math.max(0, left) + 50)
    return () => { if (typeof stop === 'function') stop() }
  }, [pending])

  const restrictions = e('section', { className: 'rc-card rc-span', 'aria-label': 'Mission restrictions', 'data-rc': 'mission-restrictions' },
    e('h2', null, 'What missions can never do'),
    e('ul', { className: 'rc-list' },
      e('li', null, 'Buy anything or delete anything: never delegated, whatever the settings say.'),
      e('li', null, 'Send messages, change your calendar or create tasks: not available (Ruby has no qualified way to do it).'),
      e('li', null, 'Change Todoist: only through Ruby\u2019s existing exact approval, never from this page.'),
      e('li', null, 'Approve prepared work: only in Ruby\u2019s local tool, with an interactive check. Nothing here approves.'),
      e('li', null, 'Research the web on its own: public research needs its sources set up and a disclosure accepted in Ruby\u2019s local setup first.'),
      e('li', null, 'Show mission text, titles or file paths here. Read prepared packets in Ruby\u2019s local viewer.')))
  const staleBox = stale ? e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', role: 'alert', 'data-rc': 'stale' },
    `Ruby Controls could not refresh Missions from Ruby (${stale}). What you see may be out of date; changes are paused until Ruby answers again.`) : null
  const wrap = (...kids) => e('div', { className: 'rc', role: 'region', 'aria-label': 'Ruby Missions' },
    e('div', { className: 'rc-head' }, e('h1', null, 'Missions'), e('span', { className: 'rc-chip' }, `Profile: ${TARGET}`)),
    e('div', { className: 'rc-grid' }, staleBox, ...kids, restrictions))

  if (!m || m.ok !== true) {
    return wrap(e('section', { className: 'rc-card rc-span', 'aria-label': 'Missions unavailable', 'data-rc': 'missions-unavailable' },
      e('h2', null, 'Missions are not available'),
      e('p', null, missionErrText(m && m.code)),
      e('p', { className: 'rc-muted' }, 'Nothing on this page can start, change or approve a mission while this is shown.')))
  }
  if (!usable || !draft) {
    return wrap(e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', 'data-rc': 'missions-unreadable' },
      'Ruby reported missions in a form this page does not understand, so nothing can be changed here.'))
  }

  const expired = !!(pending && Date.now() >= pending.at + pending.pv.expires_in_s * 1000)
  const locked = busy || !!pending || !!stale
  const review = async (op, payload, label, done) => {
    if (busy || stale) return
    setBusy(true); setMsg(null)
    try {
      const pv = await ctx.rest('/missions/intent', { method: 'POST', body: { target_profile: TARGET, op, payload } })
      if (!live.current) return
      if (!pv || pv.ok !== true || !isStr(pv.intent) || !pv.intent || !Array.isArray(pv.effects) || !pv.effects.length ||
          !pv.effects.every(isStr) || typeof pv.expires_in_s !== 'number' || pv.expires_in_s <= 0) {
        setMsg({ tone: 'bad', text: 'Ruby Controls did not return a complete review, so this cannot be confirmed. Nothing was changed.' })
        return
      }
      setPending({ op, payload, pv, at: Date.now(), label, done })
    } catch (err) {
      if (live.current) setMsg({ tone: 'bad', text: `Not reviewed: ${missionErrText(parseRestError(err).code)}` })
    } finally { if (live.current) setBusy(false) }
  }
  const confirm = async () => {
    const p = pending
    if (!p || busy || stale || Date.now() >= p.at + p.pv.expires_in_s * 1000) return
    if (used.current.has(p.pv.intent) || p.payload.revision !== m.revision) return
    used.current.add(p.pv.intent)   // one confirmation, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      const r = await ctx.rest('/missions/commit', { method: 'POST', body: { target_profile: TARGET, op: p.op, payload: p.payload, intent: p.pv.intent } })
      if (!live.current) return
      setPending(null)
      setMsg(r && r.revocations_pending === true
        ? { tone: 'warn', text: `Done by Ruby on this computer \u2014 ${p.done} ${PENDING_TEXT}` }
        : { tone: 'ok', text: `Done by Ruby \u2014 ${p.done}` })
      await reload()
    } catch (err) {
      if (live.current) { setPending(null); setMsg({ tone: 'bad', text: `Not changed: ${missionErrText(parseRestError(err).code)}` }) }
    } finally { if (live.current) setBusy(false) }
  }
  const reviewBox = pending ? e('div', { className: 'rc-review rc-span', role: 'group', 'aria-label': 'Review before Ruby changes anything', 'data-review': pending.op, tabIndex: -1, ref: reviewRef },
    e('p', { className: 'rc-review-head' }, pending.label),
    e('p', { className: 'rc-muted' }, 'Ruby says this change will:'),
    e('ul', { className: 'rc-list', 'data-rc': 'effects' }, ...pending.pv.effects.map((t, i) => e('li', { key: String(i) }, t))),
    expired ? e('p', { className: 'rc-muted', role: 'alert', 'data-rc': 'expired' }, 'This review expired. Cancel and review again.')
      : e('p', { className: 'rc-muted' }, `Nothing changes unless you confirm. This review is valid for ${Math.max(1, Math.round(pending.pv.expires_in_s / 60))} min.`),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || !!stale || expired, onClick: confirm }, 'Confirm'),
      e('button', { type: 'button', disabled: busy, onClick: () => setPending(null) }, 'Cancel'))) : null

  const d = draft.base === m.revision || draftDirty(draft, m) ? draft : draftOf(m)
  const dirty = draftDirty(d, m)
  const g = missionGate(m)
  // A STOP pauses Missions that are on (Ruby says so, or it reports no gate and a STOP is on record): only turning
  // them off, saving, then on again resumes them; Ruby Controls refuses any other save with them on (missions_stopped).
  const stopPaused = m.enabled && (g.stopped || g.stopOnRecord)
  // Not set up: nothing here can change Missions. Held: Missions can be turned off (and modes changed with them
  // off), never turned on; Ruby Controls refuses that too (missions_held). Stop-paused: modes change only with them off.
  const capsLocked = locked || g.notSetUp || ((g.held || stopPaused) && d.enabled)
  const lockReason = g.notSetUp || locked ? null
    : g.held && d.enabled ? 'Ruby is paused: the modes stay locked while Missions are on. Turn Missions off to change them; turning Missions on waits until Ruby resumes.'
    : g.held ? 'Ruby is paused, so Missions cannot be turned on until Ruby resumes.'
    : stopPaused && d.enabled ? 'Your STOP pauses Missions. To resume, turn Missions off and save, then turn them on and save: each step has its own review, and a mode change never resumes them.'
    : null
  const setCap = (k) => (ev) => { const v = ev.target.value; setDraft((x) => ({ ...x, capabilities: { ...x.capabilities, [k]: v } })) }
  const settings = e('section', { className: 'rc-card', 'aria-label': 'Mission settings', 'data-rc': 'mission-settings' },
    e('h2', null, 'Settings'),
    e('p', { className: 'rc-muted' }, 'Ruby prepares a finite piece of work \u2014 a conference or meeting packet, a deadline checklist or an options comparison \u2014 before a deadline, and stops at the deadline. Missing settings mean off.'),
    e('div', { className: 'rc-form' },
      e('label', { htmlFor: 'rc-ms-enabled' }, 'Missions'),
      e('div', { className: 'rc-row' }, e('input', { id: 'rc-ms-enabled', type: 'checkbox', checked: d.enabled, disabled: locked || g.notSetUp || (g.held && !d.enabled),
        onChange: (ev) => { const v = ev.target.checked; setDraft((x) => ({ ...x, enabled: v })) } }), e('span', null, d.enabled ? 'On' : 'Off'),
        stopPaused && d.enabled ? e('span', { className: 'rc-state', 'data-tone': 'warn', 'data-rc': 'missions-stop-chip' }, 'Paused by your STOP') : null),
      ...MISSION_CAPS.flatMap((k) => [
        e('label', { key: `l-${k}`, htmlFor: `rc-ms-${k}` }, MISSION_CAP_TEXT[k][0]),
        e('div', { key: `c-${k}` },
          e('select', { id: `rc-ms-${k}`, value: d.capabilities[k], disabled: capsLocked, onChange: setCap(k), 'aria-describedby': `rc-ms-${k}-note` },
            ...MISSION_MODES.map((v) => e('option', { key: v, value: v }, MISSION_MODE_TEXT[v]))),
          e('p', { id: `rc-ms-${k}-note`, className: 'rc-muted' }, MISSION_CAP_TEXT[k][1],
            k === 'public_research' ? ' Automatic stays off until its sources and disclosure are set up in Ruby\u2019s local setup.' : ''))])),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', disabled: locked || !dirty || g.notSetUp || ((g.held || stopPaused) && d.enabled),
        onClick: () => review('configure', { revision: d.base, enabled: d.enabled, capabilities: { ...d.capabilities } }, 'Change mission settings', 'mission settings saved.') }, 'Review changes'),
      e('button', { type: 'button', disabled: locked || !dirty, onClick: () => setDraft(draftOf(m)) }, 'Revert')),
    dirty && d.base !== m.revision ? e('p', { className: 'rc-muted', role: 'status' }, 'Ruby\u2019s mission settings changed while you were editing. Revert to see the current ones, or review to find out whether yours still apply.') : null,
    g.notSetUp ? e('p', { className: 'rc-muted', 'data-rc': 'missions-setup-note' }, 'Set Missions up first with Ruby\u2019s local mission setup on this computer (ruby_mission_setup.py): the events, sources and limits Ruby may use are chosen there, never on this page.') : null,
    lockReason ? e('p', { className: 'rc-muted', role: 'note', 'data-rc': 'missions-locked-reason' }, lockReason) : null,
    !g.notSetUp && !g.held && d.enabled && !m.enabled && m.stop === true ? e('p', { className: 'rc-muted', 'data-rc': 'missions-consent-note' }, 'A STOP is on record. Turning Missions on is your fresh consent from now: that STOP no longer pauses Missions.') : null)

  const shortIds = missionShortIds(m.missions)
  const row = (x) => {
    const [stText, tone] = Object.hasOwn(MISSION_STATE_TEXT, x.state) ? MISSION_STATE_TEXT[x.state] : ['Unknown state', 'neutral']
    const name = `${missionKindText(x.kind)} ${x.id}`
    const label = Object.hasOwn(labels, x.id) ? labels[x.id] : 'useful'
    return e('li', { key: x.id, className: 'rc-mission', 'data-mission': x.id, 'data-state': x.state },
      e('div', { className: 'rc-row' }, e('strong', null, missionKindText(x.kind)),
        e('span', { className: 'rc-chip', 'data-rc': 'mission-short', title: `Mission ${x.id}` }, `#${shortIds.get(String(x.id))}`),
        e('span', { className: 'rc-muted' }, x.id),
        e('span', { className: 'rc-state', 'data-tone': tone }, stText)),
      x.state === 'waiting_approval' ? e('p', { className: 'rc-muted' }, 'Approve or decline it in Ruby\u2019s local tool. This page cannot approve.') : null,
      x.state === 'complete' && SAFE_ID.test(String(x.id)) ? e('p', { className: 'rc-muted', 'data-rc': 'mission-viewer' }, 'Read it in Ruby\u2019s local viewer on this computer: ',
        e('code', null, `ruby_mission_setup.py --data-dir <Ruby workspace> inspect ${x.id}`), ' lists its files, then ',
        e('code', null, 'ruby_mission_setup.py --data-dir <Ruby workspace> read a-<file id>'), ' shows one in your terminal.') : null,
      e('div', { className: 'rc-row rc-actions' },
        MISSION_ACTIVE.includes(x.state) ? e('button', { type: 'button', 'data-kind': 'danger', disabled: locked, 'aria-label': `Cancel ${name}`,
          onClick: () => review('cancel', { revision: m.revision, id: x.id }, `Cancel ${name}`, `${name} cancelled.`) }, 'Cancel\u2026') : null,
        x.state === 'complete' ? e('button', { type: 'button', disabled: locked, 'aria-label': `Undo ${name}`,
          onClick: () => review('undo', { revision: m.revision, id: x.id }, `Undo ${name}`, `${name} undone.`) }, 'Undo\u2026') : null,
        x.state === 'complete' ? e('select', { 'aria-label': `Feedback for ${name}`, value: label, disabled: locked,
          onChange: (ev) => { const v = ev.target.value; setLabels((o) => ({ ...o, [x.id]: v })) } },
        ...MISSION_LABELS.map((v) => e('option', { key: v, value: v }, MISSION_LABEL_TEXT[v]))) : null,
        x.state === 'complete' ? e('button', { type: 'button', disabled: locked, 'aria-label': `Send feedback for ${name}`,
          onClick: () => review('feedback', { revision: m.revision, id: x.id, label }, `Feedback for ${name}: ${MISSION_LABEL_TEXT[label]}`, `feedback recorded for ${name}.`) }, 'Send feedback\u2026') : null))
  }
  const activity = e('section', { className: 'rc-card', 'aria-label': 'Mission activity', 'data-rc': 'mission-activity' },
    e('h2', null, 'Activity'),
    e('p', { className: 'rc-muted', 'data-rc': 'mission-counts' }, missionCountsText(m.missions)),
    m.missions.length ? e('ul', { className: 'rc-list' }, ...m.missions.map(row))
      : e('p', { className: 'rc-muted', 'data-rc': 'missions-empty' }, g.notSetUp
        ? 'No missions. Nothing is set up, so Ruby prepares nothing.'
        : m.enabled
        ? 'No missions yet. Ruby starts one only for an event or deadline you set up in Ruby\u2019s own local setup.'
        : 'Missions are off, so Ruby prepares nothing. Turn them on in Settings to let Ruby prepare work before your deadlines.'))
  const learning = e('section', { className: 'rc-card', 'aria-label': 'Mission learning', 'data-rc': 'mission-learning' },
    e('h2', null, 'Learning'),
    e('p', { className: 'rc-muted' }, 'Ruby learns only from your feedback on finished missions. It suggests a change after repeated feedback of the same kind, and nothing changes until you accept. Learning never widens what Ruby may do.'),
    m.proposals.length ? e('ul', { className: 'rc-list' }, ...m.proposals.map((q) => {
      const what = Object.hasOwn(MISSION_PROPOSAL_TEXT, q.kind) ? MISSION_PROPOSAL_TEXT[q.kind] : 'Unrecognised suggestion'
      return e('li', { key: q.id, 'data-proposal': q.id },
        e('div', { className: 'rc-row' }, e('strong', null, what), e('span', { className: 'rc-muted' }, q.id)),
        e('div', { className: 'rc-row rc-actions' },
          e('button', { type: 'button', disabled: locked || !Object.hasOwn(MISSION_PROPOSAL_TEXT, q.kind), 'aria-label': `Accept suggestion ${q.id}`,
            onClick: () => review('decide', { revision: m.revision, id: q.id, accept: true }, `Accept: ${what}`, `suggestion ${q.id} accepted.`) }, 'Accept\u2026'),
          e('button', { type: 'button', disabled: locked, 'aria-label': `Reject suggestion ${q.id}`,
            onClick: () => review('decide', { revision: m.revision, id: q.id, accept: false }, `Reject: ${what}`, `suggestion ${q.id} rejected.`) }, 'Reject\u2026')))
    })) : e('p', { className: 'rc-muted', 'data-rc': 'proposals-empty' }, 'No suggestions.'),
    e('button', { type: 'button', disabled: locked || g.notSetUp, onClick: () => review('reset', { revision: m.revision }, 'Reset mission learning', 'mission learning reset.') }, 'Reset learning\u2026'))

  const [statusText, statusTone] = g.notSetUp
    ? ['Missions are not set up. Nothing runs until you set them up in Ruby\u2019s own local mission setup.', 'neutral']
    : g.held ? ['Ruby is paused, so Missions do no work. You can turn Missions off or cancel a mission here; turning them on waits until Ruby resumes.', 'warn']
    : g.stopped && m.enabled ? ['Missions are stopped: Ruby has done no mission work since your STOP. To resume, turn Missions off and save, then turn them on and save.', 'warn']
    : g.blocked ? [`Missions are on, but Ruby reports that they cannot run right now (${g.blocked}). Nothing is prepared until Ruby\u2019s own check passes again.`, 'warn']
    : m.enabled && g.stopOnRecord ? ['Missions are on in settings and a STOP is on record, but Ruby did not report whether that STOP pauses them, so treat them as stopped. To resume, turn Missions off and save, then turn them on and save.', 'warn']
    : m.enabled ? ['Missions are on. Ruby prepares work only within the settings below and Ruby\u2019s own limits.', 'ok']
    : ['Missions are off.', 'neutral']
  const expiredHold = m.hold === true && !g.held && !g.notSetUp
    ? e('p', { className: 'rc-muted rc-span', 'data-rc': 'missions-hold-expired' }, Object.hasOwn(m, 'gate') && m.gate === null
      ? 'A pause marker is still on record, but it has expired: Ruby reports that Missions are running.'
      : 'A pause marker is still on record, but it has expired, so it does not pause Missions.') : null
  const ready = m.missions.filter((x) => x.state === 'complete').length
  const readyBox = ready ? e('div', { className: 'rc-msg rc-span', 'data-tone': 'ok', 'data-rc': 'missions-ready' },
    `${ready} prepared ${ready === 1 ? 'packet is' : 'packets are'} ready to read. Open ${ready === 1 ? 'it' : 'them'} in Ruby\u2019s local viewer on this computer (see each mission below); this page never shows their text.`) : null
  const pendingBox = m.revocations_pending === true ? e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', role: 'status', 'data-rc': 'missions-revocations' }, PENDING_TEXT) : null
  return wrap(
    e('div', { className: 'rc-msg rc-span', 'data-tone': statusTone, 'data-rc': 'missions-status' }, statusText),
    expiredHold, pendingBox, readyBox,
    msg ? e('div', { className: 'rc-msg rc-span', 'data-tone': msg.tone, role: 'status' }, msg.text) : null,
    reviewBox, settings, activity, learning)
}

// ---------- Provider choices (Beta 6): task manager, model, private messages ----------
// Ruby's provider_setup service decides through dashboard/plugin_api.py; the options are what this Hermes profile
// already has connected (supplied by Hermes on the server side, never by this page). Every change is review -> one
// confirm; nothing here signs in, asks for a credential or grants the model permission.

const PROVIDER_ROLES = [['tasks', 'Task manager'], ['model', 'Model'], ['messages', 'Private messages']]
const PROVIDER_NOUN = { tasks: 'task manager', model: 'model route', messages: 'private messaging channel' }
const PROVIDER_FEATURE_TEXT = { read: 'read tasks', edit: 'edit tasks', complete: 'complete tasks', chat: 'answer prompts',
  structured: 'give structured answers', notify: 'send you private messages', feedback: 'read your replies as feedback' }
const PROVIDER_STATE_LABEL = { off: 'Not chosen', selected: 'Chosen', unavailable: 'Unavailable', changed: 'Changed in Hermes',
  needs_confirmation: 'Needs confirmation', unverified: 'Cannot be checked here' }
const PROVIDER_STATE_TONE = { selected: 'ok', unavailable: 'bad', changed: 'warn', needs_confirmation: 'warn', unverified: 'warn' }
const PROVIDER_CHANGED_TEXT = { binding: 'what it connects to', location: 'where it runs', rights: 'what it may do' }
const PROVIDER_GRANT_TEXT = {
  granted: ['ok', 'Model permission: granted for this exact route. Ruby still checks its daily limits before every request.'],
  missing: ['warn', 'Not active yet: Ruby has no model permission for this route, so it does not use it. That permission (label, model and daily limits) is granted outside this page.'],
  stale: ['warn', 'Not active: the model permission no longer matches what it was granted for, so Ruby does not use this model until it is granted again outside this page.'],
  outdated: ['warn', 'Not active: Ruby\u2019s model permission now names the provider and endpoint, and the one you gave earlier does not. Review the new disclosure and confirm it again outside this page; Ruby uses no model until then.'],
  other_route: ['warn', 'Not active: Ruby\u2019s model permission is for a different route (another provider or endpoint), so Ruby does not use this one.'],
  unverified: ['warn', 'Ruby Controls cannot check the model permission here, so this model is not shown as active.'],
  unreadable: ['bad', 'Ruby could not read its model permission, so it does not use this model.']
}
const PROVIDER_LEGACY_TASK = { todoist: 'Todoist collector settings', reminders: 'Reminders collector settings', unreadable: 'collector settings Ruby Controls could not read' }
const PROVIDER_LEGACY_MODEL = { 'llama.cpp': 'a local model server (llama.cpp)', 'openai-local': 'a local compatible model server', hermes: 'a Hermes model route', unreadable: 'model settings Ruby Controls could not read' }
const PROVIDER_CODE_TEXT = {
  needs_providers: 'This Ruby has no provider choices yet (or its install record is missing). Update Ruby, then reload this page.',
  contract_mismatch: 'Ruby\u2019s provider choice files do not match the version Ruby Controls trusts. Nothing was changed. Update Ruby or Ruby Controls so they match, then reload.',
  crlf_checkout: 'Ruby\u2019s checkout has Windows line endings, so Ruby Controls does not trust its provider files. Check it out with LF line endings.',
  checkout_group_writable: 'Ruby\u2019s checkout can be changed by other users, so Ruby Controls does not run its provider code. Remove group and other write permission from it.',
  unsafe_path: 'A Ruby path is a link or is not private, so Ruby Controls does not use it. Nothing was changed.',
  invalid_settings: 'Ruby\u2019s saved provider choices (providers.json) are damaged, so Ruby uses none of them. Reset them with \u201crubyctl.py providers disconnect all\u201d.',
  unsafe_storage: 'Ruby\u2019s saved provider choices are not private to you (or are a link), so Ruby uses none of them. Make providers.json owner-only, or reset it with \u201crubyctl.py providers disconnect all\u201d.',
  no_workspace: 'Ruby\u2019s workspace is missing. Install or repair Ruby first.',
  invalid_inventory: 'Hermes supplied provider details that Ruby does not accept, so nothing can be chosen. Nothing was changed.',
  host_unavailable: 'Hermes has not supplied this profile\u2019s connections to Ruby Controls, so nothing can be chosen right now.',
  unavailable: 'That option is not connected in this Hermes profile right now. Nothing was changed.',
  confirm_cloud: 'A cloud model needs its disclosure confirmed first. Nothing was changed.',
  confirm_cloud_mismatch: 'The cloud disclosure changed since you read it. Read it again and confirm. Nothing was changed.',
  confirmation_not_applicable: 'Only cloud models need a disclosure confirmation. Nothing was changed.',
  no_change: 'That is already how it is. Nothing was changed.',
  intent_invalid: 'Something changed in Ruby or Hermes since you reviewed this, so it was not done. Review again.',
  intent_expired: 'This review expired. Review again.',
  unsupported_topology: TOPOLOGY_TEXT,
  provider_unavailable: 'Ruby could not be reached for provider choices right now. Nothing was changed.',
  provider_bad_reply: 'Ruby answered in a form this page does not understand, so nothing can be changed here.',
  provider_host_error: 'Hermes could not supply this profile\u2019s connections right now. Nothing was changed.',
  ruby_not_installed: 'Ruby is not installed in this profile.',
  not_ruby_profile: 'Provider choices are only available in the Ruby profile.'
}
const providerErrText = (code) => PROVIDER_CODE_TEXT[code] || `Not available (${code || 'unknown'}).`
const PROVIDER_LIMITS = [
  'Each choice is optional. Ruby works with any of them left unchosen.',
  'Choosing is not permission: Ruby checks the account, recipient, cost and content again every time it uses a choice.',
  'No sign-in here. Ruby reuses what Hermes already authorized, and this page never asks for a password, token or account.',
  'Ruby never switches to another provider on its own. If a choice stops being available, it shows here and Ruby does not use it.',
  'Choosing a model does not grant Ruby permission to use it. That permission (label, model and daily limits) is granted outside this page, with \u201crubyctl.py providers permit\u201d. The label is your own name for it, kept in Ruby; it does not choose a Hermes account.',
  'Ruby treats every Hermes model route as remote, even one on this computer: it cannot verify where an endpoint processes requests. Work and local-only items are never sent to it, and a different provider or endpoint always needs a new confirmation.',
  'Disconnecting works even when Hermes cannot be reached, and changes nothing in Hermes.'
]

// control7: where the model permission is granted. This page shows the state only; the owner CLI previews the
// exact disclosure and grants it only for the code that preview showed (docs/PROVIDERS.md).
export function providerGrantHow(key, permission, cloud = false) {
  if (!['missing', 'stale', 'outdated', 'other_route'].includes(permission)) return null
  const cost = cloud ? ' --daily-cost-usd \u2026 --reserve-usd \u2026' : ''
  return `To give Ruby this permission, run \u201crubyctl.py providers permit model ${key} --label \u2026 --model \u2026 --scope judge --daily-requests \u2026 --daily-tokens \u2026${cost}\u201d where Ruby is installed. --label is your own name for this permission, kept in Ruby; it is not a Hermes auth profile and is not sent. It shows the exact data-sharing and cost disclosure, naming the provider and endpoint, and a code, and grants nothing until you repeat it with that code. This page does not grant it.`
}

// controls8: without a host, the same choice from the owner's terminal. Ruby's own rubyctl asks this profile's Hermes
// directly (the Python that runs Hermes, its checkout on PYTHONPATH, HERMES_HOME = the Ruby profile); tested in
// tests/test_backend_discovery.py. Shown for the default ~/.hermes install; docs/PROVIDERS.md has the general form.
export const PROVIDER_CLI = {
  status: 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py providers status',
  select: 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py providers select tasks <key>',
  selectModel: 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py providers select model <key> --confirm-cloud <code>'
}
export const PROVIDER_TASKS_EXAMPLE = 'For example, Hermes Kanban appears here once this profile has the kanban toolset turned on in Hermes. Ruby only reads its board.'
function providerCliBox() {
  return e('div', { className: 'rc-note rc-span', 'data-rc': 'providers-cli' },
    e('p', null, 'You can still choose from a terminal, in the folder of Ruby\u2019s checkout. This asks this profile\u2019s Hermes directly and changes only Ruby\u2019s choice:'),
    e('p', null, e('code', { 'data-rc': 'providers-cli-status' }, PROVIDER_CLI.status)),
    e('p', null, e('code', { 'data-rc': 'providers-cli-select' }, PROVIDER_CLI.select)),
    e('p', null, e('code', { 'data-rc': 'providers-cli-select-model' }, PROVIDER_CLI.selectModel)),
    e('p', { className: 'rc-muted' }, 'Use the key that status lists. For a model, status also shows the provider, the endpoint, the disclosure and its confirmation code; read it, then select with that code. If Hermes is installed somewhere else, use those paths and add --hermes-home <Hermes folder>. Reload this page afterwards to see the choice.'))
}

// controls11: how a model route's endpoint descriptor is named (the same words as Ruby's hermes_model.endpoint_text).
export function providerEndpointText(endpoint) {
  if (!isStr(endpoint) || !endpoint) return 'an endpoint Ruby Controls was not told'
  return endpoint.startsWith('hermes:') ? `Hermes\u2019 built-in endpoint for provider ${endpoint.slice(7)}` : endpoint
}
export function providerRouteText(o) {
  return isStr(o.provider) && o.provider ? `provider ${o.provider} at ${providerEndpointText(o.endpoint)}` : ''
}
export function providerOptionText(role, o) {
  const where = o.location === 'cloud' ? (role === 'model' ? 'treated as remote' : 'cloud') : o.location === 'local' ? 'local' : ''
  const route = role === 'model' ? providerRouteText(o) : ''
  const may = (o.features || []).map((f) => PROVIDER_FEATURE_TEXT[f] || f).join(', ')
  return `${o.key}${where ? ` \u00b7 ${where}` : ''}${route ? ` \u00b7 ${route}` : ''} \u00b7 may ${may}`
}

export function providerStateText(role, row, host, permission = null) {
  const noun = PROVIDER_NOUN[role]
  const key = row.selected
  if (row.state === 'off') {
    if (host !== 'supplied') return `Not chosen. ${host === 'error' ? 'Hermes could not supply' : 'Hermes has not supplied'} this profile\u2019s connections, so no ${noun} can be offered here. You can choose one with the terminal steps above.`
    return row.options.length ? `Not chosen. Ruby works without a ${noun}; choose one below if you want to.`
      : `No reviewed ${noun} is connected in this Hermes profile. Connect one in Hermes and it appears here. Ruby works without one.`
  }
  if (row.state === 'selected' && role === 'model' && permission !== 'granted') return `Chosen as your model route. Ruby uses \u2018${key}\u2019 only once its model permission covers this exact route (see below).`
  if (row.state === 'selected') return `Ruby may use \u2018${key}\u2019 within the rights shown below.`
  if (row.state === 'unavailable') return `\u2018${key}\u2019 is no longer available in this Hermes profile, so Ruby does not use it. Reconnect it in Hermes, or choose another one or disconnect it here. Ruby will not switch on its own.`
  if (row.state === 'changed') return `\u2018${key}\u2019 changed in Hermes since you chose it (${(row.changed || []).map((c) => PROVIDER_CHANGED_TEXT[c] || c).join(', ') || 'details'}), so Ruby does not use it. Review it and choose it again, or disconnect it.${role === 'model' && (row.changed || []).includes('binding') ? ' For a model route this means its provider or endpoint changed: your earlier confirmation and model permission do not cover the new one.' : ''}`
  if (row.state === 'needs_confirmation') return `The cloud disclosure for \u2018${key}\u2019 changed, so Ruby does not use it until you read and confirm the new one.`
  if (row.state === 'unverified') return `Saved as \u2018${key}\u2019, but Hermes has not supplied this profile\u2019s connections, so it cannot be checked here and is not shown as in use. You can still disconnect it.`
  return unknown(row.state)
}

function providerLegacyText(role, legacy) {
  if (role === 'tasks' && legacy.tasks.includes('reminders')) return 'Reminders is configured in collectors.json. Check Almanac below before changing it. A saved Hermes task manager takes priority.'
  if (role === 'tasks' && legacy.tasks.length) return `Earlier setup found: ${legacy.tasks.map((t) => PROVIDER_LEGACY_TASK[t] || t).join(' and ')}. It is kept as it is; this page does not read its credentials or change it.`
  if (role === 'model' && legacy.model) return `Earlier setup found: ${PROVIDER_LEGACY_MODEL[legacy.model] || legacy.model} (router.json). It is kept as it is; this page does not change it.`
  if (role === 'messages') return 'If Ruby was set up before this screen, its earlier delivery settings stay where they are; this page does not read or change them.'
  return null
}

const providersUsable = (p) => !!(p && p.ok === true && p.roles && PROVIDER_ROLES.every(([r]) => p.roles[r] && Array.isArray(p.roles[r].options)))

const ALMANAC_STATUS = {
  detected: 'Almanac detected on this Mac.',
  absent: 'Almanac was not found on this Mac.',
  unsupported: 'Almanac is not supported on this system.',
  custom: 'A custom Almanac setup is in place. Ruby will not replace it.',
  unavailable: 'Ruby could not check for Almanac.'
}
const ALMANAC_BLOCK = {
  calendar_conflict: 'A Hermes calendar is already configured. Ruby will not replace it.',
  tasks_conflict: 'Todoist or a saved task choice (even one on hold) is already configured. Ruby will not replace it.',
  needs_calendar: 'Enable Almanac Calendar first.',
  legacy_travel: 'Your manual travel setup has an OSRM fallback. If Apple Maps cannot estimate a route, Ruby may use OSRM. Choices leaves that setup intact.',
  settings_invalid: 'Ruby cannot verify the current settings. Pause jobs and check collectors.json before relying on this status.',
  unavailable: 'This source is unavailable.',
  demo: 'You cannot enable this source in demo mode.'
}
const ALMANAC_SOURCES = [
  ['calendar', 'Calendar', 'Ruby reads event titles, times and locations from Apple Calendar, plus calendar and account labels.'],
  ['reminders', 'Reminders', 'Ruby reads open reminder titles, lists and due dates from Apple Reminders. It discards any note previews returned by Almanac.'],
  ['travel', 'Travel', 'Almanac uses Apple Maps to estimate travel times from home or a previous event to event locations. Route locations may be sent to Apple Maps, including events Ruby later filters out.']
]

function almanacCard(a, locked, review) {
  if (!a) return null
  const status = Object.hasOwn(ALMANAC_STATUS, a.availability) ? ALMANAC_STATUS[a.availability] : ALMANAC_STATUS.unavailable
  return e('section', { className: 'rc-card rc-span', 'aria-label': 'Almanac', 'data-rc': 'provider-almanac' },
    e('h2', null, 'Almanac'),
    e('p', null, status, ' Access not checked. This page reads settings only. Almanac needs macOS permission for Calendars or Reminders when Ruby reads them. Enabling a source does not grant permission.'),
    e('p', { className: 'rc-muted' }, 'Read-only. Unmapped calendars and reminder lists default to WORK. Ruby keeps other setups intact. For new Almanac selections in Choices, Ruby does not fall back to another source if a read fails.'),
    ...ALMANAC_SOURCES.map(([source, title, detail]) => {
      const row = a.sources?.[source]
      const on = row?.enabled === true
      const cascade = on && source === 'calendar' && a.sources.travel?.enabled === true
      // Refusals apply to enabling only. A saved source can be removed even if Almanac is gone.
      const blocked = !on && (row?.enabled !== false || row.block !== null || a.availability !== 'detected')
      const held = on && source === 'reminders' && row.block === 'tasks_conflict'
      const reason = Object.hasOwn(ALMANAC_BLOCK, row?.block) ? ALMANAC_BLOCK[row.block] : ALMANAC_BLOCK.unavailable
      const action = `${on ? 'Disconnect' : 'Enable'} Almanac ${title}`
      return e('div', { key: source, className: 'rc-note', role: 'group', 'aria-label': title, 'data-rc': `almanac-${source}` },
        e('div', { className: 'rc-row' }, e('strong', null, title),
          e('span', { className: 'rc-state' }, row?.block === 'settings_invalid' ? 'Unknown' : held ? 'Configured' : on ? 'Enabled' : row?.enabled === false ? 'Off' : 'Unknown'),
          e('button', { type: 'button', disabled: locked || blocked,
            onClick: () => review('almanac', { source, enabled: !on },
              cascade ? `${action} and turn off Almanac Travel` : action,
              cascade ? 'Almanac Calendar and Travel disconnected.' : `Almanac ${title} ${on ? 'disconnected' : 'enabled'}.`) }, on ? action : `Review: ${action}`)),
        e('p', null, detail),
        cascade ? e('p', { className: 'rc-muted' }, 'Disconnecting Calendar also turns off Almanac Travel.') : null,
        held ? e('p', { className: 'rc-muted' }, 'A saved Hermes task choice may be holding Reminders. Ruby may not read them even though they are configured.') : null,
        blocked || row?.block === 'legacy_travel' ? e('p', { className: 'rc-muted' }, reason) : null)
    }))
}

// Separate from provider setup: no provider, permissions, scheduler or real booking involved.
function practiceView(v) {
  const ref = x => typeof x === 'string' && /^[0-9a-f]{64}$/.test(x)
  const stamp = x => Number.isSafeInteger(x) && x >= 0 && x <= 253402300799
  if (!v || Object.keys(v).length !== 3 || !['off', 'on', 'paused', 'revoked'].includes(v.state) || !ref(v.grant) ||
      !Array.isArray(v.watches) || v.watches.length > 128 || (['off', 'revoked'].includes(v.state) && v.watches.length)) return null
  return v.watches.every(w => w && Object.keys(w).length === 5 && ref(w.token) && ref(w.evidence) &&
    [w.checked_at, w.next_check, w.deadline].every(stamp) && w.checked_at <= w.next_check && w.next_check < w.deadline) ? v : null
}

function PracticePanel({ ctx, stale }) {
  const [view, setView] = useState(null)
  const [pending, setPending] = useState(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const seq = useRef(0)
  const request = useCallback(async body => {
    const n = ++seq.current
    setBusy(true)
    setPending(null)
    try {
      const result = practiceView(await ctx.rest('/practice', body ? { method: 'POST', body } : {}))
      if (n === seq.current) { setView(result); setFailed(!result) }
    } catch (err) {
      if (n === seq.current) { setView(null); setFailed(parseRestError(err).status !== 404) }
    } finally { if (n === seq.current) setBusy(false) }
  }, [ctx])
  useEffect(() => { request(); return () => { seq.current++ } }, [request])
  useEffect(() => { if (stale) setPending(null) }, [stale])
  if (!view && !failed) return null
  const locked = busy || !!stale
  const button = (label, op, explain, token) => e('button', { type: 'button', 'data-rc': `practice-${op}`,
    disabled: locked || !!pending, onClick: () => setPending({ label, explain,
      body: { op, target_profile: TARGET, grant: view.grant, ...(token ? { token } : {}) } }) }, label)
  const stamp = x => new Date(x * 1000).toISOString().replace('T', ' ').replace('.000Z', ' UTC')
  const state = view?.state
  return e('section', { className: 'rc-card rc-span', 'aria-label': 'Practice watches', 'data-rc': 'practice', 'data-state': state || 'unavailable' },
    e('h2', null, 'Practice watches'),
    e('p', null, 'Fictional personal bookings only. No accounts are read, no messages are sent and no bookings change.'),
    e('div', { className: 'rc-row' },
      e('span', { role: 'status' }, failed ? 'Unavailable or changed. Refresh in a strict synthetic shadow profile to check the current state.'
        : ({ on: 'On', paused: 'Paused', revoked: 'Revoked', off: 'Off' })[state]),
      e('button', { type: 'button', disabled: busy, onClick: () => request() }, 'Refresh watches'),
      view && (state === 'on' ? button('Pause', 'pause', 'Stop checks and keep the evidence for review.')
        : button(state === 'paused' ? 'Resume' : 'Opt in', 'opt-in', 'Allow local checks of fictional evidence in practice mode.')),
      ['on', 'paused'].includes(state) && button('Revoke', 'revoke', 'Stop checks and clear all active practice evidence.')),
    pending && e('div', { className: 'rc-review', role: 'group', 'aria-label': 'Review practice change' },
      e('p', null, pending.explain),
      e('button', { type: 'button', disabled: locked, 'data-rc': 'practice-confirm', onClick: () => request(pending.body) }, `Confirm: ${pending.label}`),
      e('button', { type: 'button', onClick: () => setPending(null) }, 'Cancel')),
    view && view.watches.length === 128 && e('p', null, 'Showing the first 128 watches by deadline. Pause and revoke apply to all watches.'),
    view && !view.watches.length && e('p', null, 'No active practice watches.'),
    ...(view?.watches || []).map(w => e('div', { key: w.token, className: 'rc-note' },
      e('details', null, e('summary', null, `Inspect evidence · ${w.evidence.slice(0, 12)}`),
        e('p', { style: { overflowWrap: 'anywhere' } }, `Evidence reference: ${w.evidence}`),
        e('p', null, `Verified: ${stamp(w.checked_at)} · Next check: ${stamp(w.next_check)} · Deadline: ${stamp(w.deadline)}`)),
      e('div', { className: 'rc-row' },
        button('Correct', 'correct', `Dismiss incorrect watch ${w.evidence.slice(0, 12)}. No replacement text is saved.`, w.token),
        button('Forget', 'forget', `Remove evidence for ${w.evidence.slice(0, 12)} and suppress its replay.`, w.token)))))
}

export function ProvidersPanel({ ctx, p, stale = null, reload }) {
  const [pick, setPick] = useState({})          // role -> option key being considered
  const [ack, setAck] = useState({})            // role -> confirm code of the disclosure the user ticked as read
  const [pending, setPending] = useState(null)  // { op, payload, pv, at, label, done }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [, setTick] = useState(0)
  const live = useRef(true)
  const used = useRef(new Set())
  const reviewRef = useRef(null)
  useEffect(() => () => { live.current = false }, [])
  useEffect(() => { if (pending && reviewRef.current && typeof reviewRef.current.focus === 'function') reviewRef.current.focus() }, [pending && pending.pv.intent])
  const fp = p && p.fingerprint
  // Ruby or Hermes changed what the review was made on: it is withdrawn (the backend refuses it anyway).
  useEffect(() => {
    if (pending && pending.fp !== fp) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'Provider choices changed in Ruby or Hermes since you reviewed this, so it can no longer be confirmed. Nothing was changed; review again.' })
    }
  }, [fp])
  useEffect(() => {
    if (stale && pending) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'The open review was withdrawn because Ruby could not be reached. Nothing was changed.' })
    }
  }, [stale])
  useEffect(() => {
    if (!pending || typeof ctx.setTimeout !== 'function') return undefined
    const left = pending.at + pending.pv.expires_in_s * 1000 - Date.now()
    const stop = ctx.setTimeout(() => { if (live.current) setTick((n) => n + 1) }, Math.max(0, left) + 50)
    return () => { if (typeof stop === 'function') stop() }
  }, [pending])

  const limits = e('section', { className: 'rc-card rc-span', 'aria-label': 'What provider choices do not do', 'data-rc': 'provider-limits' },
    e('h2', null, 'Good to know'),
    e('ul', { className: 'rc-list' }, ...PROVIDER_LIMITS.map((t, i) => e('li', { key: String(i) }, t))))
  const staleBox = stale ? e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', role: 'alert', 'data-rc': 'stale' },
    `Ruby Controls could not refresh provider choices (${stale}). What you see may be out of date; changes are paused until Ruby answers again.`) : null
  const wrap = (...kids) => e('div', { className: 'rc', role: 'region', 'aria-label': 'Ruby Choices' },
    e('div', { className: 'rc-head' }, e('h1', null, 'Choices'), e('span', { className: 'rc-chip' }, `Profile: ${TARGET}`)),
    e('p', { className: 'rc-muted' }, 'Choose which task manager, model and private messaging channel Ruby uses, from what this Hermes profile already has connected.'),
    e('div', { className: 'rc-grid' }, staleBox, ...kids, e(PracticePanel, { key: 'practice', ctx, stale }), limits))

  if (!p || p.ok !== true) {
    return wrap(e('section', { className: 'rc-card rc-span', 'aria-label': 'Provider choices unavailable', 'data-rc': 'providers-unavailable' },
      e('h2', null, 'Provider choices are not available'),
      e('p', null, providerErrText(p && p.code)),
      e('p', { className: 'rc-muted' }, 'Nothing on this page can choose or change a provider while this is shown.')))
  }
  if (!providersUsable(p)) {
    return wrap(e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', 'data-rc': 'providers-unreadable' },
      'Ruby reported provider choices in a form this page does not understand, so nothing can be changed here.'))
  }

  const expired = !!(pending && Date.now() >= pending.at + pending.pv.expires_in_s * 1000)
  const locked = busy || !!pending || !!stale
  const review = async (op, payload, label, done) => {
    if (busy || stale) return
    setBusy(true); setMsg(null)
    try {
      const pv = await ctx.rest('/providers/intent', { method: 'POST', body: { target_profile: TARGET, op, payload } })
      if (!live.current) return
      if (!pv || pv.ok !== true || !isStr(pv.intent) || !pv.intent || !Array.isArray(pv.effects) || !pv.effects.length ||
          !pv.effects.every(isStr) || typeof pv.expires_in_s !== 'number' || pv.expires_in_s <= 0) {
        setMsg({ tone: 'bad', text: 'Ruby Controls did not return a complete review, so this cannot be confirmed. Nothing was changed.' })
        return
      }
      setPending({ op, payload, pv, at: Date.now(), label, done, fp })
    } catch (err) {
      if (live.current) setMsg({ tone: 'bad', text: `Not reviewed: ${providerErrText(parseRestError(err).code)}` })
    } finally { if (live.current) setBusy(false) }
  }
  const confirm = async () => {
    const q = pending
    if (!q || busy || stale || Date.now() >= q.at + q.pv.expires_in_s * 1000 || q.fp !== fp) return
    if (used.current.has(q.pv.intent)) return
    used.current.add(q.pv.intent)   // one confirmation, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      const r = await ctx.rest('/providers/commit', { method: 'POST', body: { target_profile: TARGET, op: q.op, payload: q.payload, intent: q.pv.intent } })
      if (!live.current) return
      setPending(null)
      setPick({}); setAck({})
      setMsg(r && r.model_permission === 'unconfirmed'
        ? { tone: 'warn', text: `Done by Ruby \u2014 ${q.done} Ruby could not confirm that its model permission was withdrawn; it uses no model it cannot confirm.` }
        : { tone: 'ok', text: `Done by Ruby \u2014 ${q.done}` })
      await reload()
    } catch (err) {
      if (live.current) { setPending(null); setMsg({ tone: 'bad', text: `Not changed: ${providerErrText(parseRestError(err).code)}` }) }
    } finally { if (live.current) setBusy(false) }
  }
  const reviewBox = pending ? e('div', { className: 'rc-review rc-span', role: 'group', 'aria-label': 'Review before Ruby changes anything', 'data-review': pending.op, tabIndex: -1, ref: reviewRef },
    e('p', { className: 'rc-review-head' }, pending.label),
    e('p', { className: 'rc-muted' }, 'Ruby says this change will:'),
    e('ul', { className: 'rc-list', 'data-rc': 'effects' }, ...pending.pv.effects.map((t, i) => e('li', { key: String(i) }, t))),
    expired ? e('p', { className: 'rc-muted', role: 'alert', 'data-rc': 'expired' }, 'This review expired. Cancel and review again.')
      : e('p', { className: 'rc-muted' }, `Nothing changes unless you confirm. This review is valid for ${Math.max(1, Math.round(pending.pv.expires_in_s / 60))} min.`),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || !!stale || expired, onClick: confirm }, 'Confirm'),
      e('button', { type: 'button', disabled: busy, onClick: () => setPending(null) }, 'Cancel'))) : null

  const hostBox = p.host === 'supplied' ? null
    : e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', role: 'status', 'data-rc': 'providers-host' },
      p.host === 'error'
        ? 'Hermes could not supply this profile\u2019s connected tools, gateway platforms and model routes just now, so no Hermes connection can be chosen. Saved choices are not shown as in use. Disconnecting still works.'
        : 'Hermes has not supplied this profile\u2019s connected tools, gateway platforms and model routes to Ruby Controls, so no Hermes connection can be chosen here yet. Saved choices are shown but cannot be checked. Disconnecting still works; on the command line, \u201crubyctl.py providers status\u201d shows the same.')
  const cliBox = p.host === 'supplied' ? null : providerCliBox()

  const card = ([role, title]) => {
    const row = p.roles[role]
    const opts = row.options
    const want = pick[role] !== undefined && opts.some((o) => o.key === pick[role]) ? pick[role] : null
    const opt = want ? opts.find((o) => o.key === want) : null
    const cloud = !!(opt && opt.location === 'cloud')
    const acked = cloud && ack[role] === opt.confirm_code
    const same = want !== null && want === row.selected && row.state === 'selected'
    const legacy = providerLegacyText(role, p.legacy)
    const grant = role === 'model' && row.state === 'selected' ? (PROVIDER_GRANT_TEXT[p.model_permission || 'unverified'] || PROVIDER_GRANT_TEXT.unverified) : null
    // The option text names what the alias is bound to NOW; shown as the current choice only while it is that choice.
    const chosen = row.selected && row.state === 'selected' ? opts.find((o) => o.key === row.selected) : null
    const name = `rc-pv-${role}`
    return e('section', { key: role, className: 'rc-card', 'aria-label': title, 'data-rc': `provider-${role}`, 'data-state': row.state },
      e('h2', null, title),
      e('div', { className: 'rc-row' },
        e('span', { className: 'rc-state', 'data-tone': PROVIDER_STATE_TONE[row.state] || undefined, 'data-rc': 'provider-state' }, PROVIDER_STATE_LABEL[row.state] || unknown(row.state)),
        row.selected ? e('span', { 'data-rc': 'provider-current' }, chosen ? providerOptionText(role, chosen) : row.selected) : null),
      e('p', { 'data-rc': 'provider-explain' }, providerStateText(role, row, p.host, p.model_permission)),
      role === 'tasks' && row.state === 'off' && p.host === 'supplied' && !opts.length
        ? e('p', { className: 'rc-muted', 'data-rc': 'provider-example' }, PROVIDER_TASKS_EXAMPLE) : null,
      grant ? e('p', { className: 'rc-msg', 'data-tone': grant[0], 'data-rc': 'model-permission' }, grant[1]) : null,
      grant && providerGrantHow(row.selected, p.model_permission, !!(chosen && chosen.location === 'cloud')) ? e('p', { className: 'rc-muted', 'data-rc': 'model-permission-how' }, providerGrantHow(row.selected, p.model_permission, !!(chosen && chosen.location === 'cloud'))) : null,
      legacy ? e('p', { className: 'rc-muted', 'data-rc': `legacy-${role}` }, legacy) : null,
      role === 'tasks' && p.almanac ? e('p', { className: 'rc-muted' }, 'Disconnecting a Hermes task manager puts older task sources on hold until you explicitly re-enable them.') : null,
      opts.length ? e('fieldset', { className: 'rc-options', disabled: locked },
        e('legend', null, `Connected in Hermes (${opts.length})`),
        ...opts.map((o) => e('label', { key: o.key, className: 'rc-row' },
          e('input', { type: 'radio', name, value: o.key, checked: want === o.key, disabled: locked,
            onChange: () => setPick((x) => ({ ...x, [role]: o.key })) }),
          e('span', null, providerOptionText(role, o), o.key === row.selected ? ' (your choice)' : '')))) : null,
      cloud ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'group', 'aria-label': `Cloud disclosure for ${opt.key}`, 'data-rc': 'cloud-disclosure' },
        role === 'model' ? e('p', { 'data-rc': 'model-route' }, `Requests go to ${providerRouteText(opt) || 'a provider Ruby Controls was not told'}. Ruby treats this route as remote, even when the endpoint is on this computer, because it cannot verify where requests are processed. Work and local-only items are never sent to it.`) : null,
        e('p', null, opt.disclosure),
        e('label', { className: 'rc-row' },
          e('input', { type: 'checkbox', 'data-rc': 'cloud-ack', checked: acked, disabled: locked,
            onChange: (ev) => { const v = ev.target.checked; setAck((x) => ({ ...x, [role]: v ? opt.confirm_code : null })) } }),
          e('span', null, `I have read this. Confirmation code ${opt.confirm_code}.`))) : null,
      e('div', { className: 'rc-row' },
        e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'provider-review', disabled: locked || p.host !== 'supplied' || !want || same || (cloud && !acked),
          onClick: () => review('select', { role, key: want, ...(cloud ? { confirm_cloud: opt.confirm_code } : {}) },
            row.selected && row.selected !== want ? `Change ${PROVIDER_NOUN[role]} to ${want}` : `Choose ${want} as your ${PROVIDER_NOUN[role]}`,
            `${PROVIDER_NOUN[role]} set to ${want}.`) }, row.selected && row.selected !== want ? 'Review change' : 'Review choice'),
        e('button', { type: 'button', 'data-rc': 'provider-disconnect', disabled: locked || !row.selected,
          onClick: () => review('disconnect', { role }, `Disconnect ${PROVIDER_NOUN[role]} ${row.selected}`, `${PROVIDER_NOUN[role]} disconnected.`) }, 'Disconnect')))
  }
  return wrap(hostBox, cliBox,
    msg ? e('div', { className: 'rc-msg rc-span', 'data-tone': msg.tone, role: 'status' }, msg.text) : null,
    reviewBox, ...PROVIDER_ROLES.map(card), almanacCard(p.almanac, locked, review),
    e(NoticesSection, { key: 'notices', ctx, refresh: p, stale, messages: p.roles.messages }))
}

// native1215: inbox notifications. Instead of Ruby's usual messaging path, Hermes sends one fixed generic alert to
// the home channel of ONE platform the owner chose; the suggestion itself is read locally (rubyctl notices review).
// GET /notices -> exactly { state, selected, options: [{ platform, code }], revision }. POST /notices with
// { target_profile, op: 'select', platform, code } or { target_profile, op: 'disconnect', revision } (the Controls
// profile guard, as on every other write) -> the refreshed status dict; a refusal is the usual { ok: false, code }.
// The page sends only the code or revision from the GET a review was made on: never a default, never a retry, never
// another platform. Codes and revisions are opaque and never drawn; no chat id, target or token ever reaches here.
export const NOTICE_TEXT = 'Ruby has a suggestion. Open Ruby to review it.'
const NOTICE_STATES = ['off', 'active', 'changed', 'unavailable', 'invalid', 'held']
const NOTICE_OPAQUE = /^[A-Za-z0-9_-]{16,128}$/     // the backend's own bound for Ruby's opaque code / revision
const NOTICE_PLATFORM = /^[a-z][a-z0-9_]{0,31}$/
const NOTICE_SAFE_CODE = /^[a-z][a-z0-9_]{0,63}(:[a-z][a-z0-9_]{0,63})?$/
const NOTICE_STATE_LABEL = { off: 'Not chosen', active: 'On', changed: 'Changed in Hermes', unavailable: 'Unavailable', invalid: 'Damaged', held: 'Off and held' }
const NOTICE_STATE_TONE = { active: 'ok', changed: 'warn', unavailable: 'bad', invalid: 'bad', held: 'warn' }
const NOTICE_PLATFORM_LABEL = { telegram: 'Telegram', discord: 'Discord', slack: 'Slack', whatsapp: 'WhatsApp', signal: 'Signal',
  matrix: 'Matrix', mattermost: 'Mattermost', email: 'Email', sms: 'SMS', imessage: 'iMessage' }
const noticePlatformText = (k) => NOTICE_PLATFORM_LABEL[k] || k
const NOTICE_ABOUT = [
  'Optional, and separate from a private messaging channel. Ruby changes nothing until you choose a platform here.',
  `Instead of Ruby\u2019s usual messages, Hermes sends one fixed, generic alert to the home channel this profile has set for the platform you choose: \u201c${NOTICE_TEXT}\u201d Nothing else is ever in it.`,
  'Only for personal, non-work suggestions. You read the suggestion itself on this computer with \u201crubyctl.py notices review\u201d; it is never sent.',
  'The alert is one-way: Ruby reads no replies, and nothing there approves, answers or does anything.',
  'It goes to the platform\u2019s Hermes home channel, which may be a group: anyone who can see that channel sees the alert.',
  'Earlier delivery settings (from before this screen) stay where they are; this page does not read or change them. While notices are chosen, Ruby uses neither them nor any other messaging path.',
  'Ruby never picks a platform for you and never switches to another one. If your choice stops being available, Ruby sends nothing.',
  'Turning notices off holds Ruby\u2019s messages: nothing is sent anywhere until you explicitly choose a channel again.'
]
const NOTICE_ERR_TEXT = {
  stale_choice: 'Ruby\u2019s notification settings changed since you reviewed this. Review again.',
  stale_revision: 'Ruby\u2019s notification settings changed since you reviewed this. Review again.',
  notices_unpinned: 'Ruby Controls does not trust this Ruby\u2019s notification files yet. Update Ruby or Ruby Controls so they match.',
  unsafe_path: 'A Ruby notification file is a link or is not private, so Ruby Controls does not use it.',
  not_eligible: 'That platform cannot receive notices in this Hermes profile right now.',
  unavailable: 'Notifications are not available in this Hermes profile right now.',
  private_channel_selected: 'A private messaging channel is chosen; disconnect it first.',
  unsupported_topology: TOPOLOGY_TEXT,
  intent_invalid: 'Something changed in Ruby or Hermes since you reviewed this. Review again.',
  intent_expired: 'This review expired. Review again.'
}
// A write whose outcome is unknown (no answer, a server error, or a change Ruby made but could not re-read) is never
// reported as "not changed": the page re-reads and shows what Ruby reports.
const NOTICE_UNSURE = ['unreachable', 'error', 'refresh_failed']
const safeNoticeCode = (code) => (isStr(code) && NOTICE_SAFE_CODE.test(code) ? code : 'error')
const noticeErrText = (code) => {
  const c = safeNoticeCode(code)
  if (NOTICE_UNSURE.includes(c)) return `Ruby Controls could not confirm what happened (${c}). What Ruby reports now is shown below.`
  return `Not changed: ${NOTICE_ERR_TEXT[c] || 'Ruby refused it.'} Nothing was changed. (${c})`
}
// Shown for the default ~/.hermes install, the same form as PROVIDER_CLI.
const NOTICE_CLI_BASE = 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py notices'
export const NOTICE_CLI = { status: `${NOTICE_CLI_BASE} status`, select: `${NOTICE_CLI_BASE} select <platform> --confirm <code>`,
  disconnect: `${NOTICE_CLI_BASE} disconnect --revision <revision>`, review: `${NOTICE_CLI_BASE} review` }

const exactKeys = (o, keys) => !!o && typeof o === 'object' && !Array.isArray(o) && Object.keys(o).length === keys.length && keys.every((k) => Object.hasOwn(o, k))
// The exact native status dict, or null: an extra key, a duplicate platform or an unknown state is not guessed at.
export function noticesStatus(s) {
  if (!exactKeys(s, ['state', 'selected', 'options', 'revision']) || !NOTICE_STATES.includes(s.state) || !isStr(s.selected) ||
      !isStr(s.revision) || !NOTICE_OPAQUE.test(s.revision) || !Array.isArray(s.options) || s.options.length > 32) return null
  if ((s.selected && !NOTICE_PLATFORM.test(s.selected)) || (s.state === 'active' && !s.selected) || (s.state === 'off' && s.selected)) return null
  const seen = new Set()
  for (const o of s.options) {
    if (!exactKeys(o, ['platform', 'code']) || !isStr(o.platform) || !NOTICE_PLATFORM.test(o.platform) || !isStr(o.code) ||
        !NOTICE_OPAQUE.test(o.code) || seen.has(o.platform)) return null
    seen.add(o.platform)
  }
  return { state: s.state, selected: s.selected, options: s.options.map((o) => ({ platform: o.platform, code: o.code })), revision: s.revision }
}

export function noticesStateText(s) {
  const name = noticePlatformText(s.selected)
  if (s.state === 'off') return s.options.length ? 'Not chosen. Nothing changes until you choose a platform below.'
    : 'No platform with a Hermes home channel Ruby can use is set up in this profile. Set a home channel in Hermes and it appears here. Ruby works without notices.'
  if (s.state === 'active') return `On: Ruby sends the fixed alert to your ${name} home channel, and no other messages.`
  if (s.state === 'changed') return `Your ${name} home channel changed in Hermes since you chose it, so Ruby sends nothing. Choose again to keep notices on, or turn them off.`
  if (s.state === 'unavailable') return s.selected
    ? `${name} is no longer available in this Hermes profile, so Ruby sends nothing and does not switch to another platform. Reconnect it in Hermes, choose again, or turn notices off.`
    : 'Notifications are not available in this Hermes profile right now, so nothing can be chosen. Nothing is sent.'
  if (s.state === 'invalid') return 'Ruby\u2019s notification settings (native-notices.json) are damaged or not private, so Ruby sends no notices and no other messages. Turn notices off to reset them, or check with \u201crubyctl.py notices status\u201d.'
  return 'Off and held: notices were turned off, so Ruby sends nothing on any channel until you explicitly choose one again.'
}

function noticesCliBox() {
  return e('div', { className: 'rc-note', 'data-rc': 'notices-cli' },
    e('p', null, 'You can do the same from a terminal, in the folder of Ruby\u2019s checkout:'),
    e('p', null, e('code', { 'data-rc': 'notices-cli-status' }, NOTICE_CLI.status)),
    e('p', null, e('code', { 'data-rc': 'notices-cli-select' }, NOTICE_CLI.select)),
    e('p', null, e('code', { 'data-rc': 'notices-cli-disconnect' }, NOTICE_CLI.disconnect)),
    e('p', null, e('code', { 'data-rc': 'notices-cli-review' }, NOTICE_CLI.review)),
    e('p', { className: 'rc-muted' }, 'status lists each platform with its confirmation code and the current revision; select or turn off only with the values it shows. review shows waiting suggestions on this computer only. Reload this page afterwards.'))
}

export function NoticesSection({ ctx, refresh = null, stale = null, messages = null }) {
  const [st, setSt] = useState(null)              // null = reading | { s } | { err }
  const [pick, setPick] = useState(null)          // platform being considered; never preset
  const [pending, setPending] = useState(null)    // { id, op, body, revision, label, effects }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)            // { tone, text, cli }
  const live = useRef(true)
  const seq = useRef(0)
  const rid = useRef(0)
  const used = useRef(new Set())
  const reviewRef = useRef(null)
  useEffect(() => () => { live.current = false }, [])
  const load = useCallback(async () => {
    const n = ++seq.current
    try {
      const r = await ctx.rest('/notices')
      if (!live.current || n !== seq.current) return
      const s = noticesStatus(r)
      setSt(s ? { s } : { err: r && isStr(r.error) ? r.error : 'notices_bad_reply' })
    } catch (err) {
      if (!live.current || n !== seq.current) return
      const x = parseRestError(err)
      setSt({ err: x.status === 404 || x.code === 'needs_notices' ? 'notices_unsupported' : x.code })
    }
  }, [ctx])
  // Re-read whenever Choices re-reads (each successful poll hands down a new providers view).
  useEffect(() => { load() }, [load, refresh])
  const s = st && st.s ? st.s : null
  const rev = s ? s.revision : null
  useEffect(() => {
    if (pending && pending.revision !== rev) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'Ruby\u2019s notification settings changed since you reviewed this, so it can no longer be confirmed. Nothing was changed; review again.' })
    }
  }, [rev])
  useEffect(() => {
    if (stale && pending) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'The open review was withdrawn because Ruby could not be reached. Nothing was changed.' })
    }
  }, [stale])
  useEffect(() => { if (pending && reviewRef.current && typeof reviewRef.current.focus === 'function') reviewRef.current.focus() }, [pending && pending.id])

  const head = e('h2', null, 'Inbox notifications')
  const about = e('ul', { className: 'rc-list', 'data-rc': 'notices-about' }, ...NOTICE_ABOUT.map((t, i) => e('li', { key: String(i) }, t)))
  const box = (state, ...kids) => e('section', { className: 'rc-card rc-span', 'aria-label': 'Inbox notifications', 'data-rc': 'notices', 'data-state': state }, head, ...kids, about)
  if (st === null) return box('reading', e('p', { className: 'rc-muted' }, 'Reading notification choices\u2026'))
  if (!s) {
    const code = isStr(st.err) && NOTICE_SAFE_CODE.test(st.err) ? st.err : 'error'
    const text = code === 'notices_unsupported' ? 'This Ruby Controls does not offer notification choices yet, so nothing here can turn them on.'
      : code === 'notices_bad_reply' ? 'Ruby reported notification choices in a form this page does not understand, so nothing can be chosen here.'
        : `Ruby Controls could not read notification choices (${code}), so nothing can be chosen here right now.`
    return box('unknown', e('p', { className: 'rc-msg', 'data-tone': 'warn', role: 'status', 'data-rc': 'notices-unavailable' }, text), noticesCliBox())
  }

  const privateChosen = !!(messages && isStr(messages.selected) && messages.selected)
  const locked = busy || !!pending || !!stale
  const want = pick && s.options.some((o) => o.platform === pick) ? pick : null
  const same = want !== null && s.state === 'active' && want === s.selected
  const canSelect = !locked && !!want && !same && !privateChosen && s.state !== 'invalid'
  const canOff = !locked && (!!s.selected || s.state === 'invalid')

  const reviewSelect = () => {
    const o = s.options.find((x) => x.platform === want)
    if (!o || !canSelect) return
    const name = noticePlatformText(o.platform)
    setMsg(null)
    setPending({ id: ++rid.current, op: 'select', revision: s.revision, body: { target_profile: TARGET, op: 'select', platform: o.platform, code: o.code },
      label: `Send Ruby notices to your ${name} home channel`,
      effects: [
        `Hermes sends only this fixed alert to the home channel this profile has set for ${name}: \u201c${NOTICE_TEXT}\u201d`,
        'Only for personal, non-work suggestions. The suggestion stays on this computer; read it with \u201crubyctl.py notices review\u201d.',
        'This replaces Ruby\u2019s usual messaging path: while notices are on, Ruby sends no other messages anywhere.',
        'Ruby reads no replies there, and nothing there approves, answers or does anything.',
        `If that home channel changes in Hermes or ${name} stops being available, Ruby sends nothing and does not switch to another platform. Anyone who can see that channel can see the alert.`,
        ...(s.selected && s.selected !== o.platform ? [`Your current choice, ${noticePlatformText(s.selected)}, is replaced.`] : [])
      ] })
  }
  const reviewOff = () => {
    if (!canOff) return
    setMsg(null)
    setPending({ id: ++rid.current, op: 'disconnect', revision: s.revision, body: { target_profile: TARGET, op: 'disconnect', revision: s.revision },
      label: s.selected ? `Turn off notices to ${noticePlatformText(s.selected)}` : 'Turn off notices',
      effects: [
        'Ruby stops sending notices.',
        'Ruby\u2019s messages stay held: Ruby sends nothing on any channel, including earlier delivery settings, until you explicitly choose a channel again.',
        'Earlier delivery settings are not changed or removed.'
      ] })
  }
  const confirm = async () => {
    const q = pending
    if (!q || busy || stale || q.revision !== rev || used.current.has(q.id)) return
    used.current.add(q.id)   // one confirmation, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      const r = await ctx.rest('/notices', { method: 'POST', body: q.body })
      if (!live.current) return
      setPending(null); setPick(null)
      const s2 = noticesStatus(r)
      if (!s2) {
        setMsg({ tone: 'bad', cli: true, text: noticeErrText(r && isStr(r.error) ? r.error : 'error') })
        await load()
        return
      }
      seq.current += 1   // a read still in flight answers an older state
      setSt({ s: s2 })
      const name = noticePlatformText(s2.selected)
      if (q.op === 'select') {
        setMsg(s2.state === 'active' && s2.selected === q.body.platform
          ? { tone: 'ok', text: `Done by Ruby \u2014 notices go to your ${name} home channel. Ruby sends only the fixed alert there.` }
          : { tone: 'warn', text: `Ruby answered, but notices are not on (${NOTICE_STATE_LABEL[s2.state]}). See below.` })
      } else {
        setMsg(s2.state === 'held' || s2.state === 'off'
          ? { tone: 'ok', text: `Done by Ruby \u2014 notices are off.${s2.state === 'held' ? ' Ruby\u2019s messages are held until you explicitly choose a channel again.' : ''}` }
          : { tone: 'warn', text: `Ruby answered, but notices are not off (${NOTICE_STATE_LABEL[s2.state]}). See below.` })
      }
    } catch (err) {
      if (!live.current) return
      setPending(null)
      setMsg({ tone: 'bad', cli: true, text: noticeErrText(parseRestError(err).code) })
      await load()
    } finally { if (live.current) setBusy(false) }
  }

  const reviewBox = pending ? e('div', { className: 'rc-review', role: 'group', 'aria-label': 'Review before Ruby changes notifications', 'data-rc': 'notices-pending', 'data-review': pending.op, tabIndex: -1, ref: reviewRef },
    e('p', { className: 'rc-review-head' }, pending.label),
    e('p', { className: 'rc-muted' }, 'If you confirm:'),
    e('ul', { className: 'rc-list' }, ...pending.effects.map((t, i) => e('li', { key: String(i) }, t))),
    e('p', { className: 'rc-muted' }, 'Nothing changes unless you confirm.'),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || !!stale, onClick: confirm }, 'Confirm'),
      e('button', { type: 'button', disabled: busy, onClick: () => setPending(null) }, 'Cancel'))) : null
  return box(s.state,
    e('div', { className: 'rc-row' },
      e('span', { className: 'rc-state', 'data-tone': NOTICE_STATE_TONE[s.state] || undefined, 'data-rc': 'notices-state' }, NOTICE_STATE_LABEL[s.state]),
      s.selected ? e('span', { 'data-rc': 'notices-current' }, `${noticePlatformText(s.selected)} home channel`) : null),
    e('p', { 'data-rc': 'notices-explain' }, noticesStateText(s)),
    privateChosen ? e('p', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'notices-conflict' },
      `You have a private messaging channel chosen (\u2018${messages.selected}\u2019). Notifications replace it and cannot be chosen alongside it: disconnect it above first.`) : null,
    msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: msg.tone === 'bad' ? 'alert' : 'status' }, msg.text) : null,
    msg && msg.cli ? noticesCliBox() : null,
    reviewBox,
    s.options.length ? e('fieldset', { className: 'rc-options', disabled: locked },
      e('legend', null, `Platforms with a Hermes home channel (${s.options.length})`),
      ...s.options.map((o) => e('label', { key: o.platform, className: 'rc-row' },
        e('input', { type: 'radio', name: 'rc-notices', value: o.platform, checked: want === o.platform, disabled: locked,
          onChange: () => setPick(o.platform) }),
        e('span', null, `${noticePlatformText(o.platform)} \u00b7 its home channel in this Hermes profile`, o.platform === s.selected ? ' (your choice)' : '')))) : null,
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'notices-review', disabled: !canSelect, onClick: reviewSelect },
        s.selected && want && want !== s.selected ? 'Review change' : 'Review choice'),
      e('button', { type: 'button', 'data-rc': 'notices-disconnect', disabled: !canOff, onClick: reviewOff }, 'Turn off')))
}

export default {
  id: ID,
  name: 'Ruby Controls',
  register(ctx) {
    if (typeof document !== 'undefined' && !document.getElementById(STYLE_ID)) {
      const style = document.createElement('style')
      style.id = STYLE_ID
      style.textContent = CSS
      document.head.appendChild(style)
      ctx.onDispose(() => style.remove())
    }
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => J.jsx(ControlsRoot, { ctx }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'Ruby Controls', codicon: 'settings' } },
      { id: 'open', area: PALETTE_AREA, data: { id: 'ruby-controls.open', label: 'Open Ruby Controls', keywords: ['ruby', 'controls', 'pause', 'quiet'], run: () => host.navigate(PATH) } }
    ])
  }
}