"""Testes de regressão para os 4 bugs auditados em ``src/scraper/jd_extractor.py``."""

from __future__ import annotations

import inspect
import json
import unittest

from src.config import SourcePlatform
from src.scraper.jd_extractor import (
    _clean_title_and_company,
    _parse_glassdoor_page_title,
    _parse_linkedin_page_title,
    _probe_dom,
    detect_expired_job,
    extract_job_content_from_html,
)


class TestGlassdoorTitleCompanyAndLocation(unittest.TestCase):
    def test_glassdoor_header_preserved_and_sidebar_cards_ignored(self) -> None:
        html = """
        <html>
          <head>
            <title>Nubank contratando Desenvolvedor Python Júnior (Trabalho remoto) | Glassdoor</title>
          </head>
          <body>
            <header role="banner">
              <h1>Glassdoor</h1>
              <nav>Menu</nav>
            </header>
            <div class="JobsList_sidebar__abc">
              <div class="JobCard_card__1">
                <span class="EmployerProfile_employerName__card">BairesDev</span>
                <a data-test="job-title">Senior React Engineer</a>
              </div>
              <div class="JobCard_card__2">
                <div data-test="employer-name">MJV Innovation</div>
                <a data-test="job-title">Arquiteto Java Sênior</a>
              </div>
            </div>
            <main>
              <header class="JobDetails_jobDetailsHeader__xyz123">
                <div class="EmployerProfile_employerNameHeading__abc">
                  <h4 class="EmployerProfile_employerName__def">Nubank</h4>
                  <span>4,4 ★</span>
                </div>
                <h1 id="jd-job-title-100999888" data-test="job-title">
                  Desenvolvedor Python Júnior
                </h1>
                <div data-test="location">Trabalho remoto</div>
              </header>
              <div data-test="jobDescriptionContent">
                <p>Desenvolvimento de microsserviços em Python, FastAPI, PostgreSQL e Docker com foco em testes automatizados e observabilidade.</p>
              </div>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html, platform=SourcePlatform.GLASSDOOR
        )
        self.assertEqual(title, "Desenvolvedor Python Júnior")
        self.assertEqual(company, "Nubank")
        self.assertNotIn("BairesDev", company or "")
        self.assertNotIn("MJV", company or "")
        self.assertTrue(raw_jd.startswith("Localidade: Trabalho remoto"))
        self.assertIn("microsserviços em Python", raw_jd)

    def test_glassdoor_scoped_header_wins_even_without_structured_page_title(self) -> None:
        html = """
        <html>
          <head><title>Glassdoor</title></head>
          <body>
            <div class="RecommendedJobs_list__1">
              <div data-test="employer-name">BairesDev</div>
              <a data-test="job-title">Senior Full Stack Engineer</a>
            </div>
            <main>
              <header data-test="job-details-header">
                <span class="EmployerProfile_employerNameHeading__99">Contabilizei 4,3</span>
                <h1 id="jd-job-title-555">Engenheiro de Software Backend</h1>
              </header>
              <div class="JobDetails_jobDescription__1">
                <p>Atuação com Python, Go, APIs REST, mensageria e banco de dados relacional em ambiente colaborativo de engenharia.</p>
              </div>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html, platform=SourcePlatform.GLASSDOOR
        )
        self.assertEqual(title, "Engenheiro de Software Backend")
        self.assertEqual(company, "Contabilizei")
        self.assertIn("APIs REST", raw_jd)

    def test_glassdoor_page_title_overrides_sidebar_conflict_and_prepends_city(self) -> None:
        # Sem container JobDetails_jobDetailsHeader: seletores soltos pegariam o card lateral.
        html = """
        <html>
          <head>
            <title>Bemol contratando Desenvolvedor Backend (Manaus, Amazonas) | Glassdoor</title>
          </head>
          <body>
            <div class="SponsoredCard">
              <div data-test="employer-name">MJV Innovation</div>
              <div data-test="job-title">Tech Lead Java Sênior</div>
            </div>
            <main>
              <div data-test="jobDescriptionContent">
                <p>Construção de serviços escaláveis em Python, FastAPI, SQL e cloud com boas práticas de engenharia e testes.</p>
              </div>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html, platform=SourcePlatform.GLASSDOOR
        )
        self.assertEqual(title, "Desenvolvedor Backend")
        self.assertEqual(company, "Bemol")
        self.assertTrue(raw_jd.startswith("Localidade: Manaus, Amazonas"))

    def test_glassdoor_english_title_and_no_duplicate_location_when_present(self) -> None:
        html_missing_loc = """
        <html>
          <head>
            <title>Stripe hiring Backend Software Engineer (Remote) | Glassdoor</title>
          </head>
          <body>
            <main>
              <div data-test="jobDescriptionContent">
                <p>Build reliable payment APIs using Python, Go, PostgreSQL, and distributed queues across global teams.</p>
              </div>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html_missing_loc, platform=SourcePlatform.GLASSDOOR
        )
        self.assertEqual(title, "Backend Software Engineer")
        self.assertEqual(company, "Stripe")
        self.assertTrue(raw_jd.startswith("Localidade: Remote"))

        html_with_loc = html_missing_loc.replace(
            "across global teams.", "in a Remote engineering team across global regions."
        )
        raw_jd_2, _, _ = extract_job_content_from_html(
            html_with_loc, platform=SourcePlatform.GLASSDOOR
        )
        self.assertFalse(raw_jd_2.startswith("Localidade: Remote"))

    def test_parse_glassdoor_page_title_variants(self) -> None:
        self.assertEqual(
            _parse_glassdoor_page_title(
                "CI&T contratando Desenvolvedor Python | Glassdoor"
            ),
            ("Desenvolvedor Python", "CI&T", None),
        )
        self.assertEqual(
            _parse_glassdoor_page_title(
                "Mendelics contratando Desenvolvedor (a) | Glassdoor"
            ),
            ("Desenvolvedor (a)", "Mendelics", None),
        )
        self.assertEqual(
            _parse_glassdoor_page_title(
                "Mendelics contratando Desenvolvedor (a) (São Paulo, SP) | Glassdoor"
            ),
            ("Desenvolvedor (a)", "Mendelics", "São Paulo, SP"),
        )
        self.assertEqual(
            _parse_glassdoor_page_title(
                "Acme Corp hiring Software Engineer (Remote) | Glassdoor"
            ),
            ("Software Engineer", "Acme Corp", "Remote"),
        )
        self.assertEqual(
            _parse_glassdoor_page_title("Desenvolvedor Python Sênior | Empresa"),
            (None, None, None),
        )


class TestExpiredJobDetection(unittest.TestCase):
    def test_glassdoor_expired_banner_with_embedded_date(self) -> None:
        banner = (
            "Vaga expirada Esta vaga de 28 de nov. de 2026 "
            "não está mais disponível para candidaturas."
        )
        self.assertIsNotNone(detect_expired_job("", http_status=200, banner_text=banner))
        self.assertIsNotNone(detect_expired_job(banner, http_status=200))

    def test_tolerant_expired_regex_pt_and_en(self) -> None:
        # Testa regex tolerante sem acionar as frases fixas "vaga expirada" ou "para candidaturas".
        self.assertIsNotNone(
            detect_expired_job(
                "Aviso: Esta vaga de 28 de nov. de 2026 não está mais disponível no portal.",
                http_status=200,
            )
        )
        self.assertIsNotNone(
            detect_expired_job(
                "Esta vaga de 15 de marco de 2026 nao esta mais disponivel.",
                http_status=200,
            )
        )
        self.assertIsNotNone(
            detect_expired_job(
                "Notice: This job from Nov 28, 2026 is no longer available on this site.",
                http_status=200,
            )
        )
        self.assertIsNotNone(detect_expired_job("Expired job", http_status=200))
        self.assertIsNotNone(
            detect_expired_job("No longer available for applications", http_status=200)
        )

    def test_linkedin_removed_job_page(self) -> None:
        linkedin_pt = (
            "Não foi possível carregar a página\n"
            "O código da vaga fornecido pode ser inválido ou o anúncio de vaga foi removido."
        )
        self.assertIsNotNone(detect_expired_job(linkedin_pt, http_status=200))
        self.assertIsNotNone(
            detect_expired_job("o anuncio de vaga foi removido", http_status=200)
        )

    def test_active_job_is_not_flagged_expired(self) -> None:
        active_jd = (
            "Buscamos Desenvolvedor Python Júnior para atuar com FastAPI, PostgreSQL e Docker. "
            "Candidate-se hoje mesmo para esta oportunidade aberta."
        )
        self.assertIsNone(detect_expired_job(active_jd, http_status=200))

    def test_probe_dom_includes_glassdoor_expired_selectors(self) -> None:
        src = inspect.getsource(_probe_dom)
        self.assertIn("[class*='ExpiredJob']", src)
        self.assertIn("[data-test*='expired'", src)


class TestLinkedInTopCardMetadata(unittest.TestCase):
    def test_linkedin_job_details_preserves_top_card_city_work_mode_and_type(self) -> None:
        html = """
        <html>
          <head>
            <title>Desenvolvedor Python Júnior | Empresa Exemplo | LinkedIn</title>
          </head>
          <body>
            <main>
              <div class="job-details-jobs-unified-top-card__container">
                <h1 class="job-details-jobs-unified-top-card__job-title">
                  Desenvolvedor Python Júnior
                </h1>
                <div class="job-details-jobs-unified-top-card__company-name">
                  Empresa Exemplo
                </div>
                <div class="job-details-jobs-unified-top-card__primary-description-container">
                  <span>São José do Rio Preto, São Paulo, Brasil</span>
                  <span>·</span>
                  <span>há 3 dias</span>
                  <span>·</span>
                  <span>Mais de 100 pessoas clicaram em Candidate-se</span>
                </div>
                <ul>
                  <li class="job-details-jobs-unified-top-card__job-insight">
                    <span aria-hidden="true">Presencial</span>
                    <span class="visually-hidden">Presencial</span>
                    <span>Tempo integral</span>
                  </li>
                  <li class="job-details-jobs-unified-top-card__job-insight">
                    <span>Veja como você se compara a mais de 100 candidatos</span>
                  </li>
                </ul>
              </div>
              <div id="job-details">
                <h2>Sobre a vaga</h2>
                <p>Responsabilidades: desenvolver APIs em Python, Django, PostgreSQL e integrações REST com foco em qualidade e testes automatizados.</p>
              </div>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(title, "Desenvolvedor Python Júnior")
        self.assertEqual(company, "Empresa Exemplo")
        self.assertIn("São José do Rio Preto, São Paulo, Brasil", raw_jd)
        self.assertIn("Presencial", raw_jd)
        self.assertIn("Tempo integral", raw_jd)
        self.assertIn("desenvolver APIs em Python", raw_jd)
        # Sem duplicação de Presencial nem ruído do Top Card.
        self.assertEqual(raw_jd.count("Presencial"), 1)
        self.assertNotIn("há 3 dias", raw_jd)
        self.assertNotIn("Mais de 100 pessoas clicaram", raw_jd)
        self.assertNotIn("Veja como você se compara", raw_jd)

    def test_linkedin_expandable_text_box_and_tertiary_top_card(self) -> None:
        html = """
        <html>
          <body>
            <div class="job-details-jobs-unified-top-card__tertiary-description-container">
              <span>Campinas, São Paulo, Brasil · Promovida pelo anunciante · há 2 dias</span>
            </div>
            <div class="job-details-fit-level-preferences">
              <button>Híbrido</button>
              <button>Tempo integral</button>
            </div>
            <div data-testid="expandable-text-box">
              <p>Atuação em engenharia de software com Python, FastAPI, mensageria e Docker em time multidisciplinar ágil.</p>
            </div>
          </body>
        </html>
        """
        raw_jd, _, _ = extract_job_content_from_html(
            html, platform=SourcePlatform.LINKEDIN
        )
        self.assertIn("Campinas, São Paulo, Brasil", raw_jd)
        self.assertIn("Híbrido", raw_jd)
        self.assertIn("Tempo integral", raw_jd)
        self.assertNotIn("Promovida pelo anunciante", raw_jd)
        self.assertIn("engenharia de software com Python", raw_jd)

    def test_linkedin_guest_top_card_and_jsonld_location_fallback(self) -> None:
        guest_html = """
        <html>
          <body>
            <section class="top-card-layout">
              <h1 class="top-card-layout__title">Engenheiro de Software Python</h1>
              <h4 class="top-card-layout__first-subline">
                <span class="topcard__flavor"><a class="topcard__org-name-link">TechSul</a></span>
                <span class="topcard__flavor topcard__flavor--bullet">Curitiba, Paraná, Brasil</span>
              </h4>
            </section>
            <div class="jobs-description__content">
              <p>Desenvolvimento backend com Python, SQL, Redis, Docker e APIs REST em produtos financeiros escaláveis.</p>
            </div>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            guest_html, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(title, "Engenheiro de Software Python")
        self.assertEqual(company, "TechSul")
        self.assertIn("Curitiba, Paraná, Brasil", raw_jd)
        self.assertIn("Desenvolvimento backend com Python", raw_jd)

        jsonld_payload = {
            "@type": "JobPosting",
            "title": "Python Backend Engineer",
            "hiringOrganization": {"name": "RemoteCo"},
            "jobLocation": {
                "@type": "Place",
                "address": {
                    "@type": "PostalAddress",
                    "addressLocality": "São José do Rio Preto",
                    "addressRegion": "SP",
                    "addressCountry": "BR",
                },
            },
            "jobLocationType": "TELECOMMUTE",
            "employmentType": "FULL_TIME",
            "description": "<p>Build scalable Python microservices, REST APIs, and PostgreSQL data layers with automated testing.</p>",
        }
        jsonld_html = f"""
        <html>
          <head>
            <script type="application/ld+json">{json.dumps(jsonld_payload)}</script>
          </head>
          <body>
            <div id="job-details">
              <p>Build scalable Python microservices, REST APIs, and PostgreSQL data layers with automated testing.</p>
            </div>
          </body>
        </html>
        """
        ld_jd, ld_title, ld_company = extract_job_content_from_html(
            jsonld_html, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(ld_title, "Python Backend Engineer")
        self.assertEqual(ld_company, "RemoteCo")
        self.assertIn("São José do Rio Preto, SP, BR", ld_jd)
        self.assertIn("Remoto", ld_jd)
        self.assertIn("Tempo integral", ld_jd)

    def test_linkedin_top_card_does_not_duplicate_existing_jd_text(self) -> None:
        html = """
        <html>
          <body>
            <div class="job-details-jobs-unified-top-card__primary-description-container">
              <span>São José do Rio Preto, São Paulo, Brasil</span>
            </div>
            <div class="job-details-jobs-unified-top-card__job-insight">
              <span>Presencial</span>
            </div>
            <div id="job-details">
              <p>Vaga Presencial em São José do Rio Preto, São Paulo, Brasil para desenvolvedor Python com SQL, Docker e APIs REST.</p>
            </div>
          </body>
        </html>
        """
        raw_jd, _, _ = extract_job_content_from_html(
            html, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(raw_jd.count("São José do Rio Preto, São Paulo, Brasil"), 1)
        self.assertEqual(raw_jd.count("Presencial"), 1)


class TestLinkedInTitleCompanyCleanup(unittest.TestCase):
    def test_clean_title_and_company_handles_ai_and_long_company_names(self) -> None:
        t1, c1 = _clean_title_and_company(
            "Software Engineer, AI Systems (Canada) | AI Fund | LinkedIn", None
        )
        self.assertEqual(t1, "Software Engineer, AI Systems (Canada)")
        self.assertEqual(c1, "AI Fund")

        t2, c2 = _clean_title_and_company(
            "Software Engineer, AI Systems (Canada) | AI Fund", None
        )
        self.assertEqual(t2, "Software Engineer, AI Systems (Canada)")
        self.assertEqual(c2, "AI Fund")

        t3, c3 = _clean_title_and_company(
            "Assistente de T.I | GRUPO CACEL - Volkswagen, Chevrolet e BYD | LinkedIn",
            None,
        )
        self.assertEqual(t3, "Assistente de T.I")
        self.assertEqual(c3, "GRUPO CACEL - Volkswagen, Chevrolet e BYD")

        t4, c4 = _clean_title_and_company(
            "Assistente de T.I | GRUPO CACEL - Volkswagen, Chevrolet e BYD",
            None,
        )
        self.assertEqual(t4, "Assistente de T.I")
        self.assertEqual(c4, "GRUPO CACEL - Volkswagen, Chevrolet e BYD")

    def test_clean_title_and_company_preserves_non_company_tech_suffixes(self) -> None:
        t1, c1 = _clean_title_and_company("Desenvolvedor Full Stack | Python", None)
        self.assertEqual(t1, "Desenvolvedor Full Stack | Python")
        self.assertIsNone(c1)

        t2, c2 = _clean_title_and_company("Backend Engineer | Python e AWS", None)
        self.assertEqual(t2, "Backend Engineer | Python e AWS")
        self.assertIsNone(c2)

        t3, c3 = _clean_title_and_company("Desenvolvedor Backend | 100% Remoto", None)
        self.assertEqual(t3, "Desenvolvedor Backend | 100% Remoto")
        self.assertIsNone(c3)

    def test_linkedin_html_extracts_company_from_page_title_when_dom_company_missing(self) -> None:
        html_ai_fund = """
        <html>
          <head>
            <title>Software Engineer, AI Systems (Canada) | AI Fund | LinkedIn</title>
          </head>
          <body>
            <div id="job-details">
              <p>Build production LLM and Python backend systems with high reliability, evaluation pipelines, and clean APIs.</p>
            </div>
          </body>
        </html>
        """
        _, title1, company1 = extract_job_content_from_html(
            html_ai_fund, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(title1, "Software Engineer, AI Systems (Canada)")
        self.assertEqual(company1, "AI Fund")

        html_cacel = """
        <html>
          <head>
            <title>(3) Assistente de T.I | GRUPO CACEL - Volkswagen, Chevrolet e BYD | LinkedIn</title>
          </head>
          <body>
            <main>
              <h1>Assistente de T.I</h1>
              <div id="job-details">
                <p>Atendimento e manutenção de sistemas internos, redes corporativas, automações em Python e suporte técnico de infraestrutura.</p>
              </div>
            </main>
          </body>
        </html>
        """
        _, title2, company2 = extract_job_content_from_html(
            html_cacel, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(title2, "Assistente de T.I")
        self.assertEqual(company2, "GRUPO CACEL - Volkswagen, Chevrolet e BYD")

    def test_parse_linkedin_page_title_helper(self) -> None:
        self.assertEqual(
            _parse_linkedin_page_title(
                "Software Engineer, AI Systems (Canada) | AI Fund | LinkedIn"
            ),
            ("Software Engineer, AI Systems (Canada)", "AI Fund"),
        )
        self.assertEqual(
            _parse_linkedin_page_title(
                "(12) Assistente de T.I | GRUPO CACEL - Volkswagen, Chevrolet e BYD | LinkedIn"
            ),
            ("Assistente de T.I", "GRUPO CACEL - Volkswagen, Chevrolet e BYD"),
        )
        self.assertEqual(
            _parse_linkedin_page_title("Desenvolvedor Full Stack | Python | LinkedIn"),
            ("Desenvolvedor Full Stack | Python", None),
        )

    def test_linkedin_partial_top_card_merges_sdui_and_preserves_pcd_qualifier(self) -> None:
        html_onsite = """
        <html>
          <head><title>Desenvolvedor | Rede ANCORA | LinkedIn</title></head>
          <body>
            <main>
              <p>Rede ANCORA</p>
              <h1>Desenvolvedor</h1>
              <div>São Paulo e Região · há 1 mês · Mais de 100 pessoas clicaram em Candidate-se</div>
              <div class="job-details-fit-level-preferences"><span>Tempo integral</span></div>
              <div>Presencial Tempo integral</div>
              <h2>Sobre a vaga</h2>
              <div data-testid="expandable-text-box">
                <p>A Rede ANCORA está em busca de uma pessoa Desenvolvedora Júnior para atuar com Python, TypeScript, SQL, APIs REST e ferramentas de IA generativa no dia a dia.</p>
              </div>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html_onsite, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(title, "Desenvolvedor")
        self.assertEqual(company, "Rede ANCORA")
        self.assertIn("São Paulo e Região", raw_jd)
        self.assertIn("Presencial", raw_jd)

        html_pcd = """
        <html>
          <head><title>Desenvolvedor(a) Fullstack + AWS | Júnior e Pleno | Exclusiva para PcD | Accenture Brasil | LinkedIn</title></head>
          <body>
            <main>
              <a class="topcard__org-name-link">Accenture Brasil</a>
              <h1>Desenvolvedor(a) Fullstack + AWS | Júnior e Pleno | Exclusiva para PcD</h1>
              <h2>Sobre a vaga</h2>
              <div id="job-details">
                <p>A Accenture ajuda as principais empresas do mundo a se reinventar com Python, Node.js, React, AWS e microsserviços em produção.</p>
              </div>
            </main>
          </body>
        </html>
        """
        pcd_jd, pcd_title, pcd_company = extract_job_content_from_html(
            html_pcd, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(pcd_company, "Accenture Brasil")
        self.assertIn("Exclusiva para PcD", pcd_jd)
        self.assertIn("Exclusiva para PcD", pcd_title or "")

        # _clean_title_and_company nunca deve confundir "Exclusiva para PcD" com empresa
        t_pcd, c_pcd = _clean_title_and_company(
            "Desenvolvedor(a) Fullstack + AWS | Exclusiva para PcD", None
        )
        self.assertEqual(t_pcd, "Desenvolvedor(a) Fullstack + AWS | Exclusiva para PcD")
        self.assertIsNone(c_pcd)


if __name__ == "__main__":
    unittest.main()
