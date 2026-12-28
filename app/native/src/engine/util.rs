//! Small helpers of the engine. Files keep the exact form the Python commands read and write.
use chrono::{DateTime, Local, TimeZone};
use serde::Serialize;
use serde_json::{Value, ser::{Formatter, PrettyFormatter}};
use std::{fs, io::{self, Write}, os::unix::fs::{MetadataExt, PermissionsExt}, path::{Path, PathBuf}, sync::{Mutex, MutexGuard, OnceLock}, time::{SystemTime, UNIX_EPOCH}};


/// Why something can't be done: in words for him, or because it isn't there, or because something broke.
#[derive(Debug, Clone)]
pub enum Fail { Say(u16, String), Gone, Broke(String) }
pub type Res<T> = Result<T, Fail>;
impl From<io::Error> for Fail { fn from(e: io::Error) -> Self { Fail::Broke(e.to_string()) } }
impl std::fmt::Display for Fail { fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result { f.write_str(match self { Fail::Say(_, t) | Fail::Broke(t) => t, Fail::Gone => "It isn't there any more." }) } }
pub fn no<T>(text: impl Into<String>) -> Res<T> { Err(Fail::Say(400, text.into())) }
pub fn clash<T>(text: impl Into<String>) -> Res<T> { Err(Fail::Say(409, text.into())) }

/// A lock that outlives a thread that broke while holding it.
pub fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> { m.lock().unwrap_or_else(|p| p.into_inner()) }
pub fn go(name: &str, f: impl FnOnce() + Send + 'static) { let _ = std::thread::Builder::new().name(name.into()).stack_size(512 << 10).spawn(f); }
#[macro_export] macro_rules! re { ($t:expr) => {{ static R: std::sync::OnceLock<regex_lite::Regex> = std::sync::OnceLock::new(); R.get_or_init(|| regex_lite::Regex::new($t).unwrap()) }} }

// ── Time ──────────────────────────────────────────────────────────────────
pub fn unix() -> f64 { SystemTime::now().duration_since(UNIX_EPOCH).map_or(0., |d| d.as_secs_f64()) }
pub fn now() -> String { Local::now().format("%Y-%m-%dT%H:%M:%S%:z").to_string() }
pub fn mtime(m: &fs::Metadata) -> f64 { m.mtime() as f64 + 1e-9 * m.mtime_nsec() as f64 }
pub fn stamp(m: &fs::Metadata) -> i64 { m.mtime() * 1_000_000_000 + m.mtime_nsec() }
pub fn iso(seconds: f64) -> String { let us = (seconds.fract() * 1e6).round_ties_even() as i64 + seconds.trunc() as i64 * 1_000_000; Local.timestamp_micros(us).single().map_or(String::new(), |t| t.format("%Y-%m-%dT%H:%M:%S%.6f%:z").to_string()) }
pub fn when(text: &str) -> Option<DateTime<chrono::FixedOffset>> { DateTime::parse_from_rfc3339(text).ok().or_else(|| super::project::moment(text)) }
pub fn minutes_since(text: Option<&str>) -> f64 { text.and_then(when).map_or(f64::INFINITY, |t| (unix() - t.timestamp_micros() as f64 / 1e6) / 60.) }

// ── Files ─────────────────────────────────────────────────────────────────
pub fn read_text(p: &Path) -> String { fs::read(p).map_or(String::new(), |b| { let s = String::from_utf8_lossy(&b); if s.contains('\r') { s.replace("\r\n", "\n").replace('\r', "\n") } else { s.into_owned() } }) }
pub fn random(n: usize) -> String { let mut b = vec![0u8; n]; let _ = fs::File::open("/dev/urandom").and_then(|mut f| io::Read::read_exact(&mut f, &mut b)); hex(&b) }
pub fn hex(b: &[u8]) -> String { b.iter().map(|x| format!("{x:02x}")).collect() }
/// Into a new file next to it, then over the old one: a crash leaves the old file whole.
pub fn write_atomic(path: &Path, data: &[u8], mode: Option<u32>) -> io::Result<()> {
    let dir = path.parent().unwrap_or(Path::new(".")); fs::create_dir_all(dir)?;
    let part = dir.join(format!(".{}.{}.tmp", path.file_name().unwrap_or_default().to_string_lossy(), random(4)));
    let done = (|| { let mut f = { use std::os::unix::fs::OpenOptionsExt; fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&part)? }; f.write_all(data)?; f.sync_all()?; if let Some(m) = mode { f.set_permissions(fs::Permissions::from_mode(m))? } fs::rename(&part, path) })();
    if done.is_err() { let _ = fs::remove_file(&part); } done
}
pub fn dump(v: &Value, indent: usize) -> Vec<u8> {
    let mut out = vec![]; let pad = vec![b' '; indent];
    if indent == 0 { let _ = v.serialize(&mut serde_json::Serializer::with_formatter(&mut out, Spaced)); } else { let _ = v.serialize(&mut serde_json::Serializer::with_formatter(&mut out, PrettyFormatter::with_indent(&pad))); }
    out
}
/// One line with a space after each comma and colon, as Python writes it.
struct Spaced;
impl Formatter for Spaced {
    fn begin_array_value<W: ?Sized + Write>(&mut self, w: &mut W, first: bool) -> io::Result<()> { if first { Ok(()) } else { w.write_all(b", ") } }
    fn begin_object_key<W: ?Sized + Write>(&mut self, w: &mut W, first: bool) -> io::Result<()> { if first { Ok(()) } else { w.write_all(b", ") } }
    fn begin_object_value<W: ?Sized + Write>(&mut self, w: &mut W) -> io::Result<()> { w.write_all(b": ") }
}
pub fn write_json(path: &Path, v: &Value, indent: usize) -> io::Result<()> { let mut b = dump(v, indent); b.push(b'\n'); write_atomic(path, &b, None) }
/// The object in a file that can be made again, or an empty one.
pub fn read_cache(path: &Path) -> Value { fs::read(path).ok().and_then(|b| serde_json::from_slice(&b).ok()).filter(Value::is_object).unwrap_or_else(|| Value::Object(Default::default())) }
/// None if there is no such file. One that's damaged is never taken for an empty one.
pub fn read_json(path: &Path) -> Res<Option<Value>> { match fs::read(path) { Ok(b) => serde_json::from_slice(&b).map(Some).map_err(|e| Fail::Broke(format!("{} is not valid JSON ({e}); fix or delete it", path.display()))), Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None), Err(e) => Err(e.into()) } }
/// metadata.json keeps its own rights.
pub fn write_metadata(path: &Path, v: &Value) -> io::Result<()> { let mode = fs::metadata(path).map_or(0o644, |m| m.permissions().mode() & 0o777); let mut b = dump(v, 4); b.push(b'\n'); write_atomic(path, &b, Some(mode)) }
/// (name without its ending, ending with the dot), both as they are.
pub fn split(name: &str) -> (&str, &str) { match name.rfind('.') { Some(i) if i > 0 && i + 1 < name.len() => name.split_at(i), _ => (name, "") } }
pub fn suffix(name: &str) -> String { split(name).1.to_lowercase() }
pub fn name(p: &Path) -> String { p.file_name().unwrap_or_default().to_string_lossy().into_owned() }
/// What's in a folder, without the hidden ones, in name order.
pub fn listed(dir: &Path) -> Vec<PathBuf> { let mut v: Vec<PathBuf> = fs::read_dir(dir).into_iter().flatten().flatten().map(|e| e.path()).filter(|p| !name(p).starts_with('.')).collect(); v.sort(); v }
pub const VIDEOS: [&str; 11] = [".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".flv", ".wmv", ".mpg", ".mpeg", ".3gp"];
pub const SOUNDS: [&str; 7] = [".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus"];

// ── Text ──────────────────────────────────────────────────────────────────
/// The lines of a text, ended by anything that ends a line.
pub fn lines(s: &str) -> Vec<&str> { let mut v: Vec<&str> = vec![]; let mut rest = s; while let Some(i) = rest.find(['\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\u{85}', '\u{2028}', '\u{2029}']) { v.push(&rest[..i]); let n = if rest[i..].starts_with("\r\n") { 2 } else { rest[i..].chars().next().map_or(1, char::len_utf8) }; rest = &rest[i + n..] } if !rest.is_empty() { v.push(rest) } v }
pub fn cut(s: &str, n: usize) -> String { s.chars().take(n).collect() }
/// Percent signs for everything but letters, digits, `_.-~` and what's in `safe`.
pub fn quote(s: &str, safe: &str) -> String { let mut o = String::with_capacity(s.len()); for b in s.bytes() { if b.is_ascii_alphanumeric() || b"_.-~".contains(&b) || safe.as_bytes().contains(&b) { o.push(b as char) } else { o += &format!("%{b:02X}") } } o }
pub fn unquote(s: &str) -> String { let b = s.as_bytes(); let (mut o, mut i) = (Vec::with_capacity(b.len()), 0); while i < b.len() { if b[i] == b'%' && let Some(v) = b.get(i + 1..i + 3).and_then(|h| std::str::from_utf8(h).ok()).and_then(|h| u8::from_str_radix(h, 16).ok()) { o.push(v); i += 3 } else { o.push(b[i]); i += 1 } } String::from_utf8_lossy(&o).into_owned() }
/// The part after the `?`, as a list. Empty values are left out.
pub fn query(q: &str) -> Vec<(String, String)> { q.split('&').filter_map(|p| p.split_once('=')).filter(|p| !p.1.is_empty()).map(|(k, v)| (unquote(&k.replace('+', " ")), unquote(&v.replace('+', " ")))).collect() }
pub fn get<'a>(q: &'a [(String, String)], k: &str) -> Option<&'a str> { q.iter().rev().find(|p| p.0 == k).map(|p| p.1.as_str()) }
pub fn count(n: usize, one: &str) -> String { format!("{n} {one}{}", if n == 1 { "" } else { "s" }) }
/// Seconds of `SS`, `MM:SS` or `HH:MM:SS`, with a fraction on the seconds only.
pub fn parse_time(text: &str) -> Option<f64> { let t = text.trim().replace(',', "."); if t.is_empty() { return Some(0.) } let p: Vec<&str> = t.split(':').collect(); if p.len() > 3 { return None } let mut total = 0.; for h in &p[..p.len() - 1] { total = total * 60. + h.trim().parse::<i64>().ok()? as f64 } Some(total * 60. + p[p.len() - 1].trim().parse::<f64>().ok()?) }
pub fn round(x: f64, n: usize) -> f64 { format!("{x:.n$}").parse().unwrap_or(x) }
pub fn time_text(seconds: f64, decimals: usize) -> String {
    let s = seconds.max(0.); let whole = if decimals > 0 { round(s, decimals) } else { s.round_ties_even() }; let (minutes, secs) = ((whole / 60.).floor(), whole.rem_euclid(60.)); let (h, m) = (minutes as i64 / 60, minutes as i64 % 60);
    let secs = if decimals > 0 { format!("{secs:0w$.decimals$}", w = decimals + 3) } else { format!("{:02}", secs as i64) }; if h > 0 { format!("{h:02}:{m:02}:{secs}") } else { format!("{m:02}:{secs}") }
}
/// Whether Python would call it true: an empty list or object is not.
pub fn full(v: &Value) -> bool { match v { Value::Array(a) => !a.is_empty(), Value::Object(o) => !o.is_empty(), v => crate::json::J::truthy(v) } }
/// A value as text, "" for null.
pub fn text(v: &Value) -> String { match v { Value::Null => String::new(), Value::String(s) => s.clone(), Value::Bool(b) => if *b { "True" } else { "False" }.into(), v => v.to_string() } }
/// The first of these that holds something, as text.
pub fn first(v: &Value, keys: &[&str]) -> String { keys.iter().map(|k| &v[*k]).find(|x| full(x)).map_or(String::new(), |x| text(x).trim().to_string()) }
pub fn host() -> &'static str { static H: OnceLock<String> = OnceLock::new(); H.get_or_init(|| std::env::var("PHANTOM_APP_NAME").ok().unwrap_or_else(|| fs::read_to_string("/proc/sys/kernel/hostname").unwrap_or_default().trim().split('.').next().unwrap_or("").into())) }
