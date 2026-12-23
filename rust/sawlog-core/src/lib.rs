//! The Sawlog engine: bytes in, report out. No file or process I/O.
//!
//! The behaviour is specified in `docs/step1-oracle-design.md`, the shape of this code in
//! `docs/step3-design.md`.

mod json;
mod report;

pub use json::write_report;
pub use report::{LEVELS, Report, Sample, Template, Timestamp, Totals};

/// The input needs a part of the engine that does not exist yet.
#[derive(Debug, PartialEq, Eq)]
pub struct NotImplemented;

/// Analyze a whole log file.
///
/// Only the empty input works so far. Anything else is refused, never answered wrongly.
pub fn analyze(bytes: &[u8]) -> Result<Report, NotImplemented> {
    if bytes.is_empty() { Ok(Report::default()) } else { Err(NotImplemented) }
}
