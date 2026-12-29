use crate::{send, Result};
use std::collections::HashMap;
use std::path::Path;
use std::time::{Duration, Instant};
use std::{fs, thread};

fn parse(line: &str) -> Option<(&str, u64, u64, u64)> {
    let (prefix, rest) = line.rsplit_once(')')?;
    let (_, name) = prefix.split_once('(')?;
    let fields: Vec<_> = rest.split_ascii_whitespace().collect();
    let number = |i: usize| fields.get(i)?.parse::<u64>().ok();
    Some((
        name,
        number(19)?,
        number(11)?.checked_add(number(12)?)?,
        number(21)?,
    ))
}

/// Only enumerate /proc while the monitor is visible. Never read command arguments.
pub fn stream() -> Result<()> {
    // SAFETY: sysconf with these constants takes no pointers.
    let (hz, page) = unsafe {
        (
            libc::sysconf(libc::_SC_CLK_TCK),
            libc::sysconf(libc::_SC_PAGESIZE),
        )
    };
    if hz <= 0 || page <= 0 {
        return Err("Invalid clock or page size".into());
    }
    let mut previous = HashMap::new();
    let mut last = Instant::now();
    loop {
        let elapsed = last.elapsed().as_secs_f64().max(0.001);
        last = Instant::now();
        let mut current = HashMap::new();
        let mut rows = Vec::new();
        for entry in fs::read_dir("/proc")?.flatten() {
            let Ok(pid) = entry.file_name().to_string_lossy().parse::<u32>() else {
                continue;
            };
            let Ok(line) = fs::read_to_string(entry.path().join("stat")) else {
                continue;
            };
            let Some((name, start, ticks, rss)) = parse(&line) else {
                continue;
            };
            if rss == 0 {
                continue;
            }
            current.insert((pid, start), ticks);
            let diff = ticks.saturating_sub(*previous.get(&(pid, start)).unwrap_or(&ticks));
            let cpu = 100. * diff as f64 / hz as f64 / elapsed;
            rows.push((
                name.replace(char::is_control, " "),
                pid.to_string(),
                cpu,
                rss as f64 * page as f64 / 1048576.,
            ));
        }
        previous = current;
        // Bound both the wire format and GUI work even on very busy hosts.
        if rows.len() > 300 {
            rows.sort_unstable_by(|a, b| b.2.total_cmp(&a.2));
            rows[100..].sort_unstable_by(|a, b| b.3.total_cmp(&a.3));
            rows.truncate(300);
        }
        send(&serde_json::to_string(&rows)?)?;
        thread::sleep(Duration::from_secs(2));
    }
}

/// Logical sizes only. Do not descend into links or other mounted filesystems.
// On overlayfs, regular files may expose the backing device while the
// directory reports the overlay. Resolve only mismatches by mount ID.
fn mount_id(path: &Path) -> Option<u64> {
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::OpenOptionsExt;
    let file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_PATH | libc::O_NOFOLLOW)
        .open(path)
        .ok()?;
    let info = fs::read_to_string(format!("/proc/self/fdinfo/{}", file.as_raw_fd())).ok()?;
    info.lines()
        .find_map(|l| l.strip_prefix("mnt_id:")?.trim().parse().ok())
}

pub fn inventory(path: &Path) -> Result<String> {
    use std::os::unix::fs::MetadataExt;
    let dev = path.symlink_metadata()?.dev();
    let mount = mount_id(path);
    let (mut count, mut bytes, mut skipped) = (0u64, 0u64, 0u64);
    let mut pending = vec![path.to_owned()];
    let mut visited = 0;
    while let Some(p) = pending.pop() {
        visited += 1;
        if visited > 500000 {
            return Err("Too many entries".into());
        }
        let meta = p.symlink_metadata()?;
        if meta.dev() != dev && !(meta.is_file() && mount.is_some() && mount_id(&p) == mount) {
            skipped += 1;
        } else if meta.is_file() {
            count += 1;
            bytes = bytes.checked_add(meta.len()).ok_or("Size overflow")?;
        } else if meta.is_dir() {
            for item in fs::read_dir(p)? {
                if pending.len() >= 500000 {
                    return Err("Too many entries".into());
                }
                pending.push(item?.path());
            }
        } else {
            skipped += 1;
        }
    }
    Ok(serde_json::to_string(&(count, bytes, skipped))?)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn process_name_contains_spaces_and_parentheses() {
        let sample = "10 (two ) tasks) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21";
        assert_eq!(parse(sample), Some(("two ) tasks", 19, 23, 21)));
        assert_eq!(parse("1 (bad)"), None);
    }
}
