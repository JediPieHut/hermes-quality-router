// Quality router: per-chat routing chip for the Hermes Desktop composer.
// Plain ESM for $HERMES_HOME/desktop-plugins/quality-router/plugin.js (no JSX build, no dependencies).
// Talks only to this plugin's own backend through ctx.rest (GET /status, POST /mode).
// Scoped to the default profile and the focused stored chat; it never edits messages.

import { COMPOSER_AREAS, host, useValue } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'quality-router'
const PROFILE = 'default'
const POPOVER_W = 352
const STALE_S = 600

// ---- Aurora palette: the only source of colour ------------------------------

export const AURORA = {
  panel: '#10152f',
  panel2: '#1a2046',
  glass: 'rgba(255,255,255,0.055)',
  glassFloor: 'rgba(255,255,255,0.025)',
  glassEdge: 'rgba(255,255,255,0.06)',
  line: 'rgba(170,185,255,0.14)',
  line2: 'rgba(180,195,255,0.26)',
  shadow: 'rgba(0,0,0,0.5)',
  text: '#eef1ff',
  muted: '#aab4de',
  dim: '#8490bd',
  accent: '#6ff7e0',
  accent2: '#a78bfa',
  accent3: '#f0abfc',
  sky: '#8fd3ff',
  ok: '#7df0a6',
  warn: '#ffd27a',
  crit: '#ff7d9d',
  info: '#8fb8ff',
  onAccent: '#04121a',
  display: '"Space Grotesk", "Inter", ui-sans-serif, system-ui, sans-serif',
  body: 'Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif',
  mono: 'ui-monospace, "SF Mono", "JetBrains Mono", Menlo, monospace'
}
const A = AURORA
const tint = (hex, pct) => `color-mix(in srgb, ${hex} ${pct}%, transparent)`

// ---- model ------------------------------------------------------------------

const MODES = [
  { key: 'auto', label: 'Auto', hint: 'Choose per message' },
  { key: 'everyday', label: 'Everyday', hint: 'Quick tasks' },
  { key: 'professional', label: 'Professional', hint: 'Build, test and review' },
  { key: 'exceptional', label: 'Exceptional', hint: 'Fable if available' }
]
const MODE_KEYS = MODES.map(m => m.key)
const TIERS = MODE_KEYS.slice(1)
const TIER_COLOUR = { everyday: A.sky, professional: A.accent, exceptional: A.accent2 }
const METERS = [['gpt', 'GPT week'], ['claude', 'Claude week'], ['session', 'Claude session'], ['fable', 'Fable week']]
const names = { 'gpt-6.2-sol': 'Sol 6.2', 'gpt-6.1-terra': 'Terra 6.1', 'gpt-6.3-astra': 'Astra 6.3', 'claude-opus-5-5': 'Opus 5.5', 'claude-sonnet-5-5': 'Sonnet 5.5', 'claude-haiku-5-5': 'Haiku 5.5', 'claude-fable-5-2': 'Fable 5.2', 'deepseek/deepseek-v4.1-flash-1017': 'DeepSeek Flash', 'google/gemini-4-neon': 'Gemini Neon' }
const cap = s => (s ? s[0].toUpperCase() + s.slice(1) : '')
const num = v => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const LOCAL_COPY = 'Subscription and local routes can still run.'

export function chipLabel(d) {
  if (!d) return 'Auto'
  return cap(d.selected)
}

export const chipColour = d => d?.selected === 'auto' ? A.accent3 : TIER_COLOUR[d?.selected] || A.dim

/** Accept only a well-formed status for this chat; anything else is null. */
export function validateStatus(d, sid) {
  if (!d || typeof d !== 'object' || d.sid !== sid || !MODE_KEYS.includes(d.selected)) return null
  const custom = Object.hasOwn(d, 'roles')
  if (custom && (!d.roles || typeof d.roles !== 'object' || Array.isArray(d.roles) ||
    Object.values(d.roles).some(model => typeof model !== 'string' || !model.trim()) ||
    typeof d.metered_enabled !== 'boolean' || typeof d.subscriptions_only !== 'boolean')) return null
  const u = d.usage && typeof d.usage === 'object' ? d.usage : {}
  const m = k => ({ used: num(u[k]?.used), reset: num(u[k]?.reset) })
  return {
    sid, selected: d.selected, effective: TIERS.includes(d.effective) ? d.effective : null,
    subscriptions_only: (!custom && d.metered_enabled !== true) || Boolean(d.subscriptions_only),
    metered_enabled: d.metered_enabled === true,
    reason: typeof d.reason === 'string' ? d.reason : '',
    ...(custom ? { roles: d.roles } : {}),
    usage: custom ? null : { claude: m('claude'), fable: m('fable'), gpt: m('gpt'), session: m('session'),
      openrouter: { used: num(u.openrouter?.used), limit: num(u.openrouter?.limit) ?? 25 } },
    events: Array.isArray(d.events) ? d.events.filter(e => e && typeof e === 'object').slice(0, 12) : [],
    updated: custom ? null : num(d.updated)
  }
}

export const fmtPct = v => (num(v) === null ? '—' : `${Math.round(v)}%`)
export const fmtCost = v => (num(v) === null ? '' : `$${v < 0.1 ? v.toFixed(3) : v.toFixed(2)}`)

export function fmtReset(reset, now) {
  if (num(reset) === null) return ''
  const s = reset - now
  if (s <= 0) return 'resetting'
  const m = Math.max(1, Math.floor(s / 60)), h = Math.floor(m / 60)
  if (h >= 24) return `resets in ${Math.floor(h / 24)}d ${h % 24}h`
  return h ? `resets in ${h}h ${m % 60}m` : `resets in ${m}m`
}

export function fmtAgo(at, now) {
  if (num(at) === null) return ''
  const s = now - at
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

export const meterColour = v => (num(v) === null ? A.dim : v < 70 ? A.ok : v < 90 ? A.warn : A.crit)
const RUN_STATES = new Map([
  ['ran', 'Finished'], ['running', 'Running'], ['unavailable', 'No model calls'],
  ['verified', 'Finished'], ['ok', 'Finished'], ['success', 'Finished'], ['completed', 'Finished'],
  ['failed', 'Failed'], ['error', 'Failed']
])
export const eventKind = e => RUN_STATES.get(e?.status) ?? 'Picked'

export function splitActivity(events) {
  const runs = [], choices = []
  for (const event of events) {
    if (RUN_STATES.has(event.status)) runs.push(event)
    else {
      // Choices and actual runs have no shared ID. Never infer a run from a choice.
      const last = choices.at(-1), at = num(event.at)
      const elapsed = last && num(last.event.at) !== null && at !== null ? last.event.at - at : Infinity
      if (elapsed >= 0 && elapsed <= 300 &&
          ['status', 'model', 'requested', 'chosen', 'reason', 'cost'].every(k => last.event[k] === event[k])) last.count++
      else choices.push({ event, count: 1 })
    }
  }
  return { runs, choices }
}

/** Fixed-position placement that stays inside the viewport and flips above when short of room below. */
export function popoverPosition(rect, vp) {
  const margin = 8, gap = 6
  const width = Math.max(120, Math.min(POPOVER_W, vp.width - margin * 2))
  const left = Math.min(Math.max(rect.right - width, margin), Math.max(margin, vp.width - width - margin))
  const below = vp.height - rect.bottom - margin - gap
  const above = rect.top - margin - gap
  if (below >= 380 || below >= above) return { left, width, placement: 'below', top: rect.bottom + gap, maxHeight: Math.max(160, below) }
  return { left, width, placement: 'above', bottom: vp.height - rect.top + gap, maxHeight: Math.max(160, above) }
}

// ---- controller: one per focused chat; every response is checked against the live scope ----

export function createController({ rest, getSid, getOwner }) {
  let s = { data: null, error: null, saving: false, loading: false, disabled: null }
  let dataKey = null
  let revision = 0
  const subs = new Set()
  const set = p => { s = { ...s, ...p }; subs.forEach(f => f(s)) }

  const scope = () => {
    const sid = getSid(), o = getOwner()
    if (!sid) return { off: 'no-chat' }
    if (!o || o.profile !== PROFILE) return { off: 'profile' }
    return { sid, key: JSON.stringify([sid, o.connectionId ?? null, o.profile]) }
  }

  return {
    get: () => s,
    subscribe(f) { subs.add(f); return () => subs.delete(f) },
    reset() { revision++; dataKey = null; set({ data: null, error: null, saving: false, loading: false }) },

    async load() {
      const sc = scope()
      if (sc.off) return set({ disabled: sc.off, loading: false })
      if (s.saving) return
      const startedAt = ++revision
      set({ disabled: null, loading: true })
      let data = null, failed = false
      try { data = validateStatus(await rest(`/status?sid=${encodeURIComponent(sc.sid)}`), sc.sid); failed = !data } catch { failed = true }
      const now = scope()
      if (revision !== startedAt) return
      if (now.key !== sc.key) return set({ loading: false })
      if (failed) return set({ loading: false, error: s.data && dataKey === sc.key ? "Couldn't refresh routing status. Showing the last update." : "Couldn't load routing status. Select Refresh to try again." })
      dataKey = sc.key
      set({ data, error: null, loading: false })
    },

    async setMode(patch) {
      const sc = scope()
      if (sc.off) return set({ disabled: sc.off })
      if (!s.data || dataKey !== sc.key || s.saving) return
      const body = { sid: sc.sid }
      if (MODE_KEYS.includes(patch.selected) && patch.selected !== s.data.selected) body.selected = patch.selected
      if (s.data.metered_enabled && typeof patch.subscriptions_only === 'boolean' && patch.subscriptions_only !== s.data.subscriptions_only) {
        body.subscriptions_only = patch.subscriptions_only
      }
      if (Object.keys(body).length === 1) return
      const mine = ++revision
      set({ saving: true, loading: false, error: null })
      if (revision !== mine) return
      if (scope().key !== sc.key) return set({ saving: false })
      let data = null
      try { data = validateStatus(await rest('/mode', { method: 'POST', body }), sc.sid) } catch { data = null }
      if (revision !== mine) return
      if (scope().key !== sc.key) return set({ saving: false })
      if (!data) return set({ saving: false, error: 'Mode not changed. Try again.' })
      set({ data, saving: false, error: null })
    }
  }
}

// ---- styles -----------------------------------------------------------------

const glassPanel = {
  background: `linear-gradient(180deg, ${A.glass}, ${A.glassFloor}), ${A.panel}`,
  border: `1px solid ${A.line}`,
  borderRadius: '16px',
  backdropFilter: 'blur(18px) saturate(140%)',
  WebkitBackdropFilter: 'blur(18px) saturate(140%)'
}
const reset = { font: 'inherit', color: 'inherit', cursor: 'pointer', textAlign: 'left' }

const S = {
  chip: (colour, open) => ({
    ...reset, display: 'inline-flex', alignItems: 'center', gap: '0.4rem', minHeight: '1.75rem', maxWidth: '100%',
    padding: '0.15rem 0.6rem', borderRadius: '999px', fontFamily: A.body, fontSize: '0.76rem', fontWeight: 600,
    color: A.text, whiteSpace: 'nowrap', border: `1px solid ${open ? tint(colour, 55) : A.line2}`,
    background: open ? tint(colour, 14) : A.glass
  }),
  dot: colour => ({ width: '0.5rem', height: '0.5rem', borderRadius: '999px', background: colour, boxShadow: `0 0 8px ${tint(colour, 70)}`, flex: 'none' }),
  pop: {
    ...glassPanel, margin: 0, inset: 'auto', position: 'fixed', zIndex: 60, overflowY: 'auto', overflowX: 'hidden', boxSizing: 'border-box',
    padding: '0.85rem', color: A.text, fontFamily: A.body, fontSize: '0.82rem', textAlign: 'left', overflowWrap: 'anywhere',
    boxShadow: `inset 0 1px 0 ${A.glassEdge}, 0 24px 60px -20px ${A.shadow}, 0 0 40px -22px ${tint(A.accent, 60)}`
  },
  edge: { position: 'absolute', inset: '0 0 auto 0', height: '3px', background: `linear-gradient(90deg, ${A.accent}, ${A.sky} 45%, ${A.accent2})` },
  head: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.5rem', margin: '0.2rem 0 0.5rem' },
  now: { fontFamily: A.display, fontSize: '1.05rem', fontWeight: 600, margin: 0, color: A.text },
  reason: { color: A.muted, margin: '0.15rem 0 0.7rem', lineHeight: 1.45 },
  group: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 7.5rem), 1fr))', gap: '0.4rem' },
  choice: (on, colour) => ({
    ...reset, margin: 0, minHeight: '2.75rem', padding: '0.45rem 0.6rem', borderRadius: '12px', display: 'grid', gap: '0.1rem',
    border: `1px solid ${on ? tint(colour, 60) : A.line}`, background: on ? tint(colour, 14) : A.glass
  }),
  choiceName: { display: 'flex', alignItems: 'center', gap: '0.4rem', fontWeight: 600, fontSize: '0.84rem' },
  choiceHint: { color: A.dim, fontSize: '0.72rem' },
  switchRow: { ...reset, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.6rem', width: '100%', minHeight: '2.75rem', margin: '0.5rem 0 0', padding: '0.3rem 0.1rem', background: 'transparent', border: 0 },
  track: on => ({ position: 'relative', flex: 'none', width: '2.2rem', height: '1.2rem', borderRadius: '999px', background: on ? A.accent : A.panel2, border: `1px solid ${on ? 'transparent' : A.line2}` }),
  knob: on => ({ position: 'absolute', top: '0.1rem', left: on ? '1.1rem' : '0.12rem', width: '0.9rem', height: '0.9rem', borderRadius: '999px', background: on ? A.onAccent : A.muted }),
  details: { borderTop: `1px solid ${A.line}`, marginTop: '0.35rem' },
  summary: { ...reset, fontWeight: 600, lineHeight: 1.4, padding: '0.55rem 0.1rem' },
  meters: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(7.5rem, 1fr))', gap: '0.5rem 0.8rem', margin: 0, padding: 0, listStyle: 'none' },
  meterTop: { display: 'flex', justifyContent: 'space-between', gap: '0.4rem', color: A.muted },
  bar: { height: '0.3rem', borderRadius: '999px', background: A.panel2, overflow: 'hidden', marginTop: '0.2rem' },
  fill: (pct, colour) => ({ width: `${Math.max(0, Math.min(100, pct ?? 0))}%`, height: '100%', background: colour }),
  small: { color: A.dim, fontSize: '0.7rem', fontFamily: A.mono },
  events: { margin: 0, padding: 0, listStyle: 'none' },
  event: { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', gap: '0.15rem 0.5rem', alignItems: 'baseline', padding: '0.3rem 0', borderTop: `1px solid ${A.line}` },
  note: { color: A.muted, fontSize: '0.72rem', margin: '0.35rem 0 0.55rem' },
  btn: { ...reset, margin: 0, minHeight: '2rem', minWidth: '2rem', padding: '0.15rem 0.6rem', borderRadius: '999px', fontSize: '0.74rem', fontWeight: 600, background: A.glass, border: `1px solid ${A.line2}` },
  alert: { ...{ color: A.text }, margin: '0.6rem 0 0', padding: '0.5rem 0.65rem', borderRadius: '12px', border: `1px solid ${tint(A.crit, 45)}`, background: tint(A.crit, 10) },
}

// ---- rendering --------------------------------------------------------------

const DISABLED_COPY = {
  'no-chat': 'Routing controls are available after your first message.',
  profile: 'Model routing is only available in the default profile.'
}

function Meter({ label, used, resetAt, now, text }, key) {
  return jsxs('li', { style: key === 'openrouter' ? {gridColumn: '1 / -1'} : undefined, children: [
    jsxs('div', { style: S.meterTop, children: [jsx('span', { children: label }), jsx('span', { style: { fontFamily: A.mono, color: A.text }, children: text ?? fmtPct(used) })] }),
    jsx('div', { style: S.bar, 'aria-hidden': true, children: jsx('div', { style: S.fill(used, meterColour(used)) }) }),
    resetAt === undefined ? null : jsx('span', { style: S.small, children: fmtReset(resetAt, now) || ' ' })
  ] }, key)
}

function stockUsage(u, now) {
  const orPct = u.openrouter.used === null ? null : (u.openrouter.used / (u.openrouter.limit || 25)) * 100
  return [
    jsxs('ul', { style: S.meters, 'aria-label': 'Current usage', children: [
      ...METERS.map(([k, label]) => Meter({ label, used: u[k].used, resetAt: u[k].reset, now }, k)),
      Meter({ label: 'OpenRouter this month', used: orPct, now, text: u.openrouter.used === null ? '—' : `$${u.openrouter.used.toFixed(2)} of $${u.openrouter.limit}` }, 'openrouter')
    ] }, 'usage')
  ]
}

function configuredRoles(roles, meteredEnabled) {
  const entries = Object.entries(roles)
  return [
    entries.length ? jsx('dl', { style: S.meters, children: entries.map(([option, model]) => jsxs('div', { children: [
      jsx('dt', { style: S.small, children: option }),
      jsx('dd', { style: { margin: 0 }, children: model })
    ] }, option)) }, 'roles') : jsx('p', { style: S.choiceHint, children: 'No roles configured.' }, 'roles'),
    jsx('p', { style: S.note, children: meteredEnabled
      ? 'This panel doesn’t show custom usage. The router doesn’t cap spending on custom metered routes.'
      : 'This panel doesn’t show custom usage.' }, 'custom-usage')
  ]
}

function ActivityRow(e, now, i, count = 1, custom = false) {
  const kind = eventKind(e), colour = kind === 'Failed' ? A.crit : kind === 'Running' ? A.sky : A.muted
  const model = !custom && Object.hasOwn(names, e.model) ? names[e.model] : String(e.model || 'Unknown model')
  const roleChange = e.requested && e.chosen && e.requested !== e.chosen ? `${cap(e.requested)} → ${cap(e.chosen)}` : ''
  const description = [kind === 'Picked' ? roleChange : kind, typeof e.reason === 'string' ? e.reason : ''].filter(Boolean).join(' · ')
  return jsxs('li', { style: i ? S.event : { ...S.event, borderTop: 0 }, children: [
    jsxs('span', { children: [jsx('strong', { children: model }), count > 1 ? ` ×${count}` : null,
      description ? jsx('span', { style: { ...S.choiceHint, color: colour }, children: ` · ${description}` }) : null] }),
    jsx('span', { style: { ...S.small, textAlign: 'right' }, children: [fmtAgo(e.at, now), fmtCost(e.cost)].filter(Boolean).join(' · ') })
  ] }, `${e.at}-${i}`)
}

/** Pure view of one chat's status. All behaviour comes in through props. */
export function PopoverBody({ state, now, onPick, onToggle, onRefresh }) {
  const { data, error, saving, loading, disabled } = state
  const head = jsxs('div', { style: S.head, children: [
    jsx('h2', { style: S.now, children: 'Chat quality' }),
    jsx('button', { type: 'button', style: S.btn, disabled: loading || Boolean(disabled), onClick: onRefresh, 'aria-label': 'Refresh routing status', children: loading ? '↻ …' : '↻ Refresh' })
  ] })
  const edge = jsx('span', { style: S.edge, 'aria-hidden': true })
  if (disabled) return jsxs('div', { children: [edge, head, jsx('p', { style: S.reason, children: DISABLED_COPY[disabled] })] })
  const err = error ? jsx('p', { role: 'alert', style: S.alert, children: error }) : null
  if (!data) return jsxs('div', { children: [edge, head, error ? err : jsx('p', { role: 'status', style: S.reason, children: 'Loading routing status…' })] })

  const custom = Boolean(data.roles)
  const stale = !custom && data.updated !== null && now - data.updated > STALE_S
  const { runs, choices } = splitActivity(data.events)
  const switchLabel = custom ? 'Skip metered routes' : 'Subscriptions only'
  const switchHint = custom ? LOCAL_COPY : data.metered_enabled ? 'Skip paid OpenRouter workers' : 'Metered routing is disabled for this profile'
  return jsxs('div', { 'aria-busy': saving, children: [
    edge, head,
    jsx('div', { role: 'radiogroup', 'aria-label': 'Quality mode for this chat', style: S.group, children: MODES.map(m => {
      const on = data.selected === m.key, colour = TIER_COLOUR[m.key] || A.accent3
      return jsxs('button', {
        type: 'button', role: 'radio', 'aria-checked': on, tabIndex: on ? 0 : -1, disabled: saving, style: S.choice(on, colour),
        onClick: () => onPick(m.key), children: [
          jsxs('span', { style: S.choiceName, children: [jsx('span', { style: S.dot(colour), 'aria-hidden': true }), m.label] }),
          jsx('span', { style: S.choiceHint, children: custom && m.key === 'exceptional' ? 'Complex or high-stakes work' : m.hint })
        ]
      }, m.key)
    }) }),
    custom && !data.metered_enabled ? jsx('p', { style: S.note, children: `Metered routes are off for this profile. ${LOCAL_COPY}` }) : jsxs('button', {
      type: 'button', role: 'switch', 'aria-checked': data.subscriptions_only, disabled: saving || !data.metered_enabled, style: S.switchRow, onClick: onToggle,
      children: [jsxs('span', { children: [jsx('span', { style: { fontWeight: 600 }, children: switchLabel }), jsx('span', { style: { ...S.choiceHint, display: 'block' }, children: switchHint })] }),
        jsx('span', { style: S.track(data.subscriptions_only), 'aria-hidden': true, children: jsx('span', { style: S.knob(data.subscriptions_only) }) })]
    }),
    err,
    jsx('p', { style: S.note, children: 'Changes apply to your next message.' }),
    jsxs('details', { style: S.details, children: [
      jsx('summary', { style: S.summary, children: custom ? 'Configured roles' : stale ? 'Usage · out of date' : 'Usage' }),
      ...(custom ? configuredRoles(data.roles, data.metered_enabled) : stockUsage(data.usage, now))
    ] }),
    jsxs('details', { style: S.details, children: [
      jsx('summary', { style: S.summary, children: 'Model activity' }),
      data.reason && jsx('p', { style: S.note, children: data.reason }),
      runs.length ? jsx('ul', { style: S.events, 'aria-label': 'Recent subagent runs', children: runs.map((e, i) => ActivityRow(e, now, i, 1, custom)) }) : jsx('p', { style: S.note, children: 'No recent subagent runs.' }),
      choices.length ? jsxs('details', { style: S.details, children: [
        jsx('summary', { style: S.summary, children: 'Model choices' }),
        jsx('p', { style: S.note, children: 'A choice does not confirm the model ran.' }),
        jsx('ul', { style: S.events, 'aria-label': 'Recent model choices', children: choices.map(({ event, count }, i) => ActivityRow(event, now, i, count, custom)) })
      ] }) : null
    ] })
  ] })
}

const nowS = () => Math.floor(Date.now() / 1000)
const scopeKey = owner => JSON.stringify([owner?.connectionId, owner?.profile])
const liveOwner = () => {
  const owner = host.state.focusedSessionOwner.get(), active = host.state.connectionId.get()
  return owner?.profile === PROFILE && host.state.profile.get() === PROFILE &&
    (!active || active === owner.connectionId) ? owner : null
}

function Chip({ ctx, sid, source }) {
  const ref = useRef(null)
  if (!ref.current) {
    const getOwner = () => {
      const owner = liveOwner()
      return owner && scopeKey(owner) === source ? owner : null
    }
    const getSid = () => host.state.focusedStoredSessionId.get() === sid ? sid : null
    ref.current = createController({
      rest: (p, o) => {
        if (!getSid() || !getOwner()) throw Error('Chat changed')
        return ctx.rest(p, o)
      },
      getSid, getOwner
    })
  }
  const ctl = ref.current
  const [state, setState] = useState(ctl.get())
  const [open, setOpen] = useState(false)
  const [now, setNow] = useState(nowS())
  const btn = useRef(null), pop = useRef(null)
  const popId = `${ID}-pop`

  const busy = useValue(host.state.busy)
  useEffect(() => ctl.subscribe(setState), [ctl])
  useEffect(() => {
    const timer = setTimeout(() => ctl.load(), busy ? 1200 : 250)
    return () => clearTimeout(timer)
  }, [busy, ctl])
  useEffect(() => {
    ctl.load()
    const t = setInterval(() => { if (typeof document === 'undefined' || !document.hidden) { ctl.load(); setNow(nowS()) } }, open ? 6_000 : 30_000)
    return () => clearInterval(t)
  }, [ctl, open])

  const close = useCallback((refocus) => { setOpen(false); if (refocus) btn.current?.focus() }, [])

  useEffect(() => {
    if (!open) return undefined
    setNow(nowS())
    ctl.load()
    const place = () => {
      const el = pop.current, b = btn.current
      if (!el || !b) return
      const p = popoverPosition(b.getBoundingClientRect(), { width: window.innerWidth, height: window.innerHeight })
      Object.assign(el.style, { left: `${p.left}px`, width: `${p.width}px`, maxHeight: `${p.maxHeight}px`, top: p.top === undefined ? 'auto' : `${p.top}px`, bottom: p.bottom === undefined ? 'auto' : `${p.bottom}px` })
      // A transformed ancestor would make "fixed" relative to it; measure and correct so it is never clipped or offset.
      const r = el.getBoundingClientRect()
      if (Math.abs(r.left - p.left) > 1) el.style.left = `${p.left - (r.left - p.left)}px`
      if (p.top !== undefined && Math.abs(r.top - p.top) > 1) el.style.top = `${p.top - (r.top - p.top)}px`
    }
    if (pop.current?.showPopover && !pop.current.matches(':popover-open')) pop.current.showPopover()
    place()
    pop.current?.querySelector('[role=radio][aria-checked=true], [role=radio]')?.focus?.()
    const key = e => { if (e.key === 'Escape') { e.stopPropagation(); close(true) } }
    const away = e => { if (!pop.current?.contains(e.target) && !btn.current?.contains(e.target)) close(false) }
    document.addEventListener('keydown', key, true)
    document.addEventListener('pointerdown', away, true)
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => {
      document.removeEventListener('keydown', key, true)
      document.removeEventListener('pointerdown', away, true)
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open, ctl, close, state.data === null])

  const arrows = e => {
    const dir = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]
    if (!dir) return
    const items = [...e.currentTarget.querySelectorAll('[role=radio]')]
    const i = items.indexOf(document.activeElement)
    if (i < 0) return
    e.preventDefault()
    items[(i + dir + items.length) % items.length].focus()
  }

  const { data, error, disabled } = state
  const colour = disabled ? A.dim : error && !data ? A.crit : chipColour(data)
  const label = disabled ? 'Routing' : data ? chipLabel(data) : error ? 'Routing offline' : 'Auto'
  const restriction = data?.roles ? (!data.metered_enabled || data.subscriptions_only ? ', no metered routes' : '')
    : data?.subscriptions_only ? ', subscriptions only' : ''
  const body = PopoverBody({
    state, now,
    onPick: k => ctl.setMode({ selected: k }),
    onToggle: () => ctl.setMode({ subscriptions_only: !ctl.get().data?.subscriptions_only }),
    onRefresh: () => { setNow(nowS()); ctl.load() }
  })

  return jsxs('span', { style: { display: 'inline-flex', minWidth: 0 }, 'data-quality-router': sid || undefined, children: [
    jsxs('button', {
      ref: btn, type: 'button', style: S.chip(colour, open), 'aria-haspopup': 'dialog', 'aria-expanded': open, 'aria-controls': open ? popId : undefined,
      'aria-label': `Model routing for this chat: ${label}${restriction}`,
      title: data?.reason || 'Model routing', onClick: () => setOpen(!open),
      children: [jsx('span', { style: S.dot(colour), 'aria-hidden': true }), jsx('span', { style: { overflow: 'hidden', textOverflow: 'ellipsis' }, children: label }),
        jsx('span', { style: { color: A.dim, fontSize: '0.65rem' }, 'aria-hidden': true, children: open ? '▴' : '▾' })]
    }),
    open ? jsx('div', { ref: pop, popover: 'manual', id: popId, role: 'dialog', 'aria-label': 'Model routing for this chat', style: S.pop, onKeyDown: arrows, children: body }) : null
  ] })
}

// The chip is keyed by chat + gateway + profile, so state, timers and listeners never carry over to another chat.
function ScopedChip({ ctx }) {
  const sid = useValue(host.state.focusedStoredSessionId)
  const owner = useValue(host.state.focusedSessionOwner)
  const active = useValue(host.state.connectionId)
  const profile = useValue(host.state.profile)
  if (!owner || owner.profile !== PROFILE || profile !== PROFILE || (active && owner.connectionId !== active)) return null
  return jsx(Chip, { ctx, sid, source: scopeKey(owner) }, JSON.stringify([sid ?? null, scopeKey(owner)]))
}

export default {
  id: ID,
  defaultEnabled: false,
  name: 'Quality router',
  description: 'Choose a quality mode for each chat and see usage and recent model events.',
  register(ctx) {
    ctx.registerMany([{ id: 'chip', area: COMPOSER_AREAS.actions, order: 40, render: () => jsx(ScopedChip, { ctx }) }])
  }
}