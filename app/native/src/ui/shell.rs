//! The frame around every screen: rail, routes, keys, toasts, dialogs.
use super::*;
use crate::json::or;
use std::time::{Duration, Instant};

pub const NAV: [(&str, &str, &str); 8] = [("today", "Today", "t"), ("videos", "Videos", "v"), ("shorts", "Shorts", "s"), ("ideas", "Ideas", "i"), ("channel", "Channel", "c"), ("jobs", "Jobs", "j"), ("commands", "All commands", "a"), ("settings", "Settings", "e")];
#[derive(Default)] pub struct Ask { pub title: String, pub body: String, pub list: Vec<String>, pub yes: String, pub no: String, pub danger: bool }
#[derive(Default)] pub struct Say { pub title: String, pub body: String, pub error: bool, pub route: String, pub undo: Option<Box<dyn FnOnce()>> }
struct Shown { id: i32, say: Say }
struct State { route: Vec<String>, before: Vec<Vec<String>>, g: Option<Instant>, toasts: Vec<Shown>, answer: Option<Box<dyn FnOnce(bool)>>, idea: Option<Value>, link: bool, hits: Vec<Goes> }
#[derive(Clone)] enum Goes { Route(String), Over(&'static str), Refresh(&'static str, &'static str), Theme(&'static str), Update }
thread_local! { static S: RefCell<State> = const { RefCell::new(State { route: vec![], before: vec![], g: None, toasts: vec![], answer: None, idea: None, link: true, hits: vec![] }) }; }

// ── Routes ─────────────────────────────────────────────────────────────────
pub fn route() -> Vec<String> { S.with_borrow(|s| s.route.clone()) }
pub fn part(n: usize) -> String { S.with_borrow(|s| s.route.get(n).cloned().unwrap_or_default()) }
fn page_of(r: &[String]) -> &'static str { let f = r.first().map_or("", |x| x); if f == "video" { return if r.get(2).is_some_and(|t| t == "upload") { "upload" } else { "video" } } NAV.iter().find(|n| n.0 == f).map_or("today", |n| n.0) }
pub fn go(to: &str) {
    let r: Vec<String> = to.trim_start_matches(['#', '/']).split('?').next().unwrap_or("").split('/').filter(|x| !x.is_empty()).map(net::dec).collect();
    let r = if r.is_empty() { vec!["today".into()] } else { r }; let old = route(); if r == old { return }
    S.with_borrow_mut(|s| { s.before.push(old); if s.before.len() > 40 { s.before.remove(0); } });
    turn(r)
}
pub fn back() { if let Some(r) = S.with_borrow_mut(|s| s.before.pop()) { turn(r) } }
fn turn(r: Vec<String>) {
    let Some(a) = app() else { return S.with_borrow_mut(|s| s.route = r) }; let old = route(); let (was, now) = (page_of(&old), page_of(&r)); let other = was != now || (matches!(now, "video" | "upload") && old.get(1) != r.get(1));
    today::hide_why(&a); if other { if a.global::<Shell>().get_over() == "script" { over("") } leave(was); store::turn(); pics::turn(); zoom::turn(&a); }
    S.with_borrow_mut(|s| s.route = r.clone());
    if other { enter(now); let d = a.global::<Do>(); d.set_scroll_key(-2); d.set_scroll_tick(d.get_scroll_tick().wrapping_add(1)); d.set_tip_on(false); a.invoke_refocus() }
    fill(&a); if other { later(900, give_back) }
}
/// Free what a screen held once it's gone.
fn leave(page: &str) { player::close(); jobs::log(None); match page { "video" | "upload" => video::leave(), "shorts" => shorts::leave(), _ => {} } drop_rows(&format!("{page}/")) }
/// The window is gone: nothing of it may be called any more.
pub fn closed() { S.with_borrow_mut(|s| { s.toasts.clear(); s.answer = None; s.idea = None; s.hits = vec![]; s.g = None }) }
pub fn enter_now() { enter(page_of(&route())) }
fn enter(page: &str) { match page { "videos" => videos::enter(), "video" | "upload" => video::enter(), "shorts" => shorts::enter(), "ideas" => ideas::enter(), "channel" => channel::enter(), "jobs" => jobs::enter(), "commands" => commands::enter(), _ => {} } }
pub fn give_back() { unsafe { libc::malloc_trim(0); } }
/// With the window closed most of the program isn't used: let go of the pages of its code. What the tray needs is read again.
pub fn give_back_code() {
    let (Ok(exe), Ok(maps)) = (std::env::current_exe(), std::fs::read_to_string("/proc/self/maps")) else { return }; let exe = exe.to_string_lossy();
    for l in maps.lines().filter(|l| l.contains(" r-xp ") && l.ends_with(&*exe)) { if let Some((a, b)) = l.split(' ').next().and_then(|r| r.split_once('-')).and_then(|(a, b)| Some((usize::from_str_radix(a, 16).ok()?, usize::from_str_radix(b, 16).ok()?))) { unsafe { libc::madvise(a as *mut _, b - a, libc::MADV_DONTNEED); } } }
}

// ── What the engine says ───────────────────────────────────────────────────
pub fn fill(a: &App) {
    let sh = a.global::<Shell>(); let st = store::data("/api/state"); let r = route(); let page = page_of(&r);
    if st.is_none() { if let Some(e) = store::error("/api/state") { sh.set_trouble(if e.status == 0 { "The Phantom engine doesn't answer. Starting it takes a few seconds. If it stays off, run: systemctl --user restart phantom-app".into() } else { e.text.into() }) } } else { sh.set_trouble("".into()) }
    let null = Value::Null; let st = st.as_deref().unwrap_or(&null); let jobs = st.a("jobs"); let count = |k: &str| st["counts"].i(k) as i32;
    let asks = jobs.iter().filter(|j| j.s("status") == "needs_answer").count(); let nav = |n: &(&str, &str, &str)| NavItem { key: n.0.into(), label: n.1.into(), tip: format!("{} (G {})", n.1, n.2.to_uppercase()).into(), count: count(n.0), hot: n.0 == "jobs" && asks > 0 };
    sh.set_top(rows("nav", NAV[..6].iter().map(nav).collect())); sh.set_bottom(rows("nav2", NAV[6..].iter().map(nav).collect()));
    sh.set_running(rows("running", jobs.iter().filter(|j| j.s("status") == "running").take(2).map(|j| RunningJob { id: j.s("id").into(), title: j.s("title").into(), progress: j.f("progress").unwrap_or(-1.) as f32 }).collect()));
    let (m, peer) = (&st["machine"], &st["machine"]["peer"]); let away = m.s("role") == "laptop" && peer.is_object() && !peer.b("online");
    sh.set_has_machine(m.is_object()); sh.set_away(away); sh.set_peer_off(away); sh.set_peer_name(peer.s("name").into());
    let (name, note) = if m.b("demo") { ("Demo data".into(), "nothing here is real".into()) } else { (m.s("name").to_string(), if peer.is_object() { format!("{} {}", peer.s("name"), if peer.b("online") { "connected" } else { "offline" }) } else if m.s("role") == "pc" { "this PC".into() } else { "this laptop".to_string() }) };
    sh.set_machine(name.into()); sh.set_machine_note(note.into());
    let u = &m["app"]["next"]; let v = u.s("version"); sh.set_update(v.into()); sh.set_update_state(u.s("state").into());
    sh.set_update_tip(match u.s("state") { "failed" => format!("Version {v} wasn't installed. See why"), "running" => format!("Installing version {v}"), "waiting" => format!("Version {v} is installed when the running work is done"), _ => format!("Install version {v}. The app closes for a moment and comes back") }.into());
    if m.is_object() { setup::updated(m["app"].s("version")) }
    let waits = jobs.iter().filter(|j| j.s("status") == "waiting_pc").count();
    if away { sh.set_peer_note(format!("Last seen {}. Ideas and Shorts picks still save here. Processing and rendering wait for it{}. Videos can't be changed until it's back.", format::ago(peer.s("last_seen")), if waits > 0 { format!(" ({waits} waiting)") } else { String::new() }).into()) }
    let title = match page { "video" | "upload" => r.get(1).cloned().unwrap_or_default(), p => NAV.iter().find(|n| n.0 == p).map_or("Phantom", |n| n.1).to_string() };
    a.set_heading(if page == "today" && count("today") > 0 { format!("{title} ({})", count("today")) } else { title }.into());
    sh.set_lost(!S.with_borrow(|s| s.link));
    match page { "today" => today::fill(a, st), "videos" => videos::fill(a, st), "video" | "upload" => video::fill(a, st), "shorts" => shorts::fill(a), "ideas" => ideas::fill(a), "channel" => channel::fill(a), "jobs" => jobs::fill(a), "commands" => commands::fill(a), "settings" => setup::fill(a, st), _ => {} }
    sh.set_page(page.into());
    if sh.get_over() == "palette" { search(a) }
}
pub fn link(up: bool) {
    let was = S.with_borrow_mut(|s| std::mem::replace(&mut s.link, up)); if up && !was { store::invalidate(|_| true) } refresh();
}

// ── Toasts and questions ───────────────────────────────────────────────────
pub fn toast(say: Say) {
    let id = next_id() as i32; let wait = if say.error { 9000 } else if say.undo.is_some() { 7000 } else { 5000 };
    S.with_borrow_mut(|s| { let n = s.toasts.len(); if n > 2 { s.toasts.drain(..n - 2); } s.toasts.push(Shown { id, say }) }); toasts(); later(wait, move || { take(id); });
}
fn take(id: i32) -> Option<Say> { let t = S.with_borrow_mut(|s| s.toasts.iter().position(|t| t.id == id).map(|i| s.toasts.remove(i).say)); if t.is_some() { toasts() } t }
fn toasts() { if let Some(a) = app() { let list = S.with_borrow(|s| s.toasts.iter().map(|t| Toast { id: t.id, title: (&t.say.title).into(), body: (&t.say.body).into(), error: t.say.error, undo: t.say.undo.is_some(), route: (&t.say.route).into() }).collect()); a.global::<Shell>().set_toasts(rows("toasts", list)) } }
pub fn note(title: &str, body: &str) { toast(Say { title: title.into(), body: body.into(), ..Default::default() }) }
pub fn toast_to(title: &str, body: &str, route: &str) { toast(Say { title: title.into(), body: body.into(), route: route.into(), ..Default::default() }) }
pub fn bad(title: &str) { toast(Say { title: title.into(), error: true, ..Default::default() }) }
pub fn oops(e: &Fail) { bad(&e.text) }
pub fn confirm(q: Ask, done: impl FnOnce(bool) + 'static) {
    let Some(a) = app() else { return }; let sh = a.global::<Shell>(); S.with_borrow_mut(|s| s.answer = Some(Box::new(done)));
    sh.set_ask_title(q.title.into()); sh.set_ask_body(q.body.into()); sh.set_ask_list(rows("ask", q.list.iter().map(SharedString::from).collect())); sh.set_ask_yes(or(&q.yes, "OK").into()); sh.set_ask_no(or(&q.no, "Cancel").into()); sh.set_ask_danger(q.danger); over("confirm")
}
pub fn over(what: &str) {
    let Some(a) = app() else { return }; a.global::<Do>().set_modal(!what.is_empty()); let sh = a.global::<Shell>();
    let was = sh.get_over(); if was == what { return } today::hide_why(&a); sh.set_over(what.into()); if was == "script" { read::closed_now(&a) } zoom::aside_for(&a, !what.is_empty()); if what.is_empty() { a.invoke_refocus() }
    if what == "palette" { sh.set_query("".into()); sh.set_hit_at(0); search(&a) }
}
pub fn new_video(idea: Option<Value>) {
    let Some(a) = app() else { return }; let sh = a.global::<Shell>(); let name: String = idea.as_ref().map_or(String::new(), |i| i.s("idea").lines().next().unwrap_or("").chars().filter(|c| !"\\/:*?\"<>|".contains(*c)).take(80).collect::<String>().trim().into());
    sh.set_new_name(name.into()); sh.set_new_error("".into()); sh.set_new_from_idea(idea.is_some()); S.with_borrow_mut(|s| s.idea = idea); over("new")
}
fn create() {
    let Some(a) = app() else { return }; let sh = a.global::<Shell>(); let name = sh.get_new_name().trim().to_string(); if name.is_empty() { return sh.set_new_error("Give it a name first.".into()) }
    let mut body = json!({ "name": name }); if let Some(i) = S.with_borrow(|s| s.idea.as_ref().map(|i| i["id"].clone())) { body["idea_id"] = i }
    api("POST", "/api/projects", Some(body), move |r| match r {
        Ok(r) => { store::load("/api/projects"); over(""); go(&video_route(or(or(r.s("id"), r["project"].s("id")), &name), "outline")) }
        Err(e) => if let Some(a) = app() { a.global::<Shell>().set_new_error(e.text.into()) }
    })
}

// ── Go to anything ─────────────────────────────────────────────────────────
fn search(a: &App) {
    let sh = a.global::<Shell>(); let q = sh.get_query().to_lowercase(); let words: Vec<&str> = q.split_whitespace().collect(); let data = store::data("/api/projects");
    let hit = |text: &str, kind: &str, icon: &str| Hit { text: text.into(), kind: kind.into(), icon: icon.into(), ..Default::default() }; let mut all: Vec<(Hit, String, Goes)> = vec![];
    for (k, label, key) in NAV { let mut h = hit(label, "Screen", k); h.key1 = "G".into(); h.key2 = key.to_uppercase().into(); all.push((h, String::new(), Goes::Route(format!("/{k}")))) }
    for (text, icon, to) in [("New video", "plus", Goes::Over("new")), ("Add your own idea", "ideas", Goes::Over("idea")), ("Custom outline", "folder", Goes::Over("outline")), ("Approve rendered Shorts", "shorts", Goes::Route("/shorts/approve".into())), ("Refresh channel numbers", "refresh", Goes::Refresh("channel", "Refreshing channel numbers")), ("Refresh ideas and Shorts", "refresh", Goes::Refresh("sheets", "Refreshing ideas and Shorts")), ("Keyboard shortcuts", "keys", Goes::Over("keys"))] {
        let mut h = hit(text, "Action", icon); if icon == "keys" { h.key1 = "?".into() } all.push((h, String::new(), to)) }
    if let Some(v) = store::data("/api/state").map(|s| s["machine"]["app"]["next"].s("version").to_string()).filter(|v| !v.is_empty()) { all.push((hit(&format!("Update to version {v}"), "Action", "refresh"), String::new(), Goes::Update)) }
    let theme = look::now(); for (k, text, icon) in look::PICKS { if k != theme { all.push((hit(text, "Action", icon), "mode".into(), Goes::Theme(k))) } }
    if let Some(d) = &data { for p in d.a("projects") { let mut h = hit(or(p.s("title"), p.s("name")), p.s("stage_name"), "image"); h.video = true; h.thumb = p.s("thumb").into(); all.push((h, p.s("name").into(), Goes::Route(video_route(p.s("id"), "")))) } }
    let mut hits: Vec<(u8, (Hit, String, Goes))> = all.into_iter().filter_map(|x| { let t = format!("{} {}", x.0.text, x.1).to_lowercase(); words.iter().all(|w| t.contains(w)).then(|| (if words.first().is_some_and(|w| t.starts_with(w)) { 0 } else if words.first().is_some_and(|w| t.contains(&format!(" {w}"))) { 1 } else { 2 }, x)) }).collect();
    hits.sort_by_key(|h| h.0); hits.truncate(40);
    S.with_borrow_mut(|s| s.hits = hits.iter().map(|h| h.1.2.clone()).collect()); sh.set_hits(rows("hits", hits.into_iter().map(|h| h.1.0).collect()));
}
fn pick(i: i32) {
    let to = S.with_borrow(|s| s.hits.get(i.max(0) as usize).cloned()); over("");
    match to { Some(Goes::Route(r)) => go(&r), Some(Goes::Over("new")) => new_video(None), Some(Goes::Over("idea")) => ideas::add(), Some(Goes::Over("outline")) => read::choose(), Some(Goes::Over(o)) => over(o), Some(Goes::Theme(t)) => look::set(t), Some(Goes::Update) => setup::update(), Some(Goes::Refresh(w, say)) => tell("POST", "/api/refresh", json!({ "what": w }), move |_| note(say, "")), None => {} }
}

// ── Full screen ────────────────────────────────────────────────────────────
// F11 is for the whole app. The script and the video fill the screen while they're open; after them the window is as it was, unless F11 made it small meanwhile.
thread_local! { static WAS_FULL: Cell<bool> = const { Cell::new(false) }; }
pub fn full_screen() { if let Some(a) = app() { a.window().set_fullscreen(!a.window().is_fullscreen()) } }
pub fn fill_screen(a: &App, on: bool) { let w = a.window(); if on { WAS_FULL.set(w.is_fullscreen()); w.set_fullscreen(true) } else { w.set_fullscreen(WAS_FULL.get() && w.is_fullscreen()) } }

// ── Keys ───────────────────────────────────────────────────────────────────
fn name_of(t: &str) -> String {
    use slint::platform::Key::*;
    for (k, n) in [(Escape, "Escape"), (Return, "Enter"), (LeftArrow, "ArrowLeft"), (RightArrow, "ArrowRight"), (UpArrow, "ArrowUp"), (DownArrow, "ArrowDown"), (Backspace, "Backspace"), (Delete, "Delete"), (Home, "Home"), (End, "End"), (PageUp, "PageUp"), (PageDown, "PageDown"), (Tab, "Tab")] { if *t == *SharedString::from(k) { return n.into() } }
    t.to_lowercase()
}
/// The dialog first, then a pending "g", then the screen, then what works anywhere.
fn key(a: &App, text: &str, ctrl: bool, alt: bool) -> bool {
    let k = name_of(text); let sh = a.global::<Shell>(); let over_now = sh.get_over();
    if ctrl && let Some(by) = match k.as_str() { "+" | "=" => Some(1), "-" | "_" => Some(-1), "0" => Some(0), _ => None } { zoom::step(by); return true }
    if ctrl && k == "k" { over(if over_now == "palette" { "" } else { "palette" }); return true }
    if !over_now.is_empty() { return false }
    if k == "Escape" && today::hide_why(a) { return true }
    if alt { if k == "ArrowLeft" { back(); return true } return false }
    if !ctrl {
        if S.with_borrow_mut(|s| s.g.take()).is_some_and(|g| g.elapsed() < Duration::from_secs(1)) && let Some(n) = NAV.iter().find(|n| n.2 == k) { go(&format!("/{}", n.0)); return true }
        if page_of(&route()) == "shorts" { if shorts::key(&k) { return true } } else if player::key(&k) { return true }
        let done = match page_of(&route()) { "videos" => videos::key(&k), "video" | "upload" => video::key(&k), "ideas" => ideas::key(&k), _ => false }; if done { return true }
        let scroll = match k.as_str() { "PageDown" | " " => 1, "PageUp" => -1, "End" => 2, "Home" => -2, "ArrowDown" => 3, "ArrowUp" => -3, _ => 0 };
        if scroll != 0 { let d = a.global::<Do>(); d.set_scroll_key(scroll); d.set_scroll_tick(d.get_scroll_tick().wrapping_add(1)); return true }
        match k.as_str() { "?" => over("keys"), "g" => S.with_borrow_mut(|s| s.g = Some(Instant::now())), "/" => { let d = a.global::<Do>(); d.set_find_tick(d.get_find_tick().wrapping_add(1)) } _ => return false }
        return true
    }
    if k == "r" && video::reads() { read::open(&part(1)); return true }
    if k == "v" && video::takes_pictures() { super::paste(); return true }
    if k == "z" { match page_of(&route()) { "shorts" => { shorts::back(); return true } "ideas" => { ideas::back(); return true } _ => {} } }
    if k == "q" { super::quit(); return true } if k == "w" { super::close(); return true }
    false
}
pub fn open_url(u: &str) { if u.starts_with("https://") || u.starts_with("http://") { let _ = std::process::Command::new("xdg-open").arg(u).stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()).spawn().map(|mut c| std::thread::Builder::new().stack_size(64 << 10).spawn(move || c.wait())); } }

pub fn wave(w: f32) -> String { let mut d = String::new(); let mut x = 2f32; while x <= w { d += &format!("{}{x} {:.1} ", if d.is_empty() { 'M' } else { 'L' }, 8. - 5. * ((x - 2.) / 4.8).sin()); x += 2. } d }
fn sheet() -> ModelRc<SheetPart> {
    let part = |i: usize, title: &str, r: &[(&str, &str)]| SheetPart { title: title.into(), rows: rows(&format!("keys/{i}"), r.iter().map(|(k, t)| { let (a, b) = k.split_once(' ').unwrap_or((k, "")); SheetRow { k1: a.into(), k2: b.into(), text: (*t).into() } }).collect()) };
    let nav: Vec<(String, &str)> = NAV.iter().map(|n| (format!("G {}", n.2.to_uppercase()), n.1)).collect(); let nav: Vec<(&str, &str)> = nav.iter().map(|(k, t)| (k.as_str(), *t)).collect();
    rows("keys", vec![part(0, "Anywhere", &[("Ctrl K", "Go to anything"), ("?", "This list"), ("/", "Search on this screen"), ("Esc", "Close or leave"), ("Ctrl +−", "Zoom, also with the wheel"), ("Ctrl 0", "Back to normal size"), ("F11", "Full screen"), ("Ctrl R", "Read the outline, big")]), part(1, "Go to", &nav),
        part(2, "Player", &[("Space", "Play or pause"), ("← →", "Back or forward 5 s"), (", .", "One frame"), ("N P", "Next or previous mark"), ("I O", "Start or end a cut (Cuts)")]),
        part(3, "Shorts", &[("S", "Select or approve"), ("D", "Discard or reject"), ("J K", "Next or previous"), ("E", "Edit the title"), ("Z", "Undo")]), part(4, "Ideas", &[("Y N", "Yes or no"), ("M", "Maybe"), ("R", "Add a reason"), ("A", "Add your own"), ("J K", "Next or previous"), ("Z", "Undo")]), part(5, "Reading an outline", &[("Space ↑", "Next or last line"), ("+ −", "Bigger or smaller words"), ("F", "Light up one line or all")])])
}
pub fn hook(a: &App) {
    // Which font "monospace" is on this computer; the toolkit doesn't ask
    aside(|| std::process::Command::new("fc-match").args(["-f", "%{family[0]}", "monospace"]).output().map(|o| String::from_utf8_lossy(&o.stdout).into_owned()).unwrap_or_default(), |f| if let Some(a) = app() && !f.is_empty() { a.global::<Win>().set_mono(f.into()) });
    let d = a.global::<Do>(); d.on_go(|r| go(&r)); d.on_close_over(|| over("")); d.on_open_url(|u| open_url(&u)); d.on_blur(|| if let Some(a) = app() { a.invoke_refocus() }); let g = a.global::<Draw>(); g.on_wave(|w| wave(w).into()); let half = |v: &str, n: usize| SharedString::from(v.split('T').nth(n).unwrap_or(""));
    g.on_day_of(move |v| half(&v, 0)); g.on_time_of(move |v| half(&v, 1)); g.on_time(|t| format::hhmm(&t).unwrap_or_default().into()); g.on_long(|t| t.chars().count() > 3); g.on_day_name(|v| { let d = v.split('T').next().unwrap_or("").to_string(); format::days(&d).into_iter().find(|x| x.0 == d).map_or("".into(), |x| x.1.into()) });
    g.on_days(|v, empty| { let d = v.split('T').next().unwrap_or("").to_string(); let first = (!empty.is_empty()).then(|| (String::new(), empty.to_string())); options("days", first.into_iter().chain(format::days(&d))) });
    let w = a.as_weak(); d.on_key(move |t, c, alt, _| w.upgrade().is_some_and(|a| key(&a, &t, c, alt)));
    let s = a.global::<Shell>(); s.set_keys(sheet()); s.on_nav(|k| go(&format!("/{k}"))); s.on_new_video(|| new_video(None)); s.on_find(|| over("palette")); s.on_closed(|| over("")); s.on_create(create); s.on_pick(pick); s.on_retry(|| store::load("/api/state"));
    let w = a.as_weak(); s.on_searched(move |_| if let Some(a) = w.upgrade() { search(&a) });
    s.on_update_now(|| match store::peek("/api/state").map_or(String::new(), |s| s["machine"]["app"]["next"].s("state").into()).as_str() { "ready" => setup::update(), _ => go("/settings") });
    s.on_look_for_peer(|| { let n = store::peek("/api/state").map_or(String::new(), |s| s["machine"]["peer"].s("name").into()); tell("POST", "/api/refresh", json!({ "what": "peer" }), move |_| note(&format!("Looking for {n}"), "")) });
    s.on_answer(|y| { let f = S.with_borrow_mut(|s| s.answer.take()); over(""); if let Some(f) = f { f(y) } });
    s.on_toast_undo(|id| if let Some(f) = take(id).and_then(|t| t.undo) { f() }); s.on_toast_open(|id| if let Some(t) = take(id) { go(&t.route) }); s.on_toast_close(|id| { take(id); });
}
