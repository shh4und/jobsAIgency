"""Ingestão e normalização de documentos de currículo (upload PDF/DOCX/TXT/MD e colagem).

Usado na Fase FUT-2 (Fluxo 1 — Entrada dos 2 slots Master PT-BR / EN) e
reaproveitável na Fase FUT-3 (geração de ``perfil.json`` a partir de até 3 CVs).
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from docx import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError

ALLOWED_RESUME_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".docx", ".txt", ".md"})
MAX_RESUME_UPLOAD_BYTES: int = 5 * 1024 * 1024  # 5 MiB
MAX_RESUME_TEXT_CHARS: int = 120_000
MIN_RESUME_TEXT_CHARS: int = 30
SHORT_RESUME_WARNING_CHARS: int = 150

DetectedLanguage = Literal["pt", "en", "unknown"]
SourceType = Literal["upload", "paste"]

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTI_BLANK_LINES_RE = re.compile(r"\n{3,}")
_WORD_RE = re.compile(r"\b\w+\b", re.UNICODE)

_PT_STRONG_MARKERS: tuple[str, ...] = (
    "experiência",
    "experiencia",
    "formação",
    "formacao",
    "habilidades",
    "competências",
    "competencias",
    "resumo profissional",
    "objetivo profissional",
    "idiomas",
    "certificações",
    "certificacoes",
    "projetos",
    "português",
    "portugues",
    "inglês",
    "ingles",
    "desenvolvedor",
    "engenheiro de software",
    "atual",
    "presente",
    "graduação",
    "graduacao",
    "bacharelado",
    "tecnólogo",
    "são paulo",
    "brasil",
)
_PT_STOPWORDS: frozenset[str] = frozenset(
    {
        "de",
        "da",
        "do",
        "dos",
        "das",
        "em",
        "com",
        "para",
        "por",
        "como",
        "uma",
        "um",
        "nos",
        "nas",
        "pela",
        "pelo",
        "sobre",
        "entre",
        "desenvolvimento",
        "sistemas",
        "aplicações",
        "equipe",
        "responsável",
        "atuação",
        "implementação",
    }
)
_EN_STRONG_MARKERS: tuple[str, ...] = (
    "work experience",
    "professional experience",
    "experience",
    "education",
    "technical skills",
    "skills",
    "professional summary",
    "summary",
    "personal projects",
    "projects",
    "languages",
    "certifications",
    "software engineer",
    "software developer",
    "full stack",
    "present",
    "bachelor",
    "degree",
    "fluent",
    "native",
)
_EN_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "with",
        "for",
        "from",
        "that",
        "this",
        "using",
        "built",
        "developed",
        "designed",
        "implemented",
        "managed",
        "led",
        "across",
        "including",
        "team",
        "systems",
        "applications",
        "responsible",
    }
)
_PT_DIACRITICS_RE = re.compile(r"[ãõçáéíóúâêôà]", re.IGNORECASE)


class ResumeIngestionError(ValueError):
    """Erro estruturado de validação ou extração de texto de currículo."""

    def __init__(self, message: str, *, code: str = "invalid_input") -> None:
        super().__init__(message)
        self.code = code


@dataclass(slots=True)
class ParsedResumeDocument:
    """Resultado normalizado da etapa de Entrada (upload ou colagem)."""

    raw_text: str
    source_type: SourceType
    source_filename: str | None
    file_extension: str | None
    byte_size: int
    char_count: int
    word_count: int
    page_count: int | None
    detected_language: DetectedLanguage
    content_hash: str
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "source_type": self.source_type,
            "source_filename": self.source_filename,
            "file_extension": self.file_extension,
            "byte_size": self.byte_size,
            "char_count": self.char_count,
            "word_count": self.word_count,
            "page_count": self.page_count,
            "detected_language": self.detected_language,
            "content_hash": self.content_hash,
            "warnings": list(self.warnings),
        }


def normalize_extracted_text(text: str) -> str:
    """Normaliza quebras de linha, remove caracteres de controle e limpa excessos."""
    if not text:
        return ""
    cleaned = text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    lines = [line.rstrip() for line in cleaned.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_BLANK_LINES_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def sanitize_upload_filename(filename: str | None) -> str:
    """Extrai apenas o nome seguro do arquivo, removendo componentes de diretório."""
    raw = (filename or "").strip()
    if not raw:
        return ""
    # Normaliza separadores Windows e POSIX antes de extrair basename
    normalized = raw.replace("\\", "/")
    name = Path(normalized).name.strip()
    return _CONTROL_CHARS_RE.sub("", name)


def detect_resume_language(text: str) -> DetectedLanguage:
    """Detecta heuristicamente se o texto do currículo está em PT-BR ou EN."""
    sample = (text or "").strip().lower()
    if len(sample) < 20:
        return "unknown"

    pt_score = 0
    en_score = 0

    for marker in _PT_STRONG_MARKERS:
        if re.search(rf"\b{re.escape(marker)}\b", sample):
            pt_score += 3
    for marker in _EN_STRONG_MARKERS:
        if re.search(rf"\b{re.escape(marker)}\b", sample):
            en_score += 3

    tokens = _WORD_RE.findall(sample)
    for token in tokens:
        if token in _PT_STOPWORDS:
            pt_score += 1
        if token in _EN_STOPWORDS:
            en_score += 1

    diacritics_count = len(_PT_DIACRITICS_RE.findall(sample))
    if diacritics_count >= 3:
        pt_score += min(6, diacritics_count // 2)

    if pt_score == 0 and en_score == 0:
        return "unknown"
    if pt_score >= en_score + 2:
        return "pt"
    if en_score >= pt_score + 2:
        return "en"
    if pt_score > en_score:
        return "pt"
    if en_score > pt_score:
        return "en"
    return "unknown"


def _compute_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_text_from_pdf(data: bytes) -> tuple[str, int, list[str]]:
    """Extrai texto de um arquivo PDF usando ``pypdf``."""
    warnings: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(data))
    except (PdfReadError, ValueError, OSError) as exc:
        raise ResumeIngestionError(
            f"Arquivo PDF inválido ou corrompido: {exc}",
            code="corrupted_file",
        ) from exc
    except Exception as exc:
        raise ResumeIngestionError(
            f"Não foi possível abrir o arquivo PDF: {exc}",
            code="corrupted_file",
        ) from exc

    if reader.is_encrypted:
        try:
            decrypted = reader.decrypt("")
        except Exception as exc:
            raise ResumeIngestionError(
                "O PDF está protegido por senha. Remova a proteção ou cole o texto do currículo.",
                code="encrypted_pdf",
            ) from exc
        if not decrypted:
            raise ResumeIngestionError(
                "O PDF está protegido por senha. Remova a proteção ou cole o texto do currículo.",
                code="encrypted_pdf",
            )

    page_count = len(reader.pages)
    if page_count == 0:
        raise ResumeIngestionError(
            "O arquivo PDF não possui páginas.",
            code="empty_file",
        )

    page_texts: list[str] = []
    empty_pages = 0
    for page in reader.pages:
        try:
            extracted = normalize_extracted_text(page.extract_text() or "")
        except Exception as exc:
            raise ResumeIngestionError(
                f"Falha ao ler o conteúdo textual do PDF: {exc}",
                code="corrupted_file",
            ) from exc
        if extracted:
            page_texts.append(extracted)
        else:
            empty_pages += 1

    full_text = normalize_extracted_text("\n\n".join(page_texts))
    if not full_text:
        raise ResumeIngestionError(
            "Não foi possível extrair texto do PDF (pode ser um PDF escaneado/imagem). "
            "Envie um PDF com texto selecionável ou cole o conteúdo manualmente.",
            code="empty_text",
        )

    if empty_pages > 0:
        warnings.append(
            f"{empty_pages} de {page_count} página(s) do PDF não continham texto selecionável."
        )
    return full_text, page_count, warnings


def _extract_docx_table_lines(table: Table) -> list[str]:
    lines: list[str] = []
    for row in table.rows:
        seen_tcs: set[int] = set()
        cells_text: list[str] = []
        for cell in row.cells:
            tc_id = id(cell._tc)
            if tc_id in seen_tcs:
                continue
            seen_tcs.add(tc_id)
            cell_lines = [
                p.text.strip()
                for p in cell.paragraphs
                if p.text and p.text.strip()
            ]
            joined = " ".join(cell_lines).strip()
            if joined:
                cells_text.append(joined)
        if cells_text:
            lines.append(" | ".join(cells_text))
    return lines


def extract_text_from_docx(data: bytes) -> tuple[str, list[str]]:
    """Extrai texto de um arquivo DOCX preservando ordem de parágrafos e tabelas."""
    warnings: list[str] = []
    try:
        doc = DocxDocument(io.BytesIO(data))
    except (PackageNotFoundError, zipfile.BadZipFile, ValueError, KeyError, OSError) as exc:
        raise ResumeIngestionError(
            "Arquivo .docx inválido ou corrompido.",
            code="corrupted_file",
        ) from exc
    except Exception as exc:
        raise ResumeIngestionError(
            f"Não foi possível ler o arquivo .docx: {exc}",
            code="corrupted_file",
        ) from exc

    blocks: list[str] = []
    seen_header_lines: set[str] = set()

    # Cabeçalhos frequentemente contêm nome/contato em currículos Word
    for section in doc.sections:
        header = section.header
        if header is None:
            continue
        for para in header.paragraphs:
            text = para.text.strip()
            if text and text not in seen_header_lines:
                seen_header_lines.add(text)
                blocks.append(text)
        for table in header.tables:
            for line in _extract_docx_table_lines(table):
                if line not in seen_header_lines:
                    seen_header_lines.add(line)
                    blocks.append(line)

    # Percorre o corpo na ordem exata de leitura (parágrafos e tabelas intercalados)
    body = doc.element.body
    if body is not None:
        for child in body.iterchildren():
            if isinstance(child, CT_P):
                para = Paragraph(child, doc)
                text = para.text.strip()
                if text:
                    blocks.append(text)
            elif isinstance(child, CT_Tbl):
                table = Table(child, doc)
                blocks.extend(_extract_docx_table_lines(table))

    full_text = normalize_extracted_text("\n".join(blocks))
    if not full_text:
        raise ResumeIngestionError(
            "O arquivo .docx não contém texto extraível.",
            code="empty_text",
        )
    return full_text, warnings


def extract_text_from_plain(data: bytes) -> tuple[str, list[str]]:
    """Decodifica arquivos ``.txt`` ou ``.md`` com fallback seguro de encoding."""
    warnings: list[str] = []
    text: str | None = None
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = data.decode("cp1252", errors="replace")
        warnings.append(
            "O arquivo não estava em UTF-8; aplicado fallback de decodificação Windows-1252."
        )

    normalized = normalize_extracted_text(text)
    if not normalized:
        raise ResumeIngestionError(
            "O arquivo enviado está vazio.",
            code="empty_text",
        )
    return normalized, warnings


def _build_parsed_document(
    *,
    raw_text: str,
    source_type: SourceType,
    source_filename: str | None,
    file_extension: str | None,
    byte_size: int,
    page_count: int | None,
    warnings: list[str],
    target_slot: str | None,
    min_chars: int = MIN_RESUME_TEXT_CHARS,
    max_chars: int = MAX_RESUME_TEXT_CHARS,
    short_warning_chars: int | None = SHORT_RESUME_WARNING_CHARS,
) -> ParsedResumeDocument:
    char_count = len(raw_text)
    if char_count < min_chars:
        raise ResumeIngestionError(
            f"O conteúdo do documento é muito curto ({char_count} caracteres; "
            f"mínimo {min_chars}).",
            code="text_too_short",
        )
    if char_count > max_chars:
        raise ResumeIngestionError(
            f"O conteúdo do documento excede o limite máximo de {max_chars:,} caracteres.",
            code="text_too_long",
        )

    final_warnings = list(warnings)
    if short_warning_chars is not None and char_count < short_warning_chars:
        final_warnings.append(
            "Texto extraído bastante curto; verifique se o currículo completo foi importado."
        )

    detected = detect_resume_language(raw_text)
    normalized_slot = (target_slot or "").strip().lower()
    if normalized_slot in ("pt", "en") and detected in ("pt", "en") and detected != normalized_slot:
        expected_label = "Português (PT-BR)" if normalized_slot == "pt" else "Inglês (EN)"
        detected_label = "Português (PT-BR)" if detected == "pt" else "Inglês (EN)"
        final_warnings.append(
            f"O texto parece estar em {detected_label}, mas foi enviado para o slot {expected_label}."
        )

    words = _WORD_RE.findall(raw_text)
    return ParsedResumeDocument(
        raw_text=raw_text,
        source_type=source_type,
        source_filename=source_filename,
        file_extension=file_extension,
        byte_size=byte_size,
        char_count=char_count,
        word_count=len(words),
        page_count=page_count,
        detected_language=detected,
        content_hash=_compute_text_hash(raw_text),
        warnings=final_warnings,
    )


def parse_resume_upload(
    filename: str,
    data: bytes,
    *,
    target_slot: str | None = None,
    min_chars: int = MIN_RESUME_TEXT_CHARS,
    max_chars: int = MAX_RESUME_TEXT_CHARS,
    short_warning_chars: int | None = SHORT_RESUME_WARNING_CHARS,
) -> ParsedResumeDocument:
    """Valida e extrai texto de um upload de currículo ou documento (``.pdf``, ``.docx``, ``.txt``, ``.md``)."""
    safe_name = sanitize_upload_filename(filename)
    if not safe_name:
        raise ResumeIngestionError(
            "Nome de arquivo ausente no upload.",
            code="invalid_filename",
        )

    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        allowed_str = ", ".join(sorted(ALLOWED_RESUME_EXTENSIONS))
        raise ResumeIngestionError(
            f"Formato de arquivo não suportado ({ext or 'sem extensão'}). "
            f"Use um dos formatos aceitos: {allowed_str}.",
            code="unsupported_format",
        )

    byte_size = len(data)
    if byte_size == 0:
        raise ResumeIngestionError(
            "O arquivo enviado está vazio (0 bytes).",
            code="empty_file",
        )
    if byte_size > MAX_RESUME_UPLOAD_BYTES:
        max_mb = MAX_RESUME_UPLOAD_BYTES // (1024 * 1024)
        raise ResumeIngestionError(
            f"O arquivo excede o tamanho máximo permitido de {max_mb} MB.",
            code="file_too_large",
        )

    page_count: int | None = None
    if ext == ".pdf":
        raw_text, page_count, warnings = extract_text_from_pdf(data)
    elif ext == ".docx":
        raw_text, warnings = extract_text_from_docx(data)
    else:
        raw_text, warnings = extract_text_from_plain(data)

    return _build_parsed_document(
        raw_text=raw_text,
        source_type="upload",
        source_filename=safe_name,
        file_extension=ext,
        byte_size=byte_size,
        page_count=page_count,
        warnings=warnings,
        target_slot=target_slot,
        min_chars=min_chars,
        max_chars=max_chars,
        short_warning_chars=short_warning_chars,
    )


def parse_resume_pasted_text(
    text: str,
    *,
    source_filename: str | None = None,
    target_slot: str | None = None,
) -> ParsedResumeDocument:
    """Valida e normaliza conteúdo de currículo colado (Markdown ou texto livre)."""
    normalized = normalize_extracted_text(text or "")
    if not normalized:
        raise ResumeIngestionError(
            "Cole o conteúdo do currículo antes de enviar.",
            code="empty_text",
        )

    safe_name = sanitize_upload_filename(source_filename) or None
    byte_size = len(normalized.encode("utf-8"))
    return _build_parsed_document(
        raw_text=normalized,
        source_type="paste",
        source_filename=safe_name,
        file_extension=".md" if safe_name and safe_name.lower().endswith(".md") else ".txt",
        byte_size=byte_size,
        page_count=None,
        warnings=[],
        target_slot=target_slot,
    )


def resume_data_to_raw_text(data: dict[str, Any]) -> str:
    """Gera uma representação limpa em Markdown/texto a partir de um ``ResumeData``."""
    if not isinstance(data, dict):
        return ""
    lines: list[str] = []
    personal = data.get("personalInfo") or {}
    if isinstance(personal, dict):
        name = str(personal.get("name") or "").strip()
        title = str(personal.get("title") or "").strip()
        if name:
            lines.append(f"# {name}")
        if title:
            lines.append(title)
        contact_parts = [
            str(personal.get(k) or "").strip()
            for k in ("email", "phone", "location", "linkedin", "github", "website")
            if str(personal.get(k) or "").strip()
        ]
        if contact_parts:
            lines.append(" | ".join(contact_parts))

    summary = str(data.get("summary") or "").strip()
    if summary:
        lines.extend(["", "## Summary", summary])

    work = data.get("workExperience") or []
    if isinstance(work, list) and work:
        lines.extend(["", "## Experience"])
        for entry in work:
            if not isinstance(entry, dict):
                continue
            header = " — ".join(
                p
                for p in (
                    str(entry.get("title") or "").strip(),
                    str(entry.get("company") or "").strip(),
                    str(entry.get("years") or "").strip(),
                )
                if p
            )
            if header:
                lines.append(f"### {header}")
            loc = str(entry.get("location") or "").strip()
            if loc:
                lines.append(loc)
            for bullet in entry.get("description") or []:
                b = str(bullet or "").strip()
                if b:
                    lines.append(f"- {b}")

    education = data.get("education") or []
    if isinstance(education, list) and education:
        lines.extend(["", "## Education"])
        for entry in education:
            if not isinstance(entry, dict):
                continue
            header = " — ".join(
                p
                for p in (
                    str(entry.get("degree") or "").strip(),
                    str(entry.get("institution") or "").strip(),
                    str(entry.get("years") or "").strip(),
                )
                if p
            )
            if header:
                lines.append(f"- {header}")
            desc = str(entry.get("description") or "").strip()
            if desc:
                lines.append(f"  {desc}")

    projects = data.get("personalProjects") or []
    if isinstance(projects, list) and projects:
        lines.extend(["", "## Projects"])
        for entry in projects:
            if not isinstance(entry, dict):
                continue
            header = " — ".join(
                p
                for p in (
                    str(entry.get("name") or "").strip(),
                    str(entry.get("role") or "").strip(),
                    str(entry.get("years") or "").strip(),
                )
                if p
            )
            if header:
                lines.append(f"### {header}")
            for bullet in entry.get("description") or []:
                b = str(bullet or "").strip()
                if b:
                    lines.append(f"- {b}")

    additional = data.get("additional") or {}
    if isinstance(additional, dict):
        add_blocks: list[str] = []
        for label, key in (
            ("Skills", "technicalSkills"),
            ("Languages", "languages"),
            ("Certifications", "certificationsTraining"),
            ("Awards", "awards"),
        ):
            items = [
                str(item).strip()
                for item in (additional.get(key) or [])
                if str(item).strip() and str(item).strip() != "---"
            ]
            if items:
                add_blocks.append(f"{label}: {', '.join(items)}")
        if add_blocks:
            lines.extend(["", "## Additional", *add_blocks])

    return normalize_extracted_text("\n".join(lines))
