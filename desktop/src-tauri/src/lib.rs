pub mod sidecar;
pub mod typst_pdf;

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
            typst_pdf::typst_pdf_status,
            typst_pdf::render_resume_pdf_typst,
            typst_pdf::render_cover_letter_pdf_typst,
            typst_pdf::save_pdf_to_downloads,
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
