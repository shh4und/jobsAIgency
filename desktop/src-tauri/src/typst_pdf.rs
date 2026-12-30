//! Motor nativo de renderização instantânea de PDFs via Typst (Rust embutido no Tauri).
//!
//! Gera PDFs no layout editorial `swiss-single` (currículos) e cartas de apresentação
//! sem abrir Chromium headless, reutilizando o `FontStore` em memória (`OnceLock`)
//! para compilações quentes em ~10-40ms.

use std::collections::HashMap;
use std::sync::OnceLock;
use std::time::Instant;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use typst::diag::{FileError, FileResult};
use typst::foundations::{Bytes, Datetime, Duration};
use typst::syntax::{FileId, RootedPath, Source, VirtualPath, VirtualRoot};
use typst::text::{Font, FontBook};
use typst::utils::LazyHash;
use typst::{Library, LibraryExt, World};
use typst_kit::datetime::Time;
use typst_kit::fonts::FontStore;
use typst_pdf::PdfOptions;

pub const TYPST_ENGINE_VERSION: &str = "0.15.1";

struct SharedTypstResources {
    library: LazyHash<Library>,
    fonts: FontStore,
    font_count: usize,
    main_id: FileId,
}

static TYPST_RESOURCES: OnceLock<SharedTypstResources> = OnceLock::new();

fn resources() -> &'static SharedTypstResources {
    TYPST_RESOURCES.get_or_init(|| {
        let mut fonts = FontStore::new();
        let mut count: usize = 0;

        for entry in typst_kit::fonts::system() {
            fonts.push(entry);
            count += 1;
        }
        for entry in typst_kit::fonts::embedded() {
            fonts.push(entry);
            count += 1;
        }

        let main_id = FileId::new(RootedPath::new(
            VirtualRoot::Project,
            VirtualPath::new("main.typ").expect("valid virtual path"),
        ));

        SharedTypstResources {
            library: LazyHash::new(Library::builder().build()),
            fonts,
            font_count: count,
            main_id,
        }
    })
}

struct MemoryWorld {
    res: &'static SharedTypstResources,
    source: Source,
    time: Time,
}

impl MemoryWorld {
    fn new(markup: String) -> Self {
        let res = resources();
        let source = Source::new(res.main_id, markup);
        Self {
            res,
            source,
            time: Time::system(),
        }
    }
}

impl World for MemoryWorld {
    fn library(&self) -> &LazyHash<Library> {
        &self.res.library
    }

    fn book(&self) -> &LazyHash<FontBook> {
        self.res.fonts.book()
    }

    fn main(&self) -> FileId {
        self.res.main_id
    }

    fn source(&self, id: FileId) -> FileResult<Source> {
        if id == self.res.main_id {
            Ok(self.source.clone())
        } else {
            Err(FileError::NotFound(id.vpath().get_without_slash().into()))
        }
    }

    fn file(&self, id: FileId) -> FileResult<Bytes> {
        if id == self.res.main_id {
            Ok(Bytes::from_string(self.source.text().to_string()))
        } else {
            Err(FileError::NotFound(id.vpath().get_without_slash().into()))
        }
    }

    fn font(&self, index: usize) -> Option<Font> {
        self.res.fonts.font(index)
    }

    fn today(&self, offset: Option<Duration>) -> Option<Datetime> {
        self.time.today(offset)
    }
}

/// Compila um documento Typst em memória para bytes PDF válidos.
pub fn compile_typst_to_pdf(markup: String) -> Result<Vec<u8>, String> {
    let world = MemoryWorld::new(markup);
    let warned = typst::compile(&world);
    let result = match warned.output {
        Ok(document) => typst_pdf::pdf(&document, &PdfOptions::default()).map_err(|errors| {
            let msgs: Vec<String> = errors.iter().map(|e| e.message.to_string()).collect();
            format!("Erro ao exportar PDF Typst: {}", msgs.join("; "))
        }),
        Err(errors) => {
            let msgs: Vec<String> = errors.iter().map(|e| e.message.to_string()).collect();
            Err(format!("Erro ao compilar Typst: {}", msgs.join("; ")))
        }
    };
    typst::comemo::evict(10);
    result
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TypstPdfStatus {
    pub available: bool,
    pub engine: String,
    pub version: String,
    pub font_count: usize,
}

pub fn engine_status() -> TypstPdfStatus {
    let res = resources();
    TypstPdfStatus {
        available: true,
        engine: "typst".to_string(),
        version: TYPST_ENGINE_VERSION.to_string(),
        font_count: res.font_count,
    }
}

// ---------------------------------------------------------------------------
// Normalização de TemplateSettings (paridade com src/resume/engine/renderer.py)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
struct NormalizedSettings {
    page_size: &'static str,
    margin_top_mm: f64,
    margin_bottom_mm: f64,
    margin_left_mm: f64,
    margin_right_mm: f64,
    section_gap_pt: f64,
    item_gap_pt: f64,
    bullet_gap_pt: f64,
    line_leading_em: f64,
    base_font_pt: f64,
    header_font_pt: f64,
    section_title_pt: f64,
    header_font_stack: &'static str,
    body_font_stack: &'static str,
    accent_hex: &'static str,
    accent_light_hex: &'static str,
    show_contact_icons: bool,
    link_style: String,
    list_skills: String,
    list_languages: String,
    list_certifications: String,
    list_awards: String,
}

fn clamp_i64(val: i64, min: i64, max: i64) -> i64 {
    val.max(min).min(max)
}

fn get_i64(obj: Option<&Value>, key: &str, default: i64) -> i64 {
    obj.and_then(|v| v.get(key))
        .and_then(|v| v.as_i64().or_else(|| v.as_f64().map(|f| f.round() as i64)))
        .unwrap_or(default)
}

fn get_str<'a>(obj: Option<&'a Value>, key: &str, default: &'a str) -> &'a str {
    obj.and_then(|v| v.get(key))
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(default)
}

fn get_bool(obj: Option<&Value>, key: &str, default: bool) -> bool {
    obj.and_then(|v| v.get(key))
        .and_then(|v| v.as_bool())
        .unwrap_or(default)
}

fn font_stack_for(name: &str) -> &'static str {
    match name {
        "serif" => r#"("Noto Serif", "Libertinus Serif", "DejaVu Serif", "Georgia")"#,
        "mono" => r#"("DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono")"#,
        _ => r#"("Noto Sans", "DejaVu Sans", "Liberation Sans", "New Computer Modern Sans")"#,
    }
}

fn normalize_settings(raw: Option<&Value>) -> NormalizedSettings {
    let page_size_raw = get_str(raw, "pageSize", "A4").to_uppercase();
    let page_size = if page_size_raw == "LETTER" {
        "us-letter"
    } else {
        "a4"
    };

    let margins = raw.and_then(|v| v.get("margins"));
    let margin_top_mm = clamp_i64(get_i64(margins, "top", 10), 5, 25) as f64;
    let margin_bottom_mm = clamp_i64(get_i64(margins, "bottom", 10), 5, 25) as f64;
    let margin_left_mm = clamp_i64(get_i64(margins, "left", 10), 5, 25) as f64;
    let margin_right_mm = clamp_i64(get_i64(margins, "right", 10), 5, 25) as f64;

    let compact = get_bool(raw, "compactMode", false);
    let spacing = raw.and_then(|v| v.get("spacing"));
    let section_lvl = clamp_i64(get_i64(spacing, "section", 3), 1, 5);
    let item_lvl = clamp_i64(get_i64(spacing, "item", 2), 1, 5);
    let lh_lvl = clamp_i64(get_i64(spacing, "lineHeight", 3), 1, 5);

    let section_pt_base = match section_lvl {
        1 => 6.0,
        2 => 8.5,
        3 => 11.5,
        4 => 14.5,
        _ => 17.5,
    };
    let item_pt_base = match item_lvl {
        1 => 3.5,
        2 => 5.5,
        3 => 8.0,
        4 => 10.5,
        _ => 13.0,
    };
    let base_lh: f64 = match lh_lvl {
        1 => 1.15,
        2 => 1.25,
        3 => 1.35,
        4 => 1.45,
        _ => 1.55,
    };

    let mult: f64 = if compact { 0.72 } else { 1.0 };
    let lh_mult: f64 = if compact { 0.92 } else { 1.0 };
    let effective_lh: f64 = base_lh * lh_mult;
    let line_leading_em = (effective_lh - 0.80_f64).clamp(0.36, 0.95);
    let bullet_gap_pt = if compact { 2.0 } else { 3.0 };

    let font_cfg = raw.and_then(|v| v.get("fontSize"));
    let base_lvl = clamp_i64(get_i64(font_cfg, "base", 2), 1, 5);
    let header_scale_lvl = clamp_i64(get_i64(font_cfg, "headerScale", 3), 1, 5);
    let base_px = match base_lvl {
        1 => 11.0,
        2 => 12.0,
        3 => 13.5,
        4 => 14.5,
        _ => 16.0,
    };
    let base_font_pt = base_px * 0.75;
    let header_scale = match header_scale_lvl {
        1 => 1.5,
        2 => 1.75,
        3 => 2.0,
        4 => 2.25,
        _ => 2.5,
    };
    let section_scale = match header_scale_lvl {
        1 => 1.0,
        2 => 1.08,
        3 => 1.16,
        4 => 1.24,
        _ => 1.32,
    };

    let header_font = get_str(font_cfg, "headerFont", "serif");
    let body_font = get_str(font_cfg, "bodyFont", "sans-serif");

    let accent = get_str(raw, "accentColor", "neutral").to_lowercase();
    let (accent_hex, accent_light_hex) = match accent.as_str() {
        "blue" => ("#1D4ED8", "#DBEAFE"),
        "green" => ("#15803D", "#DCFCE7"),
        "orange" => ("#EA580C", "#FED7AA"),
        "red" => ("#DC2626", "#FEE2E2"),
        _ => ("#1F2937", "#E5E7EB"),
    };

    let show_contact_icons = get_bool(raw, "showContactIcons", true);
    let link_style = get_str(raw, "linkStyle", "url").to_lowercase();
    let list_style = raw.and_then(|v| v.get("listStyle"));
    let list_skills = get_str(list_style, "skills", "pills").to_lowercase();
    let list_languages = get_str(list_style, "languages", "pills").to_lowercase();
    let list_certifications = get_str(list_style, "certifications", "pills").to_lowercase();
    let list_awards = get_str(list_style, "awards", "pills").to_lowercase();

    NormalizedSettings {
        page_size,
        margin_top_mm,
        margin_bottom_mm,
        margin_left_mm,
        margin_right_mm,
        section_gap_pt: section_pt_base * mult,
        item_gap_pt: item_pt_base * mult,
        bullet_gap_pt,
        line_leading_em,
        base_font_pt,
        header_font_pt: base_font_pt * header_scale,
        section_title_pt: base_font_pt * section_scale * 0.92,
        header_font_stack: font_stack_for(header_font),
        body_font_stack: font_stack_for(body_font),
        accent_hex,
        accent_light_hex,
        show_contact_icons,
        link_style,
        list_skills,
        list_languages,
        list_certifications,
        list_awards,
    }
}

// ---------------------------------------------------------------------------
// Escaping seguro de texto + parser de HTML inline seguro (<a>, <b>, <i>, <u>)
// ---------------------------------------------------------------------------

/// Escapa uma string para literal Typst `"..."`.
fn typst_str(input: &str) -> String {
    let mut out = String::with_capacity(input.len() + 2);
    out.push('"');
    for ch in input.chars() {
        match ch {
            '\\' => out.push_str(r"\\"),
            '"' => out.push_str(r#"\""#),
            '\r' => {}
            '\n' => out.push_str(r"\n"),
            '\t' => out.push(' '),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Emite conteúdo textual seguro sem risco de interpretar sintaxe Typst.
fn typst_text(input: &str) -> String {
    format!("#{}", typst_str(input))
}

fn decode_html_entities(input: &str) -> String {
    if !input.contains('&') {
        return input.to_string();
    }
    input
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&apos;", "'")
        .replace("&nbsp;", " ")
}

fn extract_href_attr(attrs: &str) -> Option<String> {
    let lower = attrs.to_ascii_lowercase();
    let idx = lower.find("href")?;
    let rest = attrs[idx + 4..].trim_start();
    let rest = rest.strip_prefix('=')?.trim_start();
    let raw_url = if let Some(after_q) = rest.strip_prefix('"') {
        after_q.split('"').next()?
    } else if let Some(after_q) = rest.strip_prefix('\'') {
        after_q.split('\'').next()?
    } else {
        rest.split_whitespace().next()?
    };
    let decoded = decode_html_entities(raw_url.trim());
    let low = decoded.to_ascii_lowercase();
    if low.starts_with("https://")
        || low.starts_with("http://")
        || low.starts_with("mailto:")
        || low.starts_with("tel:")
    {
        Some(decoded)
    } else {
        None
    }
}

/// Converte texto possivelmente contendo HTML inline (`<a href>`, `<strong>`, `<em>`, `<u>`)
/// em markup Typst seguro (links clicáveis, negrito, itálico), escapando todo texto comum.
fn render_inline_html(input: &str) -> String {
    if !input.contains('<') {
        return typst_text(&decode_html_entities(input));
    }

    let mut out = String::with_capacity(input.len() + 32);
    let mut stack: Vec<&'static str> = Vec::new();
    let mut cursor = 0usize;
    let bytes = input.as_bytes();

    while cursor < bytes.len() {
        if let Some(rel_lt) = input[cursor..].find('<') {
            let lt = cursor + rel_lt;
            if lt > cursor {
                let plain = decode_html_entities(&input[cursor..lt]);
                if !plain.is_empty() {
                    out.push_str(&typst_text(&plain));
                }
            }
            if let Some(rel_gt) = input[lt + 1..].find('>') {
                let gt = lt + 1 + rel_gt;
                let tag_raw = input[lt + 1..gt].trim();
                cursor = gt + 1;

                if tag_raw.is_empty() {
                    continue;
                }
                if let Some(closing) = tag_raw.strip_prefix('/') {
                    let name = closing.trim().to_ascii_lowercase();
                    let expected = match name.as_str() {
                        "a" => Some("a"),
                        "strong" | "b" => Some("strong"),
                        "em" | "i" => Some("emph"),
                        "u" => Some("u"),
                        _ => None,
                    };
                    if let Some(kind) = expected {
                        if let Some(pos) = stack.iter().rposition(|&s| s == kind) {
                            while stack.len() > pos {
                                let popped = stack.pop().unwrap();
                                match popped {
                                    "a" => out.push_str("]]#h(1.5pt)#ext_icon]"),
                                    _ => out.push(']'),
                                }
                            }
                        }
                    }
                    continue;
                }

                let self_closing = tag_raw.ends_with('/');
                let cleaned = tag_raw.trim_end_matches('/').trim();
                let mut parts = cleaned.splitn(2, |c: char| c.is_whitespace());
                let name = parts.next().unwrap_or("").to_ascii_lowercase();
                let attrs = parts.next().unwrap_or("");

                match name.as_str() {
                    "br" => out.push_str(" \\\n"),
                    "a" if !self_closing => {
                        if let Some(href) = extract_href_attr(attrs) {
                            out.push_str(&format!(
                                "#link({})[#underline(offset: 2pt, stroke: 0.65pt + link_ul)[#text(fill: link_fg, weight: \"medium\")[",
                                typst_str(&href)
                            ));
                            stack.push("a");
                        }
                    }
                    "strong" | "b" if !self_closing => {
                        out.push_str("#strong[");
                        stack.push("strong");
                    }
                    "em" | "i" if !self_closing => {
                        out.push_str("#emph[");
                        stack.push("emph");
                    }
                    "u" if !self_closing => {
                        out.push_str("#underline[");
                        stack.push("u");
                    }
                    _ => {
                        // Se não for uma tag HTML conhecida (ex.: "<seguro>"), renderiza como texto literal
                        let looks_like_html_tag = matches!(
                            name.as_str(),
                            "span" | "div" | "p" | "ul" | "ol" | "li" | "code" | "script" | "style"
                        );
                        if !looks_like_html_tag {
                            let literal = decode_html_entities(&input[lt..=gt]);
                            out.push_str(&typst_text(&literal));
                        }
                    }
                }
            } else {
                let tail = decode_html_entities(&input[lt..]);
                out.push_str(&typst_text(&tail));
                break;
            }
        } else {
            let tail = decode_html_entities(&input[cursor..]);
            if !tail.is_empty() {
                out.push_str(&typst_text(&tail));
            }
            break;
        }
    }

    while let Some(popped) = stack.pop() {
        match popped {
            "a" => out.push_str("]]#h(1.5pt)#ext_icon]"),
            _ => out.push(']'),
        }
    }

    if out.is_empty() {
        typst_text("")
    } else {
        out
    }
}

/// Divide uma lista de skills separada por vírgulas sem quebrar dentro de `(...)` ou `[...]`.
fn split_skill_items(raw: &str) -> Vec<String> {
    let mut items = Vec::new();
    let mut current = String::new();
    let mut paren_depth: i32 = 0;
    let mut bracket_depth: i32 = 0;

    for ch in raw.chars() {
        match ch {
            '(' => {
                paren_depth += 1;
                current.push(ch);
            }
            ')' => {
                paren_depth = (paren_depth - 1).max(0);
                current.push(ch);
            }
            '[' => {
                bracket_depth += 1;
                current.push(ch);
            }
            ']' => {
                bracket_depth = (bracket_depth - 1).max(0);
                current.push(ch);
            }
            ',' if paren_depth == 0 && bracket_depth == 0 => {
                let trimmed = current.trim();
                if !trimmed.is_empty() {
                    items.push(trimmed.to_string());
                }
                current.clear();
            }
            _ => current.push(ch),
        }
    }
    let trimmed = current.trim();
    if !trimmed.is_empty() {
        items.push(trimmed.to_string());
    }
    items
}

fn format_date_range(raw: Option<&str>) -> String {
    let s = raw.unwrap_or("").trim();
    if s.is_empty() {
        return String::new();
    }
    s.replace(" - ", " – ")
}

fn normalize_url(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    if trimmed.starts_with("http://")
        || trimmed.starts_with("https://")
        || trimmed.starts_with("mailto:")
        || trimmed.starts_with("tel:")
    {
        trimmed.to_string()
    } else {
        format!("https://{trimmed}")
    }
}

fn display_url(raw: &str) -> String {
    let s = raw.trim();
    let lower = s.to_ascii_lowercase();
    let stripped = if lower.starts_with("https://") {
        &s[8..]
    } else if lower.starts_with("http://") {
        &s[7..]
    } else {
        s
    };
    let stripped_lower = stripped.to_ascii_lowercase();
    let without_www = if stripped_lower.starts_with("www.") {
        &stripped[4..]
    } else {
        stripped
    };
    without_www.trim_end_matches('/').to_string()
}

/// Ícones vetoriais Lucide (licença ISC) renderizados nativamente como SVG inline no Typst.
fn lucide_icon_typst(kind: &str, color_hex: &str, height_em: &str) -> String {
    let inner = match kind {
        "email" => r#"<rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>"#,
        "phone" => r#"<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/>"#,
        "location" => r#"<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/>"#,
        "linkedin" => r#"<path d="M16 8a6 6 0 0 1 6 6v7h-4v-7a2 2 0 0 0-2-2 2 2 0 0 0-2 2v7h-4v-7a6 6 0 0 1 6-6z"/><rect width="4" height="12" x="2" y="9"/><circle cx="4" cy="4" r="2"/>"#,
        "github" => r#"<path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4"/><path d="M9 18c-4.51 2-5-2-7-2"/>"#,
        "website" => r#"<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>"#,
        "external" => r#"<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>"#,
        _ => return String::new(),
    };
    let svg = format!(
        r#"<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="{color_hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{inner}</svg>"#
    );
    format!(
        "#box(baseline: 18%)[#image(bytes({}), format: \"svg\", height: {height_em})]",
        typst_str(&svg)
    )
}

fn str_field(obj: &Value, key: &str) -> String {
    obj.get(key)
        .and_then(|v| v.as_str())
        .map(str::trim)
        .unwrap_or("")
        .to_string()
}

fn str_list(obj: &Value, key: &str) -> Vec<String> {
    obj.get(key)
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|v| v.as_str())
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

#[derive(Debug, Clone)]
struct SectionMeta {
    key: String,
    display_name: String,
    is_default: bool,
    is_visible: bool,
    order: i64,
}

fn default_section_name(key: &str, is_en: bool) -> &'static str {
    match (key, is_en) {
        ("personalInfo", true) => "Personal Info",
        ("personalInfo", false) => "Informações Pessoais",
        ("summary", true) => "Summary",
        ("summary", false) => "Resumo",
        ("workExperience", true) => "Experience",
        ("workExperience", false) => "Experiência",
        ("personalProjects", true) => "Projects",
        ("personalProjects", false) => "Projetos",
        ("education", true) => "Education",
        ("education", false) => "Formação",
        ("additional", true) => "Skills & Awards",
        ("additional", false) => "Habilidades e Prêmios",
        _ => "",
    }
}

fn is_default_english_heading(key: &str, name: &str) -> bool {
    let low = name.trim().to_ascii_lowercase();
    match key {
        "personalInfo" => low == "personal info",
        "summary" => low == "summary" || low == "professional summary",
        "workExperience" => low == "experience" || low == "work experience",
        "personalProjects" => low == "projects" || low == "personal projects",
        "education" => low == "education",
        "additional" => low == "skills & awards" || low == "skills & additional" || low == "additional",
        _ => false,
    }
}

fn resolve_sections(resume_data: &Value, is_en: bool) -> Vec<SectionMeta> {
    let mut sections: Vec<SectionMeta> = Vec::new();
    if let Some(arr) = resume_data.get("sectionMeta").and_then(|v| v.as_array()) {
        for (idx, item) in arr.iter().enumerate() {
            let key = str_field(item, "key");
            if key.is_empty() {
                continue;
            }
            let is_default = item
                .get("isDefault")
                .and_then(|v| v.as_bool())
                .unwrap_or(true);
            let raw_name = str_field(item, "displayName");
            // Localiza automaticamente nomes padrão em inglês quando o currículo está em PT-BR
            let display_name = if raw_name.is_empty()
                || (!is_en && is_default && is_default_english_heading(&key, &raw_name))
            {
                let def = default_section_name(&key, is_en);
                if def.is_empty() {
                    if raw_name.is_empty() {
                        key.replace('_', " ")
                    } else {
                        raw_name
                    }
                } else {
                    def.to_string()
                }
            } else {
                raw_name
            };
            let is_visible = item
                .get("isVisible")
                .and_then(|v| v.as_bool())
                .unwrap_or(true);
            let order = item
                .get("order")
                .and_then(|v| v.as_i64())
                .unwrap_or(idx as i64);
            sections.push(SectionMeta {
                key,
                display_name,
                is_default,
                is_visible,
                order,
            });
        }
    }

    if sections.is_empty() {
        for (idx, key) in [
            "personalInfo",
            "summary",
            "workExperience",
            "education",
            "personalProjects",
            "additional",
        ]
        .iter()
        .enumerate()
        {
            sections.push(SectionMeta {
                key: (*key).to_string(),
                display_name: default_section_name(key, is_en).to_string(),
                is_default: true,
                is_visible: true,
                order: idx as i64,
            });
        }
        if let Some(custom_map) = resume_data.get("customSections").and_then(|v| v.as_object()) {
            let mut order = sections.len() as i64;
            for key in custom_map.keys() {
                sections.push(SectionMeta {
                    key: key.clone(),
                    display_name: key.replace('_', " "),
                    is_default: false,
                    is_visible: true,
                    order,
                });
                order += 1;
            }
        }
    }

    sections.sort_by_key(|s| s.order);
    sections
}

fn render_description_rows(out: &mut String, desc: &[String], styles: Option<&Value>) {
    if desc.is_empty() {
        return;
    }
    let style_vec: Vec<&str> = styles
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .map(|v| v.as_str().unwrap_or("bullet"))
                .collect()
        })
        .unwrap_or_default();

    out.push_str("  #v(3.5pt)\n");
    for (i, line) in desc.iter().enumerate() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let is_plain = style_vec.get(i).copied() == Some("plain");
        let rendered = render_inline_html(trimmed);
        if is_plain {
            out.push_str(&format!(
                "  #block(above: 2.5pt, below: 2pt, text(weight: \"semibold\", fill: rgb(\"#1E293B\"))[{rendered}])\n"
            ));
        } else {
            out.push_str(&format!("  #bullet_row[{rendered}]\n"));
        }
    }
}

fn render_pills_or_comma(out: &mut String, items: &[String], style: &str) {
    if items.is_empty() {
        return;
    }
    if style == "pills" {
        let mut flat_pills: Vec<String> = Vec::new();
        for item in items {
            let split = split_skill_items(item);
            if split.is_empty() {
                let t = item.trim();
                if !t.is_empty() {
                    flat_pills.push(t.to_string());
                }
            } else {
                flat_pills.extend(split);
            }
        }
        for (idx, pill) in flat_pills.iter().enumerate() {
            if idx > 0 {
                out.push_str("#h(3pt)");
            }
            out.push_str(&format!(
                "#box(inset: (x: 4.5pt, y: 1.9pt), baseline: 18%, radius: 2.5pt, fill: rgb(\"#F3F4F6\"), stroke: 0.45pt + rgb(\"#D1D5DB\"))[#text(size: 0.80em, fill: rgb(\"#1F2937\"))[{}]]",
                typst_text(pill)
            ));
        }
    } else {
        out.push_str(&typst_text(&items.join(", ")));
    }
}

fn render_technical_skills(out: &mut String, skills: &[String], style: &str) {
    let mut rows: Vec<Vec<String>> = vec![Vec::new()];
    for raw in skills {
        let trimmed = raw.trim();
        if trimmed == "---" {
            if !rows.last().map(|r| r.is_empty()).unwrap_or(true) {
                rows.push(Vec::new());
            }
            continue;
        }
        if !trimmed.is_empty() {
            rows.last_mut().unwrap().push(trimmed.to_string());
        }
    }

    let pill_leading = if style == "pills" { "0.78em" } else { "0.52em" };
    let row_below = if style == "pills" { "5.5pt" } else { "3.2pt" };

    for row in rows.into_iter().filter(|r| !r.is_empty()) {
        let mut grouped: Vec<(String, Vec<String>)> = Vec::new();
        let mut group_idx: HashMap<String, usize> = HashMap::new();
        let mut ungrouped: Vec<String> = Vec::new();

        for item in &row {
            if let Some((cat, rest)) = item.split_once(':') {
                let cat_t = cat.trim();
                let rest_t = rest.trim();
                if !cat_t.is_empty() && !rest_t.is_empty() && cat_t.len() <= 42 {
                    let key = cat_t.to_lowercase();
                    if let Some(&idx) = group_idx.get(&key) {
                        grouped[idx].1.push(rest_t.to_string());
                    } else {
                        group_idx.insert(key, grouped.len());
                        grouped.push((cat_t.to_string(), vec![rest_t.to_string()]));
                    }
                    continue;
                }
            }
            ungrouped.push(item.clone());
        }

        if !grouped.is_empty() {
            for (cat, vals) in grouped {
                out.push_str(&format!(
                    "#block(width: 100%, above: 0pt, below: {row_below})[#set par(leading: {pill_leading}); #text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}] ",
                    typst_text(&format!("{cat}:"))
                ));
                render_pills_or_comma(out, &vals, style);
                out.push_str("]\n");
            }
            if !ungrouped.is_empty() {
                out.push_str(&format!(
                    "#block(width: 100%, above: 0pt, below: {row_below})[#set par(leading: {pill_leading}); "
                ));
                render_pills_or_comma(out, &ungrouped, style);
                out.push_str("]\n");
            }
        } else {
            out.push_str(&format!(
                "#block(width: 100%, above: 0pt, below: {row_below})[#set par(leading: {pill_leading}); "
            ));
            render_pills_or_comma(out, &row, style);
            out.push_str("]\n");
        }
    }
}

/// Gera o código-fonte Typst do template `swiss-single` a partir de `ResumeData` JSON.
pub fn build_swiss_single_typst(
    resume_data: &Value,
    template_settings: Option<&Value>,
    lang: &str,
) -> String {
    let is_en = lang.trim().to_lowercase().starts_with("en");
    let cfg = normalize_settings(template_settings);

    let personal = resume_data.get("personalInfo").unwrap_or(&Value::Null);
    let candidate_name = str_field(personal, "name");
    let candidate_title = str_field(personal, "title");

    let is_neutral = cfg.accent_hex == "#1F2937";
    let link_fg_hex = if is_neutral { "#0F172A" } else { cfg.accent_hex };
    let link_ul_hex = if is_neutral { "#475569" } else { cfg.accent_hex };
    let ext_icon_markup = lucide_icon_typst("external", link_fg_hex, "0.72em");

    let mut out = String::with_capacity(8192);

    out.push_str(&format!(
        r##"#let accent = rgb({accent})
#let accent_light = rgb({accent_light})
#let link_fg = rgb({link_fg})
#let link_ul = rgb({link_ul})
#let ext_icon = [{ext_icon}]
#let ink = rgb("#111827")
#let ink_muted = rgb("#475569")
#let hairline = rgb("#CBD5E1")
#let header_font = {header_font}
#let body_font = {body_font}

#set page(
  paper: "{paper}",
  margin: (
    top: {mt:.2}mm,
    bottom: {mb:.2}mm,
    left: {ml:.2}mm,
    right: {mr:.2}mm,
  ),
  header: context {{
    if counter(page).get().first() > 1 {{
      align(right)[
        #text(font: body_font, size: 7.5pt, fill: ink_muted)[{running_name} · #counter(page).display("1 / 1", both: true)]
      ]
    }}
  }},
)

#set text(
  font: body_font,
  size: {base_pt:.2}pt,
  fill: ink,
  lang: "{doc_lang}",
)

#set par(
  leading: {leading:.3}em,
  spacing: 0.45em,
  justify: false,
)

#let section_heading(title) = {{
  v({sec_gap:.2}pt, weak: true)
  block(
    width: 100%,
    sticky: true,
    above: 0pt,
    below: 5pt,
    inset: (bottom: 2.5pt),
    stroke: (bottom: 0.8pt + accent.lighten(25%)),
    text(
      font: header_font,
      size: {sec_pt:.2}pt,
      weight: "bold",
      tracking: 0.05em,
      fill: accent,
    )[#upper(title)]
  )
}}

#let bullet_row(body) = {{
  block(
    width: 100%,
    above: 0pt,
    below: {bullet_gap:.2}pt,
    inset: (left: 8pt),
    grid(
      columns: (auto, 1fr),
      column-gutter: 4.5pt,
      align(top)[#text(fill: accent, weight: "bold")[•]],
      body,
    )
  )
}}

"##,
        accent = typst_str(cfg.accent_hex),
        accent_light = typst_str(cfg.accent_light_hex),
        link_fg = typst_str(link_fg_hex),
        link_ul = typst_str(link_ul_hex),
        ext_icon = ext_icon_markup,
        header_font = cfg.header_font_stack,
        body_font = cfg.body_font_stack,
        paper = cfg.page_size,
        mt = cfg.margin_top_mm,
        mb = cfg.margin_bottom_mm,
        ml = cfg.margin_left_mm,
        mr = cfg.margin_right_mm,
        running_name = typst_text(if candidate_name.is_empty() {
            "Resume"
        } else {
            &candidate_name
        }),
        base_pt = cfg.base_font_pt,
        doc_lang = if is_en { "en" } else { "pt" },
        leading = cfg.line_leading_em,
        sec_gap = cfg.section_gap_pt,
        sec_pt = cfg.section_title_pt,
        bullet_gap = cfg.bullet_gap_pt,
    ));

    // Header (Personal Info — centralizado)
    if !candidate_name.is_empty() || !candidate_title.is_empty() {
        out.push_str("#block(width: 100%, above: 0pt, below: 6pt, inset: (bottom: 6pt), stroke: (bottom: 1.1pt + rgb(\"#0F172A\")))[\n");
        out.push_str("  #set align(center)\n");
        if !candidate_name.is_empty() {
            out.push_str(&format!(
                "  #block(above: 0pt, below: 10pt, text(font: header_font, size: {:.2}pt, weight: \"bold\", tracking: -0.015em, fill: rgb(\"#0F172A\"))[#upper[{}]])\n",
                cfg.header_font_pt,
                typst_text(&candidate_name)
            ));
        }
        if !candidate_title.is_empty() {
            out.push_str(&format!(
                "  #block(above: 0pt, below: 7pt, text(size: {:.2}pt, weight: \"semibold\", tracking: 0.04em, fill: accent)[{}])\n",
                cfg.base_font_pt * 1.12,
                typst_text(&candidate_title)
            ));
        }

        let mut contact_chunks: Vec<String> = Vec::new();
        for (key, is_link, label) in [
            ("location", false, ""),
            ("email", true, "email"),
            ("phone", true, "phone"),
            ("linkedin", true, "LinkedIn"),
            ("github", true, "GitHub"),
            ("website", true, "Website"),
        ] {
            let val = str_field(personal, key);
            if val.is_empty() {
                continue;
            }
            let icon_color = if is_link {
                link_fg_hex
            } else {
                "#64748B"
            };
            let prefix = if cfg.show_contact_icons {
                format!("{}#h(2.5pt)", lucide_icon_typst(key, icon_color, "0.92em"))
            } else {
                String::new()
            };
            if is_link {
                let href = if key == "email" {
                    format!("mailto:{val}")
                } else if key == "phone" {
                    let tel_clean: String = val
                        .chars()
                        .filter(|c| c.is_ascii_digit() || *c == '+')
                        .collect();
                    if tel_clean.is_empty() {
                        format!("tel:{val}")
                    } else {
                        format!("tel:{tel_clean}")
                    }
                } else {
                    normalize_url(&val)
                };
                let shown = if key == "email" || key == "phone" {
                    val.clone()
                } else if cfg.link_style == "chip" && !label.is_empty() {
                    label.to_string()
                } else {
                    display_url(&val)
                };
                if cfg.link_style == "chip" && key != "email" && key != "phone" {
                    let chip_icon = if cfg.show_contact_icons {
                        format!("{}#h(2.5pt)", lucide_icon_typst(key, link_fg_hex, "0.85em"))
                    } else {
                        String::new()
                    };
                    contact_chunks.push(format!(
                        "#box[#link({})[#box(inset: (x: 4.5pt, y: 1.5pt), baseline: 16%, radius: 2.5pt, fill: accent_light, stroke: 0.5pt + link_ul)[{chip_icon}#text(size: 0.86em, fill: link_fg, weight: \"semibold\")[{}]]]]",
                        typst_str(&href),
                        typst_text(&shown)
                    ));
                } else {
                    contact_chunks.push(format!(
                        "#box[{prefix}#link({})[#underline(offset: 2pt, stroke: 0.6pt + link_ul)[#text(fill: link_fg, weight: \"medium\")[{}]]]]",
                        typst_str(&href),
                        typst_text(&shown)
                    ));
                }
            } else {
                contact_chunks.push(format!(
                    "#box[{prefix}#text(fill: ink_muted)[{}]]",
                    typst_text(&val)
                ));
            }
        }

        if !contact_chunks.is_empty() {
            let contact_sep = if cfg.show_contact_icons {
                "#h(8pt)"
            } else {
                "  #text(fill: hairline)[·]  "
            };
            out.push_str("  #block(above: 0pt, below: 0pt)[#set par(leading: 0.72em); #text(size: 0.88em)[");
            out.push_str(&contact_chunks.join(contact_sep));
            out.push_str("]]\n");
        }
        out.push_str("]\n");
    }

    // Sections in order
    let sections = resolve_sections(resume_data, is_en);
    for sec in sections {
        if !sec.is_visible || sec.key == "personalInfo" {
            continue;
        }
        match sec.key.as_str() {
            "summary" => {
                let summary = str_field(resume_data, "summary");
                if !summary.is_empty() {
                    out.push_str(&format!("#section_heading({})\n", typst_str(&sec.display_name)));
                    out.push_str(&format!(
                        "#block(width: 100%, above: 0pt, below: 2pt)[#par(justify: false)[{}]]\n",
                        render_inline_html(&summary)
                    ));
                }
            }
            "workExperience" => {
                if let Some(items) = resume_data.get("workExperience").and_then(|v| v.as_array()) {
                    let full: Vec<&Value> = items
                        .iter()
                        .filter(|e| !e.get("condensed").and_then(|c| c.as_bool()).unwrap_or(false))
                        .collect();
                    let condensed: Vec<&Value> = items
                        .iter()
                        .filter(|e| e.get("condensed").and_then(|c| c.as_bool()).unwrap_or(false))
                        .collect();
                    if !full.is_empty() || !condensed.is_empty() {
                        out.push_str(&format!(
                            "#section_heading({})\n",
                            typst_str(&sec.display_name)
                        ));
                        for (idx, exp) in full.iter().enumerate() {
                            if idx > 0 {
                                out.push_str(&format!("#v({:.2}pt)\n", cfg.item_gap_pt));
                            }
                            let title = str_field(exp, "title");
                            let company = str_field(exp, "company");
                            let location = str_field(exp, "location");
                            let years = format_date_range(exp.get("years").and_then(|v| v.as_str()));
                            let desc = str_list(exp, "description");
                            let breakable = desc.len() >= 4;

                            out.push_str(&format!(
                                "#block(width: 100%, above: 0pt, below: 0pt, breakable: {breakable})[\n"
                            ));
                            out.push_str(&format!(
                                "  #block(width: 100%, above: 0pt, below: 2.8pt, grid(columns: (1fr, auto), column-gutter: 8pt, [#text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]], [#text(size: 0.88em, fill: ink_muted)[{}]]))\n",
                                typst_text(&title),
                                typst_text(&years)
                            ));
                            if !company.is_empty() || !location.is_empty() {
                                out.push_str(&format!(
                                    "  #block(width: 100%, above: 0pt, below: 0pt, grid(columns: (1fr, auto), column-gutter: 8pt, [#text(style: \"italic\", fill: ink_muted)[{}]], [#text(size: 0.88em, fill: ink_muted)[{}]]))\n",
                                    typst_text(&company),
                                    typst_text(&location)
                                ));
                            }
                            render_description_rows(&mut out, &desc, exp.get("descriptionStyles"));
                            out.push_str("]\n");
                        }

                        if !condensed.is_empty() {
                            let earlier_label = if is_en {
                                "Earlier Experience"
                            } else {
                                "Experiências Anteriores"
                            };
                            out.push_str(&format!(
                                "#v({:.2}pt)\n#block(above: 0pt, below: 2.5pt, text(size: 0.92em, weight: \"semibold\", fill: ink_muted)[{}])\n",
                                cfg.item_gap_pt,
                                typst_text(earlier_label)
                            ));
                            for exp in condensed {
                                let title = str_field(exp, "title");
                                let company = str_field(exp, "company");
                                let years =
                                    format_date_range(exp.get("years").and_then(|v| v.as_str()));
                                let left = if !title.is_empty() && !company.is_empty() {
                                    format!("{title} — {company}")
                                } else {
                                    format!("{title}{company}")
                                };
                                out.push_str(&format!(
                                    "#block(width: 100%, above: 0pt, below: 2pt, grid(columns: (1fr, auto), column-gutter: 8pt, [#text(size: 0.92em)[{}]], [#text(size: 0.86em, fill: ink_muted)[{}]]))\n",
                                    typst_text(&left),
                                    typst_text(&years)
                                ));
                            }
                        }
                    }
                }
            }
            "personalProjects" => {
                if let Some(items) = resume_data.get("personalProjects").and_then(|v| v.as_array())
                {
                    if !items.is_empty() {
                        out.push_str(&format!(
                            "#section_heading({})\n",
                            typst_str(&sec.display_name)
                        ));
                        for (idx, proj) in items.iter().enumerate() {
                            if idx > 0 {
                                out.push_str(&format!("#v({:.2}pt)\n", cfg.item_gap_pt));
                            }
                            let name = str_field(proj, "name");
                            let role = str_field(proj, "role");
                            let years =
                                format_date_range(proj.get("years").and_then(|v| v.as_str()));
                            let github = str_field(proj, "github");
                            let website = str_field(proj, "website");
                            let desc = str_list(proj, "description");
                            let breakable = desc.len() >= 4;

                            let mut title_line = format!(
                                "#text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]",
                                typst_text(&name)
                            );
                            for (link_val, link_label, icon_kind) in [
                                (&github, "GitHub", "github"),
                                (&website, "Demo", "external"),
                            ] {
                                if !link_val.is_empty() {
                                    let href = normalize_url(link_val);
                                    if cfg.link_style == "chip" {
                                        let chip_icon = lucide_icon_typst(icon_kind, link_fg_hex, "0.78em");
                                        title_line.push_str(&format!(
                                            " #h(3pt)#link({})[#box(inset: (x: 4pt, y: 1.2pt), baseline: 16%, radius: 2.5pt, fill: accent_light, stroke: 0.5pt + link_ul)[{chip_icon}#h(2pt)#text(size: 0.78em, weight: \"semibold\", fill: link_fg)[{}]]]",
                                            typst_str(&href),
                                            typst_text(link_label)
                                        ));
                                    } else {
                                        let shown_link = if cfg.link_style == "url" {
                                            display_url(link_val)
                                        } else {
                                            link_label.to_string()
                                        };
                                        let link_icon = lucide_icon_typst(icon_kind, link_fg_hex, "0.80em");
                                        title_line.push_str(&format!(
                                            " #text(fill: hairline)[·] #link({})[{link_icon}#h(2pt)#underline(offset: 2pt, stroke: 0.6pt + link_ul)[#text(size: 0.85em, fill: link_fg, weight: \"medium\")[{}]]]",
                                            typst_str(&href),
                                            typst_text(&shown_link)
                                        ));
                                    }
                                }
                            }

                            out.push_str(&format!(
                                "#block(width: 100%, above: 0pt, below: 0pt, breakable: {breakable})[\n"
                            ));
                            out.push_str(&format!(
                                "  #block(width: 100%, above: 0pt, below: 2.8pt, grid(columns: (1fr, auto), column-gutter: 8pt, [{title_line}], [#text(size: 0.88em, fill: ink_muted)[{}]]))\n",
                                typst_text(&years)
                            ));
                            if !role.is_empty() {
                                out.push_str(&format!(
                                    "  #block(width: 100%, above: 0pt, below: 0pt, text(style: \"italic\", fill: ink_muted)[{}])\n",
                                    typst_text(&role)
                                ));
                            }
                            render_description_rows(&mut out, &desc, proj.get("descriptionStyles"));
                            out.push_str("]\n");
                        }
                    }
                }
            }
            "education" => {
                if let Some(items) = resume_data.get("education").and_then(|v| v.as_array()) {
                    if !items.is_empty() {
                        out.push_str(&format!(
                            "#section_heading({})\n",
                            typst_str(&sec.display_name)
                        ));
                        for (idx, edu) in items.iter().enumerate() {
                            if idx > 0 {
                                out.push_str(&format!("#v({:.2}pt)\n", cfg.item_gap_pt));
                            }
                            let inst = str_field(edu, "institution");
                            let degree = str_field(edu, "degree");
                            let years =
                                format_date_range(edu.get("years").and_then(|v| v.as_str()));
                            let desc = str_field(edu, "description");

                            out.push_str(
                                "#block(width: 100%, above: 0pt, below: 0pt, breakable: false)[\n",
                            );
                            out.push_str(&format!(
                                "  #block(width: 100%, above: 0pt, below: 2.8pt, grid(columns: (1fr, auto), column-gutter: 8pt, [#text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]], [#text(size: 0.88em, fill: ink_muted)[{}]]))\n",
                                typst_text(&inst),
                                typst_text(&years)
                            ));
                            if !degree.is_empty() {
                                out.push_str(&format!(
                                    "  #block(width: 100%, above: 0pt, below: 2.5pt, text(style: \"italic\", fill: ink_muted)[{}])\n",
                                    typst_text(&degree)
                                ));
                            }
                            if !desc.is_empty() {
                                out.push_str(&format!(
                                    "  #block(width: 100%, above: 0pt, below: 0pt, text(size: 0.94em)[{}])\n",
                                    render_inline_html(&desc)
                                ));
                            }
                            out.push_str("]\n");
                        }
                    }
                }
            }
            "additional" => {
                if let Some(add) = resume_data.get("additional") {
                    let skills = str_list(add, "technicalSkills");
                    let languages = str_list(add, "languages");
                    let certs = str_list(add, "certificationsTraining");
                    let awards = str_list(add, "awards");
                    if !skills.is_empty()
                        || !languages.is_empty()
                        || !certs.is_empty()
                        || !awards.is_empty()
                    {
                        out.push_str(&format!(
                            "#section_heading({})\n",
                            typst_str(&sec.display_name)
                        ));
                        if !skills.is_empty() {
                            render_technical_skills(&mut out, &skills, &cfg.list_skills);
                        }
                        if !languages.is_empty() {
                            let lbl = if is_en { "Languages:" } else { "Idiomas:" };
                            let leading = if cfg.list_languages == "pills" { "0.78em" } else { "0.52em" };
                            let below = if cfg.list_languages == "pills" { "5.5pt" } else { "3.2pt" };
                            out.push_str(&format!(
                                "#block(width: 100%, above: 2pt, below: {below})[#set par(leading: {leading}); #text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}] ",
                                typst_text(lbl)
                            ));
                            render_pills_or_comma(&mut out, &languages, &cfg.list_languages);
                            out.push_str("]\n");
                        }
                        if !certs.is_empty() {
                            let lbl = if is_en {
                                "Certifications:"
                            } else {
                                "Certificações:"
                            };
                            let leading = if cfg.list_certifications == "pills" { "0.78em" } else { "0.52em" };
                            let below = if cfg.list_certifications == "pills" { "5.5pt" } else { "3.2pt" };
                            out.push_str(&format!(
                                "#block(width: 100%, above: 2pt, below: {below})[#set par(leading: {leading}); #text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}] ",
                                typst_text(lbl)
                            ));
                            render_pills_or_comma(&mut out, &certs, &cfg.list_certifications);
                            out.push_str("]\n");
                        }
                        if !awards.is_empty() {
                            let lbl = if is_en { "Awards:" } else { "Prêmios:" };
                            let leading = if cfg.list_awards == "pills" { "0.78em" } else { "0.52em" };
                            let below = if cfg.list_awards == "pills" { "5.5pt" } else { "3.2pt" };
                            out.push_str(&format!(
                                "#block(width: 100%, above: 2pt, below: {below})[#set par(leading: {leading}); #text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}] ",
                                typst_text(lbl)
                            ));
                            render_pills_or_comma(&mut out, &awards, &cfg.list_awards);
                            out.push_str("]\n");
                        }
                    }
                }
            }
            custom_key => {
                if !sec.is_default {
                    if let Some(cs) = resume_data
                        .get("customSections")
                        .and_then(|m| m.get(custom_key))
                    {
                        let stype = str_field(cs, "sectionType");
                        match stype.as_str() {
                            "text" => {
                                let txt = str_field(cs, "text");
                                if !txt.is_empty() {
                                    out.push_str(&format!(
                                        "#section_heading({})\n#block(width: 100%, above: 0pt, below: 2pt)[{}]\n",
                                        typst_str(&sec.display_name),
                                        render_inline_html(&txt)
                                    ));
                                }
                            }
                            "stringList" => {
                                let items = str_list(cs, "strings");
                                if !items.is_empty() {
                                    out.push_str(&format!(
                                        "#section_heading({})\n#block(width: 100%, above: 0pt, below: 2pt)[",
                                        typst_str(&sec.display_name)
                                    ));
                                    render_pills_or_comma(&mut out, &items, "comma");
                                    out.push_str("]\n");
                                }
                            }
                            "itemList" => {
                                if let Some(items) = cs.get("items").and_then(|v| v.as_array()) {
                                    if !items.is_empty() {
                                        out.push_str(&format!(
                                            "#section_heading({})\n",
                                            typst_str(&sec.display_name)
                                        ));
                                        for (idx, it) in items.iter().enumerate() {
                                            if idx > 0 {
                                                out.push_str(&format!(
                                                    "#v({:.2}pt)\n",
                                                    cfg.item_gap_pt
                                                ));
                                            }
                                            let t = str_field(it, "title");
                                            let sub = str_field(it, "subtitle");
                                            let loc = str_field(it, "location");
                                            let yrs = format_date_range(
                                                it.get("years").and_then(|v| v.as_str()),
                                            );
                                            let desc = str_list(it, "description");
                                            out.push_str("#block(width: 100%, above: 0pt, below: 0pt, breakable: false)[\n");
                                            out.push_str(&format!(
                                                "  #block(width: 100%, above: 0pt, below: 1.5pt, grid(columns: (1fr, auto), column-gutter: 8pt, [#text(weight: \"bold\")[{}]], [#text(size: 0.88em, fill: ink_muted)[{}]]))\n",
                                                typst_text(&t),
                                                typst_text(&yrs)
                                            ));
                                            if !sub.is_empty() || !loc.is_empty() {
                                                out.push_str(&format!(
                                                    "  #block(width: 100%, above: 0pt, below: 0pt, grid(columns: (1fr, auto), column-gutter: 8pt, [#text(style: \"italic\", fill: ink_muted)[{}]], [#text(size: 0.88em, fill: ink_muted)[{}]]))\n",
                                                    typst_text(&sub),
                                                    typst_text(&loc)
                                                ));
                                            }
                                            render_description_rows(
                                                &mut out,
                                                &desc,
                                                it.get("descriptionStyles"),
                                            );
                                            out.push_str("]\n");
                                        }
                                    }
                                }
                            }
                            _ => {}
                        }
                    }
                }
            }
        }
    }

    out
}

/// Gera o código-fonte Typst para uma Cover Letter editorial no mesmo sistema visual.
pub fn build_cover_letter_typst(
    cover_letter: &str,
    personal_info: Option<&Value>,
    job_title: Option<&str>,
    company: Option<&str>,
    template_settings: Option<&Value>,
    lang: &str,
) -> String {
    let is_en = lang.trim().to_lowercase().starts_with("en");
    let cfg = normalize_settings(template_settings);
    let pi = personal_info.unwrap_or(&Value::Null);
    let name = str_field(pi, "name");
    let title = str_field(pi, "title");

    let mut contacts: Vec<String> = Vec::new();
    for key in ["email", "phone", "location", "linkedin", "github", "website"] {
        let val = str_field(pi, key);
        if !val.is_empty() {
            contacts.push(val);
        }
    }

    let mut out = String::with_capacity(4096);
    out.push_str(&format!(
        r##"#let accent = rgb({accent})
#let ink = rgb("#111827")
#let ink_muted = rgb("#475569")
#let header_font = {header_font}
#let body_font = {body_font}

#set page(
  paper: "{paper}",
  margin: (top: 18mm, bottom: 18mm, left: 18mm, right: 18mm),
)
#set text(
  font: body_font,
  size: 10.5pt,
  fill: ink,
  lang: "{doc_lang}",
)
#set par(leading: 0.65em, spacing: 1.0em, justify: false)

"##,
        accent = typst_str(cfg.accent_hex),
        header_font = cfg.header_font_stack,
        body_font = cfg.body_font_stack,
        paper = cfg.page_size,
        doc_lang = if is_en { "en" } else { "pt" },
    ));

    if !name.is_empty() || !contacts.is_empty() {
        out.push_str("#block(width: 100%, above: 0pt, below: 14pt, inset: (bottom: 7pt), stroke: (bottom: 1.3pt + accent))[\n");
        if !name.is_empty() {
            out.push_str(&format!(
                "  #block(above: 0pt, below: 2pt, text(font: header_font, size: 19pt, weight: \"bold\", fill: rgb(\"#0F172A\"))[{}])\n",
                typst_text(&name)
            ));
        }
        if !title.is_empty() {
            out.push_str(&format!(
                "  #block(above: 0pt, below: 5pt, text(size: 10.5pt, weight: \"semibold\", fill: accent)[{}])\n",
                typst_text(&title)
            ));
        }
        if !contacts.is_empty() {
            out.push_str(&format!(
                "  #block(above: 0pt, below: 0pt, text(size: 8.5pt, fill: ink_muted)[{}])\n",
                typst_text(&contacts.join(" · "))
            ));
        }
        out.push_str("]\n");
    }

    let ref_parts: Vec<&str> = [job_title.unwrap_or("").trim(), company.unwrap_or("").trim()]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect();
    if !ref_parts.is_empty() {
        out.push_str(&format!(
            "#block(below: 12pt)[#text(size: 8.8pt, weight: \"semibold\", tracking: 0.04em, fill: ink_muted)[#upper({})]]\n",
            typst_str(&ref_parts.join(" · "))
        ));
    }

    for para in cover_letter.replace("\r\n", "\n").split("\n\n") {
        let trimmed = para.trim();
        if trimmed.is_empty() {
            continue;
        }
        let lines: Vec<String> = trimmed
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty())
            .map(typst_text)
            .collect();
        if !lines.is_empty() {
            out.push_str(&format!("#par[{}]\n", lines.join(" \\\n")));
        }
    }

    out
}

pub fn render_resume_pdf_bytes(
    resume_data: &Value,
    template_settings: Option<&Value>,
    lang: &str,
) -> Result<(Vec<u8>, u128), String> {
    let started = Instant::now();
    let markup = build_swiss_single_typst(resume_data, template_settings, lang);
    let bytes = compile_typst_to_pdf(markup)?;
    Ok((bytes, started.elapsed().as_millis()))
}

pub fn render_cover_letter_pdf_bytes(
    cover_letter: &str,
    personal_info: Option<&Value>,
    job_title: Option<&str>,
    company: Option<&str>,
    template_settings: Option<&Value>,
    lang: &str,
) -> Result<(Vec<u8>, u128), String> {
    let started = Instant::now();
    let markup = build_cover_letter_typst(
        cover_letter,
        personal_info,
        job_title,
        company,
        template_settings,
        lang,
    );
    let bytes = compile_typst_to_pdf(markup)?;
    Ok((bytes, started.elapsed().as_millis()))
}

// ---------------------------------------------------------------------------
// Comandos Tauri IPC
// ---------------------------------------------------------------------------

#[tauri::command]
pub fn typst_pdf_status() -> TypstPdfStatus {
    engine_status()
}

#[tauri::command]
pub async fn render_resume_pdf_typst(
    resume_data: Value,
    template_settings: Option<Value>,
    lang: Option<String>,
) -> Result<tauri::ipc::Response, String> {
    let effective_lang = lang.unwrap_or_else(|| "pt".to_string());
    let bytes = tauri::async_runtime::spawn_blocking(move || {
        render_resume_pdf_bytes(&resume_data, template_settings.as_ref(), &effective_lang)
            .map(|(pdf, _ms)| pdf)
    })
    .await
    .map_err(|e| format!("Falha na thread de compilação Typst: {e}"))??;

    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
pub async fn render_cover_letter_pdf_typst(
    cover_letter: String,
    personal_info: Option<Value>,
    job_title: Option<String>,
    company: Option<String>,
    template_settings: Option<Value>,
    lang: Option<String>,
) -> Result<tauri::ipc::Response, String> {
    let effective_lang = lang.unwrap_or_else(|| "pt".to_string());
    let bytes = tauri::async_runtime::spawn_blocking(move || {
        render_cover_letter_pdf_bytes(
            &cover_letter,
            personal_info.as_ref(),
            job_title.as_deref(),
            company.as_deref(),
            template_settings.as_ref(),
            &effective_lang,
        )
        .map(|(pdf, _ms)| pdf)
    })
    .await
    .map_err(|e| format!("Falha na thread de compilação Typst: {e}"))??;

    Ok(tauri::ipc::Response::new(bytes))
}

fn sanitize_pdf_filename(raw: &str) -> String {
    let trimmed = raw.trim();
    let cleaned: String = trimmed
        .chars()
        .map(|ch| match ch {
            '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|' | '\0' => '_',
            c if c.is_control() => '_',
            c => c,
        })
        .collect();
    let mut base = cleaned.trim_matches(|c: char| c == '.' || c.is_whitespace()).to_string();
    if base.is_empty() {
        base = "curriculo".to_string();
    }
    if !base.to_lowercase().ends_with(".pdf") {
        base.push_str(".pdf");
    }
    base
}

fn resolve_unique_path(dir: &std::path::Path, filename: &str) -> std::path::PathBuf {
    let candidate = dir.join(filename);
    if !candidate.exists() {
        return candidate;
    }
    let stem = filename
        .strip_suffix(".pdf")
        .or_else(|| filename.strip_suffix(".PDF"))
        .unwrap_or(filename);
    for idx in 1..=999 {
        let next = dir.join(format!("{stem} ({idx}).pdf"));
        if !next.exists() {
            return next;
        }
    }
    dir.join(format!("{stem}.pdf"))
}

/// Salva bytes PDF diretamente na pasta Downloads do usuário (contornando bloqueios de
/// `<a download>` no WebKitGTK/Tauri) e retorna o caminho completo do arquivo gravado.
#[tauri::command]
pub fn save_pdf_to_downloads(
    app: tauri::AppHandle,
    filename: String,
    bytes: Vec<u8>,
) -> Result<String, String> {
    use tauri::Manager;

    if bytes.is_empty() {
        return Err("Nenhum conteúdo PDF disponível para salvar.".to_string());
    }

    let downloads_dir = app
        .path()
        .download_dir()
        .or_else(|_| app.path().home_dir().map(|h| h.join("Downloads")))
        .map_err(|e| format!("Não foi possível localizar a pasta Downloads: {e}"))?;

    std::fs::create_dir_all(&downloads_dir)
        .map_err(|e| format!("Não foi possível acessar a pasta Downloads: {e}"))?;

    let safe_name = sanitize_pdf_filename(&filename);
    let target = resolve_unique_path(&downloads_dir, &safe_name);

    std::fs::write(&target, &bytes)
        .map_err(|e| format!("Falha ao gravar PDF em {}: {e}", target.display()))?;

    Ok(target.to_string_lossy().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn sample_resume() -> Value {
        json!({
            "personalInfo": {
                "name": "Marina Costa",
                "title": "Engenheira Backend Python & C# / $pecial",
                "email": "marina@devmail.org",
                "phone": "+55 11 97777-6666",
                "location": "Campinas, SP",
                "linkedin": "linkedin.com/in/marinacosta",
                "github": "github.com/marinacosta"
            },
            "summary": "Engenheira com 4+ anos em Python, FastAPI, PostgreSQL e sistemas distribuídos (100% <seguro> #typst @test *bold* _italic_ [x]).",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Engenheira Backend Pleno",
                    "company": "NuvemPay",
                    "location": "Remoto",
                    "years": "Jan 2023 - Presente",
                    "description": [
                        "Arquitetura & Performance",
                        "Reduziu latência p95 em 35% com <strong>FastAPI</strong> e PostgreSQL.",
                        "Links: <a target=\"_blank\" rel=\"noopener noreferrer\" href=\"https://github.com/example/repo\">Repositório</a> | <a href=\"https://example.com/report.pdf\">Relatório</a>"
                    ],
                    "descriptionStyles": ["plain", "bullet", "bullet"]
                },
                {
                    "id": 2,
                    "title": "Desenvolvedora Jr",
                    "company": "SoftLab",
                    "years": "2020 - 2022",
                    "condensed": true,
                    "description": []
                }
            ],
            "personalProjects": [
                {
                    "id": 1,
                    "name": "LedgerGuard",
                    "role": "Criadora",
                    "years": "2024",
                    "github": "github.com/marinacosta/ledgerguard",
                    "description": ["CLI de auditoria financeira em Python + SQLite."]
                }
            ],
            "education": [
                {
                    "id": 1,
                    "institution": "UNICAMP",
                    "degree": "Bacharelado em Ciência da Computação",
                    "years": "2018 - 2022",
                    "description": "Ênfase em sistemas distribuídos"
                }
            ],
            "additional": {
                "technicalSkills": [
                    "Backend: Python (CLI, Async), FastAPI, Rust",
                    "Dados: PostgreSQL (JSONB), Redis",
                    "---",
                    "Docker",
                    "Linux"
                ],
                "languages": ["Português (Nativo)", "Inglês (Avançado)"],
                "certificationsTraining": ["AWS Cloud Practitioner"],
                "awards": ["Destaque Engenharia 2024"]
            },
            "sectionMeta": [
                {"id": "personalInfo", "key": "personalInfo", "displayName": "Personal Info", "isDefault": true, "isVisible": true, "order": 0},
                {"id": "summary", "key": "summary", "displayName": "Summary", "isDefault": true, "isVisible": true, "order": 1},
                {"id": "workExperience", "key": "workExperience", "displayName": "Experience", "isDefault": true, "isVisible": true, "order": 2},
                {"id": "education", "key": "education", "displayName": "Education", "isDefault": true, "isVisible": true, "order": 3},
                {"id": "personalProjects", "key": "personalProjects", "displayName": "Projects", "isDefault": true, "isVisible": true, "order": 4},
                {"id": "additional", "key": "additional", "displayName": "Skills & Awards", "isDefault": true, "isVisible": true, "order": 5}
            ],
            "customSections": {
                "publicacoes": {
                    "sectionType": "text",
                    "text": "Artigo sobre filas idempotentes em sistemas de pagamento."
                }
            }
        })
    }

    #[test]
    fn inline_html_converts_anchors_and_formatting_safely() {
        let rendered = render_inline_html(
            "Links: <a target=\"_blank\" href=\"https://github.com/a/b\">Repo</a> &amp; <strong>FastAPI</strong> (<seguro>)",
        );
        assert!(rendered.contains("#link(\"https://github.com/a/b\")"));
        assert!(rendered.contains("#strong["));
        assert!(!rendered.contains("<a "));
        assert!(rendered.contains("<seguro>"));
    }

    #[test]
    fn split_skill_items_respects_parentheses() {
        let parts = split_skill_items("Python (CLI, Async), HTTP/1.1 (REST, JSON), Docker");
        assert_eq!(
            parts,
            vec!["Python (CLI, Async)", "HTTP/1.1 (REST, JSON)", "Docker"]
        );
    }

    #[test]
    fn renders_valid_swiss_single_pdf_and_distinct_presets() {
        let resume = sample_resume();
        let compact = json!({
            "pageSize": "A4",
            "margins": { "top": 8, "bottom": 8, "left": 8, "right": 8 },
            "compactMode": true,
            "accentColor": "blue",
            "linkStyle": "chip",
            "listStyle": {
                "skills": "comma",
                "languages": "comma",
                "certifications": "pills",
                "awards": "pills"
            }
        });
        let modern = json!({
            "pageSize": "A4",
            "margins": { "top": 10, "bottom": 10, "left": 10, "right": 10 },
            "compactMode": false,
            "fontSize": { "base": 2, "headerScale": 3, "headerFont": "sans-serif", "bodyFont": "sans-serif" },
            "accentColor": "green",
            "linkStyle": "url",
            "listStyle": {
                "skills": "pills",
                "languages": "comma",
                "certifications": "pills",
                "awards": "pills"
            }
        });

        let pt_markup = build_swiss_single_typst(&resume, Some(&compact), "pt");
        assert!(pt_markup.contains("Resumo"), "PT-BR should localize default Summary heading");
        assert!(pt_markup.contains("Experiência"), "PT-BR should localize default Experience heading");
        assert!(!pt_markup.contains("<a target="), "Raw anchor HTML must never leak into Typst");

        let (pdf_compact, _) = render_resume_pdf_bytes(&resume, Some(&compact), "pt")
            .expect("compact Typst resume render failed");
        let (pdf_modern, warm_ms) = render_resume_pdf_bytes(&resume, Some(&modern), "pt")
            .expect("modern Typst resume render failed");
        assert!(pdf_compact.starts_with(b"%PDF-"));
        assert!(pdf_modern.starts_with(b"%PDF-"));
        assert_ne!(pdf_compact, pdf_modern, "Different presets must yield distinct PDFs");
        assert!(warm_ms < 1000, "expected fast warm render, got {warm_ms}ms");
    }

    #[test]
    fn renders_cover_letter_pdf_valid() {
        let resume = sample_resume();
        let (pdf, _ms) = render_cover_letter_pdf_bytes(
            "Olá equipe FinScale,\n\nA evolução da plataforma chamou minha atenção (#1 prioridade).\n\nAtenciosamente,\nMarina Costa",
            resume.get("personalInfo"),
            Some("Engenheira Backend Python"),
            Some("FinScale"),
            None,
            "pt",
        )
        .expect("Typst cover letter render failed");
        assert!(pdf.starts_with(b"%PDF-"));
        assert!(pdf.len() > 1500);
    }

    #[test]
    fn supports_neutral_accent_centered_header_and_safe_filenames() {
        let resume = sample_resume();
        let markup = build_swiss_single_typst(&resume, None, "pt");
        assert!(markup.contains("#set align(center)"));
        assert!(markup.contains("#upper[#\"Marina Costa\"]"), "Name should render in full caps");
        assert!(markup.contains("#link(\"mailto:marina@devmail.org\")"), "Email should render as mailto link");
        assert!(markup.contains("#link(\"tel:+5511977776666\")"), "Phone should render as tel link");
        assert!(markup.contains("inset: (left: 8pt)"), "Bullets should have compact left indent");
        assert!(markup.contains("column-gutter: 4.5pt"), "Bullet marker should sit close to text");
        assert!(markup.contains("#1F2937"), "Default accent should be neutral");
        assert!(markup.contains("#E5E7EB"));
        assert!(markup.contains("format: \"svg\""), "Contact icons should use vector Lucide SVGs");
        assert!(markup.contains("#F3F4F6"), "Default skills/languages should render as pills");

        let (pdf, _) = render_resume_pdf_bytes(&resume, None, "pt")
            .expect("default neutral Typst resume render failed");
        assert!(pdf.starts_with(b"%PDF-"));

        assert_eq!(display_url("https://www.github.com/shh4und/cend/"), "github.com/shh4und/cend");
        assert_eq!(display_url("HTTPS://WWW.Example.com/demo"), "Example.com/demo");
        assert_eq!(sanitize_pdf_filename("Alexander_CV"), "Alexander_CV.pdf");
        assert_eq!(sanitize_pdf_filename("../foo/bar:1.pdf"), "_foo_bar_1.pdf");
        assert_eq!(sanitize_pdf_filename("   "), "curriculo.pdf");
    }
}
