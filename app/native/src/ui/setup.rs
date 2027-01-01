//! Light or dark, autopilot, notifications, machines.
use super::*;
use crate::json::or;

const PATH: &str = "/api/settings";
const AUTO: [(&str, &str, &str); 4] = [("refresh", "Keep numbers fresh", "Checks the channel, the sheets and your folders in the background."), ("process", "Process new recordings", "Starts on its own when a recording is filed and any mistakes are cut."), ("plan_shorts", "Find Shorts", "Asks Claude for candidates after each upload."), ("fetch_ideas", "Fetch ideas", "Collects new video ideas regularly.")];
const TELL: [(&str, &str, &str); 4] = [("jobs", "Jobs", "When something finishes, fails or has a question."), ("upload_window", "Time to upload", "When the last video has gone quiet."), ("underperforming", "Video underperforming", "When a new video gets fewer clicks than usual."), ("daily", "Waiting on you", "One summary a day, only if something waits.")];
const MODES: [(&str, &str); 3] = [("auto", "Decide for itself, with safety checks"), ("acceptEdits", "Edit files, nothing riskier"), ("plan", "Only look and plan")];

const ARCHIVE: &str = "/api/archive";
const AGES: [(&str, &str); 4] = [("14", "14 days"), ("30", "30 days"), ("60", "60 days"), ("90", "90 days")];
const KINDS: [(&str, &str, &str); 3] = [("keep", "Keep them as they are", "Only deletes copies, and files Phantom can make again. Often frees close to half."),
    ("small", "Keep smaller copies", "The originals go, so the picture loses a little quality for good. Frees most of the space."), ("delete", "Delete the recording", "It's gone for good, and the video can't be edited again. A smaller copy of the finished video stays.")];
thread_local! { static ALL_AWAY: Cell<bool> = const { Cell::new(false) }; }
const FEW: usize = 5;
/// Storage is about the PC's disk, so on the laptop this shows and changes the PC's settings.
fn storage(v: &Settings) {
    let d = store::data(ARCHIVE); v.set_storage(d.is_some()); v.set_storage_trouble(if d.is_none() { store::error(ARCHIVE).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return };
    let days = d.i("after_days"); let kind = d.s("recordings"); v.set_archive(d.b("on")); v.set_archive_note(format!("{days} days after they go public on YouTube. One that still waits for Shorts or a new thumbnail gets {}.", days * 3).into());
    let age = days.to_string(); let own = format!("{days} days"); let extra = (!AGES.iter().any(|a| a.0 == age)).then_some((age.as_str(), own.as_str())); v.set_ages(options("settings/ages", AGES.iter().copied().chain(extra))); v.set_age(age.as_str().into()); v.set_age_name(own.as_str().into());
    v.set_kinds(options("settings/kinds", KINDS.iter().map(|k| (k.0, k.1)))); let k = KINDS.iter().find(|k| k.0 == kind); v.set_kind(kind.into()); v.set_kind_name(k.map_or("", |k| k.1).into()); v.set_kind_note(k.map_or("", |k| k.2).into());
    let all = d.a("videos"); let freed = all.iter().filter_map(|x| x.f("freed")).sum::<f64>(); let free = format!("{} free on the disk.", format::size(d.f("free")));
    v.set_storage_sum(if d.b("running") { format!("Archiving a video right now. {free}") } else if all.is_empty() { format!("Nothing archived yet. {free}") } else { format!("{} archived{}. {free}", crate::engine::util::count(all.len(), "video"), if freed > 0. { format!(", {} freed", format::size(Some(freed))) } else { String::new() }) }.into());
    let n = if ALL_AWAY.get() { all.len() } else { all.len().min(FEW) }; v.set_away_more((all.len() - n) as i32); let jobs = store::data("/api/jobs"); let coming = |name: &str| jobs.as_ref().is_some_and(|j| j.a("jobs").iter().any(|j| matches!(j.s("status"), "queued" | "running") && j.s("title") == format!("Bring back {name}")));
    v.set_away(rows("settings/away", all[..n].iter().map(|x| { let mut note = vec![]; if x.b("at") { note.push(format!("Archived {}", format::day(x.s("at")))) } if x["size"].is_number() { note.push(format::size(x.f("size"))) } if x.b("without_recording") { note.push("without the recording".into()) } Away { name: x.s("name").into(), title: x.s("title").into(), note: if note.is_empty() { "Archived earlier".to_string() } else { note.join(", ") }.into(), busy: coming(x.s("name")) } }).collect()));
}
fn keep(key: &'static str, x: Value) { let y = x.clone(); store::patch(ARCHIVE, move |d| d[key] = x); api("PATCH", ARCHIVE, Some(json!({ key: y })), |r| { if let Err(e) = r { shell::oops(&e) } store::load(ARCHIVE) }) }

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
    storage(&v); let (m, p) = (&st["machine"], &st["machine"]["peer"]); v.set_me(m.s("name").into()); v.set_me_note(format!("{}{}", if m.s("role") == "pc" { "The PC. Heavy work runs here." } else { "The laptop, this one." }, if m.b("demo") { " Demo data, nothing here is real." } else { "" }).into());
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
    v.on_set_archive(|on| keep("on", on.into())); v.on_set_age(|d| keep("after_days", d.parse::<i64>().unwrap_or(30).into())); v.on_set_kind(|k| keep("recordings", k.as_str().into())); v.on_show_away(|| { ALL_AWAY.set(true); refresh() });
    v.on_bring_back(|n| tell("POST", format!("{ARCHIVE}/{}/restore", crate::net::enc(&n)), json!({}), |_| { store::load("/api/jobs"); store::load(ARCHIVE); shell::note("Bringing it back", "It shows up in Videos again in a moment.") }));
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
