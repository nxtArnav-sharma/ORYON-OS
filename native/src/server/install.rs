use super::Plan;
use serde_json::{json, Value};

pub(super) fn version(q: &Value) -> Result<&str, &'static str> {
    let v = q["version"].as_str().unwrap_or_default();
    if !(1..=48).contains(&v.len())
        || !v
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b))
        || matches!(v, "." | "..")
    {
        return Err("Enter a valid version.");
    }
    Ok(v)
}

fn digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn release(v: &str) -> bool {
    (2..=3).contains(&v.split('.').count()) && v.split('.').all(digits)
}

fn list(data: &Value) -> Result<&[Value], &'static str> {
    data.as_array()
        .map(Vec::as_slice)
        .ok_or("Invalid build metadata.")
}

pub(super) fn plan(q: &Value) -> Plan {
    let v = version(q)?;
    let kind = q["software"].as_str().unwrap_or_default();
    let data = &q["data"];
    match kind {
        "Vanilla" | "Snapshots" => {
            let channel = if kind == "Vanilla" {
                "release"
            } else {
                "snapshot"
            };
            let item = list(data)?
                .iter()
                .find(|i| i["id"] == v && i["type"] == channel)
                .ok_or("No matching Mojang version.")?;
            Ok(json!(item["url"]
                .as_str()
                .ok_or("Missing Mojang metadata.")?))
        }
        "Paper" | "Folia" => {
            let rows = list(data)?;
            let item = rows
                .iter()
                .find(|i| i["channel"] == "STABLE")
                .or_else(|| {
                    if q["experimental"] == true {
                        rows.iter().max_by_key(|i| i["id"].as_u64())
                    } else {
                        None
                    }
                })
                .ok_or(
                    "No stable build. You can allow experimental builds or supply a trusted JAR.",
                )?;
            let file = &item["downloads"]["server:default"];
            Ok(json!([
                file["url"].as_str().ok_or("Missing download.")?,
                "sha256",
                file["checksums"]["sha256"]
                    .as_str()
                    .ok_or("Missing checksum.")?
            ]))
        }
        "Purpur" => {
            let build = data["build"]
                .as_str()
                .map(str::to_owned)
                .or_else(|| data["build"].as_u64().map(|b| b.to_string()))
                .filter(|b| digits(b))
                .ok_or("Unknown Purpur build.")?;
            let hash = data["md5"].as_str().ok_or("Missing checksum.")?;
            Ok(json!([
                format!("https://api.purpurmc.org/v2/purpur/{v}/{build}/download"),
                "md5",
                hash
            ]))
        }
        "Fabric" => {
            let stable = |item: &Value| {
                item["version"]
                    .as_str()
                    .filter(|s| {
                        !s.is_empty()
                            && *s != "."
                            && *s != ".."
                            && s.bytes()
                                .all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b))
                    })
                    .map(str::to_owned)
                    .filter(|_| item["stable"] == true)
            };
            let loader = list(&data["loaders"])?
                .iter()
                .find_map(|i| stable(&i["loader"]))
                .ok_or("No stable Fabric loader.")?;
            let tool = list(&data["installers"])?
                .iter()
                .find_map(stable)
                .ok_or("No stable Fabric installer.")?;
            Ok(json!([
                format!(
                    "https://meta.fabricmc.net/v2/versions/loader/{v}/{loader}/{tool}/server/jar"
                ),
                null,
                null
            ]))
        }
        "Forge" => {
            let number = data
                .get(format!("{v}-recommended"))
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
                .or_else(|| data.get(format!("{v}-latest")).and_then(Value::as_str))
                .filter(|s| s.split('.').all(digits))
                .ok_or("Unknown Forge build.")?;
            let build = format!("{v}-{number}");
            Ok(json!([format!("https://maven.minecraftforge.net/net/minecraftforge/forge/{build}/forge-{build}-installer.jar"),"sha1"]))
        }
        "NeoForge" => {
            let parts: Vec<_> = v.split('.').collect();
            if !release(v) || parts.len() != 3 || parts[0] != "1" {
                return Err("Use a supported NeoForge 1.x.y release.");
            }
            let prefix = format!("{}.{}.", parts[1], parts[2]);
            let build = list(data)?
                .iter()
                .filter_map(Value::as_str)
                .filter_map(|s| {
                    let rest = s.strip_prefix(&prefix)?;
                    if !digits(rest) {
                        return None;
                    }
                    Some((rest.parse::<u64>().ok()?, s))
                })
                .max_by_key(|p| p.0)
                .ok_or("No stable NeoForge build for this version.")?
                .1;
            Ok(json!([format!("https://maven.neoforged.net/releases/net/neoforged/neoforge/{build}/neoforge-{build}-installer.jar"),"sha256"]))
        }
        "Quilt" | "CraftBukkit" | "Spigot" => {
            if !release(v) {
                return Err("Select a release version.");
            }
            if kind == "Quilt" {
                return Ok(json!(["install", "server", v, "--download-server"]));
            }
            Ok(json!([
                "--rev",
                v,
                "--compile",
                kind.to_ascii_uppercase(),
                "--nogui"
            ]))
        }
        _ => Err("Unknown server software."),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_unrequested_experiments() {
        let mut q = json!({"software":"Folia","version":"1.21.4","data":[{"channel":"ALPHA","id":10,"downloads":{"server:default":{"url":"https://example.org", "checksums":{"sha256":"abc"}}}}]});
        assert!(plan(&q).is_err());
        q["experimental"] = json!(true);
        assert_eq!(plan(&q).unwrap()[1], "sha256");
        q["software"] = json!("CraftBukkit");
        assert_eq!(plan(&q).unwrap()[3], "CRAFTBUKKIT");
        q["version"] = json!("../test");
        assert!(plan(&q).is_err());
    }
}
