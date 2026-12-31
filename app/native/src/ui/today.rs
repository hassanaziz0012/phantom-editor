//! What needs him now.
use super::*;
use crate::json::or;

/// How a number moved, always with a sign, and whether it clearly fell (by 5% or more).
pub fn change(now: Option<f64>, was: Option<f64>, points: bool) -> Option<(String, bool)> {
    let (now, was) = (now?, was?); if !points && was == 0. { return None }
    let d = if points { now - was } else { (now - was) / was.abs() * 100. }; if d.abs() < 0.05 { return Some(("same".into(), false)) }
    let n = if points || d.abs() < 10. { format!("{:.1}", d.abs()) } else { format!("{:.0}", d.abs()) };
    Some((format!("{}{n}{}", if d > 0. { '+' } else { '−' }, if points { " pts" } else { "%" }), was != 0. && (now - was) / was.abs() <= -0.05))
}
/// Big numbers have to fit their tile: 98,765 stays, 123,456 becomes 123K.
pub fn big(n: Option<f64>, room: f64) -> String { match n { Some(n) if n.abs() >= room => if n.abs() < 1e6 { format!("{}K", (n / 1e3).round()) } else { format!("{:.1}M", n / 1e6) }, n => format::num(n) }.replace('-', "−") }
pub fn verdict(next: &Value) -> (String, String) {
    if !next.is_object() { return (String::new(), "No upload advice yet.".into()) }
    let (v, slot) = (next.s("verdict"), next.s("suggested_slot")); let slot = if slot.is_empty() { None } else { Some(format::when(slot)) };
    match v {
        "upload_now" => ("Good time to upload".into(), format!("The last video has gone quiet.{}", slot.map_or(String::new(), |s| format!(" Best slot: {s}.")))),
        "wait" => (slot.map_or("Wait for now".into(), |s| format!("Wait until {s}")), "The last video is still getting pushed.".into()),
        _ => ("Can't tell yet".into(), "The channel numbers are behind.".into()),
    }
}
/// The engine writes a time inside a text as {2027-01-03T20:00}; here it becomes one as he reads them.
fn times(t: &str) -> String { let mut p = t.split('{'); let mut o = p.next().unwrap_or("").to_string(); for x in p { match x.split_once('}') { Some((at, rest)) => { o += &format::when(at); o += rest } None => { o.push('{'); o += x } } } o }
/// Close the view of how the next upload is decided; false when it wasn't open.
pub fn hide_why(a: &App) -> bool { let t = a.global::<Today>(); let on = t.get_why_on(); t.invoke_why_close(); on }
fn video_of(a: &Value) -> String { let p = a.s("project"); if !p.is_empty() { return p.into() } a["action"].s("route").split_once("/video/").map_or(String::new(), |(_, r)| net::dec(r.split('/').next().unwrap_or(""))) }

pub fn fill(a: &App, st: &Value) {
    let t = a.global::<Today>(); if st.is_null() { return t.set_ready(false) }
    let data = store::data("/api/projects"); let thumb = |id: &str| data.as_ref().and_then(|d| d.a("projects").iter().find(|p| p.s("id") == id).map(|p| p.s("thumb").to_string())).unwrap_or_default();
    let need = |x: &Value| { let id = video_of(x); Need { id: x.s("id").into(), kind: x.s("kind").into(), title: x.s("title").into(), detail: x.s("detail").split_whitespace().collect::<Vec<_>>().join(" ").into(), first: x["action"].s("label").into(), second: x["secondary"].s("label").into(), icon: if x["action"].s("route").ends_with("/upload") { "upload" } else { "" }.into(), thumb: thumb(&id).into(), video: id.into() } };
    let all = st.a("today"); t.set_date(format::long_date().into()); t.set_has_hero(!all.is_empty()); if let Some(h) = all.first() { t.set_hero(need(h)) } t.set_needs(rows("today/needs", all.iter().skip(1).map(need).collect()));
    let live: Vec<&Value> = st.a("jobs").iter().filter(|j| matches!(j.s("status"), "running" | "queued" | "waiting_pc")).collect(); let c = &st["channel"]; let (n, p) = (&c["totals"], &c["previous"]);
    let slot = c["next_upload"].s("suggested_slot");
    t.set_clear_text(format!("Nothing needs you right now.{}{}", if live.is_empty() { String::new() } else { format!(" {} still going.", format::plural(live.len(), "job")) }, if slot.is_empty() { String::new() } else { format!(" Next good upload slot: {}.", format::when(slot)) }).into());
    t.set_has_numbers(n.f("views").is_some());
    let of = |k: &str, points| change(n.f(k), p.f(k), points); let text = |c: &Option<(String, bool)>| SharedString::from(c.as_ref().map_or("", |c| &c.0)); let (v, s, r) = (of("views", false), of("subscribers", false), of("ctr", true));
    t.set_views(big(n.f("views"), 1e5).into()); t.set_views_note(v.map_or(String::new(), |v| if v.0 == "same" { v.0 } else { format!("{} on the month before", v.0) }).into());
    t.set_subs(format!("{}{}", if n.f("subscribers").unwrap_or(0.) > 0. { "+" } else { "" }, big(n.f("subscribers"), 1e3)).into()); t.set_subs_note(text(&s)); t.set_subs_fell(s.is_some_and(|s| s.1));
    t.set_rate(format::pct(n.f("ctr")).into()); t.set_rate_note(text(&r)); t.set_rate_fell(r.is_some_and(|r| r.1));
    t.set_live(rows("today/live", live.iter().take(6).map(|j| { let (go, at) = (j.s("status") == "running", j.f("progress")); Live { id: j.s("id").into(), title: j.s("title").into(), percent: if go { at.map_or(String::new(), |p| format!("{}%", (p * 100.).round())) } else { String::new() }.into(), note: if go { or(j.s("progress_text"), "Running") } else if j.s("status") == "waiting_pc" { "Waiting for the PC" } else { "In line" }.into(), progress: if go { at.unwrap_or(-1.) as f32 } else { -5. }, wave: go && at.is_some() } }).collect()));
    let l = ["newest_video", "last_video", "newest", "video"].iter().map(|k| &c[*k]).find(|v| v.is_object()); t.set_has_last(l.is_some());
    if let Some(l) = l { let id = l.s("project"); t.set_last_title(l.s("title").into()); t.set_last_ago(format::ago(l.s("published")).into()); t.set_last_thumb(or(l.s("thumb"), &thumb(id)).into()); t.set_last_views(format::short(l.f("views")).into()); t.set_last_rate(format::pct(l.f("ctr")).into()); t.set_last_watched(format::pct(l.f("avg_view_pct")).into()); t.set_last_route(if id.is_empty() { "/channel".into() } else { video_route(id, "") }.into()) }
    let (a, b) = verdict(&c["next_upload"]); t.set_verdict(a.into()); t.set_verdict_more(b.into()); t.set_ready(true);
    let n = &c["next_upload"]; let why = n.a("why"); t.set_why_note(if why.is_empty() { "The steps show after the next look at your channel numbers.".into() } else { format!("Phantom asks these about your newest long video, in this order. Checked {}.", format::ago(n.s("checked_at"))) }.into());
    t.set_why(rows("today/why", why.iter().map(|w| Check { ask: w.s("ask").into(), answer: times(w.s("answer")).into(), text: times(w.s("text")).into(), state: w.s("state").into() }).collect()));
}
pub fn hook(a: &App) {
    a.global::<Today>().on_why_look(|| tell("POST", "/api/refresh", json!({ "what": "channel" }), |_| shell::note("Refreshing channel numbers", "")));
    a.global::<Today>().on_act(|i, second| { let Some(st) = store::peek("/api/state") else { return }; let Some(x) = st.a("today").get((i + 1) as usize) else { return }; run(&x[if second { "secondary" } else { "action" }], x) });
}
#[cfg(test)] mod tests {
    use super::*;
    #[test] fn times_in_a_text() {
        assert_eq!(times("After {2031-05-06T20:00}, before {2031-05-07T09:30}."), format!("After {}, before {}.", format::when("2031-05-06T20:00"), format::when("2031-05-07T09:30"))); assert_eq!(times("None here"), "None here"); assert_eq!(times("{2031-05-06T20:00}"), "Tue 6 May 2031 20:00"); assert_eq!(times("odd { one"), "odd { one");
    }
    #[test] fn moves() {
        assert_eq!(change(Some(110.), Some(100.), false), Some(("+10%".into(), false))); assert_eq!(change(Some(90.), Some(100.), false), Some(("−10%".into(), true))); assert_eq!(change(Some(4.1), Some(4.6), true), Some(("−0.5 pts".into(), true)));
        assert_eq!(change(Some(5.), Some(0.), false), None); assert_eq!(change(Some(5.), Some(5.), false), Some(("same".into(), false))); assert_eq!(big(Some(123456.), 1e5), "123K"); assert_eq!(big(Some(-98765.), 1e5), "−98,765");
    }
}
