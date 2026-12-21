// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

//! Joidy desktop shell — a thin Tauri 2 client (#1911).
//!
//! The app bundles **no** backend: the main window loads an already running
//! Joidy frontend (`frontendDist` defaults to `http://localhost:3000` in
//! `tauri.conf.json`). `JOIDY_SERVER_URL` overrides the target at runtime for
//! LAN or system installs (e.g. `http://192.168.1.10:3000`).
//!
//! Rust-side logic is intentionally minimal: window setup plus the updater
//! and process plugins. Update checks/installs are driven from the frontend
//! through `tauri-plugin-updater` (see `capabilities/default.json`).

use tauri::Manager;

/// Default Joidy frontend endpoint — matches the Docker stack (`joidy up`).
const DEFAULT_SERVER_URL: &str = "http://localhost:3000";

/// Resolves the server URL the main window should load.
///
/// `JOIDY_SERVER_URL` wins when set to a non-empty, valid `http(s)` URL;
/// otherwise the local Docker default is used. The capability grant in
/// `capabilities/default.json` only covers loopback origins, so pointing at a
/// non-loopback host disables privileged IPC (manual update checks) — the
/// window itself still works.
fn server_url() -> tauri::Url {
    let fallback =
        || tauri::Url::parse(DEFAULT_SERVER_URL).expect("DEFAULT_SERVER_URL is a valid URL");

    let Ok(raw) = std::env::var("JOIDY_SERVER_URL") else {
        return fallback();
    };
    let raw = raw.trim();
    if raw.is_empty() {
        return fallback();
    }

    match tauri::Url::parse(raw) {
        Ok(url) if matches!(url.scheme(), "http" | "https") => url,
        _ => {
            eprintln!(
                "joidy-desktop: ignoring invalid JOIDY_SERVER_URL {raw:?} \
                 (expected http(s)://...) — falling back to {DEFAULT_SERVER_URL}"
            );
            fallback()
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
            // frontendDist already points at http://localhost:3000; only
            // navigate when the operator overrode the target — avoids a
            // redundant reload of the default origin on startup.
            let target = server_url();
            if target.as_str().trim_end_matches('/') != DEFAULT_SERVER_URL {
                if let Some(window) = app.get_webview_window("main") {
                    window.navigate(target)?;
                }
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running joidy desktop");
}
