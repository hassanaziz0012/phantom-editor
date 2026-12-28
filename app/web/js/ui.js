// Shared pieces: icons, buttons, dialogs, thumbnails, actions.
import { html, useState, useEffect, useRef, cls, api, go, href, toast, oops, thumb, projectPath, videoRoute, clock, toDate, dayName, load } from './lib.js';

// ── Icons: 16px grid, 1.5 stroke ───────────────────────────────────────────
const ICONS = {
  today: 'M2.5 4.2l1.2 1.2 2-2.2M2.5 11.2l1.2 1.2 2-2.2M8.5 4.5h5M8.5 11.5h5',
  videos: 'M2 3.5h12v9H2zM5 3.5v9M11 3.5v9M2 8h3M11 8h3',
  shorts: 'M4.5 1.8h7v12.4h-7zM7 6.2v3.6L9.8 8z',
  ideas: 'M6 11.2c0-1.3-2-2.2-2-4.7a4 4 0 0 1 8 0c0 2.5-2 3.4-2 4.7zM6.3 13.8h3.4',
  channel: 'M2 13.5h12M2.5 10l3.2-3.6 2.8 2.2 5-5.6',
  jobs: 'M2.5 3h11M2.5 6.4h11M2.5 9.8h6M11 9.2v4.6l3-2.3z',
  commands: 'M3 4.5L6.5 8 3 11.5M8.5 12H13',
  settings: 'M2 4.5h6M11.5 4.5H14M2 11.5h2.5M8 11.5h6M9.75 2.75a1.75 1.75 0 1 1 0 3.5 1.75 1.75 0 0 1 0-3.5zM6.25 9.75a1.75 1.75 0 1 1 0 3.5 1.75 1.75 0 0 1 0-3.5z',
  search: 'M7 2.5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9zM10.4 10.4l3.1 3.1',
  play: 'M5 3.2v9.6l7.5-4.8z', pause: 'M5.5 3.5v9M10.5 3.5v9',
  check: 'M3 8.5l3.2 3.2L13 4.8', x: 'M4 4l8 8M12 4l-8 8', plus: 'M8 3v10M3 8h10', minus: 'M3 8h10',
  right: 'M6 3.5L10.5 8 6 12.5', left: 'M10 3.5L5.5 8l4.5 4.5', down: 'M3.5 6L8 10.5 12.5 6',
  out: 'M6.5 3.5h-3v9h9v-3M9 2.8h4.2V7M13 3L7.5 8.5',
  folder: 'M2 4h4l1.5 1.8H14v6.7H2z', warn: 'M8 2.5l6 10.5H2zM8 6.5v3M8 11.2v.1',
  refresh: 'M13 8a5 5 0 1 1-1.5-3.6M13 2.5v2.8h-2.8', undo: 'M5.5 3L2.5 6l3 3M2.5 6H10a3.5 3.5 0 0 1 0 7H6',
  sound: 'M2.5 6v4H5l3.5 3V3L5 6zM11 5.8c1.2 1.2 1.2 3.2 0 4.4', mute: 'M2.5 6v4H5l3.5 3V3L5 6zM11 6.3l3 3.4M14 6.3l-3 3.4',
  full: 'M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10',
  image: 'M2 3h12v10H2zM2 11l3.5-3.5 3 3 2-2L14 12M10.5 6v.1', list: 'M2.5 4h11M2.5 8h11M2.5 12h11', board: 'M2.5 3h3v10h-3zM6.7 3h3v6h-3zM10.9 3h3v8h-3z',
  offline: 'M2 5.5a9 9 0 0 1 12 0M4.3 8.2a5.5 5.5 0 0 1 7.4 0M8 11.8v.1M2.5 13.5l11-11', keys: 'M2 4.5h12v7H2zM4.5 7v.1M8 7v.1M11.5 7v.1M5.5 9.2h5',
  mic: 'M8 2a2 2 0 0 1 2 2v3.5a2 2 0 0 1-4 0V4a2 2 0 0 1 2-2zM3.8 7.5a4.2 4.2 0 0 0 8.4 0M8 11.7V14', ask: 'M2.5 3h11v8H8l-3 2.5V11H2.5z', trash: 'M3 4.5h10M6 4.5V3h4v1.5M4.3 4.5l.6 8.5h6.2l.6-8.5',
};
export const Icon = ({ n, s = 16, fill }) => html`<svg class="ic" width=${s} height=${s} viewBox="0 0 16 16" fill=${fill ? 'currentColor' : 'none'} stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d=${ICONS[n]} /></svg>`;

/** kind: 'go' = the one thing to do next (accent), 'plain' = text only, default = quiet. */
export function Btn({ kind = '', icon, label, onClick, disabled, title, children, type = 'button', class: extra, ...rest }) {
  const [busy, setBusy] = useState(false);
  const click = async (e) => {
    const r = onClick?.(e);
    if (r?.then) { setBusy(true); try { await r; } catch (err) { oops(err); } finally { setBusy(false); } }
  };
  return html`<button type=${type} class=${cls('btn', kind, extra, !children && icon && 'sq')} disabled=${disabled || busy} aria-busy=${busy || undefined} title=${title || (!children && label) || undefined} aria-label=${label} onClick=${click} ...${rest}>${icon && html`<${Icon} n=${icon} />`}${children}</button>`;
}
export const Link = ({ to, children, class: c, ...rest }) => html`<a class=${c} href=${href(to)} ...${rest}>${children}</a>`;
export const Out = ({ to, children, class: c }) => html`<a class=${cls('out', c)} href=${to} target="_blank" rel="noopener">${children}<${Icon} n="out" s=${12} /></a>`;
export const Key = ({ k }) => html`<kbd>${k}</kbd>`;

/** Fixed-size picture box: the space is there before the picture is. */
export function Thumb({ src, w = 320, tall, dur, alt = '', eager, class: c }) {
  const url = thumb(src, w);
  const [bad, setBad] = useState(null);
  return html`<span class=${cls('thumb', tall && 'tall', c)}>${url && bad !== url
    ? html`<img src=${url} alt=${alt} loading=${eager ? 'eager' : 'lazy'} decoding="async" onError=${() => setBad(url)} />`
    : html`<${Icon} n=${tall ? 'shorts' : 'image'} s=${18} />`}${dur != null && html`<i class="dur">${clock(dur)}</i>`}</span>`;
}

export function Switch({ on, onChange, label, hint, disabled }) {
  const id = useRef('sw' + Math.random().toString(36).slice(2)).current;
  return html`<div class="switch"><button type="button" role="switch" id=${id} aria-checked=${!!on} aria-labelledby=${id + 'l'} aria-describedby=${hint ? id + 'h' : undefined} disabled=${disabled} onClick=${() => onChange(!on)}><i /></button>
    <label for=${id}><b id=${id + 'l'}>${label}</b>${hint && html`<small id=${id + 'h'}>${hint}</small>`}</label></div>`;
}
/** Small set of views; arrow keys move between them. */
export function Tabs({ items, value, onChange, label, class: c }) {
  const move = (e) => {
    const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const i = (items.findIndex((t) => t[0] === value) + d + items.length) % items.length;
    onChange(items[i][0]);
    e.currentTarget.children[i].focus();
  };
  return html`<div class=${cls('tabs', c)} role="tablist" aria-label=${label} onKeyDown=${move}>${items.map(([k, text, count]) => html`<button key=${k} type="button" role="tab" aria-selected=${k === value} tabindex=${k === value ? 0 : -1} onClick=${() => onChange(k)}>${text}${count != null && html`<span class="n">${count}</span>`}</button>`)}</div>`;
}

export const Empty = ({ title, children, action }) => html`<div class="empty"><h2>${title}</h2>${children && html`<p>${children}</p>`}${action}</div>`;
export const Problem = ({ error, retry }) => html`<div class="problem" role="alert"><${Icon} n="warn" /><span>${error.message || error}</span>${retry && html`<${Btn} onClick=${retry}>Try again<//>`}</div>`;
export const Bar = ({ v }) => html`<span class=${cls('bar', v == null && 'any')} role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow=${v == null ? undefined : Math.round(v * 100)}><i style=${v == null ? '' : `transform:scaleX(${v})`} /></span>`;

/** The 8 stages as one thin strip. */
export function Track({ steps, wide }) {
  if (!steps?.length) return null;
  const at = steps.find((s) => s.current);
  const done = steps.filter((s) => s.done).length;
  return html`<ol class=${cls('track', wide && 'wide')} aria-label=${`${done} of ${steps.length} steps done${at ? `, now: ${at.label}` : ''}`} title=${wide ? undefined : at?.label}>${steps.map((s) => html`<li key=${s.key} class=${cls(s.done && 'done', s.current && 'now')}><i />${wide && html`<span>${s.label}</span>`}</li>`)}</ol>`;
}

const pad = (n) => String(n).padStart(2, '0');
/** "9:30" or "21" as "09:30" / "21:00"; null when it isn't a time of day. */
export const hhmm = (t) => { const m = /^(\d{1,2})(?:[:.](\d\d))?$/.exec(t.trim()); return m && +m[1] < 24 && +(m[2] || 0) < 60 ? `${pad(m[1])}:${m[2] || '00'}` : null; };
export function Time({ value, onChange, label = 'Time', disabled }) {
  const [v, set] = useState(null);
  return html`<input class="time" inputmode="numeric" aria-label=${label} disabled=${disabled} value=${v ?? value} aria-invalid=${v != null && !hhmm(v)} onInput=${(e) => { set(e.target.value); const t = hhmm(e.target.value); if (t && e.target.value.length > 3) onChange(t); }} onBlur=${() => { const t = v != null && hhmm(v); if (t) onChange(t); set(null); }} />`;
}
/** Day list plus a 24 h time: the same in every web engine. `value` is local "YYYY-MM-DDTHH:MM" or "". */
export function When({ value, onChange, empty, label }) {
  const [d, t] = (value || '').split('T');
  const days = [];
  for (let i = 0; i < 60; i++) { const x = new Date(); x.setHours(12, 0, 0, 0); x.setDate(x.getDate() + i); days.push([`${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`, (i === 0 ? 'Today, ' : i === 1 ? 'Tomorrow, ' : '') + dayName(x)]); }
  if (d && !days.some((x) => x[0] === d)) days.unshift([d, dayName(toDate(d))]);
  return html`<span class="whenbox"><select aria-label=${label + ', day'} value=${d || ''} onChange=${(e) => onChange(e.target.value ? `${e.target.value}T${t || '22:30'}` : '')}>${(empty || !d) && html`<option value="">${empty || 'Pick a day'}</option>`}${days.map(([k, l]) => html`<option key=${k} value=${k}>${l}</option>`)}</select>
    ${d && html`<${Time} label=${label + ', time'} value=${t} onChange=${(x) => onChange(`${d}T${x}`)} />`}</span>`;
}

// ── Dialogs ────────────────────────────────────────────────────────────────
export function Dialog({ title, onClose, children, class: c, label }) {
  const ref = useRef(null);
  useEffect(() => {
    const d = ref.current, back = document.activeElement;
    d.showModal();
    (d.querySelector('[autofocus]') || d.querySelector('input,textarea,select') || d.querySelector('.btn.go') || d).focus();
    return () => { d.open && d.close(); back?.isConnected && back.focus?.(); };
  }, []);
  // Keep Tab inside: the browser would let it wander to the window's own controls
  const trap = (e) => {
    if (e.key !== 'Tab') return;
    const all = [...ref.current.querySelectorAll('button,a[href],input,textarea,select,[tabindex="0"]')].filter((x) => !x.disabled && x.tabIndex >= 0 && x.offsetParent !== null);
    if (!all.length) return e.preventDefault();
    const edge = e.shiftKey ? all[0] : all[all.length - 1];
    if (document.activeElement === edge || document.activeElement === ref.current) { e.preventDefault(); (e.shiftKey ? all[all.length - 1] : all[0]).focus(); }
  };
  return html`<dialog ref=${ref} class=${c} aria-label=${label || title} tabindex="-1" onKeyDown=${trap} onCancel=${(e) => { e.preventDefault(); onClose(); }} onMouseDown=${(e) => e.target === ref.current && onClose()}>
    <div class="dlg">${title && html`<header><h2>${title}</h2><${Btn} kind="plain" icon="x" label="Close" onClick=${onClose} /></header>`}${children}</div></dialog>`;
}
let ask = null;
/** Resolves true/false. `list` shows exactly what will happen. */
export const confirm = (o) => new Promise((done) => ask({ ...o, done }));
export function ConfirmHost() {
  const [q, setQ] = useState(null);
  ask = setQ;
  if (!q) return null;
  const end = (v) => { setQ(null); q.done(v); };
  return html`<${Dialog} title=${q.title} onClose=${() => end(false)}>
    ${q.body && html`<p class="say">${q.body}</p>`}
    ${q.list && html`<ul class="will">${q.list.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>`}
    <footer><${Btn} onClick=${() => end(false)}>${q.no || 'Cancel'}<//><${Btn} kind=${q.danger ? 'danger' : 'go'} autofocus onClick=${() => end(true)}>${q.yes || 'OK'}<//></footer><//>`;
}

export function Toasts({ subscribe }) {
  const [list, set] = useState([]);
  useEffect(() => subscribe((t) => {
    const key = Math.random();
    set((l) => [...l.slice(-2), { ...t, key }]);
    setTimeout(() => set((l) => l.filter((x) => x.key !== key)), t.level === 'error' ? 9000 : t.undo ? 7000 : 5000);
  }), []);
  const drop = (t) => set((l) => l.filter((x) => x !== t));
  return html`<div class="toasts" role="status" aria-live="polite">${list.map((t) => html`<div key=${t.key} class=${cls('toast', t.level)}>
    <div><b>${t.title}</b>${t.body && html`<p>${t.body}</p>`}</div>
    ${t.undo && html`<${Btn} kind="plain" onClick=${() => { drop(t); return t.undo(); }}>Undo<//>`}
    ${t.route && html`<a class="btn plain" href=${href(t.route)} onClick=${() => drop(t)}>Open</a>`}
    <${Btn} kind="plain" icon="x" label="Dismiss" onClick=${() => drop(t)} /></div>`)}</div>`;
}

// ── Doing things ───────────────────────────────────────────────────────────
export async function startJob(spec, quiet) {
  const r = await api('POST', '/api/jobs', spec);
  const job = r?.job || r;
  if (!quiet) toast(job?.status === 'waiting_pc' ? 'Waiting for the PC' : 'Started', job?.title || spec.title || '', 'info', { route: job?.id ? `/jobs/${job.id}` : '/jobs' });
  load('/api/state');
  return job;
}
/** Run an Attention or Project action. */
export async function run(action, item) {
  if (action.type === 'open') return go(action.route);
  if (action.type === 'job') {
    if (action.spec?.argv?.includes('publish') || action.spec?.argv?.includes('post')) {
      if (!await confirm({ title: `${action.label}?`, body: 'This goes public on your channel or accounts.', list: item?.title ? [item.title, item.detail].filter(Boolean) : null, yes: action.label })) return;
    }
    return startJob(action.spec);
  }
  if (action.type === 'call') {
    if (/^\/api\/announcements\//.test(action.path) && action.body?.action === 'send') {
      if (!await confirm({ title: `${action.label}?`, body: item?.title, list: item?.detail ? [item.detail] : null, yes: action.label })) return;
    }
    await api(action.method, action.path, action.body);
    load('/api/state');
  }
}
export const openOn = (id, what) => api('POST', `${projectPath(id)}/open`, { what }).catch(oops);

export function NewVideo({ onClose, idea }) {
  const [name, setName] = useState(idea ? idea.idea.replace(/[\\/:*?"<>|]/g, '').slice(0, 80).trim() : '');
  const [err, setErr] = useState('');
  const save = async (e) => {
    e.preventDefault();
    if (!name.trim()) return setErr('Give it a name first.');
    try {
      const r = await api('POST', '/api/projects', { name: name.trim(), idea_id: idea?.id });
      load('/api/projects');
      onClose();
      go(videoRoute(r?.id || r?.project?.id || name.trim(), 'outline'));
    } catch (x) { setErr(x.message); }
  };
  return html`<${Dialog} title="New video" onClose=${onClose}><form onSubmit=${save}>
    <label class="field"><span>Name</span><input autofocus value=${name} maxlength="120" onInput=${(e) => { setName(e.target.value); setErr(''); }} aria-invalid=${!!err} /></label>
    <p class=${err ? 'err' : 'hint'}>${err || (idea ? 'Makes the project folder and puts the idea into the outline as notes.' : 'Makes the project folder with an empty outline. You can change the title later.')}</p>
    <footer><${Btn} onClick=${onClose}>Cancel<//><${Btn} kind="go" type="submit">Create video<//></footer></form><//>`;
}
/** Long lists: draw a screenful, add more as the end comes near. */
export function useMore(total, step = 60) {
  const [n, set] = useState(step);
  const [end, setEnd] = useState(null); // the mark itself, as it may show up later than the hook
  useEffect(() => {
    if (!end) return;
    const io = new IntersectionObserver((x) => x.some((y) => y.isIntersecting) && set((v) => v + step), { rootMargin: '800px' });
    io.observe(end);
    return () => io.disconnect();
  }, [n, end]);
  return [n, n < total ? html`<div ref=${setEnd} class="more" />` : null, () => set(step)];
}
