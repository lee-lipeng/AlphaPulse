//! AlphaPulse 原生桌面端主逻辑（Tauri 2.x）：
//! - 启动时自动探测 127.0.0.1:18000 本地后端，未运行时按优先级自动静默拉起（Windows 隐藏黑框）并等待就绪；
//! - 内置系统托盘常驻与盘中后台守护：点击关闭按钮隐藏至托盘，盘中定时竞价定格与风控预警不中断；
//! - 支持托盘一键唤醒、快速直达核心工作台、重启本地后端与彻底退出（优雅回收子进程）。

use serde::Serialize;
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

fn is_backend_alive() -> bool {
    TcpStream::connect_timeout(&backend_addr(), Duration::from_millis(300)).is_ok()
}

fn wait_backend_ready(timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if is_backend_alive() {
            return true;
        }
        thread::sleep(Duration::from_millis(200));
    }
    is_backend_alive()
}

fn configure_hidden_window(cmd: &mut Command) {
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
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
/// 3. 开发工作区 ../backend/.venv 或 ../../backend/.venv；
/// 4. 系统 PATH 中的 alphapulse 命令。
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

    candidates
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
            // 若命中仓库内 backend/.venv/Scripts/alphapulse.exe，将工作目录设为仓库根目录以便加载 .env
            if let Some(repo_root) = exe
                .parent()
                .and_then(|p| p.parent())
                .and_then(|p| p.parent())
                .and_then(|p| p.parent())
            {
                if repo_root.join("backend").is_dir() {
                    cmd.current_dir(repo_root);
                }
            }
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
    configure_hidden_window(&mut cmd);
    cmd.spawn().ok()
}

fn stop_managed_backend(app: &AppHandle) {
    if let Some(state) = app.try_state::<BackendState>() {
        if let Ok(mut guard) = state.child.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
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

fn navigate_main_window(app: &AppHandle, route: &str) {
    show_and_focus_main_window(app);
    if let Some(win) = app.get_webview_window("main") {
        let safe_route = route.replace('\'', "");
        let script = format!(
            "if (window.location.pathname !== '{r}') {{ window.history.pushState({{}}, '', '{r}'); window.dispatchEvent(new PopStateEvent('popstate')); }}",
            r = safe_route
        );
        let _ = win.eval(&script);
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
    stop_managed_backend(&app);
    thread::sleep(Duration::from_millis(300));
    let next_child = spawn_local_backend();
    let managed = next_child.is_some();
    if let Some(state) = app.try_state::<BackendState>() {
        if let Ok(mut guard) = state.child.lock() {
            *guard = next_child;
        }
    }
    let alive = wait_backend_ready(Duration::from_secs(4));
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
    let item_intraday = MenuItem::with_id(app, "nav_intraday", "盘中实战策略台", true, None::<&str>)?;
    let item_overview = MenuItem::with_id(app, "nav_overview", "市场全景", true, None::<&str>)?;
    let item_auction = MenuItem::with_id(app, "nav_auction", "集合竞价与盘前作战", true, None::<&str>)?;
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
    let backend_child = spawn_local_backend();
    if backend_child.is_some() {
        // 最多短暂等待 4s 让本地后端完成冷启动，避免首屏闪烁离线提示
        let _ = wait_backend_ready(Duration::from_millis(4000));
    }

    let app = tauri::Builder::default()
        .manage(BackendState {
            child: Mutex::new(backend_child),
            allow_exit: AtomicBool::new(false),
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
