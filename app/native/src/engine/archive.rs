//! Finished videos that were put away (projects/archive.py does the work, as a job): the setting, the list, and bringing one back.
use super::{e, previews, util::*};
use crate::json::{J, or};
use serde_json::{Value, json};
use std::{os::unix::fs::MetadataExt, path::{Path, PathBuf}};

/// What archive.py leaves in a project's folder.
const NOTE: &str = ".phantom-archive.json";
const NAME: &str = "YT Archive";
pub const KINDS: [&str; 3] = ["keep", "small", "delete"];

fn disk(p: &Path) -> Option<u64> { p.ancestors().find_map(|a| std::fs::metadata(a).ok()).map(|m| m.dev()) }
/// The same as archive_dirs in archive.py: ~/Videos/YT Archive, and next to the projects when those are on another disk.
fn dirs() -> Vec<PathBuf> {
    let usual = e().videos.join(NAME); if e().demo.is_some() { return vec![usual] } if let Some(d) = std::env::var_os("PHANTOM_ARCHIVE_DIR").filter(|d| !d.is_empty()) { return vec![super::home(&d.to_string_lossy())] }
    let beside = e().projects.canonicalize().ok().and_then(|p| Some(p.parent()?.join(NAME))); match beside { Some(b) if disk(&usual) != disk(&e().projects) && Some(&b) != usual.canonicalize().ok().as_ref() => vec![b, usual], _ => vec![usual] }
}
fn videos() -> Vec<Value> {
    let mut seen = std::collections::HashSet::new(); let mut out: Vec<Value> = dirs().iter().flat_map(|d| listed(d)).filter(|p| p.is_dir()).filter_map(|p| {
        let name = p.file_name()?.to_str()?.to_string(); if name.starts_with('.') || !seen.insert(name.clone()) { return None } let n = read_cache(&p.join(NOTE)); let title = text(&read_cache(&p.join("metadata.json"))["title"]);
        Some(json!({"name": name, "title": or(title.trim(), &name), "at": n["archived_at"], "size": n["size"], "freed": n["freed"], "without_recording": n.a("deleted").iter().any(|d| d.text().starts_with("raw."))})) }).collect();
    out.sort_by(|a, b| (b.s("at"), a.s("name")).cmp(&(a.s("at"), b.s("name")))); out
}
pub fn running() -> bool { e().jobs.active().iter().any(|j| j["_meta"]["type"] == "archive") }
fn pc_off<T>() -> Res<T> { clash("The PC is off. The videos are on its disk.") }
pub fn state() -> Res<Value> { if e().role_laptop() { return pc_off() } let mut s = e().config.get("storage"); s["videos"] = videos().into(); s["free"] = previews::free(&e().projects).into(); s["running"] = running().into(); Ok(s) }
pub fn change(part: &Value) -> Res<Value> { if e().role_laptop() { return pc_off() } e().config.update(&json!({"storage": part}))?; e().publish("change", json!({"what": ["archive", "settings"]})); state() }
pub fn restore(name: &str) -> Res<Value> {
    if e().role_laptop() { return pc_off() } if name.is_empty() || name.starts_with('.') || name.contains(['/', '\0']) || !dirs().iter().any(|d| d.join(name).is_dir()) { return Err(Fail::Gone) } if e().projects.join(name).exists() { return clash("There's already a video with that name.") }
    if e().jobs.active().iter().any(|j| j["_meta"]["type"] == "restore" && j["_meta"]["name"] == name) { return clash("It's already on its way back.") } if running() { return clash("Another video is being archived right now. Try again when that's done.") }
    e().submit(&json!({"type": "command", "argv": ["projects", "restore", "--", name], "title": format!("Bring back {name}")}), super::How { meta: json!({"type": "restore", "name": name}), ..Default::default() })
}
/// One video per run, so this is asked again within the hour while there are more.
pub fn start() { let _ = e().submit(&json!({"type": "command", "argv": ["projects", "archive", "--auto"], "title": "Archive finished videos"}), super::How { meta: json!({"type": "archive"}), hidden: true, ..Default::default() }); }
/// True when it isn't done: more videos are due, or the computer went off in the middle.
pub fn ended(j: &Value, output: &str) -> bool {
    e().publish("change", json!({"what": ["archive"]})); if j["status"] == "cancelled" { return true } let Some(last) = lines(output).into_iter().rev().find(|l| l.starts_with("Archived ")) else { return false }; if last.ends_with(" more to do.") { return true }
    // The last of a row speaks for all of them
    let day = unix() - 86400.; let new: Vec<Value> = videos().into_iter().filter(|v| when(v.s("at")).is_some_and(|t| t.timestamp() as f64 > day)).collect(); if new.is_empty() { return false }
    let title = if let [v] = &new[..] { format!("Archived: {}", v.s("title")) } else { format!("Archived {} finished videos", new.len()) }; let freed = new.iter().filter_map(|v| v.f("freed")).sum::<f64>(); let body = format!("{} freed. Settings has the list, and brings them back.", size(freed));
    if e().config.get("notify").b("jobs") { e().notify.send(&format!("archive:{}", j.s("id")), &title, &body, Some("/settings"), "success") } else { e().notify.toast(&title, &body, Some("/settings"), "success") } false
}
fn size(b: f64) -> String { if b >= 1e9 { format!("{:.1} GB", b / 1e9) } else { format!("{:.0} MB", b / 1e6) } }
