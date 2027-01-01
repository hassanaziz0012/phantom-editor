//! One video, and the page before it goes out.
use super::*;
use super::player::Film;
use crate::json::or;

// ── Drafts that save themselves ────────────────────────────────────────────
// What he types is kept here, saved a moment after he stops and when he leaves, and never overwritten by what the engine says.
// Of the outline a draft also knows the version of the file it was made from (base), and the other one when the file changed meanwhile (theirs).
#[derive(Default)] struct Auto { val: Value, dirty: bool, busy: bool, held: bool, state: String, turn: u64, shown: bool, base: Value, theirs: Option<(String, Value)> }
impl Auto {
    fn feed(&mut self, server: Value, base: Value) -> Option<Value> { if !self.dirty { self.base = base } let new = !self.dirty && self.val != server; if new { self.val = server } if new || !self.shown { self.shown = true; Some(self.val.clone()) } else { None } }
    /// The page is opened anew. A draft that waits for an answer keeps waiting.
    fn again(&mut self) { self.shown = false; if !self.held { self.state.clear() } }
    /// Mine or the other version: gives back the text to go on with. Either is saved over the file as it was when the other one was read.
    fn settle(&mut self, mine: bool) -> Option<String> { let (text, at) = self.theirs.take()?; self.base = at; self.held = false; self.dirty = true; if !mine { self.val = text.into() } Some(self.val.text().into()) }
}
type Key = (String, &'static str);
#[derive(Default)] struct State { autos: HashMap<Key, Auto>, cuts: HashMap<String, Vec<(String, String)>>, saved: String, from: Option<f64>, skip: bool, note: String, which: String, ups: HashMap<String, Up> }
/// What he picked for a video's upload. It's kept until that video is on YouTube or the app quits, so he can fix the title and come back.
#[derive(Clone)] struct Up { yt: String, dated: bool, on_date: bool, at: String, x: bool, substack: bool, email: bool, checks: bool, err: String }   // dated: he picked the time himself
impl Default for Up { fn default() -> Self { Up { yt: String::new(), dated: false, on_date: false, at: String::new(), x: true, substack: true, email: true, checks: true, err: String::new() } } }
impl Up {
    /// The video as it is now: a new address means this upload is done, and until he picks a time the planned one counts.
    fn now(&mut self, yt: &str, on_date: bool, at: String) { if self.yt != yt { *self = if yt.is_empty() { Up { yt: String::new(), ..self.clone() } } else { Up { yt: yt.into(), ..Up::default() } } } if !self.dated { self.on_date = on_date; self.at = at } }
}
thread_local! { static S: RefCell<State> = RefCell::default(); }

pub fn id() -> String { shell::part(1) }
fn on_show(id: &str) -> bool { self::id() == id && matches!(shell::part(0).as_str(), "video") }
/// The engine's value came in; gives back what the field has to show now, if that changed.
fn feed(id: &str, key: &'static str, server: Value) -> Option<Value> { feed_from(id, key, server, Value::Null) }
fn feed_from(id: &str, key: &'static str, server: Value, base: Value) -> Option<Value> { S.with_borrow_mut(|s| s.autos.entry((id.into(), key)).or_default().feed(server, base)) }
fn value(id: &str, key: &'static str) -> Value { S.with_borrow(|s| s.autos.get(&(id.into(), key)).map_or(Value::Null, |a| a.val.clone())) }
fn saved(id: &str, key: &'static str) -> SharedString { S.with_borrow(|s| s.autos.get(&(id.into(), key)).map_or("".into(), |a| (&a.state).into())) }
fn set(key: &'static str, val: Value) {
    let id = id(); let turn = next_id(); S.with_borrow_mut(|s| { let a = s.autos.entry((id.clone(), key)).or_default(); a.val = val; a.dirty = true; a.turn = turn; a.state.clear() });
    let i = id.clone(); later(900, move || if S.with_borrow(|s| s.autos.get(&(i.clone(), key)).is_some_and(|a| a.turn == turn)) { flush(&i, key) }); refresh()
}
fn say(id: &str, key: &'static str, text: &str) { if on_show(id) { S.with_borrow_mut(|s| if let Some(a) = s.autos.get_mut(&(id.into(), key)) { a.state = text.into() }); refresh() } else if !text.starts_with("Sav") { shell::bad(text) } }
fn flush(id: &str, key: &'static str) {
    let Some((sent, base)) = S.with_borrow_mut(|s| s.autos.get_mut(&(id.into(), key)).filter(|a| a.dirty && !a.busy && !a.held).map(|a| { a.busy = true; (a.val.clone(), a.base.clone()) })) else { return };
    say(id, key, "Saving"); let stop = |e: String| { S.with_borrow_mut(|s| if let Some(a) = s.autos.get_mut(&(id.into(), key)) { a.busy = false }); say(id, key, &e) };
    let path = project_path(id); let (method, path, body) = match key {
        "outline" => ("PUT", format!("{path}/outline"), json!({ "text": sent, "base_mtime": base })),
        "timestamps" => match chapters(sent.text()) { Ok(v) => ("PATCH", format!("{path}/metadata"), json!({ key: v })), Err(e) => return stop(e) },
        _ => ("PATCH", format!("{path}/metadata"), json!({ key: sent })),
    };
    let (id, body2) = (id.to_string(), body.clone());
    api(method, path, Some(body), move |r| match r {
        Ok(r) => {
            let changed = S.with_borrow_mut(|s| { let a = s.autos.get_mut(&(id.clone(), key))?; a.busy = false; let same = a.val == sent; if same { a.dirty = false } Some(!same) }).unwrap_or(false);
            if key == "outline" { let m = if r["mtime"].is_null() { r["outline_mtime"].clone() } else { r["mtime"].clone() }; if !m.is_null() { S.with_borrow_mut(|s| if let Some(a) = s.autos.get_mut(&(id.clone(), key)) { a.base = m.clone() }) } store::patch(&project_path(&id), |d| { d["outline"] = sent.clone(); if !m.is_null() { d["outline_mtime"] = m } }) }
            else { store::patch(&project_path(&id), |d| { if !d["metadata"].is_object() { d["metadata"] = json!({}) } d["metadata"][key] = body2[key].clone() }) }
            say(&id, key, "Saved"); if changed { flush(&id, key) } else if !on_show(&id) { S.with_borrow_mut(|s| s.autos.remove(&(id.clone(), key))); }
        }
        Err(e) if e.status == 409 && key == "outline" => {
            S.with_borrow_mut(|s| if let Some(a) = s.autos.get_mut(&(id.clone(), key)) { a.busy = false; a.held = true });
            // Without the other version there's nothing to choose between: the next save asks again
            let i = id.clone(); api("GET", project_path(&id), None, move |r| {
                let text = match &r { Ok(_) => "Not saved: the file changed somewhere else", Err(e) => &e.text };
                S.with_borrow_mut(|s| if let Some(a) = s.autos.get_mut(&(i.clone(), key)) { match &r { Ok(d) => a.theirs = Some((d.s("outline").into(), mtime(d))), Err(_) => a.held = false } }); say(&i, key, text)
            })
        }
        Err(e) => { S.with_borrow_mut(|s| if let Some(a) = s.autos.get_mut(&(id.clone(), key)) { a.busy = false }); say(&id, key, &e.text) }
    })
}
fn mtime(d: &Value) -> Value { if !d["outline_mtime"].is_null() { return d["outline_mtime"].clone() } d.a("files").iter().find(|f| f.s("name") == "outline.md").map_or(Value::Null, |f| f["mtime"].clone()) }
fn chapters(text: &str) -> Result<Value, String> {
    text.lines().filter(|l| !l.trim().is_empty()).map(|l| { let l = l.trim(); let bad = || format!("Not saved: \"{l}\" needs a time and a name"); let (t, topic) = l.split_once(char::is_whitespace).ok_or_else(bad)?; let topic = topic.trim(); if topic.is_empty() || format::seconds(t).is_none() { return Err(bad()) } Ok(json!({ "timestamp": t, "topic": topic })) }).collect::<Result<Vec<_>, _>>().map(Value::Array)
}

pub fn enter() { S.with_borrow_mut(|s| { s.from = None; s.note.clear(); s.skip = true; s.which.clear(); s.saved.clear(); s.ups.values_mut().for_each(|u| u.err.clear()); s.autos.values_mut().for_each(Auto::again) }); if let Some(a) = app() { let v = a.global::<Video>(); v.set_own("".into()); v.set_ready(false); v.set_known(false); v.set_skip(true) } }
pub fn leave() { let all: Vec<Key> = S.with_borrow_mut(|s| { s.autos.retain(|_, a| a.dirty); s.autos.keys().cloned().collect() }); for (id, key) in all { flush(&id, key) } }
fn flush_all() { let all: Vec<Key> = S.with_borrow(|s| s.autos.iter().filter(|a| a.1.dirty).map(|a| a.0.clone()).collect()); for (id, key) in all { flush(&id, key) } }

fn home(p: &Value) -> &'static str { match p.i("stage_num") { ..=1 => "outline", 2 | 10 => "package", 4 if p.b("has_mistakes") && !p.b("has_cuts") => "cuts", _ if p["media"].b("final") || p["media"].b("raw") => "watch", _ => "outline" } }
fn data() -> Option<Rc<Value>> { store::peek(&project_path(&id())) }
fn tab(p: &Value) -> String { let t = shell::part(2); if ["watch", "cuts", "package", "details", "outline", "files"].contains(&t.as_str()) { t } else { home(p).into() } }
fn cl(v: &Value, k: &str, tenths: bool) -> String { format::clock(v.f(k), tenths) }

// ── Drawing it ─────────────────────────────────────────────────────────────
pub fn fill(a: &App, st: &Value) {
    let v = a.global::<Video>(); let id = id(); let path = project_path(&id); let full = store::data(&path); let list = store::data("/api/projects");
    v.set_trouble(if full.is_none() { store::error(&path).map_or(String::new(), |e| e.text) } else { String::new() }.into());
    let brief = list.as_ref().and_then(|l| l.a("projects").iter().find(|p| p.s("id") == id)); let Some(p) = full.as_deref().or(brief) else { return v.set_known(false) }; v.set_known(true);
    let ready = full.is_some(); let tab = if shell::part(2) == "upload" { "upload".into() } else { tab(p) }; let m = &p["metadata"]; let media = &p["media"];
    let title = or(p.s("title"), p.s("name")); v.set_title(title.into()); v.set_name(if !p.s("title").is_empty() && p.s("title") != p.s("name") { p.s("name") } else { "" }.into()); v.set_stage(p.s("stage_name").into());
    v.set_public(if p.b("scheduled_date") { format!("public {}", format::when(&format::pub_date(p.s("scheduled_date")))) } else { String::new() }.into()); v.set_yt(p.s("yt_url").into());
    let jobs = st.a("jobs"); let job = jobs.iter().find(|j| p.b("job") && j["id"] == p["job"]).or_else(|| jobs.iter().find(|j| j.s("project") == id && matches!(j.s("status"), "running" | "queued" | "waiting_pc")));
    v.set_has_job(job.is_some()); v.set_job_open(job.is_some()); v.set_stopped(videos::stopped(p).unwrap_or_default().into());
    if let Some((at, how)) = videos::rendering(p) { v.set_has_job(true); v.set_job_title(videos::render_name(p).into()); v.set_job_progress(at); v.set_job_note([p["render"].s("text"), &how].into_iter().filter(|t| !t.is_empty()).collect::<Vec<_>>().join(". ").into()) }
    else if let Some(j) = job { v.set_job_title(j.s("title").into()); v.set_job_progress(j.f("progress").unwrap_or(-1.) as f32); v.set_job_note(match j.s("status") { "waiting_pc" => "Waiting for the PC", "queued" => "In line", _ => or(j.s("progress_text"), "Working on it") }.into()) }
    v.set_next(or(p.s("next"), "Nothing left to do").into()); let act = &p["action"]; let here = ready && act.s("type") == "open" && act.s("route").trim_start_matches(['#', '/']) == video_route(&id, &tab).trim_start_matches('/');
    let unsure = p["title_reviewed"] == Value::Bool(false); v.set_act(if here { "" } else { act.s("label") }.into()); v.set_act_go(!(tab == "cuts" || (tab == "package" && unsure))); v.set_steps(steps(p.a("steps"))); v.set_broll_due(p.i("stage_num") == 5); v.set_also(p["meanwhile"].s("label").into()); v.set_broll_open(!p.b("yt_url") && !p.b("broll_made")); v.set_broll_skipped(p.b("broll_skipped")); v.set_tab(tab.as_str().into());
    if !ready { return v.set_ready(false) }
    if tab == "upload" { player::close(); if st.is_null() { return } upload(a, p, st); return v.set_ready(true) }
    let posts: Vec<&Value> = p.a("announcements").iter().filter(|a| a.s("state") != "dismissed").collect();
    v.set_posts(rows("video/posts", if posts.iter().any(|a| a.s("state") != "sent") { posts.iter().map(|a| { let s = a.s("state"); PostRow { name: a.s("label").into(), failed: s == "failed", note: format!("{}{}{}", match s { "waiting" => "Waits until the video is public", "pending" => "Ready to send", "sending" => "Sending", "sent" => "Sent", "failed" if a.b("not_posted") => "Didn't go out", "failed" => "May not have gone out", o => o }, if s == "sent" && a.b("at") { format!(" {}", format::ago(a.s("at"))) } else { String::new() }, if a.b("error") { format!(": {}", a.s("error")) } else { String::new() }).into(), send: if a.b("can_send") { if s == "failed" { "Send again" } else { "Send" } } else { "" }.into(), skip: matches!(s, "waiting" | "pending" | "failed") } }).collect() } else { vec![] }));
    let mistakes: Vec<(f64, &str)> = p.a("mistakes").iter().filter_map(|m| Some((m.f("time").or_else(|| format::seconds(m.s("time")))?, m.s("label")))).collect();
    let marked = || mistakes.iter().map(|(t, l)| Mark { at: *t as f32, end: 0., kind: "mistake".into(), text: (*l).into() }).collect::<Vec<_>>();
    let mistake_rows = || mistakes.iter().map(|(t, l)| Flag { at: format::clock(Some(*t), false).into(), kind: "mistake".into(), text: (*l).into(), ..Default::default() }).collect::<Vec<_>>();
    v.set_has_final(media.b("final")); v.set_has_raw(media.b("raw"));
    match tab.as_str() {
        "watch" => {
            v.set_no_video(!media.b("final") && !media.b("raw")); v.set_both(media.b("final") && media.b("raw")); let which = S.with_borrow_mut(|s| { if s.which.is_empty() || !media.b(&s.which) { s.which = if media.b("final") { "final" } else { "raw" }.into() } s.which.clone() }); v.set_which(which.as_str().into());
            let s = &p["summary"]; v.set_took(match &s["runtime"] { Value::Null => String::new(), Value::Number(n) => format!("Processing took {}", format::clock(n.as_f64(), false)), t => if t.text().is_empty() { String::new() } else { format!("Processing took {}", t.text()) } }.into());
            let last = which == "final"; let flags = if last { flags(p) } else { vec![] }; v.set_flags_title(if last { "Worth a look" } else { "Marked mistakes" }.into()); v.set_can_cut(last && media.b("raw"));
            v.set_flags_none(if last { or(s.s("review_note"), "No flags. It looks clean.") } else { "No mistakes were marked while recording." }.into()); v.set_flags_hint(if last && !flags.is_empty() { s.s("review_note") } else { "" }.into()); v.set_flags_hint2(if last { s.s("repetition_note") } else { "" }.into());
            v.set_flags(rows("video/flags", if last { flags.iter().map(|(k, f)| Flag { at: cl(f, "start", false).into(), kind: (*k).into(), text: f.s("text").into(), note: match f.s("kind") { "audio" => "Sound", "video" => "Picture", "cut" => "Said twice, could go", "tighten" => "Said twice, could be shorter", "check" => "Might be a repeat", _ => "Have a look" }.into(), cut: !f["original_start"].is_null() && media.b("raw") }).collect() } else { mistake_rows() }));
            let marks = if last { flags.iter().map(|(k, f)| Mark { at: f.f("start").unwrap_or(0.) as f32, end: f.f("end").unwrap_or(0.) as f32, kind: (*k).into(), text: f.s("text").into() }).collect() } else { marked() };
            player::show(media.b(&which).then(|| Film { url: media.s(&which).into(), length: p.f(if last { "duration" } else { "raw_duration" }).unwrap_or(0.), marks, ..Default::default() }))
        }
        "cuts" => {
            v.set_no_cuts(if media.b("raw") { "" } else if !p.a("raw_files").is_empty() { "The recording is on the PC. You can cut it when the PC is connected." } else { "Cuts are made on the recording. File one from the Videos screen first." }.into()); if !media.b("raw") { return v.set_ready(true) }
            let was = was(p); let text = format!("{was:?}"); // cuts changed elsewhere: take them when nothing here is unsaved
            S.with_borrow_mut(|s| { if s.saved != text { if s.cuts.get(&id).is_some_and(|c| format!("{c:?}") == s.saved) { s.cuts.remove(&id); } s.saved = text } });
            let mine = S.with_borrow(|s| s.cuts.get(&id).cloned()).unwrap_or_else(|| was.clone()); let long = p.f("raw_duration").unwrap_or(0.); let read: Vec<_> = mine.iter().map(|c| check(c, long)).collect(); let good: Vec<(f64, f64)> = read.iter().filter_map(|r| r.as_ref().ok().copied()).collect(); let dirty = mine != was;
            v.set_cuts(rows("video/cuts", mine.iter().zip(&read).map(|((a, b), r)| CutRow { a: a.into(), b: b.into(), len: r.as_ref().map_or(String::new(), |r| format!("{:.1} s", r.1 - r.0)).into(), bad: r.as_ref().err().map_or("", |e| e).into() }).collect()));
            let total: f64 = good.iter().map(|g| g.1 - g.0).sum(); v.set_cuts_total(if total > 0. { format!("{} removed", format::clock(Some(total), false)) } else { String::new() }.into()); v.set_cuts_go(!good.is_empty()); v.set_cuts_bad(read.iter().any(|r| r.is_err())); v.set_cuts_dirty(dirty);
            v.set_cuts_hint(if dirty { "Not saved yet." } else if p.b("cuts_draft") { "Saved. Processing waits until you start it." } else { "" }.into()); v.set_mistakes(rows("video/mistakes", mistake_rows()));
            let (from, skip, note) = S.with_borrow(|s| (s.from, s.skip, s.note.clone())); v.set_cut_open(from.is_some()); v.set_cuts_note(note.into()); v.set_skip(skip);
            player::show(Some(Film { url: media.s("raw").into(), length: long, marks: marked(), cuts: good.iter().map(|g| Cut { start: g.0 as f32, end: g.1 as f32 }).collect(), pending: from, skip_cuts: skip, ..Default::default() }))
        }
        "package" => {
            player::close(); let now = or(m.s("title"), p.s("title")); v.set_now(now.into()); v.set_unsure(unsure && !now.is_empty()); let own = v.get_own(); let own = own.trim(); v.set_own_length(own.chars().count() as i32);
            let had: Vec<&str> = m.a("previousTitles").iter().rev().filter_map(|t| t.as_str()).filter(|t| *t != now).collect(); let last = had.first().copied();
            v.set_titles(rows("video/titles", p.a("titles").iter().map(|t| TitleRow { rank: num(&t["rank"]).into(), title: t.s("title").into(), total: num(&t["total"]).into(), long: t.s("title").chars().count() > 100, on: t.s("title") == now, last: last == Some(t.s("title")) }).collect()));
            v.set_earlier(rows("video/earlier", had.iter().filter(|h| !p.a("titles").iter().any(|t| t.s("title") == **h)).map(|h| TitleRow { title: (*h).into(), last: last == Some(*h), ..Default::default() }).collect()));
            v.set_keep(if unsure && !now.is_empty() { format!("Keep \"{}\"", if now.chars().count() > 40 { now.chars().take(40).collect::<String>() + "…" } else { now.into() }) } else { String::new() }.into());
            card(&v, p, or(own, now)); v.set_card_date(published(p).into());
            v.set_thumbs(rows("video/thumbs", p.a("thumbnails").iter().map(|t| fresh(p, &format!("/media/{}/{}", net::enc(&id), net::enc(t.text()))).into()).collect()))
        }
        "details" => {
            player::close(); let stamps = m.a("timestamps").iter().map(|t| format!("{} {}", t.s("timestamp"), t.s("topic"))).collect::<Vec<_>>().join("\n");
            if let Some(x) = feed(&id, "description", m.s("description").into()) { v.set_desc(x.text().into()) } if let Some(x) = feed(&id, "tweetTemplate", m.s("tweetTemplate").into()) { v.set_post(x.text().into()) } if let Some(x) = feed(&id, "timestamps", stamps.into()) { v.set_stamps(x.text().into()) }
            feed(&id, "publishDate", format::pub_date(or(m.s("publishDate"), p.s("scheduled_date"))).into()); feed(&id, "resources", if m["resources"].is_array() { m["resources"].clone() } else { json!([]) });
            let date = value(&id, "publishDate"); let date = date.text(); let past = !date.is_empty() && !format::future(date) && !p.b("yt_url"); v.set_date(format::to_input(date).into()); v.set_date_past(past);
            v.set_date_hint(if past { "This date has passed. Pick a new one.".into() } else if !date.is_empty() { format!("{}, {}", format::when(date), format::ago(date)) } else { "Leave empty to decide when you upload.".to_string() }.into());
            let post = value(&id, "tweetTemplate"); v.set_post_hint(if !post.text().is_empty() && !post.text().contains("{url}") { "Add {url} where the video link should go." } else { "{title} and {url} get filled in." }.into());
            let res = value(&id, "resources"); v.set_links(rows("video/links", res.as_array().map_or(vec![], |r| r.iter().map(|r| LinkRow { name: r.s("key").into(), url: r.s("url").into(), hint: if r.b("quote") { format!("{}\"{}\"", if r.b("timestamp") { format!("{} ", r.s("timestamp")) } else { String::new() }, r.s("quote")) } else { String::new() }.into() }).collect())));
            v.set_desc_saved(saved(&id, "description")); v.set_stamps_saved(saved(&id, "timestamps")); v.set_post_saved(saved(&id, "tweetTemplate")); v.set_date_saved(saved(&id, "publishDate")); v.set_links_saved(saved(&id, "resources"))
        }
        "outline" => {
            player::close(); if let Some(x) = feed_from(&id, "outline", p.s("outline").into(), mtime(p)) { v.set_outline(x.text().into()) }
            let now = value(&id, "outline");
            let words = now.text().split_whitespace().count(); v.set_words(format!("{}, about {} spoken", format::plural(words, "word"), format::plural(((words as f64 / 150.).round() as usize).max(1), "minute")).into()); v.set_outline_saved(saved(&id, "outline"));
            let no_cta = p["outline_has_cta"] == Value::Bool(false); let mut miss: Vec<String> = p.a("outline_missing_sections").iter().map(|s| format!("the {} section", s.text())).collect(); if no_cta { miss.push("a [LIKE / SUBSCRIBE] line".into()) }
            v.set_missing(if miss.is_empty() { String::new() } else { format!("Still needs {}", miss.join(" and ")) }.into()); v.set_no_cta(no_cta); let theirs = S.with_borrow(|s| s.autos.get(&(id.clone(), "outline")).and_then(|a| a.theirs.as_ref()).map(|t| t.0.clone())); v.set_clash(theirs.is_some()); v.set_theirs(theirs.unwrap_or_default().into()); read::changed(a, &v.get_outline())
        }
        _ => { player::close(); v.set_files(rows("video/files", p.a("files").iter().map(|f| FileRow { name: f.s("name").into(), kind: f.s("kind").into(), size: format::size(f.f("size")).into(), changed: format::ago(f.s("mtime")).into() }).collect())) }
    }
    v.set_ready(true)
}
fn num(v: &Value) -> String { match v { Value::Null => String::new(), Value::String(s) => s.clone(), v => v.to_string().trim_end_matches(".0").into() } }
/// A picture's address with its file's time on it: a new picture under the same name shows at once.
fn fresh(p: &Value, url: &str) -> String { let file = p.a("files").iter().find(|f| !url.contains('?') && url.rsplit('/').next() == Some(net::enc(f.s("name")).as_str())); file.map_or(url.into(), |f| format!("{url}?v={}", net::enc(f.s("mtime")))) }
/// The line under the card's title: whether the video is on YouTube, and since or from when.
fn published(p: &Value) -> String {
    if !p.b("yt_url") { return "Not published yet".into() }
    let at = format::pub_date(p.s("scheduled_date")); if format::future(&at) { return format!("Goes public {}", format::when(&at)) }
    let on = or(p.s("scheduled_date"), p.s("uploaded_date")); if on.is_empty() { "Published".into() } else { format!("Published {}", format::day(on)) }
}
fn card(v: &Video, p: &Value, title: &str) { v.set_card_title(or(title, "No title yet").into()); v.set_card_thumb(fresh(p, or(p["upload"].s("thumbnail"), p.s("thumb"))).into()); v.set_card_dur(p.f("duration").map_or(String::new(), |d| format::clock(Some(d), false)).into()) }
fn flags(p: &Value) -> Vec<(&'static str, &Value)> { let s = &p["summary"]; let mut all: Vec<_> = s.a("review").iter().map(|f| ("review", f)).chain(s.a("repetition").iter().map(|f| ("repetition", f))).collect(); all.sort_by(|a, b| a.1.f("start").unwrap_or(0.).total_cmp(&b.1.f("start").unwrap_or(0.))); all }
fn was(p: &Value) -> Vec<(String, String)> { p.a("cuts").iter().map(|c| (cl(c, "start", true), cl(c, "end", true))).collect() }
/// A cut's times, or what's wrong with them. `len` is the recording's length, 0 when it isn't known.
fn check(c: &(String, String), len: f64) -> Result<(f64, f64), &'static str> {
    let (Some(a), Some(b)) = (format::seconds(&c.0), format::seconds(&c.1)) else { return Err("Type times like 2:05 or 1:02:05.5") };
    if b <= a { Err("The end has to come after the start") } else if len > 0. && a > len { Err("That is after the recording ends") } else { Ok((a, b)) }
}

// ── Cuts ───────────────────────────────────────────────────────────────────
fn change(f: impl FnOnce(&mut Vec<(String, String)>)) { let (id, Some(p)) = (id(), data()) else { return }; let was = was(&p); S.with_borrow_mut(|s| { let mine = s.cuts.entry(id.clone()).or_insert_with(|| was.clone()); f(mine); if *mine == was { s.cuts.remove(&id); } }); refresh() }
fn sort(c: &mut [(String, String)]) { c.sort_by(|a, b| format::seconds(&a.0).unwrap_or(1e9).total_cmp(&format::seconds(&b.0).unwrap_or(1e9))) }
fn cut_in() { let t = player::at(); S.with_borrow_mut(|s| { s.from = Some(t); s.note = format!("Cut starts at {}. Press O where it ends.", format::clock(Some(t), true)) }); refresh() }
fn cut_out() {
    let t = player::at(); let note = |n: &str| { S.with_borrow_mut(|s| s.note = n.into()); refresh() }; let Some(from) = S.with_borrow(|s| s.from) else { return note("Press I where the cut starts first.") }; if t <= from { return note("The end has to come after the start.") }
    let (a, b) = (format::clock(Some(from), true), format::clock(Some(t), true)); S.with_borrow_mut(|s| { s.from = None; s.note = format!("Added {a} to {b}.") }); change(|c| { c.push((a, b)); sort(c) })
}
fn save_cuts(process: bool) {
    let (id, Some(p)) = (id(), data()) else { return }; let mine = S.with_borrow(|s| s.cuts.get(&id).cloned()).unwrap_or_else(|| was(&p)); let long = p.f("raw_duration").unwrap_or(0.); let good: Vec<Value> = mine.iter().filter_map(|c| check(c, long).ok()).map(|(a, b)| json!({ "start": a, "end": b })).collect();
    let name = p.s("name").to_string(); let i = id.clone(); let cuts = good.clone(); let go = move || tell("PUT", format!("{}/cuts", project_path(&i)), json!({ "cuts": cuts, "process": process }), move |_| {
        store::patch(&project_path(&i), |d| { d["cuts"] = cuts.into(); d["has_cuts"] = true.into() }); S.with_borrow_mut(|s| s.cuts.remove(&i));
        if process { shell::toast_to("Cuts saved, processing started", &name, "/jobs") } else { shell::note("Cuts saved", &name) } store::load(&project_path(&i)); store::load("/api/state")
    });
    if process && good.is_empty() && p.b("has_mistakes") { return shell::confirm(shell::Ask { title: "Process without cuts?".into(), body: "You marked mistakes in this recording. They would stay in the video.".into(), yes: "Process anyway".into(), ..Default::default() }, move |y| if y { go() }) } go()
}
/// The outline is on show, so there's something to read.
pub fn reads() -> bool { shell::part(0) == "video" && app().is_some_and(|a| { let v = a.global::<Video>(); v.get_ready() && v.get_tab() == "outline" }) }
pub fn key(k: &str) -> bool {
    let tab = app().map_or(String::new(), |a| a.global::<Video>().get_tab().into());
    match k { "i" if tab == "cuts" => cut_in(), "o" if tab == "cuts" => cut_out(), "Escape" if tab == "cuts" && S.with_borrow(|s| s.from.is_some()) => { S.with_borrow_mut(|s| { s.from = None; s.note.clear() }); refresh() } "Escape" => shell::go(&if tab == "upload" { video_route(&id(), "") } else { "/videos".into() }), _ => return false }
    true
}

// ── Title and thumbnail ────────────────────────────────────────────────────
fn use_title(title: &str) {
    let (id, title) = (id(), title.trim().to_string()); if title.is_empty() { return } let Some(p) = data() else { return }; let old = or(p["metadata"].s("title"), p.s("title")).trim().to_string(); let unsure = p["title_reviewed"] == Value::Bool(false);
    let typed = app().map_or(String::new(), |a| a.global::<Video>().get_own().trim().to_string()); let typed = if typed == title { String::new() } else { typed }; // typed but not used yet: undo gives it back
    set_title(id.clone(), title.clone(), true, move || {
        if let Some(a) = app() && self::id() == id { a.global::<Video>().set_own("".into()) } if old.is_empty() || old == title { return shell::note("Title set", &title) }
        shell::toast(shell::Say { title: "Title changed".into(), body: format!("It was \"{old}\""), undo: Some(Box::new(move || set_title(id.clone(), old.clone(), !unsure, move || {
            if let Some(a) = app() && self::id() == id && a.global::<Video>().get_own().is_empty() { a.global::<Video>().set_own(typed.into()); refresh() } shell::note("Title put back", &old)
        }))), ..Default::default() })
    })
}
fn set_title(id: String, title: String, reviewed: bool, done: impl FnOnce() + 'static) {
    let mut c = json!({ "title": title }); if !reviewed { c["titleReviewed"] = false.into() }
    tell("PATCH", format!("{}/metadata", project_path(&id)), c, move |r| { store::patch(&project_path(&id), |d| { d["title"] = title.as_str().into(); d["title_reviewed"] = reviewed.into(); if r["metadata"].is_object() { d["metadata"] = r["metadata"].clone() } }); done(); store::load(&project_path(&id)) })
}
/// Pictures dropped, pasted or chosen, by name and content. The video is the one he was on when he began: he may be on another by now.
pub fn add_pictures(id: String, all: Vec<(String, Vec<u8>)>) {
    for (name, bytes) in all {
        let kind = if bytes.starts_with(b"\x89PNG") { "image/png" } else if bytes.starts_with(b"\xff\xd8\xff") { "image/jpeg" } else if bytes.starts_with(b"RIFF") && bytes.get(8..12) == Some(b"WEBP") { "image/webp" } else { shell::toast(shell::Say { title: "Use a PNG, JPG or WebP picture".into(), body: name, error: true, ..Default::default() }); continue };
        let (path, i) = (format!("{}/thumbnail?name={}", project_path(&id), net::enc(&name)), id.clone());
        aside(move || net::raw("POST", &path, kind, Some(&bytes)), move |r| { match r { Ok(_) => shell::note("Thumbnail added", &name), Err(e) => shell::oops(&e) } store::load(&project_path(&i)); store::load("/api/projects") })
    }
}
pub fn takes_pictures() -> bool { app().is_some_and(|a| a.global::<Shell>().get_page() == "video" && a.global::<Video>().get_tab() == "package") }
pub fn add_files(id: String, files: Vec<std::path::PathBuf>) { aside(move || files.into_iter().filter_map(|f| { let small = std::fs::metadata(&f).ok()?.len() < 60 << 20; Some((f.file_name()?.to_string_lossy().into_owned(), if small { std::fs::read(&f).ok()? } else { vec![] })) }).collect::<Vec<_>>(), move |all| add_pictures(id, all)) }

// ── Review and upload ──────────────────────────────────────────────────────
fn upload(a: &App, p: &Value, st: &Value) {
    let (u, m, v, id) = (&p["upload"], &p["metadata"], a.global::<Upload>(), id()); let planned = format::pub_date(or(u.s("publish_at"), m.s("publishDate"))); let slot = st["channel"]["next_upload"].s("suggested_slot"); let slot_ok = format::future(slot);
    let f = S.with_borrow_mut(|s| { let u = s.ups.entry(id.clone()).or_default(); u.now(p.s("yt_url"), !planned.is_empty() || slot_ok, format::to_input(or(&planned, slot))); u.clone() });
    let bad = if !f.on_date { "" } else if f.at.is_empty() { "Pick a date and time." } else if !format::future(&f.at) { "That time has passed. Pick a later one." } else { "" }; let dated = f.on_date && bad.is_empty(); let posts = f.x as usize + f.substack as usize + f.email as usize;
    v.set_name(p.s("name").into()); v.set_already(p.b("yt_url")); let list = |k: &str| u.a(k).iter().map(|x| SharedString::from(x.text())).collect::<Vec<_>>(); let problems = u.a("problems").len(); v.set_problems(rows("upload/problems", list("problems"))); v.set_warnings(rows("upload/warnings", list("warnings")));
    v.set_on_date(f.on_date); v.set_at(f.at.as_str().into()); v.set_date_bad(!bad.is_empty()); v.set_date_hint(if bad.is_empty() { format!("{}. It stays private until then.", format::ago(&f.at)) } else { bad.into() }.into()); v.set_slot(if slot_ok && format::to_input(slot) != f.at { format!("Use the best slot, {}", format::when(slot)) } else { String::new() }.into());
    v.set_x(f.x); v.set_substack(f.substack); v.set_email(f.email); v.set_checks(f.checks); v.set_tell_hint(if dated { "These wait until the video is public, then Today asks you to send them." } else { "These go out as soon as the video is up." }.into());
    let title = or(m.s("title"), p.s("title")); v.set_who([(f.x, "X"), (f.substack, "Substack")].iter().filter(|x| x.0).map(|x| x.1).collect::<Vec<_>>().join(" and ").into()); let text = or(u.s("post_text"), m.s("tweetTemplate")).replace("{title}", title).replace("{url}", "youtu.be/…"); v.set_text(or(&text, "No post text yet. Add it under Details.").into());
    v.set_mail_title(title.into()); v.set_mail_text(m.s("description").split("\n\n").next().unwrap_or("").into()); v.set_desc(or(or(u.s("description_preview"), m.s("description")), "No description yet.").into());
    v.set_label(format!("{}{}", if dated { format!("Upload and schedule for {}", format::when(&f.at)) } else { "Upload and publish now".into() }, match posts { 0 => String::new(), 1 if f.email => ", then 1 email".into(), n => format!(", then {}", format::plural(n, "post")) }).into());
    v.set_can(problems == 0 && u["ready"] != Value::Bool(false) && bad.is_empty() && !p.b("job")); v.set_note_bad(!p.b("job") && !f.err.is_empty());
    v.set_note(if p.b("job") { "Something is still running for this video.".into() } else if !f.err.is_empty() { f.err.clone() } else if problems > 0 { format!("Fix the {} above first.", if problems == 1 { "problem" } else { "problems" }) } else { String::new() }.into());
    let c = a.global::<Video>(); card(&c, p, title); c.set_card_date(if dated { format!("Goes public {}", format::when(&f.at)) } else { "Goes public right after the upload".into() }.into())
}
fn up(f: impl FnOnce(&mut Up)) { let id = id(); S.with_borrow_mut(|s| if let Some(u) = s.ups.get_mut(&id) { f(u) }); refresh() }
fn send() {
    let (id, Some(p), Some(f)) = (id(), data(), S.with_borrow(|s| s.ups.get(&id()).cloned())) else { return }; up(|u| u.err.clear()); let title = or(p["metadata"].s("title"), p.s("title")).to_string();
    let body = json!({ "keep_checks": f.checks, "announce": { "x": f.x, "substack": f.substack, "email": f.email }, "publish_at": if f.on_date { format::from_input(&f.at) } else { None } });
    if let Some(a) = app() { a.global::<Upload>().set_can(false) }
    api("POST", format!("{}/upload", project_path(&id)), Some(body), move |r| match r { Err(e) if on_show(&id) && shell::part(2) == "upload" => up(|u| u.err = e.text), Err(e) => shell::bad(&format!("{title}: {}", e.text)), Ok(j) => { store::load("/api/state"); store::load("/api/projects"); let j = if j["job"].is_object() { &j["job"] } else { &j }; shell::toast_to("Upload started", &title, &if j.s("id").is_empty() { "/jobs".into() } else { format!("/jobs/{}", j.s("id")) }); if on_show(&id) { shell::go(&video_route(&id, "")) } } })
}

pub fn hook(a: &App) {
    let v = a.global::<Video>(); v.on_retry(|| store::load(&project_path(&id()))); v.on_set_tab(|t| { flush_all(); shell::go(&video_route(&id(), &t)) }); v.on_skip_broll(|on| videos::skip_broll(&id(), on)); v.on_see_job(|| if let (Some(st), Some(p)) = (store::peek("/api/state"), data()) { let id = id(); if let Some(j) = st.a("jobs").iter().find(|j| p.b("job") && j["id"] == p["job"]).or_else(|| st.a("jobs").iter().find(|j| j.s("project") == id && matches!(j.s("status"), "running" | "queued" | "waiting_pc"))) { shell::go(&format!("/jobs/{}", j.s("id"))) } }); v.on_run(|| if let Some(p) = data() { run(&p["action"], &p) }); v.on_run_also(|| if let Some(p) = data() { run(&p["meanwhile"], &p) });
    fn post(i: i32) -> Option<(String, Value)> { let p = data()?; let a = p.a("announcements").iter().filter(|a| a.s("state") != "dismissed").nth(i as usize)?.clone(); Some((format!("/api/announcements/{}/{}", net::enc(&id()), a.s("channel")), a)) }
    fn call(path: String, body: Value) { let id = id(); tell("POST", path, body, move |_| { store::load(&project_path(&id)); store::load("/api/state") }) }
    v.on_post_skip(|i| if let Some((path, _)) = post(i) { call(path, json!({ "action": "dismiss" })) });
    v.on_post_send(|i| if let Some((path, a)) = post(i) { let again = a.s("state") == "failed"; let to = a.s("label"); shell::confirm(shell::Ask { title: format!("Send to {to}{}?", if again { " again" } else { "" }), body: if a.b("not_posted") { "It didn't go out last time. This sends it right away.".into() } else if again { format!("Look at {to} first. It may already be out, and this would send it twice.") } else { "This goes out right away.".into() }, list: if a.b("text") { vec![a.s("text").into()] } else { vec![] }, yes: if a.b("not_posted") { "Send again" } else if again { "I looked, send it" } else { "Send now" }.into(), ..Default::default() }, move |y| if y { call(path, if again { json!({ "action": "send", "checked": true }) } else { json!({ "action": "send" }) }) }) });
    v.on_set_which(|w| { S.with_borrow_mut(|s| s.which = w.into()); refresh() }); v.on_open_on(|w| open_on(&id(), &w));
    v.on_play_flag(|i| if let Some(p) = data() { let last = S.with_borrow(|s| s.which == "final"); if last { if let Some(f) = flags(&p).get(i as usize) { player::play_from((f.1.f("start").unwrap_or(0.) - 1.).max(0.)) } } else { play_mistake(&p, i) } });
    fn play_mistake(p: &Value, i: i32) { if let Some(t) = p.a("mistakes").iter().filter_map(|m| m.f("time").or_else(|| format::seconds(m.s("time")))).nth(i as usize) { player::play_from((t - 8.).max(0.)) } }
    v.on_play_mistake(|i| if let Some(p) = data() { play_mistake(&p, i) });
    v.on_cut_flag(|i| if let Some(p) = data() { if let Some((_, f)) = flags(&p).get(i as usize) { let c = (cl(f, "original_start", true), cl(f, "original_end", true)); change(|all| { all.push(c); sort(all) }); shell::go(&video_route(&id(), "cuts")) } });
    v.on_set_skip(|s| { S.with_borrow_mut(|x| x.skip = s); refresh() }); v.on_cut_in(cut_in); v.on_cut_out(cut_out); v.on_cut_add(|| change(|c| c.push(Default::default()))); v.on_cut_drop(|i| change(|c| { c.remove(i as usize); })); v.on_cut_edit(|i, first, t| change(|c| if let Some(c) = c.get_mut(i as usize) { if first { c.0 = t.into() } else { c.1 = t.into() } })); v.on_cuts_save(save_cuts);
    v.on_cut_play(|i| if let Some(p) = data() { let c = S.with_borrow(|s| s.cuts.get(&id()).cloned()).unwrap_or_else(|| was(&p)); if let Some(Ok(c)) = c.get(i as usize).map(|c| check(c, p.f("raw_duration").unwrap_or(0.))) { player::play_from((c.0 - 2.).max(0.)) } });
    v.on_own_edited(refresh); v.on_use(|t| use_title(&t)); v.on_use_own(|| if let Some(a) = app() { let t = a.global::<Video>().get_own(); if (1..=100).contains(&t.trim().chars().count()) { use_title(&t) } });
    v.on_view(|u| shell::open_url(&net::address(&u))); v.on_pick_picture(|| { let id = id(); aside(pick_files, move |f| add_files(id, f)) }); v.on_ask_claude(|| if let Some(p) = data() { start_job(json!({ "type": "claude", "task": "thumbnail", "project": id(), "title": format!("Thumbnail ideas: {}", p.s("name")) }), false, |_| {}) });
    fn key_of(k: &str) -> &'static str { ["description", "timestamps", "tweetTemplate", "publishDate", "resources", "outline"].into_iter().find(|x| *x == k).unwrap_or("outline") }
    v.on_edited(|k, t| { let k = key_of(&k); if k == "publishDate" { up(|u| u.dated = false) } set(k, if k == "publishDate" { format::from_input(&t).unwrap_or_default().into() } else { t.as_str().into() }) }); v.on_left(|k| flush(&id(), key_of(&k)));
    fn links(f: impl FnOnce(&mut Vec<Value>)) { let mut v = value(&id(), "resources"); if !v.is_array() { v = json!([]) } f(v.as_array_mut().unwrap()); set("resources", v) }
    v.on_link_add(|| links(|l| l.push(json!({ "key": "", "url": "" })))); v.on_link_drop(|i| links(|l| { l.remove(i as usize); })); v.on_link_edit(|i, name, t| links(|l| if let Some(r) = l.get_mut(i as usize) { r[if name { "key" } else { "url" }] = t.as_str().into() }));
    v.on_insert_cta(|at| if let Some(a) = app() { let v = a.global::<Video>(); let mut t = v.get_outline().to_string(); let at = (at as usize).min(t.len()); let at = (0..=at).rev().find(|i| t.is_char_boundary(*i)).unwrap_or(0); t.insert_str(at, "[LIKE / SUBSCRIBE]"); v.set_outline(t.as_str().into()); set("outline", t.into()) });
    v.on_settle(|mine| { let id = id(); let Some(text) = S.with_borrow_mut(|s| s.autos.get_mut(&(id.clone(), "outline"))?.settle(mine)) else { return }; if mine { flush(&id, "outline") } else { if let Some(a) = app() { a.global::<Video>().set_outline(text.as_str().into()) } set("outline", text.into()) } refresh() });
    a.global::<Do>().on_act(|k| if k == "back" { shell::go(&video_route(&id(), "")) });
    let u = a.global::<Upload>(); u.on_set_date(|d| up(|u| { u.on_date = d; u.dated = true })); u.on_set_at(|t| up(|u| { u.at = t.into(); u.dated = true })); u.on_send(send); u.on_flip(|k, on| up(|u| match k.as_str() { "x" => u.x = on, "substack" => u.substack = on, "email" => u.email = on, _ => u.checks = on }));
    u.on_use_slot(|| if let Some(st) = store::peek("/api/state") { let s = format::to_input(st["channel"]["next_upload"].s("suggested_slot")); up(|u| { u.at = s; u.dated = true }) });
}
/// The desktop's own file chooser.
fn pick_files() -> Vec<std::path::PathBuf> { super::portal::pictures().unwrap_or_default() }
#[cfg(test)] mod tests {
    use super::*;
    /// A draft of an outline that was read at `t0` and then written on.
    fn draft() -> Auto { let mut a = Auto::default(); assert_eq!(a.feed("old".into(), "t0".into()), Some("old".into())); a.val = "mine".into(); a.dirty = true; a }
    #[test] fn a_draft_keeps_the_version_it_was_made_from() {
        let mut a = draft(); a.again(); assert_eq!(a.feed("theirs".into(), "t1".into()), Some("mine".into())); assert_eq!(a.base, "t0"); // so the save is refused and he's asked
        a.dirty = false; assert_eq!(a.feed("theirs".into(), "t1".into()), Some("theirs".into())); assert_eq!(a.base, "t1");
    }
    #[test] fn a_clash_waits_until_he_picks() {
        let clash = || { let mut a = draft(); a.held = true; a.state = "Not saved".into(); a.theirs = Some(("theirs".into(), "t1".into())); a.again(); a };
        let a = clash(); assert!(a.held && a.theirs.is_some() && a.state == "Not saved");
        for (mine, text) in [(true, "mine"), (false, "theirs")] { let mut a = clash(); assert_eq!(a.settle(mine).as_deref(), Some(text)); assert!(a.val == text && a.base == "t1" && a.dirty && !a.held && a.theirs.is_none()); assert_eq!(a.settle(mine), None) }
    }
    #[test] fn upload_choices_stay_until_its_up() {
        let mut u = Up::default(); u.now("", true, "mon".into()); u.email = false; u.now("", true, "tue".into()); assert!(!u.email && u.x && u.at == "tue"); // no time picked: the planned one
        u.on_date = false; u.dated = true; u.now("", true, "wed".into()); assert!(!u.on_date && !u.email);
        u.now("youtu.be/a", true, "wed".into()); assert!(u.email && u.on_date); u.email = false; u.now("youtu.be/a", true, "wed".into()); assert!(!u.email);
    }
    #[test] fn cuts_end_with_the_recording() {
        let c = |a: &str, b: &str| (a.to_string(), b.to_string()); assert_eq!(check(&c("9:50", "9:58"), 600.), Ok((590., 598.))); assert!(check(&c("10:01", "10:05"), 600.).is_err()); assert!(check(&c("10:01", "10:05"), 0.).is_ok()); assert!(check(&c("2:00", "1:00"), 600.).is_err());
    }
}
