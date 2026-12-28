"""Catálogo modular de playbooks ATS por domínio/família para a etapa ``apply``.

Arquitetura em 2 camadas (prefix-cache friendly):
- Camada 1: ``_ULTRAFAST_SYSTEM_EXTENSION`` permanece estático e enxuto (invariantes universais).
- Camada 2: ``ATS_PLAYBOOKS`` fornece receitas concisas (~140-230 tokens) injetadas:
  * Via A (zero-step): 1 bloco no final da task quando ``canonical_url`` já cai em host conhecido.
  * Via B (append-only): injeção reativa 1x via ``_ATSPlaybookGuard`` em redirects/OOPIFs
    ou sob demanda pela tool ``get_ats_playbook(host)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


@dataclass(frozen=True, slots=True)
class ATSPlaybook:
    """Metadados declarativos, marcadores e receita operacional de uma família ATS."""

    family: str
    display_name: str
    host_patterns: tuple[str, ...]
    uses_saved_profile: bool
    supports_pdf_upload: bool
    one_click_submit_risk: bool
    playbook_text: str
    already_applied_markers: tuple[str, ...] = ()
    expired_markers: tuple[str, ...] = ()
    confirmation_markers: tuple[str, ...] = ()
    fresh_submission_markers: tuple[str, ...] = ()
    session_cookies_hint: tuple[str, ...] = ()
    url_normalizer: Callable[[str], str] | None = None


def _normalize_geekhunter_url(url: str) -> str:
    """Remove ``view=true`` de URLs de vaga da GeekHunter para revelar o formulário inline."""
    raw = (url or "").strip()
    if not raw:
        return raw
    parts = urlsplit(raw)
    host = (parts.hostname or "").strip().lower()
    if not (host == "geekhunter.com" or host.endswith(".geekhunter.com")):
        return raw
    if not parts.query:
        return raw
    # Aplica na página de vaga (/jobs/...) ou quando view=true está presente.
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    filtered = [
        (k, v)
        for (k, v) in pairs
        if not (k.strip().lower() == "view" and v.strip().lower() == "true")
    ]
    if len(filtered) == len(pairs):
        return raw
    new_query = urlencode(filtered, doseq=True)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


ATS_PLAYBOOKS: dict[str, ATSPlaybook] = {
    "greenhouse": ATSPlaybook(
        family="greenhouse",
        display_name="Greenhouse",
        host_patterns=("job-boards.greenhouse.io", "boards.greenhouse.io", ".greenhouse.io"),
        uses_saved_profile=False,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- Embed `?gh_jid=`/`iframe#grnhse_iframe`: `tid = iframe_target('job-boards.greenhouse.io')` + `js(..., target_id=tid)` + `click_at_xy`.\n"
            "- Rode `bu.state(max=30000)` (ignore `g-recaptcha-response*`/`recaptcha/enterprise/anchor`; só HITL se `bframe` `width>200`).\n"
            "- `#country`+`#phone`: `bu.type(country_id, 'Brazil', enter=True)`; valide via `.select__control`/`.iti__br`/`Brazil (+55)` (NUNCA `#country.value`) e digite só DDD+número.\n"
            "- PDF (`#resume`): `cdp('DOM.setFileInputFiles', backendNodeId=resume_id, files=[abs_pdf])`; confirme pelo chip (não reconsulte `#resume`, não confunda com `cover_letter`).\n"
            "- React-Selects (`#question_*`, `#candidate-location`, `#school--0`): digite → `Enter` → valide `.select__single-value` "
            "(não entre em loop em `'This field is required.'` stale; clique `[id*='-option-']` exato). "
            "`School`: EN/PT; se 'No options', vazio se opcional ou HITL se `*`. "
            "Declaração `'use only my own words'`/sem IA: se as respostas vieram de `form_questions` ANSWERED/`open_questions`, marque `'Yes'` sem HITL. "
            "Agrupe campos em lotes no mesmo passo."
        ),
        already_applied_markers=(
            "you have already applied",
            "already applied for this job",
            "você já se candidatou",
        ),
        expired_markers=(
            "sorry, we couldn't find anything here",
            "this job is no longer available",
            "the job you are looking for is no longer open",
            "page not found",
        ),
        confirmation_markers=(
            "thank you for applying",
            "application submitted",
            "your application has been received",
            "we have received your application",
        ),
        fresh_submission_markers=(
            "thank you for applying",
            "application submitted",
            "your application has been received",
            "we have received your application",
        ),
    ),
    "workable": ATSPlaybook(
        family="workable",
        display_name="Workable",
        host_patterns=("apply.workable.com", ".workable.com"),
        uses_saved_profile=False,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- Clique em `'Apply for this job'` e rode `bu.state(max=30000)`.\n"
            "- Confira `button[aria-label*='Change country for phone number']` (no AX-tree já mostra `Brazil (+55)`; "
            "se não for `+55`, altere antes de digitar o telefone).\n"
            "- ATENÇÃO ao upload: o 1º `input[type=file]` é `Photo` e o 2º é `Resume`. Use SEMPRE "
            "`cdp('DOM.setFileInputFiles', backendNodeId=<resume_id>, files=[abs_pdf])` (NUNCA `upload_file('input[type=\"file\"]', ...)`).\n"
            "- Verifique perguntas abertas e pretensão salarial em USD (`search_saved_answers` / `record_open_question`) antes de finalizar."
        ),
        already_applied_markers=(
            "you have already applied for this job",
            "already applied",
        ),
        expired_markers=(
            "this job is no longer available",
            "job not found",
            "no longer accepting applications",
        ),
        confirmation_markers=(
            "your application has been submitted",
            "application submitted",
            "thanks for applying",
        ),
        fresh_submission_markers=(
            "your application has been submitted",
            "application submitted",
            "thanks for applying",
        ),
    ),
    "linkedin": ATSPlaybook(
        family="linkedin",
        display_name="LinkedIn Easy Apply",
        host_patterns=("www.linkedin.com", "linkedin.com", ".linkedin.com"),
        uses_saved_profile=False,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- Use `bu.state(max=30000)` ou clique direto em `'Candidatura simplificada'`/`'Candidate-se'`. "
            "Se abrir aba externa, chame `list_tabs()` + `switch_tab()` imediatamente (ignore o modal 'Concluiu sua candidatura?').\n"
            "- Etapa Currículo: o `<input type=\"file\">` só entra no DOM APÓS clicar em `'Carregar currículo'`/`'Upload resume'`; "
            "depois chame `bu.state(max=30000)` e use `cdp('DOM.setFileInputFiles', backendNodeId=id, files=[abs_pdf])`, "
            "confirmando o rádio do novo `.pdf` como `checked`.\n"
            "- Rádios customizados (`Target hidden` / mesmo aria-label): clique no `<label>` correspondente dentro de `[role=\"dialog\"]` via `js(...)` e confirme `checked`.\n"
            "- SEGURANÇA em `'Revise sua candidatura'`: NUNCA tente desmarcar a checkbox opcional `'Siga a empresa ...'` "
            "(é `0x0px`, dá `Target hidden`, desperdiça passos e já causou envio acidental). Confira os dados + PDF e aplique a regra de `auto_submit`."
        ),
        already_applied_markers=(
            "candidatura enviada",
            "você se candidatou",
            "candidatou-se há",
        ),
        expired_markers=(
            "não aceita mais candidaturas",
            "no longer accepting applications",
            "esta vaga não está mais disponível",
        ),
        confirmation_markers=(
            "sua candidatura foi enviada",
            "candidatura enviada agora",
            "candidatura enviada — agora",
            "application sent",
            "your application was sent",
        ),
        fresh_submission_markers=(
            "sua candidatura foi enviada",
            "candidatura enviada agora",
            "candidatura enviada — agora",
            "application sent",
            "your application was sent",
        ),
    ),
    "glassdoor": ATSPlaybook(
        family="glassdoor",
        display_name="Glassdoor",
        host_patterns=("www.glassdoor.com.br", "www.glassdoor.com", ".glassdoor.com.br", ".glassdoor.com"),
        uses_saved_profile=False,
        supports_pdf_upload=False,
        one_click_submit_risk=False,
        playbook_text=(
            "- Diferencie `button[data-test=\"applyButton\"]` ('Candidatura rápida' / 'Candidate-se no site da empresa') "
            "de `'Salvar vaga'` — nunca clique em Salvar.\n"
            "- Se exibir `'Você se candidatou'` / `'Você já se candidatou'` / `'Candidatou-se'`, chame imediatamente `mark_already_applied` (NUNCA `mark_job_expired`).\n"
            "- Feche eventual modal de alerta de vagas (`[role=\"dialog\"]`) antes de clicar. Há 2 `button[data-test=\"applyButton\"]`: "
            "localize via `js(...)` o botão visível no viewport (`elementFromPoint(cx, cy)`) e execute `click_at_xy(cx, cy)` "
            "(ou `bu.click`) + `wait_for_load()` + `list_tabs()` NO MESMO PASSO (`bu.click` frequentemente reporta `no change` mesmo tendo aberto nova aba).\n"
            "- Se a nova aba abrir em `about:blank`, faça `switch_tab(tid)` + `wait_for_load()`. "
            "Se aparecer `'Humans only'` / `'Security | Glassdoor'` (Cloudflare), chame `request_human_review` imediatamente."
        ),
        already_applied_markers=(
            "você se candidatou",
            "você já se candidatou",
            "candidatou-se",
            "already applied",
            "you have already applied to this job",
        ),
        expired_markers=(
            "esta vaga expirou",
            "vaga encerrada",
            "this job has expired",
            "no longer available on glassdoor",
        ),
        confirmation_markers=(
            "sua candidatura foi enviada",
            "application submitted",
            "smart-apply-action=post_apply",
        ),
        fresh_submission_markers=(
            "sua candidatura foi enviada",
            "application submitted",
            "smart-apply-action=post_apply",
        ),
    ),
    "smartapply": ATSPlaybook(
        family="smartapply",
        display_name="SmartApply Indeed",
        host_patterns=("smartapply.indeed.com", ".indeed.com", "indeed.com"),
        uses_saved_profile=False,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- Fluxo em 4 telas fixas:\n"
            "  1. `profile-location`: preencha CEP (`#location-fields-postal-code-input`) com `personal.zip_code` SEM hífen → `Continuar`.\n"
            "  2. `resume-selection`: `cdp('DOM.setFileInputFiles', backendNodeId=<file_id>, files=[abs_pdf])` → confirme o rádio do novo `.pdf` → `Continuar`.\n"
            "  3. `questions`: campos numéricos/salário (`#number-input-*`) exigem INTEIRO sem vírgula nem ponto (ex.: `3500`, nunca `3500,00`); "
            "campo `'Documento'` (CPF para candidatos brasileiros): preencha com `personal.cpf` se estiver definido no perfil (ou acione `request_human_review` se `personal.cpf` for `null`); "
            "comboboxes customizados renderizam opções em portal como **`[role=\"menuitemcheckbox\"]`** (NÃO `[role=\"option\"]`).\n"
            "  4. `review-module`: aguarde `wait_for_network_idle()` pois `'Enviar sua candidatura'` inicia `disabled` por 1-2s. "
            "Ignore rodapé passivo reCAPTCHA e, com `auto_submit=True`, ignore o aviso padrão de Termos/Privacidade/transmissão do Indeed/Glassdoor acima do botão de envio."
        ),
        already_applied_markers=(
            "você se candidatou",
            "você já se candidatou",
            "already applied",
            "you have already applied to this job",
        ),
        expired_markers=(
            "esta vaga expirou",
            "this job has expired",
            "vaga encerrada",
        ),
        confirmation_markers=(
            "sua candidatura foi enviada",
            "application submitted",
            "/post-apply",
            "smart-apply-action=post_apply",
        ),
        fresh_submission_markers=(
            "sua candidatura foi enviada",
            "application submitted",
            "/post-apply",
            "smart-apply-action=post_apply",
        ),
    ),
    "inhire": ATSPlaybook(
        family="inhire",
        display_name="InHire",
        host_patterns=("form-app.inhire.app", ".inhire.app", "inhire.app"),
        uses_saved_profile=False,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- Use `bu.state(max=30000)` direto (a JD longa acima do formulário sempre causa `cut here`).\n"
            "- Se houver OOPIF `form-app.inhire.app`: `tid = iframe_target('form-app.inhire.app')` + `js(..., target_id=tid)` + `click_at_xy(iframe_x + el_x, iframe_y + el_y)`.\n"
            "- Rádios (`data-component-name=\"Radio\"`): clique `.closest('label')` via `js(...)` e confirme `checked === true`.\n"
            "- Dropdowns dependentes `#country` → `#district`: abra `#country` → clique `span[title=\"Brasil (BR)\"]` via `js(...)` → "
            "confirme `#district` (`Cidade *`) habilitado → abra, digite a cidade em `input[placeholder=\"Pesquisar\"]` e clique "
            "`span[title=\"<Cidade> - <UF>\"]`.\n"
            "- Upload PDF: `cdp('DOM.setFileInputFiles', backendNodeId=<resume_id>, files=[abs_pdf])`.\n"
            "- Em `auto_submit=True`, responda quizzes técnicos básicos no `form-app.inhire.app` (sem HITL) e priorize `'Consigo aplicar de forma autônoma'` se o perfil dominar ao menos 1 tech listada.\n"
            "- Há 2 botões `'Continuar inscrição'` (um oculto/disabled): use o com `disabled === false && offsetWidth > 0`. "
            "Se exigir CPF obrigatório, use `personal.cpf` quando definido; se `personal.cpf` for `null` → `request_human_review`."
        ),
        already_applied_markers=(
            "você já se candidatou",
            "já existe uma inscrição",
            "inscrição já realizada",
        ),
        expired_markers=(
            "vaga encerrada",
            "vaga não encontrada",
            "esta oportunidade não está mais disponível",
        ),
        confirmation_markers=(
            "inscrição feita com sucesso",
            "inscricao feita com sucesso",
            "você se inscreveu na vaga",
            "voce se inscreveu na vaga",
            "em breve iremos entrar em contato",
        ),
        fresh_submission_markers=(
            "inscrição feita com sucesso",
            "inscricao feita com sucesso",
            "você se inscreveu na vaga",
            "voce se inscreveu na vaga",
            "em breve iremos entrar em contato",
        ),
    ),
    "gupy": ATSPlaybook(
        family="gupy",
        display_name="Gupy",
        host_patterns=("portal.gupy.io", ".gupy.io", "gupy.io"),
        uses_saved_profile=True,
        supports_pdf_upload=False,
        one_click_submit_risk=False,
        playbook_text=(
            "- Usa currículo salvo na Gupy (sem upload de PDF — não procure `input[type=file]`).\n"
            "- Clique `'Candidatar-se'`. Se `/candidates/signin` → `request_human_review`. "
            "Se `/candidates/not-found` ou `'Ops! Não encontramos a página'`/404 → `mark_job_expired`.\n"
            "- Em `'Dados adicionais'`, os 2 rádios (indicação/funcionário) já vêm `'Não'`; confira e clique `'Salvar e continuar'`.\n"
            "- Em `'Perguntas criadas pela empresa'`, se os campos já vierem pré-preenchidos e `disabled` com `'Salvar e continuar'` habilitado, "
            "avance normalmente (sem HITL). Se toda a candidatura já estiver enviada/travada (`'Acompanhar candidatura'`), chame `mark_already_applied`.\n"
            "- Em `'Apresente-se!'`, priorize `'Personalizar a minha candidatura'` (apresentação curta e verídica): "
            "`auto_submit=True` → `'Finalizar candidatura'`; `auto_submit=False` → `request_human_review` antes de finalizar."
        ),
        already_applied_markers=(
            "acompanhar candidatura",
            "você já está participando",
            "já se candidatou",
            "ver andamento da candidatura",
        ),
        expired_markers=(
            "ops! não encontramos a página que você está procurando",
            "vaga encerrada",
            "inscrições encerradas",
            "/candidates/not-found",
        ),
        confirmation_markers=(
            "candidatura finalizada!",
            "candidatura finalizada",
            "/curriculum/reproved",
            "já tem uma atualização para a sua candidatura",
        ),
        fresh_submission_markers=(
            "candidatura finalizada!",
            "candidatura finalizada",
            "/curriculum/reproved",
            "já tem uma atualização para a sua candidatura",
        ),
        session_cookies_hint=("candidate_secure_token", "candidate_logged_in"),
    ),
    "solides": ATSPlaybook(
        family="solides",
        display_name="Sólides",
        host_patterns=(
            "perfil.vagas.solides.com.br",
            "auth.vagas.solides.com.br",
            ".vagas.solides.com.br",
            "vagas.solides.com.br",
            ".solides.com.br",
            "solides.com.br",
        ),
        uses_saved_profile=True,
        supports_pdf_upload=False,
        one_click_submit_risk=False,
        playbook_text=(
            "- Clique em `'Quero me candidatar'`. Se redirecionar para `auth.vagas.solides.com.br`, chame `request_human_review` (sessão Keycloak dura ~3h).\n"
            "- No modal `'Você está a 1 passo da sua candidatura'`, clique em `'Revisar'`.\n"
            "- Em `perfil.vagas.solides.com.br/curriculo?vacancyId=...`: usa perfil salvo em 4 abas (`Sobre` → `Experiências` → `Habilidades` → `Outras`), "
            "SEM upload de PDF por vaga! ARMADILHA: `input#userPhotoInput` (`image/png, image/jpeg`) é FOTO de perfil — NUNCA envie PDF nele!\n"
            "- Se aparecer modal `'Vaga afirmativa'` ou perguntas exclusivas sem resposta no perfil, chame `request_human_review`. "
            "Avance com `'Avançar'` (evite `'Salvar currículo'` global sem necessidade) e pare antes do envio final se `auto_submit=False`."
        ),
        already_applied_markers=(
            "você já se candidatou",
            "candidatura já realizada",
            "acompanhar candidatura",
        ),
        expired_markers=(
            "vaga encerrada",
            "vaga não encontrada",
            "esta vaga não está mais disponível",
        ),
        confirmation_markers=(
            "candidatura realizada com sucesso",
            "candidatura enviada com sucesso",
        ),
        fresh_submission_markers=(
            "candidatura realizada com sucesso",
            "candidatura enviada com sucesso",
        ),
        session_cookies_hint=("refreshToken",),
    ),
    "jobbol": ATSPlaybook(
        family="jobbol",
        display_name="Jobbol",
        host_patterns=("www.jobbol.com.br", ".jobbol.com.br", "jobbol.com.br"),
        uses_saved_profile=True,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- Se exibir Cloudflare Turnstile (`'Verificando se você é humano'`, `'Um momento'`) ou tela de login, chame `request_human_review`.\n"
            "- Na página `/vaga/...`, clique em `'QUERO ME CANDIDATAR'` (`a[href^=\"/candidatura/\"]`). "
            "ARMADILHA: existe um `input#reportProvas` oculto (denúncia) — NUNCA faça upload na página `/vaga/...`!\n"
            "- Em `/candidatura/...`, cheque primeiro `'VOCÊ JÁ SE CANDIDATOU A ESTA VAGA'` → `mark_already_applied`. "
            "Confira `#celular` (só DDD+número, sem `+55`). HONEYPOT: NUNCA preencha `input#jbcx`!\n"
            "- Selecione o rádio `#opcaoAnexo` (`'Anexar o currículo que eu já tenho'`) → suba o PDF adaptado em `#arquivoCurriculo` "
            "via `cdp('DOM.setFileInputFiles', backendNodeId=<arquivoCurriculo_id>, files=[abs_pdf])` → confirme o nome do PDF → "
            "pare antes de `button#btnEnviar` (`'ENVIAR CANDIDATURA'`) quando `auto_submit=False`."
        ),
        already_applied_markers=(
            "você já se candidatou a esta vaga",
            "não é preciso enviar de novo",
        ),
        expired_markers=(
            "vaga expirada",
            "vaga encerrada",
            "vaga não encontrada",
        ),
        confirmation_markers=(
            "candidatura enviada com sucesso",
            "sua candidatura foi enviada",
            "sua candidatura está registrada",
            "candidatura registrada",
            "/candidatura-confirmada/",
        ),
        fresh_submission_markers=(
            "candidatura enviada",
            "sua candidatura está registrada",
            "/candidatura-confirmada/",
            "você já se candidatou a esta vaga",
        ),
        session_cookies_hint=("JBSID",),
    ),
    "geekhunter": ATSPlaybook(
        family="geekhunter",
        display_name="GeekHunter",
        host_patterns=("www.geekhunter.com", ".geekhunter.com", "geekhunter.com"),
        uses_saved_profile=True,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- CRÍTICO: se a URL contiver `?view=true`, navegue imediatamente para a mesma URL SEM `view=true` (`goto_url(...)`) "
            "— `?view=true` oculta todo o formulário!\n"
            "- Não tente editar `input[name=\"email\"]` (`disabled`). Confira `name`, `phone` (`+55`), `linkedin`.\n"
            "- Sobrescreva o currículo do perfil anexando o PDF adaptado em `input[name=\"resume\"]` via `cdp('DOM.setFileInputFiles', ...)`.\n"
            "- Preencha `salaryExpectation.CLT` com `salary.target` (CLT) e `salaryExpectation.PJ` com `salary.pj_target` (PJ, ou `salary.target` se `pj_target` for null).\n"
            "- Checkbox de termos (`input.chakra-checkbox__input`, `1x1px`, dá `Target hidden`): clique no `<label>` pai via "
            "`js(\"document.querySelector('input.chakra-checkbox__input')?.closest('label')?.click()\")` e confirme `checked === true`.\n"
            "- Com `auto_submit=False`, chame `request_human_review` ANTES de clicar em `'Candidatar para a vaga'`."
        ),
        already_applied_markers=(
            "você já se candidatou",
            "candidatura já enviada",
            "já candidatado",
        ),
        expired_markers=(
            "404 page not found",
            "vaga encerrada",
            "esta vaga não está mais disponível",
        ),
        confirmation_markers=(
            "candidatura enviada com sucesso",
            "sua candidatura foi enviada",
            "obrigado pela sua candidatura",
            "você acabou de se candidatar",
            "flow=applyconfirmation",
        ),
        fresh_submission_markers=(
            "candidatura enviada com sucesso",
            "sua candidatura foi enviada",
            "obrigado pela sua candidatura",
            "você acabou de se candidatar",
            "flow=applyconfirmation",
        ),
        url_normalizer=_normalize_geekhunter_url,
    ),
    "infojobs": ATSPlaybook(
        family="infojobs",
        display_name="InfoJobs",
        host_patterns=("www.infojobs.com.br", "login.infojobs.com.br", ".infojobs.com.br", "infojobs.com.br"),
        uses_saved_profile=True,
        supports_pdf_upload=False,
        one_click_submit_risk=True,
        playbook_text=(
            "- Usa currículo salvo no perfil InfoJobs (sem upload de PDF). Se cair em `LoginProducts.aspx`/`login.infojobs.com.br`, chame `request_human_review`.\n"
            "- 5 BOTÕES ISCA: NUNCA clique em `a.js_btnApplySimilar` ('Outras vagas similares')! Use EXCLUSIVAMENTE `a.js_btApplyVacancy` (`'CANDIDATAR-ME'`).\n"
            "- RISCO 1-CLICK SUBMIT: ANTES de clicar em `a.js_btApplyVacancy`, inspecione via `js(...)` o atributo "
            "`data-haskillerquestions` (`document.querySelector('a.js_btApplyVacancy')?.getAttribute('data-haskillerquestions')`). "
            "Se for `'False'` e `auto_submit=False`: NÃO CLIQUE — chame imediatamente `request_human_review` (envio imediato 1-click!).\n"
            "- Se for `'True'`: clique `a.js_btApplyVacancy` para expandir as killer questions inline, responda os rádios Bootstrap "
            "(`input.custom-control-input` tem `opacity:0` → clique `<label class=\"custom-control-label\">` via `js(...)`) e pare ANTES "
            "de `'CONCLUIR CANDIDATURA'` quando `auto_submit=False`."
        ),
        already_applied_markers=(
            "você já se candidatou",
            "candidatura enviada em",
            "já candidatado",
        ),
        expired_markers=(
            "vaga encerrada",
            "esta vaga não está mais disponível",
            "vaga expirada",
        ),
        confirmation_markers=(
            "candidatura realizada com sucesso",
            "sua candidatura foi enviada",
        ),
        fresh_submission_markers=(
            "candidatura realizada com sucesso",
            "sua candidatura foi enviada",
        ),
        session_cookies_hint=("ASP.NET_SessionId", "idsrv.session"),
    ),
    "workatastartup": ATSPlaybook(
        family="workatastartup",
        display_name="Work at a Startup (YC)",
        host_patterns=("www.workatastartup.com", ".workatastartup.com", "workatastartup.com"),
        uses_saved_profile=True,
        supports_pdf_upload=False,
        one_click_submit_risk=False,
        playbook_text=(
            "- Usa perfil/currículo salvo na conta YC (sem upload de PDF). Ignore `'Chat with YC Agent'` e `'Save job'`.\n"
            "- Se a URL for de empresa (`/companies/<slug>`), abra a vaga específica `/jobs/<id>` correspondente ao título (ou HITL se ambíguo).\n"
            "- Em `/jobs/<id>`, clique `a.company-action` (`'Apply'`) → aguarde modal `.waas-apply-v3`.\n"
            "- Escreva mensagem curta, verídica e personalizada em inglês (`>= 50` chars) em `textarea#apply-message` com base no `perfil.json` + JD.\n"
            "- NUNCA marque `#apply-open-to-relocation` (altera o perfil global na YC!); se houver restrição de localização, chame `request_human_review`. "
            "Confirme `'Send'` habilitado e chame `request_human_review` quando `auto_submit=False`."
        ),
        already_applied_markers=(
            "you already applied",
            "message sent",
        ),
        expired_markers=(
            "job not found",
            "no longer accepting applications",
            "page not found",
        ),
        confirmation_markers=(
            "application sent",
            "your message has been sent",
        ),
        fresh_submission_markers=(
            "application sent",
            "message sent",
        ),
    ),
    "catho": ATSPlaybook(
        family="catho",
        display_name="Catho",
        host_patterns=("www.catho.com.br", ".catho.com.br", "catho.com.br"),
        uses_saved_profile=True,
        supports_pdf_upload=False,
        one_click_submit_risk=True,
        playbook_text=(
            "- Usa currículo salvo na conta Catho (sem upload de PDF). Ignore `<textarea name=\"report-job-message\">` oculto e badges decorativos.\n"
            "- Se pedir login/senha, chame `request_human_review` imediatamente.\n"
            "- ALERTA CRÍTICO 1-CLICK SUBMIT: em vagas `CANDIDATURA FÁCIL`, clicar em `'Quero me candidatar'` "
            "(`form#form-apply-simple button[data-apply=\"normal\"]`) envia IMEDIATAMENTE `POST /apply` sem tela de confirmação!\n"
            "- Com `auto_submit=False`: verifique via `js(...)` se existe `form#form-apply-simple button[data-apply=\"normal\"]`; "
            "NUNCA CLIQUE NELE — chame imediatamente `request_human_review(reason=\"Catho Candidatura Fácil é envio imediato 1-click usando o currículo salvo no perfil; aguardando aprovação humana para enviar.\", current_url=...)`."
        ),
        already_applied_markers=(
            "você já se candidatou",
            "currículo enviado",
            "candidatura enviada",
            "já candidatado",
        ),
        expired_markers=(
            "vaga expirada",
            "esta vaga não está mais disponível",
            "vaga encerrada",
            "ops! vaga não encontrada",
        ),
        confirmation_markers=(
            "currículo enviado com sucesso",
            "curriculo enviado com sucesso",
        ),
        fresh_submission_markers=(
            "currículo enviado com sucesso",
            "curriculo enviado com sucesso",
            "candidatura enviada",
        ),
    ),
    "ashby": ATSPlaybook(
        family="ashby",
        display_name="Ashby",
        host_patterns=("jobs.ashbyhq.com", ".ashbyhq.com", "ashbyhq.com"),
        uses_saved_profile=False,
        supports_pdf_upload=True,
        one_click_submit_risk=False,
        playbook_text=(
            "- Abra a aba `'Application'` se ainda estiver em `'Overview'` e rode `bu.state(max=30000)`.\n"
            "- Upload PDF: use `cdp('DOM.setFileInputFiles', backendNodeId=<resume_id>, files=[abs_pdf])` no input de currículo e aguarde o autofill/upload concluir.\n"
            "- Rádios customizados (ex.: Yes/No): se `bu.click` retornar `Target hidden`, clique no `<label>` ou botão pai via `js(...)` e confirme `checked`.\n"
            "- Em `auto_submit=True`, clique em `'Submit Application'` e aguarde a mensagem `'Your application was successfully submitted'`."
        ),
        already_applied_markers=(
            "already applied",
            "you have already applied",
        ),
        expired_markers=(
            "job not found",
            "this job posting is no longer active",
            "no longer accepting applications",
        ),
        confirmation_markers=(
            "your application was successfully submitted",
            "application was successfully submitted",
            "application submitted",
            "thank you for applying",
        ),
        fresh_submission_markers=(
            "your application was successfully submitted",
            "application was successfully submitted",
            "application submitted",
            "thank you for applying",
        ),
    ),
}

_FAMILY_ALIASES: dict[str, str] = {
    "gh": "greenhouse",
    "greenhouse": "greenhouse",
    "workable": "workable",
    "linkedin": "linkedin",
    "linkedin_easy_apply": "linkedin",
    "glassdoor": "glassdoor",
    "indeed": "smartapply",
    "smartapply": "smartapply",
    "smartapply_indeed": "smartapply",
    "inhire": "inhire",
    "gupy": "gupy",
    "solides": "solides",
    "sólides": "solides",
    "jobbol": "jobbol",
    "geekhunter": "geekhunter",
    "infojobs": "infojobs",
    "yc": "workatastartup",
    "waas": "workatastartup",
    "workatastartup": "workatastartup",
    "work_at_a_startup": "workatastartup",
    "catho": "catho",
    "ashby": "ashby",
    "ashbyhq": "ashby",
}


def _host_matches_pattern(host: str, pattern: str) -> bool:
    pat = pattern.strip().lower()
    if not pat or not host:
        return False
    if pat.startswith("."):
        return host == pat[1:] or host.endswith(pat)
    return host == pat


def match_ats_family(url_or_host: str | None) -> str | None:
    """Resolve a família ATS a partir de URL completa, hostname, embed `?gh_jid=` ou apelido."""
    raw = (url_or_host or "").strip()
    if not raw:
        return None
    lowered = raw.lower()
    if lowered in _FAMILY_ALIASES:
        return _FAMILY_ALIASES[lowered]

    parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").strip().lower()
    query_lower = (parsed.query or "").lower()

    # Embed Greenhouse em domínio próprio da empresa (?gh_jid=...)
    if "gh_jid=" in query_lower:
        return "greenhouse"

    if host:
        # Prioriza padrões mais específicos primeiro (ex.: smartapply.indeed.com, form-app.inhire.app)
        for family, pb in ATS_PLAYBOOKS.items():
            for pattern in pb.host_patterns:
                if not pattern.startswith(".") and _host_matches_pattern(host, pattern):
                    return family
        for family, pb in ATS_PLAYBOOKS.items():
            for pattern in pb.host_patterns:
                if pattern.startswith(".") and _host_matches_pattern(host, pattern):
                    return family

    # Sem fallback por path/fragmento para evitar falsos positivos em URLs arbitrárias.
    if "://" not in raw and "/" not in raw and "." not in raw:
        normalized_name = "_".join(lowered.replace("-", " ").split())
        if normalized_name in _FAMILY_ALIASES:
            return _FAMILY_ALIASES[normalized_name]
    return None


def get_ats_playbook(url_or_host: str | None) -> ATSPlaybook | None:
    """Retorna o ``ATSPlaybook`` correspondente à URL, host ou família, ou ``None``."""
    family = match_ats_family(url_or_host)
    if not family:
        return None
    return ATS_PLAYBOOKS.get(family)


def normalize_ats_url(url: str) -> str:
    """Aplica normalização determinística pré-navegação do ATS quando configurada (ex.: GeekHunter `?view=true`)."""
    raw = (url or "").strip()
    if not raw:
        return raw
    pb = get_ats_playbook(raw)
    if pb is not None and pb.url_normalizer is not None:
        return pb.url_normalizer(raw)
    return raw


def format_ats_playbook_block(
    playbook: ATSPlaybook,
    *,
    auto_submit: bool | None = None,
) -> str:
    """Formata o bloco compacto de playbook ATS para injeção na task (Via A) ou no tool_return (Via B)."""
    if playbook.supports_pdf_upload and playbook.uses_saved_profile:
        cv_mode = "híbrido (perfil salvo + upload PDF adaptado)"
    elif playbook.supports_pdf_upload:
        cv_mode = "upload PDF por vaga"
    else:
        cv_mode = "currículo salvo no perfil (SEM upload de PDF)"

    risk_flag = " | RISCO 1-CLICK SUBMIT: SIM" if playbook.one_click_submit_risk else ""
    mode_note = ""
    if playbook.one_click_submit_risk and auto_submit is False:
        mode_note = " (auto_submit=False: NUNCA dispare envio 1-click; acione request_human_review)"

    return (
        f"[PLAYBOOK ATS: {playbook.display_name} ({playbook.family})]\n"
        f"Modo currículo: {cv_mode}{risk_flag}{mode_note}\n"
        f"{playbook.playbook_text}"
    )


def _dedupe_markers(items: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        norm = item.strip().casefold()
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return tuple(out)


def all_submission_confirmation_markers() -> tuple[str, ...]:
    return _dedupe_markers(
        [m for pb in ATS_PLAYBOOKS.values() for m in pb.confirmation_markers]
    )


def all_fresh_submission_markers() -> tuple[str, ...]:
    return _dedupe_markers(
        [m for pb in ATS_PLAYBOOKS.values() for m in pb.fresh_submission_markers]
    )


def all_already_applied_markers() -> tuple[str, ...]:
    return _dedupe_markers(
        [m for pb in ATS_PLAYBOOKS.values() for m in pb.already_applied_markers]
    )


def all_expired_markers() -> tuple[str, ...]:
    return _dedupe_markers(
        [m for pb in ATS_PLAYBOOKS.values() for m in pb.expired_markers]
    )
