// Shared pieces: icons, buttons, dialogs, thumbnails, actions.
import { html, useState, useEffect, useLayoutEffect, useRef, cls, api, go, href, toast, oops, thumb, projectPath, videoRoute, clock, toDate, dayName, load } from './lib.js';
import { ICONS } from './icons.js';

/** Material Symbols: 20 in buttons and rows, 24 in the rail. `fill` for the selected or loud version. */
export const Icon = ({ n, s = 20, fill }) => html`<svg class="ic" width=${s} height=${s} viewBox="0 -960 960 960" fill="currentColor" aria-hidden="true"><path d=${(fill && ICONS[n][1]) || ICONS[n][0]} /></svg>`;

/** kind: 'go' = the one thing to do next (accent), 'plain' = text only, default = quiet. */
export function Btn({ kind = '', icon, label, onClick, disabled, title, children, type = 'button', class: extra, ...rest }) {
  const [busy, setBusy] = useState(false);
  const click = async (e) => {
    const r = onClick?.(e);
    if (r?.then) { setBusy(true); try { await r; } catch (err) { oops(err); } finally { setBusy(false); } }
  };
  return html`<button type=${type} class=${cls('btn', kind, extra, !children && icon && 'sq')} disabled=${disabled || busy} aria-busy=${busy || undefined} title=${title || (!children && label) || undefined} aria-label=${label} onClick=${click} ...${rest}>${icon && html`<${Icon} n=${icon} />`}${children}</button>`;
}
/** One button, plus an arrow that opens a menu with the other actions. items: [[label, onClick]] */
export function Split({ items, children, ...rest }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null), arrow = useRef(null);
  const close = (back) => { setOpen(false); if (back) arrow.current?.focus(); };
  useEffect(() => {
    if (!open) return;
    box.current.querySelector('[role=menuitem]').focus();
    const out = (e) => box.current && !box.current.contains(e.target) && close();
    addEventListener('pointerdown', out);
    return () => removeEventListener('pointerdown', out);
  }, [open]);
  const keys = (e) => {
    if (e.key === 'Tab') return close();
    const all = [...e.currentTarget.children], at = all.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1 + all.length, Home: 0, End: all.length - 1 }[e.key];
    if (e.key !== 'Escape' && to == null) return;
    e.preventDefault();
    e.key === 'Escape' ? close(true) : all[to % all.length].focus();
  };
  if (!items?.length) return html`<${Btn} ...${rest}>${children}<//>`;
  return html`<span class="splitbtn" ref=${box}><${Btn} ...${rest}>${children}<//>
    <button type="button" ref=${arrow} class=${cls('btn sq', rest.kind, rest.class)} title=${open ? undefined : 'More actions'} aria-label="More actions" aria-haspopup="menu" aria-expanded=${open} onClick=${() => setOpen(!open)}><${Icon} n="down" /></button>
    ${open && html`<div class="menu" role="menu" onKeyDown=${keys}>${items.map(([label, act]) => html`<button key=${label} type="button" role="menuitem" tabindex="-1" onClick=${() => { close(true); act(); }}>${label}</button>`)}</div>`}</span>`;
}
export const Link = ({ to, children, class: c, ...rest }) => html`<a class=${c} href=${href(to)} ...${rest}>${children}</a>`;
export const Out = ({ to, children, class: c }) => html`<a class=${cls('out', c)} href=${to} target="_blank" rel="noopener">${children}<${Icon} n="out" s=${16} /></a>`;
export const Key = ({ k }) => html`<kbd>${k}</kbd>`;

/** Fixed-size picture box: the space is there before the picture is. */
export function Thumb({ src, w = 320, tall, dur, alt = '', eager, class: c }) {
  const url = thumb(src, w);
  const [bad, setBad] = useState(null);
  return html`<span class=${cls('thumb', tall && 'tall', c)}>${url && bad !== url
    ? html`<img src=${url} alt=${alt} loading=${eager ? 'eager' : 'lazy'} decoding="async" onError=${() => setBad(url)} />`
    : html`<${Icon} n=${tall ? 'shorts' : 'image'} />`}${dur != null && html`<i class="dur">${clock(dur)}</i>`}</span>`;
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

export const Empty = ({ title, children, action, icon }) => html`<div class="empty">${icon && html`<span class="tile-ic"><${Icon} n=${icon} s=${24} fill /></span>`}<h2>${title}</h2>${children && html`<p>${children}</p>`}${action}</div>`;
export const Problem = ({ error, retry }) => html`<div class="problem" role="alert"><${Icon} n="warn" /><span>${error.message || error}</span>${retry && html`<${Btn} onClick=${retry}>Try again<//>`}</div>`;
export const Bar = ({ v }) => html`<span class=${cls('bar', v == null && 'any')} role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow=${v == null ? undefined : Math.round(v * 100)}><i style=${v == null ? '' : `transform:scaleX(${v})`} /></span>`;

/** Job progress as a wavy line, for Today and the open job. Drawn to the width it gets; it stands still, so it costs nothing. */
export function Wave({ v }) {
  const box = useRef(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => { const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width))); ro.observe(box.current); return () => ro.disconnect(); }, []);
  const end = v > 0 ? Math.max(4, Math.min(w - 2, w * v)) : 0;
  let d = '';
  for (let x = 2; x <= end; x += 2) d += `${d ? 'L' : 'M'}${x} ${(8 - 5 * Math.sin((x - 2) / 4.8)).toFixed(1)}`;
  return html`<span class="wave" ref=${box} role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow=${Math.round((v ?? 0) * 100)}>${w > 0 && html`<svg width=${w} height="16" aria-hidden="true">${end + 10 < w && html`<path class="rest" d=${`M${end ? end + 8 : 2} 8H${w - 2}`} />`}<path d=${d} /></svg>`}</span>`;
}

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
