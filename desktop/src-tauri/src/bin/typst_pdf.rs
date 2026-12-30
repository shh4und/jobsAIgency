//! CLI auxiliar `job-agent-typst-pdf` que reutiliza `job_agent_desktop_lib::typst_pdf`
//! para renderização instantânea de PDFs a partir do backend Python (`build-cv`, `reexport`, previews).
//!
//! Modos suportados:
//! - `--health`: imprime JSON de status do motor Typst e encerra.
//! - `--serve`: mantém o `FontStore` aquecido em memória lendo 1 JSON por linha no stdin
//!   e respondendo com frame binário `[status: u8 (0=ok,1=err)][len: u32 BE][payload]`.
//! - padrão (one-shot): lê 1 JSON completo do stdin e grava bytes PDF crus no stdout.

use std::io::{self, BufRead, Read, Write};

use job_agent_desktop_lib::typst_pdf::{
    engine_status, render_cover_letter_pdf_bytes, render_resume_pdf_bytes,
};
use serde::Deserialize;
use serde_json::Value;

#[derive(Debug, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
enum RenderRequest {
    Resume {
        resume_data: Value,
        template_settings: Option<Value>,
        #[serde(default = "default_lang")]
        lang: String,
    },
    CoverLetter {
        cover_letter: String,
        personal_info: Option<Value>,
        job_title: Option<String>,
        company: Option<String>,
        template_settings: Option<Value>,
        #[serde(default = "default_lang")]
        lang: String,
    },
}

fn default_lang() -> String {
    "pt".to_string()
}

fn handle_request_json(raw: &str) -> Result<Vec<u8>, String> {
    let req: RenderRequest =
        serde_json::from_str(raw).map_err(|err| format!("invalid render request JSON: {err}"))?;
    match req {
        RenderRequest::Resume {
            resume_data,
            template_settings,
            lang,
        } => render_resume_pdf_bytes(&resume_data, template_settings.as_ref(), &lang)
            .map(|(bytes, _ms)| bytes),
        RenderRequest::CoverLetter {
            cover_letter,
            personal_info,
            job_title,
            company,
            template_settings,
            lang,
        } => render_cover_letter_pdf_bytes(
            &cover_letter,
            personal_info.as_ref(),
            job_title.as_deref(),
            company.as_deref(),
            template_settings.as_ref(),
            &lang,
        )
        .map(|(bytes, _ms)| bytes),
    }
}

fn write_frame(out: &mut impl Write, status: u8, payload: &[u8]) -> io::Result<()> {
    let len = u32::try_from(payload.len())
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "payload exceeds u32"))?;
    out.write_all(&[status])?;
    out.write_all(&len.to_be_bytes())?;
    out.write_all(payload)?;
    out.flush()
}

fn run_serve_loop() -> i32 {
    // Pré-aquece FontStore uma única vez
    let _ = engine_status();
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = stdout.lock();

    for line_res in stdin.lock().lines() {
        let line = match line_res {
            Ok(l) => l,
            Err(err) => {
                eprintln!("stdin read error: {err}");
                return 1;
            }
        };
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        match handle_request_json(trimmed) {
            Ok(bytes) => {
                if let Err(err) = write_frame(&mut out, 0, &bytes) {
                    eprintln!("stdout frame write error: {err}");
                    return 1;
                }
            }
            Err(err) => {
                if let Err(werr) = write_frame(&mut out, 1, err.as_bytes()) {
                    eprintln!("stdout error frame write error: {werr}");
                    return 1;
                }
            }
        }
    }
    0
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--health") {
        let status = engine_status();
        match serde_json::to_string(&status) {
            Ok(json) => {
                println!("{json}");
                return;
            }
            Err(err) => {
                eprintln!("failed to serialize status: {err}");
                std::process::exit(1);
            }
        }
    }

    if args.iter().any(|a| a == "--serve") {
        std::process::exit(run_serve_loop());
    }

    let mut input = String::new();
    if let Err(err) = io::stdin().read_to_string(&mut input) {
        eprintln!("failed to read stdin JSON: {err}");
        std::process::exit(1);
    }

    match handle_request_json(&input) {
        Ok(bytes) => {
            if let Err(err) = io::stdout().write_all(&bytes) {
                eprintln!("failed to write PDF bytes to stdout: {err}");
                std::process::exit(1);
            }
        }
        Err(err) => {
            eprintln!("{err}");
            std::process::exit(1);
        }
    }
}
