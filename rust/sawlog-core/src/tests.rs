//! `scan` on files with parsed lines. `analyze` still refuses them, so their reports are checked
//! here, apart from the fields that need templates.

use super::*;

/// The report without `new`, `rare`, `templates` and `templates_total`, which sit together
/// between `levels` and `time`.
fn all_but_the_templates(report: &str) -> String {
    let (head, tail) = report.split_once(r#""new":"#).expect("new");
    let (_, tail) = tail.split_once(r#","time":"#).expect("time");
    format!(r#"{head}"time":{tail}"#)
}

fn assert_like_the_oracle(name: &str, input: &[u8], want: &str) {
    let mut out = Vec::new();
    write_report(&scan(input), &mut out);
    let got = String::from_utf8(out).expect("the report is ASCII");
    assert_eq!(all_but_the_templates(&got), all_but_the_templates(want), "{name}");
}

macro_rules! fixture {
    ($name:literal) => {
        assert_like_the_oracle(
            $name,
            include_bytes!(concat!("../tests/golden/", $name, ".log")),
            include_str!(concat!("../tests/golden/", $name, ".json")),
        )
    };
}

#[test]
fn everything_but_the_templates_matches_the_oracle() {
    fixture!("parsed-message-with-spaces");
    fixture!("parsed-level-without-space");
    fixture!("parsed-mixed");
}

/// The corpus of the oracle's tests: many parsed lines with awkward messages.
#[test]
fn the_corpus_matches_the_oracle_in_everything_but_the_templates() {
    assert_like_the_oracle(
        "adversarial",
        include_bytes!("../../../python/tests/corpus/adversarial.log"),
        include_str!("../tests/golden/corpus-adversarial.json"),
    );
    assert_like_the_oracle(
        "table",
        include_bytes!("../../../python/tests/corpus/table.log"),
        include_str!("../tests/golden/corpus-table.json"),
    );
}
