pub mod sidecar;
pub mod window_layout;

use tauri::{Manager, RunEvent};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .manage(sidecar::SidecarState::new())
        .setup(|app| {
            let state = app.state::<sidecar::SidecarState>();
            state.ensure_started_async();
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            sidecar::backend_status,
            sidecar::restart_backend,
            window_layout::position_window_left_half,
            window_layout::get_right_half_bounds,
        ])
        .build(tauri::generate_context!())
        .expect("error while building job-agent Tauri application");

    app.run(|app_handle, event| match event {
        RunEvent::ExitRequested { .. } | RunEvent::Exit => {
            if let Some(state) = app_handle.try_state::<sidecar::SidecarState>() {
                state.shutdown();
            }
        }
        _ => {}
    });
}
