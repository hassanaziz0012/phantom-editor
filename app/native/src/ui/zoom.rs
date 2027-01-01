//! Zoom: two fingers, Ctrl with the wheel, or Ctrl with + − 0. Over a page it makes the whole window bigger, over the script (read.rs) only its text.
// A page keeps its size and layout. It is drawn at a bigger scale, so text stays sharp, and the window shows a part of it that can be moved about.
use super::*;
use std::time::Instant;
use i_slint_core::{input::{BackendMouseEvent, TouchPhase as Phase}, lengths::logical_point_from_api};
use slint::{LogicalPosition, platform::{PointerEventButton, WindowEvent as Say}, winit_030::{CustomApplicationHandler, EventResult, WinitWindowAccessor, winit::{event_loop::ActiveEventLoop, event::{DeviceId, ElementState, MouseButton, MouseScrollDelta, Touch, TouchPhase, WindowEvent}, keyboard::{Key, NamedKey}}}};

const MOST: f32 = 8.;
/// How far one click of the wheel moves a page, and how much further a page goes than a touchpad says. The toolkit's own 60 and 1 feel slow next
/// to other programs: here a click moves as far as in Chrome, and a touchpad as far as in GNOME's own apps (MAGIC_SCROLL_FACTOR in GTK).
const CLICK: f32 = 120.; const PAD: f32 = 2.5;
type At = (f32, f32);   // the screen's own pixels
type Finger = (DeviceId, u64);
struct State {
    base: f32, z: f32, x: f32, y: f32,                      // the screen's scale, the zoom, and the page's corner that's on show, in the page's own size
    ctrl: bool, shift: bool, mouse: At, stale: bool, hand: bool,   // stale: the toolkit still has the mouse where it was before the zoom
    fingers: Vec<(Finger, At)>, first: Option<Finger>, taken: bool, was: (At, f32), pinch: bool,
    kept: Option<(f32, f32, f32)>, turn: u64, sharp: f32, press: Option<Instant>, clearing: bool, late: Vec<(Touch, bool)>, again: bool, speed: f32, heard: Option<Instant>, lean: At,   // lean: which way two fingers on the touchpad go. speed: how fast a finger goes over the script
}
const NEW: State = State { base: 1., z: 1., x: 0., y: 0., ctrl: false, shift: false, mouse: (0., 0.), stale: false, hand: false, fingers: vec![], first: None, taken: false, was: ((0., 0.), 0.), pinch: false, kept: None, turn: 0, sharp: 1., press: None, clearing: false, late: vec![], again: false, speed: 0., heard: None, lean: (0., 0.) };
thread_local! { static S: RefCell<State> = const { RefCell::new(NEW) }; }

fn script(a: &App) -> bool { a.global::<Shell>().get_over() == "script" }
fn size(a: &App) -> At { let s = a.window().size(); (s.width as f32, s.height as f32) }
fn point(a: &App, p: At) -> LogicalPosition { let k = a.window().scale_factor(); LogicalPosition::new(p.0 / k, p.1 / k) }
fn say(a: &App, e: Say) { let _ = a.window().dispatch_event_with_result(e); }
/// The screen's scale without the zoom.
pub fn base(a: &App) -> f32 { a.window().scale_factor() / S.with_borrow(|s| s.z) }
/// How much bigger pictures are asked for: twice is sharp enough and still small.
pub fn pictures() -> f32 { if S.with_borrow(|s| s.sharp) > 1.25 { 2. } else { 1. } }
/// The size in pixels a video is made at: sharp when it's zoomed, never more than fills the window.
pub fn film(a: &App, w: f32, h: f32) -> (i32, i32) {
    let (k, (ww, wh)) = (base(a), size(a)); let (w, h) = (w * k, h * k); let most = (ww * wh / (w * h).max(1.)).sqrt().max(1.); let z = S.with_borrow(|s| s.sharp).min(most); ((w * z).round() as i32, (h * z).round() as i32)
}

// ── The page ───────────────────────────────────────────────────────────────
/// Put the page where it belongs; it never leaves an edge of the window empty.
fn place(a: &App) {
    let (w, h) = size(a); let (z, x, y, base, turned) = S.with_borrow_mut(|s| { let (pw, ph) = (w / s.base, h / s.base); s.x = s.x.clamp(0., pw - pw / s.z); s.y = s.y.clamp(0., ph - ph / s.z); (s.z, s.x, s.y, s.base, (a.window().scale_factor() - s.base * s.z).abs() > 1e-4) });
    let v = a.global::<View>(); v.set_x(x); v.set_y(y);
    if turned { v.set_z(z); v.set_still(true); say(a, Say::ScaleFactorChanged { scale_factor: base * z }); S.with_borrow_mut(|s| s.stale = true) }
    // Not a resize: that would scroll to whatever has the keys
    if v.get_z() != 1. || turned { a.invoke_fit(w / (base * z), h / (base * z)) }
    if turned { settle() }
}
/// Move the page by so many of its own pixels; gives back what was left at the edge.
fn pan(a: &App, dx: f32, dy: f32) -> At {
    let old = S.with_borrow_mut(|s| { let old = (s.x, s.y); s.x -= dx; s.y -= dy; old }); if S.with_borrow(|s| s.z) == 1. { S.with_borrow_mut(|s| (s.x, s.y) = (0., 0.)); return (dx, dy) } place(a);
    let new = S.with_borrow(|s| (s.x, s.y)); let left = |d: f32| if d.abs() < 0.01 { 0. } else { d }; (left(dx - (old.0 - new.0)), left(dy - (old.1 - new.1)))
}
/// First the page moves in the window, then what's on it scrolls.
fn drag(a: &App, at: At, dx: f32, dy: f32) {
    if script(a) { return read::scroll(dy) }
    let (x, y) = pan(a, dx, dy); let turned = S.with_borrow(|s| s.shift); // with Shift the toolkit swaps the two again
    if x != 0. || y != 0. { let (delta_x, delta_y) = if turned { (y, x) } else { (x, y) }; say(a, Say::PointerScrolled { position: point(a, at), delta_x, delta_y }) }
}
/// This many times bigger, and what's at this point stays there.
fn zoom(a: &App, by: f32, at: At) {
    if script(a) { return read::bigger(by) }
    S.with_borrow_mut(|s| { if s.z == 1. { s.base = a.window().scale_factor() } let z = (s.z * by).clamp(1., MOST); let k = |z: f32| 1. / (s.base * z); s.x += at.0 * (k(s.z) - k(z)); s.y += at.1 * (k(s.z) - k(z)); s.z = z }); place(a)
}
fn set(a: &App, (z, x, y): (f32, f32, f32)) { S.with_borrow_mut(|s| { if s.z == 1. { s.base = a.window().scale_factor() } (s.z, s.x, s.y) = (z, x, y) }); place(a) }
/// A moment after the last change pictures and the video are made again at the new size.
fn settle() {
    let turn = next_id(); S.with_borrow_mut(|s| s.turn = turn);
    later(250, move || if S.with_borrow(|s| s.turn == turn) && let Some(a) = app() { S.with_borrow_mut(|s| { s.sharp = s.z }); a.global::<View>().set_still(false); player::sharpen(&a); pics::look_again(&a); later(900, shell::give_back) })
}
/// Bring this part of the window into view: the cursor while he types, or what Tab went to.
fn look(a: &App, x: f32, y: f32, w: f32, h: f32) {
    if S.with_borrow(|s| s.z == 1. || s.taken || s.hand) { return } let (k, (ww, wh)) = (a.window().scale_factor(), size(a)); let (ww, wh) = (ww / k, wh / k);
    let by = |at: f32, long: f32, all: f32| if at < 12. || long > all - 24. { 12. - at } else if at + long > all - 12. { all - 12. - at - long } else { 0. }; let (dx, dy) = (by(x, w, ww), by(y, h, wh)); if dx != 0. || dy != 0. { pan(a, dx, dy); }
}
/// A dialog or the script is on show at the usual size; the zoom comes back after it.
pub fn aside_for(a: &App, on: bool) {
    if on { let was = S.with_borrow(|s| (s.z, s.x, s.y)); if was.0 != 1. && S.with_borrow(|s| s.kept.is_none()) { S.with_borrow_mut(|s| s.kept = Some(was)); set(a, (1., 0., 0.)) } } else if let Some(k) = S.with_borrow_mut(|s| s.kept.take()) { set(a, k) }
}
/// Another screen starts at its top; how big it's drawn stays.
pub fn turn(a: &App) { if S.with_borrow_mut(|s| { if let Some(k) = &mut s.kept { *k = (k.0, 0., 0.) } s.y = 0.; s.x = 0.; s.z != 1. }) { place(a) } }
/// Ctrl with + − 0: 1 bigger, -1 smaller, 0 as it was.
pub fn step(by: i32) {
    let Some(a) = app() else { return }; let (w, h) = size(&a); let mid = (w / 2., h / 2.);
    if script(&a) { return read::size(by) }
    if by == 0 { set(&a, (1., 0., 0.)) } else { zoom(&a, 1.25f32.powi(by), mid); tidy(&a) }
}
fn tidy(a: &App) { if S.with_borrow(|s| s.z != 1. && s.z < 1.04) { set(a, (1., 0., 0.)) } }

// ── Fingers and the mouse ──────────────────────────────────────────────────
/// Two fingers on a touchpad never go perfectly straight. Only the way they mostly go counts: on the Videos board, where a column scrolls inside a
/// page that goes sideways, the little bit of drift would reach the other one, which then eats the swipe or the glide after it.
fn one_way(lean: &mut At, (x, y): At) -> At {
    *lean = (lean.0 * 0.8 + x.abs(), lean.1 * 0.8 + y.abs()); if lean.0 > lean.1 { (x, 0.) } else { (0., y) }
}
/// What the window hears before the toolkit does.
pub fn event(a: &App, e: &WindowEvent) -> EventResult {
    use EventResult::{PreventDefault as Mine, Propagate as Theirs}; let z = S.with_borrow(|s| s.z);
    match e {
        WindowEvent::ModifiersChanged(m) => { let m = m.state(); S.with_borrow_mut(|s| { s.ctrl = m.control_key(); s.shift = m.shift_key() }) }
        // Here it works over anything, a dialog or a menu too
        WindowEvent::KeyboardInput { event, is_synthetic: false, .. } if event.logical_key == Key::Named(NamedKey::F11) => { if event.state == ElementState::Pressed && !event.repeat { shell::full_screen() } return Mine }
        WindowEvent::ScaleFactorChanged { scale_factor, .. } if std::env::var_os("SLINT_SCALE_FACTOR").is_none() => { let to = *scale_factor as f32; S.with_borrow_mut(|s| s.base = to); if z != 1. { later(0, || if let Some(a) = app() { place(&a) }) } }
        WindowEvent::Resized(_) if z != 1. => later(0, || if let Some(a) = app() { place(&a) }),
        WindowEvent::CursorMoved { position, .. } => {
            let p = (position.x as f32, position.y as f32); let (was, hand) = S.with_borrow_mut(|s| { let was = s.mouse; s.mouse = p; s.stale = s.hand; (was, s.hand) });
            if script(a) { read::stir() }
            if hand { let k = a.window().scale_factor(); pan(a, (p.0 - was.0) / k, (p.1 - was.1) / k); return Mine }
        }
        WindowEvent::MouseWheel { delta, phase, .. } => {
            let (ctrl, shift, at, stale, base) = S.with_borrow(|s| (s.ctrl, s.shift, s.mouse, s.stale, base(a))); if ctrl { let y = match delta { MouseScrollDelta::LineDelta(_, y) => y * 60., MouseScrollDelta::PixelDelta(d) => d.y as f32 / base }; if y != 0. { zoom(a, (y / 380.).exp(), at); if y < 0. { tidy(a) } } return Mine }
            let (x, y) = match delta { MouseScrollDelta::LineDelta(x, y) => (x * CLICK, y * CLICK), MouseScrollDelta::PixelDelta(d) => { let by = (d.x as f32 / base * PAD, d.y as f32 / base * PAD); if z == 1. { S.with_borrow_mut(|s| { if *phase == TouchPhase::Started { s.lean = (0., 0.) } one_way(&mut s.lean, by) }) } else { by } } };
            if script(a) { read::roll(y); return Mine }
            if z != 1. || stale { let (x, y) = (x / z, y / z); let (x, y) = if shift && x == 0. { (y, x) } else { (x, y) }; drag(a, at, x, y); return Mine }
            let phase = match phase { TouchPhase::Started => Phase::Started, TouchPhase::Moved => Phase::Moved, TouchPhase::Ended => Phase::Ended, TouchPhase::Cancelled => Phase::Cancelled };
            say(a, Say::internal(BackendMouseEvent::Wheel { position: logical_point_from_api(point(a, at)), delta_x: x, delta_y: y, phase })); return Mine
        }
        WindowEvent::MouseInput { state, button, .. } => {
            let (down, stale, at, hand) = S.with_borrow(|s| (*state == ElementState::Pressed, s.stale, s.mouse, s.hand));
            if *button == MouseButton::Middle && (hand || (z != 1. && down)) { S.with_borrow_mut(|s| s.hand = down); return Mine }
            if stale { let (position, button) = (point(a, at), match button { MouseButton::Left => PointerEventButton::Left, MouseButton::Right => PointerEventButton::Right, MouseButton::Middle => PointerEventButton::Middle, MouseButton::Back => PointerEventButton::Back, MouseButton::Forward => PointerEventButton::Forward, _ => PointerEventButton::Other }); if down { say(a, Say::PointerMoved { position }); say(a, Say::PointerPressed { position, button }) } else { say(a, Say::PointerReleased { position, button }) } return Mine }
        }
        WindowEvent::Touch(t) => return if touch(a, t) { Mine } else { Theirs },
        _ => {}
    }
    Theirs
}
/// What the first finger had pressed is let go, not clicked. The toolkit waits a tenth of a second before it hands a press on, so it's told twice, and hears nothing in between.
fn take(a: &App) {
    say(a, Say::PointerExited); let wait = S.with_borrow_mut(|s| { s.taken = true; s.press.take() }).map_or(0, |t| 130u64.saturating_sub(t.elapsed().as_millis() as u64)); if wait == 0 { return }
    S.with_borrow_mut(|s| s.clearing = true); a.global::<View>().set_held(true); later(wait, || { if let Some(a) = app() { say(&a, Say::PointerExited); a.global::<View>().set_held(false) } S.with_borrow_mut(|s| s.clearing = false); let _ = slint::invoke_from_event_loop(|| {}); })
}
/// Hands on what had to wait.
pub struct Late;
impl CustomApplicationHandler for Late {
    fn about_to_wait(&mut self, el: &ActiveEventLoop) -> EventResult {
        let late = S.with_borrow_mut(|s| if s.clearing { vec![] } else { std::mem::take(&mut s.late) });
        for (t, known) in late { let Some(a) = app() else { break }; S.with_borrow_mut(|s| s.again = known); let _ = a.window().dispatch_winit_window_event(el, &WindowEvent::Touch(t)); S.with_borrow_mut(|s| s.again = false) }
        EventResult::Propagate
    }
}
/// One finger is the toolkit's: it taps, and scrolls a page that isn't zoomed. Two fingers, or one that moves a zoomed page, are ours.
fn touch(a: &App, t: &Touch) -> bool {
    let (id, p, k) = ((t.device_id, t.id), (t.location.x as f32, t.location.y as f32), a.window().scale_factor());
    let pair = |f: &[(Finger, At)]| { let (a, b) = (f[0].1, f[1].1); (((a.0 + b.0) / 2., (a.1 + b.1) / 2.), (a.0 - b.0).hypot(a.1 - b.1)) }; let now = |s: &State| if s.fingers.len() > 1 { pair(&s.fingers) } else { (s.fingers.first().map_or(p, |f| f.1), 0.) };
    if S.with_borrow(|s| s.again) { return false }
    if S.with_borrow(|s| !s.late.is_empty() || (s.clearing && s.fingers.is_empty())) { S.with_borrow_mut(|s| s.late.push((*t, false))); return true }
    match t.phase {
        TouchPhase::Started => {
            let (n, had) = S.with_borrow_mut(|s| { s.fingers.push((id, p)); if s.fingers.len() == 1 { s.first = Some(id); s.taken = false; s.press = Some(Instant::now()) } let had = s.taken; s.was = now(s); s.pinch = false; if had || s.taken { s.heard = None } (s.fingers.len(), had) }); if script(a) { read::stir() }
            if n > 1 && !had { take(a) } n > 1
        }
        TouchPhase::Moved => {
            let base = base(a); let (n, taken, was, new, pinch, z) = S.with_borrow_mut(|s| { if let Some(f) = s.fingers.iter_mut().find(|f| f.0 == id) { f.1 = p } let new = now(s); (s.fingers.len(), s.taken, s.was, new, s.pinch, s.z) });
            if n > 1 {
                if !pinch && (new.1 - was.1).abs() < 10. * base { // both the same way: move
                    S.with_borrow_mut(|s| s.was.0 = new.0); drag(a, new.0, (new.0.0 - was.0.0) / k, (new.0.1 - was.0.1) / k); return true
                }
                S.with_borrow_mut(|s| { s.was = new; s.pinch = true }); let (dx, dy) = (new.0.0 - was.0.0, new.0.1 - was.0.1);
                if !script(a) { pan(a, dx / k, dy / k); }
                if pinch && was.1 > 1. { zoom(a, new.1 / was.1, new.0) } return true
            }
            if taken { let dt = S.with_borrow_mut(|s| { s.was = new; s.heard.replace(Instant::now()) }).map_or(0.016, |t| t.elapsed().as_secs_f32().max(0.002)); S.with_borrow_mut(|s| s.speed = s.speed * 0.6 + (p.1 - was.0.1) / k / dt * 0.4); drag(a, p, (p.0 - was.0.0) / k, (p.1 - was.0.1) / k); return true }
            if (z != 1. || script(a)) && (p.0 - was.0.0).hypot(p.1 - was.0.1) > 6. * base { S.with_borrow_mut(|s| { s.was = new; s.speed = 0.; s.heard = Some(Instant::now()) }); take(a); return true }
            false
        }
        TouchPhase::Ended | TouchPhase::Cancelled => {
            // The toolkit heard the first finger come, so it has to hear it go
            let (left, first) = S.with_borrow_mut(|s| { s.fingers.retain(|f| f.0 != id); s.was = now(s); s.pinch = false; let first = s.first == Some(id); if first { s.first = None } (s.fingers.len(), first) }); if left == 0 { tidy(a); let v = S.with_borrow_mut(|s| if s.taken && s.heard.take().is_some_and(|t| t.elapsed().as_millis() < 80) { std::mem::take(&mut s.speed) } else { 0. }); if script(a) && v.abs() > 200. { read::roll(v * 0.3) } }
            if first && S.with_borrow(|s| s.clearing) { S.with_borrow_mut(|s| s.late.push((*t, true))); return true } !first
        }
    }
}

/// The window is new, or gone.
pub fn forget() { S.with_borrow_mut(|s| { let (ctrl, shift) = (s.ctrl, s.shift); *s = State { ctrl, shift, ..NEW } }) }
pub fn hook(a: &App) {
    forget(); let v = a.global::<View>(); v.on_step(step); let w = a.as_weak(); v.on_look(move |x, y, wide, high| if let Some(a) = w.upgrade() { look(&a, x, y, wide, high) });
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn a_swipe_goes_one_way() {
        let mut lean = (0., 0.); let mut go = |x, y| one_way(&mut lean, (x, y));
        for _ in 0..9 { assert_eq!(go(0.6, -10.), (0., -10.)) } assert_eq!(go(2., 1.), (0., 1.));
        for _ in 0..9 { go(12., 1.); } assert_eq!(go(12., 1.), (12., 0.)); assert_eq!(go(0., 0.), (0., 0.));
    }
}
