//! The Sawlog engine: bytes in, report out. No file or process I/O.
//!
//! The behaviour is specified in `docs/step1-oracle-design.md`, the shape of this code in
//! `docs/step3-design.md`.

mod grammar;
mod json;
mod lines;
// Nothing outside its tests calls the normalizer until the template table exists.
#[cfg_attr(not(test), expect(dead_code))]
mod normalize;
mod report;

use grammar::parse_line;
use lines::{next_line, strip_cr};

pub use json::write_report;
pub use report::{LEVELS, Report, Sample, Template, Timestamp, Totals};

/// The input needs a part of the engine that does not exist yet.
#[derive(Debug, PartialEq, Eq)]
pub struct NotImplemented;

/// Analyze a whole log file.
///
/// Templates do not exist yet, so a file with a parsed line is refused, never answered wrongly.
pub fn analyze(bytes: &[u8]) -> Result<Report, NotImplemented> {
    let report = scan(bytes);
    if report.totals.parsed > 0 { Err(NotImplemented) } else { Ok(report) }
}

/// Unparsed samples kept, and the bytes kept of each.
const SAMPLE_MAX_LINES: usize = 5;
const SAMPLE_MAX_BYTES: usize = 120;

/// Everything in the report except what needs templates, which stays empty.
fn scan(input: &[u8]) -> Report {
    let mut report = Report::default();
    report.totals.bytes = input.len() as u64;

    let mut rest = input;
    while let Some((line, after)) = next_line(rest) {
        rest = after;
        report.totals.lines += 1;
        let line = strip_cr(line);
        if line.is_empty() {
            report.totals.blank += 1;
        } else if let Some((ts, level, _)) = parse_line(line) {
            report.totals.parsed += 1;
            report.levels[level] += 1;
            let ts: Timestamp = ts.try_into().expect("parse_line gives 24 bytes");
            if let Some((first, _)) = report.time {
                report.time = Some((first, ts));
            } else {
                report.time = Some((ts, ts));
            }
        } else {
            report.totals.unparsed += 1;
            if report.unparsed_samples.len() < SAMPLE_MAX_LINES {
                report.unparsed_samples.push(Sample {
                    line: report.totals.lines,
                    text: line[..line.len().min(SAMPLE_MAX_BYTES)].to_vec(),
                });
            }
        }
    }

    report
}

#[cfg(test)]
mod tests;
