//! Pictures: asked for at the size they're shown at, made ready beside the window, and let go with the screen.
use super::{Pic, Pics, app, later};
use crate::net;
use slint::{Global, Image, Rgb8Pixel, SharedPixelBuffer};
use std::{cell::{Cell, RefCell}, collections::{HashMap, VecDeque}, sync::{Mutex, atomic::{AtomicUsize, Ordering}}};

struct Kept { pic: Option<Image>, bad: bool, bytes: usize, turn: u32, shown: (u32, u32) }   // shown: its box without the zoom
type Key = (String, u32, u32);
thread_local! { static ALL: RefCell<HashMap<Key, Kept>> = RefCell::default(); static TURN: Cell<u32> = const { Cell::new(0) }; static TOLD: Cell<bool> = const { Cell::new(false) }; }
static LINE: Mutex<VecDeque<Key>> = Mutex::new(VecDeque::new());
static BUSY: AtomicUsize = AtomicUsize::new(0);

/// A picture cut and shrunk to its box; the bigger one is dropped straight away.
pub fn shrink(bytes: &[u8], w: u32, h: u32) -> Option<SharedPixelBuffer<Rgb8Pixel>> {
    let mut r = image::ImageReader::new(std::io::Cursor::new(bytes)).with_guessed_format().ok()?; let mut l = image::Limits::default(); l.max_alloc = Some(48 << 20); r.limits(l);
    let i = r.decode().ok()?.into_rgb8(); let (iw, ih) = i.dimensions();
    let k = (w as f64 / iw as f64).max(h as f64 / ih as f64); let (cw, ch) = ((w as f64 / k).min(iw as f64), (h as f64 / k).min(ih as f64)); let (x, y) = ((iw as f64 - cw) / 2., (ih as f64 - ch) / 2.);
    let part = image::imageops::crop_imm(&i, x as u32, y as u32, (cw.round() as u32).max(1), (ch.round() as u32).max(1)); let small = image::imageops::resize(&*part, w, h, image::imageops::FilterType::Triangle);
    Some(SharedPixelBuffer::clone_from_slice(small.as_raw(), w, h))
}
fn work() {
    loop {
        let Some(key) = LINE.lock().unwrap().pop_front() else { break };
        // ask for the next size up from a few fixed ones, so the engine keeps few copies
        let want = [120, 240, 320, 480, 640, 960, 1280].into_iter().find(|x| *x >= key.1).unwrap_or(1600);
        let url = match key.0.split_once('?') { Some((p, q)) => format!("{p}?w={want}{}", q.split('&').find(|x| x.starts_with("v=")).map_or(String::new(), |v| format!("&{v}"))), None => format!("{}?w={want}", key.0) };
        let px = net::raw("GET", &url, "", None).ok().and_then(|b| shrink(&b, key.1, key.2));
        let _ = slint::invoke_from_event_loop(move || {
            ALL.with_borrow_mut(|a| { let turn = TURN.get(); if let Some(k) = a.get_mut(&key) { k.bad = px.is_none(); k.bytes = px.as_ref().map_or(0, |p| p.as_bytes().len()); k.pic = px.map(Image::from_rgb8); k.turn = turn; let (shown, there) = (k.shown, k.pic.is_some()); if there { a.retain(|n, x| n.0 != key.0 || x.shown != shown || *n == key) } } });
            if !TOLD.replace(true) { later(16, || { TOLD.set(false); if let Some(a) = app() { let p = Pics::get(&a); p.set_tick(p.get_tick().wrapping_add(1)) } }) }
        });
    }
    BUSY.fetch_sub(1, Ordering::SeqCst);
}
fn get(url: &str, w: f32, h: f32) -> Pic {
    let (base, k) = app().map_or((1., 1.), |a| (super::zoom::base(&a), super::zoom::base(&a) * super::zoom::pictures())); let shown = ((w * base).round() as u32, (h * base).round() as u32); let key = (url.replacen("/media/", "/thumb/", 1), (w * k).round().max(1.) as u32, (h * k).round().max(1.) as u32);
    ALL.with_borrow_mut(|a| {
        let turn = TURN.get();
        if let Some(x) = a.get_mut(&key) { x.turn = turn; return match &x.pic { Some(i) => Pic { image: i.clone(), state: 2 }, None => Pic { image: Image::default(), state: !x.bad as i32 } } }
        // The same one at another zoom does until this one is there
        let was = a.iter().find(|(k, x)| k.0 == key.0 && x.shown == shown && x.pic.is_some()).and_then(|(_, x)| x.pic.clone());
        let fine = key.0.starts_with("/thumb/"); a.insert(key.clone(), Kept { pic: None, bad: !fine, bytes: 0, turn, shown });
        if fine { LINE.lock().unwrap().push_back(key); if BUSY.load(Ordering::SeqCst) < 3 { BUSY.fetch_add(1, Ordering::SeqCst); if std::thread::Builder::new().stack_size(512 << 10).name("picture".into()).spawn(work).is_err() { BUSY.fetch_sub(1, Ordering::SeqCst); } } }
        if let Some(image) = was { return Pic { image, state: 2 } }
        Pic { image: Image::default(), state: fine as i32 }
    })
}
/// The zoom came to rest: ask for pictures at that size.
pub fn look_again(a: &super::App) { let p = Pics::get(a); p.set_tick(p.get_tick().wrapping_add(1)) }
/// Another screen is on show: pictures of the last one stay while there's room for them.
pub fn turn() {
    let t = TURN.get() + 1; TURN.set(t); let undone: Vec<Key> = LINE.lock().unwrap().drain(..).collect(); ALL.with_borrow_mut(|a| for k in &undone { a.remove(k); });
    later(400, move || ALL.with_borrow_mut(|a| { let mut all: usize = a.values().map(|k| k.bytes).sum(); let mut old: Vec<(u32, Key)> = a.iter().filter(|(_, k)| k.turn < t).map(|(n, k)| (k.turn, n.clone())).collect(); old.sort(); a.retain(|_, k| k.pic.is_some() || k.turn >= t); for (_, n) in old { if all < 3 << 20 { break } if let Some(k) = a.remove(&n) { all -= k.bytes } } }));
}
pub fn forget() { LINE.lock().unwrap().clear(); ALL.with_borrow_mut(|a| a.clear()) }
pub fn hook(a: &super::App) { Pics::get(a).on_get(|url, w, h, _| get(&url, w, h)) }
