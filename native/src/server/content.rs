use super::Plan;
use serde_json::{json, Value};

fn includes(row: &Value, field: &str, value: &Value) -> bool {
    row[field].as_array().is_some_and(|a| a.contains(value))
}

// Return indices, never an arbitrary download URL. The caller retains the API
// responses and checks origin, distribution permissions, paths and digests.
pub(super) fn modrinth(q: &Value) -> Plan {
    let pinned = q["version"].is_string();
    let (idx, row) = q["rows"]
        .as_array()
        .ok_or("Invalid Modrinth metadata.")?
        .iter()
        .enumerate()
        .find(|(_, r)| {
            (if pinned {
                r["id"] == q["version"]
            } else {
                r["version_type"] == "release"
            }) && (q["project"].is_null() || r["project_id"] == q["project"])
                && includes(r, "game_versions", &q["game"])
                && includes(r, "loaders", &q["loader"])
        })
        .ok_or("No compatible release.")?;
    let files = row["files"]
        .as_array()
        .filter(|a| !a.is_empty())
        .ok_or("No provider file.")?;
    let primary = files
        .iter()
        .position(|f| f["primary"] == true)
        .unwrap_or_default();
    let mut required = vec![];
    let mut conflicts = vec![];
    for dep in row["dependencies"]
        .as_array()
        .ok_or("Missing dependencies.")?
    {
        let project = &dep["project_id"];
        let version = &dep["version_id"];
        match dep["dependency_type"].as_str() {
            Some("required") => {
                if ![project, version]
                    .iter()
                    .any(|v| v.as_str().is_some_and(|s| !s.is_empty()))
                {
                    return Err("Manual dependency required.");
                }
                required.push((project, version));
            }
            Some("incompatible") => conflicts.push(project),
            _ => (),
        }
    }
    Ok(json!({"row":idx,"file":primary,"required":required,"conflicts":conflicts}))
}

pub(super) fn curseforge(q: &Value) -> Plan {
    let (idx, row) = q["rows"]
        .as_array()
        .ok_or("Invalid CurseForge metadata.")?
        .iter()
        .enumerate()
        .find(|(_, r)| {
            r["isAvailable"] == true
                && r["releaseType"] == 1
                && includes(r, "gameVersions", &q["game"])
        })
        .ok_or("No compatible release.")?;
    let digest = row["hashes"]
        .as_array()
        .and_then(|a| a.iter().find(|h| h["algo"] == 1))
        .and_then(|h| h["value"].as_str())
        .filter(|s| s.len() == 40 && s.bytes().all(|b| b.is_ascii_hexdigit()))
        .ok_or("No provider checksum.")?;
    let mut required = vec![];
    let mut conflicts = vec![];
    for dep in row["dependencies"]
        .as_array()
        .ok_or("Missing dependencies.")?
    {
        let target = match dep["relationType"].as_u64() {
            Some(3) => &mut required,
            Some(5) => &mut conflicts,
            _ => continue,
        };
        let id = dep["modId"].as_u64().ok_or("Invalid dependency.")?;
        target.push(format!("cf-{id}"));
    }
    Ok(json!({"row":idx,"sha1":digest,"required":required,"conflicts":conflicts}))
}
