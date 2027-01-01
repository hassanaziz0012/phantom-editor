//! Light or dark, autopilot, notifications, machines.
use super::*;
use crate::json::or;

const PATH: &str = "/api/settings";
const AUTO: [(&str, &str, &str); 4] = [("refresh", "Keep numbers fresh", "Checks the channel, the sheets and your folders in the background."), ("process", "Process new recordings", "Starts on its own when a recording is filed and any mistakes are cut."), ("plan_shorts", "Find Shorts", "Asks Claude for candidates after each upload."), ("fetch_ideas", "Fetch ideas", "Collects new video ideas regularly.")];
const TELL: [(&str, &str, &str); 4] = [("jobs", "Jobs", "When something finishes, fails or has a question."), ("upload_window", "Time to upload", "When the last video has gone quiet."), ("underperforming", "Video underperforming", "When a new video gets fewer clicks than usual."), ("daily", "Waiting on you", "One summary a day, only if something waits.")];
const MODES: [(&str, &str); 3] = [("auto", "Decide for itself, with safety checks"), ("acceptEdits", "Edit files, nothing riskier"), ("plan", "Only look and plan")];

const STORAGE: &str = "/api/storage";
const FEW: usize = 6;
thread_local! { static ALL_GOING: Cell<bool> = const { Cell::new(false) }; }
/// About the PC's disk, so on the laptop this shows and changes the PC's.
fn storage(v: &Settings) {
    let d = store::data(STORAGE); v.set_storage(d.is_some()); v.set_storage_trouble(if d.is_none() { store::error(STORAGE).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return }; v.set_delete_finished(d.b("on"));
    let videos = |n: usize| crate::engine::util::count(n, "video"); let (going, kept, gone) = (d.a("going"), d.a("kept"), d.i("deleted") as usize); let mut say = vec![]; if gone > 0 { say.push(format!("{} deleted so far, {} freed.", videos(gone), format::size(d.f("freed")))) } if d.b("on") { say.push(if going.is_empty() { "None is waiting to go.".into() } else { format!("{} waiting to go.", videos(going.len())) }) } say.push(format!("{} free on the disk.", format::size(d.f("free")))); v.set_storage_sum(say.join(" ").into());
    let of = |x: &Value, kept: bool| Going { id: x.s("id").into(), title: x.s("title").into(), note: if kept { "You keep it".to_string() } else { let day = if format::future(x.s("at")) { format!("Deleted on {}", format::date(x.s("at")).map_or(String::new(), format::day_name)) } else { "Deleted at the next look, within hours".into() }; match x.i("undecided") { 0 => day, n => format!("{day}, {} undecided", crate::engine::util::count(n as usize, "clip")) } }.into(), kept };
    let all: Vec<Going> = going.iter().map(|x| of(x, false)).chain(kept.iter().map(|x| of(x, true))).collect(); let n = if ALL_GOING.get() { all.len() } else { all.len().min(FEW) }; v.set_going_more((all.len() - n) as i32); v.set_going(rows("settings/going", all.into_iter().take(n).collect()));
}

const PHONE: &str = "/api/phone";
/// The phones that may come in, and the code for a new one. The door is on the PC, so on the laptop this shows and changes the PC's.
fn phones(v: &Settings) {
    let d = store::data(PHONE); let bad = if d.is_none() { store::error(PHONE).map_or(String::new(), |e| e.text) } else { String::new() }; let Some(d) = d else { v.set_phone_ready(false); v.set_phone_code("".into()); v.set_phones(rows("settings/phones", vec![])); return v.set_phone_trouble(bad.into()) };
    v.set_phone_trouble(d.s("problem").into()); v.set_phone_ready(!d.b("problem")); v.set_phones(rows("settings/phones", d.a("phones").iter().map(|p| Phone { id: p.s("id").into(), name: p.s("name").into(), note: if p.b("seen") { format!("Used {}", format::ago(p.s("seen"))) } else { format!("Paired {}, not used yet", format::ago(p.s("paired"))) }.into() }).collect()));
    let (code, until) = (d["pairing"].s("code"), d["pairing"].s("until")); let code = if format::future(until) { code } else { "" }; if v.get_phone_code() != code && !code.is_empty() && let Some(t) = format::date(until) { later((t - chrono::Local::now()).num_milliseconds().clamp(0, 600_000) as u64 + 500, || store::load(PHONE)) } v.set_phone_code(code.into());
}

/// A change log from GitHub in lines. A line that isn't a point, a heading or empty goes on where the one before it stopped.
fn news(t: &str) -> Vec<News> {
    let mut out: Vec<News> = vec![]; let mut open = false;
    for l in t.lines() {
        let x = l.trim(); let deep = (l.len() - l.trim_start().len()).div_ceil(4).min(3) as i32; if x.is_empty() || x.chars().all(|c| matches!(c, '-' | '*' | '_' | '#' | '=')) { open = false; continue }
        if let Some(p) = ["- ", "* ", "+ ", "• "].iter().find_map(|b| x.strip_prefix(b)) { out.push(News { kind: 2, deep, text: read::plain(p).into() }); open = true }
        else if x.starts_with('#') { out.push(News { kind: 1, deep: 0, text: read::plain(x.trim_start_matches('#')).into() }); open = false }
        else if let Some(b) = out.last_mut().filter(|_| open) { b.text = format!("{} {}", b.text, read::plain(x)).into() }
        else { out.push(News { kind: 0, deep: 0, text: read::plain(x).into() }); open = true }
    }
    out
}
pub fn fill(a: &App, st: &Value) {
    let v = a.global::<Settings>(); let d = store::data(PATH); v.set_trouble(if d.is_none() { store::error(PATH).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return v.set_ready(false) };
    let list = |g: &str, l: &[(&str, &str, &str)]| l.iter().map(|(k, t, n)| Toggle { key: (*k).into(), label: (*t).into(), note: (*n).into(), on: d[g].b(k) }).collect(); v.set_auto(rows("settings/auto", list("autopilot", &AUTO))); v.set_tell(rows("settings/tell", list("notify", &TELL)));
    v.set_daily_at(or(d["notify"].s("daily_at"), "10:30").into()); v.set_daily(d["notify"].b("daily")); v.set_goal(d.i("schedule_goal_per_week") as i32); v.set_model(d["claude"].s("model").into());
    let mode = or(d["claude"].s("permission_mode"), "auto"); let extra = (!MODES.iter().any(|m| m.0 == mode)).then_some((mode, mode)); v.set_modes(options("settings/modes", MODES.iter().copied().chain(extra))); v.set_mode(mode.into()); v.set_mode_name(MODES.iter().find(|m| m.0 == mode).map_or(mode, |m| m.1).into());
    storage(&v); phones(&v); let (m, p) = (&st["machine"], &st["machine"]["peer"]); v.set_me(m.s("name").into()); v.set_me_note(format!("{}{}", if m.s("role") == "pc" { "The PC. Heavy work runs here." } else { "The laptop, this one." }, if m.b("demo") { " Demo data, nothing here is real." } else { "" }).into());
    v.set_has_peer(p.is_object()); v.set_peer(p.s("name").into()); v.set_peer_on(p.b("online")); 
    v.set_peer_note(if p.b("online") { "Connected.".into() } else { format!("Offline, last seen {}.", format::ago(p.s("last_seen"))).into() });
    let u = &m["app"]; let n = &u["next"]; let own = u.s("version"); let (base, extra) = own.split_once('-').unwrap_or((own, "")); // 1.2.3-4-gabc1234: built here from later code
    v.set_version(format!("{}.", match (base, extra) { ("0.0.0" | "", _) => "Built on this computer".into(), (b, "") => format!("Version {b}"), (b, _) => format!("Version {b} and later changes, built on this computer") }).into());
    v.set_next(n.s("version").into()); v.set_next_state(n.s("state").into()); v.set_next_text(n.s("text").into()); v.set_next_news(rows("settings/next", news(n.s("notes"))));
    let w = &u["whats_new"]; let own = news(w.s("notes")); v.set_news_missing(if w.is_null() || !own.is_empty() { "".into() } else if w.b("problem") { format!("The change log couldn't be loaded. {} The app tries again within the hour.", w.s("problem")) } else { "This version has no change log.".into() }.into()); v.set_news_of(w.s("version").into()); v.set_news(rows("settings/news", own));
    v.set_checked(if u.b("problem") { u.s("problem").to_string() } else if u.b("checked") { format!("{} Checked {}.", if n.is_null() { "You have the newest version." } else { "" }, format::ago(u.s("checked"))).trim().into() } else { "Not checked yet.".into() }.into()); v.set_ready(true)
}
/// One click: the engine starts app/shell/update-app.sh, or waits for the work that's running.
pub fn update() {
    tell("POST", "/api/update", json!({ "do": "install" }), |u| { store::load("/api/state"); let n = &u["next"]; let v = n.s("version"); if n["state"] == "waiting" { shell::note(&format!("Version {v} is installed when the running work is done"), "") } else { shell::note(&format!("Installing version {v}"), "The app closes for a moment and comes back.") } })
}
/// Once after an update: say so.
pub fn updated(now: &str) {
    thread_local! { static TOLD: RefCell<String> = const { RefCell::new(String::new()) }; } if now.is_empty() || TOLD.with_borrow(|t| t == now) { return } TOLD.set(now.into()); let was = super::settings("version"); if was == now { return } super::set_setting("version", now);
    if !was.is_empty() && !now.contains('-') { shell::toast_to(&format!("Updated to version {now}"), "See what's new in Settings.", "/settings") }
}
fn save(group: &str, key: &str, x: Value) {
    let part = if group.is_empty() { json!({ key: x }) } else { json!({ group: { key: x } }) }; let (g, k) = (group.to_string(), key.to_string()); store::patch(PATH, move |d| if g.is_empty() { d[k] = x } else { d[g][k] = x });
    api("PATCH", PATH, Some(part), |r| if let Err(e) = r { shell::oops(&e); store::load(PATH) })
}
pub fn hook(a: &App) {
    let v = a.global::<Settings>(); v.on_set_theme(|t| look::set(&t)); v.on_retry(|| store::load(PATH)); v.on_flip(|g, k, on| save(&g, &k, on.into())); v.on_set_daily(|t| save("notify", "daily_at", t.as_str().into())); v.on_set_goal(|n| save("", "schedule_goal_per_week", n.into())); v.on_set_model(|m| save("claude", "model", m.trim().into())); v.on_set_mode(|m| save("claude", "permission_mode", m.as_str().into()));
    v.on_set_delete(|on| { store::patch(STORAGE, move |d| d["on"] = on.into()); api("PATCH", STORAGE, Some(json!({ "on": on })), |r| { if let Err(e) = r { shell::oops(&e) } for p in [STORAGE, "/api/state"] { store::load(p) } }) });
    v.on_keep(|id, on| videos::keep(&id, on)); v.on_see(|id| shell::go(&video_route(&id, ""))); v.on_show_going(|| { ALL_GOING.set(true); refresh() });
    v.on_pair_phone(|| tell("POST", PHONE, json!({ "do": "pair" }), |_| store::load(PHONE))); v.on_stop_pairing(|| tell("POST", PHONE, json!({ "do": "stop" }), |_| store::load(PHONE)));
    v.on_remove_phone(|id, name| { let id = id.to_string(); shell::confirm(shell::Ask { title: format!("Remove {name}?"), body: "That phone can't reach Phantom any more, until you pair it again.".into(), yes: "Remove".into(), danger: true, ..Default::default() }, move |y| if y { tell("POST", PHONE, json!({ "do": "remove", "id": id }), |_| store::load(PHONE)) }) });
    v.on_update(update); v.on_stop_waiting(|| tell("POST", "/api/update", json!({ "do": "wait no more" }), |_| store::load("/api/state")));
    v.on_check(|| { if let Some(a) = app() { a.global::<Settings>().set_checking(true) } api("POST", "/api/update", Some(json!({ "do": "check" })), |r| { if let Some(a) = app() { a.global::<Settings>().set_checking(false) } if let Err(e) = r { shell::oops(&e) } store::load("/api/state") }) });
    v.on_check_peer(|| tell("POST", "/api/refresh", json!({ "what": "peer" }), |_| shell::note("Looking for it now", "")));
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn a_change_log_in_lines() {
        let l = |t: &str| news(t).into_iter().map(|n| (n.kind, n.deep, n.text.to_string())).collect::<Vec<_>>(); let is = |k: i32, d: i32, t: &str| (k, d, t.to_string());
        assert_eq!(l("- One thing\n- **Another**, with `code`"), [is(2, 0, "One thing"), is(2, 0, "Another, with code")]);
        assert_eq!(l("## New\r\n\r\nSome words\r\nthat go on\r\n\r\n* A point\r\n  that goes on\r\n  * below it\r\n---\r\nThe end"), [is(1, 0, "New"), is(0, 0, "Some words that go on"), is(2, 0, "A point that goes on"), is(2, 1, "below it"), is(0, 0, "The end")]);
        assert!(l("").is_empty() && l(" \n\n").is_empty());
    }
}
