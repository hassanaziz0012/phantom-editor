//! Videos that are done: on YouTube, and their Shorts too. projects/delete_finished.py decides that and deletes their folders a week later,
//! as a job. Here is what the window shows of it (the day, Keep, what's gone) and when it runs.
use super::{e, library, previews, util::*};
use crate::json::J;
use chrono::{DateTime, FixedOffset, TimeDelta};
use serde_json::{Value, json};
use std::{fs, path::Path};

/// In a project's folder, written by delete_finished.py: {"since", "undecided", "seen"}.
const NOTE: &str = ".phantom-finished.json";
/// His Keep, written here. Letting go removes the note first and then this, so the days start over.
const KEEP: &str = ".phantom-keep";
const DAYS: i64 = 7;
/// When its last look ("seen") is longer ago than this, the next one starts the days over (SEEN_GAP there), so the day in the note is wrong.
const GAP: i64 = 2;

pub fn on() -> bool { e().config.get("storage").b("delete_finished") }
fn kept(dir: &Path) -> bool { fs::symlink_metadata(dir.join(KEEP)).is_ok() }
/// What a video's entry says and offers meanwhile. Nothing is deleted while it's switched off.
pub fn lay_over(dir: &Path, id: &str, d: &mut Value) {
    let (kept, note) = (kept(dir), read_cache(&dir.join(NOTE))); let fresh = when(note.s("seen")).is_some_and(|t| { let ago = chrono::Local::now().fixed_offset() - t; TimeDelta::zero() <= ago && ago <= TimeDelta::days(GAP) }); let leaves = if kept || !on() || !fresh { None } else { when(note.s("since")).map(|t| t + TimeDelta::days(DAYS)) }; d["kept"] = kept.into(); d["leaves_at"] = leaves.map(|t| t.to_rfc3339()).into(); d["undecided"] = note.i("undecided").into();
    let keep = |label: &str, on: bool| json!({"label": label, "type": "call", "method": "POST", "path": format!("/api/projects/{}/keep", quote(id, "")), "body": {"keep": on}}); if !matches!(d.i("stage_num"), 9 | 11) { return } // it has something else to do
    if let Some(t) = leaves { d["next"] = format!("The whole folder is deleted {}{}.", day(t), match note.i("undecided") { 0 => String::new(), n => format!(", {} undecided", count(n as usize, "clip")) }).into(); d["action"] = keep("Keep", true) }
    else if kept && d.i("stage_num") == 9 { d["next"] = "You keep this one, so its folder isn't deleted.".into(); d["action"] = keep("Don't keep", false) }
}
/// "on Fri 8 Jan", or that it's due.
pub fn day(t: DateTime<FixedOffset>) -> String { let t = t.with_timezone(&chrono::Local); if t <= chrono::Local::now() { "at the next look, within hours".into() } else { format!("on {}", t.format("%a %-d %b")) } }
fn restart(dir: &Path) { let _ = fs::remove_file(dir.join(NOTE)); }
/// Keep a folder for good, or let it go after all: the seven days then start over.
pub fn keep(id: &str, on: bool) -> Res<()> { let dir = library::folder(id)?; if on { fs::write(dir.join(KEEP), "")? } else { restart(&dir); if kept(&dir) { fs::remove_file(dir.join(KEEP))? } e().autopilot.look_at_finished() } told(); Ok(()) }
fn told() { e().publish("change", json!({"what": ["projects", "today", "storage"]})) }

fn pc_off<T>() -> Res<T> { clash("The PC is off. The videos are on its disk.") }
pub fn state() -> Res<Value> {
    if e().role_laptop() { return pc_off() } let all = e().library.list(); let brief = |p: &Value| json!({"id": p["id"], "title": crate::json::or(p.s("title"), p.s("name")), "at": p["leaves_at"], "undecided": p["undecided"]});
    let mut going: Vec<Value> = all.iter().filter(|p| !p["leaves_at"].is_null()).map(brief).collect(); going.sort_by(|a, b| (a.s("at"), a.s("id")).cmp(&(b.s("at"), b.s("id")))); let kept: Vec<Value> = all.iter().filter(|p| p.b("kept")).map(brief).collect();
    let r = read_cache(&e().config.data.join("finished.json")); Ok(json!({"on": on(), "going": going, "kept": kept, "deleted": r.a("deleted").len(), "freed": r.a("deleted").iter().filter_map(|d| d.f("size")).sum::<f64>(), "free": previews::free(&e().projects)}))
}
pub fn switch(part: &Value) -> Res<Value> { if e().role_laptop() { return pc_off() } let Some(on) = part["on"].as_bool() else { return no("On or off.") }; let was = self::on(); if on && !was { restart_all() } // not at once for what waited while it was off
    e().config.update(&json!({"storage": {"delete_finished": on}}))?; if !on { call_off(true) } else if !was { e().autopilot.look_at_finished() } told(); state() }
fn restart_all() { e().library.projects().iter().for_each(|p| restart(&p.path)) }
/// It's switched off: nothing is counted down, and a deletion that waits (or `running`) is stopped.
pub fn call_off(running: bool) { for j in e().jobs.active() { if j["_meta"]["type"] == "finished" && (running || j["status"] != "running") { let _ = e().jobs.cancel(j.s("id")); } } restart_all() }
/// Hidden, so it only shows when it fails. It's told which videos have work going or waiting, since that may not have started yet.
pub fn start() -> Res<Value> {
    if !on() { return clash("Deleting finished videos is switched off.") } if e().jobs.active().iter().any(|j| j["_meta"]["type"] == "finished") { return clash("It's already running.") } let mut argv = vec!["projects".to_string(), "delete-finished".into()]; let mut busy: Vec<String> = e().jobs.active().iter().filter_map(|j| j["project"].as_str().map(Into::into)).collect(); busy.sort(); busy.dedup(); argv.extend(busy.iter().take(90).map(|p| format!("--skip={p}")));
    e().submit(&json!({"type": "command", "argv": argv, "title": "Delete finished videos"}), super::How { meta: json!({"type": "finished"}), hidden: true, ..Default::default() })
}
pub fn ended() { told() }

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn days() { let now = chrono::Local::now().fixed_offset(); assert_eq!(day(now - TimeDelta::hours(1)), "at the next look, within hours"); assert!(day(now + TimeDelta::days(7)).starts_with("on ")); }
}
