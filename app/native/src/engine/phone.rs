//! The phone's way in. The engine itself only listens on 127.0.0.1. For the Phantom app on his phone there is this second
//! door, on the PC only and on its Tailscale address only, and it's open only while a phone is paired or being paired.
//! Being on the same Tailscale network isn't enough: a phone is paired with a code that Settings shows on the PC, gets a key
//! of its own for it, and signs every request with that key. The key itself is sent once and never again.
//! PHANTOM_APP_PHONE_AT (address:port) puts the door somewhere else, for tests.
use super::{e, server::{self, Reply, head, say}, util::*};
use crate::json::J;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{cell::RefCell, collections::HashMap, io, net::{IpAddr, Ipv4Addr, SocketAddr, TcpListener}, os::fd::AsRawFd, path::PathBuf, sync::{Condvar, Mutex, atomic::{AtomicUsize, Ordering::Relaxed}}, time::Duration};

pub const PORT: u16 = 8766;
const CODE_LIVES: f64 = 300.; const TRIES: u32 = 5;
const CLOCKS: f64 = 300.;                              // a request is good for this long, and isn't taken twice meanwhile
const AT_ONCE: usize = 48;                             // open lines
const LETTERS: &[u8; 32] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ"; // no I, L, O or U, which read like others

struct Code { text: String, secret: String, until: f64, left: u32 }
#[derive(Default)] struct State { code: Option<Code>, seen: HashMap<String, f64>, at: Option<SocketAddr> } // seen: the requests of the last minutes
pub struct Phones { file: PathBuf, list: Mutex<Value>, s: Mutex<State>, bell: Condvar, open: AtomicUsize }
thread_local! { static WHO: RefCell<Option<String>> = const { RefCell::new(None) }; } // the phone this thread answers
/// Whether a phone asked, and not someone at the PC.
pub fn asks() -> bool { WHO.with_borrow(Option::is_some) }

pub fn hmac(key: &[u8], data: &[u8]) -> Vec<u8> {
    let mut k = [0u8; 64]; if key.len() > 64 { k[..32].copy_from_slice(&Sha256::digest(key)) } else { k[..key.len()].copy_from_slice(key) }
    let pad = |x: u8| k.map(|b| b ^ x); let inner = Sha256::new().chain_update(pad(0x36)).chain_update(data).finalize(); Sha256::new().chain_update(pad(0x5c)).chain_update(inner).finalize().to_vec()
}
fn bytes(h: &str) -> Vec<u8> { (0..h.len() / 2).filter_map(|i| u8::from_str_radix(h.get(i * 2..i * 2 + 2)?, 16).ok()).collect() }
/// Takes as long for a wrong one as for the right one.
fn same(a: &str, b: &str) -> bool { a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0, |x, (a, b)| x | (a ^ b)) == 0 }
/// Tailscale gives out 100.64.0.0/10.
fn theirs(a: Ipv4Addr) -> bool { a.octets()[0] == 100 && a.octets()[1] & 0xc0 == 64 }

/// This computer's Tailscale address and the name of its network device.
fn tailscale() -> Option<(Ipv4Addr, String)> {
    unsafe {
        let mut all: *mut libc::ifaddrs = std::ptr::null_mut(); if libc::getifaddrs(&mut all) != 0 { return None } let mut at = all; let mut found = None;
        while !at.is_null() && found.is_none() {
            let i = &*at; at = i.ifa_next; if i.ifa_addr.is_null() || (*i.ifa_addr).sa_family as i32 != libc::AF_INET || i.ifa_flags & libc::IFF_UP as u32 == 0 { continue }
            let ip = Ipv4Addr::from(u32::from_be((*(i.ifa_addr as *const libc::sockaddr_in)).sin_addr.s_addr)); let name = std::ffi::CStr::from_ptr(i.ifa_name).to_string_lossy().into_owned(); if theirs(ip) && name.starts_with("tailscale") { found = Some((ip, name)) }
        }
        libc::freeifaddrs(all); found
    }
}
fn test_address() -> Option<SocketAddr> { std::env::var("PHANTOM_APP_PHONE_AT").ok()?.parse().ok() }
fn place() -> Option<(SocketAddr, String)> { if let Some(a) = test_address() { return Some((a, String::new())) } tailscale().map(|(ip, dev)| (SocketAddr::new(IpAddr::V4(ip), PORT), dev)) }

/// The code he types on the phone: where this PC is (the 22 bits of a Tailscale address that differ) and a secret of 38.
fn spell(ip: Ipv4Addr, secret: u64) -> String { let n = (u32::from(ip) as u64 & 0x3f_ffff) << 38 | secret & 0x3f_ffff_ffff; let t: Vec<u8> = (0..12).rev().map(|i| LETTERS[(n >> (i * 5) & 31) as usize]).collect(); t.chunks(4).map(|c| String::from_utf8_lossy(c).into_owned()).collect::<Vec<_>>().join("-") }
/// What the phone sends of it: the last 8 letters hold all of the secret.
fn tail(code: &str) -> String { let t: String = code.chars().filter(|c| *c != '-').collect(); t[4..].into() }

impl Phones {
    pub fn new(file: PathBuf) -> Self { let mut l = read_cache(&file); if !l["phones"].is_array() { l = json!({"phones": []}) } Phones { file, list: Mutex::new(l), s: Default::default(), bell: Condvar::new(), open: AtomicUsize::new(0) } }
    fn key(&self, id: &str) -> Option<Vec<u8>> { lock(&self.list).a("phones").iter().find(|p| !id.is_empty() && p.s("id") == id).map(|p| bytes(p.s("key"))).filter(|k| k.len() == 32) }
    fn any(&self) -> bool { !lock(&self.list).a("phones").is_empty() }
    /// A phone looked in lately, so small copies of the videos are worth making.
    pub fn lately(&self) -> bool { lock(&self.list).a("phones").iter().any(|p| unix() - p.f("seen").unwrap_or(0.) < 3. * 86400.) }
    fn pairing(&self) -> bool { lock(&self.s).code.as_ref().is_some_and(|c| c.until > unix()) }
    fn save(&self, l: &Value) -> io::Result<()> { write_json(&self.file, l, 2) } // only he can read it: write_atomic makes files 0600

    // ── For the PC's own window ───────────────────────────────────────────
    pub fn status(&self) -> Value {
        let list: Vec<Value> = lock(&self.list).a("phones").iter().map(|p| json!({"id": p["id"], "name": p["name"], "paired": iso(p.f("paired").unwrap_or(0.)), "seen": p.f("seen").map(iso)})).collect(); let here = place(); let s = lock(&self.s);
        let code = s.code.as_ref().filter(|c| c.until > unix()).map(|c| json!({"code": c.text, "until": iso(c.until)}));
        json!({"phones": list, "address": here.as_ref().map(|h| h.0.to_string()), "open": s.at.is_some(), "pairing": code, "problem": if here.is_none() { json!("Tailscale isn't connected on this PC.") } else { Value::Null }})
    }
    pub fn act(&self, b: &Value) -> Res<Value> {
        match b.s("do") {
            "pair" => {
                if e().role_laptop() { return clash("Pair the phone with the PC. It's off right now.") } let Some((at, _)) = place() else { return clash("Tailscale isn't connected on this PC. Start it, then try again.") }; let ip = match at.ip() { IpAddr::V4(a) => a, _ => Ipv4Addr::LOCALHOST };
                let text = spell(ip, u64::from_str_radix(&random(8), 16).unwrap_or_default()); lock(&self.s).code = Some(Code { secret: tail(&text), text, until: unix() + CODE_LIVES, left: TRIES });
            }
            "stop" => lock(&self.s).code = None,
            "remove" => { let mut l = lock(&self.list); let n = l.a("phones").len(); let mut new = l.clone(); if let Some(p) = new["phones"].as_array_mut() { p.retain(|p| p["id"] != b["id"]) } if new.a("phones").len() == n { return Err(Fail::Gone) } self.save(&new)?; *l = new }
            _ => return no("Pair, stop or remove."),
        }
        self.bell.notify_all(); told(); Ok(self.status())
    }

    // ── The door ──────────────────────────────────────────────────────────
    pub fn start(&'static self) { go("phones", || loop {
        { let g = lock(&self.s); let wanted = self.any() || g.code.as_ref().is_some_and(|c| c.until > unix()); if !wanted { drop(self.bell.wait_timeout(g, Duration::from_secs(3600))); continue } }
        let Some((at, dev)) = place().filter(|_| !e().role_laptop()) else { std::thread::sleep(Duration::from_secs(10)); continue };
        match listen(at, &dev) { Ok(l) => self.answer(l, at), Err(x) => { println!("phones: can't listen on {at}: {x}"); std::thread::sleep(Duration::from_secs(15)) } }
    }) }
    /// Until no phone needs it any more or the address changes.
    fn answer(&'static self, l: TcpListener, at: SocketAddr) {
        let real = l.local_addr().unwrap_or(at); lock(&self.s).at = Some(real); println!("phones can connect on {real}"); if test_address().is_some() { let _ = write_atomic(&e().config.data.join("phone-port"), format!("{}\n", real.port()).as_bytes(), None); } let _ = l.set_nonblocking(true);
        while (self.any() || self.pairing()) && place().is_some_and(|p| p.0 == at) {
            let mut p = libc::pollfd { fd: l.as_raw_fd(), events: libc::POLLIN, revents: 0 }; if unsafe { libc::poll(&mut p, 1, 4000) } <= 0 { continue }
            let Ok((s, from)) = l.accept() else { continue }; let ok = test_address().is_some() || matches!(from.ip(), IpAddr::V4(a) if theirs(a)); if !ok || self.open.load(Relaxed) >= AT_ONCE || s.set_nonblocking(false).is_err() { continue }
            self.open.fetch_add(1, Relaxed); go("phone", move || { let _ = server::serve(s, true); self.open.fetch_sub(1, Relaxed); })
        }
        lock(&self.s).at = None; println!("phones can't connect now")
    }
    /// Who may ask what. Gives back what the body has to be (its SHA-256), or the refusal. The signature covers all of the request.
    pub fn admit(&self, method: &str, full: &str, h: &[(String, String)]) -> Result<Option<String>, Reply> {
        WHO.set(None); let path = full.split('?').next().unwrap_or(""); let bad = |s: u16, t: &str| Err(say(s, json!({"error": t}))); if (method, path) == ("POST", "/api/phone/pair") { return Ok(None) }
        let of = |k: &str| head(h, k).unwrap_or_default(); let (id, time, once, body, sign) = (of("x-phantom-phone"), of("x-phantom-time"), of("x-phantom-once"), of("x-phantom-body"), of("x-phantom-sign"));
        let Some(key) = self.key(&id) else { return bad(401, "This phone isn't paired with the PC.") }; let want = hex(&hmac(&key, format!("{method}\n{full}\n{time}\n{once}\n{body}").as_bytes())); if once.len() < 16 || once.len() > 64 || !same(&want, &sign) { return bad(401, "This phone isn't paired with the PC.") }
        let t: f64 = time.parse().unwrap_or(0.); let now = unix(); if (now - t).abs() > CLOCKS { return bad(400, "The clocks of the phone and the PC are more than 5 minutes apart. Set both to automatic.") }
        { let mut s = lock(&self.s); s.seen.retain(|_, at| now - *at < 2. * CLOCKS + 60.); if s.seen.insert(format!("{id}/{once}"), now).is_some() { return bad(409, "This came twice, and was done once.") } }
        if !allowed(method, path) { return bad(403, "That only works on the PC itself.") }
        let mut l = lock(&self.list); let mut new = None; if let Some(p) = l["phones"].as_array_mut().and_then(|p| p.iter_mut().find(|p| p.s("id") == id)) { if now - p.f("seen").unwrap_or(0.) > 60. { p["seen"] = now.into(); new = Some(()) } } if new.is_some() { let _ = self.save(&l); } drop(l);
        WHO.set(Some(id)); Ok(Some(body))
    }
    /// Still paired: asked while a phone listens for events, so removing it also cuts an open line.
    pub fn stays(&self) -> bool { WHO.with_borrow(|w| w.as_ref().is_none_or(|id| self.key(id).is_some())) }
    /// The code was typed on a phone. It works once, and a few wrong ones end it.
    pub fn pair(&self, b: &Value) -> Res<Value> {
        let secret: String = b.s("secret").to_uppercase().chars().filter(|c| c.is_ascii_alphanumeric()).collect(); let name = cut(b.s("name").trim(), 40); let name = if name.is_empty() { "Phone".into() } else { name };
        { let mut s = lock(&self.s); let Some(c) = s.code.as_mut().filter(|c| c.until > unix()) else { return Err(Fail::Say(403, "That code doesn't work any more. Make a new one on the PC.".into())) };
          if !same(&c.secret, &secret) { c.left -= 1; if c.left == 0 { s.code = None } return Err(Fail::Say(403, "That isn't the code on the PC.".into())) } s.code = None }
        let (id, key) = (random(8), random(32)); { let mut l = lock(&self.list); let mut new = l.clone(); if let Some(p) = new["phones"].as_array_mut() { p.push(json!({"id": id, "name": name, "key": key, "paired": unix(), "seen": unix()})) } self.save(&new)?; *l = new }
        told(); e().notify.toast(&format!("{name} is paired"), "It can now see and run what this app can. Remove it in Settings.", Some("/settings"), "success"); Ok(json!({"id": id, "key": key, "name": e().machine()}))
    }
    /// So the phone knows it's talking to his PC and not to something else at that address.
    pub fn hello(&self, challenge: &str) -> Value { let id = WHO.with_borrow(Clone::clone).unwrap_or_default(); json!({"name": e().machine(), "version": e().updates.status()["version"], "proof": self.key(&id).map(|k| hex(&hmac(&k, format!("hello\n{challenge}").as_bytes())))}) }
}
fn told() { e().publish("change", json!({"what": ["phone"]})) }
/// On the address, and on Tailscale's own device: Linux would otherwise also take what comes for that address over the Wi-Fi.
fn listen(at: SocketAddr, dev: &str) -> io::Result<TcpListener> {
    let l = TcpListener::bind(at)?; if !dev.is_empty() { let r = unsafe { libc::setsockopt(l.as_raw_fd(), libc::SOL_SOCKET, libc::SO_BINDTODEVICE, dev.as_ptr().cast(), dev.len() as u32) }; if r != 0 { return Err(io::Error::last_os_error()) } } Ok(l)
}
/// A phone can do what the window does, except what's about the PC itself: the link to the laptop, who is paired, and opening things on its screen.
fn allowed(method: &str, path: &str) -> bool {
    let p: Vec<String> = path.split('/').filter(|x| !x.is_empty()).map(unquote).collect(); let p: Vec<&str> = p.iter().map(String::as_str).collect(); // the words as the routes read them
    match p[..] { ["api", "peer", ..] | ["api", "projects", _, "open"] => false, ["api", "phone", "hello" | "notices"] => method == "GET", ["api", "phone", ..] => false, _ => true }
}
/// Settings a phone may change: not which computer is which, and not letting Claude do everything unasked.
pub fn may_set(b: &Value) -> bool { b.get("peer").is_none() && b["claude"]["permission_mode"] != "bypassPermissions" }

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn signs() { assert_eq!(hex(&hmac(b"Jefe", b"what do ya want for nothing?")), "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"); assert_eq!(hex(&hmac(&[0xaa; 131], b"Test Using Larger Than Block-Size Key - Hash Key First")), "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"); assert!(same("ab", "ab") && !same("ab", "ac") && !same("ab", "abc")); assert_eq!(bytes("00ff10"), [0, 255, 16]) }
    #[test] fn a_code_says_where_the_pc_is() {
        let c = spell(Ipv4Addr::new(100, 101, 102, 103), 0x2a_1234_5678); assert_eq!(c.len(), 14); let n = c.bytes().filter(|b| *b != b'-').fold(0u64, |n, b| n << 5 | LETTERS.iter().position(|l| *l == b).unwrap() as u64);
        assert_eq!(Ipv4Addr::from((n >> 38) as u32 | 0x6440_0000), Ipv4Addr::new(100, 101, 102, 103)); assert_eq!(n & 0x3f_ffff_ffff, 0x2a_1234_5678); assert_eq!(tail("ABCD-EFGH-JKMN"), "EFGHJKMN"); assert!(theirs(Ipv4Addr::new(100, 127, 1, 1)) && !theirs(Ipv4Addr::new(100, 128, 1, 1)) && !theirs(Ipv4Addr::new(192, 168, 1, 1)));
    }
    #[test] fn some_things_are_the_pcs() { for (m, p) in [("POST", "/api/peer/run"), ("GET", "/api/phone"), ("POST", "/api/phone"), ("POST", "/api/projects/x/open"), ("POST", "/api/%70hone"), ("POST", "//api/projects/x/op%65n/")] { assert!(!allowed(m, p), "{p}") } for (m, p) in [("GET", "/api/state"), ("POST", "/api/jobs"), ("GET", "/api/phone/hello"), ("GET", "/media/x/open")] { assert!(allowed(m, p), "{p}") } assert!(may_set(&json!({"claude": {"model": "opus"}})) && !may_set(&json!({"peer": {"role": "laptop"}})) && !may_set(&json!({"claude": {"permission_mode": "bypassPermissions"}}))) }
}
