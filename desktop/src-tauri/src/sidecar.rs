use serde::{Deserialize, Serialize};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

pub const BACKEND_HOST: &str = "127.0.0.1";
pub const BACKEND_PORT: u16 = 8788;
pub const BACKEND_URL: &str = "http://127.0.0.1:8788";
const HEALTH_PATH: &str = "/api/health";
const ROOT_ENV_VAR: &str = "JOB_AGENT_ROOT";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BackendStatus {
    pub running: bool,
    pub managed: bool,
    pub url: String,
    pub pid: Option<u32>,
}

#[derive(Default)]
struct SidecarInner {
    child: Option<Child>,
    managed: bool,
    shutting_down: bool,
}

#[derive(Clone)]
pub struct SidecarState {
    inner: Arc<Mutex<SidecarInner>>,
}

impl Default for SidecarState {
    fn default() -> Self {
        Self::new()
    }
}

impl SidecarState {
    pub fn new() -> Self {
        Self {
            inner: Arc::new(Mutex::new(SidecarInner::default())),
        }
    }

    /// Checks whether the local backend is already running; if not, spawns it
    /// and polls `/api/health` on a background thread so UI startup stays fast.
    pub fn ensure_started_async(&self) {
        let state = self.clone();
        thread::spawn(move || {
            if let Err(err) = state.ensure_started(Duration::from_secs(15)) {
                eprintln!("[sidecar] failed to start backend: {err}");
            }
        });
    }

    /// Ensures the backend is running. If an external instance is already
    /// healthy on `127.0.0.1:8788`, marks `managed = false` without spawning.
    pub fn ensure_started(&self, wait_timeout: Duration) -> Result<BackendStatus, String> {
        {
            let mut guard = self
                .inner
                .lock()
                .map_err(|_| "Sidecar state lock poisoned".to_string())?;
            guard.shutting_down = false;
            refresh_child_state(&mut guard);

            if guard.child.is_some() {
                let pid = guard.child.as_ref().map(|c| c.id());
                let running = check_backend_health(BACKEND_HOST, BACKEND_PORT, Duration::from_millis(400));
                return Ok(BackendStatus {
                    running,
                    managed: true,
                    url: BACKEND_URL.to_string(),
                    pid,
                });
            }
        }

        if check_backend_health(BACKEND_HOST, BACKEND_PORT, Duration::from_millis(400)) {
            if let Ok(mut guard) = self.inner.lock() {
                guard.managed = false;
            }
            return Ok(BackendStatus {
                running: true,
                managed: false,
                url: BACKEND_URL.to_string(),
                pid: None,
            });
        }

        let root = resolve_project_root().ok_or_else(|| {
            format!(
                "Could not locate job-agent project root (expected main.py and pyproject.toml, or set {ROOT_ENV_VAR})"
            )
        })?;

        let child = spawn_backend_process(&root)?;
        let pid = child.id();

        {
            let mut guard = self
                .inner
                .lock()
                .map_err(|_| "Sidecar state lock poisoned".to_string())?;
            if guard.shutting_down {
                let mut child = child;
                terminate_child(&mut child);
                return Err("Sidecar startup aborted during shutdown".to_string());
            }
            guard.child = Some(child);
            guard.managed = true;
        }

        let running = self.wait_for_health(wait_timeout);
        Ok(BackendStatus {
            running,
            managed: true,
            url: BACKEND_URL.to_string(),
            pid: Some(pid),
        })
    }

    /// Returns the current backend status, checking live health over HTTP.
    pub fn status(&self) -> BackendStatus {
        let (managed, pid) = match self.inner.lock() {
            Ok(mut guard) => {
                refresh_child_state(&mut guard);
                let pid = guard.child.as_ref().map(|c| c.id());
                (guard.managed && pid.is_some(), pid)
            }
            Err(_) => (false, None),
        };

        let running = check_backend_health(BACKEND_HOST, BACKEND_PORT, Duration::from_millis(350));

        BackendStatus {
            running,
            managed,
            url: BACKEND_URL.to_string(),
            pid,
        }
    }

    /// Stops any managed child process and starts a fresh backend instance.
    pub fn restart(&self) -> Result<BackendStatus, String> {
        self.stop_managed_child();

        // Give the OS a brief moment to release the socket before spawning.
        let release_deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < release_deadline {
            if !check_backend_health(BACKEND_HOST, BACKEND_PORT, Duration::from_millis(150)) {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }

        self.ensure_started(Duration::from_secs(8))
    }

    /// Gracefully terminates the managed backend child process (idempotent).
    pub fn shutdown(&self) {
        if let Ok(mut guard) = self.inner.lock() {
            guard.shutting_down = true;
        }
        self.stop_managed_child();
    }

    fn stop_managed_child(&self) {
        let child_opt = match self.inner.lock() {
            Ok(mut guard) => {
                guard.managed = false;
                guard.child.take()
            }
            Err(_) => None,
        };

        if let Some(mut child) = child_opt {
            terminate_child(&mut child);
        }
    }

    fn wait_for_health(&self, timeout: Duration) -> bool {
        let deadline = Instant::now() + timeout;
        while Instant::now() < deadline {
            if let Ok(mut guard) = self.inner.lock() {
                if guard.shutting_down {
                    return false;
                }
                refresh_child_state(&mut guard);
                if guard.child.is_none() {
                    return false;
                }
            }

            if check_backend_health(BACKEND_HOST, BACKEND_PORT, Duration::from_millis(250)) {
                return true;
            }
            thread::sleep(Duration::from_millis(200));
        }
        check_backend_health(BACKEND_HOST, BACKEND_PORT, Duration::from_millis(250))
    }
}

impl Drop for SidecarInner {
    fn drop(&mut self) {
        if let Some(mut child) = self.child.take() {
            terminate_child(&mut child);
        }
    }
}

fn refresh_child_state(guard: &mut SidecarInner) {
    if let Some(child) = guard.child.as_mut() {
        match child.try_wait() {
            Ok(Some(_exit_status)) => {
                guard.child = None;
                guard.managed = false;
            }
            Ok(None) => {}
            Err(_) => {
                guard.child = None;
                guard.managed = false;
            }
        }
    }
}

fn terminate_child(child: &mut Child) {
    if let Ok(Some(_)) = child.try_wait() {
        return;
    }

    #[cfg(unix)]
    {
        let pid = child.id().to_string();
        let _ = Command::new("kill")
            .args(["-TERM", &pid])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();

        let deadline = Instant::now() + Duration::from_millis(1500);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = child.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(50));
        }
    }

    let _ = child.kill();
    let _ = child.wait();
}

/// Checks whether a directory looks like the `job-agent` project root.
pub fn is_project_root(dir: &Path) -> bool {
    dir.join("main.py").is_file() && dir.join("pyproject.toml").is_file()
}

/// Walks upward from `start` until a directory containing both `main.py` and `pyproject.toml` is found.
pub fn walk_up_for_project_root(start: &Path) -> Option<PathBuf> {
    let mut current = if start.is_file() {
        start.parent()?.to_path_buf()
    } else {
        start.to_path_buf()
    };

    loop {
        if is_project_root(&current) {
            return Some(current);
        }
        if !current.pop() {
            return None;
        }
    }
}

/// Resolves the project root from candidate starting paths (walking upward)
/// with a fallback to an optional `JOB_AGENT_ROOT` path.
pub fn resolve_project_root_from(
    search_starts: &[PathBuf],
    env_fallback: Option<PathBuf>,
) -> Option<PathBuf> {
    for start in search_starts {
        if let Some(root) = walk_up_for_project_root(start) {
            return Some(root);
        }
    }

    if let Some(env_path) = env_fallback {
        if is_project_root(&env_path) {
            return Some(env_path);
        }
        if let Some(root) = walk_up_for_project_root(&env_path) {
            return Some(root);
        }
    }

    None
}

/// Resolves the `job-agent` repository root from the current directory,
/// executable path, `JOB_AGENT_ROOT` environment variable, or compile-time manifest path.
pub fn resolve_project_root() -> Option<PathBuf> {
    let mut starts = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            starts.push(parent.to_path_buf());
        }
    }

    let env_fallback = std::env::var_os(ROOT_ENV_VAR)
        .filter(|v| !v.is_empty())
        .map(PathBuf::from);

    if let Some(root) = resolve_project_root_from(&starts, env_fallback) {
        return Some(root);
    }

    if let Some(manifest_dir) = option_env!("CARGO_MANIFEST_DIR") {
        if let Some(root) = walk_up_for_project_root(Path::new(manifest_dir)) {
            return Some(root);
        }
    }

    None
}

/// Selects `<root>/.venv/bin/python` if present, otherwise falls back to `uv run`.
pub fn build_backend_command(root: &Path) -> Command {
    let venv_python = if cfg!(windows) {
        root.join(".venv").join("Scripts").join("python.exe")
    } else {
        root.join(".venv").join("bin").join("python")
    };

    let mut cmd = if venv_python.is_file() {
        let mut c = Command::new(venv_python);
        c.args([
            "main.py",
            "serve",
            "--host",
            BACKEND_HOST,
            "--port",
            &BACKEND_PORT.to_string(),
        ]);
        c
    } else {
        let mut c = Command::new("uv");
        c.args([
            "run",
            "main.py",
            "serve",
            "--host",
            BACKEND_HOST,
            "--port",
            &BACKEND_PORT.to_string(),
        ]);
        c
    };

    cmd.current_dir(root)
        .stdin(Stdio::null())
        .stdout(Stdio::inherit())
        .stderr(Stdio::inherit());
    cmd
}

fn spawn_backend_process(root: &Path) -> Result<Child, String> {
    let mut cmd = build_backend_command(root);
    cmd.spawn()
        .map_err(|err| format!("Failed to spawn Python backend in {}: {err}", root.display()))
}

/// Performs a lightweight HTTP GET `/api/health` over `std::net::TcpStream`.
pub fn check_backend_health(host: &str, port: u16, timeout: Duration) -> bool {
    let addr: SocketAddr = match format!("{host}:{port}").parse() {
        Ok(addr) => addr,
        Err(_) => return false,
    };

    let mut stream = match TcpStream::connect_timeout(&addr, timeout) {
        Ok(s) => s,
        Err(_) => return false,
    };

    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));

    let request = format!(
        "GET {HEALTH_PATH} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }

    let mut buf = [0u8; 1024];
    let n = match stream.read(&mut buf) {
        Ok(n) if n > 0 => n,
        _ => return false,
    };

    let response = String::from_utf8_lossy(&buf[..n]);
    is_health_response_ok(&response)
}

fn is_health_response_ok(http_response: &str) -> bool {
    let Some(status_line) = http_response.lines().next() else {
        return false;
    };
    let is_200 = status_line.starts_with("HTTP/1.1 200") || status_line.starts_with("HTTP/1.0 200");
    if !is_200 {
        return false;
    }
    // Accept either a header-only first read or a body confirming status ok.
    if let Some((_, body)) = http_response.split_once("\r\n\r\n") {
        let trimmed = body.trim();
        trimmed.is_empty() || trimmed.contains("\"status\"") || trimmed.contains("ok")
    } else {
        true
    }
}

#[tauri::command]
pub async fn backend_status(state: tauri::State<'_, SidecarState>) -> Result<BackendStatus, String> {
    let sidecar = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || sidecar.status())
        .await
        .map_err(|err| format!("Failed to query backend status: {err}"))
}

#[tauri::command]
pub async fn restart_backend(state: tauri::State<'_, SidecarState>) -> Result<(), String> {
    let sidecar = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || sidecar.restart().map(|_| ()))
        .await
        .map_err(|err| format!("Failed to join backend restart task: {err}"))?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "job_agent_sidecar_test_{label}_{}_{nanos}",
            std::process::id()
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn walks_up_from_nested_directory_to_project_root() {
        let root = make_temp_dir("walkup");
        let nested = root.join("desktop").join("src-tauri").join("target");
        fs::create_dir_all(&nested).unwrap();
        fs::write(root.join("main.py"), "print('ok')\n").unwrap();
        fs::write(root.join("pyproject.toml"), "[project]\nname='job-agent'\n").unwrap();

        let resolved = resolve_project_root_from(&[nested], None);
        assert_eq!(resolved, Some(root.clone()));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn falls_back_to_env_root_when_search_paths_miss() {
        let unrelated = make_temp_dir("unrelated");
        let env_root = make_temp_dir("envroot");
        fs::write(env_root.join("main.py"), "print('ok')\n").unwrap();
        fs::write(env_root.join("pyproject.toml"), "[project]\nname='job-agent'\n").unwrap();

        let resolved = resolve_project_root_from(&[unrelated.clone()], Some(env_root.clone()));
        assert_eq!(resolved, Some(env_root.clone()));

        let _ = fs::remove_dir_all(&unrelated);
        let _ = fs::remove_dir_all(&env_root);
    }

    #[test]
    fn returns_none_when_no_valid_root_exists() {
        let empty = make_temp_dir("empty");
        fs::write(empty.join("main.py"), "print('missing pyproject')\n").unwrap();

        let resolved = resolve_project_root_from(&[empty.clone()], Some(empty.clone()));
        assert_eq!(resolved, None);

        let _ = fs::remove_dir_all(&empty);
    }

    #[test]
    fn parses_health_http_responses_correctly() {
        assert!(is_health_response_ok(
            "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{\"status\":\"ok\",\"service\":\"job-agent-server\"}"
        ));
        assert!(!is_health_response_ok(
            "HTTP/1.1 500 Internal Server Error\r\n\r\n{\"error\":\"boom\"}"
        ));
        assert!(!is_health_response_ok(""));
    }
}
