//! Read-only hardware and session decisions. No commands, passwords, raw input
//! devices or caller-selected paths. The session owns authorization and writes.
use crate::Result;
use serde_json::{json, Value};
use std::net::Ipv4Addr;
use std::path::Path;

fn backlight(root: &Path, delta: i64) -> Result<Value> {
    let mut devices = std::fs::read_dir(root)?
        .flatten()
        .filter_map(|entry| entry.file_name().into_string().ok())
        .collect::<Vec<_>>();
    devices.sort_by_key(|name| (name.starts_with("acpi_video"), name.clone()));
    for name in devices {
        let read = |key: &str| {
            std::fs::read_to_string(root.join(&name).join(key))
                .ok()?
                .trim()
                .parse::<u32>()
                .ok()
                .map(f64::from)
        };
        let (Some(max), Some(mut level)) = (read("max_brightness"), read("brightness")) else {
            continue;
        };
        if max < 1.0 || level > max {
            continue;
        }
        if delta != 0 {
            let step = (delta.unsigned_abs() as f64 * max / 100.)
                .round_ties_even()
                .max(1.);
            let floor = (max * 0.05).round_ties_even().max(1.);
            level = (level + delta.signum() as f64 * step).clamp(floor, max);
        }
        return Ok(json!([
            name,
            level as u32,
            (level * 100. / max).round_ties_even() as u32
        ]));
    }
    Ok(json!([]))
}

fn battery(data: &Value) -> Value {
    // Never divide charge by power or energy by current. Each pair shares
    // its unit prefix, so the quotient is always in hours.
    let read = |k: &str| data[k].as_str()?.parse::<u64>().ok().filter(|n| *n > 0);
    let health = ["energy_full", "charge_full"].into_iter().find_map(|k| {
        let percent = read(k)? as f64 * 100. / read(&format!("{k}_design"))? as f64;
        Some(percent.round_ties_even() as u64)
    });
    let minutes = [("energy_now", "power_now"), ("charge_now", "current_now")]
        .into_iter()
        .find_map(|(remaining, draw)| {
            if data["status"] != "Discharging" {
                return None;
            }
            let mins =
                (read(remaining)? as f64 * 60. / read(draw)? as f64).round_ties_even() as u64;
            (1..=1440).contains(&mins).then_some(mins)
        });
    json!([health, minutes])
}

fn level(data: &str) -> Value {
    let percent = data.split('[').skip(1).find_map(|s| {
        let (n, _) = s.split_once("%]")?;
        if n.len() > 3 || !n.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        n.parse::<u8>().ok().filter(|n| *n <= 100)
    });
    json!([percent, data.contains("[off]")])
}

fn swipe(data: &Value) -> Result<Value> {
    let (n, x, y, limit): (u8, f64, f64, u16) = serde_json::from_value(data.clone())?;
    let major = x.abs().max(y.abs());
    if !matches!(n, 3 | 4)
        || limit == 0
        || major < f64::from(limit)
        || x.abs().min(y.abs()) * 1.4 > major
    {
        return Ok(json!(""));
    }
    let dir = if x.abs() > y.abs() {
        if x < 0. {
            "left"
        } else {
            "right"
        }
    } else if y < 0. {
        "up"
    } else {
        "down"
    };
    Ok(json!(format!("{n}-{dir}")))
}

fn radios(data: &Value) -> Result<Value> {
    let (devices, radio, bluetooth): (String, String, String) =
        serde_json::from_value(data.clone())?;
    let mut wifi = None;
    let mut detail = if devices.is_empty() {
        "Unavailable"
    } else {
        "No adapter"
    };
    for line in devices.lines().filter_map(|s| s.strip_prefix("wifi:")) {
        match radio.trim() {
            "enabled" => {
                wifi = Some(true);
                detail = "Not connected";
                if let Some(name) = line.strip_prefix("connected:") {
                    detail = if name.is_empty() { "Connected" } else { name };
                    break;
                }
            }
            "disabled" => {
                wifi = Some(false);
                detail = "Off";
            }
            _ => detail = "Unavailable",
        }
    }
    let bt =
        bluetooth
            .lines()
            .find_map(|line| match line.trim().strip_prefix("Powered:")?.trim() {
                "yes" => Some(true),
                "no" => Some(false),
                _ => None,
            });
    Ok(json!([wifi, detail, bt]))
}

fn network(data: &Value) -> Result<Value> {
    let (devices, addresses): (String, String) = serde_json::from_value(data.clone())?;
    let mut active = Vec::new();
    let mut wifi = false;
    for line in devices.lines() {
        let fields = line.split(':').collect::<Vec<_>>();
        if fields.len() == 3 && fields[1] != "loopback" {
            wifi |= fields[1] == "wifi";
            active.push(fields.join("    ·    "));
        }
    }
    let ips = addresses
        .lines()
        .filter_map(|line| {
            line.split('/')
                .next()?
                .parse::<Ipv4Addr>()
                .ok()
                .filter(|ip| !ip.is_loopback())
        })
        .collect::<Vec<_>>();
    Ok(json!([active, ips, wifi]))
}

fn wifi_scan(text: &str) -> Value {
    let mut rows = Vec::new();
    for line in text.lines() {
        // Only split the fixed prefix. SSIDs can contain colons and are
        // display text only. Connections always use the six-octet BSSID.
        let fields = line.splitn(10, ':').collect::<Vec<_>>();
        if fields.len() != 10
            || !matches!(fields[0], "" | "*")
            || fields[9].is_empty()
            || fields[1].len() > 3
            || !fields[1].bytes().all(|b| b.is_ascii_digit())
            || line.contains(char::is_control)
            || !fields[2..8]
                .iter()
                .all(|s| s.len() == 2 && s.bytes().all(|c| c.is_ascii_hexdigit()))
        {
            continue;
        }
        let Ok(strength @ 0..=100) = fields[1].parse::<u8>() else {
            continue;
        };
        let security = if fields[8].is_empty() {
            "Open"
        } else {
            fields[8]
        };
        rows.push((
            fields[0] == "*",
            strength,
            fields[9],
            security,
            fields[2..8].join(":"),
        ));
    }
    rows.sort_unstable_by(|a, b| b.cmp(a));
    json!(rows)
}

fn power(data: &Value) -> Result<Value> {
    // Only modes, inhibitor targets and numeric IDs cross this boundary.
    // Return an index so the caller can show the original name and reason.
    let blockers = data["inhibitors"].as_array().ok_or("Missing inhibitors")?;
    for (index, row) in blockers.iter().enumerate() {
        let target = row[0].as_str().ok_or("Invalid inhibitor")?;
        let mode = row[1].as_str().ok_or("Invalid inhibitor")?;
        if mode.starts_with("block") && target.split(':').any(|s| s == "shutdown") {
            return Ok(json!(["inhibitor", index]));
        }
    }
    let uid = data["uid"].as_u64().ok_or("Invalid user")?;
    for (index, session) in data["sessions"]
        .as_array()
        .ok_or("Missing sessions")?
        .iter()
        .enumerate()
    {
        if session.as_u64().ok_or("Invalid session")? != uid {
            return Ok(json!(["session", index]));
        }
    }
    Ok(json!(["clear", 0]))
}

fn evaluate(action: &str, data: &Value) -> Result<Value> {
    match action {
        "backlight" => backlight(
            Path::new("/sys/class/backlight"),
            data.as_i64().ok_or("Invalid step")?,
        ),
        "battery" => Ok(battery(data)),
        "level" => Ok(level(data.as_str().ok_or("Missing ALSA output")?)),
        "swipe" => swipe(data),
        "radios" => radios(data),
        "network" => network(data),
        "wifi-scan" => Ok(wifi_scan(data.as_str().ok_or("Missing networks")?)),
        "power" => power(data),
        _ => Err("Unknown device operation".into()),
    }
}

pub fn run(action: &str) -> crate::Result<()> {
    let reply = evaluate(action, &crate::request(16 * 1024 * 1024)?)?;
    crate::send(&reply.to_string())?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backlight_priority_and_limits() {
        let dir = std::env::temp_dir().join(format!("oryon-{}-panel", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        for name in ["acpi_video0", "intel_backlight"] {
            let device = dir.join(name);
            std::fs::create_dir(&device).unwrap();
            std::fs::write(device.join("max_brightness"), "1200\n").unwrap();
            std::fs::write(device.join("brightness"), "30\n").unwrap();
        }
        assert_eq!(
            backlight(&dir, 0).unwrap(),
            json!(["intel_backlight", 30, 2])
        );
        assert_eq!(
            backlight(&dir, -5).unwrap(),
            json!(["intel_backlight", 60, 5])
        );
        assert_eq!(
            backlight(&dir, 100).unwrap(),
            json!(["intel_backlight", 1200, 100])
        );
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn compatible_sensor_units_only() {
        let mut sample = json!({"status":"Discharging", "energy_now":"24", "current_now":"8",
            "charge_full":"87", "charge_full_design":"100"});
        assert_eq!(battery(&sample), json!([87, null]));
        sample["power_now"] = json!("16");
        assert_eq!(battery(&sample), json!([87, 90]));
        sample["status"] = json!("Charging");
        assert_eq!(battery(&sample), json!([87, null]));
        assert_eq!(level("Left [45%] [off]"), json!([45, true]));
    }

    #[test]
    fn gestures_and_radios() {
        assert_eq!(swipe(&json!([3, 8, -80, 80])).unwrap(), "3-up");
        assert_eq!(swipe(&json!([4, 95, -90, 80])).unwrap(), "");
        assert_eq!(
            radios(&json!([
                "wifi:connected:Home:5G",
                "enabled",
                " Powered: no"
            ]))
            .unwrap(),
            json!([true, "Home:5G", false])
        );
        assert_eq!(
            network(&json!([
                "wlan0:wifi:connected",
                "127.0.0.1/8\n192.0.2.4/24"
            ]))
            .unwrap(),
            json!([
                ["wlan0    ·    wifi    ·    connected"],
                ["192.0.2.4"],
                true
            ])
        );
        assert_eq!(wifi_scan(":90:aa:bb:cc:dd:ee:ff::Home:5G\n*:110:aa:bb:cc:dd:ee:ff::Bad\n:88:xx:bb:cc:dd:ee:ff::Bad"),json!([[false,90,"Home:5G","Open","aa:bb:cc:dd:ee:ff"]]));
    }

    #[test]
    fn shutdown_guards() {
        let mut state = json!({"uid":1000, "sessions":[1000,1002],
            "inhibitors":[["shutdown","delay"],["sleep:shutdown","block-weak"]]});
        assert_eq!(power(&state).unwrap(), json!(["inhibitor", 1]));
        state["inhibitors"] = json!([]);
        assert_eq!(power(&state).unwrap(), json!(["session", 1]));
        state["sessions"] = json!([1000]);
        assert_eq!(power(&state).unwrap(), json!(["clear", 0]));
        state["sessions"] = json!([null]);
        assert!(power(&state).is_err());
    }
}
