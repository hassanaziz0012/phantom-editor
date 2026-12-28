//! The window and the tray icon. They show what the engine knows and hold nothing of their own but what's being typed.
pub mod format; pub mod store; pub mod pics; pub mod player; pub mod shell; pub mod today; pub mod videos; pub mod video; pub mod shorts; pub mod ideas; mod portal;
use crate::json::J;
use crate::net::{self, Fail};
use serde_json::{Value, json};
use slint::{ComponentHandle, Model, ModelRc, SharedString, VecModel};
use std::{any::Any, cell::{Cell, RefCell}, collections::HashMap, rc::Rc};
slint::include_modules!();

// ── Reaching the window ────────────────────────────────────────────────────
thread_local! {
    static APP: RefCell<Option<App>> = const { RefCell::new(None) };
    static ROWS: RefCell<HashMap<String, Rc<dyn Any>>> = RefCell::default();
    static DUE: Cell<bool> = const { Cell::new(false) };
    static ANSWERS: RefCell<HashMap<u64, Box<dyn FnOnce(Box<dyn Any>)>>> = RefCell::default();
    static NEXT: Cell<u64> = const { Cell::new(1) };
}
pub fn app() -> Option<App> { APP.with_borrow(|a| a.as_ref().map(|a| a.clone_strong())) }
pub fn next_id() -> u64 { NEXT.replace(NEXT.get() + 1) }

/// The list with this name, changed only where it differs, so only that is drawn again.
pub fn rows<T: Clone + PartialEq + 'static>(name: &str, new: Vec<T>) -> ModelRc<T> {
    let m: Rc<VecModel<T>> = ROWS.with_borrow_mut(|r| {
        if let Some(m) = r.get(name).and_then(|m| m.clone().downcast::<VecModel<T>>().ok()) { return m }
        let m = Rc::new(VecModel::<T>::default()); r.insert(name.into(), m.clone()); m
    });
    let had = m.row_count(); let same = new.len().min(had);
    // One row gone from the middle (or put there) is by far the most common change
    for (i, v) in new.iter().take(same).enumerate() { if m.row_data(i).as_ref() != Some(v) { m.set_row_data(i, v.clone()) } }
    if new.len() < had { for i in (new.len()..had).rev() { m.remove(i); } } else if had == 0 { m.set_vec(new) } else { for v in new.into_iter().skip(same) { m.push(v) } }
    m.into()
}
pub fn drop_rows(prefix: &str) { ROWS.with_borrow_mut(|r| r.retain(|k, _| !k.starts_with(prefix))) }
/// The same steps are the same list everywhere, so a table of a hundred videos holds about ten of them.
pub fn steps(v: &[Value]) -> ModelRc<Step> {
    let key: String = v.iter().map(|s| format!("{}{}{}", s.s("key"), s.b("done") as u8, s.b("current") as u8)).collect();
    rows(&format!("steps/{key}"), v.iter().map(|s| Step { label: s.s("label").into(), done: s.b("done"), now: s.b("current") }).collect())
}
pub fn options<K: Into<SharedString>, T: Into<SharedString>>(name: &str, v: impl IntoIterator<Item = (K, T)>) -> ModelRc<Opt> { rows(name, v.into_iter().map(|(k, t)| Opt { key: k.into(), text: t.into() }).collect()) }

/// Draw again soon; several asks in a row become one.
pub fn refresh() { if !DUE.replace(true) { slint::Timer::single_shot(std::time::Duration::ZERO, || { DUE.set(false); if let Some(a) = app() { shell::fill(&a) } }) } }
pub fn later(ms: u64, f: impl FnOnce() + 'static) { slint::Timer::single_shot(std::time::Duration::from_millis(ms), f) }

/// Do something slow beside the window and come back with the answer.
pub fn aside<T: Send + 'static>(work: impl FnOnce() -> T + Send + 'static, done: impl FnOnce(T) + 'static) {
    let id = next_id(); ANSWERS.with_borrow_mut(|a| a.insert(id, Box::new(move |v| if let Ok(v) = v.downcast::<T>() { done(*v) })));
    let _ = std::thread::Builder::new().stack_size(384 << 10).name("aside".into()).spawn(move || {
        let v = work();
        let _ = slint::invoke_from_event_loop(move || { let f = ANSWERS.with_borrow_mut(|a| a.remove(&id)); if let Some(f) = f { f(Box::new(v)) } });
    });
}
pub fn api(method: &'static str, path: impl Into<String>, body: Option<Value>, done: impl FnOnce(Result<Value, Fail>) + 'static) { let path = path.into(); aside(move || net::ask(method, &path, body.as_ref()), done) }
/// Ask, and say so in a toast when it fails.
pub fn tell(method: &'static str, path: impl Into<String>, body: Value, done: impl FnOnce(Value) + 'static) { api(method, path, Some(body), |r| match r { Ok(v) => done(v), Err(e) => shell::oops(&e) }) }

// ── Doing things ───────────────────────────────────────────────────────────
pub fn project_path(id: &str) -> String { format!("/api/projects/{}", net::enc(id)) }
pub fn video_route(id: &str, tab: &str) -> String { if tab.is_empty() { format!("/video/{}", net::enc(id)) } else { format!("/video/{}/{tab}", net::enc(id)) } }
pub fn start_job(spec: Value, quiet: bool, done: impl FnOnce(Value) + 'static) {
    let title = spec.s("title").to_string();
    api("POST", "/api/jobs", Some(spec), move |r| match r {
        Err(e) => shell::oops(&e),
        Ok(mut r) => {
            let job = if r["job"].is_object() { r["job"].take() } else { r };
            if !quiet { let id = job.s("id"); shell::toast_to(if job.s("status") == "waiting_pc" { "Waiting for the PC" } else { "Started" }, crate::json::or(job.s("title"), &title), &if id.is_empty() { "/jobs".into() } else { format!("/jobs/{id}") }) }
            store::load("/api/state"); done(job)
        }
    })
}
/// Run an Attention or Project action.
pub fn run(action: &Value, item: &Value) {
    let (action, item) = (action.clone(), item.clone()); let label = action.s("label").to_string();
    match action.s("type") {
        "open" => shell::go(action.s("route")),
        "job" => {
            let public = action["spec"].a("argv").iter().any(|a| matches!(a.text(), "publish" | "post"));
            let go = move |a: Value| start_job(a["spec"].clone(), false, |_| {});
            if !public { return go(action) }
            let list = [item.s("title"), item.s("detail")].iter().filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
            shell::confirm(shell::Ask { title: format!("{label}?"), body: "This goes public on your channel or accounts.".into(), list: if item.s("title").is_empty() { vec![] } else { list }, yes: label, ..Default::default() }, move |y| if y { go(action) })
        }
        "call" => {
            let go = |a: Value| { let m = match a.s("method") { "DELETE" => "DELETE", "PUT" => "PUT", "PATCH" => "PATCH", _ => "POST" }; tell(m, a.s("path"), a["body"].clone(), |_| store::load("/api/state")) };
            if action.s("path").starts_with("/api/announcements/") && action["body"].s("action") == "send" {
                let list = if item.s("detail").is_empty() { vec![] } else { vec![item.s("detail").to_string()] };
                return shell::confirm(shell::Ask { title: format!("{label}?"), body: item.s("title").into(), list, yes: label, ..Default::default() }, move |y| if y { go(action) })
            }
            go(action)
        }
        _ => {}
    }
}
pub fn open_on(id: &str, what: &str) { tell("POST", format!("{}/open", project_path(id)), json!({ "what": what }), |_| {}) }
pub fn copy(text: &str) { shell::clipboard(text) }

// ── Small choices of the window itself ─────────────────────────────────────
fn choices() -> std::path::PathBuf { std::env::var_os("XDG_STATE_HOME").map_or_else(|| std::path::PathBuf::from(std::env::var_os("HOME").unwrap_or_default()).join(".local/state"), Into::into).join("phantom-editor/window.json") }
pub fn settings(k: &str) -> String { std::fs::read(choices()).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).map_or(String::new(), |v| v.s(k).into()) }
pub fn set_setting(k: &str, v: &str) { let f = choices(); let mut all = std::fs::read(&f).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).filter(Value::is_object).unwrap_or_else(|| json!({})); all[k] = v.into(); if let Some(d) = f.parent() { let _ = std::fs::create_dir_all(d); } let _ = std::fs::write(f, all.to_string()); }

/// A picture from the clipboard, or picture files copied in a file manager.
fn paste() {
    aside(|| {
        let mut c = arboard::Clipboard::new().ok()?;
        if let Ok(i) = c.get_image() { let mut png = vec![]; let (w, h) = (i.width as u32, i.height as u32); image::ImageEncoder::write_image(image::codecs::png::PngEncoder::new(&mut png), &i.bytes, w, h, image::ExtendedColorType::Rgba8).ok()?; return Some((vec![("pasted.png".to_string(), png)], vec![])) }
        Some((vec![], c.get_text().ok()?.lines().filter_map(|l| Some(std::path::PathBuf::from(net::dec(l.trim().strip_prefix("file://")?)))).collect::<Vec<_>>()))
    }, |r| if let Some((pics, files)) = r { if pics.is_empty() { video::add_files(files) } else { video::add_pictures(pics) } })
}

// ── Opening and closing ────────────────────────────────────────────────────
pub fn open() {
    if let Some(a) = app() { let _ = a.show(); a.window().set_minimized(false); return refresh() }
    let a = App::new().expect("window"); pics::hook(&a); shell::hook(&a); player::hook(&a); today::hook(&a); videos::hook(&a); video::hook(&a); shorts::hook(&a); ideas::hook(&a);
    #[allow(deprecated)] { use slint::winit_030::{WinitWindowAccessor, EventResult, winit::event::WindowEvent}; a.window().on_winit_window_event(|_, e| { match e { WindowEvent::HoveredFile(_) => over(true), WindowEvent::HoveredFileCancelled => over(false), WindowEvent::DroppedFile(f) => { over(false); video::add_files(vec![f.clone()]) } _ => {} } EventResult::Propagate }); }
    // Closing the window drops everything it holds; the tray stays
    a.window().on_close_requested(|| { later(0, close); slint::CloseRequestResponse::HideWindow });
    APP.with_borrow_mut(|x| *x = Some(a.clone_strong())); if let Some((w, h)) = std::env::args().skip_while(|x| x != "--size").nth(1).and_then(|s| { let (w, h) = s.split_once('x')?; Some((w.parse().ok()?, h.parse().ok()?)) }) { a.window().set_size(slint::PhysicalSize::new(w, h)) }
    if shell::route().is_empty() { shell::go("/today") } shell::enter_now(); shell::fill(&a); a.show().expect("show"); shell::give_back();
}
fn over(on: bool) { if let Some(a) = app() { a.global::<Video>().set_over(on && video::takes_pictures()) } }
pub fn close() {
    if matches!(shell::part(0).as_str(), "video") { video::leave() }
    player::close(); let old = APP.with_borrow_mut(|a| a.take()); if let Some(a) = &old { let _ = a.hide(); } drop(old);
    ROWS.with_borrow_mut(|r| r.clear()); store::forget(); pics::forget(); shell::give_back();
}
pub fn quit() { close(); let _ = slint::quit_event_loop(); }

pub fn start(route: Option<String>) {
    unsafe { libc::mallopt(libc::M_MMAP_THRESHOLD, 128 << 10); libc::mallopt(libc::M_TRIM_THRESHOLD, 128 << 10); libc::mallopt(libc::M_ARENA_MAX, 2); }
    if let Some(r) = route { shell::go(&r) }
    open();
    let _ = std::thread::Builder::new().stack_size(256 << 10).name("events".into()).spawn(|| loop {
        let _ = net::events(|n, d| { let n = n.to_string(); let _ = slint::invoke_from_event_loop(move || if app().is_some() { if n.is_empty() { shell::link(true) } else { store::event(&n, d) } }); });
        let _ = slint::invoke_from_event_loop(|| shell::link(false)); std::thread::sleep(std::time::Duration::from_secs(2));
    });
    slint::run_event_loop_until_quit().expect("event loop");
}
