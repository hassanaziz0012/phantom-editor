//! Channel numbers: one chart, the videos behind it, and when to upload next.
use super::*;
use super::today::change;

const PATH: &str = "/api/channel";
const METRICS: [(&str, &str); 4] = [("views", "Views"), ("impressions", "Times shown"), ("ctr", "Click rate"), ("subscribers", "Subscribers")];
struct State { metric: &'static str, sort: String, up: bool, at: Option<usize> }
thread_local! { static S: RefCell<State> = const { RefCell::new(State { metric: "views", sort: String::new(), up: false, at: None }) }; }
pub fn enter() { S.set(State { metric: "views", sort: "published".into(), up: false, at: None }) }
fn show(k: &str, n: Option<f64>) -> String { match k { "ctr" => format::pct(n), "subscribers" => format!("{}{}", if n.unwrap_or(0.) > 0. { "+" } else { "" }, format::num(n)), _ => format::num(n) } }
fn nice(max: f64) -> f64 { let p = 10f64.powf(if max > 0. { max } else { 1. }.log10().floor()); [1., 1.5, 2., 3., 4., 5., 6., 8., 10.].iter().map(|m| m * p).find(|x| *x >= max).unwrap_or(max) }
const H: f64 = 240.; const L: f64 = 46.; const R: f64 = 10.; const T: f64 = 14.; const B: f64 = 26.;

pub fn fill(a: &App) {
    let v = a.global::<Channel>(); let d = store::data(PATH); v.set_trouble(if d.is_none() { store::error(PATH).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return v.set_ready(false) };
    let (t, p, n, m) = (&d["totals"], &d["previous"], &d["next_upload"], S.with_borrow(|s| s.metric)); v.set_note(format!("last 28 days{}", if d.b("fetched_at") { format!(", updated {}", format::ago(d.s("fetched_at"))) } else { String::new() }).into()); v.set_problem(d.s("error").into()); v.set_metric(m.into());
    v.set_metrics(rows("channel/metrics", METRICS.iter().map(|(k, l)| { let c = change(t.f(k), p.f(k), *k == "ctr"); Metric { key: (*k).into(), label: (*l).into(), value: show(k, t.f(k)).into(), note: c.as_ref().map_or("", |c| &c.0).into(), fell: c.is_some_and(|c| c.1) } }).collect()));
    v.set_has_chart(!d.a("daily").is_empty()); chart(a, &d, m);
    let moved = |k: &str| change(t.f(k), p.f(k), false).map_or(String::new(), |c| c.0); let (w, x) = (moved("watch_time_hours"), moved("avg_view_duration_ms"));
    v.set_watch(t.f("watch_time_hours").map_or("–".into(), |h| format!("{} h", format::whole(h))).into()); v.set_watch_up(!w.starts_with('−')); v.set_watch_move(w.into()); v.set_average(format::clock(t.f("avg_view_duration_ms").map(|m| m / 1000.), false).into()); v.set_average_up(!x.starts_with('−')); v.set_average_move(x.into());
    let (a1, b1) = today::verdict(n); v.set_verdict(a1.into()); v.set_verdict_more(b1.into()); let mut facts = vec![]; let mut fact = |name: &str, text: String, note: String| facts.push(Fact { name: name.into(), text: text.into(), note: note.into() });
    let l = &n["last_video"]; if l.is_object() { fact("Last video", l.s("title").into(), format!("{} views in the last 24 h, {} at its best", format::num(l.f("views_last_24h")), format::num(l.f("views_best_24h")))) }
    let r = n.a("ready_between"); if r.len() > 1 && !r[0].text().is_empty() { fact("Goes quiet", format!("between {} and {}", format::when(r[0].text()), format::when(r[1].text())), String::new()) }
    if let Some(h) = n.f("typical_push_hours").filter(|h| *h != 0.) { fact("Usual push", format!("{:.1} days{}", h / 24., if n.a("history").is_empty() { String::new() } else { format!(", from your last {} videos", n.a("history").len()) }), String::new()) }
    let still = n.a("still_running"); if !still.is_empty() { fact("Still running", still.iter().map(|v| v.s("title")).collect::<Vec<_>>().join("\n"), String::new()) }
    for (i, x) in n.a("already_scheduled").iter().enumerate() { fact(if i == 0 { "Scheduled" } else { "" }, x.s("title").into(), if format::date(x.s("scheduled")).is_some() { format::when(x.s("scheduled")) } else { x.s("scheduled").into() }) }
    v.set_facts(rows("channel/facts", facts)); v.set_notes(rows("channel/notes", n.a("notes").iter().map(|x| x.text().into()).collect()));
    v.set_comments(rows("channel/comments", d.a("comments").iter().map(|c| Said { text: c.s("text").into(), who: c.s("author").into(), about: format!("on {}, {}", c.s("video_title"), if format::date(c.s("published")).is_some() { format::ago(c.s("published")) } else { c.s("published").into() }).into(), url: c.s("url").into() }).collect())); v.set_no_comments(if d.b("fetched_at") { "You've answered everyone." } else { "Not loaded yet." }.into());
    let (sort, up) = S.with_borrow(|s| (s.sort.clone(), s.up)); v.set_sort(sort.as_str().into()); v.set_up(up);
    let mut l: Vec<&Value> = d.a("videos").iter().collect(); l.sort_by(|a, b| { let g = |v: &Value| if sort == "published" && v.b("scheduled") { v["scheduled"].clone() } else { v[sort.as_str()].clone() }; let (x, y) = (g(a), g(b)); if x.is_null() || y.is_null() { return x.is_null().cmp(&y.is_null()) } let o = match (x.as_f64(), y.as_f64()) { (Some(x), Some(y)) => x.total_cmp(&y), _ => x.text().cmp(y.text()) }; if up { o } else { o.reverse() } });
    v.set_videos(rows("channel/videos", l.iter().map(|x| VideoStat { id: x.s("video_id").into(), project: if x.b("project") { video_route(x.s("project"), "") } else { String::new() }.into(), title: x.s("title").into(), thumb: x.s("thumb").into(), published: if x.b("scheduled") { format::when(x.s("scheduled")) } else { format::day(x.s("published")) }.into(), views: format::num(x.f("views")).into(), rate: format::pct(x.f("ctr")).into(), low: x["check"].b("needs_repackaging"), shown: format::short(x.f("impressions")).into(), watched: x.f("avg_view_pct").map_or("–".into(), |p| format!("{:.0}%", p)).into(), likes: format::num(x.f("likes")).into(), comments: format::num(x.f("comments")).into() }).collect()));
    v.set_ready(true)
}
fn chart(a: &App, d: &Value, k: &str) {
    let v = a.global::<Channel>(); let w = v.get_chart_w() as f64; let days = d.a("daily"); if w < 60. || days.is_empty() { return }
    let vals: Vec<Option<f64>> = days.iter().map(|r| r.f(k)).collect(); let known: Vec<f64> = vals.iter().flatten().copied().collect(); let (hi, lo) = (known.iter().copied().fold(0., f64::max), known.iter().copied().fold(0., f64::min)); let top = nice(hi); let low = if lo < 0. { -nice(-lo) } else { 0. };
    let last = (days.len() - 1).max(1) as f64; let x = |n: usize| L + n as f64 / last * (w - L - R); let y = |v: f64| T + (1. - (v - low) / if top - low == 0. { 1. } else { top - low }) * (H - T - B);
    let mut line = String::new(); let mut pen = false; for (n, v) in vals.iter().enumerate() { match v { None => pen = false, Some(v) => { line += &format!("{}{:.1} {:.1} ", if pen { 'L' } else { 'M' }, x(n), y(*v)); pen = true } } }
    v.set_area(if known.len() == vals.len() { format!("{line}L{:.1} {:.1} L{:.1} {:.1} Z", x(days.len() - 1), y(low), x(0), y(low)) } else { String::new() }.into()); v.set_line(line.into());
    v.set_grid(rows("channel/grid", [low, low + (top - low) / 2., top].iter().map(|g| Grid { y: y(*g) as f32, text: if k == "ctr" { if g.fract() != 0. { format!("{g:.1}%") } else { format!("{g:.0}%") } } else { format::short(Some(*g)) }.into() }).collect()));
    let every = (days.len() as f64 / ((w - L) / 90.).floor().max(2.)).ceil().max(1.) as usize; v.set_days(rows("channel/days", (0..days.len()).filter(|n| n % every == 0 && (*n == 0 || x(*n) < w - 40.)).map(|n| Day { x: x(n) as f32, text: format::day(days[n].s("date")).into(), first: n == 0 }).collect()));
    let dots: Vec<(usize, &str)> = d.a("videos").iter().filter_map(|v| Some((days.iter().position(|r| r.s("date") == v.s("published").get(..10).unwrap_or("-"))?, v.s("title")))).collect(); v.set_pubs(rows("channel/pubs", dots.iter().map(|d| x(d.0) as f32).collect()));
    let at = S.with_borrow(|s| s.at).filter(|i| *i < days.len()); v.set_at(at.map_or(-1, |i| i as i32));
    if let Some(i) = at { v.set_at_x(x(i) as f32); v.set_at_y(vals[i].map_or(-1., |v| y(v) as f32)); v.set_tip(show(k, vals[i]).into()); v.set_tip_day(format::day(days[i].s("date")).into()); v.set_tip_out(rows("channel/tip", dots.iter().filter(|d| d.0 == i).map(|d| format!("Published: {}", d.1).into()).collect())) }
}
fn redraw() { if let (Some(a), Some(d)) = (app(), store::peek(PATH)) { chart(&a, &d, S.with_borrow(|s| s.metric)) } }
pub fn hook(a: &App) {
    let v = a.global::<Channel>(); v.on_retry(|| store::load(PATH)); v.on_refresh(|| tell("POST", "/api/refresh", json!({ "what": "channel" }), |_| shell::note("Getting new numbers", ""))); v.on_sized(|| later(0, redraw));
    v.on_pick(|k| { S.with_borrow_mut(|s| s.metric = METRICS.iter().find(|m| k == m.0).map_or("views", |m| m.0)); refresh() }); v.on_sort_by(|k| { S.with_borrow_mut(|s| if k == s.sort { s.up = !s.up } else { s.up = k == "title"; s.sort = k.into() }); refresh() });
    let count = || store::peek(PATH).map_or(0, |d| d.a("daily").len());
    v.on_over(move |x| { let n = count(); let w = app().map_or(0., |a| a.global::<Channel>().get_chart_w()) as f64; let at = (x >= 0. && n > 0).then(|| (((x as f64 - L) / (w - L - R)) * (n - 1) as f64).round().clamp(0., (n - 1) as f64) as usize); if S.with_borrow_mut(|s| std::mem::replace(&mut s.at, at) != at) { redraw() } });
    v.on_step(move |d| { let n = count(); if n > 0 { S.with_borrow_mut(|s| s.at = Some(s.at.map_or(n - 1, |i| (i as i32 + d).clamp(0, n as i32 - 1) as usize))); redraw() } });
}
