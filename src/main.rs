#![windows_subsystem = "windows"]

// ==============================================================================
// iPhone Studio Camera - High Priority Launcher & DirectShow Bridge
// Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.
// ==============================================================================

pub const AUTHOR: &str = "Moncayo";
pub const COPYRIGHT: &str = "Copyright (c) 2026 Moncayo. All Rights Reserved.";
pub const SIGNATURE: &str = "IPHONE_STUDIO_CAMERA_BY_MONCAYO_PRO_V2";

use std::env;
use std::fs::{self, OpenOptions};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};

const CREATE_NO_WINDOW: u32 = 0x08000000;
const ATTACH_PARENT_PROCESS: u32 = 0xFFFFFFFF;
const HIGH_PRIORITY_CLASS: u32 = 0x00000080;

#[link(name = "kernel32")]
unsafe extern "system" {
    fn AttachConsole(dw_process_id: u32) -> i32;
    fn CreateMutexW(lp_mutex_attributes: *mut core::ffi::c_void, b_initial_owner: i32, lp_name: *const u16) -> *mut core::ffi::c_void;
    fn GetLastError() -> u32;
    fn GetCurrentProcess() -> *mut core::ffi::c_void;
    fn SetPriorityClass(h_process: *mut core::ffi::c_void, dw_priority_class: u32) -> i32;
}

#[link(name = "user32")]
unsafe extern "system" {
    fn MessageBoxW(hwnd: *mut core::ffi::c_void, text: *const u16, caption: *const u16, utype: u32) -> i32;
    fn FindWindowW(lp_class_name: *const u16, lp_window_name: *const u16) -> *mut core::ffi::c_void;
    fn SetForegroundWindow(hwnd: *mut core::ffi::c_void) -> i32;
    fn ShowWindow(hwnd: *mut core::ffi::c_void, n_cmd_show: i32) -> i32;
}

#[link(name = "shell32")]
unsafe extern "system" {
    fn IsUserAnAdmin() -> i32;
    fn ShellExecuteW(
        hwnd: *mut core::ffi::c_void,
        lp_op: *const u16,
        lp_file: *const u16,
        lp_params: *const u16,
        lp_dir: *const u16,
        n_show: i32,
    ) -> *mut core::ffi::c_void;
}

fn to_wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

fn show_error(title: &str, msg: &str) {
    let w_title = to_wide(title);
    let w_msg = to_wide(msg);
    unsafe {
        MessageBoxW(core::ptr::null_mut(), w_msg.as_ptr(), w_title.as_ptr(), 0x10);
    }
}

fn kill_previous_instance(pid_path: &PathBuf) {
    if let Ok(raw) = fs::read_to_string(pid_path) {
        if let Ok(pid) = raw.trim().parse::<u32>() {
            if pid > 0 && pid != std::process::id() {
                let _ = Command::new("taskkill")
                    .args(["/F", "/T", "/PID", &pid.to_string()])
                    .creation_flags(CREATE_NO_WINDOW)
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
            }
        }
    }
    let _ = fs::remove_file(pid_path);
}

fn main() {
    let launcher_start_ns = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();

    let exe_dir = match env::current_exe().ok().and_then(|p| p.parent().map(|d| d.to_path_buf())) {
        Some(dir) => dir,
        None => std::process::exit(1),
    };

    let args: Vec<String> = env::args().skip(1).collect();
    if args.iter().any(|a| a == "--version" || a == "-v") {
        let info = format!("iPhone Studio Camera v2.0.0\n{}\n{}\nLead Architect: {}", SIGNATURE, COPYRIGHT, AUTHOR);
        show_error("iPhone Studio Camera • by Moncayo", &info);
        std::process::exit(0);
    }
    let is_cli = args.iter().any(|a| a == "--self-test" || a == "--help" || a == "-h" || a == "--teardown");
    let is_no_gui = args.iter().any(|a| a == "--no-gui");
    let allow_no_elevate = args.iter().any(|a| a == "--no-elevate");

    // En Windows, la creacion de memoria compartida en el namespace del kernel (Global\242C35CFE1974E5AB3C65625F6B417DD)
    // para el driver DirectShow Iriun Webcam requiere el privilegio SeCreateGlobalPrivilege (token elevado).
    // Asimismo, kill_previous_instance requiere privilegios de administrador para terminar instancias previas elevadas.
    // Por ello, en modo GUI interactivo se eleva con 'runas', salvo que se pase explicitamente --no-elevate.
    let is_admin = unsafe { IsUserAnAdmin() } != 0;
    if !is_admin && !is_cli && !allow_no_elevate {
        if let Ok(current_exe) = env::current_exe() {
            let verb = to_wide("runas");
            let file = to_wide(current_exe.to_str().unwrap_or_default());
            let joined_args = args.iter().map(|a| format!("\"{}\"", a)).collect::<Vec<_>>().join(" ");
            let params = to_wide(&joined_args);
            let dir = to_wide(exe_dir.to_str().unwrap_or_default());
            let res = unsafe {
                ShellExecuteW(
                    core::ptr::null_mut(),
                    verb.as_ptr(),
                    file.as_ptr(),
                    params.as_ptr(),
                    dir.as_ptr(),
                    1,
                )
            };
            if (res as usize) > 32 {
                std::process::exit(0);
            }
        }
    }

    unsafe {
        SetPriorityClass(GetCurrentProcess(), HIGH_PRIORITY_CLASS);
    }

    let py_exe = exe_dir.join("engine").join("venv").join("Scripts").join("python.exe");
    let script = exe_dir.join("engine").join("webcam_core.py");
    let logs_dir = exe_dir.join("logs");
    let _ = fs::create_dir_all(&logs_dir);
    let pid_file = logs_dir.join("engine.pid");
    let worker_pid_file = logs_dir.join("worker.pid");
    let launcher_log = logs_dir.join("session.log");
    let crash_log = logs_dir.join("crash_stderr.log");
    let teardown_done_file = logs_dir.join("teardown.done");
    let _ = fs::remove_file(&teardown_done_file);

    if !py_exe.exists() || !script.exists() {
        let err = format!(
            "Falta el runtime en:\n{}\no el script:\n{}",
            py_exe.display(),
            script.display()
        );
        if !is_cli && !is_no_gui {
            show_error("iPhone Direct Camera - Error", &err);
        }
        std::process::exit(2);
    }

    if is_cli {
        unsafe {
            AttachConsole(ATTACH_PARENT_PROCESS);
        }
        let status = Command::new(&py_exe)
            .arg(&script)
            .args(&args)
            .current_dir(&exe_dir)
            .status();
        match status {
            Ok(s) => std::process::exit(s.code().unwrap_or(1)),
            Err(_) => std::process::exit(1),
        }
    }

    let mutex_name = to_wide("Local\\iPhoneStudioCamLauncherMutex_by_Moncayo");
    let _mutex = unsafe { CreateMutexW(core::ptr::null_mut(), 1, mutex_name.as_ptr()) };
    if unsafe { GetLastError() } == 183 {
        let titles = [
            to_wide("iPhone Studio Camera • by Moncayo"),
            to_wide("iPhone Studio Camera"),
            to_wide("iPhone Direct Camera (1920x1080)"),
            to_wide("iPhone Direct Camera (OBS 2K)"),
        ];
        for t in &titles {
            let hwnd = unsafe { FindWindowW(core::ptr::null(), t.as_ptr()) };
            if !hwnd.is_null() {
                unsafe {
                    ShowWindow(hwnd, 9);
                    SetForegroundWindow(hwnd);
                }
                break;
            }
        }
        std::process::exit(0);
    }

    kill_previous_instance(&worker_pid_file);
    kill_previous_instance(&pid_file);

    let log_out = OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .open(&crash_log);
    let forward_args: Vec<_> = args.iter()
        .filter(|a| *a != "--no-elevate" && *a != "--elevate")
        .cloned()
        .collect();

    let mut cmd = Command::new(&py_exe);
    cmd.arg("-u")
        .arg(&script)
        .args(&forward_args)
        .current_dir(&exe_dir)
        .env("IPHONE_CAM_LOG_NO_STDERR", "1")
        .env("IPHONE_CAM_EXE_START_NS", launcher_start_ns.to_string())
        .creation_flags(CREATE_NO_WINDOW);

    if let Ok(file) = log_out {
        if let Ok(err_file) = file.try_clone() {
            cmd.stdout(Stdio::from(file));
            cmd.stderr(Stdio::from(err_file));
        }
    }

    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            if !is_no_gui {
                show_error("iPhone Direct Camera", &format!("No pudo iniciar el motor: {e}"));
            }
            std::process::exit(3);
        }
    };

    let _ = fs::write(&pid_file, child.id().to_string());
    let exit_code = match child.wait() {
        Ok(s) => s.code().unwrap_or(0),
        Err(_) => 1,
    };
    let _ = fs::remove_file(&pid_file);

    // Teardown idempotente garantizado: si el hijo cayo por crash nativo (ej. CUDA segfault o violacion de acceso),
    // o cierre de consola, el lanzador ejecuta de forma idempotente el cierre de la app en iOS y el bloqueo
    // unicamente si el hijo no alcanzo a completar su teardown (evitando el teardown doble).
    if !teardown_done_file.exists() {
        let _ = Command::new(&py_exe)
            .arg(&script)
            .arg("--teardown")
            .current_dir(&exe_dir)
            .creation_flags(CREATE_NO_WINDOW)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = fs::remove_file(&teardown_done_file);

    if exit_code != 0 && !is_no_gui {
        show_error(
            "iPhone Direct Camera",
            &format!(
                "El motor finalizo con codigo {exit_code}.\nRevisa el diagnostico en:\n{}",
                launcher_log.display()
            ),
        );
    }
    std::process::exit(exit_code);
}
