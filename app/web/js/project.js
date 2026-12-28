// One video: next step, then watch / cuts / title and thumbnail / details / outline / files.
import { html, useState, useEffect, useRef, useData, useKeys, api, load, patch, go, toast, oops, projectPath, videoRoute, clock, seconds, when, ago, size, plural, toInput, fromInput, pubDate, cls } from './lib.js';
import { Btn, Link, Out, Thumb, Icon, Track, Bar, Tabs, Key, When, run, openOn, startJob, confirm, Problem, Empty } from './ui.js';
import { Player } from './player.js';
import Upload from './upload.js';

const TABS = [['watch', 'Watch'], ['cuts', 'Cuts'], ['package', 'Title and thumbnail'], ['details', 'Details'], ['outline', 'Outline'], ['files', 'Files']];
const home = (p) => (p.stage_num <= 1 ? 'outline' : p.stage_num === 2 || p.stage_num === 9 ? 'package' : p.stage_num === 4 && p.has_mistakes && !p.has_cuts ? 'cuts' : p.media?.final || p.media?.raw ? 'watch' : 'outline');

/** Keeps a draft, saves it a moment after typing stops and when leaving. */
function useAutosave(server, save) {
  const [val, setVal] = useState(server);
  const [state, setState] = useState('');
  const r = useRef({}).current;
  r.save = save;
  if (r.val === undefined) r.val = server;
  useEffect(() => { if (!r.dirty && JSON.stringify(server) !== JSON.stringify(r.val)) { r.val = server; setVal(server); } }, [server]);
  const flush = async () => {
    clearTimeout(r.timer);
    if (!r.dirty || r.busy || r.held) return;
    const sent = r.val;
    r.busy = true;
    r.on !== false && setState('Saving');
    try {
      await r.save(sent);
      r.busy = false;
      if (r.val === sent) { r.dirty = false; r.on !== false && setState('Saved'); } else flush();
    } catch (e) { r.busy = false; r.on !== false ? setState(e.message) : oops(e); }
  };
  const set = (v) => { r.val = v; r.dirty = true; setVal(v); setState(''); clearTimeout(r.timer); r.timer = setTimeout(flush, 900); };
  useEffect(() => { r.on = true; return () => { r.on = false; flush(); }; }, []);
  return { val, set, state, flush, r };
}
const Saved = ({ s }) => html`<small class=${cls('saved', s && !/^Sav/.test(s) && 'err')} role="status">${s}</small>`;

const FLAG = { audio: 'Sound', video: 'Picture', cut: 'Said twice, could go', tighten: 'Said twice, could be shorter', check: 'Might be a repeat' };
// ── Watch ──────────────────────────────────────────────────────────────────
function Watch({ p }) {
  const [which, setWhich] = useState(p.media?.final ? 'final' : 'raw');
  const ctl = useRef(null);
  const s = p.summary || {};
  const cutOut = (f) => { const now = drafts.get(p.id) || (p.cuts || []).map((c) => ({ a: clock(c.start, true), b: clock(c.end, true) })); drafts.set(p.id, [...now, { a: clock(f.original_start, true), b: clock(f.original_end, true) }].sort((x, y) => seconds(x.a) - seconds(y.a))); go(videoRoute(p.id, 'cuts')); };
  const flags = which === 'final'
    ? [...(s.review || []).map((f) => ({ ...f, k: 'review' })), ...(s.repetition || []).map((f) => ({ ...f, k: 'repetition' }))].sort((a, b) => a.start - b.start)
    : [];
  const marks = which === 'final' ? flags.map((f) => ({ at: f.start, end: f.end, kind: f.k, text: f.text })) : mistakeMarks(p);
  const src = p.media?.[which];
  if (!p.media?.final && !p.media?.raw) return html`<${Empty} icon="videos" title="Nothing to watch yet">Record this video, then file the recording from the Videos screen.<//>`;
  return html`<div class="watch"><div>
      ${p.media.final && p.media.raw && html`<${Tabs} class="seg" label="Which video" value=${which} onChange=${setWhich} items=${[['final', 'Finished video'], ['raw', 'Recording']]} />`}
      <${Player} key=${which} src=${src} marks=${marks} length=${which === 'final' ? p.duration : p.raw_duration} control=${ctl} />
      <div class="row under">${s.runtime && html`<small class="dim">Processing took ${typeof s.runtime === 'number' ? clock(s.runtime) : s.runtime}</small>`}<span class="grow" /><${Btn} kind="plain" icon="out" onClick=${() => openOn(p.id, which)}>Open in video player<//></div></div>
    <aside><h3>${which === 'final' ? 'Worth a look' : 'Marked mistakes'}<b>${marks.length || ''}</b></h3>
      ${which === 'final' ? html`${flags.length ? html`<ul class="flags">${flags.map((f, i) => html`<li key=${i}><button type="button" onClick=${() => ctl.current.seek(Math.max(0, f.start - 1), true)}><i class=${f.k} /><b>${clock(f.start)}</b><span>${f.text}<small>${FLAG[f.kind] || 'Have a look'}</small></span></button>${f.original_start != null && p.media.raw && html`<${Btn} kind="plain" title="Add this part to the cuts" onClick=${() => cutOut(f)}>Cut<//>`}</li>`)}</ul>` : html`<p class="dim">${s.review_note || 'No flags. It looks clean.'}</p>`}
        ${flags.length > 0 && s.review_note && html`<p class="hint">${s.review_note}</p>`}${s.repetition_note && html`<p class="hint">${s.repetition_note}</p>`}
        ${flags.length > 0 && p.media.raw && html`<${Link} class="btn" to=${videoRoute(p.id, 'cuts')}>Cut something out<//>`}`
      : html`<${MarkList} marks=${marks} ctl=${ctl} />`}</aside></div>`;
}
const asSec = (v) => (typeof v === 'number' ? v : seconds(v));
const mistakeMarks = (p) => (p.mistakes || []).map((m) => ({ at: asSec(m.time), kind: 'mistake', text: m.label })).filter((m) => m.at != null);
const MarkList = ({ marks, ctl }) => (marks.length ? html`<ul class="flags">${marks.map((m, i) => html`<li key=${i}><button type="button" onClick=${() => ctl.current?.seek(Math.max(0, m.at - 8), true)}><i class=${m.kind} /><b>${clock(m.at)}</b><span>${m.text}</span></button></li>`)}</ul>` : html`<p class="dim">No mistakes were marked while recording.</p>`);

// ── Cuts ───────────────────────────────────────────────────────────────────
const drafts = new Map();
function Cuts({ p }) {
  const saved = (p.cuts || []).map((c) => ({ a: clock(c.start, true), b: clock(c.end, true) }));
  const [rows, setRows] = useState(() => drafts.get(p.id) || saved);
  const [from, setFrom] = useState(null);
  const [skip, setSkip] = useState(true);
  const [note, setNote] = useState('');
  const ctl = useRef(null), list = useRef(null);
  const dirty = JSON.stringify(rows) !== JSON.stringify(saved);
  const was = useRef(JSON.stringify(saved));
  useEffect(() => { const now = JSON.stringify(saved); if (now !== was.current) { if (JSON.stringify(rows) === was.current) setRows(saved); was.current = now; } }, [p.cuts]);
  useEffect(() => { dirty ? drafts.set(p.id, rows) : drafts.delete(p.id); }, [rows, dirty]);
  const read = rows.map((r) => { const start = seconds(r.a), end = seconds(r.b); const len = ctl.current?.duration; return { start, end, bad: start == null || end == null ? 'Type times like 2:05 or 1:02:05.5' : end <= start ? 'The end has to come after the start' : len && start > len ? 'That is after the recording ends' : '' }; });
  const good = read.filter((r) => !r.bad);
  const broken = read.some((r) => r.bad);
  const add = (a, b) => setRows([...rows, { a: clock(a, true), b: clock(b, true) }].sort((x, y) => (seconds(x.a) ?? 1e9) - (seconds(y.a) ?? 1e9)));
  const markIn = () => { const t = ctl.current?.time() ?? 0; setFrom(t); setNote(`Cut starts at ${clock(t, true)}. Press O where it ends.`); };
  const markOut = () => {
    const t = ctl.current?.time() ?? 0;
    if (from == null) return setNote('Press I where the cut starts first.');
    if (t <= from) return setNote('The end has to come after the start.');
    add(from, t); setFrom(null); setNote(`Added ${clock(from, true)} to ${clock(t, true)}.`);
  };
  useKeys({ i: markIn, o: markOut, Escape: () => { if (from == null) return false; setFrom(null); setNote(''); } });
  const save = async (process) => {
    const cuts = good.map(({ start, end }) => ({ start, end }));
    await api('PUT', `${projectPath(p.id)}/cuts`, { cuts, process });
    patch(projectPath(p.id), (d) => ({ ...d, cuts, has_cuts: true }));
    was.current = JSON.stringify(cuts.map((c) => ({ a: clock(c.start, true), b: clock(c.end, true) })));
    setRows(JSON.parse(was.current));
    toast(process ? 'Cuts saved, processing started' : 'Cuts saved', p.name, 'info', process ? { route: '/jobs' } : {});
    load(projectPath(p.id)); load('/api/state');
  };
  const process = async () => { if (good.length || !p.has_mistakes || await confirm({ title: 'Process without cuts?', body: 'You marked mistakes in this recording. They would stay in the video.', yes: 'Process anyway' })) await save(true); };
  const total = good.reduce((a, c) => a + c.end - c.start, 0);
  if (!p.media?.raw) return html`<${Empty} icon="videos" title="No recording here">${p.raw_files?.length ? 'The recording is on the PC. You can cut it when the PC is connected.' : 'Cuts are made on the recording. File one from the Videos screen first.'}<//>`;
  const edit = (i, k, v) => setRows(rows.map((r, n) => (n === i ? { ...r, [k]: v } : r)));
  return html`<div class="watch"><div>
      <${Player} src=${p.media.raw} marks=${mistakeMarks(p)} length=${p.raw_duration} cuts=${good} pending=${from} control=${ctl} skipCuts=${skip} />
      <div class="row cutbar"><${Btn} onClick=${markIn}>Cut from here <${Key} k="I" /><//><${Btn} disabled=${from == null} onClick=${markOut}>To here <${Key} k="O" /><//>
        <label class="check"><input type="checkbox" checked=${skip} onChange=${(e) => setSkip(e.target.checked)} />Skip cuts while playing</label><p role="status" class="dim">${note}</p></div>
      <h3>Marked mistakes</h3><${MarkList} marks=${mistakeMarks(p)} ctl=${ctl} /></div>
    <aside><h3>Cuts<b>${rows.length || ''}</b>${total > 0 && html`<span>${clock(total)} removed</span>`}</h3>
      ${rows.length ? html`<ul class="cuts" ref=${list}>${rows.map((r, i) => html`<li key=${i} class=${cls(read[i].bad && 'bad')}><div class="row">
        <${Btn} kind="plain" icon="play" label=${`Play around cut ${i + 1}`} disabled=${!!read[i].bad} onClick=${() => ctl.current.seek(read[i].start - 2, true)} />
        <input value=${r.a} aria-label=${`Cut ${i + 1} start`} aria-invalid=${!!read[i].bad} onInput=${(e) => edit(i, 'a', e.target.value)} /><span class="dim">to</span><input value=${r.b} aria-label=${`Cut ${i + 1} end`} aria-invalid=${!!read[i].bad} onInput=${(e) => edit(i, 'b', e.target.value)} />
        <small>${read[i].bad ? '' : (read[i].end - read[i].start).toFixed(1) + ' s'}</small><${Btn} kind="plain" icon="x" label=${`Remove cut ${i + 1}`} onClick=${() => setRows(rows.filter((_, n) => n !== i))} /></div>${read[i].bad && html`<p class="err">${read[i].bad}</p>`}</li>`)}</ul>`
        : html`<p class="dim">No cuts yet. Play the recording, press I where a mistake starts and O where it ends.</p>`}
      <${Btn} kind="plain" icon="plus" onClick=${() => setRows([...rows, { a: '', b: '' }])}>Type a cut<//>
      <div class="save"><${Btn} kind=${good.length ? 'go' : ''} disabled=${broken || !!p.job} onClick=${process}>${good.length ? 'Save and process' : 'Process without cuts'}<//><${Btn} disabled=${broken || !dirty} onClick=${() => save(false)}>Save<//></div>
      ${(dirty || p.cuts_draft) && html`<p class="hint">${dirty ? 'Not saved yet.' : 'Saved. Processing waits until you start it.'}</p>`}</aside></div>`;
}

// ── Title and thumbnail ────────────────────────────────────────────────────
const LIMIT = 100;
function Package({ p }) {
  const [own, setOwn] = useState('');
  const [over, setOver] = useState(false);
  const file = useRef(null);
  const titles = p.titles || [];
  const now = p.metadata?.title || p.title || '';
  const pick = async (title) => {
    title = title.trim();
    await api('PATCH', `${projectPath(p.id)}/metadata`, { title });
    patch(projectPath(p.id), (d) => ({ ...d, title, title_reviewed: true, metadata: { ...d.metadata, title } }));
    setOwn(''); toast('Title set', title); load(projectPath(p.id));
  };
  const add = async (files) => {
    for (const f of files) {
      if (!/^image\/(png|jpeg|webp)$/.test(f.type)) { toast('Use a PNG, JPG or WebP picture', f.name, 'error'); continue; }
      try { await api('POST', `${projectPath(p.id)}/thumbnail?name=${encodeURIComponent(f.name)}`, f); toast('Thumbnail added', f.name); } catch (e) { oops(e); }
    }
    load(projectPath(p.id)); load('/api/projects');
  };
  useEffect(() => { const f = (e) => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length) { e.preventDefault(); add(fs); } }; addEventListener('paste', f); return () => removeEventListener('paste', f); }, [p.id]);
  const shown = own.trim() || now;
  const thumbs = (p.thumbnails || []).map((t) => ({ name: t, url: `/media/${encodeURIComponent(p.id)}/${encodeURIComponent(t)}` }));
  return html`<div class="package"><section>
      <h3>Title${p.title_reviewed === false && now && html`<span>picked automatically, check it</span>`}</h3>
      <form class="own" onSubmit=${(e) => { e.preventDefault(); if (own.trim() && own.trim().length <= LIMIT) pick(own).catch(oops); }}>
        <label class="field"><span>Your own</span><input value=${own} placeholder=${now || 'Type a title'} onInput=${(e) => setOwn(e.target.value)} aria-invalid=${own.trim().length > LIMIT} /></label>
        <small class=${cls('count', own.trim().length > LIMIT && 'err')}>${own.trim().length}/${LIMIT}</small><${Btn} type="submit" disabled=${!own.trim() || own.trim().length > LIMIT}>Use it<//></form>
      ${titles.length ? html`<ul class="titles rows" role="radiogroup" aria-label="Title ideas">${titles.map((t) => html`<li key=${t.title}><button type="button" role="radio" aria-checked=${t.title === now} onClick=${() => pick(t.title).catch(oops)}><i>${t.title === now ? html`<${Icon} n="check" />` : t.rank}</i><span>${t.title}</span><small>${t.title.length > LIMIT ? html`<em class="err">too long</em>` : ''}</small><b title="Score">${t.total ?? ''}</b></button></li>`)}</ul>`
        : html`<p class="dim">Title ideas show up here once the video is processed.</p>`}
      ${p.title_reviewed === false && now && html`<${Btn} kind="go" onClick=${() => pick(now)}>Keep "${now.length > 40 ? now.slice(0, 40) + '…' : now}"<//>`}
    </section>
    <section><h3>How it looks on YouTube</h3><${YouTubeCard} p=${p} title=${shown} />
      <h3>Thumbnails<b>${thumbs.length || ''}</b></h3>
      <div class=${cls('drop', over && 'over')} onDragOver=${(e) => { e.preventDefault(); setOver(true); }} onDragLeave=${(e) => !e.currentTarget.contains(e.relatedTarget) && setOver(false)} onDrop=${(e) => { e.preventDefault(); setOver(false); add([...e.dataTransfer.files]); }}>
        ${thumbs.map((t) => html`<a key=${t.name} href=${t.url} target="_blank" rel="noopener" title=${t.name}><${Thumb} src=${t.url} w=${320} alt=${t.name} /></a>`)}
        <button type="button" class="add" onClick=${() => file.current.click()}><${Icon} n="plus" /><span>Drop, paste or choose a picture</span></button>
        <input ref=${file} type="file" accept="image/png,image/jpeg,image/webp" multiple hidden onChange=${(e) => { add([...e.target.files]); e.target.value = ''; }} /></div>
      <div class="row"><${Btn} icon="image" onClick=${() => startJob({ type: 'claude', task: 'thumbnail', project: p.id, title: `Thumbnail ideas: ${p.name}` })}>Ask Claude for one<//></div>
    </section></div>`;
}
export const YouTubeCard = ({ p, title, date, big }) => html`<div class=${cls('ytcard', big && 'big')}><${Thumb} src=${p.upload?.thumbnail || p.thumb} w=${640} dur=${p.duration} eager /><div><b>${title || 'No title yet'}</b><small>Your channel</small><small>${date || 'Not published yet'}</small></div></div>`;

// ── Details ────────────────────────────────────────────────────────────────
function Details({ p }) {
  const m = p.metadata || {};
  const send = (key) => async (v) => { await api('PATCH', `${projectPath(p.id)}/metadata`, { [key]: v }); patch(projectPath(p.id), (d) => ({ ...d, metadata: { ...d.metadata, [key]: v } })); };
  const desc = useAutosave(m.description || '', send('description'));
  const post = useAutosave(m.tweetTemplate || '', send('tweetTemplate'));
  const date = useAutosave(pubDate(m.publishDate || p.scheduled_date) || '', send('publishDate'));
  const res = useAutosave(m.resources || [], send('resources'));
  const stamps = useAutosave((m.timestamps || []).map((t) => `${t.timestamp} ${t.topic}`).join('\n'), async (text) => {
    const list = text.split('\n').filter((l) => l.trim()).map((l) => { const [, timestamp, topic] = /^\s*(\S+)\s+(.+?)\s*$/.exec(l) || []; if (!topic || seconds(timestamp) == null) throw new Error(`Not saved: "${l.trim()}" needs a time and a name`); return { timestamp, topic }; });
    await send('timestamps')(list);
  });
  const past = date.val && new Date(date.val) < new Date() && !p.yt_url;
  const setRes = (i, k, v) => res.set(res.val.map((r, n) => (n === i ? { ...r, [k]: v } : r)));
  return html`<div class="details"><section>
      <label class="field"><span>Description <${Saved} s=${desc.state} /></span><textarea rows="12" value=${desc.val} onInput=${(e) => desc.set(e.target.value)} onBlur=${desc.flush} /></label>
      <label class="field"><span>Chapters <${Saved} s=${stamps.state} /></span><textarea class="mono" rows=${Math.min(12, Math.max(4, stamps.val.split('\n').length))} value=${stamps.val} placeholder="0:00 Intro" onInput=${(e) => stamps.set(e.target.value)} onBlur=${stamps.flush} /></label></section>
    <section>
      <div class="field"><span>Goes public <${Saved} s=${date.state} /></span><${When} label="Goes public" empty="No date yet" value=${toInput(date.val)} onChange=${(v) => date.set(fromInput(v) || '')} /></div>
      <p class=${past ? 'err' : 'hint'}>${past ? 'This date has passed. Pick a new one.' : date.val ? `${when(date.val)}, ${ago(date.val)}` : 'Leave empty to decide when you upload.'}</p>
      <label class="field"><span>Post for X and Substack <${Saved} s=${post.state} /></span><textarea rows="5" value=${post.val} onInput=${(e) => post.set(e.target.value)} onBlur=${post.flush} /></label>
      <p class="hint">${post.val && !post.val.includes('{url}') ? 'Add {url} where the video link should go.' : '{title} and {url} get filled in.'}</p>
      <h3>Links you promised<${Saved} s=${res.state} /></h3>
      ${res.val.length ? html`<ul class="links">${res.val.map((r, i) => html`<li key=${i} class=${cls(!r.url && 'todo')}><div class="row"><input aria-label=${`Link ${i + 1} name`} value=${r.key || ''} placeholder="Name" onInput=${(e) => setRes(i, 'key', e.target.value)} onBlur=${res.flush} /><${Btn} kind="plain" icon="x" label=${`Remove ${r.key || 'link'}`} onClick=${() => res.set(res.val.filter((_, n) => n !== i))} /></div>
        <input type="url" aria-label=${`Address for ${r.key || 'link'}`} value=${r.url || ''} placeholder="https://" onInput=${(e) => setRes(i, 'url', e.target.value)} onBlur=${res.flush} />
        ${r.quote && html`<p class="hint">${r.timestamp ? r.timestamp + ' ' : ''}"${r.quote}"</p>`}</li>`)}</ul>` : html`<p class="dim">None found in this video.</p>`}
      <${Btn} kind="plain" icon="plus" onClick=${() => res.set([...res.val, { key: '', url: '' }])}>Add a link<//></section></div>`;
}

// ── Outline ────────────────────────────────────────────────────────────────
function Outline({ p }) {
  const mtime = p.outline_mtime ?? (p.files || []).find((f) => f.name === 'outline.md')?.mtime ?? null;
  const base = useRef(mtime);
  const [theirs, setTheirs] = useState(null);
  const area = useRef(null);
  const o = useAutosave(p.outline || '', async (text) => {
    try {
      const r = await api('PUT', `${projectPath(p.id)}/outline`, { text, base_mtime: base.current });
      if (r?.mtime ?? r?.outline_mtime) base.current = r.mtime ?? r.outline_mtime;
      patch(projectPath(p.id), (d) => ({ ...d, outline: text, outline_mtime: base.current }));
    } catch (e) {
      if (e.status !== 409) throw e;
      o.r.held = true;
      const d = await api('GET', projectPath(p.id));
      setTheirs({ text: d.outline || '', mtime: d.outline_mtime ?? (d.files || []).find((f) => f.name === 'outline.md')?.mtime });
      throw new Error('Not saved: the file changed somewhere else');
    }
  });
  if (!o.r.dirty && p.outline === o.val) base.current = mtime ?? base.current;
  const keep = (mine) => {
    base.current = theirs.mtime; o.r.held = false; setTheirs(null);
    if (mine) { o.r.dirty = true; return o.flush(); }
    o.set(theirs.text);
  };
  const missing = [...(p.outline_missing_sections || []).map((s) => `the ${s} section`), ...(p.outline_has_cta === false ? ['a [LIKE / SUBSCRIBE] line'] : [])];
  const words = (o.val.match(/\S+/g) || []).length;
  const insert = () => { const t = area.current, at = t.selectionStart; o.set(o.val.slice(0, at) + '[LIKE / SUBSCRIBE]' + o.val.slice(t.selectionEnd)); t.focus(); };
  return html`<div class="outline">
    ${theirs && html`<div class="clash" role="alert"><div><b>This outline was changed somewhere else while you were writing.</b><p>Your text is below, the other version is next to it. Pick one, nothing is lost until you do.</p></div><${Btn} kind="go" onClick=${() => keep(true)}>Keep mine<//><${Btn} onClick=${() => keep(false)}>Use the other<//></div>`}
    <div class="row meta"><small>${plural(words, 'word')}, about ${plural(Math.max(1, Math.round(words / 150)), 'minute')} spoken</small><${Saved} s=${o.state} /><span class="grow" />${missing.length > 0 && html`<small>Still needs ${missing.join(' and ')}</small>`}${p.outline_has_cta === false && html`<${Btn} kind="plain" onClick=${insert}>Insert [LIKE / SUBSCRIBE]<//>`}</div>
    <div class="panes"><textarea ref=${area} aria-label="Outline" spellcheck="true" value=${o.val} placeholder=${'# Hook\n\n# Outline\n'} onInput=${(e) => o.set(e.target.value)} onBlur=${o.flush} />${theirs && html`<pre tabindex="0" aria-label="The other version">${theirs.text}</pre>`}</div></div>`;
}

function Files({ p }) {
  const files = p.files || [];
  return html`<div class="files"><div class="row"><${Btn} icon="folder" onClick=${() => openOn(p.id, 'folder')}>Open folder<//>${p.media?.final && html`<${Btn} icon="play" onClick=${() => openOn(p.id, 'final')}>Finished video<//>`}${p.media?.raw && html`<${Btn} icon="play" onClick=${() => openOn(p.id, 'raw')}>Recording<//>`}</div>
    <div class="scroll"><table><thead><tr><th>Name</th><th>Kind</th><th class="r">Size</th><th class="r">Changed</th></tr></thead><tbody>${files.map((f) => html`<tr key=${f.name}><td>${f.name}</td><td class="dim">${f.kind || ''}</td><td class="r">${size(f.size)}</td><td class="r dim">${ago(typeof f.mtime === 'number' ? f.mtime * 1000 : f.mtime)}</td></tr>`)}</tbody></table></div></div>`;
}

// ── Posts and email that go with this video ────────────────────────────────
const POST = { waiting: 'Waits until the video is public', pending: 'Ready to send', sending: 'Sending', sent: 'Sent', failed: 'May not have gone out' };
function Posts({ p }) {
  const list = (p.announcements || []).filter((a) => a.state !== 'dismissed');
  if (!list.some((a) => a.state !== 'sent')) return null;
  const call = async (a, body) => { await api('POST', `/api/announcements/${encodeURIComponent(p.id)}/${a.channel}`, body); load(projectPath(p.id)); load('/api/state'); };
  const send = async (a) => { const again = a.state === 'failed'; if (await confirm({ title: `Send to ${a.label}${again ? ' again' : ''}?`, body: again ? `Look at ${a.label} first. It may already be out, and this would send it twice.` : 'This goes out right away.', list: a.text ? [a.text] : null, yes: again ? 'I looked, send it' : 'Send now' })) await call(a, { action: 'send', ...(again ? { checked: true } : {}) }); };
  return html`<ul class="posts rows small" aria-label="Posts for this video">${list.map((a) => html`<li key=${a.channel}><b>${a.label}</b><span class=${a.state === 'failed' ? 'err' : 'dim'}>${POST[a.state] || a.state}${a.state === 'sent' && a.at ? ` ${ago(a.at)}` : ''}${a.error ? `: ${a.error}` : ''}</span>
    ${a.can_send && html`<${Btn} onClick=${() => send(a)}>${a.state === 'failed' ? 'Send again' : 'Send'}<//>`}${['waiting', 'pending', 'failed'].includes(a.state) && html`<${Btn} kind="plain" onClick=${() => call(a, { action: 'dismiss' })}>Don't send<//>`}</li>`)}</ul>`;
}

const VIEW = { watch: Watch, cuts: Cuts, package: Package, details: Details, outline: Outline, files: Files };
export default function Project({ route: [, id, tab], state }) {
  const path = projectPath(id);
  const full = useData(path);
  const list = useData('/api/projects');
  const p = full.data || (list.data?.projects || []).find((x) => x.id === id);
  useKeys({ Escape: () => go(tab === 'upload' ? videoRoute(id) : '/videos') });
  if (full.error && !full.data) return html`<div class="page"><${Problem} error=${full.error} retry=${full.reload} /><${Link} class="btn" to="/videos">All videos<//></div>`;
  if (!p) return html`<div class="page" />`;
  if (tab === 'upload') return full.data ? html`<${Upload} p=${full.data} state=${state} />` : html`<div class="page" />`;
  const job = (state?.jobs || []).find((j) => j.id === p.job) || (state?.jobs || []).find((j) => j.project === id && ['running', 'queued', 'waiting_pc'].includes(j.status));
  const at = VIEW[tab] ? tab : full.data && home(full.data);
  const View = VIEW[at];
  const act = p.action;
  const here = act?.type === 'open' && full.data && act.route?.replace(/^#?\/?/, '/') === videoRoute(id, at); // already looking at it
  return html`<div class="page project"><header class="phead"><${Link} class="back" to="/videos"><${Icon} n="left" />Videos<//>
      <h1>${p.title || p.name}</h1><p class="dim">${p.title && p.title !== p.name ? html`<span>${p.name}</span>` : html`<span class="chip">${p.stage_name}</span>`}${p.scheduled_date && html`<span>public ${when(pubDate(p.scheduled_date))}</span>`}${p.yt_url && html` <${Out} to=${p.yt_url}>YouTube<//>`}</p></header>
    <div class="next">${job ? html`<div class="grow"><b>${job.title}</b><${Bar} v=${job.progress} /><small class="dim">${job.status === 'waiting_pc' ? 'Waiting for the PC' : job.status === 'queued' ? 'In line' : job.progress_text || 'Working on it'}</small></div><${Link} class="btn" to=${'/jobs/' + job.id}>See progress<//>`
      : html`<div class="grow"><small>Next step</small><b>${p.next || 'Nothing left to do'}</b></div>${act && !here && html`<${Btn} kind=${at === 'cuts' || (at === 'package' && p.title_reviewed === false) ? '' : 'go'} onClick=${() => run(act, p).catch(oops)}>${act.label}<//>`}`}</div>
    <${Track} steps=${p.steps} wide />
    ${full.data && html`<${Posts} p=${full.data} />`}
    <${Tabs} class="line" label="Parts of this video" value=${at} onChange=${(k) => go(videoRoute(id, k))} items=${TABS} />
    ${full.data && html`<${View} key=${at} p=${full.data} />`}</div>`;
}
