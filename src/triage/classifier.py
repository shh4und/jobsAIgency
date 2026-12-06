"""Classificador de aderência vaga x candidato via OpenRouter (``AsyncOpenAI``).

Avalia vagas em ``JD_FETCHED`` comparando ``raw_jd`` contra ``data/perfil.json``:
- ``REJECT`` ou ``match_score < 65`` -> ``TRIAGED_OUT``
- ``APPROVE`` (com ``match_score >= 65``) -> ``TRIAGED_IN``

Aplica travas determinísticas (pré e pós-LLM):
- ``TITLE_EXCLUDE_PATTERNS`` (sênior, sr., staff, principal, tech lead, especialista,
  estágio, estagiário(a), suporte) + áreas não-TI.
- Rejeição automática quando a JD exigir senioridade Sênior/Especialista/Tech Lead/Staff/Principal
  ou mais de 4 anos de experiência, independentemente do score de stack técnica.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from src.config import (
    DEFAULT_TITLE_EXCLUDE_PATTERNS,
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    load_profile,
    match_excluded_title,
)
from src.db import JobRepository

logger = logging.getLogger(__name__)

_MAX_JD_PROMPT_CHARS = 18_000
_MAX_LLM_ATTEMPTS = 3

_JOVEM_APRENDIZ_RE = re.compile(r"\bjovem\s+aprendiz\b", re.IGNORECASE)
_TECH_SUPPORT_EXTRA_RE = re.compile(
    r"\b(?:help\s*desk|service\s*desk|field\s+service|atendimento\s+ao\s+cliente|customer\s+support)\b",
    re.IGNORECASE,
)
_NON_IT_TITLE_RE = re.compile(
    r"^(?:"
    r"vendedor(?:a)?|consultor(?:a)?\s+comercial|executivo(?:a)?\s+de\s+vendas"
    r"|assistente\s+administrativo|auxiliar\s+administrativo|recepcionista"
    r"|analista\s+cont[aá]bil|analista\s+fiscal|analista\s+de\s+rh"
    r"|advogad[oa]|enfermeir[oa]|motorista|operador(?:a)?\s+de\s+caixa"
    r")\b",
    re.IGNORECASE,
)

# Expressões explícitas de anos mínimos de experiência exigidos na JD.
# Evita falsos positivos como "empresa com 15 anos de mercado".
_MORE_THAN_N_YEARS_RE = re.compile(
    r"(?:"
    r"(?:mais\s+de|acima\s+de|superior\s+a)\s+(\d{1,2})\s*anos?\s+de\s+(?:experi[êe]ncia|atua[çc][ãa]o|viv[êe]ncia)"
    r"|(?:more\s+than|over)\s+(\d{1,2})\s*years?\s+(?:of\s+)?(?:[a-z\-]+\s+){0,2}experience"
    r")",
    re.IGNORECASE,
)

_MIN_YEARS_EXPERIENCE_RE = re.compile(
    r"(?:"
    # PT: "5+ anos de experiência", "mínimo de 5 anos de experiência", "5 a 7 anos de experiência"
    r"(?<!até\s)(?<!ate\s)(?<!a\s)(?<!-\s)(?<!–\s)"
    r"(\d{1,2})\s*(?:\+|\s*ou\s+mais|\s*(?:a|até|-|–)\s*\d{1,2})?\s*anos?\s+de\s+"
    r"(?:experi[êe]ncia|atua[çc][ãa]o|viv[êe]ncia)"
    # PT: "experiência mínima de 5 anos" / "experiência comprovada de 6+ anos"
    r"|experi[êe]ncia\s+(?:m[íi]nima|comprovada|pr[ée]via|s[óo]lida)?\s*(?:de\s+)?"
    r"(?:pelo\s+menos\s+|no\s+m[íi]nimo\s+)?(\d{1,2})\s*\+?\s*anos?"
    # EN: "5+ years of experience", "minimum 5 years experience", "5-8 years of Python experience"
    r"|(?<!to\s)(?<!-\s)(?<!–\s)"
    r"(\d{1,2})\s*(?:\+|\s*(?:to|-|–)\s*\d{1,2})?\s*years?\s+(?:of\s+)?"
    r"(?:[a-z\-]+\s+){0,2}experience"
    r")",
    re.IGNORECASE,
)

# Declarações explícitas de senioridade incompatível no corpo da JD
# (ignora "Pleno-sênior" / "Mid-Senior level" padrão do LinkedIn).
_JD_EXPLICIT_SENIOR_RE = re.compile(
    r"(?:"
    r"(?:senioridade|n[íi]vel\s+do\s+cargo)\s*:\s*"
    r"(?!pleno[\s/\-]+s[eê]nior|mid[\s/\-]+senior)"
    r"(s[eê]nior|senior|especialista|staff|principal|tech\s*lead)\b"
    r"|(?:buscamos|procuramos|vaga\s+(?:exclusiva\s+)?para|oportunidade\s+para)\s+"
    r"(?:um[a]?\s+|pessoa\s+)?"
    r"(?:desenvolvedor(?:a)?|engenheiro(?:a)?(?:\s+de\s+software)?|dev|software\s+engineer|analista)"
    r"\s+(s[eê]nior|senior|staff|principal|especialista|tech\s*lead)\b"
    r")",
    re.IGNORECASE,
)

_DISQUALIFIED_SENIORITY_LABELS_RE = re.compile(
    r"^(?:s[eê]nior|senior|sr\.?|staff|principal|tech\s*lead|especialista|lead|intern|est[aá]gio|estagi[aá]ri[oa])$",
    re.IGNORECASE,
)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class TriageResult(BaseModel):
    """Saída estruturada e validada da avaliação de uma vaga."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1)
    company: str = Field(default="Não informada", min_length=1)
    match_score: float = Field(ge=0.0, le=100.0)
    decision: Literal["APPROVE", "REJECT"]
    missing_requirements: list[str] = Field(default_factory=list)
    reasoning: str = Field(min_length=1)
    required_seniority: str | None = None
    min_years_required: float | None = Field(default=None, ge=0.0, le=50.0)

    @field_validator("company", mode="before")
    @classmethod
    def _default_company(cls, value: Any) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return "Não informada"
        return str(value)

    @field_validator("decision", mode="before")
    @classmethod
    def _normalize_decision(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("missing_requirements", mode="before")
    @classmethod
    def _coerce_missing(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []


@dataclass(slots=True)
class TriageReport:
    jobs_evaluated: int = 0
    jobs_approved: int = 0
    jobs_rejected: int = 0
    jobs_failed: int = 0
    auto_rejected_rules: int = 0
    duration_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Regras determinísticas de descarte rápido e trava pós-LLM
# --------------------------------------------------------------------------- #
_COMPANY_BIO_CLAUSE_RE = re.compile(
    r"(?:"
    r"\b(?:somos\s+uma?\s+|a\s+nossa\s+|uma?\s+)?(?:empresa|companhia|consultoria|fintech|healthtech|startup|grupo|marca)\s+(?:com\s+|h[aá]\s+)?"
    r"|\b(?:no|de)\s+mercado\b"
    r"|\bfundad[ao]\s+(?:h[aá]|em)\b"
    r"|\bcompany\s+with\b"
    r"|\bin\s+the\s+market\b"
    r")",
    re.IGNORECASE,
)


def _enclosing_clause(text: str, start: int, end: int) -> str:
    left = max(text.rfind(sep, 0, start) for sep in (".", "\n", ";", "!"))
    right_candidates = [pos for sep in (".", "\n", ";", "!") if (pos := text.find(sep, end)) != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left + 1 : right]


def detect_jd_experience_or_seniority_violation(
    raw_jd: str | None,
    *,
    max_years: int = 4,
) -> str | None:
    """Inspeciona ``raw_jd`` em busca de exigência explícita > ``max_years`` anos ou cargo Sênior+."""
    if not raw_jd or not raw_jd.strip():
        return None

    for match in _MORE_THAN_N_YEARS_RE.finditer(raw_jd):
        clause = _enclosing_clause(raw_jd, match.start(), match.end())
        if _COMPANY_BIO_CLAUSE_RE.search(clause):
            continue
        num_str = match.group(1) or match.group(2)
        if num_str and int(num_str) >= max_years:
            return (
                f"JD exige mais de {num_str} anos de experiência ({match.group(0).strip()!r}), "
                f"acima do limite de {max_years} anos."
            )

    for match in _MIN_YEARS_EXPERIENCE_RE.finditer(raw_jd):
        clause = _enclosing_clause(raw_jd, match.start(), match.end())
        if _COMPANY_BIO_CLAUSE_RE.search(clause):
            continue
        # Evita falso positivo em intervalos cujo limite inferior é <= max_years (ex.: "2 a 5 anos")
        prefix = raw_jd[max(0, match.start() - 12) : match.start()].lower()
        if re.search(r"\d\s*(?:a|até|to|-|–)\s*$", prefix):
            continue
        num_str = match.group(1) or match.group(2) or match.group(3)
        if num_str:
            years = int(num_str)
            if years > max_years and years <= 25:
                return (
                    f"JD exige {years}+ anos de experiência ({match.group(0).strip()!r}), "
                    f"acima do limite de {max_years} anos."
                )

    if sen_match := _JD_EXPLICIT_SENIOR_RE.search(raw_jd):
        term = sen_match.group(1) or sen_match.group(2)
        return (
            f"JD exige senioridade incompatível ({term!r}: {sen_match.group(0).strip()!r})."
        )

    return None


def check_hard_disqualifiers(
    title: str | None,
    profile: CandidateProfile,
    *,
    raw_jd: str | None = None,
    exclude_patterns: Sequence[str] = DEFAULT_TITLE_EXCLUDE_PATTERNS,
    max_required_years: int = 4,
) -> str | None:
    """Retorna motivo de rejeição imediata baseado em título/JD e perfil, ou ``None``."""
    if title and title.strip():
        clean_title = title.strip()

        matched = match_excluded_title(clean_title, exclude_patterns)
        if matched is not None:
            term, pattern = matched
            return (
                f"Título contém termo eliminatório {term!r} (padrão {pattern}) "
                f"incompatível com target_seniority={profile.target_seniority}."
            )

        if profile.tech_stack.seniority != "intern" and _JOVEM_APRENDIZ_RE.search(clean_title):
            return f"Vaga de aprendiz ({clean_title!r}) incompatível com o perfil."

        role_low = profile.tech_stack.primary_role.casefold()
        is_support_candidate = any(
            tok in role_low for tok in ("suporte", "support", "help desk", "service desk")
        )
        if not is_support_candidate and _TECH_SUPPORT_EXTRA_RE.search(clean_title):
            return f"Vaga de suporte/atendimento ({clean_title!r}) fora do escopo de engenharia."

        if _NON_IT_TITLE_RE.search(clean_title):
            return f"Vaga de área não-TI ({clean_title!r})."

    jd_violation = detect_jd_experience_or_seniority_violation(
        raw_jd, max_years=max_required_years
    )
    if jd_violation is not None:
        return jd_violation

    return None


def _profile_for_prompt(profile: CandidateProfile) -> dict[str, Any]:
    """Serializa apenas os atributos relevantes à triagem (sem expor telefone/e-mail)."""
    return {
        "target_seniority": profile.target_seniority,
        "primary_role": profile.tech_stack.primary_role,
        "seniority": profile.tech_stack.seniority,
        "total_years_of_experience": profile.tech_stack.total_years_of_experience,
        "summary": profile.summary,
        "skills": [s.model_dump() for s in profile.tech_stack.skills],
        "experience": [e.model_dump() for e in profile.experience],
        "education": [edu.model_dump() for edu in profile.education],
        "projects": [p.model_dump() for p in profile.projects],
        "certifications": profile.tech_stack.certifications,
        "languages": [lang.model_dump() for lang in profile.languages],
        "salary": profile.salary.model_dump(),
        "location": profile.location.model_dump(mode="json"),
        "never_claim_skills": profile.strict_constraints.never_claim_skills,
    }


def build_system_prompt(
    target_seniority: Sequence[str],
    max_required_years: int = 4,
) -> str:
    target_json = json.dumps(list(target_seniority), ensure_ascii=False)
    return f"""\
Você é um recrutador técnico sênior e avaliador rigoroso de aderência entre vagas de tecnologia e o perfil real de um candidato.

CONFIGURAÇÃO ALVO DE SENIORIDADE DO CANDIDATO:
target_seniority: {target_json}
Experiência máxima exigida aceita: até {max_required_years} anos.

Analise o PERFIL DO CANDIDATO (JSON) e a DESCRIÇÃO DA VAGA e retorne EXCLUSIVAMENTE um objeto JSON válido com exatamente estas chaves:
{{
  "title": "título limpo da vaga extraído da descrição",
  "company": "nome da empresa (ou 'Não informada' se ausente)",
  "match_score": 0,
  "decision": "APPROVE ou REJECT",
  "missing_requirements": ["requisito obrigatório ausente 1"],
  "reasoning": "justificativa objetiva em português (2 a 4 frases)",
  "required_seniority": "Junior | Pleno | Mid-Level | Senior | Staff | Principal | Tech Lead | Especialista | Intern | Unspecified",
  "min_years_required": null
}}
(`min_years_required` deve ser o número mínimo de anos de experiência exigido na vaga, ou `null` se não especificado).

REGRAS OBRIGATÓRIAS DE REJEIÇÃO AUTOMÁTICA (decision = "REJECT" e match_score <= 30, INDEPENDENTEMENTE do match de stack técnica):
1. Vagas fora de `target_seniority` ({target_json}): REJEITE imediatamente qualquer vaga de nível Sênior, Sr., Staff, Principal, Tech Lead ou Especialista.
2. Vagas que exijam MAIS DE {max_required_years} ANOS de experiência (ex.: 5+ anos, 6 anos, mais de {max_required_years} anos), mesmo que o candidato domine todas as tecnologias listadas.
3. Vagas de ESTÁGIO, Estagiário(a) ou Jovem Aprendiz.
4. Vagas de SUPORTE TÉCNICO, Analista de Suporte, Help Desk, Service Desk, Field Service ou atendimento N1/N2.
5. Vagas de ÁREAS NÃO-TI (vendas, RH, marketing, financeiro, jurídico, administrativo, etc.).
6. Modelo de trabalho incompatível (ex.: 100% presencial fora da localidade do candidato quando `willing_to_relocate` é false e `"onsite"` não está em `work_models`).
7. Requisitos eliminatórios exigindo tecnologias em `never_claim_skills`.

CRITÉRIO DE PONTUAÇÃO (0 a 100):
- 80–100: Vaga em {target_json} (<= {max_required_years} anos exigidos) com forte alinhamento de stack, idioma e modelo de trabalho -> APPROVE.
- 65–79: Vaga em {target_json} (<= {max_required_years} anos exigidos) com bom alinhamento geral e lacunas não eliminatórias -> APPROVE.
- 0–64: Qualquer violação de senioridade/anos acima, área incorreta ou lacunas técnicas críticas -> REJECT.
Nunca invente habilidades que não estejam explícitas no perfil do candidato."""


def _parse_llm_json(raw_content: str) -> dict[str, Any]:
    cleaned = _JSON_FENCE_RE.sub("", raw_content.strip()).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("resposta JSON do modelo não é um objeto")
    return data


# --------------------------------------------------------------------------- #
# Classificador assíncrono
# --------------------------------------------------------------------------- #
class JobTriageClassifier:
    """Avalia vagas ``JD_FETCHED`` via OpenRouter e persiste o veredito no SQLite."""

    def __init__(
        self,
        settings: Settings,
        profile: CandidateProfile,
        *,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self._settings = settings
        self._profile = profile
        self._external_client = client is not None
        self._client = client or AsyncOpenAI(
            api_key=settings.OPENROUTER_API_KEY.get_secret_value(),
            base_url=settings.OPENROUTER_BASE_URL,
            timeout=60.0,
            max_retries=0,
        )

    async def aclose(self) -> None:
        if not self._external_client:
            await self._client.close()

    async def classify_job(self, job: JobPosting) -> tuple[TriageResult, bool]:
        """Retorna ``(TriageResult, rejected_by_rule)``."""
        patterns = self._settings.TITLE_EXCLUDE_PATTERNS
        max_years = self._settings.TRIAGE_MAX_REQUIRED_YEARS

        pre_reason = check_hard_disqualifiers(
            job.title,
            self._profile,
            raw_jd=job.raw_jd,
            exclude_patterns=patterns,
            max_required_years=max_years,
        )
        if pre_reason is not None:
            return (
                TriageResult(
                    title=job.title or "Vaga descartada",
                    company=job.company or "Não informada",
                    match_score=0.0,
                    decision="REJECT",
                    missing_requirements=[],
                    reasoning=pre_reason,
                ),
                True,
            )

        result = await self._call_llm(job)

        # Travas determinísticas pós-LLM (independentemente do match_score retornado):
        post_reason = check_hard_disqualifiers(
            result.title,
            self._profile,
            raw_jd=job.raw_jd,
            exclude_patterns=patterns,
            max_required_years=max_years,
        )
        if post_reason is None and result.min_years_required is not None:
            if result.min_years_required > max_years:
                post_reason = (
                    f"Vaga exige {result.min_years_required:g} anos de experiência "
                    f"(limite configurado: {max_years} anos)."
                )
        if post_reason is None and result.required_seniority:
            sen = result.required_seniority.strip()
            if _DISQUALIFIED_SENIORITY_LABELS_RE.match(sen):
                post_reason = (
                    f"Senioridade exigida na vaga ({sen!r}) fora de "
                    f"target_seniority={self._profile.target_seniority}."
                )

        if post_reason is not None:
            was_overridden = result.decision != "REJECT"
            result = result.model_copy(
                update={
                    "decision": "REJECT",
                    "match_score": min(result.match_score, 25.0),
                    "reasoning": (
                        f"{post_reason} ({result.reasoning})"
                        if was_overridden
                        else result.reasoning
                    ),
                }
            )
            return result, True

        return result, False

    async def _call_llm(self, job: JobPosting) -> TriageResult:
        jd_excerpt = (job.raw_jd or "")[:_MAX_JD_PROMPT_CHARS]
        system_prompt = build_system_prompt(
            self._profile.target_seniority,
            max_required_years=self._settings.TRIAGE_MAX_REQUIRED_YEARS,
        )
        user_payload = (
            "### PERFIL DO CANDIDATO (JSON)\n"
            f"{json.dumps(_profile_for_prompt(self._profile), ensure_ascii=False, indent=2)}\n\n"
            f'target_seniority: {json.dumps(self._profile.target_seniority, ensure_ascii=False)}\n\n'
            "### METADADOS INICIAIS DA VAGA\n"
            f"- Plataforma: {job.source_platform.value}\n"
            f"- URL: {job.canonical_url}\n"
            f"- Título prévio: {job.title or 'desconhecido'}\n"
            f"- Empresa prévia: {job.company or 'desconhecida'}\n\n"
            "### DESCRIÇÃO DA VAGA (RAW_JD)\n"
            f"{jd_excerpt}"
        )

        use_json_mode = True
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_LLM_ATTEMPTS + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": self._settings.TRIAGE_MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_payload},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 900,
                }
                if use_json_mode:
                    kwargs["response_format"] = {"type": "json_object"}

                completion = await self._client.chat.completions.create(**kwargs)
                content = (completion.choices[0].message.content or "").strip()
                if not content:
                    raise ValueError("modelo retornou conteúdo vazio")
                parsed = _parse_llm_json(content)
                return TriageResult.model_validate(parsed)
            except BadRequestError as exc:
                if use_json_mode and "response_format" in str(exc).lower():
                    logger.debug("provedor rejeitou json_object; repetindo apenas via prompt")
                    use_json_mode = False
                    last_exc = exc
                    continue
                raise
            except (
                APITimeoutError,
                APIConnectionError,
                RateLimitError,
                InternalServerError,
                json.JSONDecodeError,
                ValidationError,
                ValueError,
            ) as exc:
                last_exc = exc
                if attempt >= _MAX_LLM_ATTEMPTS:
                    break
                delay = 1.0 * (2 ** (attempt - 1))
                logger.warning(
                    "falha transitória na triagem LLM; tentando novamente",
                    extra={
                        "job_id": job.id,
                        "attempt": attempt,
                        "delay_s": delay,
                        "error": str(exc)[:240],
                    },
                )
                await asyncio.sleep(delay)
            except APIStatusError:
                raise

        assert last_exc is not None
        raise last_exc

    async def run(
        self,
        repository: JobRepository,
        *,
        max_jobs: int | None = None,
    ) -> TriageReport:
        started = time.perf_counter()
        report = TriageReport()
        jobs = repository.list_by_status(JobStatus.JD_FETCHED, limit=max_jobs)
        if not jobs:
            logger.info("nenhuma vaga JD_FETCHED pendente de triagem")
            return report

        if (
            not self._profile.personal.full_name
            and self._profile.tech_stack.total_years_of_experience == 0
        ):
            logger.warning(
                "data/perfil.json aparenta conter valores de template não preenchidos "
                "(total_years_of_experience=0); preencha o perfil para triagem precisa."
            )

        for job in jobs:
            if not job.raw_jd or not job.raw_jd.strip():
                report.jobs_failed += 1
                repository.update_status(
                    job.id, JobStatus.ERROR, error="vaga em JD_FETCHED sem raw_jd"
                )
                continue

            try:
                result, by_rule = await self.classify_job(job)
            except Exception as exc:
                report.jobs_failed += 1
                repository.update_status(
                    job.id, JobStatus.ERROR, error=f"triage: {exc}"[:500]
                )
                logger.error(
                    "erro ao classificar vaga",
                    extra={"job_id": job.id, "error": str(exc)[:300]},
                )
                continue

            report.jobs_evaluated += 1
            if by_rule:
                report.auto_rejected_rules += 1

            target_status = (
                JobStatus.TRIAGED_OUT
                if result.decision == "REJECT"
                or result.match_score < self._settings.TRIAGE_MIN_SCORE
                else JobStatus.TRIAGED_IN
            )
            if target_status is JobStatus.TRIAGED_IN:
                report.jobs_approved += 1
            else:
                report.jobs_rejected += 1

            repository.save_triage_result(
                job.id,
                status=target_status,
                match_score=result.match_score,
                title=result.title,
                company=None if result.company == "Não informada" else result.company,
                missing_requirements=result.missing_requirements,
                reasoning=result.reasoning,
            )
            logger.info(
                "vaga triada",
                extra={
                    "job_id": job.id,
                    "status": target_status.value,
                    "score": result.match_score,
                    "decision": result.decision,
                    "title": result.title,
                    "company": result.company,
                    "missing": result.missing_requirements,
                },
            )

        report.duration_s = round(time.perf_counter() - started, 3)
        return report


async def triage_fetched_jobs(
    *,
    settings: Settings,
    repository: JobRepository,
    profile: CandidateProfile | None = None,
    max_jobs: int | None = None,
) -> TriageReport:
    """Entry-point funcional da Fase 2.2."""
    loaded_profile = profile or load_profile(settings.PROFILE_PATH)
    classifier = JobTriageClassifier(settings, loaded_profile)
    try:
        return await classifier.run(repository, max_jobs=max_jobs)
    finally:
        await classifier.aclose()
