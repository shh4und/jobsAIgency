use serde::{Deserialize, Serialize};
use tauri::{LogicalPosition, LogicalSize, Position, Size, WebviewWindow};

const FALLBACK_WIDTH: u32 = 1920;
const FALLBACK_HEIGHT: u32 = 1080;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub struct WindowBounds {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
}

/// Converts a monitor's physical work area rectangle into logical integer bounds.
pub fn physical_rect_to_logical(
    x: i32,
    y: i32,
    width: u32,
    height: u32,
    scale_factor: f64,
) -> WindowBounds {
    let scale = if scale_factor.is_finite() && scale_factor > 0.0 {
        scale_factor
    } else {
        1.0
    };

    WindowBounds {
        x: (x as f64 / scale).round() as i32,
        y: (y as f64 / scale).round() as i32,
        width: ((width as f64) / scale).round().max(1.0) as u32,
        height: ((height as f64) / scale).round().max(1.0) as u32,
    }
}

/// Divides a work area horizontally into `(left_half, right_half)` (50% / 50%).
pub fn split_work_area_50_50(work_area: WindowBounds) -> (WindowBounds, WindowBounds) {
    let left_width = work_area.width / 2;
    let right_width = work_area.width.saturating_sub(left_width);

    let left = WindowBounds {
        x: work_area.x,
        y: work_area.y,
        width: left_width,
        height: work_area.height,
    };

    let right = WindowBounds {
        x: work_area.x.saturating_add(left_width as i32),
        y: work_area.y,
        width: right_width,
        height: work_area.height,
    };

    (left, right)
}

fn monitor_work_area_logical(window: &WebviewWindow) -> WindowBounds {
    let monitor = window
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| window.primary_monitor().ok().flatten());

    if let Some(monitor) = monitor {
        let area = monitor.work_area();
        physical_rect_to_logical(
            area.position.x,
            area.position.y,
            area.size.width,
            area.size.height,
            monitor.scale_factor(),
        )
    } else {
        WindowBounds {
            x: 0,
            y: 0,
            width: FALLBACK_WIDTH,
            height: FALLBACK_HEIGHT,
        }
    }
}

/// Resizes and attempts to move the Tauri window to the left 50% of the active monitor
/// (tolerating Wayland compositors that ignore `set_position`) and returns the right 50%
/// bounds for launching Chromium side-by-side.
#[tauri::command]
pub fn position_window_left_half(window: WebviewWindow) -> Result<WindowBounds, String> {
    let work_area = monitor_work_area_logical(&window);
    let (left, right) = split_work_area_50_50(work_area);

    // Unmaximize before resizing so X11/Wayland window managers honor the new geometry.
    if window.is_maximized().unwrap_or(false) {
        let _ = window.unmaximize();
    }

    if let Err(err) = window.set_size(Size::Logical(LogicalSize::new(
        f64::from(left.width),
        f64::from(left.height),
    ))) {
        eprintln!("[window_layout] set_size warning: {err}");
    }

    // Wayland compositors often disallow or ignore programmatic window positioning.
    if let Err(err) = window.set_position(Position::Logical(LogicalPosition::new(
        f64::from(left.x),
        f64::from(left.y),
    ))) {
        eprintln!("[window_layout] set_position ignored/unsupported: {err}");
    }

    Ok(right)
}

/// Returns the right 50% bounds of the active monitor's work area.
#[tauri::command]
pub fn get_right_half_bounds(window: WebviewWindow) -> Result<WindowBounds, String> {
    let work_area = monitor_work_area_logical(&window);
    let (_left, right) = split_work_area_50_50(work_area);
    Ok(right)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_standard_1080p_work_area_evenly() {
        let area = WindowBounds {
            x: 0,
            y: 0,
            width: 1920,
            height: 1040,
        };
        let (left, right) = split_work_area_50_50(area);

        assert_eq!(
            left,
            WindowBounds {
                x: 0,
                y: 0,
                width: 960,
                height: 1040,
            }
        );
        assert_eq!(
            right,
            WindowBounds {
                x: 960,
                y: 0,
                width: 960,
                height: 1040,
            }
        );
    }

    #[test]
    fn splits_odd_width_and_offset_monitor_without_losing_pixels() {
        let area = WindowBounds {
            x: 1920,
            y: 32,
            width: 1365,
            height: 736,
        };
        let (left, right) = split_work_area_50_50(area);

        assert_eq!(left.x, 1920);
        assert_eq!(left.y, 32);
        assert_eq!(left.width, 682);
        assert_eq!(right.x, 1920 + 682);
        assert_eq!(right.y, 32);
        assert_eq!(right.width, 683);
        assert_eq!(left.width + right.width, area.width);
        assert_eq!(left.height, right.height);
    }

    #[test]
    fn converts_hidpi_physical_rect_to_logical_bounds() {
        let logical = physical_rect_to_logical(3840, 64, 3840, 2096, 2.0);
        assert_eq!(
            logical,
            WindowBounds {
                x: 1920,
                y: 32,
                width: 1920,
                height: 1048,
            }
        );

        let fallback = physical_rect_to_logical(0, 0, 1920, 1080, 0.0);
        assert_eq!(fallback.width, 1920);
        assert_eq!(fallback.height, 1080);
    }
}
