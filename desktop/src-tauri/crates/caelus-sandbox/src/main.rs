//! CLI entry point for out-of-process Win32 sandboxed subprocess execution.

use caelus_win32::{get_user_sid, run_sandboxed_process, SandboxProfile, SandboxRequest, SandboxResult};
use std::collections::BTreeMap;
use std::io::Read;
use std::process;

fn print_json_and_exit(res: &SandboxResult, code: i32) -> ! {
    match serde_json::to_string(res) {
        Ok(s) => println!("{s}"),
        Err(e) => println!("{{\"ok\":false,\"exit_code\":-1,\"error\":{:?}}}", e.to_string()),
    }
    process::exit(code);
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();

    if args.iter().any(|a| a == "--sid") {
        match get_user_sid() {
            Ok(sid) => {
                println!("{sid}");
                process::exit(0);
            }
            Err(e) => {
                eprintln!("{e}");
                process::exit(1);
            }
        }
    }

    if args.iter().any(|a| a == "--json-stdin") {
        let mut raw = String::new();
        if let Err(e) = std::io::stdin().read_to_string(&mut raw) {
            print_json_and_exit(&SandboxResult::err(format!("Failed reading stdin: {e}"), false), 2);
        }
        let req: SandboxRequest = match serde_json::from_str(&raw) {
            Ok(r) => r,
            Err(e) => print_json_and_exit(&SandboxResult::err(format!("Invalid JSON request: {e}"), false), 2),
        };
        let res = run_sandboxed_process(&req);
        let code = if res.ok { 0 } else { 1 };
        print_json_and_exit(&res, code);
    }

    // Fallback CLI flag mode: caelus-sandbox --profile A|B --timeout-ms 5000 --cwd <dir> -- <exe> [args...]
    let mut profile = SandboxProfile::ProfileATool;
    let mut timeout_ms: u32 = 30_000;
    let mut cwd: Option<String> = None;
    let mut sep_idx: Option<usize> = None;
    let mut i = 0usize;
    while i < args.len() {
        match args[i].as_str() {
            "--" => {
                sep_idx = Some(i + 1);
                break;
            }
            "--profile" if i + 1 < args.len() => {
                profile = SandboxProfile::from_str_name(&args[i + 1]).unwrap_or_else(|e| {
                    print_json_and_exit(&SandboxResult::err(e, false), 2);
                });
                i += 2;
            }
            "--timeout-ms" if i + 1 < args.len() => {
                match args[i + 1].parse::<u32>() {
                    Ok(v) if v > 0 => timeout_ms = v,
                    _ => print_json_and_exit(
                        &SandboxResult::err(format!("Invalid --timeout-ms value: {}", args[i + 1]), false),
                        2,
                    ),
                }
                i += 2;
            }
            "--cwd" if i + 1 < args.len() => {
                cwd = Some(args[i + 1].clone());
                i += 2;
            }
            _ => i += 1,
        }
    }

    let Some(start) = sep_idx else {
        print_json_and_exit(
            &SandboxResult::err("Usage: caelus-sandbox --json-stdin | --sid | [--profile A|B] -- <exe> [args...]", false),
            2,
        );
    };
    if start >= args.len() {
        print_json_and_exit(&SandboxResult::err("Missing executable after '--'", false), 2);
    }

    let req = SandboxRequest {
        executable: args[start].clone(),
        args: args[start + 1..].to_vec(),
        cwd,
        env: BTreeMap::new(),
        stdin_input: None,
        profile,
        timeout_ms,
        max_output_bytes: caelus_win32::DEFAULT_MAX_OUTPUT_BYTES,
    };
    let res = run_sandboxed_process(&req);
    let code = if res.ok { 0 } else { 1 };
    print_json_and_exit(&res, code);
}
