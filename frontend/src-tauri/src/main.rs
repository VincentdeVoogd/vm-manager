// VM Manager desktop-app: een venster rond de frontend, plus de Python-backend als 'sidecar'.
//
// Bij het starten:
//  1. kies een vrije poort op 127.0.0.1 en maak een willekeurig token (32 bytes);
//  2. start backend\vmm-backend.exe met die poort; het token gaat via de environment
//     (niet via de commandline, die is voor elk proces op de pc zichtbaar);
//  3. de frontend vraagt poort + token op met het commando `backend_info`.
//
// De backend zit in een Windows Job Object met "kill on close": stopt dit venster (ook bij
// een crash), dan stopt Windows de backend én alles wat die startte (bv. vmrest).

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;

use serde::Serialize;
use tauri::{Manager, RunEvent};

#[derive(Clone, Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
}

struct Backend {
    info: Result<BackendInfo, String>,
    child: Mutex<Option<Child>>,
}

/// Poort en token voor de frontend. Alleen het eigen venster kan dit aanroepen.
#[tauri::command]
fn backend_info(state: tauri::State<'_, Backend>) -> Result<BackendInfo, String> {
    state.info.clone()
}

fn free_port() -> std::io::Result<u16> {
    // Poort 0 = "geef me een vrije". Tussen loslaten en het starten van de backend zit een heel
    // kort moment; is de poort dan toch bezet, dan toont de frontend een foutmelding.
    let listener = TcpListener::bind(("127.0.0.1", 0))?;
    Ok(listener.local_addr()?.port())
}

fn random_token() -> Result<String, String> {
    let mut buf = [0u8; 32];
    getrandom::fill(&mut buf).map_err(|e| format!("Geen willekeurige bytes: {e}"))?;
    Ok(buf.iter().map(|b| format!("{b:02x}")).collect())
}

/// Gebouwde frontend, zodat de backend hem ook aan een gewone browser kan geven
/// ("Openen in browser"). Ontbreekt de map, dan werkt alleen die knop niet.
fn web_dir(app: &tauri::AppHandle) -> Option<PathBuf> {
    let dir = app.path().resource_dir().ok()?.join("web");
    dir.join("index.html").is_file().then_some(dir)
}

fn backend_exe(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    // Alleen tijdens ontwikkelen mag je een andere backend aanwijzen.
    #[cfg(debug_assertions)]
    if let Ok(path) = std::env::var("VMM_BACKEND_EXE") {
        return Ok(PathBuf::from(path));
    }
    let dir = app
        .path()
        .resource_dir()
        .map_err(|e| format!("Programmamap niet gevonden: {e}"))?;
    Ok(dir.join("backend").join("vmm-backend.exe"))
}

fn allowed_origins() -> &'static str {
    // Origin van het venster: http://tauri.localhost (gebouwde app) of de Vite-devserver.
    if cfg!(debug_assertions) {
        r#"["http://tauri.localhost","http://localhost:5173"]"#
    } else {
        r#"["http://tauri.localhost"]"#
    }
}

fn spawn_backend(exe: &PathBuf, info: &BackendInfo, web: Option<PathBuf>) -> Result<Child, String> {
    if !exe.is_file() {
        return Err(format!("Backend niet gevonden: {}", exe.display()));
    }
    let mut cmd = Command::new(exe);
    cmd.args([
        "--port",
        &info.port.to_string(),
        "--parent-pid",
        &std::process::id().to_string(),
    ])
    .env("VMM_API_TOKEN", &info.token)
    .env("VMM_CORS_ORIGINS", allowed_origins())
    .env("VMM_VMREST_AUTOSTART", "true");
    if let Some(dir) = web {
        cmd.env("VMM_STATIC_DIR", dir);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.spawn()
        .map_err(|e| format!("Kan de backend niet starten: {e}"))
}

#[cfg(windows)]
mod job {
    //! Windows Job Object: alle processen erin stoppen zodra het laatste handle sluit.
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    /// Het handle blijft open tot dit proces stopt (bewust nooit gesloten).
    pub fn kill_on_exit(child: &Child) -> Result<(), String> {
        unsafe {
            let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if job.is_null() {
                return Err("CreateJobObjectW mislukt".into());
            }
            let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                &limits as *const _ as *const _,
                std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            if ok == 0 {
                return Err("SetInformationJobObject mislukt".into());
            }
            if AssignProcessToJobObject(job, child.as_raw_handle() as _) == 0 {
                return Err("AssignProcessToJobObject mislukt".into());
            }
        }
        Ok(())
    }
}

fn start_backend(app: &tauri::AppHandle) -> Backend {
    let started = (|| {
        let info = BackendInfo {
            port: free_port().map_err(|e| format!("Geen vrije poort: {e}"))?,
            token: random_token()?,
        };
        let child = spawn_backend(&backend_exe(app)?, &info, web_dir(app))?;
        #[cfg(windows)]
        if let Err(e) = job::kill_on_exit(&child) {
            // Niet fataal: de backend let zelf ook op dit proces (--parent-pid).
            eprintln!("Job Object: {e}");
        }
        Ok::<_, String>((info, child))
    })();
    match started {
        Ok((info, child)) => Backend {
            info: Ok(info),
            child: Mutex::new(Some(child)),
        },
        Err(e) => Backend {
            info: Err(e),
            child: Mutex::new(None),
        },
    }
}

fn main() {
    let app = tauri::Builder::default()
        // Tweede keer starten = het bestaande venster naar voren halen (geen tweede backend).
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .setup(|app| {
            let backend = start_backend(app.handle());
            app.manage(backend);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![backend_info])
        .build(tauri::generate_context!())
        .expect("VM Manager kon niet starten");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(mut child) = handle.state::<Backend>().child.lock().unwrap().take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    });
}
