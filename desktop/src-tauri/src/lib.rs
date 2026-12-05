//! AlphaPulse 原生桌面端主逻辑（Tauri 2.x）：
//! - 启动时自动探测 127.0.0.1:18000 本地后端，未运行时按优先级自动静默拉起（Windows 隐藏黑框）并等待就绪；
//! - 内置系统托盘常驻与盘中后台守护：点击关闭按钮隐藏至托盘，盘中定时竞价定格与风控预警不中断；
//! - 支持托盘一键唤醒、快速直达核心工作台、重启本地后端与彻底退出（优雅回收子进程）。

use serde::Serialize;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, WindowEvent};

const BACKEND_HOST: &str = "127.0.0.1";
const BACKEND_PORT: u16 = 18000;

struct BackendState {
    child: Mutex<Option<Child>>,
    allow_exit: AtomicBool,
    restarting: AtomicBool,
}

struct AtomicResetGuard<'a>(&'a AtomicBool);
impl Drop for AtomicResetGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

#[derive(Serialize)]
struct BackendStatus {
    alive: bool,
    managed: bool,
    endpoint: String,
}

fn backend_addr() -> SocketAddr {
    SocketAddr::from(([127, 0, 0, 1], BACKEND_PORT))
}

/// 零外部依赖原生 HTTP/1.1 本地环回探测（严格受限于 127.0.0.1 且带读写超时）
fn http_local_request(method: &str, path: &str, timeout: Duration) -> Option<String> {
    let mut stream = TcpStream::connect_timeout(&backend_addr(), timeout).ok()?;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    let req = format!(
        "{method} {path} HTTP/1.1\r\nHost: {BACKEND_HOST}:{BACKEND_PORT}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(req.as_bytes()).ok()?;
    let mut buf = Vec::with_capacity(1024);
    let mut chunk = [0u8; 512];
    while buf.len() < 4096 {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
            Err(_) => break,
        }
    }
    Some(String::from_utf8_lossy(&buf).into_owned())
}

/// 真实校验 127.0.0.1:18000 是否为 AlphaPulse 健康后端，防止被其它占用同端口进程误判
fn is_backend_alive() -> bool {
    let Some(resp) = http_local_request("GET", "/api/v1/system/health", Duration::from_millis(500))
    else {
        return false;
    };
    let ok_status = resp.starts_with("HTTP/1.1 200") || resp.starts_with("HTTP/1.0 200");
    ok_status && (resp.contains("\"status\"") || resp.contains("AlphaPulse"))
}

/// 退出前先请求后端执行 DuckDB CHECKPOINT 刷盘，最大程度避免 WAL 损坏
fn request_backend_shutdown_prepare() {
    let _ = http_local_request(
        "POST",
        "/api/v1/system/shutdown-prepare",
        Duration::from_millis(1200),
    );
}

fn wait_backend_ready(mut child: Option<&mut Child>, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if is_backend_alive() {
            return true;
        }
        if let Some(proc_ref) = child.as_deref_mut() {
            if let Ok(Some(_)) = proc_ref.try_wait() {
                // 受管子进程已提前异常退出，立即结束轮询避免空等超时
                return is_backend_alive();
            }
        }
        thread::sleep(Duration::from_millis(150));
    }
    is_backend_alive()
}

fn user_alphapulse_home() -> Option<PathBuf> {
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))?;
    Some(PathBuf::from(home).join(".alphapulse"))
}

/// 将受管后端 stdout/stderr 重定向至 ~/.alphapulse/logs/backend.log，便于用户排障
fn open_backend_log_stdio() -> (Stdio, Stdio) {
    let Some(alpha_home) = user_alphapulse_home() else {
        return (Stdio::null(), Stdio::null());
    };
    let log_dir = alpha_home.join("logs");
    if fs::create_dir_all(&log_dir).is_err() {
        return (Stdio::null(), Stdio::null());
    }
    let log_path = log_dir.join("backend.log");
    match OpenOptions::new().create(true).append(true).open(log_path) {
        Ok(out_file) => match out_file.try_clone() {
            Ok(err_file) => (Stdio::from(out_file), Stdio::from(err_file)),
            Err(_) => (Stdio::from(out_file), Stdio::null()),
        },
        Err(_) => (Stdio::null(), Stdio::null()),
    }
}

fn configure_hidden_window(cmd: &mut Command) {
    let (stdout, stderr) = open_backend_log_stdio();
    cmd.stdin(Stdio::null()).stdout(stdout).stderr(stderr);
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        // CREATE_NO_WINDOW：Windows 下静默启动后台服务，不弹出控制台黑框
        cmd.creation_flags(0x0800_0000);
    }
}

/// 按优先级查找本地可执行的 AlphaPulse 后端程序：
/// 1. 环境变量 ALPHAPULSE_BACKEND_BIN；
/// 2. 当前桌面程序同级目录或 resources/backend/；
/// 3. 开发工作区祖先目录或相对目录中的 backend/.venv；
/// 4. 用户级指针文件 ~/.alphapulse/backend_bin（支持安装版客户端免系统环境变量绑定本地工作区）；
/// 5. 常见用户级 CLI 目录（~/.local/bin、/opt/homebrew/bin、/usr/local/bin）与系统 PATH。
fn discover_backend_executables() -> Vec<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    let bin_name = if cfg!(target_os = "windows") {
        "alphapulse.exe"
    } else {
        "alphapulse"
    };

    if let Ok(env_bin) = std::env::var("ALPHAPULSE_BACKEND_BIN") {
        let trimmed = env_bin.trim();
        if !trimmed.is_empty() {
            candidates.push(PathBuf::from(trimmed));
        }
    }

    if let Ok(exe_path) = std::env::current_exe() {
        if let Some(exe_dir) = exe_path.parent() {
            candidates.push(exe_dir.join(bin_name));
            candidates.push(exe_dir.join("backend").join(bin_name));
            candidates.push(exe_dir.join("resources").join("backend").join(bin_name));

            let venv_rel = if cfg!(target_os = "windows") {
                PathBuf::from(".venv").join("Scripts").join(bin_name)
            } else {
                PathBuf::from(".venv").join("bin").join(bin_name)
            };

            // 向上遍历最多 6 层祖先目录，支持从 target/release/ 直接双击启动时自动定位仓库后端
            let mut ancestor = Some(exe_dir);
            for _ in 0..6 {
                if let Some(dir) = ancestor {
                    candidates.push(dir.join("backend").join(&venv_rel));
                    ancestor = dir.parent();
                } else {
                    break;
                }
            }
        }
    }

    let venv_rel = if cfg!(target_os = "windows") {
        PathBuf::from(".venv").join("Scripts").join(bin_name)
    } else {
        PathBuf::from(".venv").join("bin").join(bin_name)
    };
    candidates.push(PathBuf::from("../backend").join(&venv_rel));
    candidates.push(PathBuf::from("../../backend").join(&venv_rel));
    candidates.push(PathBuf::from("backend").join(&venv_rel));

    if let Some(alpha_home) = user_alphapulse_home() {
        let pointer_file = alpha_home.join("backend_bin");
        if let Ok(raw) = fs::read_to_string(pointer_file) {
            for line in raw.lines() {
                let cleaned = line.trim().trim_start_matches('\u{feff}');
                if !cleaned.is_empty() && !cleaned.starts_with('#') {
                    candidates.push(PathBuf::from(cleaned));
                    break;
                }
            }
        }
        if let Some(user_home) = alpha_home.parent() {
            candidates.push(user_home.join(".local").join("bin").join(bin_name));
        }
    }

    #[cfg(not(target_os = "windows"))]
    {
        candidates.push(PathBuf::from("/opt/homebrew/bin").join(bin_name));
        candidates.push(PathBuf::from("/usr/local/bin").join(bin_name));
    }

    candidates
}

fn apply_backend_working_env(cmd: &mut Command, candidate_exe: Option<&PathBuf>) {
    // 1. 若后端位于源码仓库 backend/.venv/{Scripts,bin}/alphapulse，将工作目录设为仓库根目录以复用 .env、data/ 与 plugins/
    if let Some(exe) = candidate_exe {
        if let Some(repo_root) = exe
            .parent()
            .and_then(|p| p.parent())
            .and_then(|p| p.parent())
            .and_then(|p| p.parent())
        {
            if repo_root.join("backend").join("pyproject.toml").is_file() {
                cmd.current_dir(repo_root);
                return;
            }
        }
    }

    // 2. 非源码仓库启动（如安装至 Program Files / Applications）：将工作目录切至可写的 ~/.alphapulse
    if !PathBuf::from("backend").join("pyproject.toml").is_file() {
        if let Some(alpha_home) = user_alphapulse_home() {
            let _ = fs::create_dir_all(&alpha_home);
            cmd.current_dir(&alpha_home);
        }
    }

    // 3. 若桌面安装目录同级附带了 plugins/ 或 resources/plugins/ 且用户未自定义 ALPHAPULSE_PLUGINS_DIR，自动挂载
    if std::env::var_os("ALPHAPULSE_PLUGINS_DIR").is_none() {
        if let Ok(desktop_exe) = std::env::current_exe() {
            if let Some(exe_dir) = desktop_exe.parent() {
                for rel in [exe_dir.join("plugins"), exe_dir.join("resources").join("plugins")] {
                    if rel.is_dir() {
                        cmd.env("ALPHAPULSE_PLUGINS_DIR", rel);
                        break;
                    }
                }
            }
        }
    }
}

fn spawn_local_backend() -> Option<Child> {
    if is_backend_alive() {
        return None;
    }

    let port_str = BACKEND_PORT.to_string();
    let args = ["--host", BACKEND_HOST, "--port", &port_str, "--log-level", "info"];

    for exe in discover_backend_executables() {
        if exe.is_file() {
            let mut cmd = Command::new(&exe);
            cmd.args(args);
            apply_backend_working_env(&mut cmd, Some(&exe));
            configure_hidden_window(&mut cmd);
            if let Ok(child) = cmd.spawn() {
                return Some(child);
            }
        }
    }

    // 兜底：尝试系统 PATH 中已全局安装的 alphapulse CLI
    let fallback_bin = if cfg!(target_os = "windows") {
        "alphapulse.exe"
    } else {
        "alphapulse"
    };
    let mut cmd = Command::new(fallback_bin);
    cmd.args(args);
    apply_backend_working_env(&mut cmd, None);
    configure_hidden_window(&mut cmd);
    cmd.spawn().ok()
}

fn stop_managed_backend(app: &AppHandle) {
    if let Some(state) = app.try_state::<BackendState>() {
        let managed_child = state.child.lock().ok().and_then(|mut guard| guard.take());
        if let Some(mut child) = managed_child {
            // 先通知 FastAPI 优雅落盘 DuckDB CHECKPOINT，再结束子进程
            request_backend_shutdown_prepare();
            thread::sleep(Duration::from_millis(120));
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn show_and_focus_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

/// 通过 CustomEvent 交由前端 React Router 导航，彻底消除字符串拼接注入并保留未保存手记拦截（useBlocker）
fn navigate_main_window(app: &AppHandle, route: &str) {
    show_and_focus_main_window(app);
    if let Some(win) = app.get_webview_window("main") {
        if let Ok(path_json) = serde_json::to_string(route) {
            let script = format!(
                "window.dispatchEvent(new CustomEvent('alphapulse:navigate', {{ detail: {{ path: {path_json} }} }}));"
            );
            let _ = win.eval(&script);
        }
    }
}

#[tauri::command]
fn backend_status(state: tauri::State<'_, BackendState>) -> BackendStatus {
    let managed = state
        .child
        .lock()
        .map(|guard| guard.is_some())
        .unwrap_or(false);
    BackendStatus {
        alive: is_backend_alive(),
        managed,
        endpoint: format!("http://{BACKEND_HOST}:{BACKEND_PORT}"),
    }
}

#[tauri::command]
fn restart_backend(app: AppHandle) -> BackendStatus {
    let Some(state) = app.try_state::<BackendState>() else {
        return BackendStatus {
            alive: is_backend_alive(),
            managed: false,
            endpoint: format!("http://{BACKEND_HOST}:{BACKEND_PORT}"),
        };
    };

    // 并发防重入锁：避免用户快速连点托盘「重启后端」拉起多个冲突进程
    if state
        .restarting
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        let managed = state.child.lock().map(|g| g.is_some()).unwrap_or(false);
        return BackendStatus {
            alive: is_backend_alive(),
            managed,
            endpoint: format!("http://{BACKEND_HOST}:{BACKEND_PORT}"),
        };
    }
    let _reset_guard = AtomicResetGuard(&state.restarting);

    stop_managed_backend(&app);
    thread::sleep(Duration::from_millis(300));
    let mut next_child = spawn_local_backend();
    let alive = wait_backend_ready(next_child.as_mut(), Duration::from_secs(6));
    let child_exited = next_child
        .as_mut()
        .and_then(|c| c.try_wait().ok().flatten())
        .is_some();
    if child_exited {
        next_child = None;
    }
    let managed = next_child.is_some();
    if let Ok(mut guard) = state.child.lock() {
        *guard = next_child;
    }
    BackendStatus {
        alive,
        managed,
        endpoint: format!("http://{BACKEND_HOST}:{BACKEND_PORT}"),
    }
}

#[tauri::command]
fn quit_app(app: AppHandle) {
    if let Some(state) = app.try_state::<BackendState>() {
        state.allow_exit.store(true, Ordering::SeqCst);
    }
    stop_managed_backend(&app);
    app.exit(0);
}

fn setup_system_tray(app: &AppHandle) -> tauri::Result<()> {
    let item_show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
    let item_overview = MenuItem::with_id(app, "nav_overview", "行情首页", true, None::<&str>)?;
    let item_intraday = MenuItem::with_id(app, "nav_intraday", "盘中机会", true, None::<&str>)?;
    let item_auction = MenuItem::with_id(app, "nav_auction", "集合竞价", true, None::<&str>)?;
    let item_review = MenuItem::with_id(app, "nav_review", "每日复盘", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let item_restart = MenuItem::with_id(app, "restart_backend", "重启本地后端服务", true, None::<&str>)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let item_quit = MenuItem::with_id(app, "quit", "彻底退出 AlphaPulse", true, None::<&str>)?;

    let menu = Menu::with_items(
        app,
        &[
            &item_show,
            &item_intraday,
            &item_overview,
            &item_auction,
            &item_review,
            &sep1,
            &item_restart,
            &sep2,
            &item_quit,
        ],
    )?;

    let mut builder = TrayIconBuilder::with_id("alphapulse-tray")
        .menu(&menu)
        .tooltip("AlphaPulse — A 股智能投研终端")
        .show_menu_on_left_click(false)
        .on_menu_event(|app_handle, event| match event.id.as_ref() {
            "show" => show_and_focus_main_window(app_handle),
            "nav_intraday" => navigate_main_window(app_handle, "/intraday"),
            "nav_overview" => navigate_main_window(app_handle, "/"),
            "nav_auction" => navigate_main_window(app_handle, "/auction"),
            "nav_review" => navigate_main_window(app_handle, "/review"),
            "restart_backend" => {
                let handle = app_handle.clone();
                thread::spawn(move || {
                    let _ = restart_backend(handle);
                });
            }
            "quit" => quit_app(app_handle.clone()),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_and_focus_main_window(tray.app_handle());
            }
        });

    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }

    builder.build(app)?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let mut backend_child = spawn_local_backend();
    if backend_child.is_some() {
        // 最多短暂等待 6s 让本地后端完成冷启动（就绪或提前退出会即刻返回），避免首屏闪烁离线提示
        let _ = wait_backend_ready(backend_child.as_mut(), Duration::from_millis(6000));
        if backend_child
            .as_mut()
            .and_then(|c| c.try_wait().ok().flatten())
            .is_some()
        {
            backend_child = None;
        }
    }

    let app = tauri::Builder::default()
        .manage(BackendState {
            child: Mutex::new(backend_child),
            allow_exit: AtomicBool::new(false),
            restarting: AtomicBool::new(false),
        })
        .invoke_handler(tauri::generate_handler![
            backend_status,
            restart_backend,
            quit_app
        ])
        .setup(|app| {
            let _ = setup_system_tray(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            // 点击关闭按钮时默认隐藏至系统托盘继续后台盯盘预警，彻底退出请通过托盘菜单触发
            if let WindowEvent::CloseRequested { api, .. } = event {
                let allow_exit = window
                    .app_handle()
                    .try_state::<BackendState>()
                    .map(|s| s.allow_exit.load(Ordering::SeqCst))
                    .unwrap_or(true);
                if !allow_exit {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("构建 AlphaPulse 桌面端失败");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            stop_managed_backend(app_handle);
        }
    });
}
