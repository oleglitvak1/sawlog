//! Lines of the input (step 1 design, section 2).

/// Removes one trailing CR, so that CRLF files work. A CR anywhere else is content.
pub(crate) fn strip_cr(line: &[u8]) -> &[u8] {
    if line.ends_with(b"\r") { &line[..line.len() - 1] } else { line }
}

/// The first line of `input` (without its `\n`) and everything after it.
///
/// Only LF separates lines. A last piece without one counts if it is not empty.
pub(crate) fn next_line(input: &[u8]) -> Option<(&[u8], &[u8])> {
    if input.is_empty() {
        return None;
    }
    match input.iter().position(|&b| b == b'\n') {
        Some(n) => Some((&input[..n], &input[n + 1..])),
        None => Some((input, b"")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn one_trailing_cr_is_stripped() {
        assert_eq!(strip_cr(b"hello\r"), b"hello");
        assert_eq!(strip_cr(b"hello"), b"hello");
        assert_eq!(strip_cr(b"hello\r\r"), b"hello\r");
        assert_eq!(strip_cr(b"a\rb"), b"a\rb");
        assert_eq!(strip_cr(b""), b"");
        assert_eq!(strip_cr(b"\r"), b"");
    }

    fn all_lines(mut input: &[u8]) -> Vec<&[u8]> {
        let mut lines = Vec::new();
        while let Some((line, rest)) = next_line(input) {
            lines.push(line);
            input = rest;
        }
        lines
    }

    #[test]
    fn lines_split_on_lf_only() {
        assert_eq!(all_lines(b""), Vec::<&[u8]>::new());
        assert_eq!(all_lines(b"abc"), [b"abc"]);
        assert_eq!(all_lines(b"abc\n"), [b"abc"]);
        assert_eq!(all_lines(b"\n"), [b""]);
        assert_eq!(all_lines(b"\n\n"), [b"", b""]);
        assert_eq!(all_lines(b"a\n\r"), [b"a", b"\r"]);
        assert_eq!(all_lines(b"a\rb\n"), [b"a\rb"]);
    }
}
