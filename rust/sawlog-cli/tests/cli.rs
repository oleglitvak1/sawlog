//! The `sawlog` binary, end to end (step 3 design, section 3).

use std::ffi::OsStr;
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

/// Written by hand from step 1 design, section 5.
const EMPTY: &str = concat!(
    r#"{"format_version":1,"#,
    r#""levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":0,"TRACE":0,"WARN":0},"#,
    r#""new":[],"rare":[],"templates":[],"templates_total":0,"#,
    r#""time":{"first":null,"last":null},"#,
    r#""totals":{"blank":0,"bytes":0,"lines":0,"parsed":0,"unparsed":0},"#,
    r#""unparsed_samples":[]}"#,
    "\n"
);
const USAGE: &str = "usage: sawlog report [--out FILE] INPUT";
const HELP: &str = "\
usage: sawlog report [--out FILE] INPUT

Group the lines of a log file into templates and write the report as JSON.

  INPUT        path to a log file, or - for stdin
  --out FILE   write the report here instead of stdout
  -h, --help   show this help
";

fn sawlog<S: AsRef<OsStr>>(args: &[S]) -> Command {
    let mut c = Command::new(env!("CARGO_BIN_EXE_sawlog"));
    c.args(args).stdin(Stdio::null());
    c
}

fn run<S: AsRef<OsStr>>(args: &[S]) -> Output {
    sawlog(args).output().unwrap()
}

/// A fresh directory for one test.
fn dir(test: &str) -> PathBuf {
    let d = Path::new(env!("CARGO_TARGET_TMPDIR")).join(test);
    let _ = fs::remove_dir_all(&d);
    fs::create_dir_all(&d).unwrap();
    d
}

fn file(dir: &Path, name: &str, content: &[u8]) -> String {
    let p = dir.join(name);
    fs::write(&p, content).unwrap();
    p.to_str().unwrap().to_string()
}

#[track_caller]
fn assert_output(got: &Output, code: i32, stdout: &str, stderr: &str) {
    let text = |b: &[u8]| String::from_utf8_lossy(b).into_owned();
    assert_eq!(
        (got.status.code(), text(&got.stdout), text(&got.stderr)),
        (Some(code), stdout.to_string(), stderr.to_string())
    );
}

#[test]
fn a_file_to_stdout() {
    let input = file(&dir("a_file_to_stdout"), "empty.log", b"");
    assert_output(&run(&["report", &input]), 0, EMPTY, "");
}

#[test]
fn stdin_to_stdout() {
    assert_output(&run(&["report", "-"]), 0, EMPTY, "");
}

#[test]
fn stdin_is_read() {
    let mut child = sawlog(&["report", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(b"x\n").unwrap();
    let got = child.wait_with_output().unwrap();
    // Written by hand: one unparsed line of two bytes.
    let want = EMPTY
        .replace(r#""bytes":0,"lines":0"#, r#""bytes":2,"lines":1"#)
        .replace(r#""unparsed":0}"#, r#""unparsed":1}"#)
        .replace(r#""unparsed_samples":[]"#, r#""unparsed_samples":[{"line":1,"text":"x"}]"#);
    assert_output(&got, 0, &want, "");
}

#[test]
fn out_writes_the_same_bytes_and_nothing_to_stdout() {
    let d = dir("out");
    let input = file(&d, "empty.log", b"");
    let out = file(&d, "report.json", b"an older and longer report".repeat(50).as_slice());
    let joined = format!("--out={out}");
    for args in [
        vec!["report", "--out", &out, &input],
        vec!["report", &input, "--out", &out],
        vec!["report", &joined, &input],
        vec!["report", "--out", "/nowhere/else", "--out", &out, &input],
    ] {
        fs::write(&out, "x".repeat(2000)).unwrap();
        assert_output(&run(&args), 0, "", "");
        assert_eq!(fs::read_to_string(&out).unwrap(), EMPTY, "{args:?}");
    }
}

#[test]
fn an_input_that_needs_the_missing_engine_is_refused_and_writes_nothing() {
    let d = dir("refused");
    let input = file(&d, "one.log", b"2026-01-01T00:00:00.000Z INFO x\n");
    let out = d.join("report.json");
    let got = run(&["report", "--out", out.to_str().unwrap(), &input]);
    assert_output(&got, 2, "", "sawlog: files with parsed lines are not supported yet\n");
    assert!(!out.exists());
}

#[test]
fn usage_errors() {
    for (args, why) in [
        (&[][..], "missing command"),
        (&["analyze", "x"], "unknown command \"analyze\""),
        (&["--out", "x"], "unknown command \"--out\""),
        (&["report"], "missing INPUT"),
        (&["report", "--"], "missing INPUT"),
        (&["report", "a", "b"], "unexpected argument \"b\""),
        (&["report", "-", "-"], "unexpected argument \"-\""),
        (&["report", "a", "--out"], "--out needs a FILE"),
        (&["report", "--fast", "a"], "unknown option \"--fast\""),
        (&["report", "-x", "a"], "unknown option \"-x\""),
        (&["report", "--output=y", "a"], "unknown option \"--output=y\""),
        (&["report", "a\nb", "c\nd"], "unexpected argument \"c\\nd\""),
    ] {
        assert_output(&run(args), 2, "", &format!("sawlog: {why} ({USAGE})\n"));
    }
}

#[test]
fn a_path_that_looks_like_an_option_goes_after_two_dashes() {
    let d = dir("dashes");
    let input = file(&d, "--out", b"");
    assert_output(&run(&["report", &input, "--"]), 0, EMPTY, "");
    let got = sawlog(&["report", "--", "--out"]).current_dir(&d).output().unwrap();
    assert_output(&got, 0, EMPTY, "");
}

#[test]
fn help() {
    for args in [&["--help"][..], &["-h"], &["report", "--help"], &["report", "x", "-h"]] {
        assert_output(&run(args), 0, HELP, "");
    }
}

#[test]
fn io_errors_are_one_line() {
    let d = dir("io_errors");
    let input = file(&d, "empty.log", b"");
    let missing = d.join("no\nsuch").to_str().unwrap().to_string();
    let bad_out = d.join("no/dir/out").to_str().unwrap().to_string();
    for (args, start) in [
        (vec!["report", &missing], format!("sawlog: cannot read {missing:?}: ")),
        (vec!["report", d.to_str().unwrap()], format!("sawlog: cannot read {d:?}: ")),
        (vec!["report", "--out", &bad_out, &input], format!("sawlog: cannot write {bad_out:?}: ")),
    ] {
        let got = run(&args);
        let err = String::from_utf8(got.stderr).unwrap();
        assert_eq!((got.status.code(), got.stdout.len()), (Some(2), 0), "{args:?}");
        assert!(err.starts_with(&start), "{err}");
        assert_eq!((err.lines().count(), err.ends_with('\n')), (1, true), "{err}");
    }
}

#[cfg(target_os = "linux")]
#[test]
fn a_failed_write_to_stdout_is_an_error() {
    let full = File::options().write(true).open("/dev/full").unwrap();
    let got = sawlog(&["report", "-"]).stdout(full).output().unwrap();
    let err = String::from_utf8(got.stderr).unwrap();
    assert_eq!(got.status.code(), Some(2));
    assert!(err.starts_with("sawlog: cannot write stdout: "), "{err}");
}

#[cfg(target_os = "linux")] // macOS refuses such file names
#[test]
fn a_path_that_is_not_utf8() {
    use std::os::unix::ffi::OsStrExt;
    let input = dir("not_utf8").join(OsStr::from_bytes(b"\xff.log"));
    fs::write(&input, b"").unwrap();
    assert_output(&run(&[OsStr::new("report"), input.as_os_str()]), 0, EMPTY, "");
}

#[cfg(target_os = "linux")]
#[test]
fn an_option_with_a_path_that_is_not_utf8_says_what_to_do() {
    use std::os::unix::ffi::OsStrExt;
    let got = run(&[OsStr::new("report"), OsStr::from_bytes(b"--out=\xff"), OsStr::new("-")]);
    let why = "--out=FILE takes only UTF-8 paths, use --out FILE";
    assert_output(&got, 2, "", &format!("sawlog: {why} ({USAGE})\n"));
}

#[cfg(unix)]
#[test]
fn a_failed_read_of_stdin_is_an_error() {
    let directory = File::open(dir("stdin_directory")).unwrap();
    let got = sawlog(&["report", "-"]).stdin(directory).output().unwrap();
    let err = String::from_utf8(got.stderr).unwrap();
    assert_eq!((got.status.code(), got.stdout.len()), (Some(2), 0));
    assert!(err.starts_with("sawlog: cannot read stdin: "), "{err}");
}

#[cfg(target_os = "linux")]
#[test]
fn an_error_that_cannot_be_written_keeps_the_exit_code() {
    let full = File::options().write(true).open("/dev/full").unwrap();
    let got = sawlog(&["report"]).stderr(full).output().unwrap();
    assert_eq!((got.status.code(), got.stdout.len()), (Some(2), 0));
}
