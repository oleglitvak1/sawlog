//! The report as data (step 1 design, section 5). Text stays as raw bytes until it is written.

/// The 24 bytes of `YYYY-MM-DDTHH:MM:SS.mmmZ`.
pub type Timestamp = [u8; 24];

/// The level names in the order the report writes them. Every `levels` array uses these indices.
pub const LEVELS: [&str; 6] = ["DEBUG", "ERROR", "FATAL", "INFO", "TRACE", "WARN"];

#[derive(Debug, Default)]
pub struct Report {
    /// Parsed lines per level, all six always reported.
    pub levels: [u64; 6],
    /// `first_line` of the templates first seen in the last tenth of the file, ascending.
    pub new: Vec<u64>,
    /// `first_line` of the templates that occur once, ascending.
    pub rare: Vec<u64>,
    /// By count descending, then `first_line` ascending.
    pub templates: Vec<Template>,
    /// Timestamps of the first and the last parsed line, `None` when nothing parsed.
    pub time: Option<(Timestamp, Timestamp)>,
    pub totals: Totals,
    /// The first unparsed lines, already cut to the sample length.
    pub unparsed_samples: Vec<Sample>,
}

#[derive(Debug)]
pub struct Template {
    pub count: u64,
    pub first_line: u64,
    pub first_ts: Timestamp,
    pub last_line: u64,
    pub last_ts: Timestamp,
    /// Occurrences per level. Only the levels that occur are reported.
    pub levels: [u64; 6],
    pub template: Vec<u8>,
}

#[derive(Debug, Default)]
pub struct Totals {
    pub blank: u64,
    pub bytes: u64,
    pub lines: u64,
    pub parsed: u64,
    pub unparsed: u64,
}

#[derive(Debug)]
pub struct Sample {
    pub line: u64,
    pub text: Vec<u8>,
}
