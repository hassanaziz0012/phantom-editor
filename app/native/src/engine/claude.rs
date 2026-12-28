//! Claude jobs: Claude Code run without a screen (`claude -p`), read through its stream-json output.
//! It runs on the plan's login, never an API key. Nobody can answer a prompt while it runs, so it's asked to end
//! with a marker line; a question is shown in the app and the reply continues the same session.
use super::util::*;
use crate::{json::J, re};
use serde_json::{Value, json};
use std::path::Path;

pub struct Task { pub key: &'static str, pub title: &'static str, pub project: bool, ask: &'static str }
pub const TASKS: [Task; 7] = [
    Task { key: "organize", title: "Sort recordings into projects", project: false, ask: "Use the organize-recordings skill in its auto-match mode to put the new recordings into their projects. Only move the files: skip the processing and everything after it (Steps 4B to 8), the app does that. Ask about any match you are not sure of." },
    Task { key: "shorts_plan", title: "Find Shorts in this video", project: true, ask: "Use the repurpose-shorts skill on this project, Stage A only: plan and rank the clips, render nothing." },
    Task { key: "shorts_broll", title: "Make the picked Shorts", project: true, ask: "Use the repurpose-shorts skill on this project, Stage B only: render the clips marked Selected and build their B-roll. Wait for every builder to finish before you end. Do not do Stage C." },
    Task { key: "long_broll", title: "Make B-roll for this video", project: true, ask: "Use the excalidraw-broll skill on this project." },
    Task { key: "thumbnail", title: "Design a thumbnail", project: true, ask: "Use the generate-thumbnail skill to design thumbnail options for this project from its outline and title. Save them in the project folder and never overwrite a file." },
    Task { key: "studio_analysis", title: "Analyse the channel", project: false, ask: "Use the studio-analysis skill to analyse the channel." },
    Task { key: "custom", title: "Ask Claude", project: false, ask: "" },
];
pub fn task(key: &str) -> Option<&'static Task> { TASKS.iter().find(|t| t.key == key) }
const RULES: &str = r#"
You were started by the Phantom app and no one is watching this session. So:
- Run long commands in the foreground and wait for them. Nothing continues after your last message.
- Publish nothing: no uploads, posts, emails or scheduling, even if a skill says to.
- If you need a decision, don't guess and don't use a question tool. Write the question, with its options, as your last message.
- Say in a few plain sentences what you did, or what you need to know. Then end with one line on its own:
  "PHANTOM: DONE" when the work is finished, or "PHANTOM: QUESTION" when you need an answer.
"#;
pub fn prompt(t: &Task, project: Option<&Path>, projects: &Path, extra: &str) -> String { let place = project.map_or_else(|| format!("Projects folder: {}", projects.display()), |p| format!("Project folder: {}", p.display())); [t.ask, &place, extra.trim()].into_iter().filter(|p| !p.is_empty()).collect::<Vec<_>>().join("\n\n") + "\n" + RULES }
pub fn answer(text: &str) -> String { format!("{text}\n\n(Same rules as before: end with PHANTOM: DONE or PHANTOM: QUESTION on its own line.)\n") }
pub fn argv(settings: &Value, folder: &Path, session: Option<&str>) -> Vec<String> {
    let mut a: Vec<String> = ["claude", "-p", "--output-format", "stream-json", "--verbose"].map(Into::into).into(); if let Some(s) = session { a.extend(["--resume".into(), s.into()]) } if !settings.s("model").is_empty() { a.extend(["--model".into(), settings.s("model").into()]) }
    a.extend(["--add-dir".into(), folder.to_string_lossy().into(), "--permission-mode".into(), crate::json::or(settings.s("permission_mode"), "auto").into()]); a
}

fn event(line: &str) -> Option<Value> { serde_json::from_str::<Value>(line).ok().filter(|v| v.as_object().is_some_and(|o| !o.is_empty())) }
fn blocks(v: &Value) -> Vec<Value> { match &v["message"]["content"] { Value::String(s) => vec![json!({"type": "text", "text": s})], Value::Array(a) => a.iter().filter(|b| b.is_object()).cloned().collect(), _ => vec![] } }
/// One short line for a tool call, e.g. "Reading outline.md".
fn tool(b: &Value) -> String {
    let g = &b["input"]; let one = |k: &[&str], other: &str| { let t = first(g, k); if t.is_empty() { other.to_string() } else { t } }; let n = b["name"].as_str().unwrap_or("a tool");
    match n { "Bash" => format!("Running: {}", one(&["description", "command"], "a command")), "Read" | "Edit" | "Write" | "NotebookEdit" => format!("{} {}", if n == "Read" { "Reading" } else { "Writing" }, name(Path::new(&one(&["file_path"], "a file")))), "Agent" | "Task" => format!("Helper: {}", one(&["description"], "working")), "Skill" => format!("Following the guide: {}", one(&["skill"], "skill")), "Glob" | "Grep" => "Looking through files".into(), "WebSearch" | "WebFetch" => "Looking on the web".into(), n => format!("Using {n}") }
}
fn unmark(t: &str) -> String { re!(r"(?m)^\W*PHANTOM:\s*(?:DONE|QUESTION)\W*$").replace_all(t, "").into_owned() }
fn line(t: &str, n: usize) -> String { cut(&unmark(t).split_whitespace().collect::<Vec<_>>().join(" "), n) }

/// Follows the stream: the session, and what Claude is doing right now.
#[derive(Default)] pub struct Reader { pub text: String, pub session: Option<String> }
impl Reader {
    pub fn feed(&mut self, l: &str) {
        let Some(v) = event(l) else { return }; if !v.s("session_id").is_empty() { self.session = Some(v.s("session_id").into()) }
        // Helpers' messages carry a parent id: only the main session is worth following
        if v["type"] != "assistant" || full(&v["parent_tool_use_id"]) { return }
        for b in blocks(&v) { let t = match b.s("type") { "tool_use" => line(&tool(&b), 160), "text" => line(b.s("text"), 160), _ => continue }; if !t.is_empty() { self.text = t } }
    }
}
/// A stream line as text for the log ("" for the ones not worth showing).
pub fn readable(l: &str) -> String {
    let Some(v) = event(l) else { return if l.trim().is_empty() || matches!(l.trim(), "{}") { String::new() } else { format!("{l}\n") } };
    if v["type"] == "result" && full(&v["is_error"]) { return format!("Stopped with an error: {}\n", crate::json::or(&first(&v, &["result", "subtype"]), "unknown")) } if v["type"] != "assistant" { return String::new() }
    blocks(&v).iter().map(|b| match b.s("type") { "text" if !b.s("text").trim().is_empty() => format!("{}\n", b.s("text").trim()), "tool_use" => format!("> {}\n", line(&tool(b), 300)), _ => String::new() }).collect()
}
/// The job's fields for how the session ended.
pub fn outcome(log: &str, code: i64) -> Value {
    let (mut result, mut plain) = (json!({}), ""); for l in lines(log) { match event(l) { Some(v) if v["type"] == "result" => result = v, None if !l.trim().is_empty() => plain = l.trim(), _ => {} } } // plain: e.g. "not logged in", printed outside the stream
    if !full(&result) || full(&result["is_error"]) || code != 0 { let r = if full(&result["is_error"]) { text(&result["result"]) } else { String::new() }; return json!({"status": "failed", "error": cut([r.as_str(), plain, "Claude stopped without finishing."].into_iter().find(|t| !t.is_empty()).unwrap(), 400), "progress_text": "Failed"}) }
    let t = text(&result["result"]); let body = unmark(&t); let body = body.trim(); let last = re!(r"(?m)^\W*PHANTOM:\s*(DONE|QUESTION)\W*$").captures_iter(&t).last().map(|m| m[1].to_string()); let n = body.chars().count(); let end: String = body.chars().skip(n.saturating_sub(4000)).collect();
    if last.map_or(body.ends_with('?'), |m| m == "QUESTION") { json!({"status": "needs_answer", "question": if end.is_empty() { "Claude has a question. The log has the details.".into() } else { end }, "progress_text": "Waiting for your answer"}) } else { json!({"status": "done", "result": end, "progress": 1.0, "progress_text": "Done"}) }
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn stream() {
        let r = |t: &str| format!("{}\n", json!({"type": "result", "result": t})); assert_eq!(outcome(&r("Which one?\n\nPHANTOM: QUESTION"), 0)["question"], "Which one?"); assert_eq!(outcome(&r("All good.\n\n**PHANTOM: DONE**"), 0)["result"], "All good."); assert_eq!(outcome(&r("Ready?"), 0)["status"], "needs_answer"); assert_eq!(outcome("not logged in\n", 1)["error"], "not logged in"); assert_eq!(outcome("", 0)["status"], "failed");
        let mut x = Reader::default(); x.feed(&json!({"type": "assistant", "session_id": "s", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/a/outline.md"}}]}}).to_string()); assert_eq!((x.text.as_str(), x.session.as_deref()), ("Reading outline.md", Some("s"))); assert_eq!(readable("oops"), "oops\n");
    }
}
