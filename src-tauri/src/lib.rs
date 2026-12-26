use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use futures_util::StreamExt;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use tauri::{AppHandle, Emitter, State};
use tauri_plugin_shell::ShellExt;
use tokio::process::Command;

const DEFAULT_SERVER_URL: &str = "https://toontown.puffsco.com";
const CLIENT_RELEASE_REPO: &str = "lPuffyy/open-toontown-anywhere";
const HD_PACK_FILENAME: &str = "hd_restoration.zip";
const HD_PACK_URL: &str = "https://github.com/lPuffyy/toontown-anywhere-resources/releases/download/hd-restoration-v1/hd_restoration.zip";
const HD_PACK_SHA256: &str = "473d32f5c3975b351fd13b7adbf20637565d3bcb7ae59b4daecef33eee26669b";
const HD_PACK_SIZE: u64 = 176_857_978;
const UPDATE_PUBKEY_HEX: &str = "7f19a76fe5bd05b700545164589ff5e34bfda512e9e1d44d4e3ca14e2ec388ed";
const RESTART_EXIT_CODE: i32 = 42;

#[derive(Clone)]
struct LauncherConfig {
    server_url: String,
    data_dir: PathBuf,
    http: Client,
}

#[derive(Serialize)]
struct LauncherInfo {
    launcher_version: String,
    client_version: Option<String>,
    server_url: String,
}

#[derive(Serialize)]
struct AuthResult {
    token: String,
    needs_recovery_setup: bool,
}

#[derive(Serialize)]
struct AuthError {
    message: String,
    rejected: bool,
}

#[derive(Serialize, Clone)]
struct ProgressPayload {
    percent: f64,
    message: String,
}

#[derive(Deserialize, Serialize, Clone)]
struct ClientManifest {
    version: String,
    platform: String,
    file: String,
    size: u64,
    sha256: String,
    #[serde(default)]
    url: String,
}

#[derive(Deserialize)]
struct GitHubRelease {
    tag_name: String,
    assets: Vec<GitHubAsset>,
}

#[derive(Deserialize)]
struct GitHubAsset {
    name: String,
    browser_download_url: String,
}

fn current_platform() -> &'static str {
    if cfg!(target_os = "windows") {
        "win64"
    } else if cfg!(target_os = "macos") {
        if cfg!(target_arch = "aarch64") {
            "macos-arm64"
        } else {
            "macos-x64"
        }
    } else if cfg!(target_arch = "aarch64") {
        "linux-arm64"
    } else {
        "linux64"
    }
}

fn client_binary_name() -> &'static str {
    if cfg!(target_os = "windows") {
        "ToontownAnywhere.exe"
    } else {
        "ToontownAnywhere"
    }
}

fn parse_server_override() -> String {
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        if arg == "--server" {
            if let Some(val) = args.next() {
                return val.trim_end_matches('/').to_string();
            }
        } else if let Some(val) = arg.strip_prefix("--server=") {
            return val.trim_end_matches('/').to_string();
        }
    }
    if let Ok(env_url) = std::env::var("TTA_SERVER") {
        if !env_url.trim().is_empty() {
            return env_url.trim().trim_end_matches('/').to_string();
        }
    }
    DEFAULT_SERVER_URL.to_string()
}

fn user_data_dir() -> PathBuf {
    if let Ok(override_dir) = std::env::var("OT_USER_DATA_DIR") {
        if !override_dir.trim().is_empty() {
            return PathBuf::from(override_dir);
        }
    }
    let base = dirs::data_dir().unwrap_or_else(|| PathBuf::from("."));
    base.join("ToontownAnywhere")
}

fn emit_progress(app: &AppHandle, percent: f64, message: impl Into<String>) {
    let _ = app.emit(
        "install-progress",
        ProgressPayload {
            percent,
            message: message.into(),
        },
    );
}

fn verify_ed25519(data: &[u8], sig_hex: &str) -> Result<(), String> {
    let pub_bytes = hex::decode(UPDATE_PUBKEY_HEX).map_err(|e| e.to_string())?;
    let pub_arr: [u8; 32] = pub_bytes
        .try_into()
        .map_err(|_| "Invalid embedded public key length".to_string())?;
    let key = VerifyingKey::from_bytes(&pub_arr).map_err(|e| e.to_string())?;
    let sig_bytes = hex::decode(sig_hex.trim()).map_err(|e| format!("Invalid signature hex: {e}"))?;
    let sig_arr: [u8; 64] = sig_bytes
        .try_into()
        .map_err(|_| "Invalid signature length".to_string())?;
    let sig = Signature::from_bytes(&sig_arr);
    key.verify(data, &sig)
        .map_err(|_| "Client manifest signature verification failed".to_string())
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hex::encode(hasher.finalize())
}

async fn download_bytes(
    app: &AppHandle,
    http: &Client,
    url: &str,
    base_pct: f64,
    span_pct: f64,
    label: &str,
) -> Result<Vec<u8>, String> {
    let resp = http
        .get(url)
        .send()
        .await
        .map_err(|e| format!("Failed to download {label}: {e}"))?;
    if !resp.status().is_success() {
        return Err(format!("Server returned {} for {label}", resp.status()));
    }
    let total = resp.content_length().unwrap_or(0);
    let throttle_ms: u64 = std::env::var("OT_THROTTLE_MS")
        .ok()
        .and_then(|v| v.trim().parse().ok())
        .unwrap_or(0);
    let mut buf = Vec::new();
    let mut stream = resp.bytes_stream();
    while let Some(chunk) = stream.next().await {
        let chunk = chunk.map_err(|e| format!("Download error for {label}: {e}"))?;
        buf.extend_from_slice(&chunk);
        if total > 0 {
            let frac = (buf.len() as f64 / total as f64).min(1.0);
            emit_progress(app, base_pct + span_pct * frac, format!("Downloading {label}..."));
        }
        if throttle_ms > 0 {
            tokio::time::sleep(std::time::Duration::from_millis(throttle_ms)).await;
        }
    }
    Ok(buf)
}

fn extract_zip_into(bytes: &[u8], dest: &Path, strip_prefix: Option<&str>) -> Result<(), String> {
    std::fs::create_dir_all(dest).map_err(|e| e.to_string())?;
    let reader = Cursor::new(bytes);
    let mut archive = zip::ZipArchive::new(reader).map_err(|e| format!("Invalid zip: {e}"))?;
    for i in 0..archive.len() {
        let mut file = archive.by_index(i).map_err(|e| e.to_string())?;
        let Some(enclosed) = file.enclosed_name() else {
            continue;
        };
        let rel = if let Some(prefix) = strip_prefix {
            enclosed.strip_prefix(prefix).unwrap_or(&enclosed).to_path_buf()
        } else {
            enclosed.to_path_buf()
        };
        if rel.as_os_str().is_empty() {
            continue;
        }
        let out_path = dest.join(rel);
        if file.is_dir() {
            std::fs::create_dir_all(&out_path).map_err(|e| e.to_string())?;
        } else {
            if let Some(parent) = out_path.parent() {
                std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
            }
            let mut out = std::fs::File::create(&out_path).map_err(|e| e.to_string())?;
            std::io::copy(&mut file, &mut out).map_err(|e| e.to_string())?;
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                if let Some(mode) = file.unix_mode() {
                    let _ = std::fs::set_permissions(&out_path, std::fs::Permissions::from_mode(mode));
                }
            }
        }
    }
    Ok(())
}

fn extract_targz_into(bytes: &[u8], dest: &Path, strip_prefix: Option<&str>) -> Result<(), String> {
    std::fs::create_dir_all(dest).map_err(|e| e.to_string())?;
    let gz = flate2::read::GzDecoder::new(Cursor::new(bytes));
    let mut archive = tar::Archive::new(gz);
    for entry in archive.entries().map_err(|e| format!("Invalid tar.gz: {e}"))? {
        let mut entry = entry.map_err(|e| e.to_string())?;
        let path = entry.path().map_err(|e| e.to_string())?.to_path_buf();
        let rel = if let Some(prefix) = strip_prefix {
            path.strip_prefix(prefix).unwrap_or(&path).to_path_buf()
        } else {
            path
        };
        if rel.as_os_str().is_empty() {
            continue;
        }
        let out_path = dest.join(rel);
        if entry.header().entry_type().is_dir() {
            std::fs::create_dir_all(&out_path).map_err(|e| e.to_string())?;
        } else {
            if let Some(parent) = out_path.parent() {
                std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
            }
            entry.unpack(&out_path).map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

#[tauri::command]
fn get_launcher_info(cfg: State<'_, Arc<LauncherConfig>>) -> LauncherInfo {
    let ver_file = cfg.data_dir.join("client").join("version.txt");
    let client_version = std::fs::read_to_string(ver_file)
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    LauncherInfo {
        launcher_version: env!("CARGO_PKG_VERSION").to_string(),
        client_version,
        server_url: cfg.server_url.clone(),
    }
}

#[tauri::command]
fn open_url(app: AppHandle, url: String) -> Result<(), String> {
    app.shell().open(url, None).map_err(|e| e.to_string())
}

// Both sign-in routes end the same way: the server answers with a play token in the X-TTA-Token header.
async fn post_auth(cfg: &LauncherConfig, path: &str, body: String) -> Result<AuthResult, AuthError> {
    let url = format!("{}{}", cfg.server_url, path);
    let resp = cfg
        .http
        .post(&url)
        .body(body)
        .send()
        .await
        .map_err(|e| AuthError {
            message: format!("Could not reach server: {e}"),
            rejected: false,
        })?;
    let status = resp.status();
    let token = resp
        .headers()
        .get("X-TTA-Token")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_string();
    let text = resp.text().await.unwrap_or_default();
    if !status.is_success() {
        let rejected = status == reqwest::StatusCode::UNAUTHORIZED
            || status == reqwest::StatusCode::FORBIDDEN;
        return Err(AuthError {
            message: if text.trim().is_empty() {
                format!("Sign-in failed ({status})")
            } else {
                text
            },
            rejected,
        });
    }
    if token.is_empty() {
        return Err(AuthError {
            message: "Server did not return a play token.".to_string(),
            rejected: false,
        });
    }
    Ok(AuthResult {
        token,
        needs_recovery_setup: text.trim() == "setup",
    })
}

#[tauri::command]
async fn auth_login(
    cfg: State<'_, Arc<LauncherConfig>>,
    username: String,
    password: String,
) -> Result<AuthResult, AuthError> {
    post_auth(&cfg, "/auth", format!("{}:{}", username.trim(), password)).await
}

// Sign in again with the token saved from the last sign-in instead of the password. The server answers with a fresh token.
#[tauri::command]
async fn auth_token_login(
    cfg: State<'_, Arc<LauncherConfig>>,
    token: String,
) -> Result<AuthResult, AuthError> {
    post_auth(&cfg, "/auth/token", token.trim().to_string()).await
}

#[tauri::command]
async fn auth_recover(
    cfg: State<'_, Arc<LauncherConfig>>,
    username: String,
    nick: String,
    toon: String,
    new_password: String,
) -> Result<(), String> {
    let url = format!("{}/recover", cfg.server_url);
    let body = format!("{}\n{}\n{}\n{}", username.trim(), nick.trim(), toon.trim(), new_password);
    let resp = cfg
        .http
        .post(&url)
        .body(body)
        .send()
        .await
        .map_err(|e| format!("Could not reach server: {e}"))?;
    let status = resp.status();
    let text = resp.text().await.unwrap_or_default();
    if !status.is_success() {
        return Err(if text.trim().is_empty() {
            format!("Recovery failed ({status})")
        } else {
            text
        });
    }
    Ok(())
}

#[tauri::command]
async fn auth_set_recovery(
    cfg: State<'_, Arc<LauncherConfig>>,
    token: String,
    nick: String,
    toon: String,
) -> Result<(), String> {
    let url = format!("{}/setrecovery", cfg.server_url);
    let body = format!("{}\n{}\n{}", token.trim(), nick.trim(), toon.trim());
    let resp = cfg
        .http
        .post(&url)
        .body(body)
        .send()
        .await
        .map_err(|e| format!("Could not reach server: {e}"))?;
    let status = resp.status();
    let text = resp.text().await.unwrap_or_default();
    if !status.is_success() {
        return Err(if text.trim().is_empty() {
            format!("Could not save recovery answers ({status})")
        } else {
            text
        });
    }
    Ok(())
}

fn local_dev_client() -> Option<(PathBuf, PathBuf)> {
    let src = std::env::var("OT_LOCAL_SRC_DIR").ok()?;
    let src_dir = PathBuf::from(src.trim());
    if !src_dir.is_dir() {
        return None;
    }
    let py = std::env::var("OT_LOCAL_PYTHON")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            let venv_py = if cfg!(target_os = "windows") {
                src_dir.join(".venv").join("Scripts").join("python.exe")
            } else {
                src_dir.join(".venv").join("bin").join("python")
            };
            if venv_py.is_file() {
                venv_py
            } else {
                PathBuf::from("python3")
            }
        });
    Some((src_dir, py))
}

async fn ensure_native_client(app: &AppHandle, cfg: &LauncherConfig) -> Result<(), String> {
    if local_dev_client().is_some() {
        emit_progress(app, 42.0, "Using local Python client (dev mode)...");
        return Ok(());
    }
    let client_dir = cfg.data_dir.join("client");
    let exe_path = client_dir.join(client_binary_name());
    let ver_path = client_dir.join("version.txt");
    let local_ver = std::fs::read_to_string(&ver_path)
        .ok()
        .map(|s| s.trim().to_string())
        .unwrap_or_default();

    emit_progress(app, 6.0, "Checking for native client updates...");
    let releases_url = format!("https://api.github.com/repos/{CLIENT_RELEASE_REPO}/releases");
    let resp = match cfg.http.get(&releases_url).send().await {
        Ok(r) if r.status().is_success() => r,
        Ok(r) => {
            if exe_path.is_file() {
                return Ok(());
            }
            return Err(format!("Could not check client releases (HTTP {})", r.status()));
        }
        Err(e) => {
            if exe_path.is_file() {
                return Ok(());
            }
            return Err(format!("Could not check client releases: {e}"));
        }
    };

    let releases: Vec<GitHubRelease> = resp.json().await.map_err(|e| e.to_string())?;
    let Some(latest) = releases.into_iter().find(|r| r.tag_name.starts_with("native-v")) else {
        if exe_path.is_file() {
            return Ok(());
        }
        return Err("No native-v* client release found on GitHub yet.".to_string());
    };

    let plat = current_platform();
    let manifest_name = format!("{plat}.json");
    let sig_name = format!("{plat}.json.sig");

    let Some(manifest_asset) = latest.assets.iter().find(|a| a.name == manifest_name) else {
        if exe_path.is_file() {
            return Ok(());
        }
        return Err(format!("Release {} is missing {manifest_name}", latest.tag_name));
    };

    let manifest_bytes = download_bytes(app, &cfg.http, &manifest_asset.browser_download_url, 8.0, 2.0, "client manifest").await?;
    if let Some(sig_asset) = latest.assets.iter().find(|a| a.name == sig_name) {
        let sig_bytes = download_bytes(app, &cfg.http, &sig_asset.browser_download_url, 10.0, 1.0, "signature").await?;
        let sig_str = String::from_utf8(sig_bytes).map_err(|_| "Invalid signature UTF-8".to_string())?;
        verify_ed25519(&manifest_bytes, &sig_str)?;
    }

    let manifest: ClientManifest = serde_json::from_slice(&manifest_bytes).map_err(|e| e.to_string())?;
    if exe_path.is_file() && local_ver == manifest.version {
        return Ok(());
    }

    let archive_url = if !manifest.url.is_empty() {
        manifest.url.clone()
    } else {
        latest
            .assets
            .iter()
            .find(|a| a.name == manifest.file)
            .map(|a| a.browser_download_url.clone())
            .ok_or_else(|| format!("Missing archive asset {}", manifest.file))?
    };

    let archive_bytes = download_bytes(app, &cfg.http, &archive_url, 12.0, 28.0, &manifest.file).await?;
    if sha256_hex(&archive_bytes) != manifest.sha256.to_lowercase() {
        return Err("Downloaded client archive failed SHA-256 verification.".to_string());
    }

    emit_progress(app, 42.0, "Installing native client...");
    let staging = cfg.data_dir.join("client.staging");
    let _ = std::fs::remove_dir_all(&staging);
    if manifest.file.ends_with(".tar.gz") {
        extract_targz_into(&archive_bytes, &staging, Some("ToontownAnywhere"))?;
    } else {
        extract_zip_into(&archive_bytes, &staging, Some("ToontownAnywhere"))?;
    }
    let _ = std::fs::remove_dir_all(&client_dir);
    std::fs::rename(&staging, &client_dir).map_err(|e| format!("Failed to activate client: {e}"))?;
    std::fs::write(&ver_path, &manifest.version).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if let Ok(meta) = std::fs::metadata(&exe_path) {
            let mut perms = meta.permissions();
            perms.set_mode(perms.mode() | 0o111);
            let _ = std::fs::set_permissions(&exe_path, perms);
        }
    }
    Ok(())
}

async fn ensure_resource_packs(app: &AppHandle, cfg: &LauncherConfig) -> Result<(), String> {
    emit_progress(app, 45.0, "Checking Toontown resource packs...");
    let packs_url = format!("{}/packs.json", cfg.server_url);
    let resp = cfg
        .http
        .get(&packs_url)
        .send()
        .await
        .map_err(|e| format!("Could not fetch packs.json: {e}"))?;
    if !resp.status().is_success() {
        return Err(format!("Server returned {} for packs.json", resp.status()));
    }
    let packs: Vec<(String, u64)> = resp.json().await.map_err(|e| e.to_string())?;
    let res_dir = cfg.data_dir.join("resources");
    std::fs::create_dir_all(&res_dir).map_err(|e| e.to_string())?;

    let state_path = cfg.data_dir.join("packs-installed.json");
    let mut installed: HashMap<String, u64> = std::fs::read_to_string(&state_path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default();

    let needed: Vec<(String, u64)> = packs
        .into_iter()
        .filter(|(name, size)| {
            name != "_code"
                && (installed.get(name).copied() != Some(*size) || !res_dir.join(name).is_dir())
        })
        .collect();

    if needed.is_empty() {
        emit_progress(app, 98.0, "All game files up to date!");
        return Ok(());
    }

    let total_packs = needed.len() as f64;
    for (idx, (name, size)) in needed.into_iter().enumerate() {
        let base_pct = 48.0 + (idx as f64 / total_packs) * 48.0;
        let span_pct = 48.0 / total_packs;
        let url = format!("{}/_packs/{}.zip?s={}", cfg.server_url, name, size);
        let zip_bytes = download_bytes(app, &cfg.http, &url, base_pct, span_pct * 0.75, &format!("{name}.zip")).await?;
        emit_progress(app, base_pct + span_pct * 0.85, format!("Extracting {name}..."));
        extract_zip_into(&zip_bytes, &res_dir, None)?;
        installed.insert(name, size);
        let json = serde_json::to_string_pretty(&installed).map_err(|e| e.to_string())?;
        std::fs::write(&state_path, json).map_err(|e| e.to_string())?;
    }

    emit_progress(app, 98.0, "Game files ready!");
    Ok(())
}

#[derive(Deserialize, Serialize)]
struct HdPackState {
    sha256: String,
    size: u64,
}

async fn download_hd_pack_to_file(
    app: &AppHandle,
    http: &Client,
    url: &str,
    dest: &Path,
    expected_sha256: &str,
    base_pct: f64,
    span_pct: f64,
) -> Result<u64, String> {
    use tokio::io::AsyncWriteExt;

    let part_path = dest.with_extension("zip.part");
    let resp = http
        .get(url)
        .send()
        .await
        .map_err(|e| format!("Failed to download {HD_PACK_FILENAME}: {e}"))?;
    if !resp.status().is_success() {
        return Err(format!("Server returned {} for {HD_PACK_FILENAME}", resp.status()));
    }
    let total = resp.content_length().unwrap_or(HD_PACK_SIZE);
    let mut file = tokio::fs::File::create(&part_path)
        .await
        .map_err(|e| format!("Failed to create temp file for {HD_PACK_FILENAME}: {e}"))?;
    let mut hasher = Sha256::new();
    let mut written: u64 = 0;
    let mut stream = resp.bytes_stream();
    while let Some(chunk) = stream.next().await {
        let chunk = match chunk {
            Ok(c) => c,
            Err(e) => {
                let _ = tokio::fs::remove_file(&part_path).await;
                return Err(format!("Download error for {HD_PACK_FILENAME}: {e}"));
            }
        };
        if let Err(e) = file.write_all(&chunk).await {
            let _ = tokio::fs::remove_file(&part_path).await;
            return Err(format!("Write error for {HD_PACK_FILENAME}: {e}"));
        }
        hasher.update(&chunk);
        written += chunk.len() as u64;
        if total > 0 {
            let frac = (written as f64 / total as f64).min(1.0);
            emit_progress(
                app,
                base_pct + span_pct * frac,
                "Downloading HD textures...",
            );
        }
    }
    if let Err(e) = file.flush().await {
        let _ = tokio::fs::remove_file(&part_path).await;
        return Err(format!("Flush error for {HD_PACK_FILENAME}: {e}"));
    }
    drop(file);

    let digest = hex::encode(hasher.finalize());
    if digest != expected_sha256 {
        let _ = tokio::fs::remove_file(&part_path).await;
        return Err(format!(
            "Downloaded {HD_PACK_FILENAME} failed SHA-256 verification (got {digest})"
        ));
    }
    tokio::fs::rename(&part_path, dest)
        .await
        .map_err(|e| format!("Failed to activate {HD_PACK_FILENAME}: {e}"))?;
    Ok(written)
}

async fn ensure_hd_restoration_pack(app: &AppHandle, cfg: &LauncherConfig) {
    if std::env::var("OT_HD_NO_DOWNLOAD")
        .ok()
        .map(|v| matches!(v.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
        .unwrap_or(false)
    {
        return;
    }
    let res_dir = cfg.data_dir.join("resources");
    let dest = res_dir.join(HD_PACK_FILENAME);
    let state_path = cfg.data_dir.join("hd-pack-installed.json");

    if let Ok(meta) = std::fs::metadata(&dest) {
        let recorded: Option<HdPackState> = std::fs::read_to_string(&state_path)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok());
        if let Some(state) = recorded {
            if state.sha256 == HD_PACK_SHA256 && state.size == meta.len() {
                return;
            }
        } else if meta.len() == HD_PACK_SIZE {
            // Adopt an already-present matching-size pack without re-downloading.
            let state = HdPackState {
                sha256: HD_PACK_SHA256.to_string(),
                size: meta.len(),
            };
            if let Ok(json) = serde_json::to_string_pretty(&state) {
                let _ = std::fs::write(&state_path, json);
            }
            return;
        }
    }

    if let Err(e) = std::fs::create_dir_all(&res_dir) {
        eprintln!("launcher: could not prepare resources dir for HD pack: {e}");
        return;
    }
    emit_progress(app, 86.0, "Downloading HD textures...");
    match download_hd_pack_to_file(app, &cfg.http, HD_PACK_URL, &dest, HD_PACK_SHA256, 86.0, 12.0).await {
        Ok(size) => {
            let state = HdPackState {
                sha256: HD_PACK_SHA256.to_string(),
                size,
            };
            if let Ok(json) = serde_json::to_string_pretty(&state) {
                let _ = std::fs::write(&state_path, json);
            }
            emit_progress(app, 98.0, "HD textures ready!");
        }
        Err(err) => {
            // HD overlay is optional; native client falls back to Standard textures.
            eprintln!("launcher: skipping optional HD texture pack ({err})");
            emit_progress(app, 98.0, "Continuing with standard textures...");
        }
    }
}

#[tauri::command]
async fn ensure_installed(app: AppHandle, cfg: State<'_, Arc<LauncherConfig>>) -> Result<(), String> {
    ensure_native_client(&app, &cfg).await?;
    ensure_resource_packs(&app, &cfg).await?;
    ensure_hd_restoration_pack(&app, &cfg).await;
    Ok(())
}

// ---- the game's output, kept so "Report Bug" can send it

/// The server takes at most 1 MB per report; this much is kept of each of the two logs.
const LOG_TAIL_BYTES: u64 = 450_000;

/// Starts a new game.log, keeping the one before it as game.prev.log.
fn new_game_log(data_dir: &Path) -> Option<std::fs::File> {
    let dir = data_dir.join("logs");
    std::fs::create_dir_all(&dir).ok()?;
    let _ = std::fs::rename(dir.join("game.log"), dir.join("game.prev.log"));
    std::fs::File::create(dir.join("game.log")).ok()
}

/// Whether a line carries a session token's signature (64 hex digits), from this launch or any earlier one.
fn has_signature(line: &str) -> bool {
    let mut run = 0;
    line.bytes().any(|b| {
        run = if b.is_ascii_hexdigit() { run + 1 } else { 0 };
        run >= 64
    })
}

/// The end of a log file, without lines that could carry a password or a sign-in token.
fn clean_tail(path: &Path) -> String {
    use std::io::{Read, Seek, SeekFrom};
    let mut bytes = Vec::new();
    let mut cut = false;
    if let Ok(mut file) = std::fs::File::open(path) {
        let len = file.metadata().map(|m| m.len()).unwrap_or(0);
        let start = len.saturating_sub(LOG_TAIL_BYTES);
        cut = start > 0;
        let _ = file.seek(SeekFrom::Start(start));
        let _ = file.take(LOG_TAIL_BYTES).read_to_end(&mut bytes);
    }
    String::from_utf8_lossy(&bytes)
        .lines()
        // a tail that starts part way through a line could slip half a secret past the filter
        .skip(usize::from(cut))
        .filter(|line| {
            let low = line.to_lowercase();
            !["passw", "token", "cookie"].iter().any(|w| low.contains(w)) && !has_signature(line)
        })
        .map(|line| format!("{line}\n"))
        .collect()
}

/// Percent-encodes every byte, so any name or note fits in a request header.
fn header_text(s: &str) -> String {
    s.bytes().map(|b| format!("%{b:02X}")).collect()
}

/// Sends the two newest game logs to the server, which passes them on to the team.
/// Returns false when there was no game output to attach.
async fn post_log(
    http: &Client,
    server_url: &str,
    data_dir: &Path,
    name: &str,
    note: &str,
) -> Result<bool, String> {
    let dir = data_dir.join("logs");
    let mut text = format!(
        "launcher {} on {} {}\n",
        env!("CARGO_PKG_VERSION"),
        std::env::consts::OS,
        std::env::consts::ARCH
    );
    let mut attached = false;
    for file in ["game.prev.log", "game.log"] {
        let tail = clean_tail(&dir.join(file));
        attached |= !tail.is_empty();
        text.push_str(&format!("===== {file} =====\n"));
        text.push_str(&tail);
    }
    let res = http
        .post(format!("{server_url}/__sharelog"))
        .header("Content-Type", "text/plain; charset=utf-8")
        .header("X-Log-Name", header_text(name))
        .header("X-Log-Note", header_text(note))
        .timeout(std::time::Duration::from_secs(40))
        .body(text)
        .send()
        .await
        .map_err(|_| "Could not reach the server.".to_string())?;
    match res.status().as_u16() {
        200..=299 => Ok(attached),
        429 => Err("Too many reports sent. Try again later.".to_string()),
        503 => Err("This server does not accept reports yet.".to_string()),
        code => Err(format!("The report could not be sent (error {code}).")),
    }
}

#[tauri::command]
async fn send_log(cfg: State<'_, Arc<LauncherConfig>>, name: String, note: String) -> Result<bool, String> {
    post_log(&cfg.http, &cfg.server_url, &cfg.data_dir, &name, &note).await
}

#[tauri::command]
async fn launch_game(cfg: State<'_, Arc<LauncherConfig>>, token: String) -> Result<(), String> {
    let local_dev = local_dev_client();
    let exe_path = cfg.data_dir.join("client").join(client_binary_name());
    if local_dev.is_none() && !exe_path.is_file() {
        return Err("Native game client is not installed.".to_string());
    }
    let res_dir = cfg.data_dir.join("resources");
    let gameconfig_url = format!("{}/gameconfig.json", cfg.server_url);
    let gameconfig = match cfg.http.get(&gameconfig_url).send().await {
        Ok(r) if r.status().is_success() => r.text().await.unwrap_or_default(),
        _ => String::new(),
    };

    let game_log = new_game_log(&cfg.data_dir);

    loop {
        let mut cmd = if let Some((ref src_dir, ref py)) = local_dev {
            let mut c = Command::new(py);
            c.current_dir(src_dir).arg("-m").arg("native.main");
            c
        } else if cfg!(all(target_os = "linux", target_arch = "aarch64"))
            && {
                use std::io::Read;
                let mut hdr = [0u8; 20];
                std::fs::File::open(&exe_path)
                    .and_then(|mut f| f.read_exact(&mut hdr))
                    .is_ok()
                    && &hdr[0..4] == b"\x7fELF"
                    && hdr[18] == 0x3e
                    && hdr[19] == 0x00
            }
            && Path::new("/usr/bin/FEX").is_file()
        {
            // On arm64 Linux with FEX, wrap x86_64 clients. Use `userpages 4k` when Aurora's
            // per-process 4K page launcher is present (16K/64K kernels); otherwise run FEX directly.
            let mut c = if Path::new("/usr/bin/userpages").is_file() {
                let mut c = Command::new("/usr/bin/userpages");
                c.arg("4k").arg("FEX");
                c
            } else {
                Command::new("/usr/bin/FEX")
            };
            c.arg(&exe_path);
            c
        } else {
            Command::new(&exe_path)
        };
        if local_dev.is_none() {
            cmd.current_dir(&cfg.data_dir);
        }
        cmd.arg("--server")
            .arg(&cfg.server_url)
            .arg("--token")
            .arg(&token)
            .arg("--resources")
            .arg(&res_dir)
            .arg("--data-dir")
            .arg(&cfg.data_dir)
            .env("OT_LAUNCHER_MANAGED", "1")
            // unbuffered, so the last lines before a crash reach the log
            .env("PYTHONUNBUFFERED", "1")
            .stdin(Stdio::null());
        if let Some(log) = game_log.as_ref() {
            if let (Ok(out), Ok(err)) = (log.try_clone(), log.try_clone()) {
                cmd.stdout(Stdio::from(out)).stderr(Stdio::from(err));
            }
        }
        if !gameconfig.trim().is_empty() {
            cmd.arg("--gameconfig").arg(gameconfig.trim());
        }

        let status = cmd
            .status()
            .await
            .map_err(|e| format!("Failed to start game client: {e}"))?;
        if status.code() == Some(RESTART_EXIT_CODE) {
            continue;
        }
        break;
    }

    Ok(())
}

pub fn run() {
    let http = Client::builder()
        .user_agent("ToontownAnywhere-Launcher/0.1.0")
        .build()
        .expect("HTTP client");
    let cfg = Arc::new(LauncherConfig {
        server_url: parse_server_override(),
        data_dir: user_data_dir(),
        http,
    });

    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_process::init())
        .manage(cfg)
        .setup(|app| {
            // The updater plugin refuses to start without a real public key, so it is only registered once one is set in
            // tauri.conf.json (plugins.updater.pubkey). Until then the launcher runs as before and simply never self-updates.
            #[cfg(desktop)]
            {
                let key = app
                    .config()
                    .plugins
                    .0
                    .get("updater")
                    .and_then(|c| c.get("pubkey"))
                    .and_then(|v| v.as_str())
                    .unwrap_or("");
                if !key.is_empty() && !key.starts_with("REPLACE") {
                    app.handle().plugin(tauri_plugin_updater::Builder::new().build())?;
                }
            }
            let _ = app;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_launcher_info,
            open_url,
            auth_login,
            auth_token_login,
            auth_recover,
            auth_set_recovery,
            ensure_installed,
            launch_game,
            send_log,
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

#[cfg(test)]
mod log_tests {
    use super::*;

    #[test]
    fn signed_lines_and_a_cut_first_line_are_left_out() {
        let path = std::env::temp_dir().join(format!("tta-cleantail-{}.log", std::process::id()));
        let signature = "0123456789abcdef".repeat(4);
        let filler = "x".repeat(LOG_TAIL_BYTES as usize);
        std::fs::write(&path, format!("{filler}\nplain line\nname|1|0|{signature}\nmy Password\n")).unwrap();
        let kept = clean_tail(&path);
        std::fs::remove_file(&path).ok();
        assert_eq!(kept, "plain line\n");
    }
}
