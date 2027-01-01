# Third-Party Notices

This project includes code derived from and adapted from third-party open-source software.

---

## Resume-Matcher (Apache License 2.0)

- **Upstream project:** Resume-Matcher
- **License:** Apache License, Version 2.0
- **Full license text:** [LICENSES/Apache-2.0-Resume-Matcher.txt](LICENSES/Apache-2.0-Resume-Matcher.txt)
- **NOTICE file:** Upstream repository did not include a `NOTICE` file at the time of derivation.
- **Scope in this repository:** Isolated in `src/resume/engine/`.

### Derived & Modified Files

The following files under `src/resume/engine/` adapt schemas, templates, deterministic ATS scoring, preservation guardrails, safety nets, and tailoring prompts from upstream Resume-Matcher:

- `src/resume/engine/schemas.py` — Derived from `apps/backend/app/schemas/models.py`, `refinement.py`, and `writing_report.py`; decoupled from FastAPI/SQLAlchemy/LiteLLM and extended with native `TailoringResult` and `ATSScoreRecord`.
- `src/resume/engine/renderer.py` — Derived from `apps/frontend/components/resume/resume-single-column.tsx`, `styles/_base.module.css`, `styles/_tokens.css`, `styles/swiss-single.module.css`, `lib/types/template-settings.ts`, `lib/utils/skill-groups.ts`, and `lib/print/running-header.ts`; ported to standalone Python HTML/CSS + Playwright PDF rendering.
- `src/resume/engine/text_match.py` — Derived from `apps/backend/app/services/text_match.py`.
- `src/resume/engine/ats.py` — Derived from `apps/backend/app/services/ats.py`; adapted for standalone execution without FastAPI or external parser dependencies.
- `src/resume/engine/resume_preservation.py` — Derived from `apps/backend/app/services/resume_preservation.py`; adapted to native schemas.
- `src/resume/engine/safety_nets.py` — Derived from `apps/backend/app/services/safety_nets.py`; adapted to native engine imports.
- `src/resume/engine/writing_quality.py` — Derived from `apps/backend/app/services/writing_quality.py`; adapted to native engine imports.
- `src/resume/engine/keyword_forcing.py` — Derived from `apps/backend/app/services/keyword_forcing.py`; adapted to direct OpenRouter LLM client.
- `src/resume/engine/prompts.py` — Derived from `apps/backend/app/prompts/templates.py`, `refinement.py`, and `writing.py`; trimmed to core tailoring and keyword-extraction prompts.
- `src/resume/engine/tailor.py` — Derived from `apps/backend/app/services/improver.py`, `refiner.py`, and `tailoring.py`; consolidated into a linear async pipeline calling OpenRouter directly without external HTTP services or proxy processes.
- `src/resume/engine/cover_letter.py` — Derived from `apps/backend/app/services/cover_letter.py` and `apps/backend/app/prompts/templates.py`; adapted for native execution over `(tailored_resume, raw_jd)` with OpenRouter usage tracking and anti-hallucination constraints.
- `src/resume/engine/interview_prep.py` — Derived from `apps/backend/app/services/interview_prep.py`, `apps/backend/app/prompts/templates.py`, and `apps/backend/app/schemas/models.py`; adapted for native execution over `(tailored_resume, raw_jd)` with ATS missing-keyword focus and OpenRouter usage tracking.

### Trademark Notice

In accordance with Section 6 of the Apache License, Version 2.0, the name "Resume-Matcher" is used solely for reasonable and customary attribution of origin and is not used as a brand or trademark of `job-agent`.
