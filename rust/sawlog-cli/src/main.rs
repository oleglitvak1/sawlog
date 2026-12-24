//! The `sawlog` command line (step 3 design, section 3).

use std::ffi::OsString;
use std::io::{self, Read, Write};
use std::process::ExitCode;
use std::{env, fs};

use sawlog_core::{NotImplemented, analyze, write_report};

const USAGE: &str = "usage: sawlog report [--out FILE] INPUT";
const HELP: &str = "\
usage: sawlog report [--out FILE] INPUT

Group the lines of a log file into templates and write the report as JSON.

  INPUT        path to a log file, or - for stdin
  --out FILE   write the report here instead of stdout
  -h, --help   show this help
";

enum Command {
    Help,
    Report { input: OsString, out: Option<OsString> },
}

fn main() -> ExitCode {
    match parse(env::args_os().skip(1)).and_then(run) {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            // Not eprintln!, which panics when stderr is closed.
            let _ = writeln!(io::stderr(), "sawlog: {message}");
            ExitCode::from(2)
        }
    }
}

fn parse(args: impl Iterator<Item = OsString>) -> Result<Command, String> {
    parse_words(args).map_err(|why| format!("{why} ({USAGE})"))
}

fn parse_words(mut args: impl Iterator<Item = OsString>) -> Result<Command, String> {
    let command = args.next().ok_or("missing command")?;
    if command == "-h" || command == "--help" {
        return Ok(Command::Help);
    }
    if command != "report" {
        return Err(format!("unknown command {command:?}"));
    }
    let (mut input, mut out) = (None, None);
    let mut options = true; // until --
    while let Some(arg) = args.next() {
        let is_option = options && arg != "-" && arg.as_encoded_bytes().starts_with(b"-");
        if !is_option {
            if input.is_some() {
                return Err(format!("unexpected argument {arg:?}"));
            }
            input = Some(arg);
        } else if arg == "--" {
            options = false;
        } else if arg == "-h" || arg == "--help" {
            return Ok(Command::Help);
        } else if arg == "--out" {
            out = Some(args.next().ok_or("--out needs a FILE")?);
        } else if let Some(file) = arg.to_str().and_then(|a| a.strip_prefix("--out=")) {
            out = Some(file.into());
        } else if arg.as_encoded_bytes().starts_with(b"--out=") {
            return Err("--out=FILE takes only UTF-8 paths, use --out FILE".into());
        } else {
            return Err(format!("unknown option {arg:?}"));
        }
    }
    let input = input.ok_or("missing INPUT")?;
    Ok(Command::Report { input, out })
}

fn run(command: Command) -> Result<(), String> {
    match command {
        Command::Help => write_stdout(HELP.as_bytes()),
        Command::Report { input, out } => {
            let bytes = read(&input)?;
            let report = analyze(&bytes)
                .map_err(|NotImplemented| "files with parsed lines are not supported yet")?;
            let mut json = Vec::new();
            write_report(&report, &mut json);
            match out {
                Some(path) => {
                    fs::write(&path, &json).map_err(|e| format!("cannot write {path:?}: {e}"))
                }
                None => write_stdout(&json),
            }
        }
    }
}

fn read(input: &OsString) -> Result<Vec<u8>, String> {
    if input == "-" {
        let mut bytes = Vec::new();
        io::stdin().read_to_end(&mut bytes).map_err(|e| format!("cannot read stdin: {e}"))?;
        Ok(bytes)
    } else {
        fs::read(input).map_err(|e| format!("cannot read {input:?}: {e}"))
    }
}

fn write_stdout(bytes: &[u8]) -> Result<(), String> {
    let mut stdout = io::stdout().lock();
    stdout
        .write_all(bytes)
        .and_then(|()| stdout.flush())
        .map_err(|e| format!("cannot write stdout: {e}"))
}
