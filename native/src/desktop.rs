//! Local desktop index. Keep a single search worker while the panel is open.
use crate::{send, Result};
use serde_json::{json, Value};
use std::io::{self, BufRead, Read};

fn rank(entries: &[(String, String)], query: &str) -> Vec<usize> {
    let words: Vec<_> = query.split_whitespace().collect();
    let mut found = Vec::new();
    for (i, (title, aliases)) in entries.iter().enumerate() {
        if words
            .iter()
            .all(|word| title.contains(word) || aliases.contains(word))
        {
            let score = if title == query {
                0
            } else if title.starts_with(query) {
                1
            } else if words.iter().all(|w| title.contains(w)) {
                2
            } else {
                3
            };
            found.push((score, i));
        }
    }
    found.sort_unstable();
    found.into_iter().map(|(_, id)| id).collect()
}

fn read_frame(reader: &mut impl BufRead, limit: u64) -> Result<Option<Value>> {
    let mut line = String::new();
    if reader.take(limit + 1).read_line(&mut line)? == 0 {
        return Ok(None);
    }
    if line.len() as u64 > limit {
        return Err("Oversized desktop request".into());
    }
    Ok(Some(serde_json::from_str(&line)?))
}

fn version(s: &str) -> Option<[u64; 3]> {
    let mut parts = s.split('.');
    let mut out = [0; 3];
    for n in &mut out {
        let part = parts.next()?;
        if !part.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        *n = part.parse().ok()?;
    }
    parts.next().is_none().then_some(out)
}

fn release(req: &Value) -> Option<Value> {
    let item = &req["item"];
    let tag = item["tag_name"].as_str()?;
    let name = tag.strip_prefix('v').unwrap_or(tag);
    let new = version(name)?;
    if new <= version(req["running"].as_str()?)?
        || new <= version(req["active"].as_str()?)?
        || ["draft", "prerelease"]
            .iter()
            .any(|k| !item[*k].is_null() && item[*k] != false)
    {
        return None;
    }
    let assets = item["assets"].as_array()?;
    if ["oryon.pyz", "oryon.pyz.sig"]
        .iter()
        .any(|n| assets.iter().filter(|a| a["name"] == *n).count() != 1)
    {
        return None;
    }
    let body: String = item["body"]
        .as_str()
        .unwrap_or_default()
        .chars()
        .take(400)
        .collect();
    Some(json!([name, tag, body]))
}

pub fn run(action: &str) -> Result<()> {
    let mut input = io::stdin().lock();
    let data = read_frame(&mut input, 16 * 1024 * 1024)?.ok_or("Missing input")?;
    match action {
        "search" => {
            let entries: Vec<(String, String)> = serde_json::from_value(data)?;
            while let Some(query) = read_frame(&mut input, 16384)? {
                let ids = rank(&entries, query.as_str().ok_or("Expected query")?);
                send(&serde_json::to_string(&ids)?)?;
            }
        }
        "startup"=> {
            let stage=env!("CARGO_PKG_VERSION");
            let decision=if data["active"]!=stage || data["confirmed"]==stage { "ignore" }
                else if data["starting"]==format!("{stage} 2") && data["previous"].as_str().is_some_and(|p|p!=stage && (p=="system" || version(p).is_some())) {"restore"}
                else if data["starting"]==format!("{stage} 1") {"retry"}
                else {"begin"};
            send(&json!(decision).to_string())?;
        }
        "health"=>send(&json!({"version":env!("CARGO_PKG_VERSION"),"services":["desktop","activity","server","device","files","monitor"]}).to_string())?,
        "release" => send(&json!({"release":release(&data)}).to_string())?,
        _ => return Err("Unknown desktop command".into()),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn search_uses_stable_order_and_whole_query() {
        let rows = vec![
            ("night light".into(), "display".into()),
            ("display".into(), "light screen".into()),
            ("display port".into(), "".into()),
        ];
        assert_eq!(rank(&rows, "display"), vec![1, 2, 0]);
        assert_eq!(rank(&rows, "display night"), vec![0]);
        assert_eq!(rank(&rows, "display light"), vec![0, 1]);
    }
    #[test]
    fn upgrades_only() {
        let mut req = json!({"active":"0.9.9","running":"0.9.8","item":{"tag_name":"v0.10.0","assets":[{"name":"oryon.pyz"},{"name":"oryon.pyz.sig"}]}});
        assert_eq!(release(&req).unwrap()[0], "0.10.0");
        req["item"]["draft"] = json!(true);
        assert!(release(&req).is_none());
        req["item"]["draft"] = json!(false);
        req["active"] = json!("0.10.1");
        assert!(release(&req).is_none());
        assert!(version("1.+1.0").is_none());
    }
}
