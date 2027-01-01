//! Template normalization (step 1 design, section 4): five passes, applied in order.
//! So far: passes 2, 4 and 5.

/// Length of a UUID: 32 hex digits and 4 hyphens.
const UUID_LEN: usize = 36;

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

/// Is `candidate` a UUID: hex digits in groups of 8-4-4-4-12 joined by `-`?
fn is_uuid(candidate: &[u8]) -> bool {
    let shape = b"dddddddd-dddd-dddd-dddd-dddddddddddd"; // 8-4-4-4-12
    if candidate.len() != shape.len() {
        return false;
    }

    for i in 0..shape.len() {
        if shape[i] == b'd' {
            if !candidate[i].is_ascii_hexdigit() {
                return false;
            }
        } else if candidate[i] != shape[i] {
            return false;
        }
    }
    true
}

/// Does a UUID start at `input[i]`, with a boundary on both sides?
fn uuid_at(input: &[u8], i: usize) -> bool {
    if i + UUID_LEN > input.len() {
        return false;
    }
    if i > 0 && is_word_byte(input[i - 1]) {
        // Check the boundary before the UUID if there is one
        return false;
    }
    if i + UUID_LEN < input.len() && is_word_byte(input[i + UUID_LEN]) {
        // Check the boundary after the UUID if there is one
        return false;
    }

    is_uuid(&input[i..i + UUID_LEN])
}

/// Pass 2: replace each UUID with <UUID>. A UUID is hex digits in groups of 8-4-4-4-12
/// joined by `-`, with a boundary on both sides. `out` arrives empty.
fn pass_2(input: &[u8], out: &mut Vec<u8>) {
    let mut i = 0;
    while i < input.len() {
        if uuid_at(input, i) {
            out.extend_from_slice(b"<UUID>");
            i += UUID_LEN;
        } else {
            out.push(input[i]);
            i += 1;
        }
    }
}

/// Pass 3: replace each IPv4 address, with its port if it has one, with <IP>. The match
/// needs a boundary on both sides (step 1 design, section 4). `out` arrives empty.
fn pass_3(input: &[u8], out: &mut Vec<u8>) {
    todo!()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[track_caller]
    fn check(input: &[u8], want: &[u8]) {
        check_pass(pass_5, input, want);
    }

    #[track_caller]
    fn check_4(input: &[u8], want: &[u8]) {
        check_pass(pass_4, input, want);
    }

    #[track_caller]
    fn check_2(input: &[u8], want: &[u8]) {
        check_pass(pass_2, input, want);
    }

    #[track_caller]
    fn check_3(input: &[u8], want: &[u8]) {
        check_pass(pass_3, input, want);
    }

    #[track_caller]
    fn check_pass(pass: fn(&[u8], &mut Vec<u8>), input: &[u8], want: &[u8]) {
        let mut out = Vec::new();
        pass(input, &mut out);
        assert!(
            out == want,
            "\n   input: {}\nexpected: {}\n     got: {}\n",
            input.escape_ascii(),
            want.escape_ascii(),
            out.escape_ascii()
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

    #[test]
    fn uuid_has_exactly_36_bytes() {
        let uuid = b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b";
        assert!(is_uuid(uuid));
        assert!(!is_uuid(&uuid[..35]));
        assert!(!is_uuid(b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b7"));
        assert!(!is_uuid(b""));
    }

    #[test]
    fn pass_2_examples() {
        check_2(b"job 3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b", b"job <UUID>");
        check_2(b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b", b"<UUID>");
        check_2(b"3F2A9C10-0B1D-4E5F-8A77-1C2D3E4F5A6B.", b"<UUID>.");
        // No letter or no digit is needed, unlike a bare hex word.
        check_2(b"00000000-0000-0000-0000-000000000000", b"<UUID>");
        check_2(b"deadbeef-dead-beef-dead-beefdeadbeef", b"<UUID>");
    }

    #[test]
    fn pass_2_short_and_unfinished_inputs() {
        check_2(b"", b"");
        check_2(b"a", b"a");
        check_2(b"3f2a9c10-", b"3f2a9c10-");
        // The last group is one short.
        check_2(b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6", b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6");
    }

    #[test]
    fn pass_2_wrong_shape() {
        for text in [
            &b"3f2a9c1-00b1d-4e5f-8a77-1c2d3e4f5a6b"[..], // groups of 7 and 5
            b"3f2a9c10_0b1d_4e5f_8a77_1c2d3e4f5a6b",      // wrong separator
            b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6g",      // g is not a hex digit
            b"3f2a9c100b1d4e5f8a771c2d3e4f5a6b",          // no separators
        ] {
            check_2(text, text);
        }
    }

    #[test]
    fn pass_2_needs_a_boundary_on_both_sides() {
        for text in [
            &b"span_3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b"[..],
            b"x3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b",
            b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b_",
            b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b7", // the last group is one long
        ] {
            check_2(text, text);
        }
        // `-` and bytes 0x80 and above are not word bytes.
        check_2(b"id-3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b-x", b"id-<UUID>-x");
        check_2(b"\xff3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b\x80", b"\xff<UUID>\x80");
    }

    #[test]
    fn pass_2_several_matches() {
        check_2(
            b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b 00000000-0000-0000-0000-000000000000",
            b"<UUID> <UUID>",
        );
        check_2(
            b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b-00000000-0000-0000-0000-000000000000",
            b"<UUID>-<UUID>",
        );
        // With no boundary between them, neither one matches.
        let joined = b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b00000000-0000-0000-0000-000000000000";
        check_2(joined, joined);
    }

    #[test]
    fn pass_2_match_that_starts_inside_a_failed_one() {
        check_2(b"12345678-3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b", b"12345678-<UUID>");
    }

    #[test]
    fn pass_3_examples() {
        // The spec gives these after all passes. Pass 3 leaves the digits of a
        // refused port for pass 5.
        check_3(b"connect 10.0.3.17:5432", b"connect <IP>");
        check_3(b"peer 10.0.3.17:123456", b"peer <IP>:123456");
        check_3(b"1.2.3.4:80abc", b"<IP>:80abc");
        check_3(b"10.0.3.17", b"<IP>");
        // Octets are not range-checked.
        check_3(b"999.999.999.999", b"<IP>");
    }

    #[test]
    fn pass_3_lengths_of_groups_and_port() {
        check_3(b"1.2.3.4", b"<IP>"); // the shortest match
        check_3(b"123.123.123.123:12345", b"<IP>"); // the longest match
        check_3(b"1.2.3.4:1", b"<IP>");
        for text in [
            &b"1234.2.3.4"[..], // four digits in each group in turn
            b"1.2345.3.4",
            b"1.2.3456.4",
            b"1.2.3.4567",
        ] {
            check_3(text, text);
        }
    }

    #[test]
    fn pass_3_retries_without_the_port() {
        check_3(b"1.2.3.4:123456", b"<IP>:123456"); // the port is too long
        check_3(b"1.2.3.4:80_", b"<IP>:80_");
        check_3(b"1.2.3.4:abc", b"<IP>:abc"); // no digit after the colon
        check_3(b"1.2.3.4:", b"<IP>:");
        check_3(b"1.2.3.4::80", b"<IP>::80");
        check_3(b"1.2.3.4: ok", b"<IP>: ok");
        // A port is taken once.
        check_3(b"1.2.3.4:80:90", b"<IP>:90");
        // `.` is a boundary, so the form with the port passes here.
        check_3(b"1.2.3.4:80.5", b"<IP>.5");
    }

    #[test]
    fn pass_3_short_and_unfinished_inputs() {
        for text in [
            &b""[..],
            b"1",
            b"1.",
            b"1.2",
            b"1.2.3",
            b"1.2.3.",
            b"1.2.3.:80",
            b"1.2.3:80",
            b".1.2.3",
            b"1..2.3.4",
            b"1,2,3,4",
            b"no address here.",
        ] {
            check_3(text, text);
        }
    }

    #[test]
    fn pass_3_needs_a_boundary_on_both_sides() {
        for text in [&b"v10.0.0.1"[..], b"_10.0.0.1", b"10.0.0.1ms", b"10.0.0.1_", b"v10.0.0.1:80"]
        {
            check_3(text, text);
        }
        check_3(b"ip=10.0.0.1;", b"ip=<IP>;");
        check_3(b"-10.0.0.1-", b"-<IP>-");
        check_3(b"/10.0.0.1:80/x", b"/<IP>/x");
        // `.` is not a word byte.
        check_3(b"10.0.0.1.", b"<IP>.");
        check_3(b".10.0.0.1", b".<IP>");
        // Bytes 0x80 and above are not word bytes.
        check_3(b"\xff10.0.0.1\x80", b"\xff<IP>\x80");
    }

    #[test]
    fn pass_3_several_matches() {
        check_3(b"1.2.3.4 5.6.7.8", b"<IP> <IP>");
        check_3(b"1.2.3.4,5.6.7.8,9.9.9.9", b"<IP>,<IP>,<IP>");
        check_3(b"from 10.0.0.1:80 to 10.0.0.2:443 end", b"from <IP> to <IP> end");
        check_3(b"1.2.3.4.5.6.7.8", b"<IP>.<IP>");
        check_3(b"v1.2.3.4 then 5.6.7.8", b"v1.2.3.4 then <IP>");
    }

    #[test]
    fn pass_3_matches_are_leftmost_and_do_not_overlap() {
        check_3(b"1.2.3.4.5", b"<IP>.5");
        // `1.2.3.4:5` ends at a boundary, so the next match cannot use the 5.
        check_3(b"1.2.3.4:5.6.7.8", b"<IP>.6.7.8");
    }

    #[test]
    fn pass_3_match_that_starts_inside_a_failed_one() {
        check_3(b"1234.1.2.3.4", b"1234.<IP>");
        check_3(b"a1.2.3.4.5", b"a1.<IP>");
    }
}
