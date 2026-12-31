//! Template normalization (step 1 design, section 4): five passes, applied in order.
//! Only pass 5 exists so far.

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
}
