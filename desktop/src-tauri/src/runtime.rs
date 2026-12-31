// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

use std::{
    fs::{self, File, OpenOptions},
    io::{BufRead, BufReader, Write},
    net::{SocketAddr, TcpListener, TcpStream},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};

use tauri::{AppHandle, Manager};
use uuid::Uuid;

const STARTUP_TIMEOUT: Duration = Duration::from_secs(120);
const STOP_TIMEOUT: Duration = Duration::from_secs(3);

/// Bundled services reported through the boot progress callback, in start
/// order: PGlite database, AI service, API, worker, frontend.
const SERVICE_STAGES: usize = 5;

#[derive(Default)]
pub struct RuntimeState {
    services: Mutex<Option<DesktopRuntime>>,
}

impl RuntimeState {
    pub fn set(&self, runtime: DesktopRuntime) -> Result<(), String> {
        let mut services = self
            .services
            .lock()
            .map_err(|_| "Desktop runtime state is unavailable".to_string())?;
        *services = Some(runtime);
        Ok(())
    }

    pub fn stop(&self) {
        if let Ok(mut services) = self.services.lock() {
            services.take();
        }
    }
}

pub struct DesktopRuntime {
    pglite: Option<Child>,
    children: Vec<(String, Child)>,
}

impl DesktopRuntime {
    /// Boot the bundled services. `on_progress` is invoked once per service
    /// right before it starts: `(services_ready, services_total, stage_key)`.
    /// Stage keys are stable identifiers (`database`, `ai-service`, `api`,
    /// `worker`, `frontend`) the splash page maps to localized labels.
    pub fn start<F>(app: &AppHandle, on_progress: F) -> Result<(Self, tauri::Url), String>
    where
        F: Fn(usize, usize, &str),
    {
        let resources = app
            .path()
            .resource_dir()
            .map_err(|error| format!("Cannot locate bundled runtime: {error}"))?
            .join("runtime");
        let data_dir = app
            .path()
            .app_data_dir()
            .map_err(|error| format!("Cannot locate Joidy data directory: {error}"))?;

        for required in [
            resources.join(node_name()),
            resources.join("pglite/src/server.mjs"),
            resources.join("frontend/build/index.js"),
            sidecar_path(&resources, "api"),
            sidecar_path(&resources, "ai-service"),
            sidecar_path(&resources, "worker"),
        ] {
            if !required.is_file() {
                return Err(format!(
                    "Desktop runtime file is missing: {}. Rebuild the installer with scripts/build_desktop_runtime.py.",
                    required.display()
                ));
            }
        }

        let data_dir = data_dir.join("joidy");
        let logs_dir = data_dir.join("logs");
        let uploads_dir = data_dir.join("uploads");
        let vault_dir = data_dir.join("vault");
        let database_dir = data_dir.join("database");
        for dir in [
            &data_dir,
            &logs_dir,
            &uploads_dir,
            &vault_dir,
            &database_dir,
        ] {
            create_private_dir(dir)?;
        }

        let env_file = data_dir.join(".env");
        ensure_environment_file(&env_file, &vault_dir)?;
        let internal_secret = read_env_value(&env_file, "INTERNAL_SECRET")?;
        let internal_api_token = read_env_value(&env_file, "INTERNAL_API_TOKEN")?;
        let ollama_base_url =
            read_env_value_optional(&env_file, "OLLAMA_BASE_URL")?.unwrap_or_default();
        let node = resources.join(node_name());
        let pglite_port = free_port()?;
        let pglite_control_port = free_port()?;
        let ai_port = free_port()?;
        let api_port = free_port()?;
        let worker_port = free_port()?;
        let frontend_port = free_port()?;
        let pglite_control_token = random_token();
        // PGlite runs initdb --auth=trust and accepts any credentials, so
        // server.mjs gates the published loopback port behind this random
        // per-boot password instead of a fixed postgres:postgres pair
        // (#2316). It lives only in this process env — never persisted.
        let pglite_password = random_token();

        let mut runtime = Self {
            pglite: None,
            children: Vec::new(),
        };

        let mut ready = 0;
        on_progress(ready, SERVICE_STAGES, "database");
        let pglite_log = open_log(&logs_dir.join("pglite.log")).map_err(io_error)?;
        let mut pglite_command = Command::new(&node);
        pglite_command
            .arg(resources.join("pglite/src/server.mjs"))
            .current_dir(resources.join("pglite"))
            .stdin(Stdio::piped());
        configure_process_group(&mut pglite_command);
        let pglite = pglite_command
            .env("JOIDY_PGLITE_DATA_DIR", database_dir.join("pglite"))
            .env("JOIDY_PGLITE_PORT", pglite_port.to_string())
            .env("JOIDY_PGLITE_CONTROL_PORT", pglite_control_port.to_string())
            .env("JOIDY_PGLITE_CONTROL_TOKEN", &pglite_control_token)
            .env("JOIDY_PGLITE_PASSWORD", &pglite_password)
            .stdout(Stdio::from(pglite_log.try_clone().map_err(io_error)?))
            .stderr(Stdio::from(pglite_log))
            .spawn()
            .map_err(|error| format!("Could not start the local database: {error}"))?;
        runtime.pglite = Some(pglite);
        wait_for_http(
            runtime
                .pglite
                .as_mut()
                .expect("PGlite process was just inserted"),
            "PGlite control server",
            pglite_control_port,
            "/health",
        )?;
        ready += 1;

        // APP_ENV=desktop (#2315): production-hardened posture for the bundled
        // sidecars — no wildcard CORS, no /docs+/openapi.json, no /debug, and
        // internal-auth fails closed — while the single-user loopback auth
        // bypass stays (the bundle has no AUTH_PASSWORD by design).
        let service_env = [
            ("APP_ENV", "desktop".to_string()),
            ("JOIDY_ENV_FILE", env_file.display().to_string()),
            (
                "DATABASE_URL",
                format!("postgresql+psycopg2://postgres:{pglite_password}@127.0.0.1:{pglite_port}/postgres"),
            ),
            ("INTERNAL_SECRET", internal_secret.clone()),
            ("INTERNAL_API_TOKEN", internal_api_token.clone()),
            ("OLLAMA_BASE_URL", ollama_base_url),
            ("JOIDY_VAULT_PATH", vault_dir.display().to_string()),
            ("VAULT_PATH", vault_dir.display().to_string()),
            ("UPLOAD_DIR", uploads_dir.display().to_string()),
            ("LOG_DIR", logs_dir.display().to_string()),
        ];

        let ai_url = format!("http://127.0.0.1:{ai_port}");
        let worker_url = format!("http://127.0.0.1:{worker_port}");
        let api_url = format!("http://127.0.0.1:{api_port}");
        on_progress(ready, SERVICE_STAGES, "ai-service");
        runtime.start_service(
            "ai-service",
            &resources,
            &data_dir,
            &[service_env.as_slice(), &[("PORT", ai_port.to_string())]].concat(),
            ai_port,
            None,
        )?;
        ready += 1;

        let mut api_env = service_env.to_vec();
        api_env.extend([
            ("PORT", api_port.to_string()),
            ("AI_SERVICE_URL", ai_url),
            ("AI_SERVICE_ENABLED", "true".to_string()),
            ("WORKER_URL", worker_url),
            (
                "CORS_ALLOWED_ORIGINS",
                format!("http://127.0.0.1:{frontend_port}"),
            ),
        ]);
        on_progress(ready, SERVICE_STAGES, "api");
        runtime.start_service(
            "api",
            &resources,
            &data_dir,
            &api_env,
            api_port,
            Some("/health/ready"),
        )?;
        ready += 1;

        let mut worker_env = service_env.to_vec();
        worker_env.extend([
            ("API_URL", api_url.clone()),
            ("WORKER_PORT", worker_port.to_string()),
            ("WORKER_BIND_ADDR", "127.0.0.1".to_string()),
            (
                "EVENT_LOG_PATH",
                database_dir.join("vault_events.db").display().to_string(),
            ),
        ]);
        on_progress(ready, SERVICE_STAGES, "worker");
        runtime.start_service(
            "worker",
            &resources,
            &data_dir,
            &worker_env,
            worker_port,
            None,
        )?;
        ready += 1;

        on_progress(ready, SERVICE_STAGES, "frontend");
        let frontend_dir = resources.join("frontend");
        let frontend_origin = format!("http://127.0.0.1:{frontend_port}");
        let frontend_log = open_log(&logs_dir.join("frontend.log")).map_err(io_error)?;
        let mut frontend_command = Command::new(&node);
        frontend_command.arg("start.mjs").current_dir(&frontend_dir);
        configure_process_group(&mut frontend_command);
        let frontend = frontend_command
            .env("NODE_ENV", "production")
            .env("HOST", "127.0.0.1")
            .env("PORT", frontend_port.to_string())
            .env("ORIGIN", &frontend_origin)
            .env("PUBLIC_API_PORT", api_port.to_string())
            .env("PUBLIC_API_URL", "")
            .env("VITE_INTERNAL_API_URL", &api_url)
            .stdin(Stdio::piped())
            .stdout(Stdio::from(frontend_log.try_clone().map_err(io_error)?))
            .stderr(Stdio::from(frontend_log))
            .spawn()
            .map_err(|error| format!("Could not start the local frontend: {error}"))?;
        runtime.children.push(("frontend".to_string(), frontend));
        let (_, frontend) = runtime
            .children
            .last_mut()
            .expect("frontend was just inserted");
        wait_for_http(frontend, "frontend", frontend_port, "/")?;

        let url = tauri::Url::parse(&frontend_origin)
            .map_err(|error| format!("Invalid local frontend URL: {error}"))?;
        Ok((runtime, url))
    }

    fn start_service(
        &mut self,
        name: &str,
        resources: &Path,
        working_dir: &Path,
        env: &[(&str, String)],
        port: u16,
        health_path: Option<&str>,
    ) -> Result<(), String> {
        let executable = sidecar_path(resources, name);
        let log = open_log(&working_dir.join("logs").join(format!("{name}.log")))
            .map_err(|error| format!("Cannot open {name} log: {error}"))?;
        let mut command = Command::new(executable);
        command
            .current_dir(working_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::from(log.try_clone().map_err(io_error)?))
            .stderr(Stdio::from(log));
        configure_process_group(&mut command);
        for (key, value) in env {
            command.env(key, value);
        }
        let child = command
            .spawn()
            .map_err(|error| format!("Could not start {name}: {error}"))?;
        self.children.push((name.to_string(), child));
        let (_, child) = self.children.last_mut().expect("child was just inserted");
        if let Some(path) = health_path {
            wait_for_http(child, name, port, path)
        } else {
            wait_for_tcp(child, name, port)
        }
    }

    fn stop(&mut self) {
        for (name, child) in self.children.drain(..).rev() {
            stop_child(&name, child);
        }

        if let Some(child) = self.pglite.take() {
            stop_child("PGlite", child);
        }
    }
}

impl Drop for DesktopRuntime {
    fn drop(&mut self) {
        self.stop();
    }
}

fn node_name() -> &'static str {
    if cfg!(windows) {
        "node.exe"
    } else {
        "node"
    }
}

fn sidecar_path(resources: &Path, name: &str) -> PathBuf {
    resources
        .join("services")
        .join(name)
        .join(if cfg!(windows) {
            format!("joidy-{name}.exe")
        } else {
            format!("joidy-{name}")
        })
}

/// Place each spawned service in its own process group so a graceful stop can
/// signal the whole tree (Node/Python child processes included).
///
/// On Windows the services are console binaries spawned by a GUI-subsystem
/// parent: without `CREATE_NO_WINDOW` Windows allocates a fresh console for
/// every one of them and a row of CMD windows pops up in the user's face on
/// every launch. The child stdio is already redirected to the log files, so
/// nothing is lost by hiding the consoles.
fn configure_process_group(command: &mut Command) {
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt as _;
        command.process_group(0);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt as _;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW);
    }
}

fn free_port() -> Result<u16, String> {
    TcpListener::bind(("127.0.0.1", 0))
        .and_then(|listener| listener.local_addr())
        .map(|address| address.port())
        .map_err(|error| format!("Cannot allocate a local service port: {error}"))
}

fn open_log(path: &Path) -> Result<File, std::io::Error> {
    let mut options = OpenOptions::new();
    options.create(true).append(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let file = options.open(path)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
    }
    Ok(file)
}

fn create_private_dir(path: &Path) -> Result<(), String> {
    fs::create_dir_all(path)
        .map_err(|error| format!("Cannot create {}: {error}", path.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o700))
            .map_err(|error| format!("Cannot secure {}: {error}", path.display()))?;
    }
    Ok(())
}

fn io_error(error: std::io::Error) -> String {
    error.to_string()
}

fn random_token() -> String {
    format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple())
}

fn ensure_environment_file(path: &Path, vault_dir: &Path) -> Result<(), String> {
    if path.exists() && !path.is_file() {
        return Err(format!(
            "Joidy settings path is not a regular file: {}",
            path.display()
        ));
    }
    let existing = path.exists();
    let mut contents = if existing {
        fs::read_to_string(path)
            .map_err(|error| format!("Cannot read Joidy settings {}: {error}", path.display()))?
    } else {
        String::new()
    };
    let original_len = contents.len();

    let entries = [
        // Keep in sync with the APP_ENV injected into the spawned sidecars in
        // DesktopRuntime::start — "desktop" is a constrained api app_env
        // member (#2270/#2315), not free-form text.
        ("APP_ENV", "desktop".to_string()),
        ("SECRET_KEY", random_token()),
        ("INTERNAL_SECRET", random_token()),
        ("INTERNAL_API_TOKEN", random_token()),
        ("JOIDY_VAULT_PATH", vault_dir.display().to_string()),
    ];
    for (key, value) in entries {
        if !contents.lines().any(|line| {
            line.split_once('=').is_some_and(|(name, existing)| {
                !existing.trim().is_empty()
                    && (name == key
                        // The deprecated pre-#2492 name still satisfies the
                        // vault path — do not overwrite a user's existing
                        // OBSIDIAN_VAULT_PATH setting with the managed dir.
                        || (key == "JOIDY_VAULT_PATH" && name == "OBSIDIAN_VAULT_PATH"))
            })
        }) {
            if !contents.is_empty() && !contents.ends_with('\n') {
                contents.push('\n');
            }
            contents.push_str(&format!("{key}={value}\n"));
        }
    }

    #[cfg(unix)]
    if existing {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))
            .map_err(|error| format!("Cannot secure Joidy settings: {error}"))?;
    }

    if contents.len() == original_len {
        return Ok(());
    }

    if existing {
        let mut file = OpenOptions::new()
            .append(true)
            .open(path)
            .map_err(|error| format!("Cannot update Joidy settings: {error}"))?;
        file.write_all(&contents.as_bytes()[original_len..])
            .map_err(|error| format!("Cannot persist Joidy settings: {error}"))?;
        file.sync_all()
            .map_err(|error| format!("Cannot flush Joidy settings: {error}"))?;
        return Ok(());
    }

    let temp_path = path.with_extension("env.tmp");
    let mut options = OpenOptions::new();
    options.create(true).truncate(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options
        .open(&temp_path)
        .map_err(|error| format!("Cannot write Joidy settings: {error}"))?;
    file.write_all(contents.as_bytes())
        .map_err(|error| format!("Cannot persist Joidy settings: {error}"))?;
    file.sync_all()
        .map_err(|error| format!("Cannot flush Joidy settings: {error}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&temp_path, fs::Permissions::from_mode(0o600))
            .map_err(|error| format!("Cannot secure Joidy settings: {error}"))?;
    }
    fs::rename(&temp_path, path)
        .map_err(|error| format!("Cannot install Joidy settings file: {error}"))?;
    Ok(())
}

fn read_env_value(path: &Path, key: &str) -> Result<String, String> {
    read_env_value_optional(path, key)?
        .filter(|value| !value.is_empty())
        .ok_or_else(|| format!("{key} is missing from {}", path.display()))
}

fn read_env_value_optional(path: &Path, key: &str) -> Result<Option<String>, String> {
    let contents = fs::read_to_string(path)
        .map_err(|error| format!("Cannot read Joidy settings {}: {error}", path.display()))?;
    Ok(contents.lines().rev().find_map(|line| {
        let (name, value) = line.split_once('=')?;
        (name == key).then(|| value.trim().to_string())
    }))
}

fn wait_for_tcp(child: &mut Child, name: &str, port: u16) -> Result<(), String> {
    wait_until_ready(child, name, port, None)
}

fn wait_for_http(child: &mut Child, name: &str, port: u16, path: &str) -> Result<(), String> {
    wait_until_ready(child, name, port, Some(path))
}

fn wait_until_ready(
    child: &mut Child,
    name: &str,
    port: u16,
    path: Option<&str>,
) -> Result<(), String> {
    let deadline = Instant::now() + STARTUP_TIMEOUT;
    loop {
        if let Some(status) = child
            .try_wait()
            .map_err(|error| format!("Could not inspect {name} process: {error}"))?
        {
            return Err(format!(
                "{name} exited during startup ({status}). See the log in the Joidy data directory."
            ));
        }
        let ready = if let Some(path) = path {
            http_status(port, path).is_some_and(|status| (200..300).contains(&status))
        } else {
            TcpStream::connect(("127.0.0.1", port)).is_ok()
        };
        if ready {
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err(format!(
                "{name} did not become ready within {} seconds. See the log in the Joidy data directory.",
                STARTUP_TIMEOUT.as_secs()
            ));
        }
        thread::sleep(Duration::from_millis(250));
    }
}

fn http_status(port: u16, path: &str) -> Option<u16> {
    let mut stream = TcpStream::connect_timeout(
        &SocketAddr::from(([127, 0, 0, 1], port)),
        Duration::from_millis(300),
    )
    .ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(1))).ok()?;
    write!(
        stream,
        "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
    )
    .ok()?;
    let mut status_line = String::new();
    BufReader::new(stream).read_line(&mut status_line).ok()?;
    status_line.split_whitespace().nth(1)?.parse().ok()
}

fn stop_child(name: &str, mut child: Child) {
    match child.try_wait() {
        Ok(Some(status)) => {
            if !status.success() {
                eprintln!("joidy-desktop: {name} exited with status {status}");
            }
            return;
        }
        Ok(None) => {}
        Err(error) => eprintln!("joidy-desktop: could not inspect {name} before shutdown: {error}"),
    }

    #[cfg(unix)]
    {
        use nix::{
            sys::signal::{killpg, Signal},
            unistd::Pid,
        };
        let _ = killpg(Pid::from_raw(child.id() as i32), Signal::SIGTERM);
    }

    match child.stdin.as_mut() {
        Some(stdin) => {
            if let Err(error) = stdin.write_all(b"shutdown\n").and_then(|_| stdin.flush()) {
                eprintln!("joidy-desktop: could not request graceful {name} shutdown: {error}");
            }
        }
        None => eprintln!("joidy-desktop: {name} has no shutdown control pipe"),
    }

    let deadline = Instant::now() + STOP_TIMEOUT;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                if !status.success() {
                    eprintln!("joidy-desktop: {name} exited with status {status}");
                }
                return;
            }
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(100)),
            _ => break,
        }
    }
    eprintln!("joidy-desktop: forcing {name} to stop after timeout");
    #[cfg(unix)]
    {
        use nix::{
            sys::signal::{killpg, Signal},
            unistd::Pid,
        };
        let _ = killpg(Pid::from_raw(child.id() as i32), Signal::SIGKILL);
    }
    let _ = child.kill();
    let _ = child.wait();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generated_tokens_are_unquoted_and_sufficiently_long() {
        let token = random_token();
        assert_eq!(token.len(), 64);
        assert!(token.bytes().all(|byte| byte.is_ascii_hexdigit()));
    }

    #[test]
    fn allocated_ports_are_loopback_bindable() {
        let port = free_port().expect("port allocation should succeed");
        let listener =
            TcpListener::bind(("127.0.0.1", port)).expect("allocated port should be available");
        assert_eq!(listener.local_addr().unwrap().port(), port);
    }

    #[test]
    fn existing_environment_is_extended_without_replacing_user_settings() {
        let dir = std::env::temp_dir().join(format!("joidy-env-test-{}", Uuid::new_v4()));
        fs::create_dir(&dir).expect("temporary directory should be created");
        let path = dir.join(".env");
        fs::write(&path, "APP_ENV=production\nCUSTOM_SETTING=preserve\n")
            .expect("test environment should be written");

        ensure_environment_file(&path, &dir).expect("missing runtime settings should be generated");
        let first = fs::read_to_string(&path).expect("settings should remain readable");
        assert!(first.contains("CUSTOM_SETTING=preserve\n"));
        assert!(first.contains("APP_ENV=production\n"));
        for key in ["SECRET_KEY", "INTERNAL_SECRET", "INTERNAL_API_TOKEN"] {
            assert!(
                read_env_value(&path, key).is_ok(),
                "{key} should be generated"
            );
        }

        ensure_environment_file(&path, &dir).expect("existing runtime settings should be retained");
        assert_eq!(
            fs::read_to_string(&path).expect("settings should remain readable"),
            first
        );
        fs::remove_dir_all(dir).expect("temporary settings should be removed");
    }

    #[test]
    fn environment_values_use_the_last_duplicate_entry() {
        let dir = std::env::temp_dir().join(format!("joidy-env-test-{}", Uuid::new_v4()));
        fs::create_dir(&dir).expect("temporary directory should be created");
        let path = dir.join(".env");
        fs::write(&path, "INTERNAL_SECRET=\nINTERNAL_SECRET=generated\n")
            .expect("test environment should be written");

        assert_eq!(
            read_env_value(&path, "INTERNAL_SECRET").expect("last value should be used"),
            "generated"
        );
        fs::remove_dir_all(dir).expect("temporary settings should be removed");
    }
}
