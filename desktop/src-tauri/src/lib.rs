// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

//! Tauri shell and native service supervisor for Joidy desktop.

mod runtime;

use tauri::Manager;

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
