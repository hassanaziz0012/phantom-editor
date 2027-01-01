//! The window and the tray icon. They show what the engine knows and hold nothing of their own but what's being typed.
pub mod format; pub mod store; pub mod pics; pub mod player; pub mod shell; pub mod today; pub mod videos; pub mod video; pub mod shorts; pub mod ideas; pub mod channel; pub mod jobs; pub mod commands; pub mod setup; pub mod zoom; pub mod read; pub mod look; mod portal;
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
            if action.s("path").ends_with("/skip-broll") { return videos::skip_broll(item.s("project"), true) }
            if action.s("path").ends_with("/keep") { return videos::keep(&net::dec(action.s("path").trim_start_matches("/api/projects/").trim_end_matches("/keep")), action["body"].b("keep")) } go(action)
        }
        _ => {}
    }
}
pub fn open_on(id: &str, what: &str) { tell("POST", format!("{}/open", project_path(id)), json!({ "what": what }), |_| {}) }

// ── What the window remembers ──────────────────────────────────────────────
fn choices() -> std::path::PathBuf { std::env::var_os("PHANTOM_APP_CONFIG_DIR").map_or_else(|| std::path::PathBuf::from(std::env::var_os("HOME").unwrap_or_default()).join(".config/phantom"), Into::into).join("window.json") }
fn remembered() -> Value { std::fs::read(choices()).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).filter(Value::is_object).unwrap_or_else(|| json!({})) }
pub fn settings(k: &str) -> String { remembered().s(k).into() }
fn remember(f: impl FnOnce(&mut Value)) { let (file, mut all) = (choices(), remembered()); f(&mut all); if let Some(d) = file.parent() { let _ = std::fs::create_dir_all(d); } let part = file.with_extension("tmp"); if std::fs::write(&part, all.to_string()).is_ok() { let _ = std::fs::rename(part, file); } }
pub fn set_setting(k: &str, v: &str) { remember(|all| all[k] = v.into()) }

/// A picture from the clipboard, or picture files copied in a file manager.
fn paste() {
    let id = video::id(); aside(|| {
        let mut c = arboard::Clipboard::new().ok()?;
        if let Ok(i) = c.get_image() { let mut png = vec![]; let (w, h) = (i.width as u32, i.height as u32); image::ImageEncoder::write_image(image::codecs::png::PngEncoder::new(&mut png), &i.bytes, w, h, image::ExtendedColorType::Rgba8).ok()?; return Some((vec![("pasted.png".to_string(), png)], vec![])) }
        Some((vec![], c.get_text().ok()?.lines().filter_map(|l| Some(std::path::PathBuf::from(net::dec(l.trim().strip_prefix("file://")?)))).collect::<Vec<_>>()))
    }, |r| if let Some((pics, files)) = r { if pics.is_empty() { video::add_files(id, files) } else { video::add_pictures(id, pics) } })
}

// ── Opening and closing ────────────────────────────────────────────────────
fn over(on: bool) { if let Some(a) = app() { a.global::<Video>().set_over(on && video::takes_pictures()) } }
/// Only ever called because he asked: this is the one place the window is raised.
pub fn open(route: &str) {
    let new = route == "/new"; if !route.is_empty() && !new { shell::go(route) }
    if let Some(a) = app() { a.window().set_minimized(false); let _ = a.show(); use slint::winit_030::WinitWindowAccessor; a.window().with_winit_window(|w| w.focus_window()); if new { shell::new_video(None) } return refresh() }
    let a = App::new().unwrap_or_else(|x| { eprintln!("The window can't open here: {x}"); std::process::exit(1) }); look::hook(&a); zoom::hook(&a); read::hook(&a); pics::hook(&a); shell::hook(&a); player::hook(&a); today::hook(&a); videos::hook(&a); video::hook(&a); shorts::hook(&a); ideas::hook(&a); channel::hook(&a); jobs::hook(&a); commands::hook(&a); setup::hook(&a);
    { use slint::winit_030::{WinitWindowAccessor, EventResult, winit::event::WindowEvent}; let me = a.as_weak(); a.window().on_winit_window_event(move |_, e| { match e { WindowEvent::HoveredFile(_) => over(true), WindowEvent::HoveredFileCancelled => over(false), WindowEvent::Focused(true) => if let Some(a) = me.upgrade() { look::frame(&a) }, WindowEvent::DroppedFile(f) => { over(false); if video::takes_pictures() { video::add_files(video::id(), vec![f.clone()]) } } _ => {} } me.upgrade().map_or(EventResult::Propagate, |a| zoom::event(&a, e)) }); }
    let r = remembered(); let (w, h) = arg("--size").and_then(|s| { let (w, h) = s.split_once('x')?; Some((w.parse().ok()?, h.parse().ok()?)) }).unwrap_or((r.f("width").unwrap_or(1280.) as f32, r.f("height").unwrap_or(820.) as f32)); a.window().set_size(slint::LogicalSize::new(w.max(640.), h.max(480.))); if r.b("maximized") { a.window().set_maximized(true) }
    // Closing the window drops everything it holds; the tray stays
    a.window().on_close_requested(|| { later(0, close); slint::CloseRequestResponse::HideWindow });
    APP.with_borrow_mut(|x| *x = Some(a.clone_strong())); if shell::route().is_empty() { shell::go("/today") } shell::enter_now(); shell::fill(&a); a.show().expect("show"); let _ = std::fs::write(open_note(), ""); shell::give_back(); if new { shell::new_video(None) }
    // The engine is a service of its own; wake it if it isn't there
    aside(|| { let up = || net::raw("GET", "/api/state", "", None).is_ok(); if up() { return true } let _ = std::process::Command::new("systemctl").args(["--user", "start", "phantom-app.service"]).output(); for _ in 0..40 { if up() { return true } std::thread::sleep(std::time::Duration::from_millis(500)) } false }, |up| if up { store::load("/api/state") });
}
pub fn close() {
    let Some(a) = app() else { return }; let (max, s) = (a.window().is_maximized(), a.window().size().to_logical(zoom::base(&a))); if arg("--size").is_none() && !a.window().is_fullscreen() { remember(|r| { if !max { r["width"] = s.width.round().into(); r["height"] = s.height.round().into() } r["maximized"] = max.into() }) }
    match shell::part(0).as_str() { "video" => video::leave(), "shorts" => shorts::leave(), _ => {} }
    player::close(); let _ = std::fs::remove_file(open_note()); let _ = a.hide(); drop(a); APP.with_borrow_mut(|a| a.take()); shell::closed();
    ROWS.with_borrow_mut(|r| r.clear()); store::forget(); pics::forget(); zoom::forget(); shell::give_back(); later(1500, || { shell::give_back(); if app().is_none() { shell::give_back_code() } })
}
pub fn quit() { close(); let _ = slint::quit_event_loop(); }
fn arg(name: &str) -> Option<String> { std::env::args().skip_while(|a| a != name).nth(1) }

/// One window and one tray icon: a second start only tells the first what's wanted.
fn door() -> std::path::PathBuf { std::env::var_os("XDG_RUNTIME_DIR").map_or_else(std::env::temp_dir, Into::into).join(format!("phantom-window-{}.sock", net::PORT.load(std::sync::atomic::Ordering::Relaxed))) }
/// There while the window is open: an update brings it back (app/shell/update-app.sh).
fn open_note() -> std::path::PathBuf { door().with_extension("open") }
fn knock(what: &str) -> bool { use std::io::Write; std::os::unix::net::UnixStream::connect(door()).and_then(|mut s| s.write_all(format!("{what}\n").as_bytes())).is_ok() }
fn listen() {
    let _ = std::fs::remove_file(door()); let Ok(l) = std::os::unix::net::UnixListener::bind(door()) else { return };
    let _ = std::thread::Builder::new().stack_size(128 << 10).name("door".into()).spawn(move || for s in l.incoming().flatten() { let _ = s.set_read_timeout(Some(std::time::Duration::from_secs(1))); let mut t = String::new(); if std::io::BufRead::read_line(&mut std::io::BufReader::new(s), &mut t).is_ok() { let t = t.trim().to_string(); let _ = slint::invoke_from_event_loop(move || match t.as_str() { "--quit" => quit(), "--quit-window" => close(), "--tray" => {} r => open(r) }); } });
}

pub fn start(args: &[String]) {
    let has = |a: &str| args.iter().any(|x| x == a); let route = args.iter().find(|a| a.starts_with(['/', '#'])).map_or("", |r| r.trim_start_matches('#')); let what = if has("--quit") { "--quit" } else if has("--quit-window") { "--quit-window" } else if has("--tray") { "--tray" } else { route };
    if knock(what) || what.starts_with("--quit") { return }
    unsafe { libc::mallopt(libc::M_MMAP_THRESHOLD, 128 << 10); libc::mallopt(libc::M_TRIM_THRESHOLD, 128 << 10); libc::mallopt(libc::M_ARENA_MAX, 2); }
    let _ = slint::BackendSelector::new().with_winit_custom_application_handler(zoom::Late).select();
    let _ = slint::set_xdg_app_id("phantom"); listen();
    let tray = Tray::new().ok().filter(|t| t.show().is_ok()); if let Some(t) = &tray { t.on_open(|r| open(&r)); t.on_leave(quit); count(t.as_weak()) }
    if !has("--tray") { open(route) }
    let _ = std::thread::Builder::new().stack_size(256 << 10).name("events".into()).spawn(|| loop {
        let _ = net::events(|n, d| { let n = n.to_string(); let _ = slint::invoke_from_event_loop(move || if n.is_empty() { shell::link(true) } else if app().is_some() { store::event(&n, d) }); });
        let _ = slint::invoke_from_event_loop(|| shell::link(false)); std::thread::sleep(std::time::Duration::from_secs(2));
    });
    slint::run_event_loop_until_quit().expect("event loop"); let _ = std::fs::remove_file(door());
}
/// The number in the tray's menu, looked up every two minutes.
fn count(t: slint::Weak<Tray>) {
    api("GET", "/api/state", None, move |r| { let Some(tray) = t.upgrade() else { return }; tray.set_waiting(match r { Err(_) => "Today: engine off".into(), Ok(s) => match s["counts"].i("today") { 0 => "Today: nothing waiting".into(), n => format!("Today: {n} waiting") } }.into()); later(120_000, move || count(t)) })
}
