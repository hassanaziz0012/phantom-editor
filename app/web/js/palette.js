// Ctrl+K: any video, screen or action.
import { html, useState, useRef, useEffect, useMemo, useData, go, videoRoute, oops, api, toast, cls } from './lib.js';
import { Dialog, Icon, Key, Thumb } from './ui.js';

const refresh = (what, label) => () => api('POST', '/api/refresh', { what }).then(() => toast(label), oops);
export default function Palette({ nav, close, open }) {
  const { data } = useData('/api/projects');
  const [q, setQ] = useState('');
  const [at, setAt] = useState(0);
  const list = useRef(null);
  const all = useMemo(() => [
    ...nav.map(([k, label, key]) => ({ icon: k, text: label, kind: 'Screen', keys: ['G', key.toUpperCase()], act: () => go('/' + k) })),
    { icon: 'plus', text: 'New video', kind: 'Action', act: () => open('new') },
    { icon: 'shorts', text: 'Approve rendered Shorts', kind: 'Action', act: () => go('/shorts/approve') },
    { icon: 'refresh', text: 'Refresh channel numbers', kind: 'Action', act: refresh('channel', 'Refreshing channel numbers') },
    { icon: 'refresh', text: 'Refresh ideas and Shorts', kind: 'Action', act: refresh('sheets', 'Refreshing ideas and Shorts') },
    { icon: 'keys', text: 'Keyboard shortcuts', kind: 'Action', keys: ['?'], act: () => open('keys') },
    ...(data?.projects || []).map((p) => ({ thumb: p.thumb, video: 1, text: p.title || p.name, also: p.name, kind: p.stage_name, act: () => go(videoRoute(p.id)) })),
  ], [data]);
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const hits = all.map((x) => { const t = `${x.text} ${x.also || ''}`.toLowerCase(); return words.every((w) => t.includes(w)) ? { x, s: words.length && t.startsWith(words[0]) ? 0 : words.length && t.includes(' ' + words[0]) ? 1 : 2 } : null; })
    .filter(Boolean).sort((a, b) => a.s - b.s).slice(0, 40).map((r) => r.x);
  const i = Math.min(at, hits.length - 1);
  useEffect(() => { list.current?.children[i]?.scrollIntoView({ block: 'nearest' }); }, [i]);
  const pick = (x) => { close(); x?.act(); };
  const keys = (e) => {
    const d = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0;
    if (d) { e.preventDefault(); setAt((i + d + hits.length) % hits.length); }
    else if (e.key === 'Enter') { e.preventDefault(); pick(hits[i]); }
    else if (e.key === 'k' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); e.stopPropagation(); close(); }
  };
  return html`<${Dialog} label="Go to anything" onClose=${close} class="palette"><div onKeyDown=${keys}>
    <div class="q"><${Icon} n="search" /><input autofocus placeholder="Go to a video, screen or action" value=${q} role="combobox" aria-expanded="true" aria-controls="hits" aria-activedescendant=${hits.length ? 'hit' + i : undefined} aria-label="Search" onInput=${(e) => { setQ(e.target.value); setAt(0); }} /></div>
    <ul id="hits" role="listbox" ref=${list}>${hits.map((x, n) => html`<li key=${x.kind + x.text + (x.also || '')} id=${'hit' + n} role="option" aria-selected=${n === i} class=${cls(n === i && 'on')} onMouseMove=${() => n !== i && setAt(n)} onClick=${() => pick(x)}>
      ${x.video ? html`<${Thumb} src=${x.thumb} w=${120} />` : html`<span class="pic"><${Icon} n=${x.icon} /></span>`}<span class="t">${x.text}</span><small>${x.kind}${x.keys?.map((k) => html`<${Key} k=${k} />`)}</small></li>`)}
      ${!hits.length && html`<li class="none">Nothing matches "${q}".</li>`}</ul></div><//>`;
}
