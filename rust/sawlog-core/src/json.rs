//! The canonical report bytes (step 1 design, section 5): keys sorted, no spaces, ASCII only, one
//! trailing newline. Written by hand because the escape table is part of the contract.

use crate::report::{LEVELS, Report};

const FORMAT_VERSION: u64 = 1;

/// Append the canonical bytes of `report` to `out`.
pub fn write_report(report: &Report, out: &mut Vec<u8>) {
    out.extend_from_slice(b"{\"format_version\":");
    number(FORMAT_VERSION, out);
    out.extend_from_slice(b",\"levels\":{");
    list(LEVELS.iter().zip(report.levels), out, level);
    out.extend_from_slice(b"},\"new\":[");
    list(&report.new, out, |&n, out| number(n, out));
    out.extend_from_slice(b"],\"rare\":[");
    list(&report.rare, out, |&n, out| number(n, out));
    out.extend_from_slice(b"],\"templates\":[");
    list(&report.templates, out, |t, out| {
        out.extend_from_slice(b"{\"count\":");
        number(t.count, out);
        out.extend_from_slice(b",\"first_line\":");
        number(t.first_line, out);
        out.extend_from_slice(b",\"first_ts\":");
        text(&t.first_ts, out);
        out.extend_from_slice(b",\"last_line\":");
        number(t.last_line, out);
        out.extend_from_slice(b",\"last_ts\":");
        text(&t.last_ts, out);
        out.extend_from_slice(b",\"levels\":{");
        list(LEVELS.iter().zip(t.levels).filter(|&(_, n)| n > 0), out, level);
        out.extend_from_slice(b"},\"template\":");
        text(&t.template, out);
        out.push(b'}');
    });
    out.extend_from_slice(b"],\"templates_total\":");
    number(report.templates.len() as u64, out);
    out.extend_from_slice(b",\"time\":{\"first\":");
    optional_text(report.time.as_ref().map(|t| &t.0[..]), out);
    out.extend_from_slice(b",\"last\":");
    optional_text(report.time.as_ref().map(|t| &t.1[..]), out);
    out.extend_from_slice(b"},\"totals\":{\"blank\":");
    number(report.totals.blank, out);
    out.extend_from_slice(b",\"bytes\":");
    number(report.totals.bytes, out);
    out.extend_from_slice(b",\"lines\":");
    number(report.totals.lines, out);
    out.extend_from_slice(b",\"parsed\":");
    number(report.totals.parsed, out);
    out.extend_from_slice(b",\"unparsed\":");
    number(report.totals.unparsed, out);
    out.extend_from_slice(b"},\"unparsed_samples\":[");
    list(&report.unparsed_samples, out, |s, out| {
        out.extend_from_slice(b"{\"line\":");
        number(s.line, out);
        out.extend_from_slice(b",\"text\":");
        text(&s.text, out);
        out.push(b'}');
    });
    out.extend_from_slice(b"]}\n");
}

/// The items with a comma between each two.
fn list<T>(
    items: impl IntoIterator<Item = T>,
    out: &mut Vec<u8>,
    mut write: impl FnMut(T, &mut Vec<u8>),
) {
    for (i, item) in items.into_iter().enumerate() {
        if i > 0 {
            out.push(b',');
        }
        write(item, out);
    }
}

fn level((name, n): (&&str, u64), out: &mut Vec<u8>) {
    text(name.as_bytes(), out);
    out.push(b':');
    number(n, out);
}

fn number(n: u64, out: &mut Vec<u8>) {
    out.extend_from_slice(n.to_string().as_bytes());
}

fn optional_text(raw: Option<&[u8]>, out: &mut Vec<u8>) {
    match raw {
        Some(raw) => text(raw, out),
        None => out.extend_from_slice(b"null"),
    }
}

/// `raw` as a JSON string, by the escape table of section 5.
fn text(mut raw: &[u8], out: &mut Vec<u8>) {
    out.push(b'"');
    while let Some(&byte) = raw.first() {
        let (code_point, len) = decode(raw);
        raw = &raw[len..];
        match code_point {
            0x22 => out.extend_from_slice(b"\\\""),
            0x5c => out.extend_from_slice(b"\\\\"),
            0x08 => out.extend_from_slice(b"\\b"),
            0x0c => out.extend_from_slice(b"\\f"),
            0x0a => out.extend_from_slice(b"\\n"),
            0x0d => out.extend_from_slice(b"\\r"),
            0x09 => out.extend_from_slice(b"\\t"),
            0x20..=0x7e => out.push(byte),
            0..=0xffff => escape(code_point, out),
            _ => {
                let v = code_point - 0x10000;
                escape(0xd800 + (v >> 10), out);
                escape(0xdc00 + (v & 0x3ff), out);
            }
        }
    }
    out.push(b'"');
}

/// `\uxxxx`, lower case. `unit` fits in 16 bits.
fn escape(unit: u32, out: &mut Vec<u8>) {
    out.extend_from_slice(b"\\u");
    for shift in [12, 8, 4, 0] {
        out.push(b"0123456789abcdef"[(unit >> shift & 0xf) as usize]);
    }
}

/// The first code point of `raw`, which is not empty, and the number of bytes it takes.
///
/// A valid UTF-8 sequence (shortest form, no surrogates, at most U+10FFFF) gives its code point.
/// Any other first byte is taken alone and gives U+DC00 plus the byte, like Python's
/// `surrogateescape`.
fn decode(raw: &[u8]) -> (u32, usize) {
    let first = raw[0];
    // The length, the payload bits of the first byte, and the range of the second byte. The range
    // is what rules out overlong forms (E0, F0), surrogates (ED) and values past the end (F4).
    let (len, bits, second) = match first {
        0x00..=0x7f => return (first.into(), 1),
        0xc2..=0xdf => (2, first & 0x1f, 0x80..=0xbf),
        0xe0 => (3, first & 0x0f, 0xa0..=0xbf),
        0xed => (3, first & 0x0f, 0x80..=0x9f),
        0xe1..=0xef => (3, first & 0x0f, 0x80..=0xbf),
        0xf0 => (4, first & 0x07, 0x90..=0xbf),
        0xf1..=0xf3 => (4, first & 0x07, 0x80..=0xbf),
        0xf4 => (4, first & 0x07, 0x80..=0x8f),
        _ => return invalid(first),
    };
    if raw.len() < len
        || !second.contains(&raw[1])
        || !raw[2..len].iter().all(|b| (0x80..=0xbf).contains(b))
    {
        return invalid(first);
    }
    let code_point =
        raw[1..len].iter().fold(u32::from(bits), |cp, b| cp << 6 | u32::from(b & 0x3f));
    (code_point, len)
}

fn invalid(byte: u8) -> (u32, usize) {
    (0xdc00 + u32::from(byte), 1)
}
