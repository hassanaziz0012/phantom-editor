// The Shorts desk: pick candidates, then approve what was rendered.
import { html, useState, useEffect, useRef, useMemo, useData, useKeys, api, load, patch, go, toast, oops, clock, plural, videoRoute, cls } from './lib.js';
import { Btn, Link, Icon, Tabs, Key, Dialog, startJob, Problem, Empty } from './ui.js';
import { useIdleVideo } from './player.js';

const MODES = {
  pick: { yes: ['Selected', 'Select'], no: ['Discarded', 'Discard'], field: 'decision', open: (c) => !c.decision && (!c.status || c.status === 'Candidate') },
  approve: { yes: ['Approved', 'Approve'], no: ['Rejected', 'Reject'], field: 'status', open: (c) => c.status === 'Rendered' && c.decision !== 'Discarded' },
};
const key = (c) => `${c.project}/${c.id}`;
const SCORES = [['hook', 'Hook'], ['alone', 'Stands alone'], ['payoff', 'Payoff'], ['pull', 'Pull']];
let wantsPlay = false; // once he starts one, the next ones start on their own

function Short({ clip, control }) {
  const v = useRef(null), bar = useRef(null), lab = useRef(null);
  const [playing, setPlaying] = useState(false);
  const [bad, setBad] = useState(false);
  const [wide, setWide] = useState(false);
  const own = !!clip.media, src = clip.media || clip.source_media;
  const [dur, setDur] = useState(0);
  const segs = useMemo(() => (own ? [{ start: 0, end: dur || clip.duration || 0 }] : clip.segments?.length ? clip.segments : [{ start: 0, end: clip.duration || 0 }]), [clip, dur]);
  const total = segs.reduce((a, s) => a + s.end - s.start, 0);
  const i = useRef(0);
  useIdleVideo(v);
  const pos = () => segs.slice(0, i.current).reduce((a, s) => a + s.end - s.start, 0) + Math.max(0, (v.current?.currentTime || 0) - segs[i.current].start);
  const paint = () => { if (!bar.current || !v.current) return; const t = Math.min(total, pos()); bar.current.style.transform = `scaleX(${total ? t / total : 0})`; lab.current.textContent = clock(t); };
  const to = (n) => { i.current = n; v.current.currentTime = segs[n].start; };
  const step = () => { // jump from one source range to the next, so it plays like the finished Short
    const x = v.current;
    if (!own && x && !x.seeking && x.currentTime >= segs[i.current].end - 0.03) { if (i.current < segs.length - 1) to(i.current + 1); else { x.pause(); to(0); } }
    paint();
  };
  useEffect(() => { if (!playing) return paint(); let id = requestAnimationFrame(function f() { step(); id = requestAnimationFrame(f); }); return () => cancelAnimationFrame(id); }, [playing, segs]);
  const toggle = () => { const x = v.current; if (!x) return; if (x.paused) { wantsPlay = true; x.play().catch(() => {}); } else { wantsPlay = false; x.pause(); } };
  const seek = (t) => { t = Math.max(0, Math.min(t, total - 0.1)); let n = 0; while (n < segs.length - 1 && t > segs[n].end - segs[n].start) t -= segs[n].end - segs[n].start, n++; i.current = n; v.current.currentTime = segs[n].start + t; };
  control.current = { toggle, back: () => seek(pos() - 3), fwd: () => seek(pos() + 3) };
  if (!src) return html`<div class="phone none"><p>${own ? '' : 'The video for this Short is on the PC.'}</p></div>`;
  return html`<div class="phonebox"><div class=${cls('phone', wide && 'wide')} onClick=${toggle}>
      <video ref=${v} src=${src} preload="auto" playsinline onLoadedMetadata=${(e) => { setDur(e.target.duration); if (!own) to(0); if (wantsPlay && !document.hidden) e.target.play().catch(() => {}); }} onPlay=${() => setPlaying(true)} onPause=${() => setPlaying(false)} onSeeked=${paint} onError=${(e) => e.target.getAttribute('src') && setBad(true)} />
      ${bad ? html`<div class="cant"><b>Can't play this here</b></div>` : !playing && html`<span class="big"><${Icon} n="play" s=${36} fill /></span>`}</div>
    <div class="prail" onPointerDown=${(e) => { const r = e.currentTarget.getBoundingClientRect(); seek(((e.clientX - r.left) / r.width) * total); }}><i ref=${bar} />${!own && segs.slice(1).map((s, n) => html`<u key=${n} style=${`left:${(segs.slice(0, n + 1).reduce((a, x) => a + x.end - x.start, 0) / total) * 100}%`} />`)}</div>
    <div class="pmeta"><span><b ref=${lab}>0:00</b> / ${clock(total)}</span>${own ? '' : html`<button type="button" class="textbtn" aria-pressed=${wide} onClick=${() => setWide(!wide)}>${wide ? 'Crop to 9:16' : 'Show full frame'}</button>`}</div></div>`;
}

function Title({ clip, edit, setEdit, save }) {
  const [v, set] = useState(clip.title || '');
  if (!edit) return html`<h2 class="stitle"><button type="button" title="Edit the title" onClick=${() => setEdit(true)}>${clip.title || 'No title yet'}</button></h2>`;
  const done = () => { setEdit(false); if (v.trim() && v.trim() !== clip.title) save(v.trim()); };
  return html`<form onSubmit=${(e) => { e.preventDefault(); done(); }}><textarea class="stitle" rows="2" aria-label="Title" ref=${(x) => x && x !== document.activeElement && !x.seen && (x.seen = 1, x.focus())} value=${v} onInput=${(e) => set(e.target.value.replace(/\n/g, ''))} onKeyDown=${(e) => { if (e.key === 'Enter') { e.preventDefault(); done(); } if (e.key === 'Escape') { e.stopPropagation(); setEdit(false); } }} onBlur=${done} /><small class=${cls('hint', v.length > 100 && 'err')}>${v.length}/100, Enter saves</small></form>`;
}

function Batch({ kind, clips, close }) {
  const by = Object.entries(clips.reduce((a, c) => ((a[c.project] ||= []).push(c), a), {}));
  const [broll, setBroll] = useState(false);
  const post = kind === 'post';
  const start = async () => {
    if (post) await startJob({ type: 'command', argv: ['shorts', 'post', 'yt', ...by.map(([p]) => p)], title: `Schedule ${plural(clips.length, 'Short')} on YouTube` });
    else for (const [project] of by) await startJob(broll ? { type: 'claude', task: 'shorts_broll', project, title: `Render Shorts with B-roll: ${project}` } : { type: 'command', argv: ['shorts', 'make', project, '--selected'], project, title: `Render Shorts: ${project}` });
    close();
  };
  return html`<${Dialog} title=${post ? `Schedule ${plural(clips.length, 'Short')} on YouTube` : `Render ${plural(clips.length, 'Short')}`} onClose=${close}>
    <p class="say">${post ? 'These upload now as private and go public one a day, in the next free slots.' : 'These get rendered on the PC. They come back here to approve.'}</p>
    <div class="willbox">${by.map(([p, cs]) => html`<section key=${p}><h3>${p}</h3><ul class="will">${cs.map((c) => html`<li key=${c.id}>${c.title || c.hook_line}<small>${clock(c.duration)}</small></li>`)}</ul></section>`)}</div>
    ${!post && html`<label class="check"><input type="checkbox" checked=${broll} onChange=${(e) => setBroll(e.target.checked)} />Let Claude add B-roll (takes longer)</label>`}
    <footer><${Btn} onClick=${close}>Cancel<//><${Btn} kind="go" autofocus onClick=${start}>${post ? `Upload and schedule ${clips.length}` : 'Start rendering'}<//></footer><//>`;
}

export default function Shorts({ route: [, m, focus] }) {
  const mode = m === 'approve' ? 'approve' : 'pick', M = MODES[mode];
  const { data, error, reload } = useData('/api/shorts');
  const [seen, setSeen] = useState([]);  // decided since this list was opened: they stay in place, so it doesn't jump
  const [at, setAt] = useState(focus || null);
  const [edit, setEdit] = useState(false);
  const [batch, setBatch] = useState(null);
  const undo = useRef([]);
  const ctl = useRef(null), queue = useRef(null);
  const clips = data?.clips || [];
  useEffect(() => { setSeen([]); setAt(focus || null); setEdit(false); }, [mode]);
  const list = useMemo(() => {
    const l = clips.filter((c) => M.open(c) || seen.includes(key(c)));
    const best = {};
    l.forEach((c) => { best[c.project] = Math.max(best[c.project] || 0, c.score || 0); });
    return l.sort((a, b) => best[b.project] - best[a.project] || a.project.localeCompare(b.project) || (a.rank ?? 99) - (b.rank ?? 99));
  }, [data, seen, mode]);
  const left = list.filter(M.open);
  const cur = list.find((c) => key(c) === at || c.id === at) || left[0] || null;
  const picked = clips.filter((c) => c.decision === 'Selected' && (!c.status || c.status === 'Candidate'));
  const approved = clips.filter((c) => c.status === 'Approved');
  useEffect(() => { queue.current?.querySelector('[aria-current=true]')?.scrollIntoView({ block: 'nearest' }); }, [cur && key(cur)]);

  const send = (c, change) => {
    const before = Object.fromEntries(Object.keys(change).map((k) => [k, c[k] ?? '']));
    const put = (x) => patch('/api/shorts', (d) => ({ ...d, clips: d.clips.map((y) => (key(y) === key(c) ? { ...y, ...x } : y)) }));
    put(change);
    api('PATCH', `/api/shorts/${encodeURIComponent(c.project)}/${encodeURIComponent(c.id)}`, change).then(() => load('/api/state'), (e) => { put(before); oops(e); });
    return before;
  };
  const decide = (yes) => {
    if (!cur) return;
    const n = list.indexOf(cur), rest = [...list.slice(n + 1), ...list.slice(0, n)].find(M.open);
    setSeen((s) => (s.includes(key(cur)) ? s : [...s, key(cur)]));
    undo.current.push({ clip: cur, before: send(cur, { [M.field]: (yes ? M.yes : M.no)[0] }) });
    setEdit(false);
    setAt(rest ? key(rest) : key(cur));
  };
  const back = () => {
    const u = undo.current.pop();
    if (!u) return toast('Nothing to undo');
    // A rendered clip can only be put back as undecided; the engine takes that as an empty value
    send({ ...u.clip, ...Object.fromEntries(Object.keys(u.before).map((k) => [k, clips.find((c) => key(c) === key(u.clip))?.[k]])) }, u.before);
    setAt(key(u.clip));
  };
  const move = (d) => { const n = list.indexOf(cur) + d; if (list[n]) { setAt(key(list[n])); setEdit(false); } };
  useKeys({ s: () => decide(true), a: () => decide(true), d: () => decide(false), x: () => decide(false), j: () => move(1), k: () => move(-1), ArrowDown: () => move(1), ArrowUp: () => move(-1), ' ': () => ctl.current?.toggle(), ArrowLeft: () => ctl.current?.back(), ArrowRight: () => ctl.current?.fwd(), z: back, 'ctrl+z': back, e: () => cur && setEdit(true) });

  if (error && !data) return html`<div class="page"><${Problem} error=${error} retry=${reload} /></div>`;
  const state = cur && !M.open(cur) ? cur[M.field] : '';
  let last = '';
  return html`<div class="page desk shorts"><header class="top"><h1>Shorts</h1>
      <${Tabs} class="seg" label="Step" value=${mode} onChange=${(k) => go('/shorts/' + k)} items=${[['pick', 'Pick', clips.filter(MODES.pick.open).length], ['approve', 'Approve', clips.filter(MODES.approve.open).length]]} />
      <span class="grow" />${data?.pending_writes > 0 && html`<small class="dim">Saving ${data.pending_writes} to the sheet</small>`}
      ${mode === 'pick' && picked.length > 0 && html`<${Btn} kind=${!left.length ? 'go' : ''} onClick=${() => setBatch('make')}>Render selected (${picked.length})<//>`}
      ${mode === 'approve' && approved.length > 0 && html`<${Btn} kind=${!left.length ? 'go' : ''} onClick=${() => setBatch('post')}>Schedule approved (${approved.length})<//>`}</header>
    ${data?.error && html`<${Problem} error=${data.error} />`}
    ${!data ? null : !list.length ? html`<${Empty} icon="shorts" title=${mode === 'pick' ? 'Nothing to pick' : 'Nothing to approve'} action=${mode === 'pick' ? html`<${Link} class="btn" to="/shorts/approve">See rendered Shorts<//>` : html`<${Link} class="btn" to="/shorts/pick">Pick more Shorts<//>`}>${mode === 'pick' ? 'New candidates show up here after a video is planned for Shorts.' : 'Rendered Shorts land here to watch before they go out.'}<//>`
    : html`<div class="bench">
      <ol class="queue" ref=${queue} aria-label="Queue">${list.map((c) => { const head = c.project !== last; last = c.project; const v = !M.open(c) && c[M.field]; return html`${head && html`<li class="qh" key=${'h' + c.project}>${c.project}</li>`}<li key=${key(c)}><button type="button" aria-current=${c === cur} class=${cls('item hov', v && 'decided')} onClick=${() => { setAt(key(c)); setEdit(false); }}><span class="t">${c.title || c.hook_line}</span><small>${v ? html`<em class=${v === M.yes[0] ? 'yes' : 'no'}>${v}</em>` : html`<b>${c.score ?? '–'}</b> ${clock(c.duration)}`}</small></button></li>`; })}</ol>
      <section class="stage" aria-label="Player">${cur && html`<${Short} key=${key(cur)} clip=${cur} control=${ctl} />
        <div class="decide"><${Btn} class=${cls(state === M.no[0] && 'was')} onClick=${() => decide(false)}>${M.no[1]} <${Key} k="D" /><//><${Btn} kind=${left.length ? 'go' : ''} class=${cls(state === M.yes[0] && 'was')} onClick=${() => decide(true)}>${M.yes[1]} <${Key} k="S" /><//></div>
        <div class="row mini"><${Btn} kind="plain" icon="undo" onClick=${back}>Undo<//><small class="dim">${left.length ? `${left.length} to go` : 'All decided'}</small></div>`}</section>
      ${cur && html`<aside class="why"><${Title} key=${key(cur) + cur.title} clip=${cur} edit=${edit} setEdit=${setEdit} save=${(title) => { undo.current.push({ clip: cur, before: send(cur, { title }) }); }} />
        ${cur.hook_line && cur.hook_line !== cur.title && html`<p class="hook">"${cur.hook_line}"</p>`}
        ${cur.problem && html`<${Problem} error=${'Not approved. The check found: ' + cur.problem} />`}
        <dl class="scores"><div class="sum"><dt>Score</dt><dd>${cur.score ?? '–'}</dd><span>${cur.verdict}</span></div>${SCORES.map(([k, l]) => cur.scores?.[k] != null && html`<div key=${k}><dt>${l}</dt><u><i style=${`transform:scaleX(${Math.min(1, cur.scores[k] / (cur.scores[k] > 10 ? 100 : 10))})`} /></u><dd>${cur.scores[k]}</dd></div>`)}</dl>
        ${cur.reason && html`<h3>Why it could work</h3><p>${cur.reason}</p>`}${cur.idea && cur.idea !== cur.title && cur.idea !== cur.reason && html`<h3>What it's about</h3><p>${cur.idea}</p>`}
        ${cur.transcript && html`<h3>What you say</h3><p class="said">${cur.transcript}</p>`}
        <p class="hint">From <${Link} to=${videoRoute(cur.project)}>${cur.project}<//>${cur.source_times ? `, ${cur.source_times}` : ''}</p></aside>`}</div>`}
    ${batch && html`<${Batch} kind=${batch} clips=${batch === 'post' ? approved : picked} close=${() => setBatch(null)} />`}</div>`;
}
