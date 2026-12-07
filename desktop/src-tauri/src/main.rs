#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    if let Some(exit_code) = alphapulse_desktop_lib::try_handle_cli_maintenance() {
        std::process::exit(exit_code);
    }
    alphapulse_desktop_lib::run()
}
