//! Motor nativo de renderização instantânea de PDFs via Typst (Rust embutido no Tauri).
//!
//! Gera PDFs no layout editorial `swiss-single` (currículos) e cartas de apresentação
//! sem abrir Chromium headless, reutilizando o `FontStore` em memória (`OnceLock`)
//! para compilações quentes em ~15-50ms.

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
    let document = warned.output.map_err(|errors| {
        let msgs: Vec<String> = errors
            .iter()
            .map(|e| e.message.to_string())
            .collect();
        format!("Erro ao compilar Typst: {}", msgs.join("; "))
    })?;

    typst_pdf::pdf(&document, &PdfOptions::default()).map_err(|errors| {
        let msgs: Vec<String> = errors
            .iter()
            .map(|e| e.message.to_string())
            .collect();
        format!("Erro ao exportar PDF Typst: {}", msgs.join("; "))
    })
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
    line_leading_em: f64,
    base_font_pt: f64,
    header_font_pt: f64,
    section_title_pt: f64,
    header_font_stack: &'static str,
    body_font_stack: &'static str,
    accent_hex: &'static str,
    accent_light_hex: &'static str,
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
    let margin_top_mm = clamp_i64(get_i64(margins, "top", 8), 5, 25) as f64;
    let margin_bottom_mm = clamp_i64(get_i64(margins, "bottom", 8), 5, 25) as f64;
    let margin_left_mm = clamp_i64(get_i64(margins, "left", 8), 5, 25) as f64;
    let margin_right_mm = clamp_i64(get_i64(margins, "right", 8), 5, 25) as f64;

    let compact = get_bool(raw, "compactMode", true);
    let spacing = raw.and_then(|v| v.get("spacing"));
    let section_lvl = clamp_i64(get_i64(spacing, "section", 3), 1, 5);
    let item_lvl = clamp_i64(get_i64(spacing, "item", 2), 1, 5);
    let lh_lvl = clamp_i64(get_i64(spacing, "lineHeight", 3), 1, 5);

    let section_rem = match section_lvl {
        1 => 0.375,
        2 => 0.625,
        3 => 1.0,
        4 => 1.25,
        _ => 1.5,
    };
    let item_rem = match item_lvl {
        1 => 0.125,
        2 => 0.25,
        3 => 0.5,
        4 => 0.75,
        _ => 1.0,
    };
    let base_lh = match lh_lvl {
        1 => 1.15,
        2 => 1.25,
        3 => 1.35,
        4 => 1.45,
        _ => 1.55,
    };

    let mult: f64 = if compact { 0.6 } else { 1.0 };
    let lh_mult: f64 = if compact { 0.92 } else { 1.0 };
    // Typst `leading` é o espaço extra entre linhas (aprox. line-height - 0.85em)
    let effective_lh: f64 = base_lh * lh_mult;
    let line_leading_em = (effective_lh - 0.82_f64).clamp(0.32, 0.95);

    let font_cfg = raw.and_then(|v| v.get("fontSize"));
    let base_lvl = clamp_i64(get_i64(font_cfg, "base", 2), 1, 5);
    let header_scale_lvl = clamp_i64(get_i64(font_cfg, "headerScale", 3), 1, 5);
    let base_px = match base_lvl {
        1 => 11.0,
        2 => 12.0,
        3 => 14.0,
        4 => 15.0,
        _ => 16.0,
    };
    // 1px @ 96dpi = 0.75pt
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
        2 => 1.1,
        3 => 1.2,
        4 => 1.3,
        _ => 1.4,
    };

    let header_font = get_str(font_cfg, "headerFont", "serif");
    let body_font = get_str(font_cfg, "bodyFont", "sans-serif");

    let accent = get_str(raw, "accentColor", "blue").to_lowercase();
    let (accent_hex, accent_light_hex) = match accent.as_str() {
        "green" => ("#15803D", "#DCFCE7"),
        "orange" => ("#EA580C", "#FED7AA"),
        "red" => ("#DC2626", "#FEE2E2"),
        _ => ("#1D4ED8", "#DBEAFE"),
    };

    let link_style = get_str(raw, "linkStyle", "chip").to_lowercase();
    let list_style = raw.and_then(|v| v.get("listStyle"));
    let list_skills = get_str(list_style, "skills", "comma").to_lowercase();
    let list_languages = get_str(list_style, "languages", "comma").to_lowercase();
    let list_certifications = get_str(list_style, "certifications", "pills").to_lowercase();
    let list_awards = get_str(list_style, "awards", "pills").to_lowercase();

    NormalizedSettings {
        page_size,
        margin_top_mm,
        margin_bottom_mm,
        margin_left_mm,
        margin_right_mm,
        section_gap_pt: section_rem * 12.0 * mult,
        item_gap_pt: item_rem * 12.0 * mult,
        line_leading_em,
        base_font_pt,
        header_font_pt: base_font_pt * header_scale,
        section_title_pt: base_font_pt * section_scale * 0.92,
        header_font_stack: font_stack_for(header_font),
        body_font_stack: font_stack_for(body_font),
        accent_hex,
        accent_light_hex,
        link_style,
        list_skills,
        list_languages,
        list_certifications,
        list_awards,
    }
}

// ---------------------------------------------------------------------------
// Escaping seguro de texto e strings Typst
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

/// Emite conteúdo textual seguro via `#text("...")` sem risco de interpretar sintaxe Typst.
fn typst_text(input: &str) -> String {
    format!("#{}", typst_str(input))
}

fn format_date_range(raw: Option<&str>) -> String {
    let s = raw.unwrap_or("").trim();
    if s.is_empty() {
        return String::new();
    }
    // Normaliza hífens simples cercados por espaço ou entre anos para en-dash
    s.replace(" - ", " – ")
}

fn normalize_url(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    if trimmed.starts_with("http://") || trimmed.starts_with("https://") || trimmed.starts_with("mailto:") {
        trimmed.to_string()
    } else {
        format!("https://{trimmed}")
    }
}

fn display_url(raw: &str) -> String {
    let s = raw.trim();
    s.strip_prefix("https://")
        .or_else(|| s.strip_prefix("http://"))
        .unwrap_or(s)
        .trim_end_matches('/')
        .to_string()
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
        ("personalInfo", false) => "Dados Pessoais",
        ("summary", true) => "Summary",
        ("summary", false) => "Resumo",
        ("workExperience", true) => "Experience",
        ("workExperience", false) => "Experiência",
        ("personalProjects", true) => "Projects",
        ("personalProjects", false) => "Projetos",
        ("education", true) => "Education",
        ("education", false) => "Formação",
        ("additional", true) => "Skills & Additional",
        ("additional", false) => "Habilidades e Adicionais",
        _ => "",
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
            let raw_name = str_field(item, "displayName");
            let display_name = if raw_name.is_empty() {
                let def = default_section_name(&key, is_en);
                if def.is_empty() {
                    key.replace('_', " ")
                } else {
                    def.to_string()
                }
            } else {
                raw_name
            };
            let is_default = item
                .get("isDefault")
                .and_then(|v| v.as_bool())
                .unwrap_or(true);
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
            "personalProjects",
            "education",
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

    out.push_str("#v(2pt)\n");
    for (i, line) in desc.iter().enumerate() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let is_plain = style_vec.get(i).copied() == Some("plain");
        if is_plain {
            out.push_str(&format!(
                "#block(above: 2.5pt, below: 1.5pt, text(weight: \"semibold\", fill: rgb(\"#1E293B\"))[{}])\n",
                typst_text(trimmed)
            ));
        } else {
            out.push_str(&format!(
                "#grid(columns: (8pt, 1fr), column-gutter: 3pt, align(top)[#text(fill: accent)[•]], [{}])\n#v(1.2pt)\n",
                typst_text(trimmed)
            ));
        }
    }
}

fn render_pills_or_comma(out: &mut String, items: &[String], style: &str) {
    if items.is_empty() {
        return;
    }
    if style == "pills" {
        for (idx, item) in items.iter().enumerate() {
            if idx > 0 {
                out.push_str("#h(3.5pt)");
            }
            out.push_str(&format!(
                "#box(inset: (x: 5pt, y: 1.8pt), radius: 2pt, fill: accent_light, stroke: 0.4pt + accent.lighten(40%))[#text(size: 0.88em, fill: rgb(\"#0F172A\"))[{}]]",
                typst_text(item)
            ));
        }
        out.push('\n');
    } else {
        out.push_str(&format!("{}\n", typst_text(&items.join(", "))));
    }
}

fn render_technical_skills(out: &mut String, skills: &[String], style: &str) {
    // Suporta separador "---" (quebra de linha explícita) e agrupamento "Categoria: A, B"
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

    for row in rows.into_iter().filter(|r| !r.is_empty()) {
        // Verifica se a linha tem itens no formato "Categoria: valor"
        let mut grouped: Vec<(String, Vec<String>)> = Vec::new();
        let mut group_idx: HashMap<String, usize> = HashMap::new();
        let mut ungrouped: Vec<String> = Vec::new();

        for item in &row {
            if let Some((cat, rest)) = item.split_once(':') {
                let cat_t = cat.trim();
                let rest_t = rest.trim();
                if !cat_t.is_empty() && !rest_t.is_empty() && cat_t.len() <= 36 {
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
                out.push_str("#block(above: 1.5pt, below: 2pt)[");
                out.push_str(&format!(
                    "#text(weight: \"semibold\", fill: rgb(\"#0F172A\"))[{}] ",
                    typst_text(&format!("{cat}:"))
                ));
                render_pills_or_comma(out, &vals, style);
                out.push_str("]\n");
            }
            if !ungrouped.is_empty() {
                out.push_str("#block(above: 1.5pt, below: 2pt)[");
                render_pills_or_comma(out, &ungrouped, style);
                out.push_str("]\n");
            }
        } else {
            out.push_str("#block(above: 1.5pt, below: 2.5pt)[");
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

    let mut out = String::with_capacity(8192);

    // Preamble & tokens
    out.push_str(&format!(
        r##"#let accent = rgb({accent})
#let accent_light = rgb({accent_light})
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
  v({sec_gap:.2}pt)
  block(
    width: 100%,
    below: 4pt,
    breakable: false,
    [
      #text(
        font: header_font,
        size: {sec_pt:.2}pt,
        weight: "bold",
        tracking: 0.05em,
        fill: accent,
      )[#upper(title)]
      #v(-4pt)
      #line(length: 100%, stroke: 0.75pt + accent.lighten(35%))
    ]
  )
}}

"##,
        accent = typst_str(cfg.accent_hex),
        accent_light = typst_str(cfg.accent_light_hex),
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
    ));

    // Header (Personal Info)
    if !candidate_name.is_empty() || !candidate_title.is_empty() {
        out.push_str("#block(width: 100%, below: 4pt)[\n");
        if !candidate_name.is_empty() {
            out.push_str(&format!(
                "  #text(font: header_font, size: {:.2}pt, weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]\n",
                cfg.header_font_pt,
                typst_text(&candidate_name)
            ));
        }
        if !candidate_title.is_empty() {
            out.push_str(&format!(
                "  #v(1.5pt)\n  #text(size: {:.2}pt, weight: \"semibold\", fill: accent)[{}]\n",
                cfg.base_font_pt * 1.12,
                typst_text(&candidate_title)
            ));
        }

        // Contacts row
        let mut contact_chunks: Vec<String> = Vec::new();
        for (key, is_link, label) in [
            ("location", false, ""),
            ("email", true, "email"),
            ("phone", false, ""),
            ("linkedin", true, "LinkedIn"),
            ("github", true, "GitHub"),
            ("website", true, "Website"),
        ] {
            let val = str_field(personal, key);
            if val.is_empty() {
                continue;
            }
            if is_link {
                let href = if key == "email" {
                    format!("mailto:{val}")
                } else {
                    normalize_url(&val)
                };
                let shown = if key == "email" {
                    val.clone()
                } else if cfg.link_style == "chip" && !label.is_empty() {
                    label.to_string()
                } else {
                    display_url(&val)
                };
                if cfg.link_style == "chip" && key != "email" {
                    contact_chunks.push(format!(
                        "#link({})[#box(inset: (x: 4.5pt, y: 1.2pt), radius: 2pt, fill: accent_light)[#text(size: 0.88em, fill: accent, weight: \"medium\")[{}]]]",
                        typst_str(&href),
                        typst_text(&shown)
                    ));
                } else {
                    contact_chunks.push(format!(
                        "#link({})[#text(fill: {})[{}]]",
                        typst_str(&href),
                        if cfg.link_style == "text" { "ink_muted" } else { "accent" },
                        typst_text(&shown)
                    ));
                }
            } else {
                contact_chunks.push(format!(
                    "#text(fill: ink_muted)[{}]",
                    typst_text(&val)
                ));
            }
        }

        if !contact_chunks.is_empty() {
            out.push_str("  #v(3pt)\n  #text(size: 0.88em)[");
            out.push_str(&contact_chunks.join(" #text(fill: hairline)[·] "));
            out.push_str("]\n");
        }
        out.push_str("  #v(3pt)\n  #line(length: 100%, stroke: 1.1pt + rgb(\"#0F172A\"))\n");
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
                        "#par(justify: true)[{}]\n",
                        typst_text(&summary)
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
                        out.push_str(&format!("#section_heading({})\n", typst_str(&sec.display_name)));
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

                            out.push_str(&format!("#block(width: 100%, breakable: {breakable})[\n"));
                            out.push_str(&format!(
                                "  #grid(columns: (1fr, auto), column-gutter: 8pt, [#text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]], [#text(size: 0.9em, fill: ink_muted)[{}]])\n",
                                typst_text(&title),
                                typst_text(&years)
                            ));
                            if !company.is_empty() || !location.is_empty() {
                                out.push_str(&format!(
                                    "  #v(0.8pt)\n  #grid(columns: (1fr, auto), column-gutter: 8pt, [#text(style: \"italic\", fill: ink_muted)[{}]], [#text(size: 0.9em, fill: ink_muted)[{}]])\n",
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
                                "#v({:.2}pt)\n#text(size: 0.92em, weight: \"semibold\", fill: ink_muted)[{}]\n#v(2pt)\n",
                                cfg.item_gap_pt,
                                typst_text(earlier_label)
                            ));
                            for exp in condensed {
                                let title = str_field(exp, "title");
                                let company = str_field(exp, "company");
                                let years = format_date_range(exp.get("years").and_then(|v| v.as_str()));
                                let left = if !title.is_empty() && !company.is_empty() {
                                    format!("{title} — {company}")
                                } else {
                                    format!("{title}{company}")
                                };
                                out.push_str(&format!(
                                    "#grid(columns: (1fr, auto), column-gutter: 8pt, [#text(size: 0.92em)[{}]], [#text(size: 0.88em, fill: ink_muted)[{}]])\n#v(1.2pt)\n",
                                    typst_text(&left),
                                    typst_text(&years)
                                ));
                            }
                        }
                    }
                }
            }
            "personalProjects" => {
                if let Some(items) = resume_data.get("personalProjects").and_then(|v| v.as_array()) {
                    if !items.is_empty() {
                        out.push_str(&format!("#section_heading({})\n", typst_str(&sec.display_name)));
                        for (idx, proj) in items.iter().enumerate() {
                            if idx > 0 {
                                out.push_str(&format!("#v({:.2}pt)\n", cfg.item_gap_pt));
                            }
                            let name = str_field(proj, "name");
                            let role = str_field(proj, "role");
                            let years = format_date_range(proj.get("years").and_then(|v| v.as_str()));
                            let github = str_field(proj, "github");
                            let website = str_field(proj, "website");
                            let desc = str_list(proj, "description");
                            let breakable = desc.len() >= 4;

                            let mut title_line = format!(
                                "#text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]",
                                typst_text(&name)
                            );
                            if !github.is_empty() {
                                title_line.push_str(&format!(
                                    " #link({})[#text(size: 0.85em, fill: accent)[GitHub]]",
                                    typst_str(&normalize_url(&github))
                                ));
                            }
                            if !website.is_empty() {
                                title_line.push_str(&format!(
                                    " #link({})[#text(size: 0.85em, fill: accent)[Demo]]",
                                    typst_str(&normalize_url(&website))
                                ));
                            }

                            out.push_str(&format!("#block(width: 100%, breakable: {breakable})[\n"));
                            out.push_str(&format!(
                                "  #grid(columns: (1fr, auto), column-gutter: 8pt, [{title_line}], [#text(size: 0.9em, fill: ink_muted)[{}]])\n",
                                typst_text(&years)
                            ));
                            if !role.is_empty() {
                                out.push_str(&format!(
                                    "  #v(0.6pt)\n  #text(style: \"italic\", fill: ink_muted)[{}]\n",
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
                        out.push_str(&format!("#section_heading({})\n", typst_str(&sec.display_name)));
                        for (idx, edu) in items.iter().enumerate() {
                            if idx > 0 {
                                out.push_str(&format!("#v({:.2}pt)\n", cfg.item_gap_pt));
                            }
                            let inst = str_field(edu, "institution");
                            let degree = str_field(edu, "degree");
                            let years = format_date_range(edu.get("years").and_then(|v| v.as_str()));
                            let desc = str_field(edu, "description");

                            out.push_str("#block(width: 100%, breakable: false)[\n");
                            out.push_str(&format!(
                                "  #grid(columns: (1fr, auto), column-gutter: 8pt, [#text(weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]], [#text(size: 0.9em, fill: ink_muted)[{}]])\n",
                                typst_text(&inst),
                                typst_text(&years)
                            ));
                            if !degree.is_empty() {
                                out.push_str(&format!(
                                    "  #v(0.6pt)\n  #text(style: \"italic\", fill: ink_muted)[{}]\n",
                                    typst_text(&degree)
                                ));
                            }
                            if !desc.is_empty() {
                                out.push_str(&format!(
                                    "  #v(1.2pt)\n  #text(size: 0.92em)[{}]\n",
                                    typst_text(&desc)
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
                        out.push_str(&format!("#section_heading({})\n", typst_str(&sec.display_name)));
                        if !skills.is_empty() {
                            let lbl = if is_en {
                                "Technical Skills"
                            } else {
                                "Competências Técnicas"
                            };
                            out.push_str(&format!(
                                "#text(size: 0.92em, weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]\n#v(1pt)\n",
                                typst_text(lbl)
                            ));
                            render_technical_skills(&mut out, &skills, &cfg.list_skills);
                        }
                        if !languages.is_empty() {
                            let lbl = if is_en { "Languages:" } else { "Idiomas:" };
                            out.push_str(&format!(
                                "#block(above: 2.5pt, below: 1.5pt)[#text(weight: \"semibold\", fill: rgb(\"#0F172A\"))[{}] ",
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
                            out.push_str(&format!(
                                "#block(above: 2.5pt, below: 1.5pt)[#text(weight: \"semibold\", fill: rgb(\"#0F172A\"))[{}] ",
                                typst_text(lbl)
                            ));
                            render_pills_or_comma(&mut out, &certs, &cfg.list_certifications);
                            out.push_str("]\n");
                        }
                        if !awards.is_empty() {
                            let lbl = if is_en { "Awards:" } else { "Prêmios:" };
                            out.push_str(&format!(
                                "#block(above: 2.5pt, below: 1.5pt)[#text(weight: \"semibold\", fill: rgb(\"#0F172A\"))[{}] ",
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
                                        "#section_heading({})\n#par[{}]\n",
                                        typst_str(&sec.display_name),
                                        typst_text(&txt)
                                    ));
                                }
                            }
                            "stringList" => {
                                let items = str_list(cs, "strings");
                                if !items.is_empty() {
                                    out.push_str(&format!(
                                        "#section_heading({})\n",
                                        typst_str(&sec.display_name)
                                    ));
                                    render_pills_or_comma(&mut out, &items, "comma");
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
                                                out.push_str(&format!("#v({:.2}pt)\n", cfg.item_gap_pt));
                                            }
                                            let t = str_field(it, "title");
                                            let sub = str_field(it, "subtitle");
                                            let loc = str_field(it, "location");
                                            let yrs = format_date_range(
                                                it.get("years").and_then(|v| v.as_str()),
                                            );
                                            let desc = str_list(it, "description");
                                            out.push_str("#block(width: 100%, breakable: false)[\n");
                                            out.push_str(&format!(
                                                "  #grid(columns: (1fr, auto), column-gutter: 8pt, [#text(weight: \"bold\")[{}]], [#text(size: 0.9em, fill: ink_muted)[{}]])\n",
                                                typst_text(&t),
                                                typst_text(&yrs)
                                            ));
                                            if !sub.is_empty() || !loc.is_empty() {
                                                out.push_str(&format!(
                                                    "  #v(0.6pt)\n  #grid(columns: (1fr, auto), column-gutter: 8pt, [#text(style: \"italic\", fill: ink_muted)[{}]], [#text(size: 0.9em, fill: ink_muted)[{}]])\n",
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
        out.push_str("#block(width: 100%, below: 14pt)[\n");
        if !name.is_empty() {
            out.push_str(&format!(
                "  #text(font: header_font, size: 19pt, weight: \"bold\", fill: rgb(\"#0F172A\"))[{}]\n",
                typst_text(&name)
            ));
        }
        if !title.is_empty() {
            out.push_str(&format!(
                "  #v(2pt)\n  #text(size: 10.5pt, weight: \"semibold\", fill: accent)[{}]\n",
                typst_text(&title)
            ));
        }
        if !contacts.is_empty() {
            out.push_str(&format!(
                "  #v(5pt)\n  #text(size: 8.5pt, fill: ink_muted)[{}]\n",
                typst_text(&contacts.join(" · "))
            ));
        }
        out.push_str("  #v(7pt)\n  #line(length: 100%, stroke: 1.3pt + accent)\n");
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
                        "Reduziu latência p95 em 35% com FastAPI, PostgreSQL e Redis (120k req/dia)."
                    ],
                    "descriptionStyles": ["plain", "bullet"]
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
                    "Backend: Python, FastAPI, Rust",
                    "Dados: PostgreSQL, Redis",
                    "---",
                    "Docker",
                    "Linux"
                ],
                "languages": ["Português (Nativo)", "Inglês (Avançado)"],
                "certificationsTraining": ["AWS Cloud Practitioner"],
                "awards": ["Destaque Engenharia 2024"]
            },
            "customSections": {
                "publicacoes": {
                    "sectionType": "text",
                    "text": "Artigo sobre filas idempotentes em sistemas de pagamento."
                }
            }
        })
    }

    #[test]
    fn renders_valid_swiss_single_pdf_fast_and_safely() {
        let resume = sample_resume();
        let settings = json!({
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

        // Cold render (initializes FontStore once)
        let (pdf1, _cold_ms) = render_resume_pdf_bytes(&resume, Some(&settings), "pt")
            .expect("cold Typst resume render failed");
        assert!(pdf1.starts_with(b"%PDF-"), "expected PDF header");
        assert!(pdf1.len() > 2000, "expected substantial PDF payload");

        // Warm render (should be instant!)
        let (pdf2, warm_ms) = render_resume_pdf_bytes(&resume, Some(&settings), "en")
            .expect("warm Typst resume render failed");
        assert!(pdf2.starts_with(b"%PDF-"));
        assert!(
            warm_ms < 1000,
            "expected fast warm render in debug build, got {warm_ms}ms"
        );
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
}
