//! AlphaPulse 原生桌面端主逻辑（Tauri 2.x）：
//! - 全量一体自包含：优先自动校验并按指纹原子解压安装包内置的便携 Python 后端（零系统 Python/uv 依赖，
//!   彻底绕开 uv trampoline 与 Windows MSI RedirectionTrust 目录联接限制），开发态自动回退至本地工作区后端；
//! - 非阻塞启动：主窗口秒开，后台线程完成首次解压与后端拉起并实时向前端回报阶段状态；
//! - 内置系统托盘常驻与盘中后台守护：点击关闭按钮隐藏至托盘，彻底退出前调用 DuckDB CHECKPOINT 刷盘并精准回收子进程。

mod runtime_bundle;
mod updater;

use serde::Serialize;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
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
const BACKEND_START_WAIT_SECS: u64 = 25;

#[derive(Clone)]
struct BackendRuntimeMeta {
    phase: String,
    message: String,
    bundled: bool,
    log_path: Option<String>,
}

struct BackendState {
    child: Mutex<Option<Child>>,
    lifecycle: BackendLifecycle,
    meta: Mutex<BackendRuntimeMeta>,
}

/// 启动、重启和回收共享同一临界区。退出和更新先发出停止信号，再等待解压或拉起结束。
#[derive(Default)]
struct BackendLifecycle {
    transition: Mutex<()>,
    exiting: AtomicBool,
    updating: AtomicBool,
}

impl BackendLifecycle {
    fn stopping(&self) -> bool {
        self.exiting.load(Ordering::SeqCst) || self.updating.load(Ordering::SeqCst)
    }

    fn begin_start(&self) -> Option<std::sync::MutexGuard<'_, ()>> {
        let guard = self.transition.try_lock().ok()?;
        (!self.stopping()).then_some(guard)
    }

    fn stop(&self, for_update: bool, reap: impl FnOnce()) {
        let reason = if for_update {
            &self.updating
        } else {
            &self.exiting
        };
        reason.store(true, Ordering::SeqCst);
        let _guard = self
            .transition
            .lock()
            .unwrap_or_else(|err| err.into_inner());
        reap();
    }
}

#[derive(Serialize)]
struct BackendStatus {
    alive: bool,
    managed: bool,
    bundled: bool,
    phase: String,
    message: String,
    endpoint: String,
    log_path: Option<String>,
}

struct BackendLaunchSpec {
    program: PathBuf,
    args: Vec<String>,
    working_dir: Option<PathBuf>,
    isolated_python: bool,
    bundled: bool,
    label: String,
}

fn backend_addr() -> SocketAddr {
    SocketAddr::from(([127, 0, 0, 1], BACKEND_PORT))
}

fn backend_endpoint() -> String {
    format!("http://{BACKEND_HOST}:{BACKEND_PORT}")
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
    // 健康响应包含会随业务增长的统计信息。完整读取后再校验 JSON，拒绝截断响应。
    const MAX_RESPONSE: u64 = 64 * 1024;
    let mut buf = Vec::with_capacity(4096);
    stream.take(MAX_RESPONSE + 1).read_to_end(&mut buf).ok()?;
    if buf.len() as u64 > MAX_RESPONSE {
        return None;
    }
    String::from_utf8(buf).ok()
}

fn valid_health_response(response: &str) -> bool {
    let Some((headers, body)) = response.split_once("\r\n\r\n") else {
        return false;
    };
    let mut status = headers.split_whitespace();
    if !matches!(status.next(), Some("HTTP/1.1" | "HTTP/1.0")) || status.next() != Some("200") {
        return false;
    }
    let Ok(info) = serde_json::from_str::<serde_json::Value>(body) else {
        return false;
    };
    info["app"] == "AlphaPulse" && info["schema_epoch"] == 1 && info["status"] == "ok"
}

/// 仅接受同代健康服务，忽略 JSON 序列化的空白和字段顺序差异。
fn is_backend_alive() -> bool {
    // 与桌面引导页的健康检查预算一致，避免首轮数据加载时宿主误报离线。
    http_local_request("GET", "/api/v1/system/health", Duration::from_millis(2500))
        .as_deref()
        .is_some_and(valid_health_response)
}

fn user_alphapulse_home() -> Option<PathBuf> {
    if let Some(path) = std::env::var_os("ALPHAPULSE_V1_HOME_DIR").filter(|p| !p.is_empty()) {
        return Some(PathBuf::from(path));
    }
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))?;
    Some(PathBuf::from(home).join(".alphapulse-v1"))
}

fn desktop_cache_root() -> std::io::Result<PathBuf> {
    #[cfg(target_os = "windows")]
    if let Some(local) = std::env::var_os("LOCALAPPDATA").filter(|p| !p.is_empty()) {
        return Ok(PathBuf::from(local).join("AlphaPulse-v1"));
    }
    user_alphapulse_home()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::NotFound, "无法解析用户目录"))
}

fn backend_log_path() -> Option<PathBuf> {
    Some(user_alphapulse_home()?.join("logs").join("backend.log"))
}

/// 将桌面宿主关键启动诊断写入 ~/.alphapulse-v1/logs/backend.log
fn append_host_log(line: &str) {
    let Some(log_path) = backend_log_path() else {
        return;
    };
    if let Some(parent) = log_path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(log_path) {
        let _ = writeln!(file, "[AlphaPulse Desktop] {line}");
    }
}

/// 提取 backend.log 末尾最后一条非空错误摘要，便于前端提示
fn read_last_log_line() -> Option<String> {
    let log_path = backend_log_path()?;
    let raw = fs::read_to_string(log_path).ok()?;
    raw.lines()
        .rev()
        .map(str::trim)
        .find(|line| !line.is_empty() && !line.starts_with("[AlphaPulse Desktop]"))
        .map(|s| s.chars().take(160).collect())
}

/// 将受管后端 stdout/stderr 重定向至 ~/.alphapulse-v1/logs/backend.log，便于用户排障
fn open_backend_log_stdio() -> (Stdio, Stdio) {
    let Some(log_path) = backend_log_path() else {
        return (Stdio::null(), Stdio::null());
    };
    if let Some(log_dir) = log_path.parent() {
        if fs::create_dir_all(log_dir).is_err() {
            return (Stdio::null(), Stdio::null());
        }
    }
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
    cmd.stdin(Stdio::piped()).stdout(stdout).stderr(stderr);
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        // CREATE_NO_WINDOW：Windows 下静默启动后台服务，不弹出控制台黑框
        cmd.creation_flags(0x0800_0000);
    }
}

fn update_meta(app: &AppHandle, phase: &str, message: impl Into<String>, bundled: Option<bool>) {
    if let Some(state) = app.try_state::<BackendState>() {
        if let Ok(mut meta) = state.meta.lock() {
            meta.phase = phase.to_string();
            meta.message = message.into();
            if let Some(b) = bundled {
                meta.bundled = b;
            }
        }
    }
}

/// 按优先级查找外部/开发态后端可执行程序（仅在无内置便携运行时或环境变量显式覆写时使用）。
fn discover_external_backend_executables() -> Vec<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    let bin_name = if cfg!(target_os = "windows") {
        "alphapulse.exe"
    } else {
        "alphapulse"
    };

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

fn resolve_external_working_dir(candidate_exe: Option<&Path>) -> Option<PathBuf> {
    if let Some(exe) = candidate_exe {
        if let Some(repo_root) = exe
            .parent()
            .and_then(|p| p.parent())
            .and_then(|p| p.parent())
            .and_then(|p| p.parent())
        {
            if repo_root.join("backend").join("pyproject.toml").is_file() {
                return Some(repo_root.to_path_buf());
            }
        }
    }
    if !PathBuf::from("backend").join("pyproject.toml").is_file() {
        if let Some(alpha_home) = user_alphapulse_home() {
            let _ = fs::create_dir_all(&alpha_home);
            return Some(alpha_home);
        }
    }
    None
}

fn default_backend_cli_args() -> Vec<String> {
    vec![
        "--managed-stdin".to_string(),
        "--host".to_string(),
        BACKEND_HOST.to_string(),
        "--port".to_string(),
        BACKEND_PORT.to_string(),
        "--log-level".to_string(),
        "info".to_string(),
    ]
}

/// 按优先级解析本次启动所使用的后端命令：
/// 1. 环境变量 ALPHAPULSE_BACKEND_BIN 显式覆写；
/// 2. 全量一体安装包内置的独立便携 Python 运行时（首次启动自动校验并原子解压）；
/// 3. 仅开发构建可自动查找开发工作区 / 本机已安装的 alphapulse CLI。
fn resolve_launch_spec(app: &AppHandle) -> Result<BackendLaunchSpec, String> {
    let cli_args = default_backend_cli_args();

    // 1. 环境变量显式指定
    if let Ok(env_bin) = std::env::var("ALPHAPULSE_BACKEND_BIN") {
        let trimmed = env_bin.trim();
        if !trimmed.is_empty() {
            let p = PathBuf::from(trimmed);
            if p.is_file() {
                let wd = resolve_external_working_dir(Some(&p));
                return Ok(BackendLaunchSpec {
                    label: format!("ALPHAPULSE_BACKEND_BIN ({})", p.display()),
                    program: p,
                    args: cli_args,
                    working_dir: wd,
                    isolated_python: false,
                    bundled: false,
                });
            }
        }
    }

    // 2. 优先直接命中安装阶段预解压好的同级独立后端（<exe_dir>/runtime，0 毫秒直启）
    let resource_dir = app.path().resource_dir().ok();
    if let Some(preinstalled) = runtime_bundle::locate_preinstalled_runtime(resource_dir.as_deref())
    {
        // 后台静默清理旧版本可能遗留在 %LOCALAPPDATA%\AlphaPulse-v1\rt 的兜底缓存，
        // 以及覆盖升级延迟回收的 <exe_dir>/runtime.old.* / runtime.tmp.* 目录
        thread::spawn(|| {
            runtime_bundle::cleanup_legacy_user_cache_if_unused();
            runtime_bundle::cleanup_stale_preinstalled_runtime_dirs();
        });

        let mut args = vec!["-m".to_string(), "app.cli".to_string()];
        args.extend(cli_args);

        let working_dir = user_alphapulse_home().inspect(|dir| {
            let _ = fs::create_dir_all(dir);
        });

        return Ok(BackendLaunchSpec {
            label: format!(
                "内置预解压后端 v{} ({})",
                preinstalled.version,
                preinstalled.python_exe.display()
            ),
            program: preinstalled.python_exe,
            args,
            working_dir,
            isolated_python: true,
            bundled: true,
        });
    }

    // 3. 兜底：若未走安装器（如绿色拷贝目录或升级异常），首次启动自动校验并原子解压内置归档
    if let Some(locator) = runtime_bundle::locate_bundled_runtime(resource_dir.as_deref()) {
        let prepared = runtime_bundle::ensure_bundled_runtime_ready(&locator, |manifest| {
            let msg = format!(
                "首次启动正在初始化内置后端引擎 (v{})，请稍候…",
                manifest.app_version
            );
            append_host_log(&msg);
            update_meta(app, "extracting", msg, Some(true));
        })
        .map_err(|e| format!("初始化内置后端运行时失败: {e}"))?;

        if prepared.extracted_now {
            append_host_log(&format!(
                "内置后端运行时解压就绪 (v{}): {}",
                prepared.version,
                prepared.runtime_dir.display()
            ));
        }

        let mut args = vec!["-m".to_string(), "app.cli".to_string()];
        args.extend(cli_args);

        let working_dir = user_alphapulse_home().inspect(|dir| {
            let _ = fs::create_dir_all(dir);
        });

        return Ok(BackendLaunchSpec {
            label: format!(
                "内置独立后端 v{} ({})",
                prepared.version,
                prepared.python_exe.display()
            ),
            program: prepared.python_exe,
            args,
            working_dir,
            isolated_python: true,
            bundled: true,
        });
    }

    // 正式包缺少匹配的清单或运行时时不可静默启动系统里的其他版本。
    if !cfg!(debug_assertions) {
        return Err(format!(
            "未找到与桌面端 v{} 匹配的内置后端，请重新安装完整桌面包。",
            env!("CARGO_PKG_VERSION")
        ));
    }

    // 3. 开发态 / 外部已安装后端回退
    for exe in discover_external_backend_executables() {
        if exe.is_file() {
            let wd = resolve_external_working_dir(Some(&exe));
            return Ok(BackendLaunchSpec {
                label: format!("外部后端 ({})", exe.display()),
                program: exe,
                args: cli_args,
                working_dir: wd,
                isolated_python: false,
                bundled: false,
            });
        }
    }

    let fallback_bin = if cfg!(target_os = "windows") {
        "alphapulse.exe"
    } else {
        "alphapulse"
    };
    Ok(BackendLaunchSpec {
        label: format!("系统 PATH ({fallback_bin})"),
        program: PathBuf::from(fallback_bin),
        args: cli_args,
        working_dir: resolve_external_working_dir(None),
        isolated_python: false,
        bundled: false,
    })
}

fn spawn_backend_process(spec: &BackendLaunchSpec) -> Result<Child, String> {
    let mut cmd = Command::new(&spec.program);
    cmd.args(&spec.args);

    if let Some(wd) = &spec.working_dir {
        cmd.current_dir(wd);
    }

    if spec.isolated_python {
        // 严格隔离目标机器可能存在的宿主机 Python/Anaconda 环境变量，保证内置运行时纯净启动
        cmd.env_remove("PYTHONHOME")
            .env_remove("PYTHONPATH")
            .env_remove("VIRTUAL_ENV")
            .env("PYTHONNOUSERSITE", "1")
            .env("PYTHONDONTWRITEBYTECODE", "1")
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8");
    }

    // 官方插件已随运行时打包。用户插件只来自 V1 配置的独立目录。
    configure_hidden_window(&mut cmd);
    cmd.spawn()
        .map_err(|e| format!("拉起后端进程失败 [{}]: {e}", spec.label))
}

#[derive(PartialEq, Debug)]
enum Startup {
    Ready,
    Exited,
    Cancelled,
    TimedOut,
}

fn wait_managed_backend_ready(state: &BackendState, timeout: Duration) -> Startup {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if state.lifecycle.stopping() {
            return Startup::Cancelled;
        }
        if is_backend_alive() {
            return Startup::Ready;
        }
        {
            let mut guard = state.child.lock().unwrap_or_else(|err| err.into_inner());
            if guard
                .as_mut()
                .is_none_or(|child| matches!(child.try_wait(), Ok(Some(_))))
            {
                *guard = None;
                return Startup::Exited;
            }
        }
        thread::sleep(Duration::from_millis(200));
    }
    Startup::TimedOut
}

/// 调用者持有启动互斥锁。只回收宿主启动并持有句柄的子进程。
fn reap_child(state: &BackendState) {
    let child = state
        .child
        .lock()
        .unwrap_or_else(|err| err.into_inner())
        .take();
    let Some(mut child) = child else { return };
    drop(child.stdin.take());
    let deadline = Instant::now() + Duration::from_secs(12);
    while Instant::now() < deadline {
        match child.try_wait() {
            Ok(Some(_)) => return,
            Ok(None) => thread::sleep(Duration::from_millis(80)),
            Err(_) => break,
        }
    }
    append_host_log("后端未在限时内正常退出，执行强制回收");
    let _ = child.kill();
    let _ = child.wait();
}

fn stop_managed_backend(app: &AppHandle) {
    if let Some(state) = app.try_state::<BackendState>() {
        state.lifecycle.stop(false, || reap_child(&state));
    }
}

fn snapshot_backend_status(state: &BackendState) -> BackendStatus {
    let alive = is_backend_alive();
    let mut managed = false;
    let mut child_exited = false;

    if let Ok(mut guard) = state.child.lock() {
        if let Some(child) = guard.as_mut() {
            if matches!(child.try_wait(), Ok(Some(_))) {
                *guard = None;
                child_exited = true;
            } else {
                managed = true;
            }
        }
    }

    let (phase, message, bundled, log_path) = if let Ok(mut meta) = state.meta.lock() {
        if alive {
            if meta.phase != "ready" {
                meta.phase = "ready".to_string();
                meta.message.clear();
            }
        } else if child_exited && meta.phase == "starting" {
            meta.phase = "error".to_string();
            if meta.message.is_empty() {
                meta.message = read_last_log_line()
                    .map(|l| format!("本地后端启动异常退出：{l}"))
                    .unwrap_or_else(|| "本地后端启动异常退出，请查看 backend.log".to_string());
            }
        } else if meta.phase == "ready" {
            // 进程在运行不代表服务可用。下一次探测成功时再恢复就绪。
            meta.phase = if managed { "starting" } else { "offline" }.to_string();
            meta.message = "无法连接本地后端 API，正在自动重试连接…".to_string();
        }
        (
            meta.phase.clone(),
            meta.message.clone(),
            meta.bundled,
            meta.log_path.clone(),
        )
    } else {
        (
            if alive { "ready" } else { "offline" }.to_string(),
            String::new(),
            false,
            None,
        )
    };

    BackendStatus {
        alive,
        managed,
        bundled,
        phase,
        message,
        endpoint: backend_endpoint(),
        log_path,
    }
}

/// 串行执行「按需解压内置运行时 -> 拉起后端 -> 等待健康探针就绪」。
fn start_or_restart_backend_internal(app: &AppHandle, force_restart: bool) -> BackendStatus {
    let Some(state) = app.try_state::<BackendState>() else {
        return BackendStatus {
            alive: is_backend_alive(),
            managed: false,
            bundled: false,
            phase: "offline".to_string(),
            message: String::new(),
            endpoint: backend_endpoint(),
            log_path: backend_log_path().map(|p| p.display().to_string()),
        };
    };

    let Some(_transition) = state.lifecycle.begin_start() else {
        return snapshot_backend_status(&state);
    };

    if force_restart {
        update_meta(app, "starting", "正在重启本地后端服务…", None);
        reap_child(&state);
    }

    if is_backend_alive() {
        update_meta(app, "ready", "", None);
        return snapshot_backend_status(&state);
    }

    if state.lifecycle.stopping() {
        return snapshot_backend_status(&state);
    }
    let spec = match resolve_launch_spec(app) {
        Ok(s) => s,
        Err(err) => {
            append_host_log(&err);
            update_meta(app, "error", err, None);
            return snapshot_backend_status(&state);
        }
    };

    if state.lifecycle.stopping() {
        return snapshot_backend_status(&state);
    }
    let starting_msg = if spec.bundled {
        "正在启动内置后端服务，请稍候…".to_string()
    } else {
        "正在启动本地后端服务，请稍候…".to_string()
    };
    update_meta(app, "starting", starting_msg, Some(spec.bundled));
    append_host_log(&format!("启动后端: {}", spec.label));

    match spawn_backend_process(&spec) {
        Ok(child) => {
            *state.child.lock().unwrap_or_else(|err| err.into_inner()) = Some(child);
            let outcome =
                wait_managed_backend_ready(&state, Duration::from_secs(BACKEND_START_WAIT_SECS));
            match outcome {
                Startup::Ready => update_meta(app, "ready", "", Some(spec.bundled)),
                Startup::Cancelled => reap_child(&state),
                Startup::Exited | Startup::TimedOut => {
                    let message = if outcome == Startup::TimedOut {
                        reap_child(&state);
                        format!(
                            "本地后端在 {BACKEND_START_WAIT_SECS} 秒内未就绪，请查看 backend.log"
                        )
                    } else {
                        read_last_log_line()
                            .map(|line| format!("本地后端启动失败：{line}"))
                            .unwrap_or_else(|| {
                                "本地后端进程意外退出，请查看 backend.log".to_string()
                            })
                    };
                    append_host_log(&message);
                    update_meta(app, "error", message, Some(spec.bundled));
                }
            }
        }
        Err(err) => {
            append_host_log(&err);
            update_meta(app, "error", err, Some(spec.bundled));
        }
    }

    snapshot_backend_status(&state)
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
async fn backend_status(app: AppHandle) -> Result<BackendStatus, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(state) = app.try_state::<BackendState>() {
            snapshot_backend_status(&state)
        } else {
            BackendStatus {
                alive: is_backend_alive(),
                managed: false,
                bundled: false,
                phase: "offline".to_string(),
                message: String::new(),
                endpoint: backend_endpoint(),
                log_path: backend_log_path().map(|p| p.display().to_string()),
            }
        }
    })
    .await
    .map_err(|e| format!("查询本地后端状态任务失败: {e}"))
}

#[tauri::command]
async fn restart_backend(app: AppHandle) -> Result<BackendStatus, String> {
    tauri::async_runtime::spawn_blocking(move || start_or_restart_backend_internal(&app, true))
        .await
        .map_err(|e| format!("重启本地后端任务失败: {e}"))
}

#[tauri::command]
fn quit_app(app: AppHandle) {
    stop_managed_backend(&app);
    app.exit(0);
}

#[tauri::command]
fn window_start_dragging(window: tauri::Window) {
    let _ = window.start_dragging();
}

#[tauri::command]
fn window_minimize(window: tauri::Window) {
    let _ = window.minimize();
}

#[tauri::command]
fn window_toggle_maximize(window: tauri::Window) -> bool {
    let maximized = window.is_maximized().unwrap_or(false);
    if maximized {
        let _ = window.unmaximize();
        false
    } else {
        let _ = window.maximize();
        true
    }
}

#[tauri::command]
fn window_is_maximized(window: tauri::Window) -> bool {
    window.is_maximized().unwrap_or(false)
}

#[tauri::command]
fn window_close(window: tauri::Window) {
    let _ = window.close();
}

#[tauri::command]
fn desktop_update_status(app: AppHandle) -> Result<updater::UpdateStatus, String> {
    let state = app
        .try_state::<updater::UpdaterState>()
        .ok_or_else(|| "更新服务未初始化".to_string())?;
    Ok(state.snapshot())
}

#[tauri::command]
fn desktop_update_set_config(
    app: AppHandle,
    auto_update_enabled: bool,
) -> Result<updater::UpdateStatus, String> {
    updater::update_config(&app, auto_update_enabled)
}

#[tauri::command]
async fn desktop_update_check(app: AppHandle) -> Result<updater::UpdateStatus, String> {
    tauri::async_runtime::spawn_blocking(move || updater::check_for_updates(&app, false))
        .await
        .map_err(|e| format!("检查更新任务执行失败: {e}"))
}

#[tauri::command]
async fn desktop_update_download(app: AppHandle) -> Result<updater::UpdateStatus, String> {
    tauri::async_runtime::spawn_blocking(move || updater::download_latest_update(&app))
        .await
        .map_err(|e| format!("下载更新任务执行失败: {e}"))
}

#[tauri::command]
fn desktop_update_cancel_download(app: AppHandle) -> updater::UpdateStatus {
    updater::cancel_active_download(&app)
}

#[tauri::command]
async fn desktop_update_install(app: AppHandle) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<BackendState>();
        let mut paused = false;
        let result = updater::install_ready_update(&app, |_| {
            state.lifecycle.stop(true, || reap_child(&state));
            paused = true;
        });
        if result.is_err() && paused {
            // 启动安装器失败时恢复工作台，同时保留用户并发发出的退出意图。
            state.lifecycle.updating.store(false, Ordering::SeqCst);
            let _ = start_or_restart_backend_internal(&app, false);
        }
        result
    })
    .await
    .map_err(|e| format!("安装更新任务执行失败: {e}"))?
}

#[tauri::command]
fn desktop_update_skip_version(
    app: AppHandle,
    version: Option<String>,
) -> Result<updater::UpdateStatus, String> {
    updater::skip_version(&app, version)
}

#[tauri::command]
fn desktop_open_releases_page(url: Option<String>) -> Result<(), String> {
    updater::open_releases_page(url)
}

fn setup_system_tray(app: &AppHandle) -> tauri::Result<()> {
    let item_show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
    let item_overview = MenuItem::with_id(app, "nav_overview", "市场总览", true, None::<&str>)?;
    let item_intraday = MenuItem::with_id(app, "nav_intraday", "盘中实战", true, None::<&str>)?;
    let item_auction = MenuItem::with_id(app, "nav_auction", "集合竞价", true, None::<&str>)?;
    let item_review = MenuItem::with_id(app, "nav_review", "复盘进化", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let item_check_update =
        MenuItem::with_id(app, "check_update", "检查程序更新", true, None::<&str>)?;
    let item_restart = MenuItem::with_id(
        app,
        "restart_backend",
        "重启本地后端服务",
        true,
        None::<&str>,
    )?;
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
            &item_check_update,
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
            "check_update" => {
                navigate_main_window(app_handle, "/settings?tab=settings#desktop-update");
                let handle = app_handle.clone();
                thread::spawn(move || {
                    let _ = updater::check_for_updates(&handle, false);
                });
            }
            "restart_backend" => {
                let handle = app_handle.clone();
                thread::spawn(move || {
                    let _ = start_or_restart_backend_internal(&handle, true);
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

/// 处理由 NSIS / WiX 安装器调用的无窗口 CLI 维护命令（不启动 GUI 与后端）：
/// - `--prepare-runtime [--target <dir>] [--remove-archive] [--defer-old-cleanup]`：安装阶段将内置后端预解压至安装目录；
/// - `--cleanup-runtime [--target <dir>]`：卸载阶段清理预解压目录。
pub fn try_handle_cli_maintenance() -> Option<i32> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let is_prepare = args.iter().any(|a| a == "--prepare-runtime");
    let is_cleanup = args.iter().any(|a| a == "--cleanup-runtime");
    if !is_prepare && !is_cleanup {
        return None;
    }

    let mut target_override: Option<PathBuf> = None;
    let mut remove_archive = false;
    let mut defer_old_cleanup = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--target" => {
                if let Some(val) = args.get(i + 1) {
                    let trimmed = val.trim();
                    if !trimmed.is_empty() {
                        target_override = Some(PathBuf::from(trimmed));
                    }
                    i += 1;
                }
            }
            "--remove-archive" => remove_archive = true,
            "--defer-old-cleanup" => defer_old_cleanup = true,
            _ => {}
        }
        i += 1;
    }

    let target_dir =
        match target_override.or_else(|| runtime_bundle::default_preinstalled_runtime_dir().ok()) {
            Some(dir) => dir,
            None => {
                append_host_log("维护命令失败：无法解析目标运行时目录");
                return Some(1);
            }
        };

    if is_prepare {
        let Some(locator) = runtime_bundle::locate_bundled_runtime(None) else {
            // 若安装目录已是预解压态（归档已清理），校验是否就绪即可
            if runtime_bundle::locate_preinstalled_runtime(None).is_some() {
                return Some(0);
            }
            append_host_log("安装期预解压跳过：未找到内置后端归档 backend-runtime.tar.gz");
            return Some(1);
        };
        let started = Instant::now();
        return match runtime_bundle::prepare_runtime_into_dir(
            &locator,
            &target_dir,
            remove_archive,
            defer_old_cleanup,
        ) {
            Ok(prepared) => {
                append_host_log(&format!(
                    "安装期预解压完成 (v{}, {:.2}s, remove_archive={remove_archive}, defer_old_cleanup={defer_old_cleanup}): {}",
                    prepared.version,
                    started.elapsed().as_secs_f64(),
                    prepared.runtime_dir.display()
                ));
                Some(0)
            }
            Err(err) => {
                append_host_log(&format!("安装期预解压失败: {err}"));
                Some(1)
            }
        };
    }

    if is_cleanup {
        return match runtime_bundle::cleanup_runtime_dir(&target_dir) {
            Ok(()) => {
                append_host_log(&format!(
                    "卸载期已清理预解压运行时: {}",
                    target_dir.display()
                ));
                Some(0)
            }
            Err(err) => {
                append_host_log(&format!("卸载期清理运行时失败: {err}"));
                Some(1)
            }
        };
    }

    None
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let initial_alive = is_backend_alive();
    let initial_meta = BackendRuntimeMeta {
        phase: if initial_alive { "ready" } else { "starting" }.to_string(),
        message: if initial_alive {
            String::new()
        } else {
            "正在准备本地后端服务，请稍候…".to_string()
        },
        bundled: false,
        log_path: backend_log_path().map(|p| p.display().to_string()),
    };

    let app = tauri::Builder::default()
        .manage(BackendState {
            child: Mutex::new(None),
            lifecycle: BackendLifecycle::default(),
            meta: Mutex::new(initial_meta),
        })
        .manage(updater::UpdaterState::new())
        .invoke_handler(tauri::generate_handler![
            backend_status,
            restart_backend,
            quit_app,
            window_start_dragging,
            window_minimize,
            window_toggle_maximize,
            window_is_maximized,
            window_close,
            desktop_update_status,
            desktop_update_set_config,
            desktop_update_check,
            desktop_update_download,
            desktop_update_cancel_download,
            desktop_update_install,
            desktop_update_skip_version,
            desktop_open_releases_page
        ])
        .setup(|app| {
            let _ = setup_system_tray(app.handle());
            // 后台线程非阻塞准备（按需解压内置运行时）并拉起本地后端，确保主窗口秒开不假死
            let handle = app.handle().clone();
            thread::spawn(move || {
                let _ = start_or_restart_backend_internal(&handle, false);
            });
            // 启动桌面端后台自动更新巡检（严格遵循用户在设置中的 auto_update_enabled 开关）
            updater::spawn_auto_update_loop(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            // 点击关闭按钮时默认隐藏至系统托盘继续后台盯盘预警，彻底退出请通过托盘菜单触发
            if let WindowEvent::CloseRequested { api, .. } = event {
                let allow_exit = window
                    .app_handle()
                    .try_state::<BackendState>()
                    .map(|s| s.lifecycle.exiting.load(Ordering::SeqCst))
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

#[cfg(test)]
mod lifecycle_tests {
    use super::{BackendLifecycle, Ordering};
    use std::sync::atomic::AtomicBool;
    use std::thread;

    #[test]
    fn exit_or_install_while_unpacking_cannot_leave_a_child() {
        for update in [false, true] {
            let lifecycle = BackendLifecycle::default();
            let reaped = AtomicBool::new(false);
            thread::scope(|scope| {
                let unpacking = lifecycle.begin_start().unwrap();
                assert!(lifecycle.begin_start().is_none());
                let closing = scope.spawn(|| {
                    lifecycle.stop(update, || reaped.store(true, Ordering::SeqCst));
                });
                while !lifecycle.stopping() {
                    thread::yield_now();
                }
                // 解压线程能看到停止请求。回收与安装不能越过解压临界区。
                assert!(!reaped.load(Ordering::SeqCst));
                drop(unpacking);
                closing.join().unwrap();
                assert!(reaped.load(Ordering::SeqCst));
                assert!(lifecycle.begin_start().is_none());
                lifecycle.updating.store(false, Ordering::SeqCst);
                assert_eq!(lifecycle.begin_start().is_some(), update);
            });
        }
    }

    #[test]
    fn failed_update_does_not_cancel_a_concurrent_exit() {
        let lifecycle = BackendLifecycle::default();
        lifecycle.stop(true, || {});
        lifecycle.stop(false, || {});
        lifecycle.updating.store(false, Ordering::SeqCst);
        assert!(lifecycle.begin_start().is_none());
    }
}

#[cfg(test)]
mod health_tests {
    use super::valid_health_response;

    #[test]
    fn accepts_v1_health_independent_of_json_layout() {
        let compact = r#"{"app":"AlphaPulse","status":"ok","schema_epoch":1}"#;
        let spaced = r#"{"schema_epoch": 1, "status": "ok", "app": "AlphaPulse"}"#;
        for body in [compact, spaced] {
            assert!(valid_health_response(&format!(
                "HTTP/1.1 200 OK\r\n\r\n{body}"
            )));
        }
    }

    #[test]
    fn rejects_unrelated_or_incomplete_health_responses() {
        for body in [
            r#"{"schema_epoch":3,"status":"ok","app":"AlphaPulse"}"#,
            r#"{"schema_epoch":30,"status":"ok","app":"AlphaPulse"}"#,
            r#"{"schema_epoch":1,"status":"ok","app":"Other","name":"AlphaPulse"}"#,
            r#"{"schema_epoch":1,"status":"offline","app":"AlphaPulse"}"#,
            r#"{"schema_epoch":1,"status":"ok","app":"AlphaPulse""#,
        ] {
            assert!(!valid_health_response(&format!(
                "HTTP/1.1 200 OK\r\n\r\n{body}"
            )));
        }
        let body = r#"{"app":"AlphaPulse","status":"ok","schema_epoch":1}"#;
        assert!(!valid_health_response(&format!(
            "HTTP/1.1 503 Busy\r\n\r\n{body}"
        )));
    }
}
