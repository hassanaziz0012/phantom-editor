//! The player in ../../player/player.c, wrapped for the window. At most one picture waits to be shown.
use super::*;
use slint::{Image, Rgb8Pixel, SharedPixelBuffer, Timer, TimerMode};
use std::{ffi::{CString, c_char, c_double, c_int, c_long, c_void}, sync::{Arc, Mutex, atomic::{AtomicBool, AtomicU64, Ordering}}, time::Duration};

type Pixels = SharedPixelBuffer<Rgb8Pixel>;
/// Pictures waiting inside a video take room; past this much it's shown in steps while a lighter copy is made.
const BUDGET: c_long = 30 << 20;
static NOW: AtomicU64 = AtomicU64::new(0);   // the video on show; pictures of an older one are dropped
struct Shown { id: u64, making: Option<Pixels>, ready: Arc<Mutex<Option<Pixels>>>, queued: Arc<AtomicBool> }
unsafe extern "C" {
    fn pl_open(path: *const c_char, w: c_int, h: c_int, budget: c_long, give: extern "C" fn(*mut c_void, c_int, c_int) -> *mut u8, done: extern "C" fn(*mut c_void), user: *mut c_void) -> *mut c_void;
    fn pl_play(p: *mut c_void, on: c_int); fn pl_seek(p: *mut c_void, t: c_double); fn pl_resize(p: *mut c_void, w: c_int, h: c_int); fn pl_rate(p: *mut c_void, r: c_double); fn pl_mute(p: *mut c_void, on: c_int); fn pl_cover(p: *mut c_void, on: c_int);
    fn pl_times(p: *mut c_void, at: *mut c_double, length: *mut c_double, playing: *mut c_int) -> c_int; fn pl_close(p: *mut c_void);
}
extern "C" fn give(user: *mut c_void, w: c_int, h: c_int) -> *mut u8 { let s = unsafe { &mut *(user as *mut Shown) }; s.making.insert(Pixels::new(w as u32, h as u32)).make_mut_bytes().as_mut_ptr() }
extern "C" fn done(user: *mut c_void) {
    let s = unsafe { &mut *(user as *mut Shown) }; *s.ready.lock().unwrap() = s.making.take();
    if !s.queued.swap(true, Ordering::AcqRel) {
        let (id, ready, queued) = (s.id, s.ready.clone(), s.queued.clone());
        let _ = slint::invoke_from_event_loop(move || { queued.store(false, Ordering::Release); let px = ready.lock().unwrap().take(); if id == NOW.load(Ordering::Relaxed) && let (Some(px), Some(a)) = (px, app()) { a.global::<Play>().set_frame(Image::from_rgb8(px)) } });
    }
}
struct Raw { p: *mut c_void, shown: *mut Shown }
unsafe impl Send for Raw {}
impl Drop for Raw { fn drop(&mut self) { unsafe { pl_close(self.p); drop(Box::from_raw(self.shown)) } } }

/// What to play and what's drawn on its line.
#[derive(Clone, Default, PartialEq)] pub struct Film { pub url: String, pub length: f64, pub marks: Vec<Mark>, pub cuts: Vec<Cut>, pub pending: Option<f64>, pub skip_cuts: bool, pub parts: Vec<(f64, f64)>, pub cover: bool, pub play: bool } // parts: only these seconds, one after the other
#[derive(Default)] struct State { raw: Option<Raw>, film: Film, size: (i32, i32), room: (f32, f32), playing: bool, muted: bool, rate: f64, part: usize, tick: Option<Timer>, start: f64, light: bool, failed: Option<Box<dyn Fn()>> }
thread_local! { static S: RefCell<State> = RefCell::default(); }

/// Show this film. The same one again only updates the marks; None closes the player.
pub fn show(film: Option<Film>) {
    let Some(a) = app() else { return }; let p = a.global::<Play>();
    let Some(film) = film else { return close() };
    let same = S.with_borrow_mut(|s| { let same = s.film.url == film.url && (s.raw.is_some() || s.size.0 < 16); if same && s.film.cover != film.cover && let Some(r) = &s.raw { unsafe { pl_cover(r.p, film.cover as c_int) } } s.film = film.clone(); same });
    p.set_marks(rows("play/marks", film.marks)); p.set_cuts(rows("play/cuts", film.cuts)); p.set_pending(film.pending.map_or(-1., |x| x as f32));
    if same && p.get_open() { return }
    p.set_open(true); p.set_length(film.length as f32); p.set_total(format::clock(Some(film.length), false).into()); start()
}
fn start() {
    let Some(a) = app() else { return }; let p = a.global::<Play>(); drop_raw(); S.with_borrow_mut(|s| { s.light = false; s.part = 0; s.start = s.film.parts.first().map_or(0., |p| p.0); s.playing = s.film.play; if s.rate == 0. { s.rate = 1. } });
    p.set_playing(false); p.set_bad(false); p.set_heavy(false); p.set_at(0.); p.set_clock("0:00".into()); p.set_frame(Image::default()); open_url()
}
fn open_url() {
    let id = next_id(); NOW.store(id, Ordering::Relaxed);
    S.with_borrow_mut(|s| {
        if s.size.0 < 16 || s.film.url.is_empty() { return }
        let url = if s.light { s.film.url.replacen("/media/", "/light/", 1) } else { s.film.url.clone() }; let url = url.split('#').next().unwrap_or("").to_string(); let Ok(path) = CString::new(if url.starts_with('/') { net::address(&url) } else { url }) else { return };
        let shown = Box::into_raw(Box::new(Shown { id, making: None, ready: Default::default(), queued: Default::default() }));
        let raw = Raw { p: unsafe { pl_open(path.as_ptr(), s.size.0, s.size.1, BUDGET, give, done, shown as *mut c_void) }, shown };
        unsafe { pl_rate(raw.p, s.rate); pl_mute(raw.p, s.muted as c_int); pl_cover(raw.p, s.film.cover as c_int); if s.start > 0. { pl_seek(raw.p, s.start) } if s.playing { pl_play(raw.p, 1) } }
        s.start = 0.; s.raw = Some(raw); s.tick.get_or_insert_default().start(TimerMode::Repeated, Duration::from_millis(if s.film.parts.is_empty() { 100 } else { 30 }), tick);
    })
}
/// Closing may wait for a slow read, so it happens beside the window.
fn drop_raw() { if let Some(r) = S.with_borrow_mut(|s| s.raw.take()) { let _ = std::thread::Builder::new().stack_size(128 << 10).spawn(move || drop(r)); } }
pub fn close() {
    NOW.store(0, Ordering::Relaxed); drop_raw(); let muted = S.with_borrow(|s| s.muted); S.set(State { muted, rate: 1., ..Default::default() }); drop_rows("play/");
    if let Some(a) = app() { let p = a.global::<Play>(); if !p.get_open() { return } p.set_open(false); p.set_playing(false); if p.get_full() { p.set_full(false); shell::fill_screen(&a, false) } p.set_frame(Image::default()); p.set_marks(Default::default()); p.set_cuts(Default::default()); p.set_rate("1".into()) }
}
pub fn pause() { set_playing(false) }
fn set_playing(on: bool) { S.with_borrow_mut(|s| if let Some(r) = &s.raw { s.playing = on; unsafe { pl_play(r.p, on as c_int) } }); tick() }
fn times() -> Option<(f64, f64, bool, i32)> { S.with_borrow(|s| s.raw.as_ref().map(|r| { let (mut a, mut l, mut on) = (0., 0., 0); let k = unsafe { pl_times(r.p, &mut a, &mut l, &mut on) }; (a, l, on != 0, k) })) }
pub fn at() -> f64 { times().map_or(0., |t| t.0) }
pub fn length() -> f64 { times().map(|t| t.1).filter(|l| *l > 0.).unwrap_or_else(|| S.with_borrow(|s| s.film.length)) }
pub fn seek(t: f64) { let l = length(); let t = t.max(0.).min(if l > 0. { l - 0.05 } else { 1e9 }); S.with_borrow(|s| if let Some(r) = &s.raw { unsafe { pl_seek(r.p, t) } }); tick() }
pub fn play_from(t: f64) { seek(t); set_playing(true) }
pub fn toggle() { let on = S.with_borrow(|s| s.playing); set_playing(!on) }
/// Ten times a second is enough for the clock and the line, and only while it plays.
fn tick() {
    // From the end of one part to the start of the next, as the finished Short will play
    if let Some((t, _, on, _)) = times() {
        let jump = S.with_borrow_mut(|s| { let e = s.film.parts.get(s.part)?.1; if !on || t < e - 0.03 { return None } let last = s.part + 1 >= s.film.parts.len(); s.part = if last { 0 } else { s.part + 1 }; if last { s.playing = false } if let Some(r) = &s.raw { unsafe { if last { pl_play(r.p, 0) } pl_seek(r.p, s.film.parts[s.part].0) } } Some(()) }); let _ = jump;
    }
    let (Some(a), Some((at, len, on, state))) = (app(), times()) else { return }; let p = a.global::<Play>();
    let skip = S.with_borrow_mut(|s| { s.playing = on; if on && s.film.skip_cuts { s.film.cuts.iter().find(|c| at >= c.start as f64 && at < c.end as f64 - 0.05).map(|c| c.end as f64) } else { None } });
    if let Some(t) = skip { S.with_borrow(|s| if let Some(r) = &s.raw { unsafe { pl_seek(r.p, t) } }) }
    let parts = S.with_borrow(|s| (!s.film.parts.is_empty()).then(|| { let before: f64 = s.film.parts[..s.part].iter().map(|x| x.1 - x.0).sum(); (before + (at - s.film.parts[s.part].0).max(0.), s.film.parts.iter().map(|x| x.1 - x.0).sum::<f64>()) })); let (at, len) = parts.map_or((at, len), |(a, l)| (a.min(l), l)); let whole = parts.is_some();
    if len > 0. { p.set_length(len as f32); p.set_total(format::clock(Some(len), false).into()) } p.set_at(at as f32); p.set_playing(on); p.set_clock(format::clock(Some(at), !on && !whole).into());
    let (light, bad) = (S.with_borrow(|s| s.light), state & 2 != 0);
    if (state & 4 != 0 || bad) && !light && p.get_open() { want_light(bad) } else if bad { p.set_bad(true) }
    if !on && state & 1 != 0 { S.with_borrow(|s| if let Some(t) = &s.tick { t.stop() }) } else { S.with_borrow(|s| if let Some(t) = &s.tick && !t.running() { t.restart() }) }
}
/// Ask the engine for a copy that's easy to show, look again until it's there, then carry on at the same second.
fn want_light(bad: bool) {
    let Some(a) = app() else { return }; let p = a.global::<Play>(); if p.get_heavy() || p.get_bad() { return } p.set_heavy(true);
    fn look(id: u64, bad: bool) {
        if NOW.load(Ordering::Relaxed) != id { return } let url = S.with_borrow(|s| s.film.url.split('#').next().unwrap_or("").to_string());
        api("POST", "/api/light", Some(json!({ "url": url })), move |r| {
            if NOW.load(Ordering::Relaxed) != id { return } let Some(a) = app() else { return }; let p = a.global::<Play>();
            match r {
                Ok(r) if r.b("ready") => { let t = at(); S.with_borrow_mut(|s| { s.light = true; s.start = t }); drop_raw(); open_url(); p.set_heavy(false) }
                Ok(r) if r.b("making") => later(1500, move || look(id, bad)),
                _ => { p.set_heavy(false); if bad { p.set_bad(true); if let Some(f) = S.with_borrow_mut(|s| s.failed.take()) { f() } } }
            }
        })
    }
    look(NOW.load(Ordering::Relaxed), bad)
}
/// Move inside a Short: `t` counts only the parts that play.
pub fn seek_part(t: f64) {
    let to = S.with_borrow_mut(|s| { let all: f64 = s.film.parts.iter().map(|x| x.1 - x.0).sum(); let mut t = t.clamp(0., (all - 0.1).max(0.)); let mut n = 0; while n + 1 < s.film.parts.len() && t > s.film.parts[n].1 - s.film.parts[n].0 { t -= s.film.parts[n].1 - s.film.parts[n].0; n += 1 } s.part = n; s.film.parts.get(n).map(|p| p.0 + t) });
    match to { Some(t) => S.with_borrow(|s| if let Some(r) = &s.raw { unsafe { pl_seek(r.p, t) } }), None => seek(t) } tick()
}
pub fn at_part() -> f64 { app().map_or(0., |a| a.global::<Play>().get_at() as f64) }
fn hop(d: i32) { let mut m: Vec<f64> = S.with_borrow(|s| s.film.marks.iter().map(|m| m.at as f64).collect()); m.sort_by(f64::total_cmp); let t = at(); if let Some(x) = if d > 0 { m.into_iter().find(|x| *x > t + 0.3) } else { m.into_iter().rev().find(|x| *x < t - 1.2) } { seek(x) } }
fn mute() { let on = S.with_borrow_mut(|s| { s.muted = !s.muted; if let Some(r) = &s.raw { unsafe { pl_mute(r.p, s.muted as c_int) } } s.muted }); if let Some(a) = app() { a.global::<Play>().set_muted(on) } }
fn full() { if let Some(a) = app() { let p = a.global::<Play>(); let on = !p.get_full(); p.set_full(on); shell::fill_screen(&a, on) } }
pub fn key(k: &str) -> bool {
    if !app().is_some_and(|a| a.global::<Play>().get_open()) { return false }
    match k { " " | "k" => toggle(), "ArrowLeft" => seek(at() - 5.), "ArrowRight" => seek(at() + 5.), "j" => seek(at() - 10.), "l" => seek(at() + 10.), "," => { pause(); seek(at() - 1. / 30.) } "." => { pause(); seek(at() + 1. / 30.) } "n" => hop(1), "p" => hop(-1), "m" => mute(), "f" => full(), "Escape" if app().is_some_and(|a| a.global::<Play>().get_full()) => full(), _ => return false }
    true
}
fn hint(t: f32) -> String {
    let len = length() as f32; let near = S.with_borrow(|s| s.film.marks.iter().find(|m| (m.at - t).abs() < len / 120. || (m.end > 0. && t >= m.at && t <= m.end)).map(|m| m.text.to_string()));
    format!("{}{}", format::clock(Some(t as f64), false), near.map_or(String::new(), |n| format!("  {n}")))
}
pub fn hook(a: &App) {
    let p = a.global::<Play>(); p.on_toggle(toggle); p.on_seek(|t| seek(t as f64)); p.on_hop(hop); p.on_mute(mute); p.on_set_full(full); p.on_hint(|t| hint(t).into());
    p.on_set_rate(|r| { let x: f64 = r.parse().unwrap_or(1.); S.with_borrow_mut(|s| { s.rate = x; if let Some(p) = &s.raw { unsafe { pl_rate(p.p, x) } } }); if let Some(a) = app() { a.global::<Play>().set_rate(r) } });
    p.on_sized(sized);
}
/// The box it's shown in: its size on the page.
fn sized(w: f32, h: f32) {
    let Some(a) = app() else { return }; let size = zoom::film(&a, w, h); S.with_borrow_mut(|s| s.room = (w, h)); let first = S.with_borrow_mut(|s| { let first = s.raw.is_none(); s.size = size; if let Some(r) = &s.raw && size.0 >= 16 { unsafe { pl_resize(r.p, size.0, size.1) } } first }); if first && size.0 >= 16 { later(0, || if S.with_borrow(|s| s.raw.is_none() && !s.film.url.is_empty()) { open_url() }) }
}
/// The zoom came to rest.
pub fn sharpen(a: &App) { let (w, h) = S.with_borrow(|s| s.room); if w > 0. && S.with_borrow(|s| s.raw.is_some()) && zoom::film(a, w, h) != S.with_borrow(|s| s.size) { sized(w, h) } }
