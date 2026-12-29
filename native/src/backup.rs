//! Preflight walks the same files as vault._files. No data is read or written.
//! The Python writer still checks paths, free space and hashes at point of use.
use crate::Result;
use std::{fs, path::Path};

pub fn estimate(root: &Path) -> Result<u64> {
    let mut total = 256u64 * 1024 * 1024;
    let mut count = 0;
    let mut pending = Vec::new();
    for name in [
        "game",
        "worlds",
        "instance.json",
        "modrinth.json",
        "java-args",
    ] {
        let path = root.join(name);
        match path.symlink_metadata() {
            Err(err) if err.kind() == std::io::ErrorKind::NotFound && name != "game" => continue,
            Err(err) => return Err(err.into()),
            Ok(meta) if matches!(name, "game" | "worlds") && !meta.is_dir() => {
                return Err("Expected game or world directory".into())
            }
            Ok(meta) if !matches!(name, "game" | "worlds") && !meta.is_file() => {
                return Err("Expected metadata file".into())
            }
            _ => pending.push(path),
        }
    }
    while let Some(path) = pending.pop() {
        let meta = path.symlink_metadata()?;
        if meta.is_dir() {
            for entry in fs::read_dir(path)? {
                let entry = entry?;
                if entry
                    .file_name()
                    .as_encoded_bytes()
                    .iter()
                    .any(|b| matches!(b, b':' | b'\\'))
                {
                    return Err("Unsupported name".into());
                }
                if pending.len() >= 150000 {
                    return Err("Too many entries".into());
                }
                pending.push(entry.path());
            }
        } else if meta.is_file() {
            count += 1;
            if count >= 150000 {
                return Err("Too many files".into());
            }
            total = total
                .checked_add(meta.len())
                .and_then(|s| s.checked_add(meta.len() / 100 + 1024))
                .ok_or("Backup size overflow")?;
        } else {
            return Err("Unsupported path".into());
        }
    }
    Ok(total)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn estimate_and_exclusions() {
        let dir = std::env::temp_dir().join(format!("oryon-{}-backup", std::process::id()));
        fs::create_dir(&dir).unwrap();
        fs::create_dir(dir.join("game")).unwrap();
        fs::write(dir.join("game/file"), [0; 100]).unwrap();
        fs::write(dir.join("instance.json"), b"{}").unwrap();
        fs::write(dir.join("console.log"), [0; 1000]).unwrap();
        assert_eq!(estimate(&dir).unwrap(), 256 * 1024 * 1024 + 2048 + 103);
        std::os::unix::fs::symlink(dir.join("instance.json"), dir.join("game/link")).unwrap();
        assert!(estimate(&dir).is_err());
        fs::remove_dir_all(dir).unwrap();
    }
}
