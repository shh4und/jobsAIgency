# Copyright 2026 job-agent Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Detecção determinística do idioma da vaga para roteamento PT-BR / EN no ``build-cv``."""

from __future__ import annotations

import re
from typing import Literal

_PT_LANG_TOKENS: frozenset[str] = frozenset(
    {
        "para",
        "com",
        "você",
        "voce",
        "nosso",
        "nossa",
        "nossos",
        "nossas",
        "sobre",
        "vaga",
        "requisitos",
        "responsabilidades",
        "experiência",
        "experiencia",
        "conhecimento",
        "conhecimentos",
        "benefícios",
        "beneficios",
        "atuação",
        "atuacao",
        "desenvolvimento",
        "desenvolvedor",
        "desenvolvedora",
        "engenheiro",
        "engenheira",
        "equipe",
        "empresa",
        "trabalho",
        "remoto",
        "híbrido",
        "hibrido",
        "presencial",
        "candidatura",
        "diferenciais",
        "desejável",
        "desejavel",
        "obrigatório",
        "obrigatorio",
        "formação",
        "formacao",
        "sistemas",
        "soluções",
        "solucoes",
        "dados",
        "projetos",
        "atuar",
        "buscamos",
        "procuramos",
        "oferecemos",
        "como",
        "pelo",
        "pela",
        "pelos",
        "pelas",
        "entre",
        "mais",
        "seus",
        "suas",
        "estamos",
        "será",
        "sera",
        "fazer",
        "parte",
        "técnica",
        "tecnica",
        "técnico",
        "tecnico",
        "pleno",
        "júnior",
        "sênior",
        "uma",
        "não",
        "nao",
        "também",
        "tambem",
        "dos",
        "das",
        "nos",
        "nas",
        "aos",
        "que",
    }
)

_EN_LANG_TOKENS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "with",
        "you",
        "your",
        "our",
        "about",
        "role",
        "position",
        "requirements",
        "responsibilities",
        "qualifications",
        "experience",
        "knowledge",
        "benefits",
        "working",
        "work",
        "team",
        "company",
        "remote",
        "hybrid",
        "onsite",
        "skills",
        "looking",
        "seeking",
        "we",
        "are",
        "will",
        "have",
        "has",
        "that",
        "this",
        "from",
        "for",
        "into",
        "their",
        "they",
        "who",
        "what",
        "years",
        "strong",
        "build",
        "building",
        "design",
        "develop",
        "developing",
        "join",
        "apply",
        "candidate",
        "ability",
        "must",
        "preferred",
        "should",
        "would",
        "can",
        "not",
        "all",
        "more",
        "other",
        "across",
        "using",
        "within",
        "through",
    }
)

_WORD_RE = re.compile(r"[a-zà-ÿ]+", re.IGNORECASE)
_PT_DIACRITIC_RE = re.compile(r"[ãõçáéíóúâêôà]")


def detect_job_language(title: str | None, raw_jd: str | None) -> Literal["pt", "en"]:
    """Infere se a vaga está em português (``"pt"``) ou inglês (``"en"``)."""
    text = f"{title or ''} {raw_jd or ''}".lower()
    tokens = _WORD_RE.findall(text)
    if not tokens:
        return "pt"

    pt_score = sum(1 for tok in tokens if tok in _PT_LANG_TOKENS)
    en_score = sum(1 for tok in tokens if tok in _EN_LANG_TOKENS)
    diacritic_words = sum(1 for tok in tokens if _PT_DIACRITIC_RE.search(tok))
    pt_score += min(diacritic_words, 5)

    if en_score > pt_score and (en_score >= 3 or (en_score >= 2 and pt_score == 0)):
        return "en"
    return "pt"


__all__ = ["detect_job_language"]
