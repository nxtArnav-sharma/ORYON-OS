use super::Plan;
use serde_json::{json, Value};
use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, TcpStream};
use std::time::{Duration, Instant};

fn varint(reader: &mut impl Read) -> Option<usize> {
    let mut n = 0usize;
    for shift in (0..35).step_by(7) {
        let mut byte = [0];
        reader.read_exact(&mut byte).ok()?;
        if shift == 28 && byte[0] > 7 {
            return None;
        }
        n |= usize::from(byte[0] & 127) << shift;
        if byte[0] < 128 {
            return Some(n);
        }
    }
    None
}

struct TimedStream(TcpStream, Instant);
impl Read for TimedStream {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let left = self
            .1
            .checked_duration_since(Instant::now())
            .ok_or(io::ErrorKind::TimedOut)?;
        self.0.set_read_timeout(Some(left))?;
        self.0.read(buffer)
    }
}

fn parse(reader: &mut impl Read) -> Option<u64> {
    let size = varint(reader)?;
    if !(3..=131072).contains(&size) {
        return None;
    }
    let mut payload = vec![0; size];
    reader.read_exact(&mut payload).ok()?;
    let mut slice = payload.as_slice();
    if varint(&mut slice)? != 0 || varint(&mut slice)? != slice.len() {
        return None;
    }
    let status: Value = serde_json::from_slice(slice).ok()?;
    status["players"]["online"]
        .as_u64()
        .filter(|n| *n <= 1_000_000)
}

fn ping(port: u16) -> Option<u64> {
    if port < 1024 {
        return None;
    }
    let budget = Duration::from_millis(500);
    let until = Instant::now() + budget;
    let mut stream =
        TcpStream::connect_timeout(&(Ipv4Addr::LOCALHOST, port).into(), budget).ok()?;
    stream
        .set_write_timeout(Some(until.checked_duration_since(Instant::now())?))
        .ok()?;
    let mut packet = b"\x13\0\xff\xff\xff\xff\x0f\x09localhost".to_vec();
    packet.extend(port.to_be_bytes());
    packet.extend([1, 1, 0]);
    stream.write_all(&packet).ok()?;
    parse(&mut TimedStream(stream, until))
}

pub(super) fn players(ports: &Value) -> Plan {
    let ports = ports
        .as_array()
        .filter(|a| a.len() <= 8)
        .ok_or("Expected up to eight ports.")?;
    let workers: Vec<_> = ports
        .iter()
        .map(|port| {
            let port = port
                .as_u64()
                .and_then(|v| u16::try_from(v).ok())
                .unwrap_or_default();
            std::thread::Builder::new().spawn(move || ping(port)).ok()
        })
        .collect();
    let online: Vec<_> = workers
        .into_iter()
        .map(|worker| worker?.join().ok()?)
        .collect();
    Ok(json!(online))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn count_only() {
        let mut packet = b"\x1a\0\x18{\"players\":{\"online\":6}}".as_slice();
        assert_eq!(parse(&mut packet), Some(6));
        for mut bad in [
            b"\x05\0\x02{}".as_slice(),
            b"\xff\xff\xff\xff\x7f",
            b"\x04\0\x02{}",
        ] {
            assert_eq!(parse(&mut bad), None);
        }
    }
}
