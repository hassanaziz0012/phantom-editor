//! The app's routes: JSON in, JSON out, as listed in docs/app-plan.md. It also holds what the app knows about the `phantom`
//! commands (which queue each belongs in, which ones publish), read from the script's own table.
use super::{claude, e, library, phone, previews, util::*};
use crate::{json::J, re};
use serde_json::{Value, json};
use std::sync::OnceLock;

const MAX_JSON: usize = 2 << 20; const MAX_IMAGE: usize = 30 << 20;

// ── The phantom commands ──────────────────────────────────────────────────
#[derive(Clone)] pub struct Cmd { pub group: String, pub name: String, usage: String, needs_args: bool, pub lane: &'static str, asks: bool, publishes: bool, aliases: Vec<String> }
impl Cmd { /// These work on the videos or keep the shared sheet in step with them, so only the PC may run them.
    pub fn needs_pc(&self) -> bool { ["projects", "edit", "shorts", "shorts drive", "shorts post", "qc"].contains(&self.group.as_str()) } }
/// Every command in the COMMANDS table of the `phantom` script, except the app's own.
fn commands() -> &'static [Cmd] {
    static C: OnceLock<Vec<Cmd>> = OnceLock::new(); C.get_or_init(|| {
        let script = read_text(&super::repo().join("phantom")); let table = script.split_once("COMMANDS=(").map_or("", |x| x.1.split("\n)").next().unwrap_or(""));
        table.lines().map(str::trim).filter(|l| l.starts_with('"') && l.len() > 1).filter_map(|l| {
            let l = re!(r"\\(.)").replace_all(&l[1..l.len() - 1], "$1"); let p: Vec<&str> = l.splitn(5, ';').collect(); if p.len() < 5 || p[0] == "app" { return None } let mut names = p[1].split(','); let name = names.next()?; let key = (p[0], name);
            let publishes = (p[0] == "publish" || matches!(key, ("shorts post", "yt") | ("yt", "add-to-playlist" | "endscreen"))) && key != ("publish", "yap"); // yap writes a draft to a sheet
            let heavy = (p[0] == "edit" || matches!(key, ("projects", "process") | ("shorts", "make") | ("qc", "check"))) && !matches!(key, ("edit", "inspect-video" | "review-repetition" | "transcribe-cloud"));
            Some(Cmd { group: p[0].into(), name: name.into(), usage: p[4].into(), needs_args: p[2].contains('r') || p[4].starts_with('<') || p[4].starts_with("--title <"), lane: if publishes { "publish" } else if heavy { "heavy" } else { "light" }, asks: matches!(key, ("meta", "manual") | ("studio", "login") | ("shorts drive", "login") | ("docs", "open") | ("research reddit", "serve")), publishes, aliases: names.map(Into::into).collect() })
        }).collect()
    })
}
/// The command a request may run. `internal` for the app's own upload and posts.
pub fn check_command(argv: &Value, internal: bool) -> Res<Cmd> {
    let Some(a) = argv.as_array().filter(|a| !a.is_empty() && a.len() <= 100 && a.iter().all(|x| x.as_str().is_some_and(|s| !s.contains('\0')))) else { return no("The command must be a list of words.") }; if a.iter().map(|x| x.text().chars().count()).sum::<usize>() > 100_000 { return no("The command is too long.") }
    let a: Vec<&str> = a.iter().map(J::text).collect(); let Some(c) = commands().iter().find(|c| { let g: Vec<&str> = c.group.split(' ').collect(); a.starts_with(&g) && a.get(g.len()).is_some_and(|w| *w == c.name || c.aliases.iter().any(|x| x == w)) }) else { return no("There is no such command.") };
    if c.asks { return no("This one asks questions, so it only works in a terminal.") } if (c.group.as_str(), c.name.as_str()) == ("publish", "yt") && !internal && !a.iter().any(|w| w.starts_with("--set-thumbnail-for")) { return no("Upload from the video's own page, so nothing goes out twice.") } Ok(c.clone())
}
/// (title in plain words, the command line to show)
pub fn describe_command(c: &Cmd, argv: &Value) -> (String, String) {
    let title = match (c.group.as_str(), c.name.as_str()) { ("projects", "process") => "Edit the recording", ("projects", "status") => "Check videos", ("projects", "cleanup") => "Clean up files", ("projects", "delete-finished") => "Delete finished videos", ("shorts", "make") => "Make Shorts", ("shorts post", "yt") => "Schedule Shorts", ("shorts", "sync") => "Update the Shorts sheet", ("meta", "create") => "Write the details", ("meta", "titles") => "Think of titles", ("meta", "desc") => "Write the description", ("meta", "tweet") => "Write the post", ("meta", "timestamps") => "Make the chapters", ("meta", "resources") => "Check the links",
        ("meta", "recommend") => "Pick videos to watch next", ("ideas", "archive") => "Archive the ideas you decided on", ("qc", "check") => "Check the video", ("publish", "yt") => "Upload to YouTube", ("publish", "x") => "Post to X", ("publish", "substack") => "Post to Substack", ("publish", "email") => "Send the email", _ => "" };
    let title = if title.is_empty() { let t = c.name.replace('-', " ").to_lowercase(); t[..1].to_uppercase() + &t[1..] } else { title.into() };
    let shown = argv.as_array().into_iter().flatten().map(|a| { let a = a.text(); if !a.is_empty() && a.chars().all(|c| c.is_alphanumeric() || "_./:=@,-".contains(c)) { a.to_string() } else { Value::from(a).to_string() } }).collect::<Vec<_>>().join(" "); (title, cut(&format!("phantom {shown}"), 500))
}
pub fn check_claude(spec: &Value) -> Res<&'static claude::Task> {
    let Some(t) = claude::task(spec.s("task")) else { return no("There is no such task for Claude.") }; if t.project && !full(&spec["project"]) { return no("Pick a video for this.") } if full(&spec["prompt"]) && !spec["prompt"].as_str().is_some_and(|p| p.chars().count() <= 50_000) { return no("The prompt must be text.") } if t.key == "custom" && spec.s("prompt").trim().is_empty() { return no("Write what Claude should do.") } Ok(t)
}

// ── Routes ────────────────────────────────────────────────────────────────
pub struct Ask<'a> { pub query: &'a [(String, String)], pub read: &'a mut dyn FnMut(usize) -> Res<Vec<u8>> }
impl Ask<'_> { fn json(&mut self) -> Res<Value> { let b = (self.read)(MAX_JSON)?; if b.trim_ascii().is_empty() { return Ok(json!({})) } match serde_json::from_slice::<Value>(&b) { Err(_) => no("The request isn't valid JSON."), Ok(v) if v.is_object() => Ok(v), Ok(_) => no("The request must be a JSON object.") } } }
/// (status, reply) for one request. `path` is still URL-encoded.
pub fn handle(method: &str, path: &str, ask: Ask) -> (u16, Value) {
    let parts: Vec<String> = path.trim_start_matches('/').split('/').map(unquote).collect(); let p: Vec<&str> = parts.iter().map(String::as_str).collect(); if p.iter().any(|x| x.is_empty()) { return (404, json!({"error": "There is nothing at this address."})) }
    match route(method, &p[1..], ask) { Ok(Some(v)) => (200, if v.is_null() { json!({"ok": true}) } else { v }), Ok(None) => (404, json!({"error": "There is nothing at this address."})), Err(Fail::Say(s, t)) => (s, json!({"error": t})), Err(Fail::Gone) => (404, json!({"error": "That isn't there any more."})), Err(Fail::Broke(t)) => { println!("{method} {path}: {t}"); (500, json!({"error": "Something went wrong in the app. The details are in its log."})) } }
}
fn project(id: &str) -> Res<Value> { let mut d = e().library.detail(id)?; d["announcements"] = e().publisher.describe(id); Ok(d) }
fn route(method: &str, p: &[&str], mut ask: Ask) -> Res<Option<Value>> {
    let e = e(); let done = |r: Res<()>| r.map(|_| Value::Null); let wrong = || Err(Fail::Say(405, "That isn't possible here.".into()));
    let answer = match (method, p) {
        ("GET", ["state"]) => e.state(),
        ("GET", ["projects"]) => json!({"projects": e.library.list()}),
        ("POST", ["projects"]) => { let b = ask.json()?; let mut notes = String::new(); if full(&b["idea_id"]) { let Some(i) = e.sheets.idea_list().into_iter().find(|i| i["id"] == b["idea_id"]) else { return Err(Fail::Say(404, "That idea isn't in the list any more.".into())) }; notes = [i.s("idea"), i.s("source")].into_iter().filter(|t| !t.is_empty()).collect::<Vec<_>>().join("\n\n") } let Some(n) = b["name"].as_str() else { return no("Give the video a name.") }; project(&e.library.create(n, &notes)?)? }
        ("GET", ["projects", id]) => project(id)?,
        ("PATCH", ["projects", id, "metadata"]) => { e.library.edit_metadata(id, &ask.json()?)?; project(id)? }
        ("PUT", ["projects", id, "outline"]) => json!({"mtime": e.library.save_outline(id, &ask.json()?)?}),
        ("PUT", ["projects", id, "cuts"]) => {
            let b = ask.json()?; let start = match b.get("process") { None => false, Some(Value::Bool(x)) => *x, _ => return no("process must be true or false.") }; let v = e.library.project(id)?; if start { if v.raws.is_empty() { return clash("There is no recording yet.") } e.check_can_process(id, false)? }
            e.library.save_cuts(id, &b["cuts"], start)?; let job = if start { e.submit(&library::process_spec(id, "raw.mp4"), Default::default())? } else { Value::Null }; json!({"cuts": library::cuts(&v.path), "draft": !start, "job": job}) }
        ("POST", ["projects", id, "thumbnail"]) => { library::folder(id)?; json!({"name": e.library.add_thumbnail(id, &(ask.read)(MAX_IMAGE)?)?}) }
        ("POST", ["projects", id, "skip-repackage"]) => { e.library.skip_repackage(id)?; project(id)? }
        ("POST", ["projects", id, "skip-broll"]) => { let undo = ask.json()?["undo"] == true; e.library.skip_broll(id, undo)?; project(id)? }
        ("POST", ["projects", id, "keep"]) => { let Some(on) = ask.json()?["keep"].as_bool() else { return no("Keep it or not.") }; super::finished::keep(id, on)?; project(id)? }
        ("POST", ["projects", id, "upload"]) => e.publisher.upload(id, &ask.json()?)?,
        ("POST", ["announcements", id, channel]) => { let b = ask.json()?; e.publisher.act(id, channel, &b["action"], b["checked"] == true)?; json!({"announcements": e.publisher.describe(id)}) }
        ("POST", ["projects", id, "open"]) => { let v = e.library.project(id)?; let f = match ask.json()?.s("what") { "folder" => Some(v.path.clone()), "final" => v.last.clone(), "raw" => v.raw().cloned(), _ => return no("Open the folder, the finished video or the recording.") }; let Some(f) = f else { return Err(Fail::Say(404, "That video isn't on this computer.".into())) }; done(super::open_file(&f))? }
        ("GET", ["shorts"]) => e.sheets.shorts(),
        ("PATCH", ["shorts", v, c]) => { e.sheets.edit_short(v, c, &ask.json()?)?; e.sheets.clips().into_iter().find(|x| x["project"] == *v && x["id"] == *c).ok_or(Fail::Gone)? }
        ("GET", ["ideas"]) => e.sheets.ideas(),
        ("POST", ["ideas"]) => e.sheets.add_idea(&ask.json()?)?,
        ("PATCH", ["ideas", id]) => { e.sheets.edit_idea(id, &ask.json()?)?; e.sheets.idea_list().into_iter().find(|x| x["id"] == *id).ok_or(Fail::Gone)? }
        ("GET", ["channel"]) => e.channel.get(),
        ("GET", ["storage"]) => super::finished::state()?,
        ("PATCH", ["storage"]) => super::finished::switch(&ask.json()?)?,
        ("GET", ["update"]) => e.updates.status(),
        ("POST", ["update"]) => { match ask.json()?.s("do") { "check" => e.updates.check()?, "install" => e.updates.install()?, "wait no more" => e.updates.cancel(), _ => return no("Check, install or stop waiting.") } e.updates.status() }
        ("GET", ["phone"]) => e.phones.status(),
        ("POST", ["phone"]) => e.phones.act(&ask.json()?)?,
        ("POST", ["phone", "pair"]) => e.phones.pair(&ask.json()?)?,
        ("GET", ["phone", "hello"]) => e.phones.hello(get(ask.query, "challenge").unwrap_or("")),
        ("GET", ["phone", "notices"]) => e.notify.since(get(ask.query, "after").and_then(|t| t.parse().ok()).unwrap_or(0.)),
        ("GET", ["jobs"]) => json!({"jobs": e.jobs.list()}),
        ("POST", ["jobs"]) => e.submit(&ask.json()?, Default::default())?,
        ("GET", ["jobs", id, "log"]) => { let Ok(from) = get(ask.query, "from").unwrap_or("0").parse::<i64>() else { return no("from must be a number.") }; e.jobs.log(id, from.max(0) as u64)? }
        ("POST", ["jobs", id, "cancel"]) => e.jobs.cancel(id)?,
        ("POST", ["jobs", id, "retry"]) => e.retry(id)?,
        ("POST", ["jobs", id, "answer"]) => { let b = ask.json()?; e.jobs.answer(id, b.s("text"))? }
        ("DELETE", ["jobs", id]) => done(e.jobs.delete(id))?,
        ("GET", ["commands"]) => json!({"commands": commands().iter().map(|c| json!({"group": c.group, "name": c.name, "usage": c.usage, "needs_args": c.needs_args, "lane": c.lane, "interactive": c.asks, "publishes": c.publishes})).collect::<Vec<_>>()}),
        ("GET", ["settings"]) => e.config.settings(),
        ("PATCH", ["settings"]) => { let b = ask.json()?; if phone::asks() && !phone::may_set(&b) { return Err(Fail::Say(403, "That can only be changed on the PC itself.".into())) } let s = e.config.update(&b)?; e.publish("change", json!({"what": ["settings", "today"]})); s }
        ("GET", ["recordings"]) => json!({"recordings": library::recordings(), "candidates": e.library.projects().iter().filter(|p| p.raws.is_empty() && p.last.is_none() && p.yt.is_none() && !library::moving_into(&p.path)).map(|p| p.name.clone()).collect::<Vec<_>>()}),
        ("POST", ["recordings", "assign"]) => { let b = ask.json()?; let Some(to) = b["project"].as_str() else { return no("Pick a video for this recording.") }; e.assign_recording(&b["file"], to)?; let mut d = project(to)?; d["moving"] = library::moving_into(&e.projects.join(to)).into(); d }
        ("POST", ["refresh"]) => done(e.refresh(&ask.json()?["what"]))?,
        ("POST", ["light"]) => previews::want(ask.json()?.s("url"))?,
        (_, ["state" | "projects" | "shorts" | "ideas" | "channel" | "jobs" | "commands" | "settings" | "recordings" | "refresh" | "light" | "update" | "storage" | "phone"] | ["phone", "pair" | "hello" | "notices"] | ["projects" | "ideas" | "jobs", _] | ["projects", _, "metadata" | "outline" | "cuts" | "thumbnail" | "skip-repackage" | "skip-broll" | "keep" | "upload" | "open"] | ["announcements" | "shorts", _, _] | ["jobs", _, "log" | "cancel" | "retry" | "answer"] | ["recordings", "assign"]) => return wrong(),
        _ => return Ok(None),
    };
    Ok(Some(answer))
}
