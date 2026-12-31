//! Desktop services and separate root-staged account transition. Newline-framed JSON on stdout.
//! The explicit gateway action is an opt-in loopback service.
mod account;
mod activity;
mod backup;
mod desktop;
mod device;
mod files;
mod gateway;
mod monitor;
mod server;
use inotify::{EventMask, Inotify, WatchMask};
use std::collections::BTreeMap;
use std::fs::OpenOptions;
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::time::Duration;
use std::{env, thread};
use zbus::blocking::{Connection, MessageIterator};
use zbus::zvariant::OwnedObjectPath;
use zbus::{message::Type, MatchRule};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const BUS: &str = "org.freedesktop.systemd1";
const PATH: &str = "/org/freedesktop/systemd1";
const MANAGER: &str = "org.freedesktop.systemd1.Manager";
const MAX_LOG: u64 = 32768;

fn profile(unit: &str) -> Option<&str> {
    let name = unit.strip_prefix("oryon-")?.strip_suffix(".service")?;
    (name.len() <= 48
        && name.as_bytes().first()?.is_ascii_alphanumeric()
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-')))
    .then_some(name)
}

type Unit = (
    String,
    String,
    String,
    String,
    String,
    String,
    OwnedObjectPath,
    u32,
    String,
    OwnedObjectPath,
);

fn snapshot(bus: &Connection) -> Result<String> {
    let states: Vec<&str> = vec![];
    let msg = bus.call_method(
        Some(BUS),
        PATH,
        Some(MANAGER),
        "ListUnitsByPatterns",
        &(states, vec!["oryon-*.service"]),
    )?;
    let units: Vec<Unit> = msg.body().deserialize()?;
    let mut result = BTreeMap::new();
    for unit in &units {
        if let Some(name) = profile(&unit.0) {
            result.insert(name, &unit.3);
        }
    }
    Ok(serde_json::to_string(&result)?)
}

fn send(text: &str) -> io::Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{text}")?;
    out.flush()
}

fn watch() -> Result<()> {
    let bus = Connection::session()?;
    let rule = MatchRule::builder()
        .msg_type(Type::Signal)
        .sender(BUS)?
        .path_namespace(PATH)?
        .build();
    let signals = MessageIterator::for_match_rule(rule, &bus, Some(128))?;
    // Drain the bus even when stdout is blocked. Collapse bursts of related
    // signals to at most one pending refresh and query authoritative state.
    let (tx, rx) = std::sync::mpsc::sync_channel(1);
    thread::spawn(move || {
        for event in signals {
            let Ok(msg) = event else { break };
            let header = msg.header();
            let relevant = match header.member().map(|m| m.as_str()) {
                Some("UnitNew" | "UnitRemoved") => {
                    let Ok((unit, _)) = msg.body().deserialize::<(String, OwnedObjectPath)>()
                    else {
                        continue;
                    };
                    profile(&unit).is_some()
                }
                Some("PropertiesChanged") => header.path().is_some_and(|p| {
                    p.as_str()
                        .starts_with("/org/freedesktop/systemd1/unit/oryon_2d")
                }),
                Some("Reloading") => true,
                _ => false,
            };
            if relevant {
                let _ = tx.try_send(());
            }
        }
    });
    bus.call_method(Some(BUS), PATH, Some(MANAGER), "Subscribe", &())?;
    let mut previous = String::new();
    loop {
        let current = snapshot(&bus)?;
        if current != previous {
            send(&current)?;
            previous = current;
        }
        rx.recv()?;
    }
}

fn tail(path: &Path) -> io::Result<String> {
    let mut file = match OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW)
        .open(path)
    {
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(String::new()),
        value => value?,
    };
    let info = file.metadata()?;
    if !info.is_file() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "Expected a regular log file",
        ));
    }
    file.seek(SeekFrom::Start(info.len().saturating_sub(MAX_LOG)))?;
    let mut data = Vec::new();
    file.take(MAX_LOG).read_to_end(&mut data)?;
    Ok(String::from_utf8_lossy(&data).into_owned())
}

fn watch_log(root: &Path) -> Result<()> {
    let mut notify = Inotify::init()?;
    notify.watches().add(
        root,
        WatchMask::MODIFY
            | WatchMask::CREATE
            | WatchMask::DELETE
            | WatchMask::MOVE
            | WatchMask::MOVE_SELF
            | WatchMask::DELETE_SELF
            | WatchMask::DONT_FOLLOW
            | WatchMask::ONLYDIR,
    )?;
    let path = root.join("console.log");
    let mut previous = tail(&path)?;
    send(&serde_json::to_string(&previous)?)?;
    let mut buffer = [0; 8192];
    loop {
        let mut dirty = false;
        for event in notify.read_events_blocking(&mut buffer)? {
            if event
                .mask
                .intersects(EventMask::MOVE_SELF | EventMask::DELETE_SELF | EventMask::IGNORED)
            {
                return Err("Profile removed".into());
            }
            dirty |= event.mask.contains(EventMask::Q_OVERFLOW)
                || event.name.is_some_and(|n| n == "console.log");
        }
        if dirty {
            // Bound repaint work while Java generates bursts of messages.
            thread::sleep(Duration::from_millis(125));
            let current = tail(&path)?;
            if previous != current {
                send(&serde_json::to_string(&current)?)?;
                previous = current;
            }
        }
    }
}

fn request(limit: u64) -> Result<serde_json::Value> {
    let mut data = Vec::new();
    io::stdin().lock().take(limit + 1).read_to_end(&mut data)?;
    if data.len() as u64 > limit {
        return Err("Oversized engine request".into());
    }
    Ok(serde_json::from_slice(&data)?)
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    if args.len() == 1 && args[0] == "apply-account" {
        // SAFETY: geteuid takes no pointers or arguments.
        if unsafe { libc::geteuid() } != 0 {
            return Err("Administrator required".into());
        }
        return account::apply();
    }
    // A crashed GUI cannot leave an orphan watcher with no pipe reader.
    // SAFETY: prctl accepts integer signal values. No pointers are passed.
    unsafe {
        let parent = libc::getppid();
        if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM, 0, 0, 0) != 0
            || parent <= 1
            || libc::getppid() != parent
        {
            return Err("Missing owner".into());
        }
    }
    match args.as_slice() {
        [op, path, python, package] if op == "gateway" => {
            gateway::run(Path::new(path), Path::new(python), Path::new(package))?
        }
        [op] if op == "version" => send(env!("CARGO_PKG_VERSION"))?,
        [op] if op == "monitor" => monitor::stream()?,
        [op, path] if op == "inventory" => send(&monitor::inventory(Path::new(path))?)?,
        [op] if op == "states" => send(&snapshot(&Connection::session()?)?)?,
        [op] if op == "watch" => watch()?,
        [op, path] if op == "log" => watch_log(Path::new(path))?,
        [op, path] if op == "estimate" => send(&backup::estimate(Path::new(path))?.to_string())?,
        [area, op] => {
            let action = op.to_str().ok_or("Invalid operation")?;
            match area.to_str() {
                Some("server") => server::run(action)?,
                Some("device") => device::run(action)?,
                Some("files") => files::run(action)?,
                Some("desktop") => desktop::run(action)?,
                Some("activity") => activity::run(action)?,
                _ => return Err("Unknown engine service".into()),
            }
        }
        _ => return Err("Expected an ORYON engine command".into()),
    };
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn limited_profile_names() {
        assert_eq!(profile("oryon-Sur_v-1.service"), Some("Sur_v-1"));
        for invalid in [
            "oryon-.service",
            "oryon-_test.service",
            "oryon-a@b.service",
            "oryon-test.timer",
            "ssh.service",
        ] {
            assert_eq!(profile(invalid), None);
        }
    }
    #[test]
    fn log_bounds_and_links() {
        let dir = std::env::temp_dir().join(format!("oryon-{}-log", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let log = dir.join("console.log");
        assert_eq!(tail(&log).unwrap(), "");
        std::fs::write(&log, vec![b'A'; 65536]).unwrap();
        assert_eq!(tail(&log).unwrap().len(), MAX_LOG as usize);
        std::os::unix::fs::symlink(&log, dir.join("linked")).unwrap();
        assert!(tail(&dir.join("linked")).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
