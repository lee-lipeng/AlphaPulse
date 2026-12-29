//! 全量一体安装包内置 Python 后端运行时的定位、SHA-256 校验、流式解包与缓存治理。
//!
//! 设计要点：
//! - 使用已锁定在 Cargo.lock 中的 `flate2` + `sha2`，零新增外部传递依赖；
//! - 内置支持 PAX 扩展头（长路径 / UTF-8）与 GNU LongName 的安全 tar 解包器，严格拦截路径穿越；
//! - 首次启动按归档 SHA-256 指纹原子解压至用户可写目录（`%LOCALAPPDATA%\AlphaPulse\rt\<sha12>`），
//!   后续启动零解压开销直接命中缓存，并自动清理旧版本残留运行时目录；
//! - 彻底使用实体 `python.exe`（零 uv trampoline / 零 NTFS 目录联接），完全免疫 MSI 的 RedirectionTrust 策略。

use flate2::read::GzDecoder;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Component, Path, PathBuf};
use std::thread;
use std::time::Duration;

pub const MANIFEST_FILENAME: &str = "backend-runtime.manifest.json";
const READY_MARKER_FILENAME: &str = ".ready";
const TAR_BLOCK_SIZE: usize = 512;

#[derive(Debug, Clone, Deserialize)]
pub struct BundledRuntimeManifest {
    pub schema_version: u32,
    pub app_version: String,
    pub archive: String,
    pub python_relpath: String,
    pub sha256: String,
}

#[derive(Debug, Clone)]
pub struct BundledRuntimeLocator {
    pub manifest: BundledRuntimeManifest,
    pub archive_path: PathBuf,
}

#[derive(Debug, Clone)]
pub struct PreparedBundledRuntime {
    pub python_exe: PathBuf,
    pub runtime_dir: PathBuf,
    pub version: String,
    pub extracted_now: bool,
}

fn manifest_search_dirs(resource_dir: Option<&Path>) -> Vec<PathBuf> {
    let mut search_dirs: Vec<PathBuf> = Vec::new();
    if let Some(res_dir) = resource_dir {
        search_dirs.push(res_dir.join("resources"));
        search_dirs.push(res_dir.to_path_buf());
    }
    if let Ok(exe_path) = std::env::current_exe() {
        if let Some(exe_dir) = exe_path.parent() {
            search_dirs.push(exe_dir.join("resources"));
            search_dirs.push(exe_dir.to_path_buf());
            // macOS .app/Contents/MacOS/../Resources 兼容
            if let Some(contents_dir) = exe_dir.parent() {
                search_dirs.push(contents_dir.join("Resources").join("resources"));
                search_dirs.push(contents_dir.join("Resources"));
            }
        }
    }
    search_dirs
}

/// 读取安装包资源目录中的内置运行时清单（即使归档已被安装器预解压并清理后仍可校验版本指纹）。
pub fn locate_bundled_manifest(
    resource_dir: Option<&Path>,
) -> Option<(PathBuf, BundledRuntimeManifest)> {
    for dir in manifest_search_dirs(resource_dir) {
        let manifest_path = dir.join(MANIFEST_FILENAME);
        if !manifest_path.is_file() {
            continue;
        }
        let Ok(raw) = fs::read_to_string(&manifest_path) else {
            continue;
        };
        let Ok(manifest) = serde_json::from_str::<BundledRuntimeManifest>(&raw) else {
            continue;
        };
        if manifest.schema_version != 1
            || manifest.sha256.len() < 12
            || manifest.python_relpath.trim().is_empty()
        {
            continue;
        }
        return Some((dir, manifest));
    }
    None
}

/// 返回安装目录同级的默认预解压运行时路径（`<exe_dir>/runtime`）。
pub fn default_preinstalled_runtime_dir() -> io::Result<PathBuf> {
    let exe_path = std::env::current_exe()?;
    let exe_dir = exe_path
        .parent()
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "无法解析桌面主程序所在目录"))?;
    Ok(exe_dir.join("runtime"))
}

/// 查找由安装器在安装阶段预解压好的同级内置运行时（`<exe_dir>/runtime`，0 毫秒直启）。
pub fn locate_preinstalled_runtime(resource_dir: Option<&Path>) -> Option<PreparedBundledRuntime> {
    let manifest_opt = locate_bundled_manifest(resource_dir).map(|(_, m)| m);
    let default_py = if cfg!(target_os = "windows") {
        "python.exe"
    } else {
        "bin/python3"
    };

    let mut candidate_dirs: Vec<PathBuf> = Vec::new();
    if let Ok(dir) = default_preinstalled_runtime_dir() {
        candidate_dirs.push(dir);
    }
    if let Some(res_dir) = resource_dir {
        let alt = res_dir.join("runtime");
        if !candidate_dirs.contains(&alt) {
            candidate_dirs.push(alt);
        }
    }

    for runtime_dir in candidate_dirs {
        let marker_path = runtime_dir.join(READY_MARKER_FILENAME);
        let Ok(marker_raw) = fs::read_to_string(&marker_path) else {
            continue;
        };
        let marker = marker_raw.trim();
        if marker.len() < 12 {
            continue;
        }

        if let Some(manifest) = &manifest_opt {
            if !marker.eq_ignore_ascii_case(manifest.sha256.trim()) {
                // 清单指纹与预解压目录不一致（如升级覆盖未完成），回退至归档重新解压
                continue;
            }
            let python_exe = runtime_dir.join(&manifest.python_relpath);
            if python_exe.is_file() {
                return Some(PreparedBundledRuntime {
                    python_exe,
                    runtime_dir,
                    version: manifest.app_version.clone(),
                    extracted_now: false,
                });
            }
        } else {
            let python_exe = runtime_dir.join(default_py);
            if python_exe.is_file() {
                return Some(PreparedBundledRuntime {
                    python_exe,
                    runtime_dir,
                    version: env!("CARGO_PKG_VERSION").to_string(),
                    extracted_now: false,
                });
            }
        }
    }
    None
}

/// 查找安装包资源目录中的内置后端运行时清单与归档文件。
pub fn locate_bundled_runtime(resource_dir: Option<&Path>) -> Option<BundledRuntimeLocator> {
    for dir in manifest_search_dirs(resource_dir) {
        let manifest_path = dir.join(MANIFEST_FILENAME);
        if !manifest_path.is_file() {
            continue;
        }
        let Ok(raw) = fs::read_to_string(&manifest_path) else {
            continue;
        };
        let Ok(manifest) = serde_json::from_str::<BundledRuntimeManifest>(&raw) else {
            continue;
        };
        if manifest.schema_version != 1
            || manifest.sha256.len() < 12
            || manifest.python_relpath.trim().is_empty()
        {
            continue;
        }
        let archive_path = dir.join(&manifest.archive);
        if archive_path.is_file() {
            return Some(BundledRuntimeLocator {
                manifest,
                archive_path,
            });
        }
    }
    None
}

/// 计算用户可写的运行时缓存根目录（短路径，规避 Program Files 只读与 Windows MAX_PATH）。
pub fn runtime_cache_root() -> io::Result<PathBuf> {
    #[cfg(target_os = "windows")]
    {
        if let Some(local_app_data) = std::env::var_os("LOCALAPPDATA") {
            let p = PathBuf::from(local_app_data);
            if !p.as_os_str().is_empty() {
                return Ok(p.join("AlphaPulse").join("rt"));
            }
        }
    }
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "无法解析用户主目录"))?;
    Ok(PathBuf::from(home).join(".alphapulse").join("rt"))
}

fn fingerprint_dir_name(sha256: &str) -> String {
    sha256.chars().take(12).collect::<String>().to_lowercase()
}

fn check_ready_runtime(target_dir: &Path, manifest: &BundledRuntimeManifest) -> Option<PathBuf> {
    let marker = fs::read_to_string(target_dir.join(READY_MARKER_FILENAME)).ok()?;
    if !marker.trim().eq_ignore_ascii_case(manifest.sha256.trim()) {
        return None;
    }
    let python_exe = target_dir.join(&manifest.python_relpath);
    if python_exe.is_file() {
        Some(python_exe)
    } else {
        None
    }
}

/// 准备内置后端运行时：已解压命中缓存则秒返，否则校验 SHA-256 并原子解包。
pub fn ensure_bundled_runtime_ready<F>(
    locator: &BundledRuntimeLocator,
    mut on_extract_start: F,
) -> io::Result<PreparedBundledRuntime>
where
    F: FnMut(&BundledRuntimeManifest),
{
    let rt_root = runtime_cache_root()?;
    let short_id = fingerprint_dir_name(&locator.manifest.sha256);
    let target_dir = rt_root.join(&short_id);

    if let Some(python_exe) = check_ready_runtime(&target_dir, &locator.manifest) {
        return Ok(PreparedBundledRuntime {
            python_exe,
            runtime_dir: target_dir,
            version: locator.manifest.app_version.clone(),
            extracted_now: false,
        });
    }

    on_extract_start(&locator.manifest);
    fs::create_dir_all(&rt_root)?;

    let tmp_dir = rt_root.join(format!("{short_id}.tmp.{}", std::process::id()));
    if tmp_dir.exists() {
        let _ = fs::remove_dir_all(&tmp_dir);
    }
    fs::create_dir_all(&tmp_dir)?;

    let extract_result =
        extract_and_verify_tar_gz(&locator.archive_path, &tmp_dir, &locator.manifest.sha256);
    if let Err(err) = extract_result {
        let _ = fs::remove_dir_all(&tmp_dir);
        return Err(err);
    }

    let tmp_python = tmp_dir.join(&locator.manifest.python_relpath);
    if !tmp_python.is_file() {
        let _ = fs::remove_dir_all(&tmp_dir);
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            format!(
                "内置后端归档解压后缺少 Python 入口: {}",
                locator.manifest.python_relpath
            ),
        ));
    }

    fs::write(
        tmp_dir.join(READY_MARKER_FILENAME),
        locator.manifest.sha256.trim().as_bytes(),
    )?;

    if target_dir.exists() {
        if check_ready_runtime(&target_dir, &locator.manifest).is_some() {
            let _ = fs::remove_dir_all(&tmp_dir);
        } else {
            let _ = fs::remove_dir_all(&target_dir);
            if let Err(rename_err) = fs::rename(&tmp_dir, &target_dir) {
                if check_ready_runtime(&target_dir, &locator.manifest).is_none() {
                    let _ = fs::remove_dir_all(&tmp_dir);
                    return Err(rename_err);
                }
                let _ = fs::remove_dir_all(&tmp_dir);
            }
        }
    } else if let Err(rename_err) = fs::rename(&tmp_dir, &target_dir) {
        if check_ready_runtime(&target_dir, &locator.manifest).is_none() {
            let _ = fs::remove_dir_all(&tmp_dir);
            return Err(rename_err);
        }
        let _ = fs::remove_dir_all(&tmp_dir);
    }

    cleanup_stale_runtimes(&rt_root, &short_id);

    let python_exe = target_dir.join(&locator.manifest.python_relpath);
    Ok(PreparedBundledRuntime {
        python_exe,
        runtime_dir: target_dir,
        version: locator.manifest.app_version.clone(),
        extracted_now: true,
    })
}

/// 清理升级后遗留的旧版本运行时目录，防止反复覆盖安装占用过多磁盘空间。
fn cleanup_stale_runtimes(rt_root: &Path, active_dir_name: &str) {
    let Ok(entries) = fs::read_dir(rt_root) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let name_str = name.to_string_lossy();
        if !active_dir_name.is_empty() && name_str == active_dir_name {
            continue;
        }
        let path = entry.path();
        if path.is_dir() {
            let _ = fs::remove_dir_all(path);
        }
    }
}

/// 当运行态已直接使用安装目录同级的预解压运行时，静默回收早期遗留在 `%LOCALAPPDATA%\AlphaPulse\rt` 的旧兜底缓存。
pub fn cleanup_legacy_user_cache_if_unused() {
    if let Ok(rt_root) = runtime_cache_root() {
        if rt_root.is_dir() {
            cleanup_stale_runtimes(&rt_root, "");
            let _ = fs::remove_dir(&rt_root);
        }
    }
}

/// 在 Windows 上覆盖升级刚结束后端进程时，杀软或句柄释放可能造成极短暂目录改名失败，重试数次提升原子切换稳健性。
fn rename_with_retry(from: &Path, to: &Path) -> io::Result<()> {
    let mut last_err = None;
    for attempt in 0..6 {
        match fs::rename(from, to) {
            Ok(()) => return Ok(()),
            Err(err) => {
                last_err = Some(err);
                if attempt < 5 {
                    thread::sleep(Duration::from_millis(150));
                }
            }
        }
    }
    Err(last_err.unwrap_or_else(|| io::Error::other("目录改名失败")))
}

/// 清理与目标预解压目录同级的过期临时/旧版目录（`runtime.old.*` 与 `runtime.tmp.*`）。
pub fn cleanup_stale_sibling_runtime_dirs(target_dir: &Path) {
    let Some(parent) = target_dir.parent() else {
        return;
    };
    let base_name = target_dir
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("runtime")
        .to_ascii_lowercase();
    let old_prefix = format!("{base_name}.old.");
    let tmp_prefix = format!("{base_name}.tmp.");

    let Ok(entries) = fs::read_dir(parent) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let lower = name.to_string_lossy().to_ascii_lowercase();
        if !lower.starts_with(&old_prefix) && !lower.starts_with(&tmp_prefix) {
            continue;
        }
        let path = entry.path();
        if path.is_dir() {
            let _ = fs::remove_dir_all(path);
        }
    }
}

/// 新版客户端启动后后台调用：静默回收覆盖升级延迟清理的 `<exe_dir>/runtime.old.*` 与残留 `runtime.tmp.*`。
pub fn cleanup_stale_preinstalled_runtime_dirs() {
    if let Ok(target_dir) = default_preinstalled_runtime_dir() {
        cleanup_stale_sibling_runtime_dirs(&target_dir);
    }
}

/// 安装阶段预解压入口：将归档校验并原子解压至指定目录（默认 `<exe_dir>/runtime`），
/// 可选删除大归档节省磁盘，并支持延迟旧目录清理（由新版启动后后台回收，避免阻塞安装进度条）。
pub fn prepare_runtime_into_dir(
    locator: &BundledRuntimeLocator,
    target_dir: &Path,
    remove_archive: bool,
    defer_old_cleanup: bool,
) -> io::Result<PreparedBundledRuntime> {
    if let Some(python_exe) = check_ready_runtime(target_dir, &locator.manifest) {
        if remove_archive {
            let _ = fs::remove_file(&locator.archive_path);
        }
        if !defer_old_cleanup {
            cleanup_stale_sibling_runtime_dirs(target_dir);
        }
        return Ok(PreparedBundledRuntime {
            python_exe,
            runtime_dir: target_dir.to_path_buf(),
            version: locator.manifest.app_version.clone(),
            extracted_now: false,
        });
    }

    let parent = target_dir
        .parent()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "目标运行目录缺少父目录"))?;
    fs::create_dir_all(parent)?;

    let base_name = target_dir
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("runtime");
    let pid = std::process::id();
    let tmp_dir = parent.join(format!("{base_name}.tmp.{pid}"));
    if tmp_dir.exists() {
        let _ = fs::remove_dir_all(&tmp_dir);
    }
    fs::create_dir_all(&tmp_dir)?;

    if let Err(err) =
        extract_and_verify_tar_gz(&locator.archive_path, &tmp_dir, &locator.manifest.sha256)
    {
        let _ = fs::remove_dir_all(&tmp_dir);
        return Err(err);
    }

    let tmp_python = tmp_dir.join(&locator.manifest.python_relpath);
    if !tmp_python.is_file() {
        let _ = fs::remove_dir_all(&tmp_dir);
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            format!(
                "内置后端归档解压后缺少 Python 入口: {}",
                locator.manifest.python_relpath
            ),
        ));
    }

    fs::write(
        tmp_dir.join(READY_MARKER_FILENAME),
        locator.manifest.sha256.trim().as_bytes(),
    )?;

    let old_dir = parent.join(format!("{base_name}.old.{pid}"));
    if old_dir.exists() {
        let _ = fs::remove_dir_all(&old_dir);
    }
    let moved_old = if target_dir.exists() {
        rename_with_retry(target_dir, &old_dir).is_ok()
    } else {
        false
    };

    if let Err(rename_err) = rename_with_retry(&tmp_dir, target_dir) {
        if moved_old {
            let _ = rename_with_retry(&old_dir, target_dir);
        }
        let _ = fs::remove_dir_all(&tmp_dir);
        return Err(rename_err);
    }

    if !defer_old_cleanup {
        if moved_old {
            let _ = fs::remove_dir_all(&old_dir);
        }
        cleanup_stale_sibling_runtime_dirs(target_dir);
    }

    if remove_archive {
        let _ = fs::remove_file(&locator.archive_path);
    }

    let python_exe = target_dir.join(&locator.manifest.python_relpath);
    Ok(PreparedBundledRuntime {
        python_exe,
        runtime_dir: target_dir.to_path_buf(),
        version: locator.manifest.app_version.clone(),
        extracted_now: true,
    })
}

/// 卸载阶段安全清理预解压的运行时目录（严格限定目录名为 `runtime` 或包含 `.ready` 标记，防止误删），
/// 同时清理同级遗留的 `runtime.old.*` / `runtime.tmp.*`。
pub fn cleanup_runtime_dir(target_dir: &Path) -> io::Result<()> {
    let is_runtime_name = target_dir
        .file_name()
        .and_then(|s| s.to_str())
        .map(|s| s.eq_ignore_ascii_case("runtime"))
        .unwrap_or(false);
    let has_marker = target_dir.join(READY_MARKER_FILENAME).is_file();
    if target_dir.exists() {
        if !is_runtime_name && !has_marker {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                format!("拒绝清理非运行时目录: {}", target_dir.display()),
            ));
        }
        fs::remove_dir_all(target_dir)?;
    }
    if is_runtime_name || has_marker {
        cleanup_stale_sibling_runtime_dirs(target_dir);
    }
    Ok(())
}

/// 边读取边计算 SHA-256 的流式 Reader，单次磁盘 I/O 同时完成校验与解压。
struct HashingReader<R: Read> {
    inner: R,
    hasher: Sha256,
}

impl<R: Read> HashingReader<R> {
    fn new(inner: R) -> Self {
        Self {
            inner,
            hasher: Sha256::new(),
        }
    }

    fn drain_and_finalize(mut self) -> io::Result<String> {
        let mut sink = [0u8; 8192];
        loop {
            let n = self.read(&mut sink)?;
            if n == 0 {
                break;
            }
        }
        let digest = self.hasher.finalize();
        Ok(digest.iter().map(|b| format!("{b:02x}")).collect())
    }
}

impl<R: Read> Read for HashingReader<R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let n = self.inner.read(buf)?;
        if n > 0 {
            self.hasher.update(&buf[..n]);
        }
        Ok(n)
    }
}

/// 对 Windows 超长路径自动补齐 `\\?\` 扩展前缀，规避 260 字符 MAX_PATH 限制。
fn long_path_safe(path: &Path) -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        let s = path.as_os_str().to_string_lossy();
        if s.len() >= 235 && !s.starts_with(r"\\?\") {
            return PathBuf::from(format!(r"\\?\{s}"));
        }
    }
    path.to_path_buf()
}

fn sanitize_relative_path(raw: &str) -> io::Result<PathBuf> {
    let trimmed = raw.trim_end_matches('\0').replace('\\', "/");
    let mut clean = PathBuf::new();
    for comp in Path::new(&trimmed).components() {
        match comp {
            Component::CurDir => {}
            Component::Normal(seg) => clean.push(seg),
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    format!("归档包含非法路径条目: {raw}"),
                ));
            }
        }
    }
    Ok(clean)
}

fn read_exact_or_eof<R: Read>(reader: &mut R, buf: &mut [u8]) -> io::Result<bool> {
    let mut offset = 0;
    while offset < buf.len() {
        match reader.read(&mut buf[offset..])? {
            0 if offset == 0 => return Ok(false),
            0 => {
                return Err(io::Error::new(
                    io::ErrorKind::UnexpectedEof,
                    "tar 归档流意外截断",
                ))
            }
            n => offset += n,
        }
    }
    Ok(true)
}

fn parse_cstr_field(bytes: &[u8]) -> String {
    let end = bytes.iter().position(|&b| b == 0).unwrap_or(bytes.len());
    String::from_utf8_lossy(&bytes[..end]).into_owned()
}

fn parse_tar_number(bytes: &[u8]) -> io::Result<u64> {
    // 兼容 GNU base-256 扩展尺寸编码（最高位 0x80）
    if let Some(&first) = bytes.first() {
        if first & 0x80 != 0 {
            let mut val: u64 = u64::from(first & 0x7f);
            for &b in &bytes[1..] {
                val = (val << 8) | u64::from(b);
            }
            return Ok(val);
        }
    }
    let text = parse_cstr_field(bytes);
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Ok(0);
    }
    u64::from_str_radix(trimmed, 8).map_err(|e| {
        io::Error::new(
            io::ErrorKind::InvalidData,
            format!("解析 tar 数值字段失败 ({trimmed}): {e}"),
        )
    })
}

/// 解析 PAX 扩展头（格式：`<len> <key>=<value>\n`）。
fn parse_pax_headers(data: &[u8]) -> HashMap<String, String> {
    let mut map = HashMap::new();
    let mut pos = 0;
    while pos < data.len() {
        let Some(sp_rel) = data[pos..].iter().position(|&b| b == b' ') else {
            break;
        };
        let len_str = std::str::from_utf8(&data[pos..pos + sp_rel]).unwrap_or("");
        let Ok(rec_len) = len_str.parse::<usize>() else {
            break;
        };
        if rec_len == 0 || pos + rec_len > data.len() {
            break;
        }
        let body_start = pos + sp_rel + 1;
        let body_end = (pos + rec_len).saturating_sub(1); // 去除末尾 '\n'
        if body_start < body_end {
            if let Ok(kv) = std::str::from_utf8(&data[body_start..body_end]) {
                if let Some((k, v)) = kv.split_once('=') {
                    map.insert(k.to_string(), v.to_string());
                }
            }
        }
        pos += rec_len;
    }
    map
}

fn skip_exact<R: Read>(reader: &mut R, mut remaining: u64) -> io::Result<()> {
    let mut scratch = [0u8; 8192];
    while remaining > 0 {
        let to_read = (remaining as usize).min(scratch.len());
        let n = reader.read(&mut scratch[..to_read])?;
        if n == 0 {
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "tar 条目内容截断",
            ));
        }
        remaining -= n as u64;
    }
    Ok(())
}

fn read_entry_bytes<R: Read>(reader: &mut R, size: u64) -> io::Result<Vec<u8>> {
    if size > 1024 * 1024 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            format!("tar 元数据条目异常过大: {size} bytes"),
        ));
    }
    let mut data = vec![0u8; size as usize];
    reader.read_exact(&mut data)?;
    let pad = (TAR_BLOCK_SIZE - (size as usize % TAR_BLOCK_SIZE)) % TAR_BLOCK_SIZE;
    if pad > 0 {
        skip_exact(reader, pad as u64)?;
    }
    Ok(data)
}

/// 流式解压 `.tar.gz` 并在完成后严格校验归档 SHA-256。
pub fn extract_and_verify_tar_gz(
    archive_path: &Path,
    dest_dir: &Path,
    expected_sha256: &str,
) -> io::Result<()> {
    let file = File::open(archive_path)?;
    let buffered = io::BufReader::with_capacity(256 * 1024, file);
    let hashing = HashingReader::new(buffered);
    let mut gz = GzDecoder::new(hashing);

    extract_tar_stream(&mut gz, dest_dir)?;

    let actual_sha256 = gz.into_inner().drain_and_finalize()?;
    if !actual_sha256.eq_ignore_ascii_case(expected_sha256.trim()) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            format!(
                "内置后端归档 SHA-256 校验失败（期望 {}, 实际 {}）",
                expected_sha256, actual_sha256
            ),
        ));
    }
    Ok(())
}

fn extract_tar_stream<R: Read>(reader: &mut R, dest_dir: &Path) -> io::Result<()> {
    let mut header = [0u8; TAR_BLOCK_SIZE];
    let mut pax_overrides: HashMap<String, String> = HashMap::new();
    let mut gnu_long_name: Option<String> = None;
    let mut copy_buf = vec![0u8; 64 * 1024];

    while read_exact_or_eof(reader, &mut header)? {
        if header.iter().all(|&b| b == 0) {
            break;
        }

        let typeflag = header[156];
        let mode = parse_tar_number(&header[100..108]).unwrap_or(0o644) as u32;
        let header_size = parse_tar_number(&header[124..136])?;

        match typeflag {
            b'x' => {
                let raw = read_entry_bytes(reader, header_size)?;
                pax_overrides.extend(parse_pax_headers(&raw));
                continue;
            }
            b'g' => {
                // 全局 PAX 头通常只含元数据，读取跳过即可
                let _ = read_entry_bytes(reader, header_size)?;
                continue;
            }
            b'L' => {
                let raw = read_entry_bytes(reader, header_size)?;
                gnu_long_name = Some(parse_cstr_field(&raw));
                continue;
            }
            _ => {}
        }

        let size = pax_overrides
            .remove("size")
            .and_then(|s| s.parse::<u64>().ok())
            .unwrap_or(header_size);

        let raw_name = if let Some(p) = pax_overrides.remove("path") {
            p
        } else if let Some(g) = gnu_long_name.take() {
            g
        } else {
            let name = parse_cstr_field(&header[0..100]);
            let prefix = parse_cstr_field(&header[345..500]);
            if prefix.is_empty() {
                name
            } else {
                format!("{prefix}/{name}")
            }
        };
        pax_overrides.clear();

        let rel_path = sanitize_relative_path(&raw_name)?;
        let pad = (TAR_BLOCK_SIZE - ((size as usize) % TAR_BLOCK_SIZE)) % TAR_BLOCK_SIZE;

        if rel_path.as_os_str().is_empty() {
            skip_exact(reader, size + pad as u64)?;
            continue;
        }

        let target = long_path_safe(&dest_dir.join(&rel_path));
        match typeflag {
            b'5' => {
                fs::create_dir_all(&target)?;
                if size + pad as u64 > 0 {
                    skip_exact(reader, size + pad as u64)?;
                }
            }
            b'0' | 0 => {
                if let Some(parent) = target.parent() {
                    fs::create_dir_all(parent)?;
                }
                let mut out = File::create(&target)?;
                let mut left = size;
                while left > 0 {
                    let want = (left as usize).min(copy_buf.len());
                    let n = reader.read(&mut copy_buf[..want])?;
                    if n == 0 {
                        return Err(io::Error::new(
                            io::ErrorKind::UnexpectedEof,
                            format!("解压条目时意外 EOF: {raw_name}"),
                        ));
                    }
                    out.write_all(&copy_buf[..n])?;
                    left -= n as u64;
                }
                if pad > 0 {
                    skip_exact(reader, pad as u64)?;
                }
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let perm =
                        fs::Permissions::from_mode(if mode & 0o111 != 0 { 0o755 } else { 0o644 });
                    let _ = fs::set_permissions(&target, perm);
                }
                #[cfg(not(unix))]
                {
                    let _ = mode;
                }
            }
            _ => {
                // 跳过非常规条目（打包阶段已启用 dereference，不会出现符号链接）
                skip_exact(reader, size + pad as u64)?;
            }
        }
    }

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use flate2::write::GzEncoder;
    use flate2::Compression;

    fn build_tar_header(name: &str, size: u64, typeflag: u8) -> [u8; TAR_BLOCK_SIZE] {
        let mut h = [0u8; TAR_BLOCK_SIZE];
        let nb = name.as_bytes();
        h[..nb.len().min(100)].copy_from_slice(&nb[..nb.len().min(100)]);
        h[100..107].copy_from_slice(b"0000644");
        h[108..115].copy_from_slice(b"0000000");
        h[116..123].copy_from_slice(b"0000000");
        let size_oct = format!("{size:011o}");
        h[124..135].copy_from_slice(size_oct.as_bytes());
        h[136..147].copy_from_slice(b"00000000000");
        h[148..156].copy_from_slice(b"        ");
        h[156] = typeflag;
        h[257..263].copy_from_slice(b"ustar\0");
        h[263..265].copy_from_slice(b"00");
        let sum: u32 = h.iter().map(|&b| u32::from(b)).sum();
        let sum_oct = format!("{sum:06o}\0 ");
        h[148..156].copy_from_slice(sum_oct.as_bytes());
        h
    }

    fn append_tar_entry(tar: &mut Vec<u8>, name: &str, content: &[u8], typeflag: u8) {
        tar.extend_from_slice(&build_tar_header(name, content.len() as u64, typeflag));
        tar.extend_from_slice(content);
        let pad = (TAR_BLOCK_SIZE - (content.len() % TAR_BLOCK_SIZE)) % TAR_BLOCK_SIZE;
        tar.resize(tar.len() + pad, 0);
    }

    fn pax_record(key: &str, val: &str) -> Vec<u8> {
        let body = format!(" {key}={val}\n");
        let mut total = body.len() + 1;
        loop {
            let candidate = format!("{total}{body}");
            if candidate.len() == total {
                return candidate.into_bytes();
            }
            total = candidate.len();
        }
    }

    #[test]
    fn extract_ustar_and_pax_long_utf8_paths() {
        let mut tar = Vec::new();
        append_tar_entry(&mut tar, "python.exe", b"stub-python", b'0');

        let long_path = format!(
            "Lib/site-packages/{}/中文模块/payload.txt",
            "very_long_segment_".repeat(8)
        );
        let pax = pax_record("path", &long_path);
        append_tar_entry(&mut tar, "PaxHeaders/long", &pax, b'x');
        append_tar_entry(&mut tar, "truncated_placeholder", b"hello-pax", b'0');
        tar.resize(tar.len() + TAR_BLOCK_SIZE * 2, 0);

        let mut enc = GzEncoder::new(Vec::new(), Compression::fast());
        enc.write_all(&tar).unwrap();
        let gz_bytes = enc.finish().unwrap();

        let digest = Sha256::digest(&gz_bytes);
        let sha_hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();

        let base = std::env::temp_dir().join(format!("ap_tar_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        let archive = base.join("test.tar.gz");
        let out_dir = base.join("out");
        fs::create_dir_all(&out_dir).unwrap();
        fs::write(&archive, &gz_bytes).unwrap();

        extract_and_verify_tar_gz(&archive, &out_dir, &sha_hex).unwrap();
        assert_eq!(
            fs::read(out_dir.join("python.exe")).unwrap(),
            b"stub-python"
        );
        assert_eq!(fs::read(out_dir.join(&long_path)).unwrap(), b"hello-pax");

        // 篡改期望哈希必须拒绝
        assert!(extract_and_verify_tar_gz(&archive, &out_dir, "0".repeat(64).as_str()).is_err());
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn reject_path_traversal() {
        assert!(sanitize_relative_path("../escape.txt").is_err());
        assert!(sanitize_relative_path("a/../../escape.txt").is_err());
        assert!(sanitize_relative_path("/etc/passwd").is_err());
        assert_eq!(
            sanitize_relative_path("./Lib/site-packages/app/__init__.py").unwrap(),
            PathBuf::from("Lib/site-packages/app/__init__.py")
        );
    }

    #[test]
    fn prepare_and_cleanup_preinstalled_runtime_removes_archive() {
        let mut tar = Vec::new();
        append_tar_entry(&mut tar, "python.exe", b"stub-py", b'0');
        tar.resize(tar.len() + TAR_BLOCK_SIZE * 2, 0);

        let mut enc = GzEncoder::new(Vec::new(), Compression::fast());
        enc.write_all(&tar).unwrap();
        let gz_bytes = enc.finish().unwrap();
        let digest = Sha256::digest(&gz_bytes);
        let sha_hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();

        let base = std::env::temp_dir().join(format!("ap_prep_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        let archive = base.join("backend-runtime.tar.gz");
        fs::write(&archive, &gz_bytes).unwrap();

        let locator = BundledRuntimeLocator {
            manifest: BundledRuntimeManifest {
                schema_version: 1,
                app_version: "1.1.0".to_string(),
                archive: "backend-runtime.tar.gz".to_string(),
                python_relpath: "python.exe".to_string(),
                sha256: sha_hex.clone(),
            },
            archive_path: archive.clone(),
        };
        let target_dir = base.join("runtime");

        let prepared = prepare_runtime_into_dir(&locator, &target_dir, true, false).unwrap();
        assert!(prepared.extracted_now);
        assert!(prepared.python_exe.is_file());
        assert!(!archive.exists(), "remove_archive=true 后应移除大归档");
        assert_eq!(
            fs::read_to_string(target_dir.join(READY_MARKER_FILENAME)).unwrap(),
            sha_hex
        );

        // 幂等二次调用应直接命中缓存（无需归档再次存在）
        let again = prepare_runtime_into_dir(&locator, &target_dir, true, false).unwrap();
        assert!(!again.extracted_now);

        // 卸载清理防误删护栏与正常清理
        let unsafe_dir = base.join("not_runtime");
        fs::create_dir_all(&unsafe_dir).unwrap();
        assert!(cleanup_runtime_dir(&unsafe_dir).is_err());
        cleanup_runtime_dir(&target_dir).unwrap();
        assert!(!target_dir.exists());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn prepare_runtime_deferred_cleanup_preserves_old_until_async_sweep() {
        let make_archive = |payload: &[u8], out_path: &Path| -> String {
            let mut tar = Vec::new();
            append_tar_entry(&mut tar, "python.exe", payload, b'0');
            tar.resize(tar.len() + TAR_BLOCK_SIZE * 2, 0);
            let mut enc = GzEncoder::new(Vec::new(), Compression::fast());
            enc.write_all(&tar).unwrap();
            let gz_bytes = enc.finish().unwrap();
            let digest = Sha256::digest(&gz_bytes);
            let sha_hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
            fs::write(out_path, &gz_bytes).unwrap();
            sha_hex
        };

        let base = std::env::temp_dir().join(format!("ap_defer_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        let target_dir = base.join("runtime");

        let archive_v1 = base.join("rt_v1.tar.gz");
        let sha_v1 = make_archive(b"py-v1", &archive_v1);
        let loc_v1 = BundledRuntimeLocator {
            manifest: BundledRuntimeManifest {
                schema_version: 1,
                app_version: "2.1.0".to_string(),
                archive: "rt_v1.tar.gz".to_string(),
                python_relpath: "python.exe".to_string(),
                sha256: sha_v1,
            },
            archive_path: archive_v1,
        };
        prepare_runtime_into_dir(&loc_v1, &target_dir, true, true).unwrap();
        assert_eq!(fs::read(target_dir.join("python.exe")).unwrap(), b"py-v1");

        // 覆盖升级到 v2 并开启延迟清理：主目录立即可用，旧目录重命名为 runtime.old.<pid> 留待后台回收
        let archive_v2 = base.join("rt_v2.tar.gz");
        let sha_v2 = make_archive(b"py-v2", &archive_v2);
        let loc_v2 = BundledRuntimeLocator {
            manifest: BundledRuntimeManifest {
                schema_version: 1,
                app_version: "2.2.0".to_string(),
                archive: "rt_v2.tar.gz".to_string(),
                python_relpath: "python.exe".to_string(),
                sha256: sha_v2,
            },
            archive_path: archive_v2,
        };
        prepare_runtime_into_dir(&loc_v2, &target_dir, true, true).unwrap();
        assert_eq!(fs::read(target_dir.join("python.exe")).unwrap(), b"py-v2");

        let old_dir = base.join(format!("runtime.old.{}", std::process::id()));
        assert!(old_dir.is_dir(), "defer_old_cleanup=true 时应暂留 runtime.old.<pid>");
        let stale_tmp = base.join("runtime.tmp.99999");
        fs::create_dir_all(&stale_tmp).unwrap();

        cleanup_stale_sibling_runtime_dirs(&target_dir);
        assert!(!old_dir.exists(), "后台回收应清理 runtime.old.*");
        assert!(!stale_tmp.exists(), "后台回收应清理残留 runtime.tmp.*");
        assert_eq!(
            fs::read(target_dir.join("python.exe")).unwrap(),
            b"py-v2",
            "后台回收不得影响当前活跃 runtime"
        );

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    #[ignore = "需先运行 bundle-backend.py 生成真实归档，手动通过 cargo test --lib -- --ignored 执行"]
    fn extract_real_bundled_runtime_archive() {
        let res_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("resources");
        let manifest_path = res_dir.join(MANIFEST_FILENAME);
        let raw = fs::read_to_string(&manifest_path).expect("读取真实 manifest 失败");
        let manifest: BundledRuntimeManifest =
            serde_json::from_str(&raw).expect("解析真实 manifest 失败");
        let archive_path = res_dir.join(&manifest.archive);
        let custom_out = std::env::var_os("ALPHAPULSE_TEST_EXTRACT_OUT").map(PathBuf::from);
        let out_dir = custom_out.clone().unwrap_or_else(|| {
            std::env::temp_dir().join(format!("ap_real_rt_test_{}", std::process::id()))
        });
        let _ = fs::remove_dir_all(&out_dir);
        fs::create_dir_all(&out_dir).unwrap();

        let started = std::time::Instant::now();
        extract_and_verify_tar_gz(&archive_path, &out_dir, &manifest.sha256)
            .expect("真实内置后端归档校验与解包失败");
        let elapsed = started.elapsed();
        let python_exe = out_dir.join(&manifest.python_relpath);
        assert!(
            python_exe.is_file(),
            "解包后缺少 Python 入口: {python_exe:?}"
        );
        println!(
            "REAL_EXTRACT_OK elapsed={:.2}s python={}",
            elapsed.as_secs_f64(),
            python_exe.display()
        );

        if custom_out.is_none() {
            let _ = fs::remove_dir_all(&out_dir);
        }
    }
}
