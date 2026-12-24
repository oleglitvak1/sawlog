//! The canonical writer (step 1 design, section 5). Expected bytes are written by hand from the
//! spec, except the decoder golden, which comes from Python's `json.dumps`
//! (`scripts/make_rust_goldens.py`).

use sawlog_core::{NotImplemented, Report, Sample, Template, Totals, analyze, write_report};

const EMPTY: &str = concat!(
    r#"{"format_version":1,"#,
    r#""levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":0,"TRACE":0,"WARN":0},"#,
    r#""new":[],"rare":[],"templates":[],"templates_total":0,"#,
    r#""time":{"first":null,"last":null},"#,
    r#""totals":{"blank":0,"bytes":0,"lines":0,"parsed":0,"unparsed":0},"#,
    r#""unparsed_samples":[]}"#,
    "\n"
);

fn written(report: &Report) -> String {
    let mut out = Vec::new();
    write_report(report, &mut out);
    String::from_utf8(out).expect("the report is ASCII")
}

/// The JSON string for `raw`, quotes included, taken from a report with one sample.
fn encoded(raw: &[u8]) -> String {
    let report = Report {
        unparsed_samples: vec![Sample { line: 1, text: raw.to_vec() }],
        ..Report::default()
    };
    let all = written(&report);
    let (_, tail) = all.split_once(r#""unparsed_samples":[{"line":1,"text":"#).expect("one sample");
    tail.strip_suffix("}]}\n").expect("the end of the report").to_string()
}

#[test]
fn the_report_of_an_empty_file() {
    assert_eq!(written(&analyze(b"").unwrap()), EMPTY);
}

#[test]
fn input_with_a_parsed_line_is_refused() {
    let inputs: [&[u8]; 3] = [
        b"2026-01-01T00:00:00.000Z INFO x\n",
        b"noise\n2026-01-01T00:00:00.000Z INFO x",
        include_bytes!("golden/parsed-mixed.log"),
    ];
    for input in inputs {
        assert_eq!(analyze(input).unwrap_err(), NotImplemented);
    }
}

/// A file with no parsed line has no templates, so its whole report is already right.
#[test]
fn files_with_no_parsed_line_give_the_report_of_the_oracle() {
    macro_rules! fixtures {
        ($($name:literal),*) => {
            [$((
                $name,
                &include_bytes!(concat!("golden/", $name, ".log"))[..],
                include_str!(concat!("golden/", $name, ".json")),
            )),*]
        };
    }
    for (name, input, want) in fixtures!(
        "plain-empty",
        "plain-lf",
        "plain-cr",
        "plain-crlf",
        "plain-lf-lf",
        "plain-a-lf-cr",
        "plain-no-final-newline",
        "plain-bom",
        "plain-lone-cr",
        "plain-seven-unparsed",
        "plain-cut-in-utf8"
    ) {
        assert_eq!(written(&analyze(input).unwrap()), want, "{name}");
    }
}

#[test]
fn every_field_in_its_place() {
    // Every number is different, and so is the length of every list, so two swapped fields cannot
    // cancel out.
    let report = Report {
        levels: [11, 12, 13, 14, 15, 16],
        new: vec![21, 22, 23],
        rare: vec![31, 32, 33, 34],
        templates: vec![
            Template {
                count: 41,
                first_line: 42,
                first_ts: *b"2026-01-02T03:04:05.006Z",
                last_line: 43,
                last_ts: *b"2026-01-02T03:04:05.007Z",
                levels: [0, 44, 0, 0, 0, 45],
                template: b"a <NUM>".to_vec(),
            },
            Template {
                count: 51,
                first_line: 52,
                first_ts: *b"2026-01-02T03:04:05.008Z",
                last_line: u64::MAX,
                last_ts: *b"2026-01-02T03:04:05.009Z",
                levels: [53, 0, 54, 1, 56, 0],
                template: b"".to_vec(),
            },
        ],
        time: Some((*b"2026-01-02T03:04:05.001Z", *b"2026-01-02T03:04:05.002Z")),
        totals: Totals { blank: 61, bytes: 62, lines: 63, parsed: 64, unparsed: 65 },
        unparsed_samples: vec![Sample { line: 71, text: b"one".to_vec() }],
    };
    let want = concat!(
        r#"{"format_version":1,"#,
        r#""levels":{"DEBUG":11,"ERROR":12,"FATAL":13,"INFO":14,"TRACE":15,"WARN":16},"#,
        r#""new":[21,22,23],"rare":[31,32,33,34],"templates":["#,
        r#"{"count":41,"first_line":42,"first_ts":"2026-01-02T03:04:05.006Z","last_line":43,"#,
        r#""last_ts":"2026-01-02T03:04:05.007Z","levels":{"ERROR":44,"WARN":45},"template":"a <NUM>"},"#,
        r#"{"count":51,"first_line":52,"first_ts":"2026-01-02T03:04:05.008Z","last_line":18446744073709551615,"#,
        r#""last_ts":"2026-01-02T03:04:05.009Z","levels":{"DEBUG":53,"FATAL":54,"INFO":1,"TRACE":56},"template":""}],"#,
        r#""templates_total":2,"#,
        r#""time":{"first":"2026-01-02T03:04:05.001Z","last":"2026-01-02T03:04:05.002Z"},"#,
        r#""totals":{"blank":61,"bytes":62,"lines":63,"parsed":64,"unparsed":65},"#,
        r#""unparsed_samples":[{"line":71,"text":"one"}]}"#,
        "\n"
    );
    assert_eq!(written(&report), want);
}

#[test]
fn the_report_is_appended() {
    let mut out = b"before".to_vec();
    write_report(&Report::default(), &mut out);
    assert_eq!(out, format!("before{EMPTY}").into_bytes());
}

#[test]
fn the_escape_table() {
    let rows: &[(&[u8], &str)] = &[
        (b"", ""),
        (b"\"", r#"\""#),
        (b"\\", r"\\"),
        (b"\x08\x0c\n\r\t", r"\b\f\n\r\t"),
        (b"\x00\x07\x0b\x0e\x1b\x1f", r"\u0000\u0007\u000b\u000e\u001b\u001f"),
        (b"\x7f", r"\u007f"),
        (b" /~'<>&", " /~'<>&"),
        ("\u{80}\u{e9}\u{7ff}".as_bytes(), r"\u0080\u00e9\u07ff"),
        ("\u{800}\u{20ac}\u{d7ff}\u{e000}\u{ffff}".as_bytes(), r"\u0800\u20ac\ud7ff\ue000\uffff"),
        // U+1F600: 0xF600 is 0x3D * 0x400 + 0x200, so the pair is D83D DE00.
        ("\u{10000}\u{1f600}\u{10ffff}".as_bytes(), r"\ud800\udc00\ud83d\ude00\udbff\udfff"),
        // A byte that is not valid UTF-8 becomes U+DC00 plus the byte.
        (b"\x80", r"\udc80"),
        (b"a\xffb", r"a\udcffb"),
        // The literal text looks alike and must stay different.
        (br"\udc80", r"\\udc80"),
        // Overlong, a surrogate, above U+10FFFF: each byte on its own.
        (b"\xc0\xaf", r"\udcc0\udcaf"),
        (b"\xed\xa0\x80", r"\udced\udca0\udc80"),
        (b"\xf4\x90\x80\x80", r"\udcf4\udc90\udc80\udc80"),
        // Lead bytes that no code point up to U+10FFFF needs.
        (b"\xf5\x80\x80\x80", r"\udcf5\udc80\udc80\udc80"),
        (b"\xff\xbf\xbf\xbf", r"\udcff\udcbf\udcbf\udcbf"),
        // A sequence cut short, at the end and before other text.
        (b"\xe2\x82", r"\udce2\udc82"),
        (b"\xf0\x9f\x98", r"\udcf0\udc9f\udc98"),
        (b"\xe2\x82A", r"\udce2\udc82A"),
        (b"\xe2\xc3\xa9", r"\udce2\u00e9"),
    ];
    for (raw, want) in rows {
        assert_eq!(encoded(raw), format!("\"{want}\""), "for {raw:02x?}");
    }
}

/// The inputs of the golden, in the order of its lines (see `scripts/make_rust_goldens.py`).
fn golden_inputs() -> Vec<Vec<u8>> {
    const EDGES: [u8; 8] = [0x7f, 0x80, 0x8f, 0x90, 0x9f, 0xa0, 0xbf, 0xc0];
    let mut all = Vec::new();
    for a in 0..=0xff {
        all.push(vec![a]);
    }
    for a in 0..=0xff {
        for b in 0..=0xff {
            all.push(vec![a, b]);
        }
    }
    for a in 0xe0..=0xef {
        for b in EDGES {
            for c in EDGES {
                all.push(vec![a, b, c]);
            }
        }
    }
    for a in 0xf0..=0xf4 {
        for b in EDGES {
            for c in EDGES {
                for d in EDGES {
                    all.push(vec![a, b, c, d]);
                }
            }
        }
    }
    for a in 0x80..=0xff {
        for fill in [0x80, 0x90, 0xbf] {
            all.push(vec![a, fill, fill, fill]);
        }
    }
    all
}

#[test]
fn the_decoder_agrees_with_python() {
    let golden = include_str!("golden/decoder.txt");
    let inputs = golden_inputs();
    // 256 + 256 * 256 + 16 * 8 * 8 + 5 * 8 * 8 * 8 + 128 * 3
    assert_eq!(inputs.len(), 69760);
    assert_eq!(golden.lines().count(), inputs.len());
    for (raw, want) in inputs.iter().zip(golden.lines()) {
        assert_eq!(encoded(raw), want, "for {raw:02x?}");
    }
}
