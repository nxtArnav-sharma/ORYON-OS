//! Pure planning and bounded local status reads. No secrets, writes or subprocesses.
mod content;
mod install;
mod ping;

use serde_json::{json, Value};

type Plan = std::result::Result<Value, &'static str>;

pub fn run(action: &str) -> crate::Result<()> {
    let request = crate::request(16 * 1024 * 1024)?;
    let response = match action {
        "profile" => profile(&request),
        "options" => options(&request),
        "moderate" => moderate(&request),
        "playit" => playit(&request["action"]),
        "players" => ping::players(&request["ports"]),
        "install" => install::plan(&request),
        "modrinth" => content::modrinth(&request),
        "curseforge" => content::curseforge(&request),
        _ => return Err("Unknown server operation".into()),
    };
    crate::send(
        &response
            .unwrap_or_else(|error| json!({"error":error}))
            .to_string(),
    )?;
    Ok(())
}

fn profile(q: &Value) -> Plan {
    let name = q["name"].as_str().unwrap_or_default();
    if !(1..=48).contains(&name.len())
        || !name.as_bytes()[0].is_ascii_alphanumeric()
        || !name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
    {
        return Err("Use 1–48 letters, digits, hyphens or underscores.");
    }
    let software = q["software"].as_str().unwrap_or_default();
    if !matches!(
        software,
        "Forge"
            | "NeoForge"
            | "Fabric"
            | "Quilt"
            | "CraftBukkit"
            | "Spigot"
            | "Paper"
            | "Purpur"
            | "Folia"
            | "Vanilla"
            | "Snapshots"
    ) {
        return Err("Unknown server software.");
    }
    let version = install::version(q)?;
    let port = q["port"].as_u64().unwrap_or_default();
    let ram = q["ram"].as_u64().unwrap_or_default();
    if !(1024..=65535).contains(&port) || !(512..=65536).contains(&ram) {
        return Err("Invalid port or RAM.");
    }
    if q["assigned"]
        .as_array()
        .ok_or("Missing port list.")?
        .contains(&q["port"])
    {
        return Err("Port already assigned.");
    }
    Ok(json!({
        "instance":{"software":software, "version":version, "ram":ram, "port":port},
        "properties":format!("server-port={port}\nonline-mode=true\nlevel-name=world\nmotd={name}\n")
    }))
}

// The Qt form supplies its schema and requested changes in display order.
// Unmanaged properties (in particular RCON passwords) stay in the caller.
fn options(q: &Value) -> Plan {
    let mut lines = Vec::new();
    for pair in q["changes"].as_array().ok_or("Invalid option.")? {
        let key = pair[0].as_str().ok_or("Invalid option.")?;
        let value = pair[1].as_str().ok_or("Invalid option.")?;
        let spec = q["schema"][key].as_array().ok_or("Invalid option.")?;
        if let [_, min, max] = spec.as_slice() {
            let number = value.parse::<u64>().map_err(|_| "Invalid number.")?;
            if !value.bytes().all(|b| b.is_ascii_digit())
                || number < min.as_u64().ok_or("Invalid number.")?
                || number > max.as_u64().ok_or("Invalid number.")?
            {
                return Err("Invalid number.");
            }
        } else if !spec.contains(&pair[1]) {
            return Err("Invalid option.");
        }
        lines.push(format!("{key}={value}"));
    }
    Ok(json!(lines))
}

fn moderate(q: &Value) -> Plan {
    let action = q["action"].as_str().unwrap_or_default();
    if !matches!(
        action,
        "kick" | "ban" | "pardon" | "op" | "deop" | "whitelist add" | "whitelist remove"
    ) {
        return Err("Unknown action.");
    }
    let player = q["player"].as_str().unwrap_or_default();
    if !(1..=16).contains(&player.len())
        || !player
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_')
    {
        return Err("Enter a valid Java player name.");
    }
    Ok(json!(format!("{action} {player}")))
}

fn playit(action: &Value) -> Plan {
    match action.as_str() {
        Some("daemon-reload") => Ok(json!(["daemon-reload"])),
        Some("start" | "stop" | "restart" | "enable" | "disable" | "is-active" | "is-enabled") => {
            Ok(json!([action, "oryon-playit.service"]))
        }
        _ => Err("Invalid operation."),
    }
}
