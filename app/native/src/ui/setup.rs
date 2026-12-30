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
    v.set_version(format!("Version {}. The window is made with Slint.", env!("CARGO_PKG_VERSION")).into()); v.set_ready(true)
}
fn save(group: &str, key: &str, x: Value) {
    let part = if group.is_empty() { json!({ key: x }) } else { json!({ group: { key: x } }) }; let (g, k) = (group.to_string(), key.to_string()); store::patch(PATH, move |d| if g.is_empty() { d[k] = x } else { d[g][k] = x });
    api("PATCH", PATH, Some(part), |r| if let Err(e) = r { shell::oops(&e); store::load(PATH) })
}
pub fn hook(a: &App) {
    let v = a.global::<Settings>(); v.on_set_theme(|t| look::set(&t)); v.on_retry(|| store::load(PATH)); v.on_flip(|g, k, on| save(&g, &k, on.into())); v.on_set_daily(|t| save("notify", "daily_at", t.as_str().into())); v.on_set_goal(|n| save("", "schedule_goal_per_week", n.into())); v.on_set_model(|m| save("claude", "model", m.trim().into())); v.on_set_mode(|m| save("claude", "permission_mode", m.as_str().into()));
    v.on_sync(|| tell("POST", "/api/refresh", json!({ "what": "sync" }), |_| shell::note("Syncing now", "")));
}
