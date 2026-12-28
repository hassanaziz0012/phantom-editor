// Core: rendering, routes, data cache, events, keyboard, formatting.
import { h, render, Fragment } from '../vendor/preact.js';
import { useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback } from '../vendor/hooks.js';
import htm from '../vendor/htm.js';

export const html = htm.bind(h);
export { h, render, Fragment, useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback };

// ── Talking to the engine ──────────────────────────────────────────────────
export async function api(method, path, body) {
  const raw = body instanceof Blob;
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: method === 'GET' ? {} : { 'X-Phantom': '1', 'Content-Type': raw ? body.type || 'application/octet-stream' : 'application/json' },
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    });
  } catch {
    throw Object.assign(new Error("Can't reach the Phantom engine. It may be restarting."), { status: 0 });
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
  if (!res.ok) throw Object.assign(new Error((data && data.error) || `The engine answered with error ${res.status}.`), { status: res.status, data });
  return data;
}

// ── Data cache: one entry per GET path, shared by every screen ─────────────
const entries = new Map();
function entry(path) {
  let e = entries.get(path);
  if (!e) entries.set(path, e = { data: undefined, error: null, subs: new Set(), busy: null, again: false, stale: true, edits: 0 });
  return e;
}
const tell = (e) => { for (const f of [...e.subs]) f(); };

export function load(path) {
  const e = entry(path);
  if (e.busy) { e.again = true; return e.busy; }
  e.stale = false;
  const edits = e.edits;
  e.busy = api('GET', path).then(
    // Something was changed here while the answer was on its way: that answer is old, ask again
    (d) => { if (edits === e.edits) { e.data = d; e.error = null; } else e.again = true; },
    (err) => { e.error = err; e.stale = true; },
  ).then(() => {
    e.busy = null;
    tell(e);
    if (e.again) { e.again = false; return load(path); }
  });
  return e.busy;
}
export const peek = (path) => entries.get(path)?.data;
/** Change cached data at once, before the engine confirms it. */
export function patch(path, fn) {
  const e = entry(path);
  if (e.data === undefined) return;
  e.data = fn(e.data);
  e.edits++;
  tell(e);
}
/** Refetch what's on screen; the rest is refetched when it's next shown. */
export function invalidate(match) {
  for (const [path, e] of entries) {
    if (!match(path)) continue;
    if (e.subs.size) load(path); else e.stale = true;
  }
}
export function useData(path) {
  const [, bump] = useState(0);
  const e = path ? entry(path) : null;
  useEffect(() => {
    if (!path) return;
    const f = () => bump((n) => n + 1);
    e.subs.add(f);
    if (e.stale) load(path);
    return () => e.subs.delete(f);
  }, [path]);
  return { data: e?.data, error: e?.error, reload: () => load(path) };
}

const enc = encodeURIComponent;
export const projectPath = (id) => `/api/projects/${enc(id)}`;

// Which cached answers each kind of change touches
const TOUCHES = {
  projects: (p, id) => p === '/api/projects' || p === '/api/recordings' || (p.startsWith('/api/projects/') && (!id || p === projectPath(id))),
  shorts: (p) => p === '/api/shorts',
  ideas: (p) => p === '/api/ideas',
  channel: (p) => p === '/api/channel',
  jobs: (p) => p === '/api/jobs',
  settings: (p) => p === '/api/settings',
  today: () => false,
  peer: () => false,
};
const listeners = { job: new Set(), toast: new Set(), link: new Set() };
export const on = (kind, f) => { listeners[kind].add(f); return () => listeners[kind].delete(f); };
const emit = (kind, v) => listeners[kind].forEach((f) => f(v));
export const toast = (title, body, level = 'info', extra = {}) => emit('toast', { title, body, level, ...extra });
export const oops = (err) => toast(err.message || String(err), '', 'error');

let waiting = new Map(), flushTimer = 0;
function flush() {
  flushTimer = 0;
  const changes = waiting;
  waiting = new Map();
  // /api/state sums everything up, so any change can move it
  invalidate((p) => p === '/api/state' || [...changes].some(([what, ids]) => TOUCHES[what] && (ids.has('') ? TOUCHES[what](p) : [...ids].some((id) => TOUCHES[what](p, id)))));
}
export function connect() {
  let dropped = false;
  const es = new EventSource('/api/events');
  const parse = (f) => (ev) => { try { f(JSON.parse(ev.data)); } catch (e) { console.error(e); } };
  es.addEventListener('open', () => { emit('link', true); if (dropped) { dropped = false; invalidate(() => true); } });
  es.addEventListener('error', () => { dropped = true; emit('link', false); if (es.readyState === 2) setTimeout(connect, 3000); });
  es.addEventListener('change', parse((d) => {
    for (const w of d.what || []) { if (!waiting.has(w)) waiting.set(w, new Set()); waiting.get(w).add(d.id || ''); }
    if (!flushTimer) flushTimer = setTimeout(flush, 80);
  }));
  es.addEventListener('job', parse((d) => {
    const merge = (jobs) => jobs.map((j) => (j.id === d.id ? { ...j, ...d } : j));
    // Progress isn't an edit of ours, so it must not make a fetch in flight count as old
    for (const p of ['/api/jobs', '/api/state']) { const e = entries.get(p); if (e?.data?.jobs) { e.data = { ...e.data, jobs: merge(e.data.jobs) }; tell(e); } }
    emit('job', d);
  }));
  es.addEventListener('toast', parse((d) => emit('toast', d)));
}

// ── Routes ─────────────────────────────────────────────────────────────────
export const href = (route) => '#' + (route.startsWith('/') ? route : '/' + route.replace(/^#?\/?/, ''));
export const go = (route) => { location.hash = href(route); };
export const videoRoute = (id, tab) => `/video/${enc(id)}${tab ? '/' + tab : ''}`;
export function readRoute() {
  const parts = location.hash.replace(/^#?\/?/, '').split('?')[0].split('/').filter(Boolean).map((s) => { try { return decodeURIComponent(s); } catch { return s; } });
  return parts.length ? parts : ['today'];
}

// ── Keyboard: the newest screen gets the key first; nothing fires while typing ─
const keyStack = [];
const typing = (t) => t.closest?.('input:not([type=checkbox]):not([type=radio]):not([type=range]),textarea,select,[contenteditable]');
window.addEventListener('keydown', (e) => {
  if (e.defaultPrevented || e.isComposing) return;
  const combo = (e.ctrlKey || e.metaKey ? 'ctrl+' : '') + (e.key.length === 1 ? e.key.toLowerCase() : e.key);
  if (combo !== 'ctrl+k') {
    if (e.altKey || typing(e.target) || document.querySelector('dialog[open]')) return;
    if ((e.key === ' ' || e.key === 'Enter') && e.target.closest?.('button,a,summary,input,[role=slider]')) return;
    if (e.key.startsWith('Arrow') && e.target.closest?.('[role=slider],[role=tablist],input')) return;
  }
  for (let i = keyStack.length - 1; i >= 0; i--) {
    const f = keyStack[i].current[combo];
    if (f && f(e) !== false) { e.preventDefault(); return; }
  }
});
// A button clicked with the mouse would keep the focus and swallow the next Space, so give it back
document.addEventListener('click', (e) => { if (e.detail > 0) { const b = e.target.closest?.('main button'); if (b && !b.closest('dialog')) b.blur(); } });
export function useKeys(map) {
  const ref = useRef(map);
  ref.current = map;
  useEffect(() => { keyStack.push(ref); return () => { keyStack.splice(keyStack.indexOf(ref), 1); }; }, []);
}

// ── Formatting ─────────────────────────────────────────────────────────────
export const num = (n) => (n == null ? '–' : Math.round(n).toLocaleString('en-US'));
export const short = (n) => (n == null ? '–' : Math.abs(n) < 10000 ? num(n) : Math.abs(n) < 1e6 ? (n / 1e3).toFixed(n < 1e5 ? 1 : 0) + 'K' : (n / 1e6).toFixed(2) + 'M');
export const pct = (n) => (n == null ? '–' : n.toFixed(1) + '%');
export const size = (b) => (b == null ? '–' : b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b >= 1e6 ? (b / 1e6).toFixed(b < 1e7 ? 1 : 0) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB');
export function clock(s, tenths) {
  if (s == null || isNaN(s)) return '–';
  s = tenths ? Math.round(s * 10) / 10 : Math.floor(s);
  const hh = Math.floor(s / 3600), mm = Math.floor(s / 60) % 60, ss = s % 60;
  const sec = tenths && ss % 1 ? ss.toFixed(1).padStart(4, '0') : String(Math.floor(ss)).padStart(2, '0');
  return hh ? `${hh}:${String(mm).padStart(2, '0')}:${sec}` : `${mm}:${sec}`;
}
/** "2:05", "02:05.5", "1:02:05" or "125" as seconds; null when it isn't a time. */
export function seconds(text) {
  const t = String(text).trim();
  if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(t)) return null;
  const p = t.split(':').map(Number);
  if (p.slice(1).some((x) => x >= 60)) return null;
  return p.reduce((a, b) => a * 60 + b, 0);
}
export const toDate = (v) => { if (!v) return null; const d = new Date(/^\d{4}-\d\d-\d\d$/.test(v) ? v + 'T00:00' : typeof v === 'string' ? v.replace(/^(\d{4}-\d\d-\d\d) /, '$1T') : v); return isNaN(d) ? null : d; };
const fmt = (o) => { const f = new Intl.DateTimeFormat('en-GB', o); return (d) => f.format(d); };
const fTime = fmt({ hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }), fDay = fmt({ weekday: 'short' }), fDate = fmt({ day: 'numeric', month: 'short' }), fYear = fmt({ day: 'numeric', month: 'short', year: 'numeric' }), fLong = fmt({ weekday: 'long', day: 'numeric', month: 'long' });
const dayOf = (d) => Math.floor((d - d.getTimezoneOffset() * 6e4) / 864e5);
export const longDate = (d) => fLong(d);
export const dayName = (d) => `${fDay(d)} ${fDate(d)}`;
export const day = (v) => { const d = toDate(v); return !d ? '–' : d.getFullYear() === new Date().getFullYear() ? fDate(d) : fYear(d); };
/** "today 22:30", "Fri 22:30" within a week, else "Fri 9 Jan 22:30". */
export function when(v) {
  const d = toDate(v);
  if (!d) return '–';
  const off = dayOf(d) - dayOf(new Date());
  const name = off === 0 ? 'today' : off === 1 ? 'tomorrow' : off === -1 ? 'yesterday' : off > 0 && off < 7 ? fDay(d) : `${fDay(d)} ${day(d)}`;
  return `${name} ${fTime(d)}`;
}
export function ago(v) {
  const d = toDate(v);
  if (!d) return '–';
  const m = Math.round((Date.now() - d) / 6e4), a = Math.abs(m);
  const t = a < 1 ? null : a < 60 ? `${a} min` : a < 60 * 36 ? `${Math.round(a / 60)} h` : a < 1440 * 45 ? `${Math.round(a / 1440)} days` : null;
  return a < 1 ? 'just now' : !t ? day(d) : m > 0 ? `${t} ago` : `in ${t}`;
}
export const plural = (n, one, many = one + 's') => `${num(n)} ${n === 1 ? one : many}`;
export const cls = (...a) => a.filter(Boolean).join(' ');
/** A publish date without a time means 22:30, as in the upload command. */
export const pubDate = (v) => (/^\d{4}-\d\d-\d\d$/.test(v || '') ? v + 'T22:30' : v);
/** Local datetime-local value <-> ISO with offset. */
export const toInput = (v) => { const d = toDate(v); return d ? new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 16) : ''; };
export function fromInput(v) {
  if (!v) return null;
  const o = -new Date(v).getTimezoneOffset(), p = (n) => String(Math.floor(Math.abs(n))).padStart(2, '0');
  return `${v.length === 16 ? v + ':00' : v}${o < 0 ? '-' : '+'}${p(o / 60)}:${p(o % 60)}`;
}
/** A /media/ image address as a small cached thumbnail. */
export const thumb = (url, w) => (!url || /^https?:/.test(url) ? null : url.replace(/^\/media\//, '/thumb/').replace(/\?.*/, '') + (/^\/(media|thumb)\//.test(url) ? `?w=${w}` : ''));
