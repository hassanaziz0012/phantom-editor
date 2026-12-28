// Video player with a marked timeline, and the hook that frees videos nobody sees.
import { html, useState, useEffect, useRef, useKeys, clock, cls } from './lib.js';
import { Btn } from './ui.js';

/** Pause and unload while the window is hidden, and free the decoder on the way out. */
export function useIdleVideo(ref) {
  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    let kept = null;
    const f = () => {
      if (document.hidden) { v.pause(); if (v.src) { kept = { src: v.src, t: v.currentTime }; v.removeAttribute('src'); v.load(); } }
      else if (kept) { const k = kept; kept = null; v.src = k.src; v.addEventListener('loadedmetadata', () => { v.currentTime = k.t; }, { once: true }); }
    };
    document.addEventListener('visibilitychange', f);
    return () => { document.removeEventListener('visibilitychange', f); v.pause(); v.removeAttribute('src'); v.load(); };
  }, []);
}

/** marks: [{at, end?, kind, text}], cuts: [{start, end}]. `api.current` gets {seek, time, toggle}. */
export function Player({ src, poster, marks = [], cuts = [], pending, length, control, skipCuts, onFail }) {
  const video = useRef(null), rail = useRef(null), head = useRef(null), label = useRef(null), box = useRef(null);
  const [playing, setPlaying] = useState(false);
  const [dur, setDur] = useState(length || 0);
  const [muted, setMuted] = useState(false);
  const [rate, setRate] = useState(1);
  const [bad, setBad] = useState(false);
  const [hover, setHover] = useState(null);
  const live = useRef({});
  live.current = { cuts, skipCuts, dur };
  useIdleVideo(video);

  const paint = () => {
    const v = video.current;
    if (!v || !head.current) return;
    const { cuts, skipCuts, dur } = live.current;
    if (skipCuts && !v.paused) { const c = cuts.find((c) => v.currentTime >= c.start && v.currentTime < c.end - 0.05); if (c) v.currentTime = c.end; }
    head.current.style.left = (dur ? (v.currentTime / dur) * 100 : 0) + '%';
    label.current.textContent = clock(v.currentTime, v.paused);
    rail.current.setAttribute('aria-valuenow', Math.floor(v.currentTime));
    rail.current.setAttribute('aria-valuetext', clock(v.currentTime));
  };
  useEffect(() => { // only draw while it plays
    if (!playing) return paint();
    let id = requestAnimationFrame(function tick() { paint(); id = requestAnimationFrame(tick); });
    return () => cancelAnimationFrame(id);
  }, [playing, dur]);
  useEffect(() => { setBad(false); setDur(length || 0); }, [src]);

  const seek = (t, play) => { const v = video.current; v.currentTime = Math.max(0, Math.min(t, (dur || 1e9) - 0.05)); paint(); if (play) v.play().catch(() => {}); };
  const toggle = () => { const v = video.current; v.paused ? v.play().catch(() => {}) : v.pause(); };
  const time = () => video.current?.currentTime || 0;
  if (control) control.current = { seek, toggle, time, duration: dur };
  const hop = (d) => { const ts = [...new Set(marks.map((m) => m.at))].sort((a, b) => a - b), t = time(); const to = d > 0 ? ts.find((x) => x > t + 0.3) : ts.reverse().find((x) => x < t - 1.2); if (to != null) seek(to); };
  useKeys({ ' ': toggle, k: toggle, ArrowLeft: () => seek(time() - 5), ArrowRight: () => seek(time() + 5), j: () => seek(time() - 10), l: () => seek(time() + 10), ',': () => { video.current.pause(); seek(time() - 1 / 30); }, '.': () => { video.current.pause(); seek(time() + 1 / 30); }, n: () => hop(1), p: () => hop(-1), m: () => setMuted(!muted), f: () => full() });
  const full = () => (document.fullscreenElement ? document.exitFullscreen() : box.current.requestFullscreen?.());
  const at = (e) => { const r = rail.current.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * dur; };
  const drag = (e) => {
    if (!dur) return;
    rail.current.setPointerCapture(e.pointerId);
    seek(at(e));
    const mv = (x) => { seek(at(x)); setHover(at(x)); }, up = () => { rail.current?.removeEventListener('pointermove', mv); };
    rail.current.addEventListener('pointermove', mv);
    rail.current.addEventListener('pointerup', up, { once: true });
    rail.current.addEventListener('pointercancel', up, { once: true });
  };
  const slide = (e) => { const d = { ArrowLeft: -5, ArrowRight: 5, PageDown: -30, PageUp: 30 }[e.key]; if (d) { e.preventDefault(); seek(time() + d); } else if (e.key === 'Home') seek(0); else if (e.key === ' ') { e.preventDefault(); toggle(); } };
  const x = (t) => (dur ? (Math.min(t, dur) / dur) * 100 : 0);
  const near = hover == null ? null : marks.find((m) => Math.abs(m.at - hover) < dur / 120 || (m.end && hover >= m.at && hover <= m.end));
  return html`<div class="player" ref=${box}><div class="screen" onClick=${toggle}>
      <video ref=${video} src=${src} poster=${poster || undefined} preload="metadata" muted=${muted} playsinline onLoadedMetadata=${(e) => { if (isFinite(e.target.duration)) setDur(e.target.duration); e.target.playbackRate = rate; }} onPlay=${() => setPlaying(true)} onPause=${() => setPlaying(false)} onSeeked=${paint} onError=${(e) => { if (e.target.getAttribute('src')) { setBad(true); onFail?.(); } }} />
      ${bad && html`<div class="cant"><b>This video doesn't play here</b><p>The format isn't supported in this window. Open it in your video player instead.</p></div>`}</div>
    <div class="rail" ref=${rail} role="slider" tabindex="0" aria-label="Position" aria-valuemin="0" aria-valuemax=${Math.floor(dur)} onPointerDown=${drag} onKeyDown=${slide} onPointerMove=${(e) => setHover(at(e))} onPointerLeave=${() => setHover(null)}>
      <span class="line" />
      ${cuts.map((c, i) => html`<span key=${'c' + i} class="cut" style=${`left:${x(c.start)}%;width:${Math.max(0.15, x(c.end) - x(c.start))}%`} />`)}
      ${pending != null && html`<span class="cut open" style=${`left:${x(pending)}%`} />`}
      ${marks.map((m, i) => html`<span key=${'m' + i} class=${'mark ' + m.kind} style=${`left:${x(m.at)}%;${m.end ? `width:${Math.max(0, x(m.end) - x(m.at))}%` : ''}`} />`)}
      <span class="head" ref=${head} />
      ${hover != null && dur > 0 && html`<span class=${cls('tip', x(hover) > 80 && 'l', x(hover) < 20 && 'r')} style=${`left:${x(hover)}%`}><b>${clock(hover)}</b>${near && ' ' + near.text}</span>`}</div>
    <div class="ctl"><${Btn} kind="plain" icon=${playing ? 'pause' : 'play'} label=${playing ? 'Pause' : 'Play'} onClick=${toggle} />
      <span class="time"><b ref=${label}>0:00</b> / ${clock(dur)}</span><span class="grow" />
      ${marks.length > 0 && html`<${Btn} kind="plain" icon="left" label="Previous mark" onClick=${() => hop(-1)} /><${Btn} kind="plain" icon="right" label="Next mark" onClick=${() => hop(1)} />`}
      <select class="rate" aria-label="Speed" value=${rate} onChange=${(e) => { const r = +e.target.value; setRate(r); video.current.playbackRate = r; }}>${[1, 1.25, 1.5, 2, 3].map((r) => html`<option value=${r}>${r}×</option>`)}</select>
      <${Btn} kind="plain" icon=${muted ? 'mute' : 'sound'} label=${muted ? 'Sound on' : 'Mute'} onClick=${() => setMuted(!muted)} /><${Btn} kind="plain" icon="full" label="Full screen" onClick=${full} /></div></div>`;
}
