//! Template normalization (step 1 design, section 4): five passes, applied in order.
//! So far: passes 4 and 5.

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

/// Pass 4: should this whole word become <HEX>?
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

/// Split one piece into its word and its delimiter. The delimiter is the last byte if that
/// is not a word byte, and is empty otherwise.
fn trim_delimiter(word: &[u8]) -> (&[u8], &[u8]) {
    if let Some((&last, rest)) = word.split_last()
        && !is_word_byte(last)
    {
        return (rest, &word[word.len() - 1..]);
    }

    // No delimiter — return the whole word and an empty slice
    (word, &word[0..0])
}

fn is_word_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

/// Pass 4: replace each word that `is_hex_word` accepts with <HEX>. A word is a run of
/// word bytes (`A-Z a-z 0-9 _`) with a boundary on both sides. `out` arrives empty.
fn pass_4(input: &[u8], out: &mut Vec<u8>) {
    let words = input.split_inclusive(|b| !is_word_byte(*b)); // Keep the delimiters so we can put them back in the output.
    for word in words {
        let (stripped_word, delimiter) = trim_delimiter(word); // Remove the trailing delimiter, if any, before checking for a hex word.
        if is_hex_word(stripped_word) {
            out.extend_from_slice(b"<HEX>"); // Add the hex placeholder.
            out.extend_from_slice(delimiter); // Add the delimiter back after replacing the word.
        } else {
            out.extend_from_slice(word); // Keep the original word, including the delimiter.
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn check(input: &[u8], want: &[u8]) {
        check_pass(pass_5, input, want);
    }

    fn check_4(input: &[u8], want: &[u8]) {
        check_pass(pass_4, input, want);
    }

    fn check_pass(pass: fn(&[u8], &mut Vec<u8>), input: &[u8], want: &[u8]) {
        let mut out = Vec::new();
        pass(input, &mut out);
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

    #[test]
    fn pass_4_examples_from_the_spec() {
        check_4(b"commit a1b2c3d4e5 ok", b"commit <HEX> ok");
        check_4(b"commit A1B2C3D4E5 ok", b"commit <HEX> ok");
        check_4(b"addr 0X1F", b"addr <HEX>");
        // The spec gives `x <NUM>.<HEX>` after all passes. Pass 4 leaves the 5 alone.
        check_4(b"x 5.074204a", b"x 5.<HEX>");
    }

    #[test]
    fn pass_4_leaves_other_text_alone() {
        check_4(b"", b"");
        check_4(b" ", b" ");
        check_4(b"no hex here.", b"no hex here.");
        check_4(b"deadbeef 1234567 abcde1", b"deadbeef 1234567 abcde1");
    }

    #[test]
    fn pass_4_short_inputs() {
        check_4(b"a", b"a");
        check_4(b"0", b"0");
        check_4(b"0x", b"0x"); // no digit after the prefix
        check_4(b"0x1", b"<HEX>"); // the shortest match
    }

    #[test]
    fn pass_4_runs_of_separators() {
        check_4(b"0x1, 0x2", b"<HEX>, <HEX>");
        check_4(b"  0x1  ", b"  <HEX>  ");
        check_4(b"[0x1]: ok", b"[<HEX>]: ok");
        check_4("0x1★".as_bytes(), "<HEX>★".as_bytes());
        check_4(b"!!!", b"!!!");
    }

    #[test]
    fn pass_4_needs_a_boundary_on_both_sides() {
        check_4(b"_a1b2c3d4e5", b"_a1b2c3d4e5");
        check_4(b"a1b2c3d4e5_", b"a1b2c3d4e5_");
        check_4(b"a1b2c3d4e5g", b"a1b2c3d4e5g");
        check_4(b"g0x1f", b"g0x1f");
        check_4(b"0x1fg", b"0x1fg");
        check_4(b"-a1b2c3d4e5-", b"-<HEX>-");
        // Bytes 0x80 and above are never word bytes.
        check_4(b"\xffa1b2c3d4e5\x80", b"\xff<HEX>\x80");
    }

    #[test]
    fn pass_4_several_matches() {
        check_4(b"a1b2c3d4e5 0x1f", b"<HEX> <HEX>");
        check_4(b"from 0x1f to 0xff end", b"from <HEX> to <HEX> end");
        check_4(b"0x1,0x2,0x3", b"<HEX>,<HEX>,<HEX>");
        check_4(b"id=074204a;ref=deadbee1.", b"id=<HEX>;ref=<HEX>.");
        check_4(b"abcdefg1 a1b2c3d4e5 ok 0x0", b"abcdefg1 <HEX> ok <HEX>");
    }
}
