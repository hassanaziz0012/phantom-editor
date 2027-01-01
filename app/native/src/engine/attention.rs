//! The Today list: what needs Hassan now, each with the button that deals with it. At most one item per project and kind.
use super::{autopilot::label, e, library::{self, job, open, page}, util::*};
use crate::json::{J, or};
use chrono::{Datelike, Local, TimeDelta};
use serde_json::{Value, json};

fn call(label: &str, method: &str, path: String, body: Value) -> Value { json!({"label": label, "type": "call", "method": method, "path": path, "body": body}) }
/// Everything an item can have; the rest of its fields stay empty.
#[derive(Default)] struct Item<'a> { kind: &'a str, priority: u8, title: String, detail: String, action: Value, project: Option<&'a str>, secondary: Value, since: Value }
impl Item<'_> { fn json(self) -> Value { json!({"id": self.project.map_or(self.kind.to_string(), |p| format!("{}:{p}", self.kind)), "kind": self.kind, "priority": self.priority, "title": self.title, "detail": self.detail, "project": self.project, "action": self.action, "secondary": self.secondary, "since": self.since}) } }
/// What the Pick side of the Shorts page holds.
pub fn pickable(c: &Value) -> bool { c.s("decision").is_empty() && matches!(c.s("status"), "" | "Candidate") }
pub fn undecided(c: &Value) -> bool { c.s("decision").is_empty() && matches!(c.s("status"), "" | "Candidate") && !matches!(c.s("verdict"), "drop" | "replaced") }

pub fn build() -> Vec<Value> {
    let projects = e().library.list(); let mut out = vec![]; running(&mut out); recordings(&mut out); videos(&mut out, &projects); finished(&mut out, &projects); shorts(&mut out);
    let n = e().sheets.idea_list().iter().filter(|i| i.s("decision").is_empty()).count(); if n > 0 { out.push(Item { kind: "ideas_review", priority: 3, title: format!("{} to look at", count(n, "idea")), detail: "Yes, no or maybe.".into(), action: open("Look at ideas", "/ideas"), since: json!(e().sheets.synced()), ..Default::default() }.json()) }
    channel(&mut out, &projects); trouble(&mut out); let mut seen = std::collections::HashSet::new(); out.retain(|i| seen.insert(i.s("id").to_string())); out.sort_by(|a, b| { let k = |i: &Value| (i.i("priority"), or(i.s("since"), "9").to_string(), i.s("id").to_string()); k(a).cmp(&k(b)) }); out
}
fn running(out: &mut Vec<Value>) {
    let all = e().jobs.list(); let oldest = (Local::now() - TimeDelta::days(7)).format("%Y-%m-%dT%H:%M:%S%.6f%:z").to_string();
    for (n, j) in all.iter().enumerate() {
        let route = format!("/jobs/{}", j.s("id")); let about = or(j.s("project"), j.s("id")); let project = j["project"].as_str();
        if j["status"] == "needs_answer" { let mut i = Item { kind: "claude_question", priority: 1, title: format!("Claude has a question: {}", j.s("title")), detail: cut(j.s("question"), 200), action: open("Answer", route), project, since: j["started"].clone(), ..Default::default() }.json(); i["id"] = format!("claude_question:{about}").into(); out.push(i) }
        else if j["status"] == "failed" && j.s("finished") > oldest.as_str() {
            // A later run of the same thing settles it, and a failed post has its own item
            if all[..n].iter().any(|x| x["title"] == j["title"] && x["project"] == j["project"]) || e().jobs.get(j.s("id")).is_some_and(|j| j["_meta"]["type"] == "announce") { continue }
            let mut i = Item { kind: "job_failed", priority: 1, title: format!("Failed: {}", j.s("title")), detail: j.s("error").into(), action: open("See what happened", route), project, since: j["finished"].clone(), secondary: call("Dismiss", "DELETE", format!("/api/jobs/{}", j.s("id")), json!({})) }.json(); i["id"] = format!("job_failed:{about}").into(); out.push(i) }
    }
}
fn recordings(out: &mut Vec<Value>) { let f: Vec<Value> = library::recordings().into_iter().filter(library::waiting).collect(); if let Some(last) = f.last() && !e().jobs.lane_busy("claude") { out.push(Item { kind: "recording_unsorted", priority: 1, title: format!("{} to sort", count(f.len(), "new recording")), detail: "Put each one in its video.".into(), action: open("Sort", "/videos/sort"), since: last["recorded_at"].clone(), secondary: job("Let Claude match them", json!({"type": "claude", "task": "organize"})), ..Default::default() }.json()) } }
fn videos(out: &mut Vec<Value>, projects: &[Value]) {
    for p in projects.iter().filter(|p| p["job"].is_null()) { // the others are being worked on
        let (n, stage, title) = (p.s("id"), p.i("stage_num"), p.s("title")); let base = || Item { project: Some(n), since: p["updated"].clone(), ..Default::default() };
        if p.b("edit_due") {
            if p.b("has_mistakes") && !p.b("has_cuts") { out.push(Item { kind: "needs_cuts", priority: 1, title: format!("Mark the cuts: {n}"), detail: "You noted mistakes while recording.".into(), action: open("Mark cuts", page(n, "cuts")), ..base() }.json()) }
            else if library::is_draft(&e().projects.join(n)) { out.push(Item { kind: "needs_cuts", priority: 1, title: format!("Check the cuts: {n}"), detail: "They're saved. Start the edit when they're right.".into(), action: job("Start the edit", library::process_spec(n, "raw.mp4")), secondary: open("See cuts", page(n, "cuts")), ..base() }.json()) }
        }
        if p.b("broll_due") && !p.b("broll_started") { out.push(Item { kind: "make_broll", priority: 2, title: format!("Make B-roll: {}", or(title, n)), detail: "The edit is done. Skip it if this video doesn't need any.".into(), action: p[if stage == 2 { "meanwhile" } else { "action" }].clone(), secondary: call("Skip it", "POST", format!("/api/projects/{}/skip-broll", quote(n, "")), json!({})), ..base() }.json()) }
        if !p["todo"].is_null() { out.push(if p.b("has_metadata") { Item { kind: "metadata_gaps", priority: 2, title: format!("Add a thumbnail: {n}"), detail: "The details are done.".into(), action: open("Add a thumbnail", page(n, "package")), ..base() } } else { Item { kind: "metadata_gaps", priority: 2, title: format!("Fill in details: {n}"), detail: p["todo"].s("text").into(), action: open("Fill in details", page(n, "details")), ..base() } }.json()) }
        if p.b("final_file") && !p.b("yt_url") && !title.is_empty() && !p.b("title_reviewed") { out.push(Item { kind: "approve_title", priority: 2, title: format!("Pick a title: {n}"), detail: format!("Now: {title}"), action: open("Pick a title", page(n, "package")), ..base() }.json()) }
        else if (7..=8).contains(&stage) { let d = when(p.s("public_at")).map_or("The video, details and thumbnail are done.".into(), |t| format!("Set to go public {}.", t.format("%A %-d %B, %H:%M"))); out.push(Item { kind: "ready_to_upload", priority: 1, title: format!("Ready to upload: {}", or(title, n)), detail: d, action: open("Review and upload", page(n, "upload")), ..base() }.json()) }
        if stage == 10 { let c = &p["performance_check"]; let d = match (c["video"].f("ctr"), c["channel_28d"].f("ctr")) { (Some(a), Some(b)) => format!("{a:.1}% of people click it. Your usual is {b:.1}%."), _ => "Fewer people click it than usual.".into() };
            out.push(Item { kind: "repackage", priority: 1, title: format!("Underperforming: {}", or(title, n)), detail: d, action: open("Change title and thumbnail", page(n, "package")), since: c["checked_at"].clone(), secondary: call("Leave it", "POST", format!("/api/projects/{}/skip-repackage", quote(n, "")), json!({})), ..base() }.json()) }
        if stage == 11 && !p.b("shorts_planned") && p["leaves_at"].is_null() { out.push(Item { kind: "shorts_pick", priority: 3, title: format!("Turn into Shorts: {}", or(title, n)), detail: "Claude finds the best moments.".into(), action: p["action"].clone(), ..base() }.json()) }
    }
    for (p, r) in e().publisher.due() { out.push(announcement(&p, &r)) }
}
/// One item for all folders that are counting down, so a batch of them doesn't bury the rest.
fn finished(out: &mut Vec<Value>, projects: &[Value]) {
    let mut going: Vec<(&str, &Value)> = projects.iter().filter_map(|p| Some((p["leaves_at"].as_str()?, p))).collect(); going.sort_by_key(|g| g.0); let Some((at, p)) = going.first() else { return }; let Some(t) = when(at) else { return }; let day = super::finished::day(t); let last = going.last().map_or("", |g| g.0); // a new one is news
    let clips = match p.i("undecided") { 0 => String::new(), n => format!(" {} still undecided.", count(n as usize, "clip")) };
    out.push(if going.len() == 1 { let (n, title) = (p.s("id"), p.s("title")); let mut i = Item { kind: "finished", priority: 3, title: format!("Done: {}", or(title, n)), detail: format!("Its Shorts are out. The whole folder is deleted {day}.{clips}"), action: p["action"].clone(), secondary: open("Look at it", page(n, "")), project: Some(n), since: last.into() }.json(); i["id"] = "finished".into(); i }
        else { Item { kind: "finished", priority: 3, title: format!("{} finished videos get deleted", going.len()), detail: format!("Their Shorts are out. The first folder goes {day}. Keep the ones you still need."), action: open("See which", "/settings"), since: last.into(), ..Default::default() }.json() })
}
fn announcement(p: &str, r: &Value) -> Value {
    let path = format!("/api/announcements/{}", quote(p, "")); let of = |s: &str| r["channels"].as_object().into_iter().flatten().filter(|c| c.1["state"] == s).map(|c| c.0.as_str()).collect::<Vec<_>>(); let wait = of("pending");
    if let Some((last, rest)) = wait.split_last() { let names = if rest.is_empty() { label(last).to_string() } else { format!("{} and {}", rest.iter().map(|c| label(c)).collect::<Vec<_>>().join(", "), label(last)) };
        return Item { kind: "announce", priority: 1, title: format!("Tell people: {}", r.s("title")), detail: format!("The video is public. Send to {names}?"), action: call("Send", "POST", format!("{path}/{}", if rest.is_empty() { last } else { "all" }), json!({"action": "send"})), secondary: open("Choose", page(p, "upload")), project: Some(p), since: if r["publish_at"].is_null() { r["created"].clone() } else { r["publish_at"].clone() } }.json() }
    let f = of("failed")[0];
    if super::autopilot::not_posted(&r["channels"][f]) {
        return Item { kind: "announce", priority: 1, title: format!("Send to {} again: {}", label(f), r.s("title")), detail: "Sending failed before it went out, so it's safe to send again.".into(), action: call("Send again", "POST", format!("{path}/{f}"), json!({"action": "send"})), secondary: call("Skip it", "POST", format!("{path}/{f}"), json!({"action": "dismiss"})), project: Some(p), since: r["channels"][f]["at"].clone() }.json()
    }
    Item { kind: "announce", priority: 1, title: format!("Check {}: {}", label(f), r.s("title")), detail: if r["channels"][f].s("error") == super::autopilot::ELSEWHERE { "The video was uploaded outside the app, so it may have gone out. Look first, then send it if it's not there." } else { "Sending failed, but it may have gone out. Look first, then send again if it's not there." }.into(), action: call("Not there, send again", "POST", format!("{path}/{f}"), json!({"action": "send", "checked": true})), secondary: call("It's there", "POST", format!("{path}/{f}"), json!({"action": "dismiss"})), project: Some(p), since: r["channels"][f]["at"].clone() }.json()
}
fn shorts(out: &mut Vec<Value>) {
    let clips = e().sheets.clips(); let since = json!(e().sheets.synced()); let active = e().jobs.active(); let mut i = 0;
    while i < clips.len() { let p = clips[i].s("project"); let end = clips[i..].iter().position(|c| c.s("project") != p).map_or(clips.len(), |n| i + n); let mine = &clips[i..end]; i = end; if active.iter().any(|j| j["project"] == p && j["_meta"]["type"] != "short_status") { continue }
        let n = |f: &dyn Fn(&&Value) -> bool| mine.iter().filter(f).count(); let base = || Item { priority: 2, project: Some(p), since: since.clone(), ..Default::default() }; let chosen = n(&|c| c["decision"] == "Selected" && matches!(c.s("status"), "" | "Candidate")); let fresh = n(&|c| undecided(c)); let (watch, ready) = (n(&|c| c["status"] == "Rendered"), n(&|c| c["status"] == "Approved"));
        if chosen > 0 { out.push(Item { kind: "shorts_pick", title: format!("Make {}: {p}", count(chosen, "Short")), detail: "You picked them. Claude cuts them and adds B-roll.".into(), action: job("Make them", json!({"type": "claude", "task": "shorts_broll", "project": p})), secondary: open("See picks", "/shorts/pick"), ..base() }.json()) }
        else if fresh > 0 { out.push(Item { kind: "shorts_pick", title: format!("Pick Shorts: {p}"), detail: format!("{} to look at.", count(fresh, "clip")), action: open("Pick clips", "/shorts/pick"), ..base() }.json()) }
        if watch > 0 { let first = mine.iter().find(|c| c["status"] == "Rendered").map_or("", |c| c.s("id")); out.push(Item { kind: "shorts_review", title: format!("Watch {}: {p}", count(watch, "Short")), detail: "Approve or reject each one.".into(), action: open("Watch", format!("/shorts/approve/{}", quote(first, "/"))), ..base() }.json()) }
        if ready > 0 { out.push(Item { kind: "shorts_post", title: format!("Schedule {}: {p}", count(ready, "Short")), detail: "They go to YouTube, two a day.".into(), action: job("Schedule", json!({"type": "command", "argv": ["shorts", "post", "yt", p], "project": p})), secondary: open("See them", "/shorts/approve"), ..base() }.json()) }
    }
}
fn channel(out: &mut Vec<Value>, projects: &[Value]) {
    let d = e().channel.data(); let a = &d["next_upload"]; let ready = projects.iter().find(|p| matches!(p.i("stage_num"), 7 | 8));
    if a["verdict"] == "upload_now" && !e().publisher.uploading() { let last = &a["last_video"]; let detail = format!("YouTube has stopped pushing \"{}\". {}", last["title"].as_str().unwrap_or("your last video"), ready.map_or("No video is ready yet.".into(), |p| format!("{} is ready.", or(p.s("title"), p.s("id")))));
        return out.push(Item { kind: "upload_window", priority: 1, title: "Good time to upload".into(), detail, action: ready.map_or_else(|| open("See videos", "/videos"), |p| open("Review and upload", page(p.s("id"), "upload"))), since: last["published"].clone(), ..Default::default() }.json()) }
    let goal = e().config.settings().i("schedule_goal_per_week"); let day = Local::now().date_naive(); let monday = super::project::local((day - TimeDelta::days(day.weekday().num_days_from_monday() as i64)).and_hms_opt(0, 0, 0).unwrap()); let have = projects.iter().filter(|p| !p.s("yt_url").is_empty() && when(p.s("public_at")).is_some_and(|t| monday <= t && t < monday + TimeDelta::days(7))).count() as i64;
    if goal > have && !projects.is_empty() { out.push(Item { kind: "schedule_gap", priority: 3, title: format!("{} to reach your goal this week", count((goal - have) as usize, "more video")), detail: format!("{have} of {goal} so far."), action: open("See videos", "/videos"), since: monday.format("%Y-%m-%dT%H:%M:%S%:z").to_string().into(), ..Default::default() }.json()) }
}
fn trouble(out: &mut Vec<Value>) {
    if let Some((why, file)) = e().config.trouble() { out.push(Item { kind: "settings_broken", priority: 1, title: "Your settings can't be read".into(), detail: format!("Phantom uses the usual ones and deletes no finished videos until {file} is fixed or deleted. {why}"), action: open("Open settings", "/settings"), ..Default::default() }.json()) }
    let (error, failing, waiting) = e().sheets.trouble(); if let Some(x) = error && (waiting > 0 || minutes_since(failing.as_deref()) > 60.) { let more = if waiting > 0 { format!(" {} waiting to be saved.", count(waiting, "change")) } else { String::new() }; out.push(Item { kind: "sheets_error", priority: 2, title: "Google Sheets isn't updating".into(), detail: x + &more, action: call("Try again", "POST", "/api/refresh".into(), json!({"what": "sheets"})), since: json!(failing), ..Default::default() }.json()) }
    let p = e().peer_status(); if e().role_laptop() && p.is_object() && !p.b("online") { out.push(Item { kind: "peer_offline", priority: 3, title: format!("{} is offline", or(p.s("name"), "The PC")), detail: "Edits are kept here and sent when it's back.".into(), action: open("Settings", "/settings"), since: p["last_seen"].clone(), ..Default::default() }.json()) }
}
