//! Desktop notifications, through notify-send. Every one has a key and is shown once: the keys are kept on disk, so a
//! restart never repeats one. The window gets the same message as a "toast" event.
use super::{e, util::*};
use crate::json::J;
use serde_json::{Value, json};
use std::{path::PathBuf, process::Command, sync::Mutex};

pub struct Notifier { file: PathBuf, sent: Mutex<Value>, told: Mutex<Vec<Value>> } // told: the last ones in full, for a phone that looks in now and then
impl Notifier {
    pub fn new(file: PathBuf) -> Self { let sent = Mutex::new(read_cache(&file)); let told = Mutex::new(read_cache(&file.with_file_name("notices.json")).a("notices").to_vec()); Notifier { file, sent, told } }
    fn first_time(&self, key: &str) -> bool { let mut s = lock(&self.sent); if s.get(key).is_some() { return false } let oldest = unix() - 90. * 86400.; if let Some(o) = s.as_object_mut() { o.retain(|_, t| t.as_f64().is_some_and(|t| t > oldest)) } s[key] = unix().into(); let _ = write_json(&self.file, &s, 2); true }
    fn show(title: &str, body: &str, urgent: bool) { if e().demo.is_some() { return } let (t, b) = (title.to_string(), body.to_string()); go("notify", move || { let _ = super::jobs::output(Command::new("notify-send").args(["--app-name", "Phantom", "--icon", "phantom", "--urgency", if urgent { "critical" } else { "normal" }, "--"]).arg(t).arg(b), 10); }) }
    /// Show it on the desktop and in the window, unless this key was shown before.
    pub fn send(&self, key: &str, title: &str, body: &str, route: Option<&str>, level: &str) { if self.first_time(key) { { let mut t = lock(&self.told); t.push(json!({"at": unix(), "title": title, "body": body, "route": route, "level": level, "key": key})); let n = t.len().saturating_sub(40); t.drain(..n); let _ = write_json(&self.file.with_file_name("notices.json"), &json!({"notices": *t}), 0); } e().publish("toast", json!({"title": title, "body": body, "route": route, "level": level, "key": key, "desktop": true})); Self::show(title, body, level == "error") } }
    /// What was told after this moment, and whether someone is at the PC, who has then seen it there.
    pub fn since(&self, after: f64) -> Value { json!({"now": unix(), "in_use": super::peer::in_use(), "notices": lock(&self.told).iter().filter(|n| n.f("at").unwrap_or(0.) > after).collect::<Vec<_>>()}) }
    /// A notification of the other computer: only shown, since its event is passed on by itself.
    pub fn show_remote(&self, d: &Value) { let title = crate::json::or(d.s("title"), "Phantom"); if self.first_time(&format!("remote:{}", crate::json::or(d.s("key"), d.s("title")))) { Self::show(title, d.s("body"), d["level"] == "error") } }
    /// Only in the window.
    pub fn toast(&self, title: &str, body: &str, route: Option<&str>, level: &str) { e().publish("toast", json!({"title": title, "body": body, "route": route, "level": level})) }
    /// Quiet and hidden jobs only speak up when they fail.
    pub fn job_ended(&self, j: &Value) {
        let (words, level, detail) = match j.s("status") { "done" if j.b("_quiet") || j.b("_hidden") => return, "done" => ("Done", "success", ""), "failed" => ("Failed", "error", j.s("error")), "needs_answer" => ("Needs your answer", "warning", j.s("question")), _ => return };
        let title = format!("{words}: {}", j.s("title")); let body = if detail.is_empty() { j.s("project").to_string() } else { cut(format!("{}\n{detail}", j.s("project")).trim(), 300) }; let route = format!("/jobs/{}", j.s("id"));
        // A job that asks twice notifies twice: the log position tells the questions apart
        if e().config.get("notify").b("jobs") { self.send(&format!("job:{}:{}:{}", j.s("id"), j.s("status"), j.i("_log_from")), &title, &body, Some(&route), level) } else { self.toast(&title, &body, Some(&route), level) }
    }
    /// Called every minute with the Today list.
    pub fn check(&self, items: &[Value]) {
        let w = e().config.get("notify"); let at = chrono::Local::now();
        for i in items { let route = if i["action"].is_object() { i["action"]["route"].as_str() } else { Some("/today") }; let r = Some(route.unwrap_or("/today")); let (t, d, since) = (i.s("title"), i.s("detail"), if i["since"].is_null() { "None" } else { i.s("since") });
            match i.s("kind") { "upload_window" if w.b("upload_window") => self.send(&format!("upload_window:{since}"), t, d, r, "info"), "announce" if w.b("jobs") => self.send(&format!("announce:{}:{since}", i.s("project")), t, d, r, "info"),
                "finished" if w.b("jobs") => self.send(&format!("finished:{since}"), t, d, r, "info"),
                "repackage" if w.b("underperforming") && when(since).is_some_and(|s| (at.fixed_offset() - s) < chrono::TimeDelta::days(3)) => self.send(&format!("repackage:{}:{since}", i.s("project")), t, d, route, "warning"), _ => {} } } // an older check isn't news
        if w.b("daily") && !items.is_empty() && at.format("%H:%M").to_string().as_str() >= w.s("daily_at") { let n = items.len(); self.send(&format!("daily:{}", at.format("%Y-%m-%d")), &format!("{n} {} waiting on you", if n == 1 { "thing is" } else { "things are" }), &items.iter().take(4).map(|i| i.s("title")).collect::<Vec<_>>().join("\n"), Some("/today"), "info") }
    }
}
