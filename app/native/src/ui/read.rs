//! The script, full screen: big words he can read from where he records, the line he's on lit up and always at the same height.
// Only the lines around that one exist. Everything hangs from it, so it stays put when the words get bigger and wrap anew.
use super::*;
use slint::{Timer, TimerMode};
use std::time::{Duration, Instant};

const SIZE: (f32, f32) = (0.5, 20.);   // 1 is 40 px
const TALL: f32 = 1.12 * 1.171875;     // a line's height, of the words' size
const ABOVE: usize = 20; const BELOW: usize = 40;
#[derive(Default, PartialEq)] enum Move { #[default] Still, To(f32), Roll(f32) }   // Roll: this much is left to scroll
#[derive(Default)] struct State { id: String, text: String, lines: Vec<Line>, at: usize, shift: f32, go: Move, beat: Option<Timer>, last: Option<Instant>, turn: u64 }
thread_local! { static S: RefCell<State> = RefCell::default(); }

// ── From the outline to lines ──────────────────────────────────────────────
/// A paragraph in sentences, one thing to say at a time. Very short ones stay with the next.
fn sentences(p: &str) -> Vec<String> {
    let c: Vec<char> = p.chars().collect(); let mut out = vec![]; let mut s = String::new();
    for (i, x) in c.iter().enumerate() {
        s.push(*x); let shut = |x: &char| matches!(x, '"' | '”' | '’' | '\'' | ')'); let ends = matches!(x, '.' | '!' | '?' | '…') || (shut(x) && i > 0 && matches!(c[i - 1], '.' | '!' | '?' | '…'));
        let new = c.get(i + 1) == Some(&' ') && c.get(i + 2).is_some_and(|n| n.is_uppercase() || n.is_ascii_digit() || matches!(n, '"' | '“' | '‘' | '(')); let short = s.trim().rsplit(' ').next().is_some_and(|w| matches!(w, "Dr." | "Mr." | "Mrs." | "Ms." | "vs." | "No." | "St."));
        if ends && new && !short && s.trim().chars().count() >= 24 { out.push(s.trim().to_string()); s.clear() }
    }
    if !s.trim().is_empty() { out.push(s.trim().into()) } out
}
/// The words without the marks around them: **bold**, _slanted_, `code` and [a link](address).
pub(super) fn plain(t: &str) -> String {
    let link = regex_lite::Regex::new(r"!?\[([^\]]*)\]\([^)]*\)").unwrap(); let slant = regex_lite::Regex::new(r"(^|[\s(\x22“])[*_]([^*_\s](?:[^*_]*[^*_\s])?)[*_]($|[\s).,!?:;\x22”])").unwrap(); let t = link.replace_all(t, "$1").replace("**", "").replace("__", "").replace('`', "");
    slant.replace_all(&t, "$1$2$3").trim().into()
}
/// kind: 0 words, 1 a heading, 2 a point of the numbered list, 3 the like and subscribe marker
fn lines(text: &str) -> Vec<Line> {
    let mut out: Vec<Line> = vec![]; let number = regex_lite::Regex::new(r"^(\d{1,3})[.)]\s+(.*)$").unwrap(); let marker = regex_lite::Regex::new(r"^\[[A-Z][A-Z /&,'-]+\]$").unwrap(); let mut open = false; // a paragraph goes on
    let mut add = |kind: i32, lead: &str, deep: i32, t: &str, near: bool| for (i, s) in if kind == 1 || kind == 3 { vec![t.to_string()] } else { sentences(t) }.into_iter().enumerate() { out.push(Line { kind, lead: if i == 0 { lead.into() } else { "".into() }, space: !lead.is_empty(), deep, near: near || i > 0, text: s.into() }) };
    let mut para = String::new(); let mut deep_before = 0;
    let all: Vec<&str> = text.lines().chain([""]).collect();
    for l in all {
        let t = l.trim(); let wide = l.chars().take_while(|c| c.is_whitespace()).map(|c| if c == '\t' { 4 } else { 1 }).sum::<usize>(); let bullet = ["- ", "* ", "+ ", "• "].iter().find_map(|b| t.strip_prefix(b)); let rule = t.len() > 2 && t.chars().all(|c| matches!(c, '-' | '*' | '_'));
        let own = t.is_empty() || rule || t.starts_with('#') || bullet.is_some() || number.is_match(t) || marker.is_match(t);
        if own && open { add(0, "", deep_before, &plain(&para), false); para.clear(); open = false }
        if t.is_empty() || rule || matches!(t, "-" | "*" | "+") { continue }
        let deep = (wide / 2).min(6) as i32;
        if t.starts_with('#') { let h = plain(t.trim_start_matches('#')); if !h.is_empty() { add(1, "", 0, &h, false) } }
        else if marker.is_match(t) { add(3, "", 0, t.trim_matches(['[', ']']), false) }
        else if let Some(b) = bullet { let b = b.trim_start_matches("[ ] ").trim_start_matches("[x] "); add(0, "•", (deep + 1) / 2, &plain(b), deep > 0) }
        else if let Some(m) = number.captures(t) { add(2, &m[1], deep / 2, &plain(&m[2]), false) }
        else { if open { para.push(' ') } para += t; deep_before = if deep > 0 { (deep + 1) / 2 } else { 0 }; open = true }
    }
    out
}

// ── Showing it ─────────────────────────────────────────────────────────────
fn on(a: &App) -> bool { a.global::<Shell>().get_over() == "script" }
/// This line and the one above it: enough to know how far apart they are.
fn pair(a: &App, at: usize) { let r = a.global::<Read>(); S.with_borrow(|s| { r.set_now(s.lines.get(at).cloned().unwrap_or_default()); r.set_has_last(at > 0); r.set_last(if at > 0 { s.lines[at - 1].clone() } else { Line::default() }) }) }
fn show(a: &App) {
    let r = a.global::<Read>(); let at = S.with_borrow(|s| s.at); pair(a, at);
    S.with_borrow(|s| {
        r.set_before(rows("read/before", s.lines[at.saturating_sub(ABOVE + 1).min(at)..at.saturating_sub(1)].to_vec())); r.set_after(rows("read/after", s.lines[(at + 1).min(s.lines.len())..(at + 1 + BELOW).min(s.lines.len())].to_vec()));
        let words = |l: &[Line]| l.iter().filter(|l| matches!(l.kind, 0 | 2)).map(|l| l.text.split_whitespace().count()).sum::<usize>(); let (all, left) = (words(&s.lines), words(&s.lines[at.min(s.lines.len())..]));
        r.set_done(if at + 1 >= s.lines.len() { 1. } else { 1. - left as f32 / all.max(1) as f32 }); r.set_part(s.lines[..(at + 1).min(s.lines.len())].iter().rev().find(|l| l.kind == 1).map_or("".into(), |l| l.text.clone()));
        r.set_left(match (left as f32 / 150.).ceil() as usize { 0 => "Done".into(), n => format!("about {} left", format::plural(n, "minute")).into() }); r.set_none(s.lines.is_empty())
    });
    r.set_shift(S.with_borrow(|s| s.shift))
}
/// From the line above to this one, with both set by `pair`.
fn apart(a: &App) -> f32 { a.get_read_last_high() - a.get_read_last_gap() + a.get_read_now_gap() }
fn first() -> usize { S.with_borrow(|s| s.lines.iter().position(|l| l.kind != 1).unwrap_or(0)) }
fn end() -> usize { S.with_borrow(|s| s.lines.len().saturating_sub(1)) }

/// The words follow a finger or the wheel, and whatever comes to his height is the line he's on.
pub fn scroll(by: f32) {
    let Some(a) = app() else { return }; let (mut at, mut shift) = S.with_borrow_mut(|s| { if matches!(s.go, Move::To(_)) { s.go = Move::Still } (s.at, s.shift + by) }); let was = at; let end = end(); pair(&a, at);
    while shift > 0. { if at == 0 { shift = 0.; break } let d = apart(&a); at -= 1; pair(&a, at); shift -= d }
    while at < end { pair(&a, at + 1); let d = apart(&a); if shift + d > 0. { pair(&a, at); break } at += 1; shift += d }
    if at == end { shift = shift.max((a.get_read_room() * 0.4 - a.get_read_now_high() + a.get_read_now_gap()).min(0.)) }
    S.with_borrow_mut(|s| { s.at = at; s.shift = shift }); if at != was { show(&a) } else { a.global::<Read>().set_shift(shift) }
}
/// Glide to that line.
fn go(to: usize) {
    let Some(a) = app() else { return }; let to = to.clamp(first(), end().max(first())); let (at, mut shift) = S.with_borrow(|s| (s.at, s.shift));
    if to > at { for i in at + 1..=to { pair(&a, i); shift += apart(&a) } } else { for i in (to + 1..=at).rev() { pair(&a, i); shift -= apart(&a) } }
    S.with_borrow_mut(|s| { s.at = to; s.shift = shift; s.go = Move::To(0.) }); show(&a); beat()
}
/// The next thing to say, or the one before. One that's longer than the screen is read a part at a time.
fn step(by: i32) {
    let Some(a) = app() else { return }; let (at, shift, to) = S.with_borrow(|s| (s.at, s.shift, if let Move::To(t) = s.go { t } else { s.shift })); let head = |i: usize| S.with_borrow(|s| s.lines.get(i).is_some_and(|l| l.kind == 1));
    if by > 0 {
        let over = a.get_read_line() + to - a.get_read_now_gap() + a.get_read_now_high() - a.get_read_tall() * 0.96; if over > 4. { let line = 40. * a.global::<Read>().get_size() * TALL; let more = (over / line).ceil().min((a.get_read_room() * 0.8 / line).floor().max(1.)) * line; S.with_borrow_mut(|s| s.go = Move::To(to - more)); return beat() }
        let mut n = at + 1; while n < end() && head(n) { n += 1 } if n <= end() { go(n) }
    } else if to < -4. && shift < -4. { S.with_borrow_mut(|s| s.go = Move::To(0.)); beat() } else { let mut n = at.saturating_sub(1); while n > first() && head(n) { n -= 1 } go(n) }
}
/// The wheel, or a finger that let go while moving.
pub fn roll(by: f32) { S.with_borrow_mut(|s| s.go = Move::Roll(by + if let Move::Roll(r) = s.go { r } else { 0. })); beat() }
fn beat() {
    S.with_borrow_mut(|s| { s.last = Some(Instant::now()); s.beat.get_or_insert_default().start(TimerMode::Repeated, Duration::from_millis(14), || {
        let (by, over) = S.with_borrow_mut(|s| {
            let dt = s.last.replace(Instant::now()).map_or(0.014, |t| t.elapsed().as_secs_f32().min(0.05)); let k = 1. - (-dt * 9.).exp();
            match s.go { Move::Still => (None, true), Move::To(t) => { let d = t - s.shift; s.shift = if d.abs() < 0.6 { t } else { s.shift + d * k }; (None, d.abs() < 0.6) } Move::Roll(r) => { let d = if r.abs() < 1. { r } else { r * k }; s.go = Move::Roll(r - d); (Some(d), r.abs() < 1.) } }
        });
        if over { S.with_borrow_mut(|s| { s.go = Move::Still; if let Some(b) = &s.beat { b.stop() } }) }
        match by { Some(d) => scroll(d), None => if let Some(a) = app() { a.global::<Read>().set_shift(S.with_borrow(|s| s.shift)) } }
    }) })
}

// ── How big ────────────────────────────────────────────────────────────────
pub fn bigger(by: f32) { if let Some(a) = app() { sized(&a, a.global::<Read>().get_size() * by) } }
/// 1 bigger, -1 smaller, 0 back to 100%.
pub fn size(by: i32) { if by == 0 { if let Some(a) = app() { sized(&a, 1.) } } else { bigger(1.15f32.powi(by)) } stir() }
fn sized(a: &App, to: f32) {
    let r = a.global::<Read>(); let was = a.get_read_now_high() - a.get_read_now_gap(); r.set_size(to.clamp(SIZE.0, SIZE.1)); let k = (a.get_read_now_high() - a.get_read_now_gap()) / was.max(1.);
    S.with_borrow_mut(|s| { s.shift *= k; if let Move::To(t) = &mut s.go { *t *= k } }); r.set_shift(S.with_borrow(|s| s.shift)); keep()
}
fn keep() { let turn = next_id(); S.with_borrow_mut(|s| s.turn = turn); later(600, move || if S.with_borrow(|s| s.turn == turn) && let Some(a) = app() { let r = a.global::<Read>(); set_setting("read_size", &format!("{:.3}", r.get_size())); set_setting("read_focus", if r.get_focus() { "on" } else { "off" }) }) }

// ── Opening and closing ────────────────────────────────────────────────────
thread_local! { static STIRRED: Cell<u64> = const { Cell::new(0) }; }
/// The buttons show while something moves, then leave the words alone.
pub fn stir() { let Some(a) = app() else { return }; let t = next_id(); STIRRED.set(t); a.global::<Read>().set_bare(false); later(3000, move || if STIRRED.get() == t && let Some(a) = app() && on(&a) { a.global::<Read>().set_bare(true); a.global::<Do>().set_tip_on(false) }) }
/// Read this video's outline.
pub fn open(id: &str) { if let Some(a) = app() { show_text(&a, id, a.global::<Video>().get_outline().into()) } }
/// Read a Markdown file from anywhere on the computer, for the videos that never become a project here.
pub fn choose() {
    if CHOSE.replace(Some(Instant::now())).is_some_and(|t| t.elapsed() < Duration::from_secs(2)) { return } let folder = settings("read_folder");
    aside(move || { let Some(file) = super::portal::script(&folder) else { return Err("The file chooser didn't open".to_string()) }; if file.as_os_str().is_empty() { return Ok(None) } outside(&file).map(|t| Some((file, t))) }, |r| {
        let Some(a) = app() else { return };
        match r { Ok(None) => {} Err(e) => shell::bad(&e), Ok(Some((file, text))) => { if let Some(f) = file.parent() { set_setting("read_folder", &f.to_string_lossy()) } show_text(&a, &file.to_string_lossy(), text) } }
    })
}
thread_local! { static CHOSE: Cell<Option<Instant>> = const { Cell::new(None) }; }   // a double click opens one chooser, and one that never answers doesn't stop the next
/// The words of such a file, without what other programs keep in it: properties at the top, comments, marks around quotes and code.
fn outside(file: &std::path::Path) -> Result<String, String> {
    let name = file.file_name().unwrap_or_default().to_string_lossy(); let no = |why: &str| format!("Can't read {name}: {why}");
    let size = std::fs::metadata(file).map_err(|e| no(&e.to_string()))?.len(); if size > 1 << 20 { return Err(no("it's too big for a script")) }
    let bytes = std::fs::read(file).map_err(|e| no(&e.to_string()))?; if bytes.contains(&0) { return Err(no("it isn't text")) } Ok(bare(&String::from_utf8_lossy(&bytes)))
}
fn bare(text: &str) -> String {
    let text = text.trim_start_matches('\u{feff}').replace("\r\n", "\n"); let top = regex_lite::Regex::new(r"^---[ \t]*\n(?:[^\n]*\n)*?(?:---|\.\.\.)[ \t]*(?:\n|$)").unwrap(); let comment = regex_lite::Regex::new(r"(?s)<!--.*?-->").unwrap(); let quote = regex_lite::Regex::new(r"(?m)^[ \t]*(?:>[ \t]?)+").unwrap(); let fence = regex_lite::Regex::new(r"(?m)^[ \t]*(?:```|~~~).*$").unwrap();
    let text = if text.lines().nth(1).is_some_and(|l| l.split_once(':').is_some_and(|(k, _)| !k.is_empty() && !k.contains(' '))) { top.replace(&text, "") } else { text.as_str().into() };
    fence.replace_all(&quote.replace_all(&comment.replace_all(&text, ""), ""), "").into()
}
/// It opens where he left it as long as the window was open. `id` is a video's, or the path of a file from outside.
fn show_text(a: &App, id: &str, text: String) {
    if on(a) { return } let r = a.global::<Read>();
    r.set_size(settings("read_size").parse::<f32>().unwrap_or(1.5).clamp(SIZE.0, SIZE.1)); r.set_focus(settings("read_focus") != "off");
    let new = S.with_borrow_mut(|s| { let new = s.id != id; s.id = id.into(); s.lines = lines(&text); s.text = text; s.shift = 0.; s.go = Move::Still; new }); let (f, e) = (first(), end()); S.with_borrow_mut(|s| s.at = if new { f } else { s.at.clamp(f, e.max(f)) });
    shell::fill_screen(a, true); shell::over("script"); show(a); a.invoke_read_keys(); stir()
}
/// Called by shell::over, whatever closes it.
pub fn closed_now(a: &App) { shell::fill_screen(a, false); S.with_borrow_mut(|s| { s.lines.clear(); s.text.clear(); s.go = Move::Still; s.beat = None }); let r = a.global::<Read>(); r.set_now(Line::default()); r.set_last(Line::default()); r.set_before(Default::default()); r.set_after(Default::default()); drop_rows("read/"); later(900, shell::give_back) }
/// The outline changed on the other computer while he reads: the words change, his place stays.
pub fn changed(a: &App, text: &str) { if !on(a) || S.with_borrow(|s| s.id.starts_with('/') || s.text == text) { return } S.with_borrow_mut(|s| { s.lines = lines(text); s.text = text.into(); s.at = s.at.min(s.lines.len().saturating_sub(1)) }); show(a) }
pub fn hook(a: &App) {
    let r = a.global::<Read>(); r.on_open(|| open(&shell::part(1))); r.on_choose(choose); r.on_step(|d| { if d.abs() > 1 { go(if d > 0 { end() } else { 0 }) } else { step(d) } }); r.on_pick(|d| { let at = S.with_borrow(|s| s.at as i64); go((at + d as i64).max(0) as usize) }); r.on_bigger(size);
    r.on_flip(|| if let Some(a) = app() { let r = a.global::<Read>(); r.set_focus(!r.get_focus()); keep(); stir() }); r.on_stir(stir);
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn reads_an_outline() {
        let l = lines("Notes:\nask Umair\n\n# Hook\n\nMost agents are idle. Here is how I keep mine busy, all day long.\nIt works.\n\n---\n\n# Outline\n\n1. **Start with one job**\n   - Use `cron`, e.g. every hour. Then [read this](https://x.y) twice.\n   - *Slow* is fine\n\n[LIKE / SUBSCRIBE]\n_If this saved you time, hit like._\n\n2) Next\n-\n");
        let t: Vec<(i32, &str, i32, bool, &str)> = l.iter().map(|l| (l.kind, l.lead.as_str(), l.deep, l.near, l.text.as_str())).collect();
        assert_eq!(t, [(0, "", 0, false, "Notes: ask Umair"), (1, "", 0, false, "Hook"), (0, "", 0, false, "Most agents are idle. Here is how I keep mine busy, all day long."), (0, "", 0, true, "It works."), (1, "", 0, false, "Outline"), (2, "1", 0, false, "Start with one job"),
            (0, "•", 1, true, "Use cron, e.g. every hour."), (0, "", 1, true, "Then read this twice."), (0, "•", 1, true, "Slow is fine"), (3, "", 0, false, "LIKE / SUBSCRIBE"), (0, "", 0, false, "If this saved you time, hit like."), (2, "2", 0, false, "Next")]);
    }
    #[test] fn reads_a_file_from_outside() {
        assert_eq!(bare("\u{feff}---\r\ntitle: Loom for Acme\r\ntags: [a]\r\n---\r\n# Hook\r\n<!-- smile\nmore -->\n> Quoted\n> > twice\n```bash\nls\n```\n"), "# Hook\n\nQuoted\ntwice\n\nls\n\n");
        for same in ["---\n\nHi there.\n\n---\n\nBye.\n", "# One\n\nWords: more\n", "5 > 3 is true", ""] { assert_eq!(bare(same), same) }
    }
    #[test] fn sentences_end_where_they_end() { assert_eq!(sentences("I asked Dr. Khan about version 2.0 of it. \"Really?\" was all I got. No."), ["I asked Dr. Khan about version 2.0 of it.", "\"Really?\" was all I got.", "No."]); assert_eq!(plain("snake_case_name and 2 * 3 * 4"), "snake_case_name and 2 * 3 * 4") }
}
