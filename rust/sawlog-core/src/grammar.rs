//! The shape of a parsed line: `TIMESTAMP LEVEL MESSAGE` (step 1 design, section 3).

use crate::LEVELS;

/// Has `t` the exact shape `YYYY-MM-DDTHH:MM:SS.mmmZ`? Only the shape, not the calendar.
fn is_timestamp(t: &[u8]) -> bool {
    let shape = b"dddd-dd-ddTdd:dd:dd.dddZ";
    if t.len() != shape.len() {
        return false;
    }
    for i in 0..shape.len() {
        if shape[i] == b'd' {
            if !t[i].is_ascii_digit() {
                return false;
            }
        } else if t[i] != shape[i] {
            return false;
        }
    }
    true
}

/// `rest` is what follows the timestamp and its space. Gives the level's index in `LEVELS`
/// and the message.
fn split_level(rest: &[u8]) -> Option<(usize, &[u8])> {
    for (i, level) in LEVELS.iter().enumerate() {
        if let Some(after_name) = rest.strip_prefix(level.as_bytes())
            && let Some(message) = after_name.strip_prefix(b" ")
        {
            return Some((i, message));
        }
    }
    None
}

/// The timestamp, level index and message of a parsed line, or `None` if it is unparsed.
pub(crate) fn parse_line(line: &[u8]) -> Option<(&[u8], usize, &[u8])> {
    const TS_LEN: usize = 24;

    if line.len() < TS_LEN + 1 {
        return None;
    }
    if !is_timestamp(&line[..TS_LEN]) {
        return None;
    }
    if line[TS_LEN] != b' ' {
        return None;
    }
    if let Some((level, message)) = split_level(&line[TS_LEN + 1..]) {
        return Some((&line[..TS_LEN], level, message));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    const GOOD: &[u8] = b"2026-01-02T03:04:05.678Z";

    #[test]
    fn timestamp_shape() {
        assert!(is_timestamp(GOOD));
        // Only the shape is checked, not the calendar.
        assert!(is_timestamp(b"2026-13-45T99:99:99.999Z"));

        // Exactly 24 bytes.
        assert!(!is_timestamp(b""));
        assert!(!is_timestamp(&GOOD[..23]));
        assert!(!is_timestamp(b"2026-01-02T03:04:05.678Z "));

        // Spoil one position at a time.
        for i in 0..24 {
            let mut bad = GOOD.to_vec();
            bad[i] = b'x';
            assert!(!is_timestamp(&bad), "position {i}");
        }

        // The bytes just before '0' and just after '9' are not digits.
        assert!(!is_timestamp(b"/026-01-02T03:04:05.678Z"));
        assert!(!is_timestamp(b":026-01-02T03:04:05.678Z"));
    }

    fn some(level: usize, message: &[u8]) -> Option<(usize, &[u8])> {
        Some((level, message))
    }

    #[test]
    fn level_and_message() {
        assert_eq!(split_level(b"DEBUG a b"), some(0, b"a b"));
        assert_eq!(split_level(b"ERROR x"), some(1, b"x"));
        assert_eq!(split_level(b"FATAL x"), some(2, b"x"));
        assert_eq!(split_level(b"INFO x"), some(3, b"x"));
        assert_eq!(split_level(b"TRACE x"), some(4, b"x"));
        assert_eq!(split_level(b"WARN x"), some(5, b"x"));

        // The message may be empty, and may begin with spaces.
        assert_eq!(split_level(b"INFO "), some(3, b""));
        assert_eq!(split_level(b"INFO  x"), some(3, b" x"));

        assert_eq!(split_level(b"INFO"), None); // no space after the level
        assert_eq!(split_level(b"INFO\tx"), None);
        assert_eq!(split_level(b"INFOX x"), None);
        assert_eq!(split_level(b"info x"), None); // uppercase only
        assert_eq!(split_level(b"NOTE x"), None);
        assert_eq!(split_level(b" INFO x"), None); // two spaces after the timestamp
        assert_eq!(split_level(b""), None);
    }

    const TS: &[u8] = b"2026-01-01T00:00:00.000Z";

    #[test]
    fn whole_line() {
        assert_eq!(parse_line(b"2026-01-01T00:00:00.000Z INFO  x"), Some((TS, 3, &b" x"[..])));
        assert_eq!(parse_line(b"2026-01-01T00:00:00.000Z WARN "), Some((TS, 5, &b""[..])));

        assert_eq!(parse_line(b"2026-01-01T00:00:00.000Z_INFO x"), None); // no space
        assert_eq!(parse_line(b"2026-01-01T00:00:00.000Z  INFO x"), None); // two spaces
        assert_eq!(parse_line(b"2026-01-01T00:00:00.00xZ INFO x"), None); // bad timestamp
        assert_eq!(parse_line(b"\xEF\xBB\xBF2026-01-01T00:00:00.000Z INFO x"), None); // BOM
        assert_eq!(parse_line(b"2026-01-01T00:00:00.000Z"), None); // ends early
        assert_eq!(parse_line(b"short"), None);
        assert_eq!(parse_line(b"   "), None);
    }

    /// Every byte at every position of the timestamp, and in the space after it and after the level.
    #[test]
    fn every_byte_at_every_position() {
        for b in 0..=255u8 {
            for i in 0..24 {
                let mut ts = GOOD.to_vec();
                ts[i] = b;
                let want = if GOOD[i].is_ascii_digit() { b.is_ascii_digit() } else { b == GOOD[i] };
                assert_eq!(is_timestamp(&ts), want, "byte {b:#04x} at {i}");
            }
            for i in [24, 29] {
                let mut line = b"2026-01-02T03:04:05.678Z WARN x".to_vec();
                line[i] = b;
                assert_eq!(parse_line(&line).is_some(), b == b' ', "byte {b:#04x} at {i}");
            }
        }
    }
}
