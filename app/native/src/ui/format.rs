//! Numbers, times and dates as he reads them.
use chrono::{DateTime, Datelike, Days, Local, NaiveDate, NaiveDateTime, NaiveTime, TimeZone, Timelike};

pub type At = DateTime<Local>;
pub fn whole(n: f64) -> String {
    let n = n.round() as i64; let s = n.unsigned_abs().to_string(); let mut o = String::new();
    for (i, c) in s.chars().enumerate() { if i > 0 && (s.len() - i) % 3 == 0 { o.push(',') } o.push(c) }
    if n < 0 { format!("-{o}") } else { o }
}
pub fn num(n: Option<f64>) -> String { n.map_or("–".into(), whole) }
pub fn short(n: Option<f64>) -> String { match n { None => "–".into(), Some(n) if n.abs() < 1e4 => whole(n), Some(n) if n.abs() < 1e6 => if n < 1e5 { format!("{:.1}K", n / 1e3) } else { format!("{:.0}K", n / 1e3) }, Some(n) => format!("{:.2}M", n / 1e6) } }
pub fn pct(n: Option<f64>) -> String { n.map_or("–".into(), |n| format!("{n:.1}%")) }
pub fn size(b: Option<f64>) -> String { match b { None => "–".into(), Some(b) if b >= 1e9 => format!("{:.1} GB", b / 1e9), Some(b) if b >= 1e7 => format!("{:.0} MB", b / 1e6), Some(b) if b >= 1e6 => format!("{:.1} MB", b / 1e6), Some(b) => format!("{} KB", (b / 1e3).round().max(1.)) } }
pub fn clock(s: Option<f64>, tenths: bool) -> String {
    let Some(s) = s.filter(|s| s.is_finite()) else { return "–".into() };
    let t = if tenths { (s * 10.).round() as i64 } else { s.floor() as i64 * 10 }.max(0); let (h, m, sec, dec) = (t / 36000, t / 600 % 60, t / 10 % 60, t % 10);
    let sec = if dec > 0 { format!("{sec:02}.{dec}") } else { format!("{sec:02}") };
    if h > 0 { format!("{h}:{m:02}:{sec}") } else { format!("{m}:{sec}") }
}
/// "2:05", "02:05.5", "1:02:05" or "125" as seconds; None when it isn't a time.
pub fn seconds(text: &str) -> Option<f64> {
    let t = text.trim(); let (whole, frac) = t.split_once('.').unwrap_or((t, "0"));
    let p: Vec<&str> = whole.split(':').collect(); let digits = |x: &str| !x.is_empty() && x.bytes().all(|b| b.is_ascii_digit());
    if p.len() > 3 || !p.iter().all(|x| digits(x)) || !digits(frac) || p[1..].iter().any(|x| x.len() > 2 || x.parse::<u32>().unwrap() >= 60) { return None }
    Some(p.iter().fold(0., |a, x| a * 60. + x.parse::<f64>().unwrap()) + format!("0.{frac}").parse::<f64>().unwrap())
}
pub fn date(v: &str) -> Option<At> {
    if v.is_empty() { return None }
    let local = |d: NaiveDateTime| Local.from_local_datetime(&d).earliest();
    if v.len() == 10 { return local(NaiveDate::parse_from_str(v, "%Y-%m-%d").ok()?.and_time(NaiveTime::MIN)) }
    let v = v.replacen(' ', "T", 1);
    if let Ok(d) = DateTime::parse_from_rfc3339(&v) { return Some(d.with_timezone(&Local)) }
    for f in ["%Y-%m-%dT%H:%M%:z", "%Y-%m-%dT%H:%M:%S%.f%z", "%Y-%m-%dT%H:%M%z"] { if let Ok(d) = DateTime::parse_from_str(&v.replace('Z', "+00:00"), f) { return Some(d.with_timezone(&Local)) } }
    for f in ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%dT%H:%M"] { if let Ok(d) = NaiveDateTime::parse_from_str(&v, f) { return local(d) } }
    None
}
fn short_date(d: At) -> String { d.format("%-d %b").to_string().replace("Sep", "Sept") } // as en-GB writes it
pub fn long_date() -> String { Local::now().format("%A %-d %B").to_string() }
pub fn day_name(d: At) -> String { format!("{} {}", d.format("%a"), short_date(d)) }
pub fn day(v: &str) -> String { date(v).map_or("–".into(), |d| if d.year() == Local::now().year() { short_date(d) } else { format!("{} {}", short_date(d), d.year()) }) }
/// "today 22:30", "Fri 22:30" within a week, else "Fri 9 Jan 22:30".
pub fn when(v: &str) -> String {
    let Some(d) = date(v) else { return "–".into() };
    let name = match (d.date_naive() - Local::now().date_naive()).num_days() { 0 => "today".into(), 1 => "tomorrow".into(), -1 => "yesterday".into(), 2..=6 => d.format("%a").to_string(), _ => format!("{} {}", d.format("%a"), day(v)) };
    format!("{name} {}", d.format("%H:%M"))
}
pub fn ago(v: &str) -> String {
    let Some(d) = date(v) else { return "–".into() };
    let m = ((Local::now() - d).num_milliseconds() as f64 / 6e4).round() as i64; let a = m.abs(); let r = |x: i64, y: i64| (x as f64 / y as f64).round() as i64;
    let t = if a < 1 { return "just now".into() } else if a < 60 { format!("{a} min") } else if a < 60 * 36 { format!("{} h", r(a, 60)) } else if a < 1440 * 45 { format!("{} days", r(a, 1440)) } else { return day(v) };
    if m > 0 { format!("{t} ago") } else { format!("in {t}") }
}
/// Minutes a render still needs, never more exact than it is.
pub fn left(minutes: Option<f64>) -> String { match minutes { None => String::new(), Some(m) if m < 1. => "less than a minute left".into(), Some(m) => { let m = m.round() as i64; if m < 60 { format!("about {m} min left") } else { format!("about {} h {} min left", m / 60, m % 60) } } } }
pub fn future(v: &str) -> bool { date(v).is_some_and(|d| d > Local::now()) }
pub fn plural(n: usize, one: &str) -> String { many(n, one, &format!("{one}s")) }
pub fn many(n: usize, one: &str, many: &str) -> String { format!("{} {}", whole(n as f64), if n == 1 { one } else { many }) }
/// A publish date without a time means 22:30, as in the upload command.
pub fn pub_date(v: &str) -> String { if v.len() == 10 { format!("{v}T22:30") } else { v.into() } }
/// "YYYY-MM-DDTHH:MM" on his clock, and back with the offset
pub fn to_input(v: &str) -> String { date(v).map_or(String::new(), |d| d.format("%Y-%m-%dT%H:%M").to_string()) }
pub fn from_input(v: &str) -> Option<String> { date(v).map(|d| d.format("%Y-%m-%dT%H:%M:%S%:z").to_string()) }
/// "9:30" or "21" as "09:30" / "21:00"; None when it isn't a time of day.
pub fn hhmm(t: &str) -> Option<String> {
    let t = t.trim(); let (h, m) = t.split_once([':', '.']).unwrap_or((t, "00"));
    if h.is_empty() || h.len() > 2 || m.len() != 2 || !h.bytes().chain(m.bytes()).all(|b| b.is_ascii_digit()) { return None }
    let (h, m): (u32, u32) = (h.parse().ok()?, m.parse().ok()?); (h < 24 && m < 60).then(|| format!("{h:02}:{m:02}"))
}
/// The next 60 days as (key, words), with `extra` in front when it's another day.
pub fn days(extra: &str) -> Vec<(String, String)> {
    let now = Local::now(); let mut all: Vec<_> = (0..60u64).filter_map(|i| { let d = now.with_hour(12)?.checked_add_days(Days::new(i))?; Some((d.format("%Y-%m-%d").to_string(), format!("{}{}", ["Today, ", "Tomorrow, "].get(i as usize).unwrap_or(&""), day_name(d)))) }).collect();
    if !extra.is_empty() && !all.iter().any(|x| x.0 == extra) && let Some(d) = date(extra) { all.insert(0, (extra.into(), day_name(d))) }
    all
}
#[cfg(test)] mod tests {
    use super::*;
    #[test] fn times() {
        assert_eq!(clock(Some(125.), false), "2:05"); assert_eq!(clock(Some(3725.44), true), "1:02:05.4"); assert_eq!(clock(None, false), "–");
        assert_eq!(seconds("2:05"), Some(125.)); assert_eq!(seconds("02:05.5"), Some(125.5)); assert_eq!(seconds("1:02:05"), Some(3725.)); assert_eq!(seconds("125"), Some(125.)); assert_eq!(seconds("2:75"), None); assert_eq!(seconds("x"), None); assert_eq!(seconds(""), None);
        assert_eq!(hhmm("9:30").as_deref(), Some("09:30")); assert_eq!(hhmm("21").as_deref(), Some("21:00")); assert_eq!(hhmm("25"), None); assert_eq!(hhmm("9:3"), None);
    }
    #[test] fn minutes() { assert_eq!(left(None), ""); assert_eq!(left(Some(0.4)), "less than a minute left"); assert_eq!(left(Some(12.4)), "about 12 min left"); assert_eq!(left(Some(65.)), "about 1 h 5 min left"); }
    #[test] fn numbers() { assert_eq!(whole(-1234567.), "-1,234,567"); assert_eq!(short(Some(12345.)), "12.3K"); assert_eq!(short(Some(2.5e6)), "2.50M"); assert_eq!(size(Some(5.2e6)), "5.2 MB"); assert_eq!(size(Some(300.)), "1 KB"); }
    #[test] fn dates() { assert!(date("2026-12-25T11:51+00:00").is_some()); assert!(date("2026-12-28T16:39:42.655215+00:00").is_some()); assert!(date("2026-12-28").is_some()); assert!(date("2026-12-28 19:00").is_some()); assert!(date("soon").is_none()); assert_eq!(to_input("2026-12-28"), "2026-12-28T00:00"); }
}
