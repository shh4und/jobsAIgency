"""Testes de auditoria para filtragem de localidade/modalidade e descarte de URLs não-vaga."""

from __future__ import annotations

import unittest

import httpx

from src.config import CandidateProfile
from src.ingestion.link_resolver import (
    LinkResolver,
    extract_links,
    is_job_url,
    should_discard_url,
)
from src.triage.classifier import (
    check_hard_disqualifiers,
    detect_location_work_model_violation,
)


def _make_profile(
    *,
    work_models: list[str] | None = None,
    hybrid_cities: list[str] | None = None,
    onsite_cities: list[str] | None = None,
    willing_to_relocate: bool = False,
) -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "target_seniority": ["Junior", "Pleno", "Mid-Level"],
            "personal": {
                "full_name": "Candidato Teste",
                "email": "teste@example.com",
                "phone": "+5579999999999",
                "city": "Itabaiana",
                "state": "SE",
                "country": "Brasil",
                "zip_code": "49500-000",
            },
            "links": {
                "github": "https://github.com/candidato",
                "linkedin": "https://linkedin.com/in/candidato",
            },
            "tech_stack": {
                "primary_role": "Backend Software Engineer",
                "seniority": "junior",
                "total_years_of_experience": 2,
                "skills": [
                    {"name": "Python", "years_of_experience": 2, "level": "advanced"},
                ],
            },
            "languages": [{"language": "Português", "proficiency": "native"}],
            "salary": {"currency": "BRL", "period": "monthly", "minimum": 3000, "target": 5000},
            "location": {
                "current_location": "Itabaiana, SE, Brasil",
                "work_models": work_models if work_models is not None else ["remote", "hybrid", "onsite"],
                "hybrid_cities": hybrid_cities if hybrid_cities is not None else ["Aracaju, SE", "Itabaiana, SE"],
                "onsite_cities": onsite_cities if onsite_cities is not None else ["Aracaju, SE", "Itabaiana, SE"],
                "willing_to_relocate": willing_to_relocate,
            },
            "summary": "Desenvolvedor Backend Python.",
        }
    )


class TestLocationWorkModelAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = _make_profile()

    def test_long_jd_tail_presencial_clause_not_truncated(self) -> None:
        filler = (
            "Sobre a oportunidade: buscamos pessoa desenvolvedora backend Python para atuar com "
            "APIs REST, mensageria, testes automatizados e bancos relacionais em ambiente ágil.\n"
        ) * 35  # > 5000 chars antes do trecho final
        self.assertGreater(len(filler), 4356)
        raw_jd = (
            f"{filler}\n"
            "Informações adicionais:\n"
            "Vaga na modalidade presencial, com base em São Paulo ou Londrina."
        )
        reason = detect_location_work_model_violation(
            "Desenvolvedor Backend Python Pleno", raw_jd, self.profile
        )
        self.assertIsNotNone(reason)
        self.assertIn("presencial", reason or "")

    def test_very_long_jd_over_20k_chars_still_inspects_tail(self) -> None:
        filler = "Descrição detalhada de responsabilidades técnicas em Python e PostgreSQL.\n" * 350
        self.assertGreater(len(filler), 20_000)
        raw_jd = f"{filler}\nRegime de trabalho: Modelo híbrido em Indaiatuba, SP."
        reason = detect_location_work_model_violation(
            "Desenvolvedor Python", raw_jd, self.profile
        )
        self.assertIsNotNone(reason)
        self.assertIn("Indaiatuba", reason or "")

    def test_home_office_benefit_or_hybrid_split_does_not_bypass(self) -> None:
        cases = [
            (
                "auxílio home office em vaga híbrida SP",
                "Desenvolvedor Python Pleno",
                "Modelo híbrido em São Paulo, SP. Benefícios: VR, plano de saúde, auxílio home office.",
            ),
            (
                "ajuda de custo home office em vaga híbrida Barueri",
                "Engenheiro de Software Backend",
                "Regime híbrido - Barueri/SP. Oferecemos ajuda de custo para home office e gympass.",
            ),
            (
                "híbrido com dias de home office e presenciais",
                "Desenvolvedor Backend",
                "Híbrido (2 dias home office e 3 presenciais) em São Paulo, SP.",
            ),
            (
                "híbrido com dias de trabalho remoto e presenciais",
                "Desenvolvedor Backend",
                "Modelo híbrido em Curitiba/PR com 2 dias de trabalho remoto e 3 dias presenciais.",
            ),
            (
                "híbrido definindo presencial e remoto",
                "Desenvolvedor Full Stack",
                "Modalidade: Híbrido (presencial e remoto) em Campinas, SP.",
            ),
            (
                "acesso remoto técnico em vaga presencial",
                "Desenvolvedor Python",
                "Atuação presencial em São Paulo. Trabalhamos com acesso remoto a servidores Linux.",
            ),
            (
                "trabalho remoto negado em vaga presencial",
                "Desenvolvedor Backend",
                "Vaga presencial em São Paulo. Não oferecemos trabalho remoto.",
            ),
        ]
        for label, title, jd in cases:
            with self.subTest(case=label):
                reason = detect_location_work_model_violation(title, jd, self.profile)
                self.assertIsNotNone(reason, f"Deveria rejeitar: {label}")

    def test_remote_only_profile_rejects_hybrid_with_onsite_days(self) -> None:
        remote_only = _make_profile(work_models=["remote"], hybrid_cities=[], onsite_cities=[])
        reason = detect_location_work_model_violation(
            "Desenvolvedor Python",
            "Híbrido (2 dias home office e 3 presenciais) em Aracaju, SE.",
            remote_only,
        )
        self.assertIsNotNone(reason)
        self.assertIn("work_models", reason or "")

    def test_genuine_remote_options_remain_allowed(self) -> None:
        allowed_cases = [
            (
                "100% remota ou híbrida à escolha",
                "Desenvolvedor Backend Pleno",
                "Atuação 100% remota ou híbrida (a sua escolha). Escritório em São Paulo, SP.",
            ),
            (
                "remoto ou híbrido explícito",
                "Engenheiro de Software",
                "Modalidade: Remoto ou Híbrido em São Paulo/SP.",
            ),
            (
                "remote or hybrid EN",
                "Backend Engineer",
                "Work model: Remote or Hybrid in São Paulo, SP.",
            ),
            (
                "100% home office com encontro anual",
                "Desenvolvedor Python",
                "Atuação 100% home office. Encontros presenciais anuais em Curitiba, PR.",
            ),
            (
                "título remoto com integração presencial",
                "Desenvolvedor Python Pleno (Remoto)",
                "Empresa sediada em São Paulo. Integração presencial opcional na primeira semana.",
            ),
            (
                "trabalho remoto com encontro semestral",
                "Desenvolvedor Python",
                "Trabalho remoto em todo o Brasil. Encontro presencial semestral em São Paulo.",
            ),
            (
                "vaga remota com presencial condicional para residentes de SP/Londrina",
                "Forward Deployed Engineer",
                (
                    "Vaga Remota, mas é necessário ter disponibilidade para viagens.\n"
                    + ("Responsabilidades em Python, dados e IA.\n" * 40)
                    + "Informações adicionais: Caso você seja de São Paulo ou Londrina, modalidade presencial."
                ),
            ),
            (
                "híbrido na cidade permitida com auxílio home office",
                "Desenvolvedor Python",
                "Modelo híbrido em Aracaju, SE. Benefícios: auxílio home office e VR.",
            ),
        ]
        for label, title, jd in allowed_cases:
            with self.subTest(case=label):
                reason = detect_location_work_model_violation(title, jd, self.profile)
                self.assertIsNone(reason, f"Não deveria rejeitar ({label}): {reason}")

    def test_remote_header_and_top_card_declarations_not_falsely_rejected(self) -> None:
        remote_only = _make_profile(work_models=["remote"], hybrid_cities=[], onsite_cities=[])
        cases = [
            (
                "LinkedIn Top Card Remoto + cidade + encontro presencial anual",
                "Desenvolvedor Backend Python Pleno",
                (
                    "São Paulo, São Paulo, Brasil\n"
                    "Remoto\n"
                    "Tempo integral\n\n"
                    "Sobre a vaga\n"
                    "Buscamos dev Python. Realizamos um encontro presencial anual de integração em São Paulo."
                ),
            ),
            (
                "Glassdoor Localidade: Remote + optional on-site summit",
                "Backend Engineer",
                (
                    "Localidade: Remote\n\n"
                    "Build APIs in Python and Go. We host an optional on-site summit once a year in São Paulo."
                ),
            ),
            (
                "Glassdoor Localidade: Trabalho remoto + menção a modelo híbrido no corpo",
                "Engenheiro de Software Pleno",
                (
                    "Localidade: Trabalho remoto\n\n"
                    "Atuação 100% flexível. Diferente de equipes em modelo híbrido em São Paulo, "
                    "nosso time atua de forma distribuída."
                ),
            ),
        ]
        for label, title, jd in cases:
            for profile_name, prof in (("default", self.profile), ("remote_only", remote_only)):
                with self.subTest(case=label, profile=profile_name):
                    reason = detect_location_work_model_violation(title, jd, prof)
                    self.assertIsNone(
                        reason,
                        f"Não deveria rejeitar ({label} / {profile_name}): {reason}",
                    )

        # Garantir que cabeçalho Híbrido/Presencial continua rejeitando mesmo com home office no corpo
        self.assertIsNotNone(
            detect_location_work_model_violation(
                "Desenvolvedor Backend Python",
                (
                    "São Paulo, São Paulo, Brasil\n"
                    "Híbrido\n"
                    "Tempo integral\n\n"
                    "Benefícios: VR, plano de saúde, auxílio home office."
                ),
                self.profile,
            )
        )
        self.assertIsNotNone(
            detect_location_work_model_violation(
                "Desenvolvedor Backend Python",
                "Localidade: Presencial - São José do Rio Preto, SP\n\nRequisitos: Python e SQL.",
                self.profile,
            )
        )

    def test_extended_known_cities_and_generic_city_state_patterns(self) -> None:
        rejected_cases = [
            ("São José do Rio Preto, São Paulo, Brasil", "Presencial\nSão José do Rio Preto, São Paulo, Brasil"),
            ("Indaiatuba, SP", "Modelo híbrido em Indaiatuba, SP."),
            ("Pato Branco/PR", "Atuação presencial em Pato Branco/PR."),
            ("Jundiaí - SP", "Vaga híbrida - Jundiaí - SP."),
            ("Bauru/SP", "Presencial em Bauru/SP."),
            ("Piracicaba, SP", "Híbrido em Piracicaba, SP."),
            ("São Carlos - SP", "Presencial em São Carlos - SP."),
            ("Caxias do Sul - RS", "Modelo híbrido em Caxias do Sul - RS."),
            ("Novo Hamburgo, RS", "Atuação presencial em Novo Hamburgo, RS."),
            ("Santos, SP", "Vaga presencial em Santos, SP."),
            ("Contagem, MG", "Modelo híbrido em Contagem, MG."),
            ("Betim - MG", "Vaga presencial em Betim - MG."),
            ("Juiz de Fora, Minas Gerais", "Atuação presencial em Juiz de Fora, Minas Gerais."),
            ("Vila Velha (ES)", "Regime híbrido em Vila Velha (ES)."),
            ("Anápolis - GO", "Vaga presencial em Anápolis - GO."),
            ("Feira de Santana, BA", "Atuação presencial em Feira de Santana, BA."),
            ("Olinda, PE", "Modelo híbrido em Olinda, PE."),
            # Cidades fora da lista fixa detectadas pelo padrão genérico cidade/estado:
            ("Catanduva, SP", "Modalidade presencial em Catanduva, SP."),
            ("Leme/SP", "Regime híbrido - Leme/SP."),
            ("Altamira, Pará, Brasil", "Presencial\nAltamira, Pará, Brasil"),
        ]
        for label, jd in rejected_cases:
            with self.subTest(location=label):
                reason = detect_location_work_model_violation(
                    "Desenvolvedor Python", jd, self.profile
                )
                self.assertIsNotNone(reason, f"Deveria rejeitar localidade: {label}")

    def test_company_hq_and_ambiguous_words_do_not_false_positive(self) -> None:
        # Remota mencionando escritórios em SP/Campinas -> aceita
        self.assertIsNone(
            detect_location_work_model_violation(
                "Desenvolvedor Python",
                "Vaga remota. A empresa possui escritórios em São Paulo, Campinas e Curitiba.",
                self.profile,
            )
        )
        # Híbrida na cidade permitida + escritórios em SP -> aceita
        self.assertIsNone(
            detect_location_work_model_violation(
                "Desenvolvedor Python",
                "Vaga híbrida em Aracaju, SE. Possui escritórios em São Paulo, Campinas.",
                self.profile,
            )
        )
        # Híbrida em cidade do mesmo estado permitido (SE) + bio mencionando escritórios em SP -> aceita
        self.assertIsNone(
            detect_location_work_model_violation(
                "Desenvolvedor Python",
                "Vaga híbrida em Nossa Senhora do Socorro, SE. Possui escritórios em São Paulo, Campinas.",
                self.profile,
            )
        )
        # Híbrida sem cidade permitida, apenas bio com escritórios em SP -> rejeita
        self.assertIsNotNone(
            detect_location_work_model_violation(
                "Desenvolvedor Python",
                "Vaga híbrida. A empresa possui escritórios em São Paulo e Campinas.",
                self.profile,
            )
        )
        # Prefere cidade da modalidade (Indaiatuba) em vez da bio (São Paulo)
        reason_ind = detect_location_work_model_violation(
            "Desenvolvedor Python",
            "Possui escritórios em São Paulo e Campinas. Modalidade presencial em Indaiatuba, SP.",
            self.profile,
        )
        self.assertIsNotNone(reason_ind)
        self.assertIn("Indaiatuba", reason_ind or "")

        # Palavras ambíguas não devem disparar falso positivo quando não há cidade incompatível
        for label, title, jd in [
            (
                "cesta de natal",
                "Desenvolvedor Python",
                "Vaga híbrida. Benefícios: vale refeição, plano de saúde, cesta de natal e day off.",
            ),
            (
                "contagem de estoque e Git / PR",
                "Desenvolvedor Python",
                "Vaga híbrida. Atuação em sistemas de contagem de estoque e revisão de código via Git / PR.",
            ),
            (
                "Desenvolvedor - GO (linguagem)",
                "Desenvolvedor - GO",
                "Vaga híbrida para atuar com Golang, APIs REST e PostgreSQL.",
            ),
            (
                "preposição para",
                "Desenvolvedor Python",
                "Vaga híbrida para trabalhar conosco em equipe multidisciplinar.",
            ),
        ]:
            with self.subTest(case=label):
                self.assertIsNone(
                    detect_location_work_model_violation(title, jd, self.profile),
                    f"Falso positivo em: {label}",
                )

    def test_willing_to_relocate_still_allows(self) -> None:
        relocate_profile = _make_profile(willing_to_relocate=True)
        self.assertIsNone(
            check_hard_disqualifiers(
                "Desenvolvedor Python",
                relocate_profile,
                raw_jd="Presencial\nSão José do Rio Preto, São Paulo, Brasil",
            )
        )


class TestLinkResolverAudit(unittest.IsolatedAsyncioTestCase):
    def test_audited_non_job_urls_are_discarded(self) -> None:
        blocked_urls = [
            "https://github.com/dnxx",
            "https://github.com/dnxx/job-agent",
            "https://www.github.com/candidato",
            "https://indeedemployers.zendesk.com/hc/pt-br",
            "https://support.zendesk.com/hc/en-us/articles/123456",
            "https://tuxcare.workable.com/jobs/6231162/candidates/abc123token",
            "https://www.geekhunter.com/pt/candidates/visibility?flow=applyConfirmation",
            "https://apply.workable.com/tuxcare",
            "https://apply.workable.com/tuxcare/",
            "https://apply.workable.com/",
            "https://carreira.inhire.com.br/carreiras/empresa-x",
            "https://carreira.inhire.com.br/carreiras/empresa-x/",
            "https://carreira.inhire.com.br/carreiras/empresa-x/vagas",
            "https://carreira.inhire.com.br/carreiras",
        ]
        for url in blocked_urls:
            with self.subTest(url=url):
                self.assertTrue(should_discard_url(url), f"Deveria descartar: {url}")
                self.assertFalse(is_job_url(url), f"Não deveria ser is_job_url: {url}")

    def test_legitimate_ats_job_urls_remain_allowed(self) -> None:
        allowed_urls = [
            "https://apply.workable.com/tuxcare/j/6E1AD13F1F",
            "https://apply.workable.com/tuxcare/j/6E1AD13F1F/",
            "https://apply.workable.com/j/6E1AD13F1F",
            "https://tuxcare.workable.com/jobs/6231162",
            "https://www.geekhunter.com/pt/ntt-data/jobs/desenvolvedor-backend--golang-ai-1",
            "https://carreira.inhire.com.br/carreiras/empresa-x/vagas/desenvolvedor-python-123",
            "https://carreira.inhire.com.br/carreiras/empresa-x/12345-dev-backend",
            "https://jump.inhire.app/vagas/123",
            "https://www.linkedin.com/jobs/view/4499112233",
            "https://br.indeed.com/viewjob?jk=abc123",
        ]
        for url in allowed_urls:
            with self.subTest(url=url):
                self.assertFalse(should_discard_url(url), f"Não deveria descartar: {url}")
                self.assertTrue(is_job_url(url), f"Deveria ser is_job_url: {url}")

    async def test_extract_and_resolve_skip_network_for_audited_junk_urls(self) -> None:
        html = """
        <html><body>
          <a href="https://github.com/dnxx">Meu GitHub</a>
          <a href="https://indeedemployers.zendesk.com/hc/pt-br">Ajuda</a>
          <a href="https://tuxcare.workable.com/jobs/6231162/candidates/tok123">Status</a>
          <a href="https://www.geekhunter.com/pt/candidates/visibility?flow=applyConfirmation">Confirmacao</a>
          <a href="https://apply.workable.com/tuxcare">Carreiras TuxCare</a>
          <a href="https://carreira.inhire.com.br/carreiras/acme">Carreiras Acme</a>
          <a href="https://apply.workable.com/tuxcare/j/6E1AD13F1F">Backend Developer</a>
          <a href="https://www.geekhunter.com/pt/ntt-data/jobs/desenvolvedor-backend--golang-ai-1">Dev Golang</a>
        </body></html>
        """
        extracted = extract_links(html)
        self.assertEqual(
            [item.url for item in extracted],
            [
                "https://apply.workable.com/tuxcare/j/6E1AD13F1F",
                "https://www.geekhunter.com/pt/ntt-data/jobs/desenvolvedor-backend--golang-ai-1",
            ],
        )

        requested: list[str] = []

        def transport(req: httpx.Request) -> httpx.Response:
            requested.append(str(req.url))
            return httpx.Response(200, text="<html><body>ok</body></html>")

        client = httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=False)
        async with LinkResolver(client=client) as resolver:
            res = await resolver.resolve_html(html)
            # Resolver direto em URL bloqueada também não faz requisição HTTP
            direct = await resolver.resolve("https://github.com/dnxx")
        await client.aclose()

        self.assertFalse(direct.is_job)
        self.assertEqual(
            [r.canonical_url for r in res.accepted],
            [
                "https://apply.workable.com/tuxcare/j/6E1AD13F1F",
                "https://www.geekhunter.com/pt/ntt-data/jobs/desenvolvedor-backend--golang-ai-1",
            ],
        )
        self.assertNotIn("https://github.com/dnxx", requested)


if __name__ == "__main__":
    unittest.main()
