//! Template normalization (step 1 design, section 4): five passes, applied in order.
//! So far: pass 5, and the word test of pass 4.

/// Pass 5: replace every number with <NUM>. `out` arrives empty.
fn pass_5(input: &[u8], out: &mut Vec<u8>) {
    let mut i = 0;
    let mut found_num = false;
    let mut used_dot = false;
    while i < input.len() {
        if input[i] == b'.'
            && i + 1 < input.len()
            && input[i + 1].is_ascii_digit()
            && found_num
            && !used_dot
        {
            used_dot = true;
        } else if !input[i].is_ascii_digit() {
            out.push(input[i]);
            found_num = false;
            used_dot = false;
        } else if !found_num {
            out.extend_from_slice(b"<NUM>");
            found_num = true;
        }
        i += 1;
    }
}

/// Pass 4, first half: should this whole word become <HEX>?
fn is_hex_word(word: &[u8]) -> bool {
    if word.starts_with(b"0x") | word.starts_with(b"0X") {
        let rest = &word[2..];
        if rest.is_empty() {
            return false;
        }
        for &b in rest {
            if !b.is_ascii_hexdigit() {
                return false;
            }
        }
        return true;
    }

    if word.len() < 7 || word.len() > 64 {
        return false;
    }

    let mut has_digit = false;
    let mut has_letter = false;
    for &b in word {
        if !b.is_ascii_hexdigit() {
            return false;
        }
        if b.is_ascii_digit() {
            has_digit = true;
        }
        if b.is_ascii_alphabetic() {
            has_letter = true;
        }
    }

    has_letter && has_digit
}

#[cfg(test)]
mod tests {
    use super::*;

    fn check(input: &[u8], want: &[u8]) {
        let mut out = Vec::new();
        pass_5(input, &mut out);
        assert_eq!(
            out.escape_ascii().to_string(),
            want.escape_ascii().to_string(),
            "input: {}",
            input.escape_ascii()
        );
    }

    #[test]
    fn whole_numbers() {
        check(b"", b"");
        check(b"no digits here", b"no digits here");
        check(b"7", b"<NUM>");
        check(b"port 8080 open", b"port <NUM> open");
        check(b"sha256 ok", b"sha<NUM> ok");
        check(b"-5", b"-<NUM>");
        check(b"worker-3 took 12ms", b"worker-<NUM> took <NUM>ms");
        // Bytes that are not UTF-8 pass through.
        check(b"\xff1\x80", b"\xff<NUM>\x80");
    }

    #[test]
    fn decimal_numbers() {
        check(b"worker-3 took 12.5ms", b"worker-<NUM> took <NUM>ms");
        check(b"done in 7.", b"done in <NUM>.");
        check(b".532", b".<NUM>");
        check(b"1..2", b"<NUM>..<NUM>");
        check(b"v1.2.3", b"v<NUM>.<NUM>");
        check(b"from 1.5s to 2.5s", b"from <NUM>s to <NUM>s");
    }

    fn hex_word(word: &str, want: bool) {
        assert_eq!(is_hex_word(word.as_bytes()), want, "word: {word:?}");
    }

    #[test]
    fn hex_words_with_0x() {
        hex_word("0x1f", true);
        hex_word("0X1F", true);
        hex_word("0x0", true);
        hex_word("0x", false); // nothing after the prefix
        hex_word("0xfg", false); // g is not a hex digit
    }

    #[test]
    fn bare_hex_words() {
        hex_word("a1b2c3d4e5", true);
        hex_word("A1B2C3D4E5", true);
        hex_word("074204a", true); // 7 long, the shortest allowed
        hex_word("abcde1", false); // 6 long
        hex_word("1234567", false); // no letter
        hex_word("deadbeef", false); // no digit
        hex_word("abcdefg1", false); // g is not a hex digit
        hex_word(&format!("{}1", "a".repeat(63)), true); // 64 long
        hex_word(&format!("{}1", "a".repeat(64)), false); // 65 long
        hex_word("", false);
    }
}
