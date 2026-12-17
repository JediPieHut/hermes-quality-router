// UI tests for desktop/plugin.js. Node built-ins only; the Hermes SDK, React and the network are mocked.
// Run: node --test test_ui.mjs
import { registerHooks } from 'node:module'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import { resolve } from 'node:path'

// ---- module mocks (no network, no real SDK) ----
const mocks = {
  '@hermes/plugin-sdk': `
    export const COMPOSER_AREAS = { actions: 'composer.actions', top: 'composer.top' }
    export const host = { state: {} }
    export const useValue = a => a.get()`,
  react: `
    export const mockReact = { capture: null }
    export const useState = i => [mockReact.capture && i === false ? true : typeof i === 'function' ? i() : i, () => {}]
    export const useRef = i => ({ current: i })
    export const useEffect = f => { mockReact.capture?.push(f) }
    export const useCallback = f => f
    export const useMemo = f => f()
    export const useId = () => 'id'
    export default {}`,
  'react/jsx-runtime': `
    export const jsx = (type, props, key) => ({ type, props: props || {}, key })
    export const jsxs = jsx`
}
registerHooks({
  resolve(spec, ctx, next) {
    return spec in mocks ? { url: `mock:${spec}`, shortCircuit: true } : next(spec, ctx)
  },
  load(url, ctx, next) {
    return url.startsWith('mock:')
      ? { format: 'module', source: mocks[url.slice(5)], shortCircuit: true }
      : next(url, ctx)
  }
})

const { host } = await import('@hermes/plugin-sdk')
const { mockReact } = await import('react')

const file = resolve(import.meta.dirname, 'desktop/plugin.js')
const src = readFileSync(file, 'utf8')
const M = await import(pathToFileURL(file).href)

// ---- helpers ----
const NOW = 1_800_000_000
const status = (o = {}) => ({
  sid: 's1', selected: 'auto', effective: 'professional', subscriptions_only: false, metered_enabled: true, reason: 'Needs care',
  usage: {
    claude: { used: 42, reset: NOW + 3600 }, fable: { used: 95, reset: null }, gpt: { used: null, reset: null },
    session: { used: 10, reset: NOW + 60 }, openrouter: { used: 3.5, limit: 25 }
  },
  events: [
    { at: NOW - 30, requested: 'auto', chosen: 'professional', model: 'Sol', status: 'routed', reason: 'reasoning', cost: null },
    { at: NOW - 900, requested: 'auto', chosen: 'everyday', model: 'Haiku', status: 'verified', reason: 'quick', cost: 0.0123 }
  ],
  updated: NOW - 5, ...o
})
const walk = (n, f) => { if (n == null || typeof n !== 'object') return; if (Array.isArray(n)) return n.forEach(x => walk(x, f)); f(n); walk(n.props?.children, f) }
const text = n => { let s = ''; walk(n, x => { if (typeof x === 'string') s += x }); const t = []; const go = v => { if (v == null || typeof v === 'boolean') return; if (typeof v === 'string' || typeof v === 'number') t.push(String(v)); else if (Array.isArray(v)) v.forEach(go); else go(v.props?.children) }; go(n); return t.join(' ') }
const find = (n, pred) => { const out = []; walk(n, x => { if (x.props && pred(x)) out.push(x) }); return out }
const deferred = () => { let res, rej; const p = new Promise((a, b) => { res = a; rej = b }); return { p, res, rej } }

// ---- source rules ----
test('source: no external endpoints, no JSX build, no portal import, colours only in AURORA', () => {
  assert.ok(!/https?:\/\//.test(src.replace(/\/\/.*$/gm, '')), 'no URLs')
  assert.ok(!/\bfetch\s*\(|XMLHttpRequest|WebSocket|react-dom|createPortal|localStorage/.test(src))
  assert.ok(/composer\.actions|COMPOSER_AREAS\.actions/.test(src))
  const afterAurora = src.replace(/const AURORA = \{[\s\S]*?\n\}\n/, '')
  assert.ok(!/#[0-9a-fA-F]{3,8}\b|rgba?\(/.test(afterAurora), 'hex/rgba literals outside AURORA')
})

// ---- pure helpers ----
test('chipLabel and chipColour', () => {
  assert.equal(M.chipLabel(status()), 'Auto')
  assert.equal(M.chipLabel(status({ selected: 'exceptional', effective: 'exceptional' })), 'Exceptional')
  assert.equal(M.chipLabel(null), 'Auto')
  assert.equal(M.chipColour(status()), M.AURORA.accent3)
  assert.equal(M.chipColour(status({ selected: 'everyday' })), M.AURORA.sky)
  assert.equal(M.chipColour(status({ selected: 'exceptional' })), M.AURORA.accent2)
  assert.equal(M.chipColour(null), M.AURORA.dim)
})

test('validateStatus rejects wrong sid and bad shapes', () => {
  assert.ok(M.validateStatus(status(), 's1'))
  assert.equal(M.validateStatus(status({ sid: 's2' }), 's1'), null)
  assert.equal(M.validateStatus(status({ selected: 'nope' }), 's1'), null)
  assert.equal(M.validateStatus(null, 's1'), null)
  const v = M.validateStatus(status({ effective: 'weird', events: 'x', usage: null }), 's1')
  assert.equal(v.effective, null)
  assert.deepEqual(v.events, [])
  assert.equal(M.validateStatus(status({ events: Array(30).fill(status().events[0]) }), 's1').events.length, 12)
})

test('formatters', () => {
  assert.equal(M.fmtPct(42.4), '42%')
  assert.equal(M.fmtPct(null), '—')
  assert.equal(M.fmtReset(NOW + 3600 + 120, NOW), 'resets in 1h 2m')
  assert.equal(M.fmtReset(NOW + 90, NOW), 'resets in 1m')
  assert.equal(M.fmtReset(NOW - 5, NOW), 'resetting')
  assert.equal(M.fmtReset(null, NOW), '')
  assert.equal(M.fmtAgo(NOW - 30, NOW), 'just now')
  assert.equal(M.fmtAgo(NOW - 900, NOW), '15m ago')
  assert.equal(M.fmtAgo(NOW - 7300, NOW), '2h ago')
  assert.equal(M.fmtCost(0.0123), '$0.012')
  assert.equal(M.fmtCost(null), '')
  assert.equal(M.meterColour(50), M.AURORA.ok)
  assert.equal(M.meterColour(80), M.AURORA.warn)
  assert.equal(M.meterColour(95), M.AURORA.crit)
  assert.equal(M.meterColour(null), M.AURORA.dim)
  assert.equal(M.eventKind({ status: 'ran' }), 'Finished')
  assert.equal(M.chipLabel(status({ selected: 'everyday', effective: 'exceptional' })), 'Everyday')
  assert.equal(M.eventKind({ status: 'running' }), 'Running')
  assert.equal(M.eventKind({ status: 'unavailable' }), 'No model calls')
  assert.equal(M.eventKind({ status: 'verified' }), 'Finished')
  assert.equal(M.eventKind({ status: 'routed' }), 'Picked')
})

test('only identical nearby choices are grouped; actual runs remain separate', () => {
  const choice = { status: 'decision', model: 'gpt-6.2-sol', requested: 'reason', chosen: 'reason', reason: 'Same reason', at: NOW }
  const run = { status: 'ran', model: choice.model, reason: '2 calls', at: NOW }
  const changed = { ...choice, at: NOW - 4, reason: 'Another reason' }
  const old = { ...choice, at: NOW - 600 }
  const { runs, choices } = M.splitActivity([run, choice, { ...run }, { ...choice, at: NOW - 3 }, changed, old])
  assert.deepEqual(runs, [run, run])
  assert.deepEqual(choices, [{ event: choice, count: 2 }, { event: changed, count: 1 }, { event: old, count: 1 }])
})

test('popoverPosition stays inside viewport and flips above when no room below', () => {
  const vp = { width: 400, height: 800 }
  const low = M.popoverPosition({ left: 350, right: 390, top: 740, bottom: 770 }, vp)
  assert.ok(low.left >= 8 && low.left + low.width <= 392)
  assert.equal(low.placement, 'above')
  assert.ok(low.maxHeight <= 740 - 8)
  const high = M.popoverPosition({ left: 10, right: 50, top: 20, bottom: 50 }, vp)
  assert.equal(high.placement, 'below')
  assert.ok(M.popoverPosition({ left: 0, right: 10, top: 0, bottom: 10 }, { width: 200, height: 300 }).width <= 184)
})

// ---- controller: scoping, races, failures ----
function rig({ sid = 's1', owner = { connectionId: 'local', profile: 'default' }, rest } = {}) {
  const cur = { sid, owner }
  const calls = []
  const c = M.createController({
    rest: (p, o) => { calls.push([p, o]); return rest(p, o) },
    getSid: () => cur.sid,
    getOwner: () => cur.owner
  })
  return { c, cur, calls }
}

test('controller load: GET with encoded sid, stores validated status', async () => {
  const { c, calls } = rig({ sid: 'a b/1', rest: async () => status({ sid: 'a b/1' }) })
  await c.load()
  assert.equal(calls[0][0], '/status?sid=a%20b%2F1')
  assert.equal(c.get().data.effective, 'professional')
  assert.equal(c.get().error, null)
})

test('controller refuses non-default profile and missing sid without calling rest', async () => {
  const a = rig({ owner: { connectionId: 'local', profile: 'work' }, rest: async () => status() })
  await a.c.load(); await a.c.setMode({ selected: 'everyday' })
  assert.equal(a.calls.length, 0); assert.equal(a.c.get().disabled, 'profile')
  const b = rig({ sid: null, rest: async () => status() })
  await b.c.load()
  assert.equal(b.calls.length, 0); assert.equal(b.c.get().disabled, 'no-chat')
  const d = rig({ owner: null, rest: async () => status() })
  await d.c.load()
  assert.equal(d.calls.length, 0)
})

test('late response for a previous chat is dropped (no leaking on switch)', async () => {
  const d = deferred()
  const { c, cur } = rig({ rest: () => d.p })
  const p = c.load()
  cur.sid = 's2'
  d.res(status({ sid: 's1' }))
  await p
  assert.equal(c.get().data, null)
})

test('late response after gateway or profile change is dropped', async () => {
  const d = deferred()
  const { c, cur } = rig({ rest: () => d.p })
  const p = c.load()
  cur.owner = { connectionId: 'remote', profile: 'default' }
  d.res(status())
  await p
  assert.equal(c.get().data, null)
})

test('server returning another sid is rejected', async () => {
  const { c } = rig({ rest: async () => status({ sid: 'other' }) })
  await c.load()
  assert.equal(c.get().data, null)
  assert.ok(c.get().error)
})

test('network failure keeps last good data and reports an error; recovery clears it', async () => {
  let fail = false
  const { c } = rig({ rest: async () => { if (fail) throw new Error('down'); return status() } })
  await c.load()
  fail = true
  await c.load()
  assert.equal(c.get().data.selected, 'auto')
  assert.match(c.get().error, /couldn.t/i)
  fail = false
  await c.load()
  assert.equal(c.get().error, null)
})

test('setMode sends only the changed selection and adopts the server answer', async () => {
  const { c, calls } = rig({ rest: async (p, o) => o?.method === 'POST' ? status({ selected: 'everyday', effective: 'everyday', subscriptions_only: true }) : status() })
  await c.load()
  await c.setMode({ selected: 'everyday' })
  const [path, opts] = calls[1]
  assert.equal(path, '/mode'); assert.equal(opts.method, 'POST')
  assert.deepEqual(opts.body, { sid: 's1', selected: 'everyday' })
  assert.equal(c.get().data.selected, 'everyday')
  assert.equal(c.get().saving, false)
})

test('toggle subscriptions keeps the selected mode', async () => {
  const { c, calls } = rig({ rest: async () => status({ selected: 'exceptional', effective: 'exceptional' }) })
  await c.load()
  await c.setMode({ subscriptions_only: true })
  assert.deepEqual(calls[1][1].body, { sid: 's1', subscriptions_only: true })
})

test('unchanged controls do not write', async () => {
  const { c, calls } = rig({ rest: async () => status() })
  await c.load()
  await c.setMode({ selected: 'auto', subscriptions_only: false })
  assert.equal(calls.length, 1)
})

test('one save per controller can be in flight', async () => {
  const d = deferred()
  const { c, calls } = rig({ rest: async (p, o) => o?.method === 'POST' ? d.p : status() })
  await c.load()
  const save = c.setMode({ selected: 'everyday' })
  const duplicate = c.setMode({ selected: 'exceptional' })
  d.res(status({ selected: 'everyday' }))
  await Promise.all([save, duplicate])
  assert.equal(calls.filter(([, o]) => o?.method === 'POST').length, 1)
})

test('late refresh cannot replace a newer read or write response', async () => {
  const first = deferred(), second = deferred(), stale = deferred()
  const reads = [first, second, stale]
  const { c } = rig({ rest: async (p, o) => o?.method === 'POST' ? status({ selected: 'professional' }) : reads.shift().p })
  const old = c.load()
  const newer = c.load()
  second.res(status({ selected: 'everyday' }))
  await newer
  first.res(status())
  await old
  assert.equal(c.get().data.selected, 'everyday')
  const pending = c.load()
  await c.setMode({ selected: 'professional' })
  stale.res(status({ selected: 'everyday' }))
  await pending
  assert.equal(c.get().data.selected, 'professional')
  assert.equal(c.get().loading, false)
})

test('setMode failure keeps the old value and shows an error', async () => {
  let post = false
  const { c } = rig({ rest: async (p, o) => { if (o?.method === 'POST') { post = true; throw new Error('x') } return status() } })
  await c.load()
  await c.setMode({ selected: 'everyday' })
  assert.ok(post)
  assert.equal(c.get().data.selected, 'auto')
  assert.match(c.get().error, /not changed/i)
  assert.equal(c.get().saving, false)
})

test('setMode result for a chat you left is dropped; write is not sent if chat changed before send', async () => {
  const d = deferred()
  const r = rig({ rest: async (p, o) => o?.method === 'POST' ? d.p : status() })
  await r.c.load()
  const p = r.c.setMode({ selected: 'everyday' })
  r.cur.sid = 's2'
  d.res(status({ selected: 'everyday', effective: 'everyday' }))
  await p
  assert.equal(r.c.get().data.selected, 'auto')
  const r2 = rig({ rest: async () => status() })
  await r2.c.load()
  r2.cur.sid = 's9'
  await r2.c.setMode({ selected: 'everyday' })
  assert.equal(r2.calls.length, 1)
})

test('setMode refused before first status load (no guessing current subscriptions flag)', async () => {
  const { c, calls } = rig({ rest: async () => status() })
  await c.setMode({ selected: 'everyday' })
  assert.equal(calls.length, 0)
})

test('reset() clears state for a new chat', async () => {
  const { c } = rig({ rest: async () => status() })
  await c.load(); c.reset()
  assert.equal(c.get().data, null)
})

// ---- rendering (static trees) ----
test('Popover body: four radio choices, switch, usage, reasons, events', () => {
  const tree = M.PopoverBody({
    state: { data: M.validateStatus(status(), 's1'), error: null, saving: false, loading: false, disabled: null },
    now: NOW, onPick: () => {}, onToggle: () => {}, onRefresh: () => {}
  })
  const radios = find(tree, n => n.props.role === 'radio')
  assert.equal(radios.length, 4)
  // The Portal composer applies negative block margins to every descendant button.
  for (const card of radios) assert.equal(card.props.style.margin, 0, 'Mode cards must cancel composer margins')
  assert.deepEqual(radios.map(r => r.props['aria-checked']), [true, false, false, false])
  assert.equal(find(tree, n => n.props.role === 'radiogroup').length, 1)
  const sw = find(tree, n => n.props.role === 'switch')
  assert.equal(sw.length, 1); assert.equal(sw[0].props['aria-checked'], false)
  const t = text(tree)
  const sections = find(tree, n => n.type === 'details')
  assert.equal(sections.length, 3)
  assert.ok(sections.every(n => !n.props.open))
  assert.match(text(find(tree, n => n.props['aria-label'] === 'Recent subagent runs')[0]), /Haiku.*Finished.*15m ago/)
  assert.match(text(find(tree, n => n.props['aria-label'] === 'Recent model choices')[0]), /Sol.*reasoning/)
  assert.doesNotMatch(t, /Route decision|Auto · Professional/)
  for (const s of ['Everyday', 'Professional', 'Exceptional', 'Subscriptions only', 'Claude', 'Fable week', 'GPT week', 'Claude session', 'OpenRouter this month', '$3.50', '$25', '42%', 'Needs care', 'Model choices', 'Model activity']) {
    assert.ok(t.includes(s), `missing ${s}`)
  }
})

test('Popover locks the subscription switch without profile opt-in', () => {
  const data = M.validateStatus(status({ metered_enabled: undefined }), 's1')
  const tree = M.PopoverBody({ state: { data }, now: NOW })
  const [toggle] = find(tree, n => n.props.role === 'switch')
  assert.equal(toggle.props.disabled, true)
  assert.equal(toggle.props['aria-checked'], true)
})

test('Custom popover lists configured roles and omits stock routing and budget copy', () => {
  const roles = { quick: 'ollama/qwen-local', finish: 'vendor/large-v2', review: 'gpt-6.2-sol' }
  const events = [{ at: NOW, model: roles.review, status: 'ran' }]
  const data = M.validateStatus(status({ roles, events, updated: NOW - 1200 }), 's1')
  assert.deepEqual(data.roles, roles)
  const tree = M.PopoverBody({ state: { data }, now: NOW })
  assert.equal(find(tree, n => n.props.role === 'radio').length, 4)
  const t = text(tree)
  for (const [option, model] of Object.entries(roles)) assert.ok(t.includes(`${option} ${model}`), `missing ${option}: ${model}`)
  for (const stock of ['Fable', 'OpenRouter', 'Claude week', 'GPT week', '$25', 'Subscriptions only', 'Sol 6.2', 'out of date']) {
    assert.ok(!t.includes(stock), `unexpected stock copy: ${stock}`)
  }
  assert.ok(find(tree, n => n.type === 'strong').some(n => text(n) === roles.review))
})

test('Custom metered switch describes local access and updates the chat preference', async () => {
  const { c, calls } = rig({ rest: async (p, o) => status({ roles: {}, subscriptions_only: o?.body.subscriptions_only ?? false }) })
  await c.load()
  const tree = M.PopoverBody({ state: c.get(), now: NOW, onToggle: () => c.setMode({ subscriptions_only: true }) })
  const [toggle] = find(tree, n => n.props.role === 'switch')
  assert.equal(toggle.props.disabled, false)
  assert.equal(toggle.props['aria-checked'], false)
  assert.match(text(toggle), /skip metered routes/i)
  assert.match(text(toggle), /subscription and local routes can still run/i)
  assert.match(text(tree), /the router doesn’t cap spending on custom metered routes/i)
  await toggle.props.onClick()
  assert.deepEqual(calls[1][1].body, { sid: 's1', subscriptions_only: true })
  const updated = M.PopoverBody({ state: c.get(), now: NOW })
  assert.equal(find(updated, n => n.props.role === 'switch')[0].props['aria-checked'], true)
})

test('Custom profile with no metered routes shows the profile restriction, not a chat switch', () => {
  const data = M.validateStatus(status({ roles: {}, metered_enabled: false }), 's1')
  assert.equal(data.subscriptions_only, false)
  const tree = M.PopoverBody({ state: { data }, now: NOW })
  assert.equal(find(tree, n => n.props.role === 'switch').length, 0)
  assert.match(text(tree), /metered routes are off for this profile/i)
  assert.match(text(tree), /subscription and local routes can still run/i)
})

test('Malformed custom role data is rejected instead of showing the stock panel', () => {
  for (const roles of [null, [], { quick: {} }, { quick: '' }]) {
    assert.equal(M.validateStatus(status({ roles }), 's1'), null)
  }
})

test('Popover body: error and disabled states, stale warning', () => {
  const base = { now: NOW, onPick() {}, onToggle() {}, onRefresh() {} }
  const err = M.PopoverBody({ ...base, state: { data: M.validateStatus(status(), 's1'), error: "Couldn't refresh", saving: false, loading: false, disabled: null } })
  assert.equal(find(err, n => n.props.role === 'alert').length, 1)
  const none = M.PopoverBody({ ...base, state: { data: null, error: null, saving: false, loading: false, disabled: 'no-chat' } })
  assert.match(text(none), /after .*first message|start a chat/i)
  assert.equal(find(none, n => n.props.role === 'radio').length, 0)
  const stale = M.PopoverBody({ ...base, now: NOW + 1200, state: { data: M.validateStatus(status(), 's1'), error: null, saving: false, loading: false, disabled: null } })
  assert.match(text(stale), /stale|out of date/i)
})

test('register(): one composer.actions chip, no nav, no extra areas', () => {
  const got = []
  M.default.register({ registerMany: a => got.push(...a), register: a => got.push(a), rest: async () => status() })
  assert.equal(M.default.id, 'quality-router')
  assert.equal(got.length, 1)
  assert.equal(got[0].area, 'composer.actions')
  assert.equal(typeof got[0].render, 'function')
})

const renderChip = (atoms, rest) => {
  Object.assign(host.state, Object.fromEntries(Object.keys(atoms).map(key => [key, { get: () => atoms[key] }])))
  const got = []
  M.default.register({ registerMany: a => got.push(...a), rest })
  const slot = got.find(x => x.area === 'composer.actions').render()
  return { chip: slot.type(slot.props), beforeSend: got.find(x => x.area === 'composer.middleware')?.data.handler }
}
const captureChip = (chip) => {
  const effects = []
  mockReact.capture = effects
  try { return { tree: chip.type(chip.props), effects } }
  finally { mockReact.capture = null }
}

test('a stale mounted stored chip cannot call REST on another gateway with the same sid', () => {
  const atoms = { focusedStoredSessionId: 's1', focusedSessionId: 'r1', busy: false,
    focusedSessionOwner: { connectionId: 'a', profile: 'default' }, connectionId: 'a', profile: 'default' }
  const calls = []
  const { chip } = renderChip(atoms, (...args) => { calls.push(args); return status() })
  const { effects } = captureChip(chip)
  const startPolling = effects.find(f => f.toString().includes('setInterval'))
  atoms.connectionId = 'b'
  atoms.focusedSessionOwner = { connectionId: 'b', profile: 'default' }
  const stop = startPolling()
  try { assert.deepEqual(calls, []) }
  finally { stop() }
})
