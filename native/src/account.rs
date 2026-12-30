//! One-shot account transition. Only the independently verified, root-staged
//! copy can run it. No login secrets, shell, user files or EFI access.
use crate::Result;
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::process::Command;

const DIR: &str = "/var/lib/oryon-rename";
const UNIT: &str = "/etc/systemd/system/oryon-rename.service";
const LINK: &str = "/etc/systemd/system/multi-user.target.wants/oryon-rename.service";

fn valid(name: &str) -> bool {
    (1..=31).contains(&name.len())
        && name.as_bytes()[0].is_ascii_lowercase()
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_' || b == b'-')
}

fn preflight(uid: u32, old: &str, new: &str) -> Result<()> {
    if !(1000..65534).contains(&uid) || !valid(old) || !valid(new) || old == new {
        return Err("Invalid login request".into());
    }
    for path in [
        "/etc/greetd/oryon-account.json",
        "/etc/systemd/system/display-manager.service",
        "/etc/systemd/system/greetd.service.d/80-oryon.conf",
        "/run/live/medium",
    ] {
        if Path::new(path).symlink_metadata().is_ok() {
            return Err("Use installed text login first".into());
        }
    }
    for name in [old, new] {
        for base in [
            "/var/lib/systemd/linger",
            "/var/spool/cron/crontabs",
            "/var/mail",
        ] {
            if Path::new(base).join(name).symlink_metadata().is_ok() {
                return Err("Check per-name system resources first".into());
            }
        }
    }
    let passwd = fs::read_to_string("/etc/passwd")?;
    let id = uid.to_string();
    let mut owners = passwd
        .lines()
        .filter(|l| l.split(':').nth(2) == Some(id.as_str()));
    let entry = owners.next().ok_or("Missing account")?;
    if owners.next().is_some() || !entry.starts_with(&format!("{old}:")) {
        return Err("Account changed".into());
    }
    let home = Path::new(entry.split(':').nth(5).ok_or("Missing home")?);
    let st = home.symlink_metadata()?;
    if home.parent() != Some(Path::new("/home")) || !st.is_dir() || st.uid() != uid {
        return Err("Unexpected home".into());
    }
    let shadow = fs::read_to_string("/etc/shadow")?;
    if !shadow.lines().any(|l| l.starts_with(&format!("{old}:$"))) {
        return Err("Locked account".into());
    }
    let groups = fs::read_to_string("/etc/group")?;
    if !groups.lines().any(|l| {
        l.starts_with("sudo:")
            && l.split(':')
                .nth(3)
                .is_some_and(|s| s.split(',').any(|x| x == old))
    }) {
        return Err("Local administrator required".into());
    }
    let target = Path::new("/home").join(new);
    if target != home && target.symlink_metadata().is_ok() {
        return Err("Existing directory for new login".into());
    }
    let status = Command::new("/usr/bin/getent")
        .args(["passwd", new])
        .output()?
        .status;
    if status.code() != Some(2) {
        return Err("Login exists or unavailable".into());
    }
    Ok(())
}

pub fn apply() -> Result<()> {
    let dir = Path::new(DIR);
    let meta = dir.symlink_metadata()?;
    let binary = dir.join("apply");
    if !meta.is_dir()
        || meta.uid() != 0
        || meta.mode() & 0o077 != 0
        || std::env::current_exe()? != binary
    {
        return Err("Expected the private installed helper".into());
    }
    let plan = fs::read_to_string(dir.join("plan"))?;
    let mut fields = plan.split_whitespace();
    let uid = fields.next().ok_or("Missing uid")?.parse()?;
    let old = fields.next().ok_or("Missing old login")?;
    let new = fields.next().ok_or("Missing new login")?;
    if fields.next().is_some() || fs::read_link(LINK)? != Path::new(UNIT) {
        return Err("Unexpected startup plan".into());
    }
    // Consume first. A failed check must not silently retry on a later boot.
    fs::remove_file(LINK)?;
    fs::remove_file(UNIT)?;
    fs::remove_file(dir.join("plan"))?;
    fs::remove_file(binary)?;
    fs::remove_dir(dir)?;
    preflight(uid, old, new)?;
    // Preserve the physical home and UID. Existing absolute service, keyring,
    // backup and server paths must keep working after the name changes.
    if !Command::new("/usr/sbin/usermod")
        .args(["--login", new, old])
        .status()?
        .success()
    {
        return Err("Login change failed. Check the account from a console.".into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    #[test]
    fn strict_names() {
        assert!(super::valid("astaroth"));
        for name in ["", "-l", "a b", "a:3", "ü", "ROOT", "1admin", "a/b", "a\nb"] {
            assert!(!super::valid(name));
        }
    }
}
