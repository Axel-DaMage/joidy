// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

//! Tauri shell and native service supervisor for Joidy desktop.

mod runtime;

use std::sync::atomic::{AtomicBool, Ordering};

use tauri::Manager;

/// Block SIGTERM/SIGINT on the main thread. This MUST run before Tauri builds
/// the window: a process-directed signal is delivered to any thread that does
/// not block it, and the webkit/GTK threads spawned during build() would
/// otherwise take it with the default action (instant death, exit 143) before
/// the sigwait thread ever sees it. Threads spawned after the block inherit
/// the mask, so the sigwait consumer below is the only possible recipient.
#[cfg(unix)]
fn block_shutdown_signals() -> Result<(), String> {
    use nix::sys::signal::{pthread_sigmask, SigSet, SigmaskHow, Signal};

    let mut signals = SigSet::empty();
    signals.add(Signal::SIGTERM);
    signals.add(Signal::SIGINT);
    pthread_sigmask(SigmaskHow::SIG_BLOCK, Some(&signals), None)
        .map_err(|error| format!("Cannot block desktop shutdown signals: {error}"))
}

/// Consume the (already blocked) shutdown signals on a dedicated thread:
/// sigwait() only wakes for signals blocked on the calling thread, and this
/// thread inherits the mask from block_shutdown_signals. The supervisor stop
/// is idempotent (RuntimeState::stop takes the runtime out of its slot), so
/// the RunEvent::Exit handler running stop() again is a no-op.
#[cfg(unix)]
fn spawn_shutdown_wait(app_handle: tauri::AppHandle) {
    use nix::sys::signal::{SigSet, Signal};

    let mut signals = SigSet::empty();
    signals.add(Signal::SIGTERM);
    signals.add(Signal::SIGINT);
    std::thread::spawn(move || {
        if signals.wait().is_ok() {
            app_handle.state::<runtime::RuntimeState>().stop();
            app_handle.exit(0);
        }
    });
}

/// Development default remains the existing Docker-backed frontend.
#[cfg(debug_assertions)]
const DEFAULT_SERVER_URL: &str = "http://localhost:3000";

/// Custom protocol serving the boot splash (see `splash.html`). Registered on
/// the builder below; wry maps it to a virtual host on Windows, so the same
/// URL works on every platform. The page needs no IPC — progress and errors
/// are pushed in with `eval` — so the custom origin requires no capabilities.
///
/// This is also the window's initial URL: `app.windows[0].url` in
/// tauri.conf.json points at `joidy-splash://localhost/index.html` so release
/// builds never render an attacker-controllable loopback origin before the
/// runtime is verified (#2312). Keep the config value in sync with
/// `splash_url()` below.
const SPLASH_PROTOCOL: &str = "joidy-splash";
const SPLASH_HTML: &str = include_str!("../splash.html");

fn splash_url() -> tauri::Url {
    tauri::Url::parse(&format!("{SPLASH_PROTOCOL}://localhost/index.html"))
        .expect("the splash URL is a compile-time constant")
}

/// Push a fatal startup message into the splash page. JSON-encoding keeps
/// quotes/newlines in the message from breaking out of the script literal.
fn show_splash_error(window: &Option<tauri::WebviewWindow>, message: &str) {
    let Some(window) = window else { return };
    let message =
        serde_json::to_string(message).unwrap_or_else(|_| "\"startup failed\"".to_string());
    let _ = window.eval(format!("window.__joidyError&&__joidyError({message})"));
}

/// Boot the local runtime behind the splash screen.
///
/// Every service boot can take seconds (up to the 120s readiness timeout
/// each), and the old synchronous start froze the window on a blank/error
/// page for the whole duration. The runtime now starts on a background
/// thread: progress steps are pushed into the splash with `eval`, the window
/// navigates to the local frontend only once every service is healthy, and a
/// failure keeps the app alive on the splash error screen instead of
/// tearing the window down before the user can read what happened.
fn start_local_runtime(app: &tauri::App) -> tauri::Result<()> {
    let window = app.get_webview_window("main");
    if let Some(window) = &window {
        // Belt-and-suspenders: the window already boots on this URL via
        // `app.windows[0].url` in tauri.conf.json, so this is normally a
        // no-op reload — it only matters if the configured URL ever drifts.
        let _ = window.navigate(splash_url());
    }

    let app_handle = app.handle().clone();
    std::thread::spawn(move || {
        let on_progress = |ready: usize, total: usize, stage: &str| {
            let Some(window) = &window else { return };
            let stage = serde_json::to_string(stage).unwrap_or_else(|_| "\"\"".to_string());
            let _ = window.eval(format!(
                "window.__joidyStage&&__joidyStage({ready},{total},{stage})"
            ));
        };
        match runtime::DesktopRuntime::start(&app_handle, on_progress) {
            Ok((services, url)) => {
                if app_handle.get_webview_window("main").is_none() {
                    // The window was closed while the services were booting —
                    // dropping the runtime stops them instead of orphaning.
                    // `get_webview_window` also resolves hidden windows, so a
                    // window parked in the tray (#2531) still counts as alive.
                    drop(services);
                    return;
                }
                if app_handle
                    .state::<runtime::RuntimeState>()
                    .set(services)
                    .is_err()
                {
                    show_splash_error(&window, "Could not register the desktop runtime state.");
                    return;
                }
                if let Some(window) = &window {
                    let _ = window.navigate(url);
                }
            }
            Err(error) => show_splash_error(&window, &error),
        }
    });
    Ok(())
}

fn configured_server_url() -> Option<tauri::Url> {
    let raw = std::env::var("JOIDY_SERVER_URL").ok()?;
    let raw = raw.trim();
    if raw.is_empty() {
        return None;
    }

    match tauri::Url::parse(raw) {
        Ok(url) if matches!(url.scheme(), "http" | "https") => Some(url),
        _ => {
            eprintln!(
                "joidy-desktop: ignoring invalid JOIDY_SERVER_URL {raw:?} \
                 (expected http(s)://...)"
            );
            None
        }
    }
}

/// Close-to-tray state (#2531).
///
/// `available` flips true only after the tray icon builds successfully — on
/// a tray-less desktop (e.g. stock GNOME without an AppIndicator extension)
/// it stays false so the `CloseRequested` handler can never `prevent_close`
/// into a hidden window with no way back, which would strand the bundled
/// services.
///
/// `close_to_tray` is the live user preference, toggled from the frontend
/// via `set_close_to_tray`. Persistence lives server-side under
/// `/user-settings/desktop`; the Rust side deliberately knows nothing about
/// the database.
#[derive(Default)]
struct TrayState {
    available: AtomicBool,
    close_to_tray: AtomicBool,
}

/// Update the live close-to-tray flag. The frontend calls this on startup
/// (to sync the persisted preference) and whenever the settings toggle
/// flips.
#[tauri::command]
fn set_close_to_tray(enabled: bool, tray: tauri::State<'_, TrayState>) {
    tray.close_to_tray.store(enabled, Ordering::Relaxed);
}

/// Report the tray runtime state so the settings UI can gate the toggle:
/// `available: false` means the desktop has no status-notifier host and
/// close-to-tray would be a one-way trap.
#[tauri::command]
fn get_tray_state(tray: tauri::State<'_, TrayState>) -> serde_json::Value {
    serde_json::json!({
        "available": tray.available.load(Ordering::Relaxed),
        "closeToTray": tray.close_to_tray.load(Ordering::Relaxed),
    })
}

/// Build the system tray icon with a Show / Quit menu (#2531).
///
/// The returned `TrayIcon` is intentionally dropped: Tauri keeps it alive
/// in the app for the rest of the run. Callers decide whether a build
/// failure is fatal — a tray-less desktop simply runs without one and
/// `TrayState::available` stays false, which disables close-to-tray.
#[cfg(desktop)]
fn build_tray(app: &tauri::App) -> tauri::Result<()> {
    use tauri::{
        menu::{MenuBuilder, MenuItemBuilder},
        tray::TrayIconBuilder,
    };

    let show = MenuItemBuilder::with_id("show", "Show Joidy").build(app)?;
    let quit = MenuItemBuilder::with_id("quit", "Quit Joidy").build(app)?;
    let menu = MenuBuilder::new(app).items(&[&show, &quit]).build()?;

    let mut tray = TrayIconBuilder::new()
        .menu(&menu)
        .show_menu_on_left_click(true)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "show" => {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
            }
            "quit" => {
                // Same teardown as window close or an OS signal: stop the
                // bundled sidecars before the event loop exits. The
                // RunEvent::Exit handler calls stop() again — it is
                // idempotent.
                app.state::<runtime::RuntimeState>().stop();
                app.exit(0);
            }
            _ => {}
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // First statement on purpose — see block_shutdown_signals: the mask has to
    // be in place before any Tauri/webkit thread exists. A failure here is not
    // fatal: the sidecars still exit on stdin EOF when this process dies.
    #[cfg(unix)]
    {
        if let Err(error) = block_shutdown_signals() {
            eprintln!("joidy-desktop: {error}");
        }
    }

    #[allow(unused_mut)]
    let mut builder = tauri::Builder::default()
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .register_uri_scheme_protocol(SPLASH_PROTOCOL, |_ctx, _request| {
            tauri::http::Response::builder()
                .header(
                    tauri::http::header::CONTENT_TYPE,
                    "text/html; charset=utf-8",
                )
                .body(SPLASH_HTML.as_bytes().to_vec())
                .expect("the static splash response is valid")
        });

    // MCP automation bridge (#1929): debug builds only, loopback only. The
    // control WebSocket is unauthenticated by design, so it must never ship
    // in release bundles nor listen on LAN interfaces.
    #[cfg(debug_assertions)]
    {
        builder = builder.plugin(
            tauri_plugin_mcp_bridge::Builder::new()
                .bind_address("127.0.0.1")
                .build(),
        );
    }

    builder
        .invoke_handler(tauri::generate_handler![set_close_to_tray, get_tray_state])
        .setup(|app| {
            app.manage(runtime::RuntimeState::default());
            app.manage(TrayState::default());
            #[cfg(unix)]
            spawn_shutdown_wait(app.handle().clone());
            // Best-effort: a desktop without a status-notifier host must not
            // abort startup — it just runs without a tray (#2531).
            #[cfg(desktop)]
            match build_tray(app) {
                Ok(()) => {
                    app.state::<TrayState>()
                        .available
                        .store(true, Ordering::Relaxed);
                }
                Err(error) => {
                    eprintln!("joidy-desktop: system tray unavailable: {error}");
                }
            }
            let remote_url = configured_server_url();
            let target = if let Some(url) = remote_url {
                url
            } else {
                #[cfg(debug_assertions)]
                if std::env::var("JOIDY_DESKTOP_LOCAL").ok().as_deref() != Some("1") {
                    if let Some(window) = app.get_webview_window("main") {
                        window.navigate(
                            tauri::Url::parse(DEFAULT_SERVER_URL)
                                .expect("DEFAULT_SERVER_URL is a valid URL"),
                        )?;
                    }
                    return Ok(());
                }

                // Local runtime: splash screen + background boot — see
                // start_local_runtime. Setup returns immediately; the window
                // navigates to the frontend once every service is healthy.
                start_local_runtime(app)?;
                return Ok(());
            };

            if let Some(window) = app.get_webview_window("main") {
                window.navigate(target)?;
            }
            Ok(())
        })
        .on_window_event(|window, event| match event {
            // Opt-in close-to-tray (#2531): only when the user enabled it AND
            // the tray icon actually exists — preventing the close on a
            // tray-less desktop would strand the bundled services behind a
            // hidden window with no way to bring it back.
            tauri::WindowEvent::CloseRequested { api, .. } => {
                let tray = window.app_handle().state::<TrayState>();
                if tray.available.load(Ordering::Relaxed)
                    && tray.close_to_tray.load(Ordering::Relaxed)
                {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
            tauri::WindowEvent::Destroyed => {
                window.app_handle().state::<runtime::RuntimeState>().stop();
            }
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("error while building joidy desktop")
        .run(|app_handle, event| match event {
            tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit => {
                app_handle.state::<runtime::RuntimeState>().stop();
            }
            _ => {}
        });
}
