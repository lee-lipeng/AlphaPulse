//! AlphaPulse 桌面端自动更新引擎（对接 GitHub Releases，零新增第三方依赖）：
//! - 更新源固定指向 `https://github.com/lee-lipeng/AlphaPulse/releases`；
//! - 双通道版本探测：优先请求 GitHub Releases REST API（获取完整版本说明与资产元信息），
//!   遇到未认证 API 限流（403/429）或 5xx 时自动降级至 `releases/latest` 重定向 + `expanded_assets`，
//!   保证共享代理 / NAT 出口 IP 环境下仍可稳定检出最新版本；
//! - 传输与完整性安全：Windows 侧基于原生 WinHTTP（自动继承系统代理 / PAC 与环境变量代理），
//!   严格限制 HTTPS 与 GitHub 可信下载域名，流式下载同时计算 SHA-256 并对接 `SHA256SUMS.txt` 校验；
//! - 尊重用户选择：配置持久化于 `~/.alphapulse/desktop-update.json`，默认关闭自动更新；
//!   开启后自动检测最新版本并在后台静默下载与校验，就绪后在右上角提示安装，确认后先优雅落盘 DuckDB 再原地覆盖升级重启。

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::cmp::Ordering as CmpOrdering;
use std::ffi::OsString;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager};

pub const GITHUB_OWNER: &str = "lee-lipeng";
pub const GITHUB_REPO: &str = "AlphaPulse";
pub const GITHUB_RELEASES_URL: &str = "https://github.com/lee-lipeng/AlphaPulse/releases";
const GITHUB_LATEST_API_URL: &str =
    "https://api.github.com/repos/lee-lipeng/AlphaPulse/releases/latest";
const GITHUB_LATEST_WEB_URL: &str = "https://github.com/lee-lipeng/AlphaPulse/releases/latest";
const GITHUB_DOWNLOAD_PREFIX: &str = "https://github.com/lee-lipeng/AlphaPulse/releases/download/";

const UPDATE_CONFIG_FILENAME: &str = "desktop-update.json";
const AUTO_CHECK_INITIAL_DELAY_SECS: u64 = 8;
const AUTO_CHECK_INTERVAL_SECS: u64 = 6 * 60 * 60;
const MAX_REDIRECT_HOPS: usize = 8;
const MAX_API_BODY_BYTES: usize = 4 * 1024 * 1024;
const MAX_CHECKSUM_BODY_BYTES: usize = 256 * 1024;
const MAX_RELEASE_NOTES_CHARS: usize = 8_000;

/// 持久化于 `~/.alphapulse/desktop-update.json` 的桌面端自动更新偏好配置
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct UpdateConfig {
    /// 是否开启程序自动更新（默认 false；开启后自动检测最新版本并后台静默下载校验，就绪后提示安装）
    #[serde(default)]
    pub auto_update_enabled: bool,
    /// 用户主动忽略的目标版本号（自动检查时跳过，手动检查不受限）
    #[serde(default)]
    pub skipped_version: Option<String>,
    /// 最近一次完成版本检查的 UTC ISO-8601 时间戳
    #[serde(default)]
    pub last_checked_at: Option<String>,
}

impl Default for UpdateConfig {
    fn default() -> Self {
        Self {
            auto_update_enabled: false,
            skipped_version: None,
            last_checked_at: None,
        }
    }
}

/// 从 GitHub Releases 解析出的新版本元数据与当前平台安装包信息
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ReleaseInfo {
    pub version: String,
    pub tag_name: String,
    pub name: String,
    pub body: String,
    pub published_at: Option<String>,
    pub html_url: String,
    pub asset_name: Option<String>,
    pub asset_size: Option<u64>,
    pub asset_download_url: Option<String>,
    pub checksums_url: Option<String>,
}

/// 暴露给前端渲染与轮询的桌面端更新完整状态快照
#[derive(Debug, Clone, Serialize)]
pub struct UpdateStatus {
    pub current_version: String,
    pub releases_url: String,
    pub config: UpdateConfig,
    /// idle | checking | up_to_date | available | downloading | verifying | ready | installing | error
    pub phase: String,
    pub message: String,
    pub latest_release: Option<ReleaseInfo>,
    pub downloaded_bytes: u64,
    pub total_bytes: u64,
    pub downloaded_file: Option<String>,
    pub sha256_verified: bool,
    pub sha256_expected: Option<String>,
    pub last_error: Option<String>,
}

struct UpdaterInner {
    config: UpdateConfig,
    phase: String,
    message: String,
    latest_release: Option<ReleaseInfo>,
    downloaded_bytes: u64,
    total_bytes: u64,
    downloaded_file: Option<PathBuf>,
    sha256_verified: bool,
    sha256_expected: Option<String>,
    last_error: Option<String>,
}

/// Tauri 托管的线程安全更新状态机
pub struct UpdaterState {
    inner: Mutex<UpdaterInner>,
    busy: AtomicBool,
    cancel_download: Arc<AtomicBool>,
}

struct AtomicResetGuard<'a>(&'a AtomicBool);
impl Drop for AtomicResetGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

#[derive(Debug, Clone)]
struct RawReleaseAsset {
    name: String,
    size: Option<u64>,
    download_url: String,
}

#[derive(Debug, Clone)]
struct RawRelease {
    tag_name: String,
    name: String,
    body: String,
    published_at: Option<String>,
    html_url: String,
    assets: Vec<RawReleaseAsset>,
}

#[derive(Debug, Deserialize)]
struct GithubApiRelease {
    tag_name: String,
    #[serde(default)]
    name: Option<String>,
    #[serde(default)]
    body: Option<String>,
    #[serde(default)]
    published_at: Option<String>,
    #[serde(default)]
    html_url: Option<String>,
    #[serde(default)]
    draft: bool,
    #[serde(default)]
    prerelease: bool,
    #[serde(default)]
    assets: Vec<GithubApiAsset>,
}

#[derive(Debug, Deserialize)]
struct GithubApiAsset {
    name: String,
    #[serde(default)]
    size: Option<u64>,
    browser_download_url: String,
}

/// 语义化版本号解析结构（支持 `v2.0.0`、`2.1.0-beta.1`、`2.1.0+build.5`）
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SemVer {
    pub major: u64,
    pub minor: u64,
    pub patch: u64,
    pub prerelease: Vec<String>,
}

impl SemVer {
    pub fn parse(raw: &str) -> Option<Self> {
        let trimmed = raw.trim();
        let stripped = trimmed
            .strip_prefix('v')
            .or_else(|| trimmed.strip_prefix('V'))
            .unwrap_or(trimmed);
        // 丢弃 +build 元数据
        let without_build = stripped.split('+').next()?;
        let (core, pre_str) = match without_build.split_once('-') {
            Some((c, p)) => (c, Some(p)),
            None => (without_build, None),
        };
        let mut parts = core.split('.');
        let major = parts.next()?.parse::<u64>().ok()?;
        let minor = parts.next()?.parse::<u64>().ok()?;
        let patch = match parts.next() {
            Some(p) => p.parse::<u64>().ok()?,
            None => 0,
        };
        if parts.next().is_some() {
            return None;
        }
        let prerelease = match pre_str {
            Some(p) if !p.trim().is_empty() => p
                .split('.')
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .collect(),
            _ => Vec::new(),
        };
        Some(Self {
            major,
            minor,
            patch,
            prerelease,
        })
    }

    pub fn normalized(&self) -> String {
        if self.prerelease.is_empty() {
            format!("{}.{}.{}", self.major, self.minor, self.patch)
        } else {
            format!(
                "{}.{}.{}-{}",
                self.major,
                self.minor,
                self.patch,
                self.prerelease.join(".")
            )
        }
    }
}

impl Ord for SemVer {
    fn cmp(&self, other: &Self) -> CmpOrdering {
        (self.major, self.minor, self.patch)
            .cmp(&(other.major, other.minor, other.patch))
            .then_with(|| match (self.prerelease.is_empty(), other.prerelease.is_empty()) {
                (true, true) => CmpOrdering::Equal,
                (true, false) => CmpOrdering::Greater,
                (false, true) => CmpOrdering::Less,
                (false, false) => {
                    for (a, b) in self.prerelease.iter().zip(other.prerelease.iter()) {
                        let ord = match (a.parse::<u64>(), b.parse::<u64>()) {
                            (Ok(na), Ok(nb)) => na.cmp(&nb),
                            (Ok(_), Err(_)) => CmpOrdering::Less,
                            (Err(_), Ok(_)) => CmpOrdering::Greater,
                            (Err(_), Err(_)) => a.cmp(b),
                        };
                        if ord != CmpOrdering::Equal {
                            return ord;
                        }
                    }
                    self.prerelease.len().cmp(&other.prerelease.len())
                }
            })
    }
}

impl PartialOrd for SemVer {
    fn partial_cmp(&self, other: &Self) -> Option<CmpOrdering> {
        Some(self.cmp(other))
    }
}

pub fn is_newer_version(remote: &str, current: &str) -> bool {
    match (SemVer::parse(remote), SemVer::parse(current)) {
        (Some(r), Some(c)) => r > c,
        _ => false,
    }
}

pub fn current_app_version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

/// 零外部依赖 UTC ISO-8601 时间戳（例如 `2026-12-28T02:30:15Z`）
fn utc_now_iso8601() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    format_unix_secs_utc(secs)
}

fn format_unix_secs_utc(unix_secs: u64) -> String {
    let days = (unix_secs / 86_400) as i64;
    let rem = unix_secs % 86_400;
    let hour = rem / 3_600;
    let minute = (rem % 3_600) / 60;
    let second = rem % 60;

    // Howard Hinnant 公历转换算法（无闰年偏差）
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let y = (yoe as i64) + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = y + i64::from(month <= 2);

    format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}Z")
}

fn user_alphapulse_home() -> Option<PathBuf> {
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))?;
    Some(PathBuf::from(home).join(".alphapulse"))
}

fn update_config_path() -> Option<PathBuf> {
    Some(user_alphapulse_home()?.join(UPDATE_CONFIG_FILENAME))
}

/// 更新安装包暂存目录（优先 `%LOCALAPPDATA%\AlphaPulse\updates`，回退 `~/.alphapulse/updates`）
pub fn updates_cache_dir() -> io::Result<PathBuf> {
    #[cfg(target_os = "windows")]
    {
        if let Some(local_app_data) = std::env::var_os("LOCALAPPDATA") {
            let p = PathBuf::from(local_app_data);
            if !p.as_os_str().is_empty() {
                return Ok(p.join("AlphaPulse").join("updates"));
            }
        }
    }
    let home = user_alphapulse_home()
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "无法解析用户目录"))?;
    Ok(home.join("updates"))
}

fn load_config_from_path(path: &Path) -> UpdateConfig {
    let Ok(raw) = fs::read_to_string(path) else {
        return UpdateConfig::default();
    };
    serde_json::from_str::<UpdateConfig>(&raw).unwrap_or_default()
}

fn save_config_to_path(path: &Path, config: &UpdateConfig) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("创建配置目录失败: {e}"))?;
    }
    let json =
        serde_json::to_string_pretty(config).map_err(|e| format!("序列化更新配置失败: {e}"))?;
    let tmp = path.with_extension(format!("json.tmp.{}", std::process::id()));
    fs::write(&tmp, json.as_bytes()).map_err(|e| format!("写入临时更新配置失败: {e}"))?;
    if path.exists() {
        let _ = fs::remove_file(path);
    }
    fs::rename(&tmp, path).map_err(|e| {
        let _ = fs::remove_file(&tmp);
        format!("原子落盘更新配置失败: {e}")
    })
}

fn load_update_config() -> UpdateConfig {
    update_config_path()
        .map(|p| load_config_from_path(&p))
        .unwrap_or_default()
}

fn save_update_config(config: &UpdateConfig) -> Result<(), String> {
    let path = update_config_path().ok_or_else(|| "无法定位用户配置目录".to_string())?;
    save_config_to_path(&path, config)
}

impl UpdaterState {
    pub fn new() -> Self {
        let config = load_update_config();
        Self {
            inner: Mutex::new(UpdaterInner {
                config,
                phase: "idle".to_string(),
                message: String::new(),
                latest_release: None,
                downloaded_bytes: 0,
                total_bytes: 0,
                downloaded_file: None,
                sha256_verified: false,
                sha256_expected: None,
                last_error: None,
            }),
            busy: AtomicBool::new(false),
            cancel_download: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn snapshot(&self) -> UpdateStatus {
        let guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        UpdateStatus {
            current_version: current_app_version().to_string(),
            releases_url: GITHUB_RELEASES_URL.to_string(),
            config: guard.config.clone(),
            phase: guard.phase.clone(),
            message: guard.message.clone(),
            latest_release: guard.latest_release.clone(),
            downloaded_bytes: guard.downloaded_bytes,
            total_bytes: guard.total_bytes,
            downloaded_file: guard
                .downloaded_file
                .as_ref()
                .map(|p| p.display().to_string()),
            sha256_verified: guard.sha256_verified,
            sha256_expected: guard.sha256_expected.clone(),
            last_error: guard.last_error.clone(),
        }
    }
}

/// 通过 CustomEvent 将更新状态实时推送到主窗口（对 JS 特殊字符进行安全转义）
pub fn emit_update_state(app: &AppHandle, status: &UpdateStatus) {
    let Some(win) = app.get_webview_window("main") else {
        return;
    };
    let Ok(raw_json) = serde_json::to_string(status) else {
        return;
    };
    let safe_json = raw_json
        .replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029");
    let script = format!(
        "window.dispatchEvent(new CustomEvent('alphapulse:update-state', {{ detail: {safe_json} }}));"
    );
    let _ = win.eval(&script);
}

fn mutate_and_emit<F>(app: &AppHandle, mutator: F) -> UpdateStatus
where
    F: FnOnce(&mut UpdaterInner),
{
    let Some(state) = app.try_state::<UpdaterState>() else {
        return UpdaterState::new().snapshot();
    };
    {
        let mut guard = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        mutator(&mut guard);
    }
    let snap = state.snapshot();
    emit_update_state(app, &snap);
    snap
}

/// 严格解析 HTTPS URL（禁止非 https 协议、用户信息与非法控制字符）
#[derive(Debug, Clone, PartialEq, Eq)]
struct ParsedHttpsUrl {
    host: String,
    port: u16,
    path_and_query: String,
}

fn parse_https_url(raw: &str) -> Result<ParsedHttpsUrl, String> {
    let trimmed = raw.trim();
    let rest = trimmed
        .strip_prefix("https://")
        .ok_or_else(|| format!("仅允许 HTTPS 安全更新链接: {trimmed}"))?;
    if rest.is_empty()
        || rest
            .chars()
            .any(|c| c.is_control() || c.is_whitespace())
    {
        return Err("更新链接包含非法字符".to_string());
    }
    let (authority, path_raw) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, "/"),
    };
    // 剥离 fragment (#...)
    let path_and_query = path_raw.split('#').next().unwrap_or("/").to_string();
    if authority.contains('@') || authority.is_empty() {
        return Err("更新链接主机段不合法".to_string());
    }
    let (host, port) = if let Some((h, p_str)) = authority.rsplit_once(':') {
        let port = p_str
            .parse::<u16>()
            .map_err(|_| format!("更新链接端口不合法: {p_str}"))?;
        (h.to_ascii_lowercase(), port)
    } else {
        (authority.to_ascii_lowercase(), 443)
    };
    if host.is_empty() || !host.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-')
    {
        return Err(format!("更新链接域名不合法: {host}"));
    }
    Ok(ParsedHttpsUrl {
        host,
        port,
        path_and_query,
    })
}

/// 校验下载与重定向目标主机，仅放行 GitHub 官方与官方发布 CDN 域名
fn is_trusted_github_host(host: &str) -> bool {
    let h = host.to_ascii_lowercase();
    h == "github.com"
        || h == "api.github.com"
        || h.ends_with(".github.com")
        || h.ends_with(".githubusercontent.com")
}

/// 校验要在外部浏览器中打开的发布页链接，严格限定在本仓库 Releases 路径下
pub fn is_trusted_releases_page_url(raw: &str) -> bool {
    let trimmed = raw.trim();
    if trimmed == GITHUB_RELEASES_URL {
        return true;
    }
    if let Some(rest) = trimmed.strip_prefix(&format!("{GITHUB_RELEASES_URL}/")) {
        return !rest.is_empty()
            && !rest.contains("..")
            && !rest.chars().any(|c| c.is_control() || c.is_whitespace());
    }
    false
}

/// 严格清洗发布包文件名，拦截路径穿越与目录分隔符
pub fn sanitize_asset_filename(name: &str) -> Result<String, String> {
    let trimmed = name.trim();
    if trimmed.is_empty()
        || trimmed == "."
        || trimmed == ".."
        || trimmed.contains('/')
        || trimmed.contains('\\')
        || trimmed.contains("..")
        || trimmed.contains(':')
        || trimmed.chars().any(|c| c.is_control())
    {
        return Err(format!("安装包文件名不安全: {name}"));
    }
    Ok(trimmed.to_string())
}

fn resolve_redirect_url(current: &ParsedHttpsUrl, location: &str) -> Result<String, String> {
    let loc = location.trim();
    if loc.starts_with("https://") {
        let parsed = parse_https_url(loc)?;
        if !is_trusted_github_host(&parsed.host) {
            return Err(format!("拒绝重定向至非 GitHub 可信域名: {}", parsed.host));
        }
        return Ok(loc.to_string());
    }
    if loc.starts_with('/') {
        let port_part = if current.port == 443 {
            String::new()
        } else {
            format!(":{}", current.port)
        };
        return Ok(format!("https://{}{port_part}{loc}", current.host));
    }
    Err(format!("拒绝不安全的重定向目标: {loc}"))
}

fn truncate_chars(text: &str, max_chars: usize) -> String {
    let count = text.chars().count();
    if count <= max_chars {
        return text.to_string();
    }
    let mut out: String = text.chars().take(max_chars).collect();
    out.push_str("\n\n…（内容过长，请前往 GitHub Releases 查看完整发布说明）");
    out
}

/// 解析 `SHA256SUMS.txt` 中指定文件名的 64 位十六进制 SHA-256 摘要
pub fn parse_sha256_for_asset(sums_text: &str, asset_name: &str) -> Option<String> {
    for line in sums_text.lines() {
        let trimmed = line.trim().trim_start_matches('\u{feff}');
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let mut parts = trimmed.split_whitespace();
        let Some(hash) = parts.next() else { continue };
        let Some(raw_file) = parts.next() else {
            continue;
        };
        if hash.len() != 64 || !hash.chars().all(|c| c.is_ascii_hexdigit()) {
            continue;
        }
        let fname = raw_file
            .trim_start_matches('*')
            .trim_start_matches("./");
        if fname.eq_ignore_ascii_case(asset_name) {
            return Some(hash.to_ascii_lowercase());
        }
    }
    None
}

/// 计算本地文件的 SHA-256（小写十六进制）
fn compute_file_sha256(path: &Path) -> io::Result<String> {
    let mut file = File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let digest = hasher.finalize();
    Ok(digest.iter().map(|b| format!("{b:02x}")).collect())
}

/// 从 `https://github.com/lee-lipeng/AlphaPulse/releases/expanded_assets/<tag>` HTML 提取下载资产链接
fn extract_assets_from_expanded_html(html: &str, tag: &str) -> Vec<RawReleaseAsset> {
    let prefix = format!("/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/{tag}/");
    let mut assets: Vec<RawReleaseAsset> = Vec::new();
    let mut seen = std::collections::HashSet::new();
    let mut search_from = 0usize;

    while let Some(rel_pos) = html[search_from..].find(&prefix) {
        let start = search_from + rel_pos;
        let after_prefix = start + prefix.len();
        let tail = &html[after_prefix..];
        let end_rel = tail
            .find(|c: char| c == '"' || c == '\'' || c == '?' || c == '#' || c.is_whitespace())
            .unwrap_or(tail.len());
        let raw_name = &tail[..end_rel];
        search_from = after_prefix + end_rel;

        let decoded_name = percent_decode_simple(raw_name);
        if decoded_name.is_empty() || decoded_name.contains('/') || !seen.insert(decoded_name.clone()) {
            continue;
        }
        let download_url = format!("https://github.com{prefix}{raw_name}");
        assets.push(RawReleaseAsset {
            name: decoded_name,
            size: None,
            download_url,
        });
    }
    assets
}

fn percent_decode_simple(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(hi), Some(lo)) = (hex_val(bytes[i + 1]), hex_val(bytes[i + 2])) {
                out.push((hi << 4) | lo);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn hex_val(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

/// 探测当前 Windows 桌面端是否通过 MSI（Program Files）安装，以便升级优先匹配同类型安装器
fn prefer_msi_installer_on_windows() -> bool {
    #[cfg(target_os = "windows")]
    {
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                if dir.join("uninstall.exe").is_file() {
                    return false;
                }
                let lower = dir.to_string_lossy().to_ascii_lowercase();
                if lower.contains("\\program files\\") || lower.contains("\\program files (x86)\\")
                {
                    return true;
                }
            }
        }
    }
    false
}

/// 按当前操作系统、CPU 架构与安装器类型挑选最匹配的发布包与 SHA256SUMS.txt
fn select_platform_assets(
    assets: &[RawReleaseAsset],
    target_os: &str,
    target_arch: &str,
    prefer_msi: bool,
) -> (Option<RawReleaseAsset>, Option<String>) {
    let checksums_url = assets
        .iter()
        .find(|a| {
            let lower = a.name.to_ascii_lowercase();
            lower == "sha256sums.txt" || lower == "sha256sums"
        })
        .filter(|a| a.download_url.starts_with(GITHUB_DOWNLOAD_PREFIX))
        .map(|a| a.download_url.clone());

    let arch_matches = |lower: &str| -> bool {
        match target_arch {
            "x86_64" => {
                !lower.contains("arm64")
                    && !lower.contains("aarch64")
                    && !lower.contains("_x86.")
                    && !lower.contains("_x86-")
            }
            "aarch64" => lower.contains("arm64") || lower.contains("aarch64"),
            _ => true,
        }
    };

    let trusted_assets: Vec<&RawReleaseAsset> = assets
        .iter()
        .filter(|a| a.download_url.starts_with(GITHUB_DOWNLOAD_PREFIX))
        .collect();

    let picked = match target_os {
        "windows" => {
            let find_nsis = || {
                trusted_assets
                    .iter()
                    .find(|a| {
                        let l = a.name.to_ascii_lowercase();
                        l.ends_with("-setup.exe") && arch_matches(&l)
                    })
                    .or_else(|| {
                        trusted_assets.iter().find(|a| {
                            let l = a.name.to_ascii_lowercase();
                            l.ends_with(".exe") && arch_matches(&l)
                        })
                    })
                    .copied()
            };
            let find_msi = || {
                trusted_assets
                    .iter()
                    .find(|a| {
                        let l = a.name.to_ascii_lowercase();
                        l.ends_with(".msi") && arch_matches(&l)
                    })
                    .copied()
            };
            if prefer_msi {
                find_msi().or_else(find_nsis)
            } else {
                find_nsis().or_else(find_msi)
            }
        }
        "macos" => trusted_assets
            .iter()
            .find(|a| {
                let l = a.name.to_ascii_lowercase();
                l.ends_with(".dmg") && arch_matches(&l)
            })
            .copied(),
        "linux" => trusted_assets
            .iter()
            .find(|a| {
                let l = a.name.to_ascii_lowercase();
                l.ends_with(".appimage") && arch_matches(&l)
            })
            .or_else(|| {
                trusted_assets.iter().find(|a| {
                    let l = a.name.to_ascii_lowercase();
                    l.ends_with(".deb") && arch_matches(&l)
                })
            })
            .copied(),
        _ => None,
    };

    (picked.cloned(), checksums_url)
}

fn build_release_info(raw: RawRelease) -> Result<ReleaseInfo, String> {
    let parsed_ver = SemVer::parse(&raw.tag_name)
        .ok_or_else(|| format!("无法解析 GitHub Release 版本号: {}", raw.tag_name))?;
    let (picked, checksums_url) = select_platform_assets(
        &raw.assets,
        std::env::consts::OS,
        std::env::consts::ARCH,
        prefer_msi_installer_on_windows(),
    );
    let html_url = if is_trusted_releases_page_url(&raw.html_url) {
        raw.html_url
    } else {
        format!("{GITHUB_RELEASES_URL}/tag/{}", raw.tag_name)
    };
    let name = if raw.name.trim().is_empty() {
        raw.tag_name.clone()
    } else {
        raw.name.trim().to_string()
    };
    Ok(ReleaseInfo {
        version: parsed_ver.normalized(),
        tag_name: raw.tag_name,
        name,
        body: truncate_chars(raw.body.trim(), MAX_RELEASE_NOTES_CHARS),
        published_at: raw.published_at,
        html_url,
        asset_name: picked.as_ref().map(|a| a.name.clone()),
        asset_size: picked.as_ref().and_then(|a| a.size),
        asset_download_url: picked.map(|a| a.download_url),
        checksums_url,
    })
}

// ============================================================================
// 平台原生 HTTPS 客户端（Windows: WinHTTP；Unix: 系统 curl）
// ============================================================================

struct HttpTextResponse {
    status: u16,
    location: Option<String>,
    body: String,
}

#[cfg(target_os = "windows")]
mod http_impl {
    use super::*;
    use std::ffi::c_void;
    use std::ptr;

    const WINHTTP_ACCESS_TYPE_DEFAULT_PROXY: u32 = 0;
    const WINHTTP_ACCESS_TYPE_NAMED_PROXY: u32 = 3;
    const WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY: u32 = 4;
    const WINHTTP_FLAG_SECURE: u32 = 0x0080_0000;
    const WINHTTP_OPTION_REDIRECT_POLICY: u32 = 88;
    const WINHTTP_OPTION_REDIRECT_POLICY_NEVER: u32 = 0;
    const WINHTTP_ADDREQ_FLAG_ADD: u32 = 0x2000_0000;
    const WINHTTP_ADDREQ_FLAG_REPLACE: u32 = 0x8000_0000;
    const WINHTTP_QUERY_CONTENT_LENGTH: u32 = 5;
    const WINHTTP_QUERY_STATUS_CODE: u32 = 19;
    const WINHTTP_QUERY_LOCATION: u32 = 33;
    const WINHTTP_QUERY_FLAG_NUMBER: u32 = 0x2000_0000;
    const ERROR_INSUFFICIENT_BUFFER: u32 = 122;

    #[link(name = "winhttp")]
    extern "system" {
        fn WinHttpOpen(
            psz_agent_w: *const u16,
            dw_access_type: u32,
            psz_proxy_w: *const u16,
            psz_proxy_bypass_w: *const u16,
            dw_flags: u32,
        ) -> *mut c_void;
        fn WinHttpSetTimeouts(
            h_internet: *mut c_void,
            n_resolve_timeout: i32,
            n_connect_timeout: i32,
            n_send_timeout: i32,
            n_receive_timeout: i32,
        ) -> i32;
        fn WinHttpConnect(
            h_session: *mut c_void,
            pswz_server_name: *const u16,
            n_server_port: u16,
            dw_reserved: u32,
        ) -> *mut c_void;
        fn WinHttpOpenRequest(
            h_connect: *mut c_void,
            pwsz_verb: *const u16,
            pwsz_object_name: *const u16,
            pwsz_version: *const u16,
            pwsz_referrer: *const u16,
            ppwsz_accept_types: *const *const u16,
            dw_flags: u32,
        ) -> *mut c_void;
        fn WinHttpSetOption(
            h_internet: *mut c_void,
            dw_option: u32,
            lp_buffer: *const c_void,
            dw_buffer_length: u32,
        ) -> i32;
        fn WinHttpAddRequestHeaders(
            h_request: *mut c_void,
            lpsz_headers: *const u16,
            dw_headers_length: u32,
            dw_modifiers: u32,
        ) -> i32;
        fn WinHttpSendRequest(
            h_request: *mut c_void,
            lpsz_headers: *const u16,
            dw_headers_length: u32,
            lp_optional: *mut c_void,
            dw_optional_length: u32,
            dw_total_length: u32,
            dw_context: usize,
        ) -> i32;
        fn WinHttpReceiveResponse(h_request: *mut c_void, lp_reserved: *mut c_void) -> i32;
        fn WinHttpQueryHeaders(
            h_request: *mut c_void,
            dw_info_level: u32,
            pwsz_name: *const u16,
            lp_buffer: *mut c_void,
            lpdw_buffer_length: *mut u32,
            lpdw_index: *mut u32,
        ) -> i32;
        fn WinHttpReadData(
            h_request: *mut c_void,
            lp_buffer: *mut c_void,
            dw_number_of_bytes_to_read: u32,
            lpdw_number_of_bytes_read: *mut u32,
        ) -> i32;
        fn WinHttpCloseHandle(h_internet: *mut c_void) -> i32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetLastError() -> u32;
    }

    #[link(name = "shell32")]
    extern "system" {
        fn ShellExecuteW(
            hwnd: *mut c_void,
            lp_operation: *const u16,
            lp_file: *const u16,
            lp_parameters: *const u16,
            lp_directory: *const u16,
            n_show_cmd: i32,
        ) -> isize;
    }

    struct WinHttpHandle(*mut c_void);
    impl Drop for WinHttpHandle {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe {
                    let _ = WinHttpCloseHandle(self.0);
                }
            }
        }
    }

    fn to_wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn describe_winhttp_error(context: &str) -> String {
        let code = unsafe { GetLastError() };
        let hint = match code {
            12002 => "请求超时（如处于受限网络请检查代理配置）",
            12007 => "无法解析 GitHub 域名（请检查网络连接或 DNS）",
            12029 => "无法连接至 GitHub 服务器（请检查网络或代理设置）",
            12030 | 12031 => "与 GitHub 服务器连接意外中断",
            12175 => "HTTPS 安全连接握手失败（请检查系统时间或代理证书）",
            _ => "网络请求异常",
        };
        format!("{context}：{hint} (WinHTTP {code})")
    }

    /// 优先解析环境变量 HTTP/HTTPS 代理，否则交由 WinHTTP 自动继承 Windows 系统代理 / PAC
    fn parse_env_http_proxy() -> Option<String> {
        if let Ok(no_proxy) = std::env::var("NO_PROXY").or_else(|_| std::env::var("no_proxy")) {
            let lowered = no_proxy.to_ascii_lowercase();
            if lowered.split(',').any(|p| {
                let t = p.trim();
                t == "*" || t == "github.com" || t == ".github.com"
            }) {
                return None;
            }
        }
        for key in ["HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"] {
            let Ok(raw) = std::env::var(key) else {
                continue;
            };
            let trimmed = raw.trim();
            if trimmed.is_empty() {
                continue;
            }
            let lower = trimmed.to_ascii_lowercase();
            if lower.starts_with("socks") {
                continue;
            }
            let stripped = trimmed
                .strip_prefix("https://")
                .or_else(|| trimmed.strip_prefix("http://"))
                .unwrap_or(trimmed)
                .trim_end_matches('/');
            if !stripped.is_empty() && !stripped.contains('@') && !stripped.contains('/') {
                return Some(stripped.to_string());
            }
        }
        None
    }

    fn open_session(timeout_ms: i32) -> Result<WinHttpHandle, String> {
        let agent = to_wide(&format!("AlphaPulse-Desktop/{}", current_app_version()));
        let handle = if let Some(proxy_addr) = parse_env_http_proxy() {
            let proxy_w = to_wide(&proxy_addr);
            unsafe {
                WinHttpOpen(
                    agent.as_ptr(),
                    WINHTTP_ACCESS_TYPE_NAMED_PROXY,
                    proxy_w.as_ptr(),
                    ptr::null(),
                    0,
                )
            }
        } else {
            let auto = unsafe {
                WinHttpOpen(
                    agent.as_ptr(),
                    WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                    ptr::null(),
                    ptr::null(),
                    0,
                )
            };
            if auto.is_null() {
                unsafe {
                    WinHttpOpen(
                        agent.as_ptr(),
                        WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                        ptr::null(),
                        ptr::null(),
                        0,
                    )
                }
            } else {
                auto
            }
        };
        if handle.is_null() {
            return Err(describe_winhttp_error("初始化系统网络会话失败"));
        }
        let session = WinHttpHandle(handle);
        unsafe {
            let _ = WinHttpSetTimeouts(session.0, 10_000, 15_000, 15_000, timeout_ms);
        }
        Ok(session)
    }

    fn query_status_code(req: *mut c_void) -> Result<u16, String> {
        let mut status: u32 = 0;
        let mut len = std::mem::size_of::<u32>() as u32;
        let ok = unsafe {
            WinHttpQueryHeaders(
                req,
                WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                ptr::null(),
                (&mut status as *mut u32).cast::<c_void>(),
                &mut len,
                ptr::null_mut(),
            )
        };
        if ok == 0 {
            return Err(describe_winhttp_error("读取 HTTP 状态码失败"));
        }
        Ok(status as u16)
    }

    fn query_header_string(req: *mut c_void, info_level: u32) -> Option<String> {
        let mut byte_len: u32 = 0;
        let ok = unsafe {
            WinHttpQueryHeaders(
                req,
                info_level,
                ptr::null(),
                ptr::null_mut(),
                &mut byte_len,
                ptr::null_mut(),
            )
        };
        if ok == 0 && unsafe { GetLastError() } != ERROR_INSUFFICIENT_BUFFER {
            return None;
        }
        if byte_len == 0 || byte_len > 32 * 1024 {
            return None;
        }
        let mut buf = vec![0u16; (byte_len as usize / 2) + 2];
        let mut actual_bytes = (buf.len() * 2) as u32;
        let ok2 = unsafe {
            WinHttpQueryHeaders(
                req,
                info_level,
                ptr::null(),
                buf.as_mut_ptr().cast::<c_void>(),
                &mut actual_bytes,
                ptr::null_mut(),
            )
        };
        if ok2 == 0 {
            return None;
        }
        let chars = (actual_bytes as usize) / 2;
        let slice = &buf[..chars.min(buf.len())];
        let end = slice.iter().position(|&c| c == 0).unwrap_or(slice.len());
        Some(String::from_utf16_lossy(&slice[..end]))
    }

    fn open_single_request(
        session: &WinHttpHandle,
        parsed: &ParsedHttpsUrl,
        extra_headers: &[(&str, &str)],
    ) -> Result<(WinHttpHandle, WinHttpHandle), String> {
        let host_w = to_wide(&parsed.host);
        let connect_raw = unsafe { WinHttpConnect(session.0, host_w.as_ptr(), parsed.port, 0) };
        if connect_raw.is_null() {
            return Err(describe_winhttp_error("连接 GitHub 主机失败"));
        }
        let connect = WinHttpHandle(connect_raw);

        let verb_w = to_wide("GET");
        let path_w = to_wide(&parsed.path_and_query);
        let req_raw = unsafe {
            WinHttpOpenRequest(
                connect.0,
                verb_w.as_ptr(),
                path_w.as_ptr(),
                ptr::null(),
                ptr::null(),
                ptr::null(),
                WINHTTP_FLAG_SECURE,
            )
        };
        if req_raw.is_null() {
            return Err(describe_winhttp_error("创建 HTTPS 请求失败"));
        }
        let req = WinHttpHandle(req_raw);

        // 禁止自动重定向，由上层逐跳校验 HTTPS 与 GitHub 可信主机
        let never = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
        unsafe {
            let _ = WinHttpSetOption(
                req.0,
                WINHTTP_OPTION_REDIRECT_POLICY,
                (&never as *const u32).cast::<c_void>(),
                std::mem::size_of::<u32>() as u32,
            );
        }

        if !extra_headers.is_empty() {
            let mut hdr_block = String::new();
            for (k, v) in extra_headers {
                hdr_block.push_str(k);
                hdr_block.push_str(": ");
                hdr_block.push_str(v);
                hdr_block.push_str("\r\n");
            }
            let hdr_w = to_wide(&hdr_block);
            unsafe {
                let _ = WinHttpAddRequestHeaders(
                    req.0,
                    hdr_w.as_ptr(),
                    u32::MAX,
                    WINHTTP_ADDREQ_FLAG_ADD | WINHTTP_ADDREQ_FLAG_REPLACE,
                );
            }
        }

        let sent = unsafe {
            WinHttpSendRequest(req.0, ptr::null(), 0, ptr::null_mut(), 0, 0, 0)
        };
        if sent == 0 {
            return Err(describe_winhttp_error("发送 HTTPS 请求失败"));
        }
        let recv = unsafe { WinHttpReceiveResponse(req.0, ptr::null_mut()) };
        if recv == 0 {
            return Err(describe_winhttp_error("接收服务器响应失败"));
        }
        Ok((connect, req))
    }

    pub fn get_text(
        url: &str,
        extra_headers: &[(&str, &str)],
        follow_redirects: bool,
        timeout_ms: i32,
        max_bytes: usize,
    ) -> Result<HttpTextResponse, String> {
        let session = open_session(timeout_ms)?;
        let mut current_url = url.to_string();

        for _ in 0..=MAX_REDIRECT_HOPS {
            let parsed = parse_https_url(&current_url)?;
            if !is_trusted_github_host(&parsed.host) {
                return Err(format!("拒绝请求非 GitHub 域名: {}", parsed.host));
            }
            let (_connect, req) = open_single_request(&session, &parsed, extra_headers)?;
            let status = query_status_code(req.0)?;
            let location = query_header_string(req.0, WINHTTP_QUERY_LOCATION);

            if matches!(status, 301 | 302 | 303 | 307 | 308) {
                if !follow_redirects {
                    return Ok(HttpTextResponse {
                        status,
                        location,
                        body: String::new(),
                    });
                }
                let Some(loc) = location else {
                    return Err("服务器返回重定向但缺少 Location 响应头".to_string());
                };
                current_url = resolve_redirect_url(&parsed, &loc)?;
                continue;
            }

            let mut data = Vec::new();
            let mut buf = [0u8; 16 * 1024];
            loop {
                let mut read_n: u32 = 0;
                let ok = unsafe {
                    WinHttpReadData(
                        req.0,
                        buf.as_mut_ptr().cast::<c_void>(),
                        buf.len() as u32,
                        &mut read_n,
                    )
                };
                if ok == 0 {
                    return Err(describe_winhttp_error("读取响应内容失败"));
                }
                if read_n == 0 {
                    break;
                }
                if data.len() + (read_n as usize) > max_bytes {
                    return Err("响应内容超出安全上限".to_string());
                }
                data.extend_from_slice(&buf[..read_n as usize]);
            }

            return Ok(HttpTextResponse {
                status,
                location,
                body: String::from_utf8_lossy(&data).into_owned(),
            });
        }

        Err("重定向次数过多".to_string())
    }

    pub fn download_to_file<F>(
        url: &str,
        dest_path: &Path,
        cancel_flag: &AtomicBool,
        mut on_progress: F,
    ) -> Result<(u64, String), String>
    where
        F: FnMut(u64, u64),
    {
        let session = open_session(60_000)?;
        let mut current_url = url.to_string();

        for _ in 0..=MAX_REDIRECT_HOPS {
            if cancel_flag.load(Ordering::SeqCst) {
                return Err("已取消下载".to_string());
            }
            let parsed = parse_https_url(&current_url)?;
            if !is_trusted_github_host(&parsed.host) {
                return Err(format!("拒绝从非 GitHub 可信域名下载: {}", parsed.host));
            }
            let (_connect, req) = open_single_request(
                &session,
                &parsed,
                &[("Accept", "application/octet-stream")],
            )?;
            let status = query_status_code(req.0)?;
            if matches!(status, 301 | 302 | 303 | 307 | 308) {
                let loc = query_header_string(req.0, WINHTTP_QUERY_LOCATION)
                    .ok_or_else(|| "下载重定向缺少 Location 头".to_string())?;
                current_url = resolve_redirect_url(&parsed, &loc)?;
                continue;
            }
            if status != 200 {
                return Err(format!("下载安装包失败（HTTP {status}）"));
            }

            let total_bytes = query_header_string(req.0, WINHTTP_QUERY_CONTENT_LENGTH)
                .and_then(|s| s.trim().parse::<u64>().ok())
                .unwrap_or(0);

            let mut out = File::create(dest_path)
                .map_err(|e| format!("创建本地更新临时文件失败: {e}"))?;
            let mut hasher = Sha256::new();
            let mut buf = vec![0u8; 64 * 1024];
            let mut downloaded: u64 = 0;
            let mut last_emit = Instant::now();

            on_progress(0, total_bytes);

            loop {
                if cancel_flag.load(Ordering::SeqCst) {
                    drop(out);
                    let _ = fs::remove_file(dest_path);
                    return Err("已取消下载".to_string());
                }
                let mut read_n: u32 = 0;
                let ok = unsafe {
                    WinHttpReadData(
                        req.0,
                        buf.as_mut_ptr().cast::<c_void>(),
                        buf.len() as u32,
                        &mut read_n,
                    )
                };
                if ok == 0 {
                    drop(out);
                    let _ = fs::remove_file(dest_path);
                    return Err(describe_winhttp_error("下载安装包中断"));
                }
                if read_n == 0 {
                    break;
                }
                let chunk = &buf[..read_n as usize];
                out.write_all(chunk).map_err(|e| {
                    let _ = fs::remove_file(dest_path);
                    format!("写入更新安装包失败: {e}")
                })?;
                hasher.update(chunk);
                downloaded += read_n as u64;

                if last_emit.elapsed() >= Duration::from_millis(160) {
                    on_progress(downloaded, total_bytes);
                    last_emit = Instant::now();
                }
            }

            out.flush()
                .map_err(|e| format!("刷盘更新安装包失败: {e}"))?;
            on_progress(downloaded, total_bytes.max(downloaded));

            let digest = hasher.finalize();
            let sha256_hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
            return Ok((downloaded, sha256_hex));
        }

        Err("下载重定向次数过多".to_string())
    }

    pub fn open_external_url(url: &str) -> Result<(), String> {
        let op = to_wide("open");
        let target = to_wide(url);
        let res = unsafe {
            ShellExecuteW(
                ptr::null_mut(),
                op.as_ptr(),
                target.as_ptr(),
                ptr::null(),
                ptr::null(),
                1, // SW_SHOWNORMAL
            )
        };
        if res <= 32 {
            return Err(format!("无法调用默认浏览器打开链接 (ShellExecuteW={res})"));
        }
        Ok(())
    }
}

#[cfg(not(target_os = "windows"))]
mod http_impl {
    use super::*;
    use std::process::Stdio;

    pub fn get_text(
        url: &str,
        extra_headers: &[(&str, &str)],
        follow_redirects: bool,
        timeout_ms: i32,
        max_bytes: usize,
    ) -> Result<HttpTextResponse, String> {
        let parsed = parse_https_url(url)?;
        if !is_trusted_github_host(&parsed.host) {
            return Err(format!("拒绝请求非 GitHub 域名: {}", parsed.host));
        }
        let max_secs = (timeout_ms.max(5_000) / 1000).to_string();
        let mut cmd = Command::new("curl");
        cmd.args([
            "--silent",
            "--show-error",
            "--proto",
            "=https",
            "--tlsv1.2",
            "--connect-timeout",
            "15",
            "--max-time",
            &max_secs,
            "--user-agent",
            &format!("AlphaPulse-Desktop/{}", current_app_version()),
            "--write-out",
            "\n__AP_STATUS__:%{http_code}\n__AP_LOC__:%{redirect_url}",
        ]);
        if follow_redirects {
            cmd.args(["--location", "--max-redirs", &MAX_REDIRECT_HOPS.to_string()]);
        }
        for (k, v) in extra_headers {
            cmd.args(["-H", &format!("{k}: {v}")]);
        }
        cmd.arg(url);

        let output = cmd
            .output()
            .map_err(|e| format!("调用 curl 检查更新失败: {e}"))?;
        if !output.status.success() {
            let err = String::from_utf8_lossy(&output.stderr).trim().to_string();
            return Err(if err.is_empty() {
                "网络请求失败".to_string()
            } else {
                format!("网络请求失败: {err}")
            });
        }
        if output.stdout.len() > max_bytes + 4096 {
            return Err("响应内容超出安全上限".to_string());
        }
        let text = String::from_utf8_lossy(&output.stdout).into_owned();
        let marker = "\n__AP_STATUS__:";
        let (body, meta) = match text.rfind(marker) {
            Some(idx) => (&text[..idx], &text[idx + marker.len()..]),
            None => (text.as_str(), ""),
        };
        let mut lines = meta.lines();
        let status = lines
            .next()
            .and_then(|s| s.trim().parse::<u16>().ok())
            .unwrap_or(200);
        let location = lines
            .next()
            .and_then(|s| s.strip_prefix("__AP_LOC__:"))
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(ToString::to_string);

        Ok(HttpTextResponse {
            status,
            location,
            body: body.to_string(),
        })
    }

    pub fn download_to_file<F>(
        url: &str,
        dest_path: &Path,
        cancel_flag: &AtomicBool,
        mut on_progress: F,
    ) -> Result<(u64, String), String>
    where
        F: FnMut(u64, u64),
    {
        let parsed = parse_https_url(url)?;
        if !is_trusted_github_host(&parsed.host) {
            return Err(format!("拒绝从非 GitHub 可信域名下载: {}", parsed.host));
        }
        let mut child = Command::new("curl")
            .args([
                "--silent",
                "--show-error",
                "--fail",
                "--location",
                "--max-redirs",
                &MAX_REDIRECT_HOPS.to_string(),
                "--proto",
                "=https",
                "--tlsv1.2",
                "--connect-timeout",
                "15",
                "--user-agent",
                &format!("AlphaPulse-Desktop/{}", current_app_version()),
                "-o",
            ])
            .arg(dest_path)
            .arg(url)
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("启动 curl 下载失败: {e}"))?;

        loop {
            if cancel_flag.load(Ordering::SeqCst) {
                let _ = child.kill();
                let _ = child.wait();
                let _ = fs::remove_file(dest_path);
                return Err("已取消下载".to_string());
            }
            if let Ok(meta) = fs::metadata(dest_path) {
                on_progress(meta.len(), 0);
            }
            match child.try_wait() {
                Ok(Some(status)) => {
                    if !status.success() {
                        let _ = fs::remove_file(dest_path);
                        return Err(format!("下载安装包失败 (curl exit={status})"));
                    }
                    break;
                }
                Ok(None) => thread::sleep(Duration::from_millis(200)),
                Err(e) => {
                    let _ = fs::remove_file(dest_path);
                    return Err(format!("等待下载进程失败: {e}"));
                }
            }
        }
        let size = fs::metadata(dest_path).map(|m| m.len()).unwrap_or(0);
        on_progress(size, size);
        let sha256 =
            compute_file_sha256(dest_path).map_err(|e| format!("计算下载文件校验和失败: {e}"))?;
        Ok((size, sha256))
    }

    pub fn open_external_url(url: &str) -> Result<(), String> {
        #[cfg(target_os = "macos")]
        let status = Command::new("open").arg(url).status();
        #[cfg(not(target_os = "macos"))]
        let status = Command::new("xdg-open").arg(url).status();
        match status {
            Ok(s) if s.success() => Ok(()),
            Ok(s) => Err(format!("打开浏览器失败 (exit={s})")),
            Err(e) => Err(format!("无法启动默认浏览器: {e}")),
        }
    }
}

// ============================================================================
// 双通道 GitHub Releases 探测（REST API 主通道 + Web 重定向/expanded_assets 兜底）
// ============================================================================

fn fetch_latest_release_via_api() -> Result<Option<RawRelease>, (Option<u16>, String)> {
    let resp = http_impl::get_text(
        GITHUB_LATEST_API_URL,
        &[
            ("Accept", "application/vnd.github+json"),
            ("X-GitHub-Api-Version", "2022-11-28"),
        ],
        true,
        15_000,
        MAX_API_BODY_BYTES,
    )
    .map_err(|e| (None, e))?;

    if resp.status == 404 {
        return Ok(None);
    }
    if resp.status != 200 {
        return Err((
            Some(resp.status),
            format!("GitHub API 返回 HTTP {}", resp.status),
        ));
    }

    let api: GithubApiRelease = serde_json::from_str(&resp.body)
        .map_err(|e| (Some(200), format!("解析 GitHub Release JSON 失败: {e}")))?;

    if api.draft || api.prerelease {
        return Ok(None);
    }

    let assets = api
        .assets
        .into_iter()
        .map(|a| RawReleaseAsset {
            name: a.name,
            size: a.size,
            download_url: a.browser_download_url,
        })
        .collect();

    Ok(Some(RawRelease {
        tag_name: api.tag_name.clone(),
        name: api.name.unwrap_or_else(|| api.tag_name.clone()),
        body: api.body.unwrap_or_default(),
        published_at: api.published_at,
        html_url: api
            .html_url
            .unwrap_or_else(|| format!("{GITHUB_RELEASES_URL}/tag/{}", api.tag_name)),
        assets,
    }))
}

fn fetch_latest_release_via_web_fallback() -> Result<Option<RawRelease>, String> {
    let probe = http_impl::get_text(
        GITHUB_LATEST_WEB_URL,
        &[("Accept", "text/html,application/xhtml+xml")],
        false,
        15_000,
        256 * 1024,
    )?;

    let redirect_target = probe
        .location
        .as_deref()
        .ok_or_else(|| format!("未从 GitHub Releases 获取到最新版本号（HTTP {}）", probe.status))?;

    let tag_marker = "/releases/tag/";
    let Some(pos) = redirect_target.find(tag_marker) else {
        // 尚无任何正式 Release 时 GitHub 会重定向回 /releases
        return Ok(None);
    };
    let raw_tag = &redirect_target[pos + tag_marker.len()..];
    let tag = raw_tag
        .split(&['?', '#', '/'][..])
        .next()
        .unwrap_or("")
        .trim();
    if tag.is_empty() {
        return Ok(None);
    }

    let expanded_url = format!("{GITHUB_RELEASES_URL}/expanded_assets/{tag}");
    let expanded_resp = http_impl::get_text(
        &expanded_url,
        &[("Accept", "text/html")],
        true,
        15_000,
        MAX_API_BODY_BYTES,
    )?;
    let assets = if expanded_resp.status == 200 {
        extract_assets_from_expanded_html(&expanded_resp.body, tag)
    } else {
        Vec::new()
    };

    Ok(Some(RawRelease {
        tag_name: tag.to_string(),
        name: format!("AlphaPulse {tag}"),
        body: String::new(),
        published_at: None,
        html_url: format!("{GITHUB_RELEASES_URL}/tag/{tag}"),
        assets,
    }))
}

fn fetch_latest_release() -> Result<Option<ReleaseInfo>, String> {
    match fetch_latest_release_via_api() {
        Ok(Some(raw)) => build_release_info(raw).map(Some),
        Ok(None) => Ok(None),
        Err((status, api_err)) => {
            // REST API 遇到限流（403/429）或 5xx 时自动切换 Web 通道，绕开未认证 60次/小时 限额
            if matches!(status, Some(403 | 429 | 500..=599)) {
                match fetch_latest_release_via_web_fallback() {
                    Ok(Some(raw)) => build_release_info(raw).map(Some),
                    Ok(None) => Ok(None),
                    Err(web_err) => Err(format!("{api_err}；备用通道也失败：{web_err}")),
                }
            } else {
                Err(api_err)
            }
        }
    }
}

/// 清理更新缓存目录中的过期临时文件（`.part`）以及版本号 `<= 当前版本` 的旧安装包
pub fn cleanup_stale_update_files() {
    let Ok(dir) = updates_cache_dir() else {
        return;
    };
    let Ok(entries) = fs::read_dir(&dir) else {
        return;
    };
    let cur = current_app_version();
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_file() {
            continue;
        }
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.ends_with(".part") {
            let _ = fs::remove_file(&path);
            continue;
        }
        // 提取形如 AlphaPulse_2.0.0_x64-setup.exe 中的版本号，若 <= 当前已安装版本则清理
        if let Some(ver) = extract_version_from_filename(&name) {
            if !is_newer_version(&ver, cur) {
                let _ = fs::remove_file(&path);
            }
        }
    }
}

fn extract_version_from_filename(filename: &str) -> Option<String> {
    for seg in filename.split(&['_', '-'][..]) {
        if let Some(v) = SemVer::parse(seg) {
            return Some(v.normalized());
        }
    }
    None
}

// ============================================================================
// 核心更新业务流程（检查 / 下载校验 / 安装重启 / 自动后台循环）
// ============================================================================

/// 检查 GitHub Releases 最新版本；开启自动更新后检测到新版本将自动在后台静默下载并校验
pub fn check_for_updates(app: &AppHandle, is_auto: bool) -> UpdateStatus {
    let Some(state) = app.try_state::<UpdaterState>() else {
        return UpdaterState::new().snapshot();
    };

    if state
        .busy
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return state.snapshot();
    }
    let _guard = AtomicResetGuard(&state.busy);

    // 每次检查前保留原已就绪信息，仅在确实需要联网检查时切入 checking
    let auto_update_enabled = {
        let g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        if is_auto && !g.config.auto_update_enabled {
            return state.snapshot();
        }
        g.config.auto_update_enabled
    };

    mutate_and_emit(app, |s| {
        s.phase = "checking".to_string();
        s.message = "正在连接 GitHub Releases 检查新版本…".to_string();
        s.last_error = None;
    });

    let checked_at = utc_now_iso8601();
    let result = fetch_latest_release();

    // 记录最近检查时间并落盘
    {
        let mut g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        g.config.last_checked_at = Some(checked_at);
        let _ = save_update_config(&g.config);
    }

    let release = match result {
        Ok(Some(rel)) => rel,
        Ok(None) => {
            return mutate_and_emit(app, |s| {
                s.phase = "up_to_date".to_string();
                s.message = format!("当前已是最新版本 v{}", current_app_version());
                s.latest_release = None;
                s.last_error = None;
            });
        }
        Err(err) => {
            return mutate_and_emit(app, |s| {
                s.phase = "error".to_string();
                s.message = err.clone();
                s.last_error = Some(err);
            });
        }
    };

    if !is_newer_version(&release.version, current_app_version()) {
        return mutate_and_emit(app, |s| {
            s.phase = "up_to_date".to_string();
            s.message = format!("当前已是最新版本 v{}", current_app_version());
            s.latest_release = Some(release);
            s.downloaded_file = None;
            s.downloaded_bytes = 0;
            s.total_bytes = 0;
            s.sha256_verified = false;
            s.sha256_expected = None;
            s.last_error = None;
        });
    }

    // 检查是否已被用户标记忽略（仅自动检查时跳过）
    let skipped = {
        let g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        g.config.skipped_version.as_deref() == Some(release.version.as_str())
    };
    if is_auto && skipped {
        return mutate_and_emit(app, |s| {
            s.phase = "idle".to_string();
            s.message = format!("已忽略新版本 v{}", release.version);
            s.latest_release = Some(release);
            s.last_error = None;
        });
    }

    let has_asset = release.asset_download_url.is_some();
    let already_ready_same_version = {
        let g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        g.latest_release
            .as_ref()
            .map(|r| r.version == release.version)
            .unwrap_or(false)
            && g.downloaded_file
                .as_ref()
                .map(|p| p.is_file())
                .unwrap_or(false)
    };
    if already_ready_same_version {
        return mutate_and_emit(app, |s| {
            s.phase = "ready".to_string();
            s.message = if s.sha256_verified {
                format!("新版本 v{} 安装包已就绪（SHA-256 校验通过）", release.version)
            } else {
                format!("新版本 v{} 安装包已下载就绪", release.version)
            };
            s.latest_release = Some(release.clone());
            s.last_error = None;
        });
    }

    let status = mutate_and_emit(app, |s| {
        s.phase = "available".to_string();
        s.message = format!("发现新版本 v{}", release.version);
        s.latest_release = Some(release.clone());
        s.downloaded_bytes = 0;
        s.total_bytes = release.asset_size.unwrap_or(0);
        s.downloaded_file = None;
        s.sha256_verified = false;
        s.sha256_expected = None;
        s.last_error = None;
    });

    if is_auto && has_asset {
        // 自动检查已处于后台线程，释放互斥后直接衔接后台静默下载
        drop(_guard);
        return download_latest_update(app);
    }

    if !is_auto && auto_update_enabled && has_asset {
        // 已开启自动更新时，手动检查命中新版本后同样自动转入后台静默下载（不阻塞检查按钮返回）
        drop(_guard);
        let handle = app.clone();
        thread::spawn(move || {
            let _ = download_latest_update(&handle);
        });
    }

    status
}

/// 下载并校验 `latest_release` 对应的当前平台安装包
pub fn download_latest_update(app: &AppHandle) -> UpdateStatus {
    let Some(state) = app.try_state::<UpdaterState>() else {
        return UpdaterState::new().snapshot();
    };
    if state
        .busy
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return state.snapshot();
    }
    let _guard = AtomicResetGuard(&state.busy);
    state.cancel_download.store(false, Ordering::SeqCst);

    let release = {
        let g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        g.latest_release.clone()
    };
    let Some(release) = release else {
        return mutate_and_emit(app, |s| {
            s.phase = "error".to_string();
            let msg = "尚未检测到可下载的新版本，请先检查更新".to_string();
            s.message = msg.clone();
            s.last_error = Some(msg);
        });
    };

    let (Some(asset_name_raw), Some(download_url)) = (
        release.asset_name.as_deref(),
        release.asset_download_url.as_deref(),
    ) else {
        return mutate_and_emit(app, |s| {
            s.phase = "error".to_string();
            let msg = "该版本暂未提供当前系统的自动安装包，请前往 GitHub Releases 页面手动下载"
                .to_string();
            s.message = msg.clone();
            s.last_error = Some(msg);
        });
    };

    if !download_url.starts_with(GITHUB_DOWNLOAD_PREFIX) {
        return mutate_and_emit(app, |s| {
            s.phase = "error".to_string();
            let msg = "安装包下载地址不在 GitHub Releases 可信路径下，已阻止下载".to_string();
            s.message = msg.clone();
            s.last_error = Some(msg);
        });
    }

    let asset_name = match sanitize_asset_filename(asset_name_raw) {
        Ok(n) => n,
        Err(err) => {
            return mutate_and_emit(app, |s| {
                s.phase = "error".to_string();
                s.message = err.clone();
                s.last_error = Some(err);
            });
        }
    };

    let cache_dir = match updates_cache_dir() {
        Ok(d) => {
            if let Err(e) = fs::create_dir_all(&d) {
                let msg = format!("创建更新缓存目录失败: {e}");
                return mutate_and_emit(app, |s| {
                    s.phase = "error".to_string();
                    s.message = msg.clone();
                    s.last_error = Some(msg);
                });
            }
            d
        }
        Err(e) => {
            let msg = format!("解析更新缓存目录失败: {e}");
            return mutate_and_emit(app, |s| {
                s.phase = "error".to_string();
                s.message = msg.clone();
                s.last_error = Some(msg);
            });
        }
    };

    let final_path = cache_dir.join(&asset_name);
    let part_path = cache_dir.join(format!("{asset_name}.part"));

    // 先拉取同版本 SHA256SUMS.txt（若发布包提供），同时可用于复用已下载缓存
    let expected_sha256: Option<String> = release.checksums_url.as_deref().and_then(|sum_url| {
        let resp = http_impl::get_text(
            sum_url,
            &[("Accept", "text/plain")],
            true,
            15_000,
            MAX_CHECKSUM_BODY_BYTES,
        )
        .ok()?;
        if resp.status == 200 {
            parse_sha256_for_asset(&resp.body, &asset_name)
        } else {
            None
        }
    });

    // 若本地已存在完整缓存文件且 SHA-256 校验通过，直接秒进就绪态，节省流量
    if final_path.is_file() {
        if let Some(ref exp) = expected_sha256 {
            if let Ok(actual) = compute_file_sha256(&final_path) {
                if actual.eq_ignore_ascii_case(exp) {
                    let size = fs::metadata(&final_path).map(|m| m.len()).unwrap_or(0);
                    return mutate_and_emit(app, |s| {
                        s.phase = "ready".to_string();
                        s.message = format!(
                            "新版本 v{} 安装包已就绪（SHA-256 校验通过）",
                            release.version
                        );
                        s.downloaded_bytes = size;
                        s.total_bytes = size;
                        s.downloaded_file = Some(final_path);
                        s.sha256_verified = true;
                        s.sha256_expected = Some(exp.clone());
                        s.last_error = None;
                    });
                }
            }
        }
    }

    let total_hint = release.asset_size.unwrap_or(0);
    mutate_and_emit(app, |s| {
        s.phase = "downloading".to_string();
        s.message = format!("正在下载 {asset_name}…");
        s.downloaded_bytes = 0;
        s.total_bytes = total_hint;
        s.downloaded_file = None;
        s.sha256_verified = false;
        s.sha256_expected = expected_sha256.clone();
        s.last_error = None;
    });

    let _ = fs::remove_file(&part_path);
    let cancel_ref = Arc::clone(&state.cancel_download);
    let dl_result =
        http_impl::download_to_file(download_url, &part_path, &cancel_ref, |done, total| {
            let eff_total = if total > 0 { total } else { total_hint };
            mutate_and_emit(app, |s| {
                s.phase = "downloading".to_string();
                s.downloaded_bytes = done;
                s.total_bytes = eff_total;
            });
        });

    let (downloaded_bytes, actual_sha256) = match dl_result {
        Ok(res) => res,
        Err(err) => {
            let _ = fs::remove_file(&part_path);
            let cancelled = state.cancel_download.load(Ordering::SeqCst);
            return mutate_and_emit(app, |s| {
                if cancelled {
                    s.phase = "available".to_string();
                    s.message = format!("已取消下载，新版本 v{} 仍可随时重新下载", release.version);
                    s.downloaded_bytes = 0;
                    s.last_error = None;
                } else {
                    s.phase = "error".to_string();
                    s.message = err.clone();
                    s.last_error = Some(err);
                }
            });
        }
    };

    mutate_and_emit(app, |s| {
        s.phase = "verifying".to_string();
        s.message = "正在校验安装包完整性…".to_string();
        s.downloaded_bytes = downloaded_bytes;
        if s.total_bytes < downloaded_bytes {
            s.total_bytes = downloaded_bytes;
        }
    });

    let sha256_verified = match expected_sha256.as_deref() {
        Some(exp) => {
            if !actual_sha256.eq_ignore_ascii_case(exp) {
                let _ = fs::remove_file(&part_path);
                let msg = format!(
                    "安装包 SHA-256 完整性校验失败，已自动删除损坏文件（期望 {}…，实际 {}…）",
                    &exp[..12.min(exp.len())],
                    &actual_sha256[..12.min(actual_sha256.len())]
                );
                return mutate_and_emit(app, |s| {
                    s.phase = "error".to_string();
                    s.message = msg.clone();
                    s.last_error = Some(msg);
                    s.downloaded_file = None;
                    s.sha256_verified = false;
                });
            }
            true
        }
        None => false,
    };

    if final_path.exists() {
        let _ = fs::remove_file(&final_path);
    }
    if let Err(e) = fs::rename(&part_path, &final_path) {
        let _ = fs::remove_file(&part_path);
        let msg = format!("保存安装包文件失败: {e}");
        return mutate_and_emit(app, |s| {
            s.phase = "error".to_string();
            s.message = msg.clone();
            s.last_error = Some(msg);
        });
    }

    mutate_and_emit(app, |s| {
        s.phase = "ready".to_string();
        s.message = if sha256_verified {
            format!("新版本 v{} 安装包已就绪（SHA-256 校验通过）", release.version)
        } else {
            format!("新版本 v{} 安装包已下载就绪", release.version)
        };
        s.downloaded_bytes = downloaded_bytes;
        s.total_bytes = downloaded_bytes;
        s.downloaded_file = Some(final_path);
        s.sha256_verified = sha256_verified;
        s.sha256_expected = expected_sha256;
        s.last_error = None;
    })
}

pub fn cancel_active_download(app: &AppHandle) -> UpdateStatus {
    if let Some(state) = app.try_state::<UpdaterState>() {
        state.cancel_download.store(true, Ordering::SeqCst);
        return state.snapshot();
    }
    UpdaterState::new().snapshot()
}

/// 更新自动更新设置并落盘；从关闭切为开启时在后台静默发起版本检查与下载
pub fn update_config(
    app: &AppHandle,
    auto_update_enabled: bool,
) -> Result<UpdateStatus, String> {
    let state = app
        .try_state::<UpdaterState>()
        .ok_or_else(|| "更新服务未初始化".to_string())?;

    let turned_on = {
        let mut g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        let was_enabled = g.config.auto_update_enabled;
        g.config.auto_update_enabled = auto_update_enabled;
        save_update_config(&g.config)?;
        !was_enabled && auto_update_enabled
    };

    let snap = state.snapshot();
    emit_update_state(app, &snap);

    if turned_on {
        let handle = app.clone();
        thread::spawn(move || {
            let _ = check_for_updates(&handle, true);
        });
    }

    Ok(snap)
}

pub fn skip_version(app: &AppHandle, version: Option<String>) -> Result<UpdateStatus, String> {
    let state = app
        .try_state::<UpdaterState>()
        .ok_or_else(|| "更新服务未初始化".to_string())?;

    {
        let mut g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        let cleaned = version
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty());
        g.config.skipped_version = cleaned.clone();
        if let Some(ref skipped) = cleaned {
            if g.latest_release
                .as_ref()
                .map(|r| r.version.as_str() == skipped.as_str())
                .unwrap_or(false)
                && g.phase == "available"
            {
                g.phase = "idle".to_string();
                g.message = format!("已忽略新版本 v{skipped}");
            }
        }
        save_update_config(&g.config)?;
    }

    let snap = state.snapshot();
    emit_update_state(app, &snap);
    Ok(snap)
}

/// 校验并打开 GitHub Releases 页面（仅允许本仓库 Releases 链接）
pub fn open_releases_page(url: Option<String>) -> Result<(), String> {
    let target = url
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(GITHUB_RELEASES_URL);
    if !is_trusted_releases_page_url(target) {
        return Err("仅允许打开 AlphaPulse 官方 GitHub Releases 链接".to_string());
    }
    http_impl::open_external_url(target)
}

/// 校验就绪安装包、调用外部回调优雅停止受管后端、启动安装向导并通知主程序退出
pub fn install_ready_update<F>(app: &AppHandle, prepare_shutdown: F) -> Result<(), String>
where
    F: FnOnce(&AppHandle),
{
    let state = app
        .try_state::<UpdaterState>()
        .ok_or_else(|| "更新服务未初始化".to_string())?;

    if state
        .busy
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Err("当前有更新任务正在执行，请稍候".to_string());
    }
    let _guard = AtomicResetGuard(&state.busy);

    let (installer_path, expected_sha256) = {
        let g = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        (g.downloaded_file.clone(), g.sha256_expected.clone())
    };
    let installer_path =
        installer_path.ok_or_else(|| "尚未下载就绪的安装包，请先下载更新".to_string())?;

    // 路径防御：仅允许执行专用更新缓存目录中的安装文件
    let cache_dir = updates_cache_dir()
        .and_then(|d| d.canonicalize())
        .map_err(|e| format!("无法校验更新目录: {e}"))?;
    let canon_installer = installer_path
        .canonicalize()
        .map_err(|_| "安装包文件不存在或已被移除，请重新下载".to_string())?;
    if !canon_installer.starts_with(&cache_dir) || !canon_installer.is_file() {
        return Err("安装包路径校验失败，已拒绝执行".to_string());
    }

    // 启动前再次核验 SHA-256，防止暂存文件在下载后被篡改
    if let Some(ref exp) = expected_sha256 {
        let actual = compute_file_sha256(&canon_installer)
            .map_err(|e| format!("读取安装包校验失败: {e}"))?;
        if !actual.eq_ignore_ascii_case(exp) {
            let _ = fs::remove_file(&canon_installer);
            return Err("安装前二次 SHA-256 校验失败，已阻止启动安装程序".to_string());
        }
    }

    mutate_and_emit(app, |s| {
        s.phase = "installing".to_string();
        s.message = "正在刷盘关闭本地后端并启动覆盖升级程序…".to_string();
        s.last_error = None;
    });

    // 先由宿主完成 DuckDB CHECKPOINT 并停止受管 Python 后端，释放 runtime/ 文件占用
    prepare_shutdown(app);
    thread::sleep(Duration::from_millis(300));

    launch_installer(&canon_installer)?;

    // 启动覆盖升级程序成功后立即退出当前桌面客户端，释放主二进制锁以便原地替换
    app.exit(0);
    Ok(())
}

/// 构造 Windows 平台免卸载原地覆盖升级的安装命令与参数：
/// - NSIS（`.exe`）：`/P`（仅展示进度条）+ `/UPDATE`（跳过旧版卸载直接原地覆盖并保留快捷方式）+ `/R`（完成后自动重启）；
/// - MSI（`.msi`）：`/i <path> /passive AUTOLAUNCHAPP=1`（被动进度条覆盖升级并自动重启）。
#[cfg(any(target_os = "windows", test))]
fn windows_installer_command_spec(
    installer_path: &Path,
    ext: &str,
) -> Result<(OsString, Vec<OsString>), String> {
    match ext {
        "exe" => Ok((
            installer_path.as_os_str().to_os_string(),
            vec![
                OsString::from("/P"),
                OsString::from("/UPDATE"),
                OsString::from("/R"),
            ],
        )),
        "msi" => Ok((
            OsString::from("msiexec"),
            vec![
                OsString::from("/i"),
                installer_path.as_os_str().to_os_string(),
                OsString::from("/passive"),
                OsString::from("AUTOLAUNCHAPP=1"),
            ],
        )),
        _ => Err(format!("不支持的 Windows 安装包格式: .{ext}")),
    }
}

fn launch_installer(installer_path: &Path) -> Result<(), String> {
    let ext = installer_path
        .extension()
        .and_then(|s| s.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();

    #[cfg(target_os = "windows")]
    {
        let (program, args) = windows_installer_command_spec(installer_path, &ext)?;
        let label = if ext == "msi" { "MSI" } else { "NSIS" };
        Command::new(program)
            .args(args)
            .spawn()
            .map_err(|e| format!("启动 {label} 覆盖升级程序失败: {e}"))?;
        Ok(())
    }

    #[cfg(not(target_os = "windows"))]
    {
        #[cfg(target_os = "macos")]
        let res = Command::new("open").arg(installer_path).spawn();
        #[cfg(not(target_os = "macos"))]
        let res = Command::new("xdg-open").arg(installer_path).spawn();
        let _ = ext;
        res.map(|_| ())
            .map_err(|e| format!("打开更新安装包失败: {e}"))
    }
}

/// 启动后台自动更新巡检守护线程（尊重 `auto_update_enabled`，关闭时不发起任何外网请求）
pub fn spawn_auto_update_loop(app: AppHandle) {
    thread::spawn(move || {
        cleanup_stale_update_files();
        thread::sleep(Duration::from_secs(AUTO_CHECK_INITIAL_DELAY_SECS));

        loop {
            let should_check = app
                .try_state::<UpdaterState>()
                .map(|s| {
                    let g = s.inner.lock().unwrap_or_else(|e| e.into_inner());
                    g.config.auto_update_enabled
                        && !matches!(
                            g.phase.as_str(),
                            "checking" | "downloading" | "verifying" | "ready" | "installing"
                        )
                })
                .unwrap_or(false);

            if should_check {
                let _ = check_for_updates(&app, true);
            }

            thread::sleep(Duration::from_secs(AUTO_CHECK_INTERVAL_SECS));
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn semver_parsing_and_comparison() {
        assert!(is_newer_version("v2.0.1", "2.0.0"));
        assert!(is_newer_version("2.1.0", "v2.0.9"));
        assert!(is_newer_version("v3.0.0", "2.9.9"));
        assert!(!is_newer_version("v2.0.0", "2.0.0"));
        assert!(!is_newer_version("v1.9.9", "2.0.0"));
        assert!(is_newer_version("2.1.0", "2.1.0-rc.1"));
        assert!(is_newer_version("2.1.0-rc.2", "2.1.0-rc.1"));
        assert!(is_newer_version("2.1.0-rc.10", "2.1.0-rc.2"));
        assert!(!is_newer_version("2.1.0-beta.1", "2.1.0"));
        assert!(!is_newer_version("invalid", "2.0.0"));
        assert_eq!(SemVer::parse("v2.0.0+abc").unwrap().normalized(), "2.0.0");
    }

    #[test]
    fn url_and_host_security_validation() {
        let parsed = parse_https_url("https://api.github.com/repos/lee-lipeng/AlphaPulse/releases/latest").unwrap();
        assert_eq!(parsed.host, "api.github.com");
        assert_eq!(parsed.port, 443);
        assert!(is_trusted_github_host(&parsed.host));
        assert!(is_trusted_github_host("objects.githubusercontent.com"));
        assert!(is_trusted_github_host("release-assets.githubusercontent.com"));
        assert!(!is_trusted_github_host("evil-github.com"));
        assert!(!is_trusted_github_host("example.com"));

        assert!(parse_https_url("http://github.com/lee-lipeng/AlphaPulse").is_err());
        assert!(parse_https_url("https://user@github.com/x").is_err());
        assert!(parse_https_url("https://github.com/a b").is_err());

        assert!(is_trusted_releases_page_url(GITHUB_RELEASES_URL));
        assert!(is_trusted_releases_page_url(
            "https://github.com/lee-lipeng/AlphaPulse/releases/tag/v2.0.0"
        ));
        assert!(!is_trusted_releases_page_url("https://github.com/other/repo/releases"));
        assert!(!is_trusted_releases_page_url(
            "https://github.com/lee-lipeng/AlphaPulse/releases/../issues"
        ));
    }

    #[test]
    fn sha256sums_parsing() {
        let sample = "\
a46d652eab3a464695251b3f0a93456bb30fd1c87feec146a1dcbf87ea69d31d  AlphaPulse_2.0.0_x64-setup.exe\r\n\
18d06c3c1986087bcbb623c269aca275f8312f1c6c7f264cae5054d633760777 *AlphaPulse_2.0.0_x64_zh-CN.msi\n\
# comment line\n\
not-a-hash  bad.exe\n";

        assert_eq!(
            parse_sha256_for_asset(sample, "AlphaPulse_2.0.0_x64-setup.exe").as_deref(),
            Some("a46d652eab3a464695251b3f0a93456bb30fd1c87feec146a1dcbf87ea69d31d")
        );
        assert_eq!(
            parse_sha256_for_asset(sample, "AlphaPulse_2.0.0_x64_zh-CN.msi").as_deref(),
            Some("18d06c3c1986087bcbb623c269aca275f8312f1c6c7f264cae5054d633760777")
        );
        assert_eq!(parse_sha256_for_asset(sample, "missing.exe"), None);
    }

    #[test]
    fn expanded_assets_html_extraction() {
        let html = r#"
        <ul>
          <li><a href="/lee-lipeng/AlphaPulse/releases/download/v2.1.0/AlphaPulse_2.1.0_x64-setup.exe">exe</a></li>
          <li><a href="/lee-lipeng/AlphaPulse/releases/download/v2.1.0/AlphaPulse_2.1.0_x64_zh-CN.msi">msi</a></li>
          <li><a href="/lee-lipeng/AlphaPulse/releases/download/v2.1.0/SHA256SUMS.txt">sums</a></li>
          <li><a href="/lee-lipeng/AlphaPulse/releases/download/v2.1.0/AlphaPulse_2.1.0_x64-setup.exe">dup</a></li>
        </ul>
        "#;
        let assets = extract_assets_from_expanded_html(html, "v2.1.0");
        assert_eq!(assets.len(), 3);
        assert_eq!(assets[0].name, "AlphaPulse_2.1.0_x64-setup.exe");
        assert_eq!(
            assets[0].download_url,
            "https://github.com/lee-lipeng/AlphaPulse/releases/download/v2.1.0/AlphaPulse_2.1.0_x64-setup.exe"
        );
        assert_eq!(assets[2].name, "SHA256SUMS.txt");
    }

    #[test]
    fn platform_asset_selection_prefers_matching_installer() {
        let assets = vec![
            RawReleaseAsset {
                name: "AlphaPulse_2.1.0_x64-setup.exe".into(),
                size: Some(120_000_000),
                download_url: "https://github.com/lee-lipeng/AlphaPulse/releases/download/v2.1.0/AlphaPulse_2.1.0_x64-setup.exe".into(),
            },
            RawReleaseAsset {
                name: "AlphaPulse_2.1.0_x64_zh-CN.msi".into(),
                size: Some(125_000_000),
                download_url: "https://github.com/lee-lipeng/AlphaPulse/releases/download/v2.1.0/AlphaPulse_2.1.0_x64_zh-CN.msi".into(),
            },
            RawReleaseAsset {
                name: "SHA256SUMS.txt".into(),
                size: Some(200),
                download_url: "https://github.com/lee-lipeng/AlphaPulse/releases/download/v2.1.0/SHA256SUMS.txt".into(),
            },
        ];

        let (nsis, sums) = select_platform_assets(&assets, "windows", "x86_64", false);
        assert_eq!(nsis.unwrap().name, "AlphaPulse_2.1.0_x64-setup.exe");
        assert!(sums.unwrap().ends_with("SHA256SUMS.txt"));

        let (msi, _) = select_platform_assets(&assets, "windows", "x86_64", true);
        assert_eq!(msi.unwrap().name, "AlphaPulse_2.1.0_x64_zh-CN.msi");

        let (mac, _) = select_platform_assets(&assets, "macos", "aarch64", false);
        assert!(mac.is_none());
    }

    #[test]
    fn sanitize_filename_rejects_traversal() {
        assert_eq!(
            sanitize_asset_filename("AlphaPulse_2.1.0_x64-setup.exe").unwrap(),
            "AlphaPulse_2.1.0_x64-setup.exe"
        );
        assert!(sanitize_asset_filename("../evil.exe").is_err());
        assert!(sanitize_asset_filename("a/b.exe").is_err());
        assert!(sanitize_asset_filename("a\\b.exe").is_err());
        assert!(sanitize_asset_filename("C:evil.exe").is_err());
    }

    #[test]
    fn config_roundtrip_defaults_auto_update_off() {
        let dir = std::env::temp_dir().join(format!("ap_upd_test_{}", std::process::id()));
        let path = dir.join("desktop-update.json");
        let def = load_config_from_path(&path);
        assert!(!def.auto_update_enabled);

        let updated = UpdateConfig {
            auto_update_enabled: true,
            skipped_version: Some("2.0.1".to_string()),
            last_checked_at: Some("2026-12-28T02:00:00Z".to_string()),
        };
        save_config_to_path(&path, &updated).unwrap();
        let loaded = load_config_from_path(&path);
        assert_eq!(loaded, updated);

        // 兼容旧版配置文件中遗留的 auto_download 字段
        let legacy_json = r#"{"auto_update_enabled":true,"auto_download":false,"skipped_version":"2.0.2"}"#;
        fs::write(&path, legacy_json).unwrap();
        let from_legacy = load_config_from_path(&path);
        assert!(from_legacy.auto_update_enabled);
        assert_eq!(from_legacy.skipped_version.as_deref(), Some("2.0.2"));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn utc_timestamp_formatting() {
        assert_eq!(format_unix_secs_utc(0), "1970-01-01T00:00:00Z");
        assert_eq!(format_unix_secs_utc(1_700_000_000), "2023-11-14T22:13:20Z");
    }

    #[test]
    fn windows_installer_command_uses_in_place_update_flags() {
        let exe_path = Path::new("AlphaPulse_2.2.0_x64-setup.exe");
        let (exe_prog, exe_args) = windows_installer_command_spec(exe_path, "exe").unwrap();
        assert_eq!(exe_prog, OsString::from("AlphaPulse_2.2.0_x64-setup.exe"));
        assert_eq!(
            exe_args,
            vec![
                OsString::from("/P"),
                OsString::from("/UPDATE"),
                OsString::from("/R"),
            ]
        );

        let msi_path = Path::new("AlphaPulse_2.2.0_x64_zh-CN.msi");
        let (msi_prog, msi_args) = windows_installer_command_spec(msi_path, "msi").unwrap();
        assert_eq!(msi_prog, OsString::from("msiexec"));
        assert_eq!(
            msi_args,
            vec![
                OsString::from("/i"),
                OsString::from("AlphaPulse_2.2.0_x64_zh-CN.msi"),
                OsString::from("/passive"),
                OsString::from("AUTOLAUNCHAPP=1"),
            ]
        );

        assert!(windows_installer_command_spec(Path::new("foo.zip"), "zip").is_err());
    }

    #[test]
    #[ignore = "需联网访问 GitHub Releases，手动通过 cargo test --lib -- --ignored 执行"]
    fn live_fetch_latest_github_release() {
        let rel = fetch_latest_release()
            .expect("从 GitHub Releases 获取最新版本失败")
            .expect("仓库应当至少存在一个正式 Release");
        assert!(SemVer::parse(&rel.version).is_some(), "version={}", rel.version);
        assert!(rel.html_url.starts_with(GITHUB_RELEASES_URL));
        if cfg!(target_os = "windows") {
            let asset_name = rel.asset_name.expect("Windows 应匹配到安装包资产");
            assert!(
                asset_name.ends_with(".exe") || asset_name.ends_with(".msi"),
                "unexpected asset: {asset_name}"
            );
            assert!(rel.asset_download_url.is_some());
            if let Some(sums_url) = rel.checksums_url {
                let resp = http_impl::get_text(
                    &sums_url,
                    &[("Accept", "text/plain")],
                    true,
                    15_000,
                    MAX_CHECKSUM_BODY_BYTES,
                )
                .expect("拉取 SHA256SUMS.txt 失败");
                assert_eq!(resp.status, 200);
                assert!(
                    parse_sha256_for_asset(&resp.body, &asset_name).is_some(),
                    "SHA256SUMS.txt 未包含 {asset_name}"
                );
            }
        }
    }
}
