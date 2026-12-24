// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

//! Tauri shell and native service supervisor for Joidy desktop.

mod runtime;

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
        .plugin(tauri_plugin_updater::Builder::new().build());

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
        .setup(|app| {
            app.manage(runtime::RuntimeState::default());
            #[cfg(unix)]
            spawn_shutdown_wait(app.handle().clone());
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

                let (services, url) = match runtime::DesktopRuntime::start(app.handle()) {
                    Ok(result) => result,
                    Err(error) => return Err(std::io::Error::other(error).into()),
                };
                app.state::<runtime::RuntimeState>()
                    .set(services)
                    .map_err(std::io::Error::other)?;
                url
            };

            if let Some(window) = app.get_webview_window("main") {
                window.navigate(target)?;
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if matches!(event, tauri::WindowEvent::Destroyed) {
                window.app_handle().state::<runtime::RuntimeState>().stop();
            }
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
