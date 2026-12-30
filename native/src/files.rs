//! Unprivileged browsing, archive checks and copying into a private staging folder.
use crate::Result;
use serde_json::{json, Value};
use std::fs;
use std::path::Path;

const MAX_WORLD_FILES: usize = 150_000;
const INVALID_WORLD: &str = "Expected a single world with a nonempty level.dat.";

pub fn run(action: &str) -> crate::Result<()> {
    let input = crate::request(16 * 1024 * 1024)?;
    let result = match action {
        "search" => search(&input),
        "stage-copy" => stage_copy(&input),
        "inspect" => inspect(&input),
        "backup" | "restore" => world(&input, action == "restore"),
        "archive" => archive(&input),
        "volumes" => volumes(&input),
        _ => return Err("Unknown Files action".into()),
    };
    // Return a policy rejection as a valid reply. It must never trigger a retry.
    let value = result.unwrap_or_else(|err| json!({"error":err.to_string()}));
    crate::send(&value.to_string())?;
    Ok(())
}

fn sd_device(name: &str, partition: bool) -> bool {
    let Some(tail) = name.strip_prefix("/dev/sd") else {
        return false;
    };
    let letters = if partition {
        tail.trim_end_matches(|c: char| c.is_ascii_digit())
    } else {
        tail
    };
    !letters.is_empty() && letters.bytes().all(|b| b.is_ascii_lowercase())
}

fn children(disk: &Value) -> &[Value] {
    disk["children"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default()
}

fn mounts(part: &Value) -> impl Iterator<Item = &str> {
    part["mountpoints"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|s| !s.is_empty())
}

/// Classify an lsblk snapshot. Ejection requires an idle *entire* USB disk.
fn volumes(input: &Value) -> Result<Value> {
    let mut rows = Vec::new();
    for disk in input["blockdevices"]
        .as_array()
        .ok_or("Missing block devices.")?
    {
        if (disk["tran"] != "usb" && disk["usb_path"] != true) || disk["type"] != "disk" {
            continue;
        }
        let disk_name = disk["name"].as_str().unwrap_or_default();
        let idle = |part: &Value| part["fstype"] != "swap" && mounts(part).next().is_none();
        let eject = if sd_device(disk_name, false)
            && idle(disk)
            && children(disk)
                .iter()
                .all(|p| children(p).is_empty() && idle(p))
        {
            disk_name
        } else {
            ""
        };
        let parts = if children(disk).is_empty() {
            std::slice::from_ref(disk)
        } else {
            children(disk)
        };
        for part in parts {
            let device = part["name"].as_str().unwrap_or_default();
            let uuid = part["uuid"].as_str().unwrap_or_default();
            if matches!(
                part["parttype"].as_str(),
                Some("c12a7328-f81f-11d2-ba4b-00a0c93ec93b" | "0xef")
            ) {
                continue;
            }
            let mut points = mounts(part);
            let mount = points.next().unwrap_or_default();
            if !sd_device(device, true)
                || uuid.is_empty()
                || !children(part).is_empty()
                || !matches!(
                    part["fstype"].as_str(),
                    Some("exfat" | "vfat" | "ntfs" | "ext4" | "ext3" | "ext2" | "btrfs" | "xfs")
                )
                || points.next().is_some()
                || (!mount.is_empty()
                    && !mount.starts_with("/media/")
                    && !mount.starts_with("/run/media/"))
            {
                continue;
            }
            let label = part["label"]
                .as_str()
                .filter(|name| !name.is_empty())
                .unwrap_or(&device[5..]);
            rows.push(json!([device, uuid, label, mount, eject]));
        }
    }
    Ok(json!({"volumes":rows}))
}

fn root(input: &Value) -> Result<&Path> {
    let path = Path::new(input["root"].as_str().ok_or("Expected folder")?);
    if !path.is_absolute() || !path.symlink_metadata()?.is_dir() {
        return Err("Choose an ordinary local folder.".into());
    }
    Ok(path)
}

// Plain terms are substrings. A star switches to whole-name wildcard matching.
fn name_matches(name: &str, query: &str) -> bool {
    let Some((first, rest)) = query.split_once('*') else {
        return name.contains(query);
    };
    let Some(mut tail) = name.strip_prefix(first) else {
        return false;
    };
    let mut parts = rest.split('*');
    let last = parts.next_back().unwrap_or("");
    for part in parts {
        let Some((_, next)) = tail.split_once(part) else {
            return false;
        };
        tail = next;
    }
    tail.ends_with(last)
}

fn search(input: &Value) -> Result<Value> {
    let root = root(input)?;
    let query = input["query"]
        .as_str()
        .ok_or("Expected search text")?
        .trim()
        .to_lowercase();
    if query.is_empty() || query.chars().count() > 256 {
        return Err("Enter a name of up to 256 characters.".into());
    }
    let hidden = input["hidden"].as_bool().unwrap_or(false);
    #[cfg(unix)]
    use std::os::unix::fs::MetadataExt;
    #[cfg(unix)]
    let device = root.symlink_metadata()?.dev();
    let mut pending = vec![(root.to_owned(), 0)];
    let mut matches = Vec::new();
    let (mut scanned, mut skipped, mut limited) = (0, 0, false);
    'scan: while let Some((folder, depth)) = pending.pop() {
        let Ok(entries) = fs::read_dir(&folder) else {
            skipped += 1;
            continue;
        };
        for entry in entries {
            if scanned == 50_000 || matches.len() == 200 {
                limited = true;
                break 'scan;
            }
            scanned += 1;
            let Ok(entry) = entry else {
                skipped += 1;
                continue;
            };
            let Ok(name) = entry.file_name().into_string() else {
                skipped += 1;
                continue;
            };
            if !hidden && name.starts_with('.') {
                continue;
            }
            let Ok(meta) = entry.metadata() else {
                skipped += 1;
                continue;
            };
            if !meta.is_dir() && !meta.is_file() || name.chars().any(char::is_control) {
                skipped += 1;
                continue;
            }
            #[cfg(unix)]
            if meta.is_dir() && meta.dev() != device {
                skipped += 1;
                continue;
            }
            let path = entry.path();
            if name_matches(&name.to_lowercase(), &query) {
                matches.push(path.strip_prefix(root)?.to_owned());
            }
            if meta.is_dir() {
                if depth < 31 {
                    pending.push((path, depth + 1));
                } else {
                    limited = true;
                }
            }
        }
    }
    matches.sort();
    Ok(json!({"paths":matches, "scanned":scanned, "skipped":skipped, "limited":limited}))
}

/// A world backup must be complete. Never silently skip an unreadable entry.
fn world(input: &Value, restoring: bool) -> Result<Value> {
    let root = root(input)?;
    let mut pending = vec![root.to_owned()];
    let mut files = Vec::new();
    let mut count = 0;
    let mut required = 256u64 * 1024 * 1024;
    let mut level = None;
    while let Some(folder) = pending.pop() {
        for entry in fs::read_dir(folder)? {
            let entry = entry?;
            let meta = entry.metadata()?;
            let path = entry.path();
            let relative = path.strip_prefix(root)?;
            let key = relative.to_str().ok_or("Invalid world filename.")?;
            if key.contains(':') || (cfg!(unix) && key.contains('\\')) {
                return Err("Unsupported world filename.".into());
            }
            if meta.is_dir() {
                if pending.len() >= MAX_WORLD_FILES {
                    return Err("Too many folders.".into());
                }
                pending.push(path);
                continue;
            }
            if !meta.is_file() {
                return Err("World contains a link or special file.".into());
            }
            count += 1;
            if count > MAX_WORLD_FILES {
                return Err("Too many world files.".into());
            }
            if restoring {
                if entry.file_name() == "level.dat" && meta.len() != 0 {
                    if level.is_some() {
                        return Err(INVALID_WORLD.into());
                    }
                    level = Some(relative.to_owned());
                }
            } else {
                required = required
                    .checked_add(meta.len())
                    .and_then(|n| n.checked_add(meta.len() / 100 + 1024))
                    .ok_or("Backup size overflow.")?;
                files.push((relative.to_owned(), meta.len()));
            }
        }
    }
    if restoring {
        return Ok(json!({"level":level.ok_or(INVALID_WORLD)?}));
    }
    files.sort_unstable();
    Ok(json!({"files":files,"required":required}))
}

/// Validate the entire ZIP directory before the first file is written.
fn archive(input: &Value) -> Result<Value> {
    let general = input["general"]
        .as_bool()
        .ok_or("Expected archive policy.")?;
    let rows = input["files"].as_array().ok_or("Missing archive index.")?;
    let limit = input["limit"].as_u64().ok_or("Invalid expansion limit.")?;
    let max = if general { 50_000 } else { MAX_WORLD_FILES };
    if rows.is_empty() || rows.len() > max {
        return Err("Invalid archive file count.".into());
    }
    let mut names = Vec::with_capacity(rows.len());
    let mut bytes = 0u64;
    for row in rows {
        let key = row[0].as_str().ok_or("Expected member name.")?;
        if key.starts_with('/')
            || key.contains(['\\', ':', '\0'])
            || key.split('/').any(|p| p == "..")
        {
            return Err("Unsafe archive path.".into());
        }
        let name = Path::new(key);
        let depth = name
            .components()
            .filter(|p| matches!(p, std::path::Component::Normal(_)))
            .count();
        if depth == 0
            || (general
                && (depth > 32 || key.chars().count() > 1024 || key.chars().any(char::is_control)))
        {
            return Err("Unsafe archive path.".into());
        }
        names.push(name.strip_prefix(".").unwrap_or(name));
        let size = row[1].as_u64().ok_or("Expected member size.")?;
        bytes = bytes
            .checked_add(size)
            .filter(|&n| n <= limit)
            .ok_or("Archive exceeds the space or expansion limit.")?;
    }
    // Component ordering keeps descendants adjacent, even with neighbors like
    // "world.dat". Avoid constructing all ancestors of deeply nested names.
    names.sort_unstable();
    for pair in names.windows(2) {
        if pair[0] == pair[1] {
            return Err("Duplicate archive name.".into());
        }
        if pair[1].starts_with(pair[0]) {
            return Err("A file conflicts with an archive folder.".into());
        }
    }
    Ok(json!({"count":rows.len(),"bytes":bytes}))
}

/// Plan the restore from relative archive names only. Never extract on inspection.
fn inspect(input: &Value) -> Result<Value> {
    let summary = archive(input)?;
    let entries = input["files"].as_array().ok_or("Missing archive members")?;
    let mut levels = Vec::new();
    let mut full = false;
    let mut split = false;
    for entry in entries {
        let name = entry[0].as_str().ok_or("Invalid entry")?;
        let path = Path::new(name);
        if name == "oryon-backup.json" {
            full = true;
        }
        if path.file_name().is_some_and(|s| s == "level.dat") && entry[1].as_u64().unwrap_or(0) > 0
        {
            levels.push(name);
        }
        split |= path.components().any(|c| {
            matches!(
                c.as_os_str().to_str(),
                Some("world_nether" | "world_the_end")
            )
        });
    }
    if !full && (levels.len() != 1 || split) {
        return Err(if levels.is_empty() {
            "No Java world found. Choose an archive containing level.dat."
        } else {
            "Multiple worlds or split dimensions. Choose a single world or an ORYON full backup."
        }
        .into());
    }
    Ok(json!({"full":full, "level":levels.first(), "bytes":summary["bytes"]}))
}

/// Copy only new regular files. Publication and cleanup are handled by the caller.
fn stage_copy(input: &Value) -> Result<Value> {
    use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
    let stage = root(input)?;
    let info = stage.symlink_metadata()?;
    if info.uid() != unsafe { libc::geteuid() } || stage.read_dir()?.next().is_some() {
        return Err("Expected a private empty staging folder.".into());
    }
    let sources = input["sources"].as_array().ok_or("Missing selection")?;
    if sources.is_empty() || sources.len() > 4096 {
        return Err("Select 1 to 4096 items.".into());
    }
    let mut pending = Vec::new();
    for item in sources {
        let source = Path::new(item.as_str().ok_or("Expected source path")?);
        let name = source.file_name().ok_or("Select a file or folder.")?;
        if !source.is_absolute() || stage.starts_with(source.canonicalize()?) {
            return Err("Cannot copy into the source.".into());
        }
        pending.push((
            source.to_owned(),
            stage.join(name),
            source.symlink_metadata()?.dev(),
        ));
    }
    let mut files = 0u64;
    let mut dirs = std::collections::HashSet::new();
    let mut bytes = 0u64;
    while let Some((src, dst, dev)) = pending.pop() {
        let initial = src.symlink_metadata()?;
        if initial.dev() != dev {
            return Err("Copy mounted folders separately.".into());
        }
        if initial.is_dir() {
            if !dirs.insert((initial.dev(), initial.ino())) {
                return Err("Repeated or recursive folder.".into());
            }
            fs::create_dir(&dst)?;
            for entry in src.read_dir()? {
                let entry = entry?;
                pending.push((entry.path(), dst.join(entry.file_name()), dev));
            }
        } else if initial.is_file() {
            let mut from = fs::File::options()
                .read(true)
                .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
                .open(&src)?;
            let actual = from.metadata()?;
            if !actual.is_file() || actual.ino() != initial.ino() || actual.dev() != dev {
                return Err("Source changed.".into());
            }
            let mut to = fs::File::options()
                .create_new(true)
                .write(true)
                .mode(initial.mode() & 0o777)
                .open(&dst)?;
            let size = std::io::copy(&mut from, &mut to)?;
            if size != actual.len() || from.metadata()?.modified()? != actual.modified()? {
                return Err("Source changed during copy.".into());
            }
            to.set_modified(actual.modified()?)?;
            files += 1;
            bytes += size;
        } else {
            return Err("Cannot copy links or special files.".into());
        }
    }
    Ok(json!({"files":files,"bytes":bytes}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn archive_conflicts_and_limits() {
        let mut input = json!({"files":[["a",1],["b",2]],"general":true,"limit":3});
        assert_eq!(archive(&input).unwrap(), json!({"count":2,"bytes":3}));
        for bad in ["../b", "/b", "C:/b", "x\\b", "a", "./a", "a/b"] {
            input["files"][1][0] = json!(bad);
            assert!(archive(&input).is_err(), "{bad}");
        }
        input["files"][1] = json!(["ok", u64::MAX]);
        assert!(archive(&input).is_err());
    }

    #[test]
    fn staged_folder_copy() {
        let base = std::env::temp_dir().join(format!("oryon-copy-{}", std::process::id()));
        fs::create_dir(&base).unwrap();
        let stage = base.join("stage");
        let src = base.join("world");
        fs::create_dir(&stage).unwrap();
        fs::create_dir(&src).unwrap();
        fs::write(src.join("level.dat"), b"data").unwrap();
        assert!(stage_copy(&json!({"root":stage,"sources":[base]})).is_err());
        let req = json!({"root":stage,"sources":[src]});
        assert_eq!(stage_copy(&req).unwrap(), json!({"files":1,"bytes":4}));
        assert_eq!(fs::read(stage.join("world/level.dat")).unwrap(), b"data");
        assert!(stage_copy(&req).is_err());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn wildcard_search() {
        assert!(name_matches("level.dat", "*.dat"));
        assert!(name_matches("a日_b.txt", "a*_*.*"));
        assert!(name_matches("image.png", "**"));
        assert!(!name_matches("abc", "ab*bc"));
        assert!(!name_matches("img.png.bak", "*.png"));
        assert!(name_matches("img.png", "mg"));
    }

    #[test]
    fn discover_and_measure() {
        let dir = std::env::temp_dir().join(format!("oryon-{}-files", std::process::id()));
        fs::create_dir(&dir).unwrap();
        fs::create_dir(dir.join("world")).unwrap();
        let level = Path::new("world").join("level.dat");
        fs::write(dir.join(&level), b"data").unwrap();
        fs::write(dir.join(".level"), b"").unwrap();
        let input = json!({"root":dir,"query":"LeVeL"});
        assert_eq!(search(&input).unwrap()["paths"], json!([level]));
        assert_eq!(world(&input, true).unwrap()["level"], json!(level));
        assert_eq!(
            world(&input, false).unwrap()["required"],
            256 * 1024 * 1024 + 2048 + 4
        );
        fs::write(dir.join("level.dat"), b"x").unwrap();
        assert!(world(&input, true).is_err());
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(&dir, dir.join("level-link")).unwrap();
            assert!(world(&input, false).is_err());
            assert_eq!(search(&input).unwrap()["skipped"], 1);
        }
        fs::remove_dir_all(dir).unwrap();
    }
}
