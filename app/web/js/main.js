// The shell: rail, routes, banners, global keys.
import { html, render, useState, useEffect, useRef, useData, useKeys, readRoute, go, on, connect, cls, ago, load, api, toast } from './lib.js';
import { Icon, Btn, Link, Key, Bar, ConfirmHost, Toasts, NewVideo, Problem, Dialog } from './ui.js';
import Today from './today.js';

const NAV = [['today', 'Today', 't'], ['videos', 'Videos', 'v'], ['shorts', 'Shorts', 's'], ['ideas', 'Ideas', 'i'], ['channel', 'Channel', 'c'], ['jobs', 'Jobs', 'j'], ['commands', 'All commands', 'a'], ['settings', 'Settings', 'e']];
const loaded = { today: Today };
const LAZY = {
  videos: () => import('./videos.js'), video: () => import('./project.js'), shorts: () => import('./shorts.js'), ideas: () => import('./ideas.js'),
  channel: () => import('./channel.js'), jobs: () => import('./jobs.js'), commands: () => import('./commands.js'), settings: () => import('./settings.js'), palette: () => import('./palette.js'),
};
function useModule(name) {
  const [, bump] = useState(0);
  const [err, setErr] = useState(null);
  useEffect(() => {
    setErr(null);
    if (name && !loaded[name]) LAZY[name]?.().then((m) => { loaded[name] = m.default; bump((n) => n + 1); }, setErr);
  }, [name]);
  return [loaded[name], err];
}

function App() {
  const [route, setRoute] = useState(readRoute);
  const [link, setLink] = useState(true);
  const [over, setOver] = useState(null); // 'palette' | 'keys' | 'new'
  const { data: st, error } = useData('/api/state');
  const main = useRef(null);
  const g = useRef(0);

  useEffect(() => {
    const f = () => setRoute(readRoute());
    addEventListener('hashchange', f);
    let t;
    const off = on('link', (up) => { clearTimeout(t); if (up) setLink(true); else t = setTimeout(() => setLink(false), 2500); });
    connect();
    return () => { removeEventListener('hashchange', f); off(); };
  }, []);
  const name = route[0] === 'video' || LAZY[route[0]] || loaded[route[0]] ? route[0] : 'today';
  const page = name + (name === 'video' ? '/' + route[1] : '');
  useEffect(() => { main.current?.scrollTo(0, 0); }, [page]);
  useEffect(() => { document.title = (NAV.find((n) => n[0] === name)?.[1] || route[1] || 'Phantom') + (name === 'today' && st?.counts?.today ? ` (${st.counts.today})` : ''); }, [page, st?.counts?.today]);

  const jump = (e) => { // g, then a letter within a second
    if (Date.now() - g.current > 1000) return false;
    g.current = 0;
    const to = NAV.find((n) => n[2] === e.key.toLowerCase());
    if (!to) return false;
    go('/' + to[0]);
  };
  // This handler has to win over a screen's own letters while a g is pending
  useEffect(() => {
    const f = (e) => { if (g.current && !e.ctrlKey && !e.metaKey && !e.altKey && !document.querySelector('dialog[open]') && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && jump(e) !== false) { e.preventDefault(); e.stopPropagation(); } };
    addEventListener('keydown', f, true);
    return () => removeEventListener('keydown', f, true);
  }, []);
  useKeys({ 'ctrl+k': () => setOver((o) => (o === 'palette' ? null : 'palette')), '?': () => setOver('keys'), g: () => { g.current = Date.now(); }, '/': () => { const f = main.current?.querySelector('input[type=search]'); if (!f) return false; f.focus(); } });

  const [Screen, broken] = useModule(name);
  const [Palette] = useModule(over === 'palette' ? 'palette' : null);
  const m = st?.machine, peer = m?.peer;
  const away = m?.role === 'laptop' && peer && !peer.online;
  const running = (st?.jobs || []).filter((j) => j.status === 'running');
  const asks = (st?.jobs || []).filter((j) => j.status === 'needs_answer').length;

  const box = m && (m.demo ? ['Demo data', 'nothing here is real'] : [m.name, peer ? (peer.syncing ? 'syncing' : `${peer.name} ${peer.online ? 'connected' : 'offline'}`) : m.role === 'pc' ? 'this PC' : 'this laptop']);
  const dest = ([k, label, key]) => {
    const here = k === name || (k === 'videos' && name === 'video');
    return html`<${Link} key=${k} to=${'/' + k} class="nav" aria-current=${here ? 'page' : undefined} title=${`${label} (G ${key.toUpperCase()})`}>
      <i><${Icon} n=${k} s=${24} fill=${here} /></i><span>${label}</span>${!!st?.counts?.[k] && html`<b class=${k === 'jobs' && asks ? 'hot' : ''}>${st.counts[k]}</b>`}<//>`;
  };

  return html`<div class="shell">
    <a class="skip" href="#main" onClick=${(e) => { e.preventDefault(); main.current.focus(); }}>Skip to content</a>
    <nav class="side" aria-label="Main">
      <button type="button" class="fab" title="New video" aria-label="New video" onClick=${() => setOver('new')}><${Icon} n="newvideo" s=${28} fill /><span aria-hidden="true">New video</span></button>
      ${NAV.slice(0, 6).map(dest)}
      <div class="foot">
        ${name !== 'today' && html`<button type="button" class="nav" title="Go to anything (Ctrl K)" onClick=${() => setOver('palette')}><i><${Icon} n="search" s=${24} /></i><span>Go to anything</span></button>`}
        ${NAV.slice(6).map(dest)}
        ${running.slice(0, 2).map((j) => html`<${Link} key=${j.id} to=${'/jobs/' + j.id} class="mini" title=${j.title}><span>${j.title}</span><${Bar} v=${j.progress} /><//>`)}
        ${m && html`<${Link} to="/settings" class="machine" title=${`${box[0]}, ${box[1]}`}><i class=${cls('dot', away ? 'off' : 'on')} /><span>${box[0]}<small>${box[1]}</small></span><//>`}
      </div>
    </nav>
    <main id="main" ref=${main} tabindex="-1">
      ${!link && html`<div class="strip bad" role="alert"><${Icon} n="offline" /><p><b>Lost the engine.</b> This is the last data it sent. Reconnecting on its own.</p></div>`}
      ${away && link && html`<${Away} peer=${peer} jobs=${st.jobs} />`}
      ${broken ? html`<${Problem} error="This screen didn't load." retry=${() => location.reload()} />`
        : error && !st ? html`<${Problem} error=${error} retry=${() => load('/api/state')} />`
        : Screen ? html`<${Screen} key=${page} route=${route} state=${st} newVideo=${() => setOver('new')} find=${() => setOver('palette')} />` : null}
    </main>
    ${over === 'palette' && Palette && html`<${Palette} nav=${NAV} close=${() => setOver(null)} open=${setOver} />`}
    ${over === 'keys' && html`<${Keys} close=${() => setOver(null)} />`}
    ${over === 'new' && html`<${NewVideo} onClose=${() => setOver(null)} />`}
    <${ConfirmHost} /><${Toasts} subscribe=${(f) => on('toast', f)} /></div>`;
}

function Away({ peer, jobs }) {
  const waits = (jobs || []).filter((j) => j.status === 'waiting_pc').length;
  const look = () => api('POST', '/api/refresh', { what: 'sync' }).then(() => toast('Looking for ' + peer.name), (e) => toast(e.message, '', 'error'));
  return html`<div class="strip" role="status"><${Icon} n="offline" /><p><b>${peer.name} is offline</b>, last seen ${ago(peer.last_seen)}. Outlines, titles, ideas and Shorts picks still save here. Processing and rendering ${waits ? `wait for it (${waits} waiting)` : 'wait for it'}.</p><${Btn} onClick=${look}>Check now<//></div>`;
}

const SHEET = [
  ['Anywhere', [['Ctrl K', 'Go to anything'], ['?', 'This list'], ['/', 'Search on this screen'], ['Esc', 'Close or leave']]],
  ['Go to', NAV.map(([, label, k]) => ['g ' + k, label])],
  ['Player', [['Space', 'Play or pause'], ['← →', 'Back or forward 5 s'], [', .', 'One frame'], ['n p', 'Next or previous mark'], ['I O', 'Start or end a cut (Cuts)']]],
  ['Shorts', [['S', 'Select or approve'], ['D', 'Discard or reject'], ['J K', 'Next or previous'], ['E', 'Edit the title'], ['Z', 'Undo']]],
  ['Ideas', [['Y N M', 'Yes, no, maybe'], ['R', 'Add a reason'], ['J K', 'Next or previous'], ['Z', 'Undo']]],
];
const Keys = ({ close }) => html`<${Dialog} title="Keyboard shortcuts" onClose=${close} class="wide"><div class="sheet">${SHEET.map(([t, rows]) => html`<section key=${t}><h3>${t}</h3><dl>${rows.map(([k, d]) => html`<div key=${k}><dt>${k.split(' ').map((x) => html`<${Key} k=${x} />`)}</dt><dd>${d}</dd></div>`)}</dl></section>`)}</div><//>`;

render(html`<${App} />`, document.getElementById('app'));
