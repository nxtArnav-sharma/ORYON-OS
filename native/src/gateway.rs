//! Optional Java Edition lobby. Bind only to loopback. A ping never starts Java.
use crate::Result;
use serde_json::{json, Value};
use std::{
    fs,
    io::{self, Read, Write},
    net::{Ipv4Addr, Shutdown, TcpListener, TcpStream},
    path::{Path, PathBuf},
    process::Command,
    sync::{
        atomic::{AtomicUsize, Ordering::SeqCst},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};
fn var(mut x: u32) -> Vec<u8> {
    let mut v = Vec::new();
    while x >= 128 {
        v.push(x as u8 | 128);
        x >>= 7
    }
    v.push(x as u8);
    v
}
fn number(r: &mut impl Read) -> Result<u32> {
    let mut x = 0;
    for i in 0..5 {
        let mut b = [0];
        r.read_exact(&mut b)?;
        if i == 4 && b[0] > 15 {
            return Err("VarInt overflow".into());
        }
        x |= ((b[0] & 127) as u32) << (i * 7);
        if b[0] < 128 {
            return Ok(x);
        }
    }
    Err("Invalid number".into())
}
fn frame(bytes: &[u8]) -> Vec<u8> {
    let mut v = var(bytes.len() as u32);
    v.extend(bytes);
    v
}
fn field<'a>(s: &mut &'a [u8], cap: usize) -> Result<&'a str> {
    let len = number(s)? as usize;
    if len > cap || len > s.len() {
        return Err("Invalid string".into());
    }
    let (a, b) = s.split_at(len);
    *s = b;
    Ok(std::str::from_utf8(a)?)
}
fn packet(r: &mut impl Read, cap: usize) -> Result<Vec<u8>> {
    let size = number(r)? as usize;
    if size == 0 || size > cap {
        return Err("Bad packet size".into());
    }
    let mut v = vec![0; size];
    r.read_exact(&mut v)?;
    Ok(v)
}
fn handshake(mut s: &[u8]) -> Result<(u32, u8)> {
    if number(&mut s)? != 0 {
        return Err("No handshake".into());
    }
    let ver = number(&mut s)?;
    field(&mut s, 2048)?;
    match s {
        [_, _, state @ (1 | 2 | 3)] => Ok((ver, *state)),
        _ => Err("Bad intention".into()),
    }
}
fn login(mut s: &[u8], version: u32) -> Result<&str> {
    if number(&mut s)? != 0 {
        return Err("Missing login start".into());
    }
    let who = field(&mut s, 16)?;
    if who.is_empty()
        || !who.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
        || (version >= 764 && s.len() != 16)
    {
        return Err("Bad login".into());
    }
    Ok(who)
}
fn reply(s: &mut TcpStream, v: &Value) -> Result<()> {
    let mut data = vec![0];
    data.extend(frame(v.to_string().as_bytes()));
    s.write_all(&frame(&data))?;
    Ok(())
}
fn timeout(c: &TcpStream, n: u64) -> io::Result<()> {
    c.set_read_timeout(Some(Duration::from_secs(n)))?;
    c.set_write_timeout(Some(Duration::from_secs(n)))
}
struct Service {
    cfg: Value,
    root: PathBuf,
    python: PathBuf,
    package: PathBuf,
    last: Mutex<Option<Instant>>,
    active: AtomicUsize,
    sessions: AtomicUsize,
    joins: AtomicUsize,
    backend: u16,
}
struct Session<'a>(&'a AtomicUsize);
impl Drop for Session<'_> {
    fn drop(&mut self) {
        self.0.fetch_sub(1, SeqCst);
    }
}

#[derive(Default)]
struct Idle {
    since: Option<Instant>,
    joins: usize,
}
impl Idle {
    fn due(&mut self, now: Instant, limit: Duration, empty: bool, joins: usize) -> bool {
        if !empty || self.joins != joins {
            self.joins = joins;
            self.since = None;
            return false;
        }
        now.duration_since(*self.since.get_or_insert(now)) >= limit
    }
}

impl Service {
    fn action(&self, action: &str) -> Result<()> {
        let result = Command::new(&self.python)
            .arg("-I")
            .arg(&self.package)
            .arg(action)
            .arg(self.root.file_name().ok_or("Missing server name")?)
            .env(
                "ORYON_HOME",
                self.root
                    .parent()
                    .and_then(Path::parent)
                    .ok_or("Missing profile")?,
            )
            .status()?;
        if !result.success() {
            return Err("Service command failed".into());
        }
        Ok(())
    }
    fn running(&self) -> bool {
        let Some(name) = self.root.file_name() else {
            return false;
        };
        Command::new("systemctl")
            .args([
                "--user",
                "is-active",
                "--quiet",
                &format!("oryon-{}.service", name.to_string_lossy()),
            ])
            .status()
            .is_ok_and(|s| s.success())
    }
    fn connect(&self) -> io::Result<TcpStream> {
        TcpStream::connect_timeout(
            &(Ipv4Addr::LOCALHOST, self.backend).into(),
            Duration::from_secs(1),
        )
    }
    fn status(&self, handshake: &[u8]) -> Result<Vec<u8>> {
        let mut s = self.connect()?;
        timeout(&s, 2)?;
        s.write_all(&frame(handshake))?;
        s.write_all(&[1, 0])?;
        let data = packet(&mut s, 131072)?;
        let mut buf = data.as_slice();
        if number(&mut buf)? != 0 {
            return Err("Bad status".into());
        }
        let _: Value = serde_json::from_str(field(&mut buf, 131068)?)?;
        Ok(data)
    }
    fn idle(&self) -> Result<bool> {
        // Silence, failed probes, hidden counts and malformed replies never prove an idle server.
        if !self.running() {
            return Ok(false);
        }

        let mut h = vec![0];
        h.extend(var(767));
        h.extend(frame(b"localhost"));
        h.extend(self.backend.to_be_bytes());
        h.push(1);
        let data = self.status(&h)?;
        let mut buf = data.as_slice();
        if number(&mut buf)? != 0 {
            return Ok(false);
        }
        let resp: Value = serde_json::from_str(field(&mut buf, 131068)?)?;
        Ok(resp["players"]["online"].as_u64() == Some(0))
    }
    fn listen(&self, mut s: TcpStream) -> Result<()> {
        timeout(&s, 4)?;
        let first = packet(&mut s, 2100)?;
        let (protocol, state) = handshake(&first)?;
        let maintenance = self.cfg["mode"] == "maintenance";
        let running = !maintenance && self.running();
        // The listening socket can open well before a modded server accepts players.
        let mut probe = first.clone();
        *probe.last_mut().ok_or("Missing state")? = 1;
        let status = if running {
            self.status(&probe).ok()
        } else {
            None
        };
        if status.is_some() && state != 1 {
            if let Ok(mut j) = self.connect() {
                // A status refresh must never keep an empty server awake.
                self.sessions.fetch_add(1, SeqCst);
                let _session = Session(&self.sessions);
                self.joins.fetch_add(1, SeqCst);
                // A backend that is ready gets the original handshake including loader extensions.
                timeout(&j, 180)?;
                timeout(&s, 180)?;
                j.write_all(&frame(&first))?;
                let mut a = s.try_clone()?;
                let mut b = j.try_clone()?;
                let pump = thread::Builder::new().spawn(move || {
                    let _ = io::copy(&mut a, &mut b);
                    let _ = b.shutdown(Shutdown::Write);
                })?;
                let _ = io::copy(&mut j, &mut s);
                let _ = s.shutdown(Shutdown::Both);
                let _ = j.shutdown(Shutdown::Both);
                let _ = pump.join();
                return Ok(());
            }
        }
        let next = packet(&mut s, 4096)?;
        let waiting = running;
        let key = if maintenance {
            "maintenance"
        } else if waiting {
            "starting"
        } else {
            "offline"
        };
        if state == 1 {
            let ping = if next == [0] {
                if let Some(bytes) = status {
                    s.write_all(&frame(&bytes))?;
                } else {
                    let mut status = json!({"version":{"name":self.cfg["version"],"protocol":protocol},
                    "players":{"max":self.cfg["slots"],"online":0},"description":self.cfg[key]});
                    if self.cfg["icon"].is_string() {
                        status["favicon"] = self.cfg["icon"].clone()
                    }
                    reply(&mut s, &status)?;
                }
                packet(&mut s, 9)?
            } else {
                next
            };
            if ping.len() == 9 && ping[0] == 1 {
                s.write_all(&frame(&ping))?
            }
            return Ok(());
        }
        let name = login(&next, protocol)?;
        let names = if self.cfg["private"] == true {
            &self.cfg["private_names"]
        } else {
            &self.cfg["names"]
        };
        let allowed = names.as_array().is_some_and(|v| {
            (v.is_empty() && self.cfg["private"] != true)
                || v.iter().any(|n| {
                    n.as_str().is_some_and(|n| {
                        if self.cfg["private"] == true {
                            n == name
                        } else {
                            n.eq_ignore_ascii_case(name)
                        }
                    })
                })
        });
        if !maintenance && running {
            return reply(&mut s, &self.cfg["starting"]);
        }
        if !maintenance && self.cfg["wake"] == true && !allowed {
            return reply(
                &mut s,
                &json!({"text":"This name cannot start the server."}),
            );
        }
        if maintenance || self.cfg["wake"] != true {
            return reply(
                &mut s,
                &self.cfg[if maintenance {
                    "maintenance"
                } else {
                    "offline"
                }],
            );
        }
        let wake = {
            let mut last = self.last.lock().unwrap();
            if last.is_none_or(|i| {
                i.elapsed().as_secs() >= self.cfg["cooldown"].as_u64().unwrap_or(90)
            }) {
                *last = Some(Instant::now());
                true
            } else {
                false
            }
        };
        if !wake {
            return reply(
                &mut s,
                &json!({"text":"Please wait before requesting another start."}),
            );
        }
        if self.action("wake").is_err() {
            return reply(
                &mut s,
                &json!({"text":"Unable to start. Check Server Manager."}),
            );
        }
        reply(&mut s, &self.cfg["starting"])
    }
}
pub fn run(root: &Path, python: &Path, package: &Path) -> Result<()> {
    let cfg: Value = serde_json::from_slice(&fs::read(root.join("gateway.json"))?)?;
    let enabled = cfg["enabled"] == true;
    let sleep = cfg["idle"].as_u64().unwrap_or(0).min(1440) * 60;
    if !enabled && (cfg["standalone_idle"] != true || sleep == 0) {
        return Err("Disabled".into());
    }
    let port = u16::try_from(cfg["port"].as_u64().ok_or("No port")?)?;
    let game: Value = serde_json::from_slice(&fs::read(root.join("instance.json"))?)?;
    let backend = u16::try_from(game["port"].as_u64().ok_or("No server port")?)?;
    if backend < 1024 || (enabled && (port < 1024 || port == backend)) {
        return Err("Invalid ports".into());
    }
    let sock = enabled
        .then(|| TcpListener::bind((Ipv4Addr::LOCALHOST, port)))
        .transpose()?;
    let service = Arc::new(Service {
        cfg,
        root: root.into(),
        python: python.into(),
        package: package.into(),
        last: Mutex::new(None),
        active: AtomicUsize::new(0),
        sessions: AtomicUsize::new(0),
        joins: AtomicUsize::new(0),
        backend,
    });
    if sleep > 0 {
        let srv = service.clone();
        let watch = move || {
            let mut idle = Idle::default();
            loop {
                thread::sleep(Duration::from_secs(15));
                let joins = srv.joins.load(SeqCst);
                let empty = srv.sessions.load(SeqCst) == 0 && srv.idle().unwrap_or(false);
                if idle.due(Instant::now(), Duration::from_secs(sleep), empty, joins)
                    && srv.sessions.load(SeqCst) == 0
                    && srv.joins.load(SeqCst) == joins
                {
                    let _ = srv.action("hibernate");
                    idle = Idle::default();
                }
            }
        };
        if !enabled {
            watch();
            return Ok(());
        }
        thread::spawn(watch);
    }
    let sock = sock.ok_or("Missing listener")?;
    for conn in sock.incoming().flatten() {
        if service.active.load(SeqCst) >= 96 {
            continue;
        }
        let srv = service.clone();
        srv.active.fetch_add(1, SeqCst);
        if thread::Builder::new()
            .spawn(move || {
                let _ = srv.listen(conn);
                srv.active.fetch_sub(1, SeqCst);
            })
            .is_err()
        {
            service.active.fetch_sub(1, SeqCst);
        }
    }
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn idle_requires_a_full_verified_interval() {
        let mut timer = Idle::default();
        let t = Instant::now();
        let d = Duration::from_secs(60);
        assert!(!timer.due(t, d, true, 0));
        assert!(!timer.due(t + d, d, false, 0));
        assert!(!timer.due(t + d * 2, d, true, 0));
        assert!(!timer.due(t + d * 3, d, true, 1));
        assert!(!timer.due(t + d * 4, d, true, 1));
        assert!(timer.due(t + d * 5, d, true, 1));
    }
    #[test]
    fn parse_packets() {
        for i in [0, 1, 127, 128, 255, 767, 65535, u32::MAX] {
            assert_eq!(number(&mut var(i).as_slice()).unwrap(), i)
        }
        assert!(packet(&mut [255, 255, 255, 255, 16].as_slice(), 4096).is_err());
        assert!(handshake(&[0, 1, 3, 0]).is_err());
        assert_eq!(handshake(&[0, 1, 1, b'x', 0, 0, 1]).unwrap(), (1, 1));
        assert!(login(&[0, 0], 767).is_err());
        assert!(login(&[0, 1, b'A'], 767).is_err());
        assert_eq!(login(&[0, 1, b'A'], 754).unwrap(), "A");
    }
}
