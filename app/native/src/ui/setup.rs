//! Light or dark, autopilot, notifications, machines.
use super::*;
use crate::json::or;

const PATH: &str = "/api/settings";
const AUTO: [(&str, &str, &str); 4] = [("refresh", "Keep numbers fresh", "Checks the channel, the sheets and your folders in the background."), ("process", "Process new recordings", "Starts on its own when a recording is filed and any mistakes are cut."), ("plan_shorts", "Find Shorts", "Asks Claude for candidates after each upload."), ("fetch_ideas", "Fetch ideas", "Collects new video ideas regularly.")];
const TELL: [(&str, &str, &str); 4] = [("jobs", "Jobs", "When something finishes, fails or has a question."), ("upload_window", "Time to upload", "When the last video has gone quiet."), ("underperforming", "Video underperforming", "When a new video gets fewer clicks than usual."), ("daily", "Waiting on you", "One summary a day, only if something waits.")];
const MODES: [(&str, &str); 3] = [("auto", "Decide for itself, with safety checks"), ("acceptEdits", "Edit files, nothing riskier"), ("plan", "Only look and plan")];

fn names(l: &[Value]) -> String { let mut t = l.iter().take(30).map(|n| format!("• {}", n.text())).collect::<Vec<_>>(); if l.len() > 30 { t.push(format!("and {} more", l.len() - 30)) } t.join("\n") }
pub fn fill(a: &App, st: &Value) {
    let v = a.global::<Settings>(); let d = store::data(PATH); v.set_trouble(if d.is_none() { store::error(PATH).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return v.set_ready(false) };
    let list = |g: &str, l: &[(&str, &str, &str)]| l.iter().map(|(k, t, n)| Toggle { key: (*k).into(), label: (*t).into(), note: (*n).into(), on: d[g].b(k) }).collect(); v.set_auto(rows("settings/auto", list("autopilot", &AUTO))); v.set_tell(rows("settings/tell", list("notify", &TELL)));
    v.set_daily_at(or(d["notify"].s("daily_at"), "10:30").into()); v.set_daily(d["notify"].b("daily")); v.set_goal(d.i("schedule_goal_per_week") as i32); v.set_model(d["claude"].s("model").into());
    let mode = or(d["claude"].s("permission_mode"), "auto"); let extra = (!MODES.iter().any(|m| m.0 == mode)).then_some((mode, mode)); v.set_modes(options("settings/modes", MODES.iter().copied().chain(extra))); v.set_mode(mode.into()); v.set_mode_name(MODES.iter().find(|m| m.0 == mode).map_or(mode, |m| m.1).into());
    let (m, p) = (&st["machine"], &st["machine"]["peer"]); v.set_me(m.s("name").into()); v.set_me_note(format!("{}{}", if m.s("role") == "pc" { "The PC. Heavy work runs here." } else { "The laptop, this one." }, if m.b("demo") { " Demo data, nothing here is real." } else { "" }).into());
    v.set_has_peer(p.is_object()); v.set_peer(p.s("name").into()); v.set_peer_on(p.b("online")); v.set_can_sync(p.b("online") && !p.b("syncing"));
    v.set_peer_note(format!("{}. {}", if p.b("online") { "Connected".into() } else { format!("Offline, last seen {}", format::ago(p.s("last_seen"))) }, if p.b("syncing") { "Syncing now.".into() } else if p.b("last_sync") { format!("Last synced {}.", format::ago(p.s("last_sync"))) } else { "Not synced yet.".into() }).into());
    v.set_peer_problem(p.s("problem").into()); let n = p.i("conflicts"); v.set_conflicts(if n > 0 { format!("{} changed on both machines.", format::plural(n as usize, "file")) } else { String::new() }.into()); v.set_conflict_files(names(p.a("conflict_files")).into());
    let gone = p.a("deleted"); v.set_deleted(if gone.is_empty() { String::new() } else { format!("{} deleted on one machine only", format::many(gone.len(), "file or folder", "files or folders")) }.into()); v.set_deleted_files(names(gone).into());
    let u = &m["app"]; let n = &u["next"]; let own = u.s("version"); let (base, extra) = own.split_once('-').unwrap_or((own, "")); // 1.2.3-4-gabc1234: built here from later code
    v.set_version(format!("{}. The window is made with Slint.", match (base, extra) { ("0.0.0" | "", _) => "Built on this computer".into(), (b, "") => format!("Version {b}"), (b, _) => format!("Version {b} and later changes, built on this computer") }).into());
    let list = |t: &str| t.lines().map(|l| l.strip_prefix("- ").or(l.strip_prefix("* ")).map_or(l.trim_start_matches('#').trim().to_string(), |x| format!("• {x}"))).collect::<Vec<_>>().join("\n");
    v.set_next(n.s("version").into()); v.set_next_state(n.s("state").into()); v.set_next_text(n.s("text").into()); v.set_next_notes(list(n.s("notes")).into()); v.set_notes(list(u.s("whats_new")).into());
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
    v.on_update(update); v.on_stop_waiting(|| tell("POST", "/api/update", json!({ "do": "wait no more" }), |_| store::load("/api/state")));
    v.on_check(|| { if let Some(a) = app() { a.global::<Settings>().set_checking(true) } api("POST", "/api/update", Some(json!({ "do": "check" })), |r| { if let Some(a) = app() { a.global::<Settings>().set_checking(false) } if let Err(e) = r { shell::oops(&e) } store::load("/api/state") }) });
    v.on_sync(|| tell("POST", "/api/refresh", json!({ "what": "sync" }), |_| shell::note("Syncing now", "")));
}
