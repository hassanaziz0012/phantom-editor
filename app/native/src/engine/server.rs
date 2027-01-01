//! The HTTP side. Listens on 127.0.0.1. Any web page can send requests to a local port, so it also refuses a Host that isn't
//! its own (DNS rebinding), a foreign Origin, and writes without the X-Phantom header (which other sites can't add without a
//! permission this server never gives). His phone comes in through a door of its own, with other rules: see phone.rs.
use super::{api, e, library, previews, util::*};
use serde_json::{Value, json};
use sha1::{Digest, Sha1};
use sha2::Sha256;
use std::{fs::{self, File}, io::{self, BufRead, BufReader, Read, Seek, SeekFrom, Write}, net::{TcpListener, TcpStream}, os::unix::fs::MetadataExt, path::{Path, PathBuf}, process::Command, sync::{Mutex, atomic::Ordering::Relaxed}, time::Duration};

const DRAIN: usize = 200 << 20; // a too big body is read (and dropped) up to this size, then the line is cut
// Project files are shown, never run: a stray .html or .svg must not act with the page's rights
const POLICY: &str = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox";

pub enum Body { Bytes(Vec<u8>), File(File, u64, u64), Stream(Box<dyn Read + Send>) }
pub struct Reply { pub status: u16, pub headers: Vec<(String, String)>, pub body: Body }
pub fn head(h: &[(String, String)], k: &str) -> Option<String> { h.iter().find(|x| x.0.eq_ignore_ascii_case(k)).map(|x| x.1.clone()) }
/// The request's body, as far as it goes.
pub struct Rest<'a> { from: &'a mut BufReader<TcpStream>, pub left: usize, signed: Option<String> } // signed: what its SHA-256 has to be
impl Read for Rest<'_> { fn read(&mut self, b: &mut [u8]) -> io::Result<usize> { let n = b.len().min(self.left); if n == 0 { return Ok(0) } let n = self.from.read(&mut b[..n])?; self.left -= n; Ok(n) } }
impl Rest<'_> { pub fn all(&mut self, limit: usize) -> Res<Vec<u8>> { if self.left > limit { if self.left <= DRAIN { let _ = io::copy(self, &mut io::sink()); } return Err(Fail::Say(413, "That is too big.".into())) } let want = self.left; let mut b = Vec::with_capacity(want); self.read_to_end(&mut b)?; if b.len() < want { return Err(io::Error::from(io::ErrorKind::ConnectionReset).into()) } if self.signed.as_ref().is_some_and(|s| *s != hex(&Sha256::digest(&b))) { return Err(Fail::Say(401, "That didn't arrive as it was sent.".into())) } Ok(b) } }

pub fn run(l: TcpListener) { for s in l.incoming().flatten() { go("web", move || { let _ = serve(s, false); }) } }
/// `phone`: it came through the phone's door.
pub fn serve(s: TcpStream, phone: bool) -> io::Result<()> {
    s.set_read_timeout(Some(Duration::from_secs(if phone { 60 } else { 120 })))?; s.set_write_timeout(Some(Duration::from_secs(120)))?; s.set_nodelay(true)?; let mut r = BufReader::with_capacity(16 << 10, s);
    loop {
        let mut line = String::new(); if r.by_ref().take(64 << 10).read_line(&mut line)? == 0 { return Ok(()) } if line.trim().is_empty() { continue } let w: Vec<String> = line.split_whitespace().map(Into::into).collect(); if w.len() != 3 || !w[2].starts_with("HTTP/1.") { return write!(r.get_mut(), "HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n") }
        let mut h: Vec<(String, String)> = vec![]; loop { line.clear(); if r.by_ref().take(64 << 10).read_line(&mut line)? == 0 || h.len() > 200 { return Ok(()) } let l = line.trim_end(); if l.is_empty() { break } if let Some((k, v)) = l.split_once(':') { h.push((k.trim().into(), v.trim().into())) } }
        let mut close = w[2] == "HTTP/1.0" || head(&h, "connection").is_some_and(|c| c.eq_ignore_ascii_case("close")); let size = head(&h, "content-length").map_or(Some(0), |v| if v.is_empty() { Some(0) } else { v.parse::<usize>().ok() });
        if head(&h, "expect").is_some_and(|x| x.eq_ignore_ascii_case("100-continue")) { r.get_mut().write_all(b"HTTP/1.1 100 Continue\r\n\r\n")? }
        let (method, path) = (w[0].as_str(), w[1].as_str());
        let admitted = if phone { e().phones.admit(method, path, &h) } else { Ok(None) };
        let reply = match (size, head(&h, "transfer-encoding")) { (Some(n), None) => if let Some(no) = if phone { None } else { refusal(method, &h) } { close = true; say(403, json!({"error": no})) } else if let Err(no) = admitted { close = true; no } else if method == "GET" && path.split('?').next() == Some("/api/events") { return events(r.get_mut()) } else { let mut rest = Rest { from: &mut r, left: n, signed: admitted.unwrap_or_default() }; let out = dispatch(method, path, &h, &mut rest); close |= rest.left > 0; out }, _ => { close = true; say(400, json!({"error": "The request has no length."})) } }; // an unread body would be taken for the next request
        let Reply { status, headers, body } = reply; close |= status >= 500; if matches!(body, Body::Stream(_)) && head(&headers, "content-length").is_none() { close = true }
        let mut o = format!("HTTP/1.1 {status} {}\r\nServer: Phantom\r\n", match status { 200 => "OK", 206 => "Partial Content", 304 => "Not Modified", 400 => "Bad Request", 401 => "Unauthorized", 403 => "Forbidden", 404 => "Not Found", 405 => "Method Not Allowed", 409 => "Conflict", 413 => "Payload Too Large", 416 => "Range Not Satisfiable", 500 => "Internal Server Error", 503 => "Service Unavailable", _ => "-" });
        for (k, v) in &headers { o += &format!("{k}: {}\r\n", v.replace(['\r', '\n'], " ")) } if close { o += "Connection: close\r\n" } o += "\r\n"; let s = r.get_mut();
        match body { Body::Bytes(b) => { let mut o = o.into_bytes(); if method != "HEAD" { o.extend(b) } s.write_all(&o)? } Body::File(mut f, start, n) => { s.write_all(o.as_bytes())?; if method != "HEAD" { f.seek(SeekFrom::Start(start))?; io::copy(&mut (&f).take(n), s)?; } } Body::Stream(mut b) => { s.write_all(o.as_bytes())?; if method != "HEAD" { let mut buf = vec![0u8; 64 << 10]; loop { let n = b.read(&mut buf)?; if n == 0 { break } s.write_all(&buf[..n])? } } } }
        if close { return Ok(()) }
    }
}
fn refusal(method: &str, h: &[(String, String)]) -> Option<&'static str> {
    let p = e().port.load(Relaxed); let own = [format!("127.0.0.1:{p}"), format!("localhost:{p}")]; if !head(h, "host").is_some_and(|x| own.contains(&x)) { return Some("This address isn't allowed.") }
    if !matches!(method, "GET" | "HEAD") { if head(h, "origin").is_some_and(|o| !own.iter().any(|x| o == format!("http://{x}"))) { return Some("Requests from other sites aren't allowed.") } if head(h, "x-phantom").as_deref() != Some("1") { return Some("This request didn't come from the app.") } } None
}
pub fn say(status: u16, v: Value) -> Reply { let b = dump(&v, 0); Reply { status, headers: [("Content-Type", "application/json; charset=utf-8".to_string()), ("Content-Length", b.len().to_string()), ("Cache-Control", "no-store".into()), ("X-Content-Type-Options", "nosniff".into())].into_iter().map(|(k, v)| (k.into(), v)).collect(), body: Body::Bytes(b) } }
fn dispatch(method: &str, full: &str, h: &[(String, String)], body: &mut Rest) -> Reply {
    let (path, q) = full.split_once('?').unwrap_or((full, "")); let path = path.split('#').next().unwrap_or(""); let q = query(q);
    if let Some(p) = e().peer.get() && ["/api/", "/media/", "/thumb/", "/light/", "/pick/"].iter().any(|x| path.starts_with(x)) { if path.starts_with("/api/peer/") { return p.api(method, full, h, body) } if let Some(r) = p.gateway(method, full, h, body) { return r } }
    if path.starts_with("/api/") { let (s, v) = api::handle(if method == "HEAD" { "GET" } else { method }, path, api::Ask { query: &q, read: &mut |n| body.all(n) }); return say(s, v) } if !matches!(method, "GET" | "HEAD") { return say(405, json!({"error": "That isn't possible here."})) }
    let mut p = path[1..].splitn(3, '/'); let (kind, id, rel) = (p.next().unwrap_or(""), unquote(p.next().unwrap_or("")), unquote(p.next().unwrap_or("")));
    let found = match kind { "media" => project_file(&id, &rel), "thumb" => project_file(&id, &rel).and_then(|f| thumbnail(&e().config.cache.join("thumbs"), &f, get(&q, "w").unwrap_or("480"))), "light" => previews::light(&id, &rel), "small" => previews::small(&id, &rel), "pick" => previews::pick_file(&id, &rel), "" => { let t = "Phantom's engine is running. Open the app with: phantom app\n"; return Reply { status: 200, headers: vec![("Content-Type".into(), "text/plain; charset=utf-8".into()), ("Content-Length".into(), t.len().to_string())], body: Body::Bytes(t.into()) } } _ => return say(404, json!({"error": "There is nothing at this address."})) };
    match found.and_then(|f| Ok(file(&f, h, if get(&q, "v").is_some() { "private, max-age=31536000, immutable" } else { "no-cache" })?)) { Ok(r) => r, Err(Fail::Broke(x)) => { println!("{method} {path}: {x}"); say(500, json!({"error": "Something went wrong in the app. The details are in its log."})) } Err(_) => say(404, json!({"error": "That file isn't there."})) }
}
fn project_file(id: &str, rel: &str) -> Res<PathBuf> { if id != "_channel" { return library::file(id, rel) } let f = e().channel.thumbs.join(rel); if rel.contains(['/', '\0']) || !rel.ends_with(".jpg") || !f.is_file() { Err(Fail::Gone) } else { Ok(f) } } // _channel: thumbnails of videos on YouTube, kept by the channel worker
fn events(s: &mut TcpStream) -> io::Result<()> {
    let (id, r) = e().hub.open(); let out = (|| { s.write_all(b"HTTP/1.1 200 OK\r\nServer: Phantom\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n: hello\n\n")?; loop { match r.recv_timeout(Duration::from_secs(25)) { Ok(m) if e().phones.stays() => s.write_all(m.as_bytes())?, Ok(_) => return Ok(()), Err(std::sync::mpsc::RecvTimeoutError::Timeout) if !e().phones.stays() => return Ok(()), Err(std::sync::mpsc::RecvTimeoutError::Timeout) => s.write_all(b": still here\n\n")?, Err(_) => return Ok(()) } } })(); // it fell behind: it reconnects
    e().hub.close(id); out
}

// ── Files ─────────────────────────────────────────────────────────────────
fn mime(n: &str) -> &'static str { match suffix(n).as_str() { ".mp4" | ".m4v" => "video/mp4", ".webm" => "video/webm", ".mov" => "video/quicktime", ".mkv" => "video/x-matroska", ".avi" => "video/x-msvideo", ".jpg" | ".jpeg" => "image/jpeg", ".png" => "image/png", ".webp" => "image/webp", ".gif" => "image/gif", ".svg" => "image/svg+xml", ".bmp" => "image/bmp", ".avif" => "image/avif", ".mp3" => "audio/mpeg", ".wav" => "audio/x-wav", ".m4a" => "audio/mp4", ".aac" => "audio/aac", ".flac" => "audio/flac", ".json" => "application/json", ".txt" | ".srt" => "text/plain; charset=utf-8", ".md" => "text/markdown; charset=utf-8", ".html" => "text/html; charset=utf-8", _ => "application/octet-stream" } }
pub fn file(p: &Path, h: &[(String, String)], cache: &str) -> io::Result<Reply> {
    let f = File::open(p)?; let m = f.metadata()?; let size = m.len(); let tag = format!("\"{:x}-{size:x}\"", stamp(&m));
    let mut o: Vec<(String, String)> = [("ETag", tag.as_str()), ("Cache-Control", cache), ("Accept-Ranges", "bytes"), ("Content-Security-Policy", POLICY), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer")].into_iter().map(|(k, v)| (k.into(), v.into())).collect();
    if head(h, "if-none-match").as_ref() == Some(&tag) { return Ok(Reply { status: 304, headers: o, body: Body::Bytes(vec![]) }) } o.push(("Content-Type".into(), mime(&name(p)).into())); let (mut status, mut start, mut end) = (200, 0, size);
    if let Some(r) = head(h, "range").filter(|_| head(h, "if-range").is_none_or(|x| x == tag)) { match range(&r, size) { Some(Err(())) => return Ok(Reply { status: 416, headers: vec![("Content-Range".into(), format!("bytes */{size}")), ("Content-Length".into(), "0".into())], body: Body::Bytes(vec![]) }), Some(Ok((a, b))) => { (status, start, end) = (206, a, b + 1); o.push(("Content-Range".into(), format!("bytes {a}-{b}/{size}"))) } None => {} } }
    o.push(("Content-Length".into(), (end - start).to_string())); Ok(Reply { status, headers: o, body: Body::File(f, start, end - start) })
}
/// (first, last) of a single "bytes=a-b" range, an error if nothing of it is there, or None to send everything.
pub fn range(h: &str, size: u64) -> Option<Result<(u64, u64), ()>> {
    let (unit, spec) = h.split_once('=')?; if unit.trim() != "bytes" || spec.contains(',') { return None } let (a, b) = spec.trim().split_once('-')?; let n = |s: &str| if s.is_empty() { Some(None) } else if s.bytes().all(|c| c.is_ascii_digit()) { Some(Some(s.parse::<u64>().unwrap_or(u64::MAX))) } else { None };
    match (n(a)?, n(b)?) { (None, None) => None, (None, Some(l)) => Some(if l > 0 && size > 0 { Ok((size.saturating_sub(l), size - 1)) } else { Err(()) }), (Some(s), l) => { if s >= size { return Some(Err(())) } let end = l.map_or(size - 1, |l| l.min(size - 1)); if s <= end { Some(Ok((s, end))) } else { None } } }
}
/// Small pictures nobody looked at for 60 days go; they're made or fetched again when needed.
pub fn tidy() {
    let c = &e().config.cache; let old = |f: &PathBuf| fs::metadata(f).is_ok_and(|m| m.is_file() && unix() - m.atime().max(m.mtime()) as f64 > 60. * 86400.);
    for f in listed(&c.join("thumbs")).into_iter().chain(listed(&c.join("peer-cache")).into_iter().filter(|f| name(f).starts_with("thumb-"))).filter(old) { let _ = fs::remove_file(f); }
}
static ONE: Mutex<()> = Mutex::new(()); // one image at a time: a window full of new thumbnails shouldn't fill the memory
/// A small JPEG of an image (or of a video's first seconds), made once and kept. Falls back to the image itself.
fn thumbnail(dir: &Path, f: &Path, w: &str) -> Res<PathBuf> {
    let w = w.trim().parse::<i64>().unwrap_or(480).clamp(16, 2560) as u32; let end = suffix(&name(f)); if end == ".svg" { return Ok(f.into()) } let m = fs::metadata(f)?; let to = dir.join(format!("{}.jpg", hex(&Sha1::digest(format!("{}|{}|{}|{w}", f.display(), stamp(&m), m.len()))))); if to.is_file() { return Ok(to) }
    fs::create_dir_all(dir)?; let part = to.with_extension(format!("{}.part", random(4))); let video = VIDEOS.contains(&end.as_str()); let _one = lock(&ONE); if to.is_file() { return Ok(to) }
    let ffmpeg = |seek: bool| { let mut c = Command::new("ffmpeg"); c.args(["-v", "error", "-y", "-threads", "1"]); if seek { c.args(["-ss", "1"]); } c.arg("-i").arg(f).args(["-frames:v", "1", "-vf", &format!("scale='min({w},iw)':-2"), "-q:v", "3", "-f", "mjpeg"]).arg(&part); super::jobs::output(&mut c, 30).is_some() && fs::metadata(&part).is_ok_and(|m| m.len() > 0) };
    let made = if video { ffmpeg(true) } else { shrink(f, &part, w).is_some() || ffmpeg(false) }; unsafe { libc::malloc_trim(0); } if made { fs::rename(part, &to)?; return Ok(to) } let _ = fs::remove_file(part); if video || !mime(&name(f)).starts_with("image/") { Err(Fail::Gone) } else { Ok(f.into()) }
}
fn shrink(f: &Path, to: &Path, w: u32) -> Option<()> {
    let mut r = image::ImageReader::open(f).ok()?.with_guessed_format().ok()?; let mut l = image::Limits::default(); l.max_alloc = Some(40 << 20); r.limits(l); let i = r.decode().ok()?.into_rgb8(); // a picture past that size is left to ffmpeg, in its own process
    let k = (w as f64 / i.width() as f64).min(w as f64 * 4. / i.height() as f64).min(1.); let i = if k < 1. { image::imageops::resize(&i, (i.width() as f64 * k).round().max(1.) as u32, (i.height() as f64 * k).round().max(1.) as u32, image::imageops::FilterType::Triangle) } else { i };
    let mut o = io::BufWriter::new(File::create(to).ok()?); image::codecs::jpeg::JpegEncoder::new_with_quality(&mut o, 85).encode_image(&i).ok()?; o.into_inner().ok()?.flush().ok()
}
#[cfg(test)] mod tests { use super::*; #[test] fn ranges() { assert_eq!(range("bytes=0-9", 100), Some(Ok((0, 9)))); assert_eq!(range("bytes=-5", 100), Some(Ok((95, 99)))); assert_eq!(range("bytes=90-", 100), Some(Ok((90, 99)))); assert_eq!(range("bytes=100-", 100), Some(Err(()))); assert_eq!(range("bytes=0-1,3-4", 100), None); assert_eq!(range("bytes=x-1", 100), None); assert_eq!(range("bytes=5-2", 100), None) } }
