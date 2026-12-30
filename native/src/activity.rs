//! Bounded notification plans. Only known event identifiers, profile names,
//! release numbers, timestamps and repeat counts belong in activity history.
use crate::Result;
use serde_json::{json, Value};

const LIMIT: usize = 40;
const END: u64 = 4_102_444_800;

fn subject(kind: &str, name: &str) -> bool {
    if name.len() > 48 {
        return false;
    }
    match kind {
        "heat" | "guard" | "disk" | "battery" => name.is_empty(),
        "update" => {
            name.split('.').count() == 3
                && name
                    .split('.')
                    .all(|part| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit()))
        }
        "backup" | "backup-error" | "restore" | "restore-error" | "crash" => {
            name.as_bytes()
                .first()
                .is_some_and(u8::is_ascii_alphanumeric)
                && name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
        }
        _ => false,
    }
}

fn valid(row: &Value) -> bool {
    row.as_array().is_some_and(|r| r.len() == 4)
        && row[0]
            .as_str()
            .zip(row[1].as_str())
            .is_some_and(|(k, s)| subject(k, s))
        && row[2].as_u64().is_some_and(|t| (1..END).contains(&t))
        && row[3].as_u64().is_some_and(|n| (1..=999).contains(&n))
}

fn merge(mut rows: Vec<Value>, event: &Value) -> Result<Value> {
    if !valid(event) || event[3] != 1 {
        return Err("Invalid notification".into());
    }
    let mut next = event.clone();
    if let Some(index) = rows
        .iter()
        .position(|r| r[0] == event[0] && r[1] == event[1])
    {
        let age = event[2].as_u64().unwrap() as i64 - rows[index][2].as_u64().unwrap() as i64;
        if event[0] == "update"
            || ((event[0] == "battery" || event[0] == "disk") && (0..3600).contains(&age))
        {
            return Ok(json!("skip"));
        }
        if (0..600).contains(&age) {
            let old = rows.remove(index);
            next[3] = json!((old[3].as_u64().unwrap() + 1).min(999));
        }
    }
    rows.insert(0, next);
    rows.truncate(LIMIT);
    Ok(Value::Array(rows))
}

fn evaluate(action: &str, data: &Value) -> Result<Value> {
    let rows: Vec<_> = data["rows"]
        .as_array()
        .ok_or("Missing history")?
        .iter()
        .take(LIMIT)
        .filter(|r| valid(r))
        .cloned()
        .collect();
    match action {
        "merge" => merge(rows, &data["event"]),
        "view" => {
            let mut groups = json!({"All":[], "Critical":[], "Servers":[], "System":[]});
            for (i, row) in rows.iter().enumerate() {
                let kind = row[0].as_str().unwrap();
                let group = match kind {
                    "backup" | "backup-error" | "restore" | "restore-error" | "crash" => "Servers",
                    _ => "System",
                };
                groups["All"].as_array_mut().unwrap().push(json!(i));
                groups[group].as_array_mut().unwrap().push(json!(i));
                if !matches!(kind, "backup" | "restore" | "update") {
                    groups["Critical"].as_array_mut().unwrap().push(json!(i));
                }
            }
            Ok(groups)
        }
        _ => Err("Unknown activity operation".into()),
    }
}

pub fn run(action: &str) -> crate::Result<()> {
    let result = evaluate(action, &crate::request(65536)?)?;
    crate::send(&result.to_string())?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn allowed_fields_and_groups() {
        let data = json!({"rows":[["backup","Sun",1,1],["disk","",2,1],["crash","Sun",3,1]]});
        assert_eq!(
            evaluate("view", &data).unwrap(),
            json!({"All":[0,1,2],"Critical":[1,2],"Servers":[0,2],"System":[1]})
        );
        for row in [
            json!(["battery", "private", 1, 1]),
            json!(["update", "message", 1, 1]),
            json!(["crash", "../world", 1, 1]),
            json!(["backup", "Sun", true, 1]),
        ] {
            assert!(!valid(&row));
        }
    }
    #[test]
    fn repeat_boundaries() {
        let mut data = json!({"rows":[["disk","",100,1]],"event":["disk","",3699,1]});
        assert_eq!(evaluate("merge", &data).unwrap(), "skip");
        data["event"][2] = json!(3700);
        assert_eq!(
            evaluate("merge", &data).unwrap().as_array().unwrap().len(),
            2
        );
        let data = json!({"rows":[["crash","Sun",100,999]],"event":["crash","Sun",699,1]});
        assert_eq!(
            evaluate("merge", &data).unwrap(),
            json!([["crash", "Sun", 699, 999]])
        );
    }
}
