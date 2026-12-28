//! Asking the engine: plain HTTP on this computer, one short connection per question.
use serde_json::Value;
use std::{io::{self, BufRead, BufReader, Read, Write}, net::TcpStream, sync::atomic::{AtomicU16, Ordering}, time::Duration};

pub static PORT: AtomicU16 = AtomicU16::new(8765);
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Fail { pub status: u16, pub text: String, pub data: Value }
impl From<io::Error> for Fail { fn from(_: io::Error) -> Self { Fail { status: 0, text: "Can't reach the Phantom engine. It may be restarting.".into(), data: Value::Null } } }

pub fn enc(s: &str) -> String { // like encodeURIComponent
    let mut o = String::with_capacity(s.len());
    for b in s.bytes() { if b.is_ascii_alphanumeric() || b"-_.!~*'()".contains(&b) { o.push(b as char) } else { o += &format!("%{b:02X}") } }
    o
}
pub fn dec(s: &str) -> String {
    let b = s.as_bytes(); let mut o = Vec::with_capacity(b.len()); let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && let Some(v) = s.get(i + 1..i + 3).and_then(|h| u8::from_str_radix(h, 16).ok()) { o.push(v); i += 3 } else { o.push(b[i]); i += 1 }
    }
    String::from_utf8(o).unwrap_or_else(|_| s.into())
}
pub fn address(path: &str) -> String { format!("http://127.0.0.1:{}{path}", PORT.load(Ordering::Relaxed)) }

fn open(method: &str, path: &str, kind: &str, body: Option<&[u8]>, wait: u64) -> io::Result<(u16, Option<usize>, BufReader<TcpStream>)> {
    let port = PORT.load(Ordering::Relaxed);
    let mut s = TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), Duration::from_secs(5))?;
    s.set_read_timeout(Some(Duration::from_secs(wait)))?; s.set_nodelay(true)?;
    let mut head = format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n");
    if method != "GET" { head += &format!("X-Phantom: 1\r\nContent-Type: {kind}\r\nContent-Length: {}\r\n", body.map_or(0, <[u8]>::len)) }
    s.write_all((head + "\r\n").as_bytes())?; if let Some(b) = body { s.write_all(b)? }
    let mut r = BufReader::with_capacity(16 << 10, s); let mut line = String::new(); r.read_line(&mut line)?;
    let status = line.split(' ').nth(1).and_then(|x| x.parse().ok()).ok_or(io::ErrorKind::InvalidData)?; let mut size = None;
    loop { line.clear(); if r.read_line(&mut line)? == 0 || line.trim().is_empty() { break } if let Some((k, v)) = line.split_once(':') && k.eq_ignore_ascii_case("content-length") { size = v.trim().parse().ok() } }
    Ok((status, size, r))
}
pub fn raw(method: &str, path: &str, kind: &str, body: Option<&[u8]>) -> Result<Vec<u8>, Fail> {
    let (status, size, mut r) = open(method, path, kind, body, 180)?; let mut out = Vec::with_capacity(size.unwrap_or(4096).min(1 << 26));
    match size { Some(n) => { r.take(n as u64).read_to_end(&mut out)?; if out.len() < n { return Err(io::Error::from(io::ErrorKind::UnexpectedEof).into()) } } None => { r.read_to_end(&mut out)?; } }
    if (200..300).contains(&status) { return Ok(out) }
    let data: Value = serde_json::from_slice(&out).unwrap_or_default();
    Err(Fail { status, text: data["error"].as_str().map_or_else(|| format!("The engine answered with error {status}."), Into::into), data })
}
pub fn ask(method: &str, path: &str, body: Option<&Value>) -> Result<Value, Fail> {
    let body = body.map(|b| serde_json::to_vec(b).unwrap());
    Ok(serde_json::from_slice(&raw(method, path, "application/json", body.as_deref())?).unwrap_or_default())
}
/// Follow the engine's events until the connection drops. The first call of `on` has an empty name: it's connected.
pub fn events(mut on: impl FnMut(&str, Value)) -> io::Result<()> {
    let (status, _, mut r) = open("GET", "/api/events", "", None, 60)?; if status != 200 { return Err(io::ErrorKind::ConnectionRefused.into()) }
    on("", Value::Null); let (mut line, mut name) = (String::new(), String::new());
    loop {
        line.clear(); if r.read_line(&mut line)? == 0 { return Ok(()) }
        let l = line.trim_end();
        if let Some(n) = l.strip_prefix("event: ") { name = n.into() }
        else if let Some(d) = l.strip_prefix("data: ") { if let Ok(v) = serde_json::from_str(d) { on(&name, v) } }
    }
}
