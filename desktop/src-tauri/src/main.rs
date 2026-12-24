//! Suntagma, the desktop app (Tauri v2).
//!
//! The app itself stays the Python program it always was (server.py and its pages). This is the window around it:
//! it starts server.py on a free local port, opens one window per volume or paper (its workspace page), and gives
//! the Mac its native menus. A menu item either opens a page in the front window or calls the small hook the
//! workspace page offers (`window.__menu(cmd, arg)`, see shell.py). Quitting, or closing a window, first lets the
//! pages save what was typed last (`window.__flush()`), then stops the server.
//!
//! Which Python runs the server: $SUNTAGMA_PYTHON, else the Python bundled in the app's resources
//! (python/bin/python3, or python/python.exe on Windows), else ~/.config/suntagma/python (the app-wide venv
//! launcher.sh sets up), else python3.
//!
//! The same code builds for macOS, Windows and Linux. The Mac gets the window with no title strip (the buttons sit
//! in the page's sidebar); Windows and Linux keep their usual title bar, and their menus sit in each window.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuBuilder, MenuItemBuilder, MenuItemKind, PredefinedMenuItem, SubmenuBuilder};
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Wry};
#[cfg(target_os = "macos")]
use tauri::{LogicalPosition, TitleBarStyle};
use tauri_plugin_dialog::DialogExt;

/// The app's name (as in wording.py) and its bundle identifier (as in tauri.conf.json).
const APP: &str = "Suntagma";
#[cfg(target_os = "macos")]
const APP_ID: &str = "info.jonathangreig.suntagma";

/// The volumes that have a window, in the order they were opened: (window label, volume name). Saved at quit, so the
/// next start opens them again (~/.config/suntagma/desktop.json).
struct Open(Mutex<Vec<(String, String)>>);

/// Each volume window's size in points, kept here rather than by the window-state plugin: the plugin keeps
/// pixels, and a window that opens on a Retina screen and is then placed on a standard one came back half
/// the size at every start.
struct Sizes(Mutex<std::collections::HashMap<String, (f64, f64)>>);

/// Per window: the menu items that do not apply to the page in view (the workspace sends them as /desktop/menus?off=…),
/// grayed out while that window is in front.
struct MenuOff(Mutex<std::collections::HashMap<String, Vec<String>>>);

fn saved_sizes() -> std::collections::HashMap<String, (f64, f64)> {
    let mut out = std::collections::HashMap::new();
    if let Some(m) = std::fs::read_to_string(desktop_json())
        .ok()
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        .and_then(|v| v.get("sizes").and_then(|o| o.as_object()).cloned())
    {
        for (k, v) in m {
            if let (Some(w), Some(h)) = (v.get(0).and_then(|x| x.as_f64()), v.get(1).and_then(|x| x.as_f64())) {
                out.insert(k, (w, h));
            }
        }
    }
    out
}

/// The size the Open, New or Settings window is kept under: one each, though they share the window.
fn sheet_key(title: &str) -> String {
    format!("sheet:{title}")
}

/// The size a dialog window opens at: the last one it had, at least its smallest, and no larger than the screen.
fn sheet_size(app: &AppHandle, title: &str) -> (f64, f64) {
    let (w, h) = app
        .try_state::<Sizes>()
        .and_then(|s| s.0.lock().ok().and_then(|m| m.get(&sheet_key(title)).copied()))
        .unwrap_or((920.0, 760.0));
    let (mw, mh) = front(app)
        .and_then(|w| w.current_monitor().ok().flatten())
        .map(|m| m.size().to_logical::<f64>(m.scale_factor()))
        .map(|s| (s.width - 40.0, s.height - 110.0))          // the menu bar, the title bar and the Dock's edge
        .unwrap_or((f64::MAX, f64::MAX));
    (w.min(mw).max(880.0), h.min(mh).max(600.0))
}

fn note_size(app: &AppHandle, label: &str) {
    let Some(w) = app.get_webview_window(label) else { return };
    if w.is_maximized().unwrap_or(false) || w.is_fullscreen().unwrap_or(false) || w.is_minimized().unwrap_or(false) {
        return;
    }
    // a dialog has a title bar of its own, which the size it is given does not count
    let sheet = label == "sheet";
    let (Ok(sz), Ok(f)) = (if sheet { w.inner_size() } else { w.outer_size() }, w.scale_factor()) else { return };
    let l = sz.to_logical::<f64>(f);
    let key = if sheet { sheet_key(&w.title().unwrap_or_default()) } else { label.to_string() };
    if let Some(s) = app.try_state::<Sizes>() {
        if let Ok(mut m) = s.0.lock() {
            m.insert(key, (l.width.round(), l.height.round()));
        }
    }
    save_open(app);
}

/// A volume window the user closes is not opened again at the next start. (Quitting with ⌘Q closes no window
/// this way, and macOS ends the app without the exit event, so the list is written as it changes, not at the end.)
fn closed(app: &AppHandle, label: &str) {
    if let Some(o) = app.try_state::<Open>() {
        if let Ok(mut v) = o.0.lock() {
            v.retain(|(l, _)| l != label);
        }
    }
    save_open(app);
    let h = app.clone();
    let _ = app.run_on_main_thread(move || refresh_menu(&h));
}

struct Server {
    port: u16,
    child: Mutex<Option<Child>>,
}

/// The user's home folder. Windows has no HOME (unless Git's shell set one): USERPROFILE is the same place, and it is
/// where Python's `Path.home()` looks, so the app and its server agree on ~/.config/suntagma.
fn home() -> PathBuf {
    #[cfg(windows)]
    let var = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"));
    #[cfg(not(windows))]
    let var = std::env::var_os("HOME");
    var.map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/"))
}

/// The settings folder. Until December 2026 it was ~/.config/volume-editor; the server renames it when it starts and leaves
/// a link under the old name (appfolder.py, which looks in the same order).
fn config_dir() -> PathBuf {
    let base = home().join(".config");
    let (new, old) = (base.join("suntagma"), base.join("volume-editor"));
    let has = |d: &PathBuf| d.join("config.json").exists();
    if has(&old) && !has(&new) || old.exists() && !new.exists() {
        old
    } else {
        new
    }
}

/// The volumes the app knows, as (name, path), from ~/.config/suntagma/config.json.
fn volumes() -> Vec<(String, String)> {
    let p = std::env::var_os("VOLUME_APP_CONFIG").map(PathBuf::from).unwrap_or_else(|| config_dir().join("config.json"));
    let Ok(text) = std::fs::read_to_string(p) else { return vec![] };
    let Ok(v) = serde_json::from_str::<serde_json::Value>(&text) else { return vec![] };
    v.get("volumes")
        .and_then(|x| x.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|e| Some((e.get("name")?.as_str()?.to_string(), e.get("path")?.as_str()?.to_string())))
                .collect()
        })
        .unwrap_or_default()
}

/// What kind of project it is: "paper", "facing" (a translated volume) or "volume" (an edited volume).
fn project_kind(name: &str) -> &'static str {
    let t = volumes()
        .iter()
        .find(|(n, _)| n == name)
        .and_then(|(_, p)| std::fs::read_to_string(PathBuf::from(p).join("project.yaml")).ok())
        .unwrap_or_default();
    let ty = t.lines().find(|l| l.trim_start().starts_with("type:")).unwrap_or("");
    if ty.contains("paper") {
        "paper"
    } else if ty.contains("facing") {
        "facing"
    } else {
        "volume"
    }
}

/// The project in the front window: (window label, name), if that window is a project's.
fn front_project(app: &AppHandle) -> Option<(String, String)> {
    let w = front(app)?;
    let label = w.label().to_string();
    let o = app.try_state::<Open>()?;
    let v = o.0.lock().ok()?;
    v.iter().find(|(l, _)| *l == label).cloned()
}

/// The menus again: the Window menu lists the open windows, and a paper's window has no volume menus.
fn refresh_menu(app: &AppHandle) {
    if let Ok(m) = build_menu(app) {
        let _ = app.set_menu(m);
    }
    apply_menu_off(app);
}

/// Gray out what the front window's page said does not apply; everything else is enabled.
fn apply_menu_off(app: &AppHandle) {
    let Some(menu) = app.menu() else { return };
    let off: Vec<String> = front(app)
        .and_then(|w| {
            let l = w.label().to_string();
            app.try_state::<MenuOff>().and_then(|m| m.0.lock().ok().and_then(|v| v.get(&l).cloned()))
        })
        .unwrap_or_default();
    if let Ok(items) = menu.items() {
        set_menu_off(&items, &off);
    }
}

fn set_menu_off(items: &[MenuItemKind<Wry>], off: &[String]) {
    for it in items {
        match it {
            MenuItemKind::MenuItem(i) => {
                let id: &str = i.id().as_ref();
                let _ = i.set_enabled(!off.iter().any(|x| x == id));
            }
            MenuItemKind::Submenu(sub) => {
                if let Ok(inner) = sub.items() {
                    set_menu_off(&inner, off);
                }
            }
            _ => {}
        }
    }
}

/// Where server.py is: the app's resources when bundled, else the repository this file sits in (development).
fn app_dir(app: &AppHandle) -> PathBuf {
    if let Ok(res) = app.path().resource_dir() {
        let d = res.join("app");
        if d.join("server.py").exists() {
            return d;
        }
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

fn python(app: &AppHandle) -> PathBuf {
    if let Some(p) = std::env::var_os("SUNTAGMA_PYTHON") {
        return PathBuf::from(p);
    }
    if let Ok(res) = app.path().resource_dir() {
        // python-build-standalone puts python.exe at the top on Windows, bin/python3 elsewhere
        for p in [res.join("python").join("bin").join("python3"), res.join("python").join("python.exe")] {
            if p.exists() {
                return p;
            }
        }
    }
    let launcher = config_dir().join("python");
    if launcher.exists() && cfg!(not(windows)) {
        return launcher;
    }
    PathBuf::from(if cfg!(windows) { "python" } else { "python3" })
}

/// Folders to put on PATH for the server and the tools it runs, as (before the user's own PATH, after it).
/// Before: the bundled pandoc and make, so they win over older copies installed elsewhere, and on Windows Git's
/// bash and coreutils, which the build pipeline's Makefile needs (ahead of Windows' own bash.exe, which starts WSL,
/// and its find and sort). After: the places a GUI app does not find by itself (Homebrew and MacTeX on the Mac,
/// TinyTeX).
fn tool_path(app: &AppHandle) -> (Vec<PathBuf>, Vec<PathBuf>) {
    let mut before = Vec::new();
    let mut after = Vec::new();
    if let Ok(res) = app.path().resource_dir() {
        before.push(res.join("bin"));
    }
    #[cfg(target_os = "macos")]
    for p in ["/opt/homebrew/bin", "/usr/local/bin", "/Library/TeX/texbin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"] {
        after.push(PathBuf::from(p));
    }
    #[cfg(target_os = "linux")]
    {
        for p in ["/usr/local/bin", "/usr/bin", "/bin"] {
            after.push(PathBuf::from(p));
        }
        after.push(home().join("bin"));
        after.push(home().join(".TinyTeX").join("bin").join("x86_64-linux"));
        after.push(home().join(".TinyTeX").join("bin").join("aarch64-linux"));
    }
    #[cfg(windows)]
    {
        let pf = std::env::var_os("ProgramFiles").map(PathBuf::from).unwrap_or_else(|| PathBuf::from(r"C:\Program Files"));
        let local = std::env::var_os("LOCALAPPDATA").map(PathBuf::from).unwrap_or_default();
        for git in [pf.join("Git"), local.join("Programs").join("Git")] {
            before.push(git.join("cmd"));
            before.push(git.join("usr").join("bin"));
        }
        if let Some(appdata) = std::env::var_os("APPDATA") {
            after.push(PathBuf::from(appdata).join("TinyTeX").join("bin").join("windows"));
        }
    }
    (before.into_iter().filter(|p| p.is_dir()).collect(), after.into_iter().filter(|p| p.is_dir()).collect())
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0").and_then(|l| l.local_addr()).map(|a| a.port()).unwrap_or(8765)
}

fn wait_for(port: u16, secs: u64) -> bool {
    let end = Instant::now() + Duration::from_secs(secs);
    while Instant::now() < end {
        if TcpStream::connect(("127.0.0.1", port)).is_ok() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(120));
    }
    false
}

/// An AppImage's launcher points PYTHONHOME, LD_LIBRARY_PATH, XDG_DATA_DIRS and more at its own folder, for the
/// window. The bundled Python does not start with that PYTHONHOME, and the system's programs (git, LaTeX, the
/// browser) should not get the bundled libraries: give them these variables without the AppImage's entries.
#[cfg(all(not(target_os = "macos"), not(windows)))]
fn without_appimage(cmd: &mut Command) {
    let Some(dir) = std::env::var("APPDIR").ok().filter(|d| !d.is_empty()) else { return };
    for (name, value) in std::env::vars_os() {
        let Some(value) = value.to_str() else { continue };
        if name == "APPDIR" || name == "APPIMAGE" || !value.split(':').any(|p| p.starts_with(&dir)) {
            continue;
        }
        let rest: Vec<&str> = value.split(':').filter(|p| !p.is_empty() && !p.starts_with(&dir)).collect();
        if rest.is_empty() {
            cmd.env_remove(&name);
        } else {
            cmd.env(&name, rest.join(":"));
        }
    }
}

fn start_server(app: &AppHandle) -> Server {
    let port = free_port();
    let dir = app_dir(app);
    // a GUI app starts with a bare PATH: give the tools (pandoc, git, make, LaTeX) theirs
    let have: Vec<PathBuf> = std::env::var_os("PATH").map(|p| std::env::split_paths(&p).collect()).unwrap_or_default();
    let (before, after) = tool_path(app);
    let mut full: Vec<PathBuf> = Vec::new();
    for p in before.into_iter().chain(have).chain(after) {
        if !full.contains(&p) {
            full.push(p);
        }
    }
    let mut cmd = Command::new(python(app));
    #[cfg(all(not(target_os = "macos"), not(windows)))]
    without_appimage(&mut cmd);
    cmd.arg(dir.join("server.py"))
        .args(["--port", &port.to_string(), "--no-browser"])
        .current_dir(&dir)
        .env("SUNTAGMA_DESKTOP", "tauri")
        .env("PYTHONUTF8", "1")
        .stdin(Stdio::null());
    if let Ok(p) = std::env::join_paths(&full) {
        cmd.env("PATH", p);
    }
    if let Ok(c) = app.path().app_cache_dir() {
        // Python's compiled files go here, not into the app: writing there would break its signature
        cmd.env("PYTHONPYCACHEPREFIX", c.join("python"));
    }
    if std::env::var_os("HOME").is_none() {
        // the Makefiles say $(HOME)/.config/suntagma/...; Windows sets no HOME by itself
        cmd.env("HOME", home());
    }
    #[cfg(windows)]
    {
        // no console window flashing up behind the app
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let child = cmd.spawn().ok();
    wait_for(port, 30);
    Server { port, child: Mutex::new(child) }
}

fn base(app: &AppHandle) -> String {
    format!("http://127.0.0.1:{}", app.state::<Server>().port)
}

fn slug(name: &str) -> String {
    let s: String = name.chars().map(|c| if c.is_ascii_alphanumeric() { c.to_ascii_lowercase() } else { '-' }).collect();
    format!("vol-{}", s.trim_matches('-'))
}

fn encode(s: &str) -> String {
    s.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => (b as char).to_string(),
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// The window of one volume (made if needed, else brought forward). None: the first window, no volume chosen yet.
fn open_volume(app: &AppHandle, name: Option<&str>) -> Option<WebviewWindow> {
    let label = name.map(slug).unwrap_or_else(|| "main".into());
    if let Some(w) = app.get_webview_window(&label) {
        let _ = w.unminimize();
        let _ = w.set_focus();
        return Some(w);
    }
    let path = match name {
        Some(n) => format!("/workspace?v={}", encode(n)),
        None => "/".to_string(),
    };
    let url = format!("{}{}", base(app), path).parse().ok()?;
    let n = app.webview_windows().len() as f64;
    let own = name.map(String::from);
    if let (Some(n), Some(o)) = (name, app.try_state::<Open>()) {
        if let Ok(mut v) = o.0.lock() {
            v.retain(|(l, _)| l != &label);
            v.push((label.clone(), n.to_string()));
        }
    }
    let h = app.clone();
    let lab = label.clone();
    let (sw, sh) = app
        .try_state::<Sizes>()
        .and_then(|s| s.0.lock().ok().and_then(|m| m.get(&label).copied()))
        .unwrap_or((1320.0, 860.0));
    let b = WebviewWindowBuilder::new(app, &label, WebviewUrl::External(url))
        .title(name.unwrap_or(APP))
        .inner_size(sw.max(760.0), sh.max(520.0))
        .min_inner_size(760.0, 520.0)
        .position(80.0 + 28.0 * n, 60.0 + 28.0 * n);
    // no separate title strip on the Mac: the page runs to the top edge and the window buttons sit in the sidebar,
    // level with the toolbar (the page marks where the window can be dragged). Windows and Linux keep their title bar.
    #[cfg(target_os = "macos")]
    let b = b
        .title_bar_style(TitleBarStyle::Overlay)
        .hidden_title(true)
        .traffic_light_position(LogicalPosition::new(18.0, 28.0));
    let w = b
        .initialization_script(INIT)
        .disable_drag_drop_handler()
        .on_navigation(move |u| navigate(&h, &lab, u, own.as_deref(), false))
        .build()
        .ok();
    note_size(app, &label);
    refresh_menu(app);
    w
}

/// Which system the window runs on, for the pages ("mac", "windows", "linux"): on Windows and Linux the window has its
/// own title bar, so the page need not leave room for the Mac's window buttons.
#[cfg(target_os = "macos")]
macro_rules! desktop_os { () => { "'mac'" }; }
#[cfg(windows)]
macro_rules! desktop_os { () => { "'windows'" }; }
#[cfg(all(not(target_os = "macos"), not(windows)))]
macro_rules! desktop_os { () => { "'linux'" }; }

const INIT: &str = concat!("window.__desktop=1;window.__desktopOS=", desktop_os!(), ";");

/// The Open and New dialogs: a window of their own above the volume's window. Picking or making a volume opens
/// it in its own window and closes the dialog.
fn open_sheet(app: &AppHandle, path: &str) {
    let Ok(url) = format!("{}{}", base(app), path).parse::<tauri::Url>() else { return };
    let title = if path.starts_with("/new") { "New Academic Project" } else if path.starts_with("/app-settings") || path.starts_with("/setup") { "Settings" } else { "Open" };
    let (sw, sh) = sheet_size(app, title);
    if let Some(w) = app.get_webview_window("sheet") {
        if w.title().map(|t| t != title).unwrap_or(false) {
            let _ = w.set_title(title);
            let _ = w.set_size(tauri::LogicalSize::new(sw, sh));
        }
        let _ = w.navigate(url);
        let _ = w.set_focus();
        return;
    }
    let h = app.clone();
    let b = WebviewWindowBuilder::new(app, "sheet", WebviewUrl::External(url))
        .title(title)
        .inner_size(sw, sh)
        .min_inner_size(880.0, 600.0)          // wide enough that the folder preview stays beside the form
        .center()
        .minimizable(false)
        // the page looks as it does inside the workspace (no app navigation); Escape closes the dialog
        .initialization_script(concat!(
            "window.__desktop=1;window.__sheet=1;",
            "window.__desktopOS=", desktop_os!(), ";",
            "if(location.pathname==='/workspace')location.replace('/desktop/open'+location.search);",
            "addEventListener('keydown',e=>{if(e.key==='Escape'&&!e.defaultPrevented&&!document.querySelector('.ask-ov'))location.href='/desktop/close'});"
        ))
        .disable_drag_drop_handler()
        .on_navigation(move |u| navigate(&h, "sheet", u, None, true));
    // Not a child window of the volume's window: macOS drags a child window in steps behind the pointer. It opens
    // centred over the front volume window instead.
    let over = front(app).filter(|w| w.label() != "sheet");
    let Ok(w) = b.build() else { return };
    if let Some(p) = over {
        if let (Ok(pp), Ok(ps), Ok(ws)) = (p.outer_position(), p.outer_size(), w.outer_size()) {
            let x = pp.x + (ps.width as i32 - ws.width as i32) / 2;
            let y = pp.y + ((ps.height as i32 - ws.height as i32) / 3).max(0);
            let _ = w.set_position(tauri::PhysicalPosition::new(x, y));
        }
    }
}

/// Every page change in a window passes here. Links to other websites open in the browser; the workspace page asks
/// for a dialog with /desktop/sheet; a link to another volume's workspace opens that volume's own window.
fn navigate(app: &AppHandle, label: &str, u: &tauri::Url, own: Option<&str>, sheet: bool) -> bool {
    let local = matches!(u.host_str(), Some("127.0.0.1") | Some("localhost"));
    if !local {
        if matches!(u.scheme(), "http" | "https" | "mailto") {
            open_external(u.as_str());
            return false;
        }
        return true;
    }
    let q = |k: &str| u.query_pairs().find(|(a, _)| a == k).map(|(_, b)| b.into_owned());
    let path = u.path().to_string();
    let h = app.clone();
    match path.as_str() {
        "/desktop/sheet" => {
            let p = q("p").unwrap_or_else(|| "/volumes".into());
            tauri::async_runtime::spawn(async move { open_sheet(&h, &p) });
            false
        }
        "/desktop/pick" => {
            let id = q("id").unwrap_or_default();
            let file = q("kind").as_deref() == Some("file");
            let prompt = q("prompt").filter(|p| !p.is_empty()).unwrap_or_else(|| if file { "Choose a file" } else { "Choose a folder" }.into());
            let exts: Vec<String> = q("ext").unwrap_or_default().split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
            let label = label.to_string();
            tauri::async_runtime::spawn(async move { pick_folder(&h, &label, id, prompt, file, exts) });
            false
        }
        "/desktop/focus" => {
            // Focus: the window narrows to the text (width in points) and comes back to where it was afterwards
            let on = q("on").as_deref() == Some("1");
            let wd: f64 = q("w").and_then(|x| x.parse().ok()).unwrap_or(820.0);
            let label = label.to_string();
            tauri::async_runtime::spawn(async move { focus_window(&h, &label, on, wd) });
            false
        }
        "/desktop/side" => {
            // the sidebar shown or hidden: the window's left edge moves by its width (points), the right edge stays
            let d: f64 = q("d").and_then(|x| x.parse().ok()).unwrap_or(0.0);
            let label = label.to_string();
            tauri::async_runtime::spawn(async move { side_window(&h, &label, d) });
            false
        }
        "/desktop/menus" => {
            let off: Vec<String> = q("off").unwrap_or_default().split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
            if let Some(m) = h.try_state::<MenuOff>() {
                if let Ok(mut v) = m.0.lock() {
                    v.insert(label.to_string(), off);
                }
            }
            let _ = h.clone().run_on_main_thread(move || apply_menu_off(&h));
            false
        }
        "/desktop/flushed" => {
            let ok = q("ok").as_deref() != Some("0");
            let label = label.to_string();
            tauri::async_runtime::spawn(async move { flushed(&h, &label, ok) });
            false
        }
        "/desktop/close" => {
            tauri::async_runtime::spawn(async move {
                if let Some(w) = h.get_webview_window("sheet") {
                    let _ = w.close();
                }
            });
            false
        }
        "/workspace" | "/desktop/open" if sheet || path == "/desktop/open" => {
            let v = q("v").or_else(first_volume);
            tauri::async_runtime::spawn(async move {
                open_volume(&h, v.as_deref());
                if let Some(w) = h.get_webview_window("sheet") {
                    let _ = w.close();
                }
            });
            false
        }
        "/workspace" => match (q("v"), own) {
            (Some(v), Some(me)) if v != me => {
                tauri::async_runtime::spawn(async move { open_volume(&h, Some(&v)); });
                false
            }
            _ => true,
        },
        _ => true,
    }
}

/// The sidebar opened (d > 0) or closed (d < 0): the window grows or shrinks on its left by the sidebar's width, so the
/// text keeps its place on the screen. Not for a full-screen or maximized window, and never past the screen's left edge.
fn side_window(app: &AppHandle, label: &str, d: f64) {
    let Some(w) = app.get_webview_window(label) else { return };
    if d == 0.0 || w.is_fullscreen().unwrap_or(false) || w.is_maximized().unwrap_or(false) {
        return;
    }
    let (Ok(pos), Ok(size), Ok(sf)) = (w.outer_position(), w.inner_size(), w.scale_factor()) else { return };
    let mut dx = (d * sf).round() as i32;
    let left = w.current_monitor().ok().flatten().map(|m| m.position().x).unwrap_or(0);
    if dx > 0 && pos.x - dx < left {
        dx = (pos.x - left).max(0);
    }
    let width = (size.width as i32 + dx).max((600.0 * sf) as i32) as u32;
    let x = pos.x - (width as i32 - size.width as i32);
    let _ = w.set_position(tauri::PhysicalPosition::new(x, pos.y));
    let _ = w.set_size(tauri::PhysicalSize::new(width, size.height));
}

/// Focus mode: the window shrinks to the editor's width, centred where it was, and on leaving goes back to the size
/// and place it had. A full-screen or maximized window is left alone (the page only hides its panels).
static FOCUS_SAVED: Mutex<Vec<(String, tauri::PhysicalPosition<i32>, tauri::PhysicalSize<u32>)>> = Mutex::new(Vec::new());
fn focus_window(app: &AppHandle, label: &str, on: bool, width: f64) {
    let Some(w) = app.get_webview_window(label) else { return };
    let Ok(mut saved) = FOCUS_SAVED.lock() else { return };
    if on {
        if w.is_fullscreen().unwrap_or(false) || w.is_maximized().unwrap_or(false) {
            return;
        }
        let (Ok(pos), Ok(size), Ok(sf)) = (w.outer_position(), w.inner_size(), w.scale_factor()) else { return };
        let target = (width.max(780.0) * sf) as u32;
        if target + (40.0 * sf) as u32 >= size.width {
            return;
        }
        saved.retain(|x| x.0 != label);
        saved.push((label.to_string(), pos, size));
        let x = pos.x + ((size.width - target) / 2) as i32;
        let _ = w.set_size(tauri::PhysicalSize::new(target, size.height));
        let _ = w.set_position(tauri::PhysicalPosition::new(x, pos.y));
    } else if let Some(i) = saved.iter().position(|x| x.0 == label) {
        let (_, pos, size) = saved.remove(i);
        let _ = w.set_size(size);
        let _ = w.set_position(pos);
    }
}

/// A web address in the user's browser (or a mailto: in their mail program).
fn open_external(url: &str) {
    #[cfg(target_os = "macos")]
    let r = Command::new("open").arg(url).spawn();
    #[cfg(windows)]
    let r = {
        // the shell's own handler (going through cmd's `start` would split an address at every &)
        Command::new("rundll32").args(["url.dll,FileProtocolHandler", url]).spawn()
    };
    #[cfg(all(not(target_os = "macos"), not(windows)))]
    let r = {
        let mut cmd = Command::new("xdg-open");
        without_appimage(&mut cmd);
        cmd.arg(url).spawn()
    };
    let _ = r;
}

/// The system's folder dialog, attached to the window that asked; the answer goes back to the page as
/// window.__picked(id, path) ("" when the person cancels).
/// With `file`, the dialog for one file (of the given extensions, when any) instead of a folder.
fn pick_folder(app: &AppHandle, label: &str, id: String, prompt: String, file: bool, exts: Vec<String>) {
    let Some(w) = app.get_webview_window(label) else { return };
    let mut d = app.dialog().file().set_title(prompt.as_str());
    let start = home().join("Documents");
    if start.is_dir() {
        d = d.set_directory(start);
    }
    if file && !exts.is_empty() {
        let e: Vec<&str> = exts.iter().map(|x| x.as_str()).collect();
        d = d.add_filter("Files", &e);
    }
    let w2 = w.clone();
    let answer = move |f: Option<tauri_plugin_dialog::FilePath>| {
        let path = f.and_then(|p| p.into_path().ok()).map(|p| p.display().to_string()).unwrap_or_default();
        let js = format!(
            "window.__picked&&window.__picked({},{})",
            serde_json::to_string(&id).unwrap_or_default(),
            serde_json::to_string(&path).unwrap_or_default()
        );
        let _ = w2.eval(&js);
    };
    let d = d.set_parent(&w);
    if file {
        d.pick_file(answer);
    } else {
        d.pick_folder(answer);
    }
}

fn desktop_json() -> PathBuf {
    config_dir().join("desktop.json")
}

/// The volumes open at the last quit that the app still knows.
fn last_open() -> Vec<String> {
    let known: Vec<String> = volumes().into_iter().map(|v| v.0).collect();
    std::fs::read_to_string(desktop_json())
        .ok()
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        .and_then(|v| v.get("open").and_then(|o| o.as_array()).cloned())
        .unwrap_or_default()
        .iter()
        .filter_map(|x| x.as_str().map(String::from))
        .filter(|n| known.contains(n))
        .collect()
}

fn save_open(app: &AppHandle) {
    let Some(o) = app.try_state::<Open>() else { return };
    let names: Vec<String> = {
        let Ok(v) = o.0.lock() else { return };
        v.iter().filter(|(l, _)| app.get_webview_window(l).is_some()).map(|(_, n)| n.clone()).collect()
    };
    let _ = std::fs::create_dir_all(config_dir());
    let sizes: serde_json::Map<String, serde_json::Value> = app
        .try_state::<Sizes>()
        .and_then(|s| s.0.lock().ok().map(|m| m.iter().map(|(k, v)| (k.clone(), serde_json::json!([v.0, v.1]))).collect()))
        .unwrap_or_default();
    let _ = std::fs::write(desktop_json(), serde_json::json!({ "open": names, "sizes": sizes }).to_string());
}

fn front(app: &AppHandle) -> Option<WebviewWindow> {
    let all = app.webview_windows();
    all.values().find(|w| w.is_focused().unwrap_or(false)).cloned().or_else(|| all.values().next().cloned())
}

/// Run the workspace hook in the front window; a page that is not the workspace navigates to the page instead.
fn hook(app: &AppHandle, cmd: &str, arg: &str) {
    let Some(w) = front(app) else {
        open_volume(app, None);
        return;
    };
    let fallback = if cmd == "go" { format!("location.href={:?}", arg) } else { String::new() };
    let js = format!("if(window.__menu){{window.__menu({:?},{:?})}}else{{{}}}", cmd, arg, fallback);
    let _ = w.eval(&js);
}

fn build_menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let item = |id: &str, label: &str, acc: Option<&str>| {
        let b = MenuItemBuilder::with_id(id, label);
        match acc {
            Some(a) => b.accelerator(a).build(app),
            None => b.build(app),
        }
    };
    let app_menu = SubmenuBuilder::new(app, APP)
        .item(&PredefinedMenuItem::about(app, Some(&format!("About {APP}")), None)?)
        .separator()
        .item(&item("settings", "Settings…", Some("CmdOrCtrl+,"))?)
        .item(&item("setup", "Setup and Updates…", None)?)
        .separator();
    // Hide, Hide Others and Show All exist only on the Mac
    #[cfg(target_os = "macos")]
    let app_menu = app_menu
        .item(&PredefinedMenuItem::hide(app, None)?)
        .item(&PredefinedMenuItem::hide_others(app, None)?)
        .item(&PredefinedMenuItem::show_all(app, None)?)
        .separator();
    // our own item, not the system's: that one ends the app at once, with the last words typed still unsaved
    let app_menu = app_menu.item(&item("quit", &format!("Quit {APP}"), Some("CmdOrCtrl+Q"))?).build()?;

    // the menus of the redesign ("Where the tools went"): the sidebar lists only what you work on, the tools live here
    let mut open = SubmenuBuilder::new(app, "Open Recent");
    for (name, _) in volumes().iter() {
        open = open.item(&item(&format!("open:{name}"), name, None)?);
    }
    let open = open.build()?;
    let kind = front_project(app).map(|(_, n)| project_kind(&n)).unwrap_or("volume");
    let paper = kind == "paper";
    let facing = kind == "facing";
    let file = SubmenuBuilder::new(app, "File")
        .item(&item("new:volume", "New Volume…", Some("CmdOrCtrl+Shift+N"))?)
        .item(&item("new:paper", "New Paper…", Some("CmdOrCtrl+N"))?)
        .item(&item("volumes", "Open…", Some("CmdOrCtrl+O"))?)
        .item(&open)
        .separator()
        .item(&item("import", "Import Word or PDF…", Some("CmdOrCtrl+I"))?)
        .item(&item("layout", "Export…", Some("CmdOrCtrl+E"))?);
    let file = if paper { file } else { file.item(&item("export", "Export Whole Volume…", Some("CmdOrCtrl+Shift+E"))?) };
    let file = file.separator().item(&PredefinedMenuItem::close_window(app, None)?).build()?;

    let edit = SubmenuBuilder::new(app, "Edit")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .separator()
        .item(&item("find", "Find…", Some("CmdOrCtrl+F"))?)
        .item(&item("findnext", "Find Next", Some("CmdOrCtrl+G"))?)
        .item(&item("findprev", "Find Previous", Some("CmdOrCtrl+Shift+G"))?)
        .item(&item("palette2", if paper { "Go To…" } else { "Find in Volume…" }, None)?)
        .separator()
        .item(&item("spelling", "Spelling and Style…", Some("CmdOrCtrl+Semicolon"))?)
        .item(&item("history", "Saved Versions and Undo…", Some("CmdOrCtrl+Alt+Z"))?)
        .separator()
        .item(&item("insert:suggest", "Suggest Changes", None)?)
        .build()?;

    let insert = SubmenuBuilder::new(app, "Insert")
        .item(&item("insert:note", "Footnote", Some("CmdOrCtrl+Alt+F"))?)
        .item(&item("insert:cite", "Citation…", Some("CmdOrCtrl+Alt+C"))?)
        .item(&item("insert:comment", "Comment", Some("CmdOrCtrl+Alt+M"))?)
        .separator()
        .item(&item("insert:xref", "Cross-reference…", Some("CmdOrCtrl+Alt+R"))?)
        .item(&item("insert:table", "Table…", Some("CmdOrCtrl+Alt+T"))?)
        .separator()
        .item(&item("insert:grc", "Mark as Ancient Greek", Some("CmdOrCtrl+Alt+G"))?)
        .build()?;

    // the Text view's options (the same as the View button in the window): notes are always at the end of the text
    let review_view = SubmenuBuilder::new(app, "Text Options")
        .item(&item("view:res", "Show or Hide Resolved Comments", None)?)
        .separator()
        .item(&item("view:size=s", "Small Text", None)?)
        .item(&item("view:size=m", "Medium Text", None)?)
        .item(&item("view:size=l", "Large Text", None)?)
        .separator()
        .item(&item("view:width=n", "Narrow Lines", None)?)
        .item(&item("view:width=m", "Medium Lines", None)?)
        .item(&item("view:width=w", "Wide Lines", None)?)
        .build()?;
    let view = SubmenuBuilder::new(app, "View")
        .item(&item("mode:text", "Text", Some("CmdOrCtrl+1"))?)
        .item(&item("mode:changes", "Changes", Some("CmdOrCtrl+2"))?)
        .item(&item("mode:layout", "Layout", Some("CmdOrCtrl+3"))?)
        .item(&item("mode:toggle", "Edit Text / Lock Text", Some("CmdOrCtrl+Alt+E"))?)
        .separator()
        .item(&item("sidebar", "Show or Hide Sidebar", Some("CmdOrCtrl+Backslash"))?)
        .item(&item("focus", "Focus", Some("CmdOrCtrl+Shift+F"))?)
        .item(&item("panel", "Show or Hide Side Panel", Some("CmdOrCtrl+Alt+Backslash"))?)
        .item(&item("insert:markdown", "Markdown Source", Some("CmdOrCtrl+Alt+U"))?)
        .item(&review_view)
        .separator()
        .item(&item("palette", "Go to…", Some("CmdOrCtrl+K"))?)
        .item(&item("back", "Back", Some("CmdOrCtrl+["))?)
        .item(&item("forward", "Forward", Some("CmdOrCtrl+]"))?)
        .separator()
        .item(&item("reload", "Reload Page", Some("CmdOrCtrl+R"))?)
        .item(&PredefinedMenuItem::fullscreen(app, None)?)
        .build()?;

    // what a chapter can go through depends on the project: an edited volume's go out to their authors and come back;
    // a translated volume's parts have stages but no authors; a paper is one text, so its items join the Paper menu
    let chapter = if facing {
        Some(SubmenuBuilder::new(app, "Part")
            .item(&item("chapter:stage", "Set Stage…", None)?)
            .separator()
            .item(&item("chapter:compare", "Compare With an Earlier Version…", None)?)
            .item(&item("chapter:details", "Details (Title, Translators)…", None)?)
            .build()?)
    } else if paper {
        None
    } else {
        Some(SubmenuBuilder::new(app, "Chapter")
            .item(&item("chapter:send", "Send to Author…", Some("CmdOrCtrl+Shift+S"))?)
            .item(&item("chapter:import", "Bring In Returned Word File…", Some("CmdOrCtrl+Shift+I"))?)
            .item(&item("chapter:stage", "Set Stage…", None)?)
            .separator()
            .item(&item("chapter:compare", "Compare With an Earlier Version…", None)?)
            .item(&item("chapter:details", "Details (Title, Authors, Abstract)…", None)?)
            .build()?)
    };

    let volume = if paper {
        SubmenuBuilder::new(app, "Paper")
            .item(&item("todo", "To Do and Comments", Some("CmdOrCtrl+T"))?)
            .item(&item("bib", "Bibliography", Some("CmdOrCtrl+Shift+B"))?)
            .separator()
            .item(&item("chapter:compare", "Compare With an Earlier Version…", None)?)
            .item(&item("chapter:details", "Details (Title, Abstract, Keywords)…", None)?)
            .item(&item("settings2", "Paper Settings and Citation Style…", None)?)
            .build()?
    } else {
        let v = SubmenuBuilder::new(app, if facing { "Translation" } else { "Volume" })
            .item(&item("overview", "Overview", Some("CmdOrCtrl+0"))?)
            .item(&item("toc", "Contents (Parts, Order, Titles)…", None)?)
            .item(&item("todo", "To Do and Comments", Some("CmdOrCtrl+T"))?)
            .item(&item("bib", "Bibliography", Some("CmdOrCtrl+Shift+B"))?);
        let v = if facing { v } else { v.item(&item("asks", "Asks for Authors…", None)?) };
        v.separator()
            .item(&item("settings2", if facing { "Project Settings and Citation Style…" } else { "Volume Settings and Citation Style…" }, None)?)
            .build()?
    };

    let sync = SubmenuBuilder::new(app, "Sync")
        .item(&item("sync", "Sync Now", Some("CmdOrCtrl+Alt+S"))?)
        .item(&item("saveversion", "Save a Version…", Some("CmdOrCtrl+S"))?)
        .separator()
        .item(&item("conflicts", "Settle Conflicting Edits…", None)?)
        .item(&item("newfromothers", "New From Others", None)?)
        .item(&item("syncsettings", "Sync Settings (GitHub, Dropbox)…", None)?)
        .build()?;

    // the open windows, the front one ticked
    let mut window = SubmenuBuilder::new(app, "Window")
        .item(&PredefinedMenuItem::minimize(app, None)?)
        .item(&PredefinedMenuItem::maximize(app, None)?);
    let wins: Vec<(String, String)> = app.try_state::<Open>().and_then(|o| o.0.lock().ok().map(|v| v.clone())).unwrap_or_default();
    let here = front_project(app).map(|(l, _)| l);
    let wins: Vec<(String, String)> = wins.into_iter().filter(|(l, _)| app.get_webview_window(l).is_some()).collect();
    if !wins.is_empty() {
        window = window.separator();
        for (l, n) in &wins {
            let mark = if here.as_deref() == Some(l.as_str()) { "✓ " } else { "    " };
            window = window.item(&item(&format!("win:{l}"), &format!("{mark}{n}"), None)?);
        }
    }
    let window = window.build()?;

    let help = SubmenuBuilder::new(app, "Help").item(&item("help", &format!("{APP} Help"), Some("CmdOrCtrl+?"))?).build()?;

    match &chapter {
        Some(c) => MenuBuilder::new(app).items(&[&app_menu, &file, &edit, &insert, &view, c, &volume, &sync, &window, &help]).build(),
        None => MenuBuilder::new(app).items(&[&app_menu, &file, &edit, &insert, &view, &volume, &sync, &window, &help]).build(),
    }
}

fn on_menu(app: &AppHandle, id: &str) {
    if let Some(name) = id.strip_prefix("open:") {
        open_volume(app, Some(name));
        return;
    }
    if let Some(l) = id.strip_prefix("win:") {
        if let Some(w) = app.get_webview_window(l) {
            let _ = w.unminimize();
            let _ = w.set_focus();
        }
        return;
    }
    if let Some(v) = id.strip_prefix("view:") {
        hook(app, "view", v);
        return;
    }
    if id == "quit" {
        quit(app);
        return;
    }
    if id == "sidebar" || id == "focus" || id == "panel" {
        hook(app, id, "");
        return;
    }
    if let Some(m) = id.strip_prefix("mode:") {
        hook(app, "mode", m);
        return;
    }
    if id == "settings" || id == "setup" {
        // the app's own settings: a window of their own, for every project (a project's are under its own menu)
        let page = if id == "setup" { "/setup" } else { "/app-settings" };
        let mut p = page.to_string();
        if let Some((_, name)) = front_project(app) {
            if let Ok(mut u) = tauri::Url::parse(&format!("http://x{page}")) {
                u.query_pairs_mut().append_pair("v", &name);
                p = format!("{}?{}", u.path(), u.query().unwrap_or(""));
            }
        }
        open_sheet(app, &p);
        return;
    }
    if id == "new:volume" || id == "new:paper" || id == "volumes" {
        open_sheet(app, match id { "new:paper" => "/new?kind=paper", "new:volume" => "/new", _ => "/volumes" });
        return;
    }
    for (pre, cmd) in [("insert:", "insert"), ("chapter:", "chapter")] {
        if let Some(a) = id.strip_prefix(pre) {
            hook(app, cmd, a);
            return;
        }
    }
    let page = match id {
        "settings2" => "/settings",
        "spelling" => "/spelling",
        "asks" => "/asks",
        "conflicts" => "/conflicts",
        "syncsettings" => "/settings#sharing",
        "import" => "/import",
        "export" => "/layout?volume=1",
        "overview" => "/overview",
        "toc" => "/toc",
        "todo" => "/todo",
        "bib" => "/bib",
        "history" => "/history",
        "help" => "/help",
        _ => "",
    };
    if !page.is_empty() {
        hook(app, "go", page);
        return;
    }
    match id {
        "palette" | "back" | "forward" | "sync" | "find" | "findnext" | "findprev" | "saveversion" | "newfromothers" | "layout" => hook(app, id, ""),
        "palette2" => hook(app, "palette", ""),
        "reload" => {
            if let Some(w) = front(app) {
                let _ = w.eval("location.reload()");
            }
        }
        _ => {}
    }
}

/// Quitting, or closing a window: the pages save what was typed last before anything goes. A page that cannot save
/// (the same words were changed elsewhere, or the server is gone) stays open and says so; asking again within ten
/// seconds quits or closes all the same, and so does a page that does not answer within four.
#[derive(Default)]
struct Leave {
    quitting: bool,
    turn: u64,                                          // which request a timer belongs to
    waiting: std::collections::HashSet<String>,         // windows whose pages are still saving
    refused: Option<Instant>,                           // a page could not save, then
}
struct Leaving(Mutex<Leave>);

const FLUSH: &str = "(async()=>{let ok=true;try{if(window.__flush)ok=await window.__flush()}catch(e){}\
                     location.href='/desktop/flushed?ok='+(ok===false?0:1)})()";
const FLUSH_WAIT: Duration = Duration::from_secs(4);
const INSIST: Duration = Duration::from_secs(10);

/// Ask the pages of these windows to save. False: do not wait (there is nothing to save, or the user insists).
fn ask_to_save(app: &AppHandle, windows: &[WebviewWindow], quitting: bool) -> bool {
    let turn = {
        let st = app.state::<Leaving>();
        let Ok(mut l) = st.0.lock() else { return false };
        let again = l.refused.is_some_and(|t| t.elapsed() < INSIST)
            || (quitting && l.quitting)
            || (!quitting && windows.iter().any(|w| l.waiting.contains(w.label())));
        if windows.is_empty() || again {
            return false;
        }
        l.quitting = l.quitting || quitting;
        l.turn += 1;
        l.waiting.extend(windows.iter().map(|w| w.label().to_string()));
        l.turn
    };
    for w in windows {
        let _ = w.eval(FLUSH);
    }
    let h = app.clone();
    let labels: Vec<String> = windows.iter().map(|w| w.label().to_string()).collect();
    std::thread::spawn(move || {
        std::thread::sleep(FLUSH_WAIT);
        let late: Vec<String> = {
            let st = h.state::<Leaving>();
            let Ok(l) = st.0.lock() else { return };
            if quitting && l.turn != turn {
                return;
            }
            labels.into_iter().filter(|x| l.waiting.contains(x)).collect()
        };
        for l in late {
            flushed(&h, &l, true);
        }
    });
    true
}

/// A page has saved (ok), or could not.
fn flushed(app: &AppHandle, label: &str, ok: bool) {
    let (quitting, done) = {
        let st = app.state::<Leaving>();
        let Ok(mut l) = st.0.lock() else { return };
        if !l.waiting.remove(label) {
            return;
        }
        let q = l.quitting;
        if !ok {
            l.refused = Some(Instant::now());
            if q {
                l.quitting = false;
                l.waiting.clear();
            }
        }
        (q, l.waiting.is_empty())
    };
    if !ok {
        if let Some(w) = app.get_webview_window(label) {
            let _ = w.unminimize();
            let _ = w.set_focus();
        }
    } else if quitting {
        if done {
            app.exit(0);
        }
    } else {
        close_now(app, label);
    }
}

fn quit(app: &AppHandle) {
    let windows: Vec<WebviewWindow> = app.webview_windows().into_values().filter(|w| w.label() != "sheet").collect();
    if !ask_to_save(app, &windows, true) {
        app.exit(0);
    }
}

fn close_now(app: &AppHandle, label: &str) {
    closed(app, label);
    if let Some(w) = app.get_webview_window(label) {
        let _ = w.destroy();
    }
}

/// The server ends by itself when asked (it finishes a save under way first); it is only killed when it does not.
fn stop_server(app: &AppHandle) {
    if let Some(s) = app.try_state::<Server>() {
        if let Some(mut c) = s.child.lock().ok().and_then(|mut g| g.take()) {
            #[cfg(unix)]
            {
                let _ = Command::new("/bin/kill").args(["-TERM", &c.id().to_string()]).status();
                let end = Instant::now() + Duration::from_secs(4);
                while Instant::now() < end {
                    if !matches!(c.try_wait(), Ok(None)) {
                        return;
                    }
                    std::thread::sleep(Duration::from_millis(30));
                }
            }
            let _ = c.kill();
            let _ = c.wait();
        }
    }
}

fn first_volume() -> Option<String> {
    let cfg = config_dir().join("config.json");
    let def = std::fs::read_to_string(&cfg)
        .ok()
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        .and_then(|v| v.get("default").and_then(|d| d.as_str()).map(String::from));
    def.or_else(|| volumes().first().map(|v| v.0.clone()))
}

// The pages are for writing Markdown: the Mac's smart quotes, smart dashes and text replacements (... -> …) would change
// what is typed in the file. WebKit reads these switches from the app's own preferences when a page is made, so they
// are turned off here, before the first window. (The Edit view draws curly quotes, dashes and … itself; the file keeps
// ' " -- --- ...) Spelling stays on.
fn plain_typing() {
    #[cfg(target_os = "macos")]
    {
        let id = APP_ID;
        for key in [
            "WebAutomaticQuoteSubstitutionEnabled",
            "WebAutomaticDashSubstitutionEnabled",
            "WebAutomaticTextReplacementEnabled",
            "NSAutomaticQuoteSubstitutionEnabled",
            "NSAutomaticDashSubstitutionEnabled",
            "NSAutomaticTextReplacementEnabled",
            "NSAutomaticPeriodSubstitutionEnabled",
        ] {
            let _ = std::process::Command::new("/usr/bin/defaults")
                .args(["write", id, key, "-bool", "false"])
                .status();
        }
    }
}

/// Until December 2026 the app was "Volume Editor": where its windows stood is copied over once, before the plugin reads it.
/// (Everything else the app remembers is in ~/.config/suntagma: see config_dir.)
fn windows_from_old_name() {
    #[cfg(target_os = "macos")]
    {
        let support = home().join("Library").join("Application Support");
        let (old, new) = (support.join("info.jonathangreig.volume-editor").join(".window-state.json"), support.join(APP_ID));
        if old.exists() && !new.join(".window-state.json").exists() && std::fs::create_dir_all(&new).is_ok() {
            let _ = std::fs::copy(old, new.join(".window-state.json"));
        }
    }
}

fn main() {
    plain_typing();
    windows_from_old_name();
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        // each volume's window comes back at its last size and place (the Open/New dialog does not)
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_denylist(&["sheet"])
                .with_state_flags(tauri_plugin_window_state::StateFlags::all() - tauri_plugin_window_state::StateFlags::SIZE)
                .build(),
        )
        .manage(Open(Mutex::new(Vec::new())))
        .manage(Sizes(Mutex::new(saved_sizes())))
        .manage(Leaving(Mutex::new(Leave::default())))
        .manage(MenuOff(Mutex::new(std::collections::HashMap::new())))
        .setup(|app| {
            let handle = app.handle().clone();
            let server = start_server(&handle);
            app.manage(server);
            let menu = build_menu(&handle)?;
            app.set_menu(menu)?;
            app.on_menu_event(|app, ev| on_menu(app, ev.id().as_ref()));
            let again = last_open();
            if again.is_empty() {
                let first = first_volume();
                open_volume(&handle, first.as_deref());
            } else {
                for n in &again {
                    open_volume(&handle, Some(n));
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("could not start the app");
    app.run(|app, ev| match ev {
        RunEvent::WindowEvent { label, event: tauri::WindowEvent::Resized(_), .. } => note_size(app, &label),
        RunEvent::WindowEvent { label, event: tauri::WindowEvent::CloseRequested { api, .. }, .. } => {
            // the page saves first, then the window goes (flushed)
            let w: Vec<WebviewWindow> = app.get_webview_window(&label).filter(|w| w.label() != "sheet").into_iter().collect();
            if ask_to_save(app, &w, false) {
                api.prevent_close();
            } else {
                closed(app, &label)
            }
        }
        RunEvent::WindowEvent { event: tauri::WindowEvent::Focused(true), .. } => refresh_menu(app),
        RunEvent::ExitRequested { .. } => {
            save_open(app);
            stop_server(app)
        }
        RunEvent::Exit => stop_server(app),
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { has_visible_windows, .. } => {
            if !has_visible_windows {
                let first = first_volume();
                open_volume(app, first.as_deref());
            }
        }
        _ => {}
    });
}
