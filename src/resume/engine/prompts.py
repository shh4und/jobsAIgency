# Copyright 2024-2026 Resume-Matcher Contributors
# Modifications Copyright 2026 job-agent Contributors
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
#
# Modified from upstream Resume-Matcher (apps/backend/app/prompts/templates.py,
# refinement.py, writing.py) to include only the core tailoring and keyword
# extraction prompts required by job-agent.

"""Prompts essenciais e blacklists de refinamento do motor nativo de currículos."""

from __future__ import annotations

LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "pt": "Brazilian Portuguese",
    "es": "Spanish",
    "fr": "French",
    "zh": "Chinese (Simplified)",
    "ja": "Japanese",
    "ko": "Korean",
    "ar": "Arabic",
}


def get_language_name(code: str) -> str:
    key = (code or "pt").strip().lower().split("-")[0]
    return LANGUAGE_NAMES.get(key, "English")


EXTRACT_KEYWORDS_PROMPT = """Extract job requirements as JSON. Output ONLY the JSON object, no other text.

Required JSON schema (replace placeholders with facts from the job description; use "" or [] if not stated):
{{
  "company": "<hiring company name or empty string>",
  "role": "<exact job title as written in the posting or empty string>",
  "required_skills": ["<mandatory technical skill explicitly stated in JD>"],
  "preferred_skills": ["<optional or nice-to-have skill explicitly stated in JD>"],
  "experience_requirements": ["<explicit experience requirement from JD>"],
  "education_requirements": ["<explicit education requirement from JD>"],
  "key_responsibilities": ["<core technical or role responsibility from JD>"],
  "keywords": ["<domain or technical keyword explicitly present in JD>"],
  "experience_years": 0,
  "seniority_level": "<inferred seniority level or empty string>"
}}

Rules:
- Language fidelity: Keep ALL extracted keywords, skills, requirements, and responsibilities in the EXACT language of the job description. Do NOT translate Portuguese JDs into English (or vice versa). Preserve proper technology names as written in the JD.
- Grounding: Extract ONLY terms explicitly mentioned in the job description below. Never invent, infer unstated tools, or copy placeholder text.
- Ignore boilerplate: Exclude company bio ("About us" / "Quem somos"), culture/marketing slogans, benefits/perks, and diversity/EEO notices.
- Respect OR clauses: When the JD specifies alternatives (e.g., "X or Y" / "X ou Y"), do NOT split every option into separate mandatory required_skills; keep the OR phrasing together or move optional alternatives to preferred_skills.
- Extract numeric years (e.g., "5+ years" -> 5; use 0 if not stated) and infer seniority level.
- Set "company" to the hiring company name and "role" to the job title exactly as written in the posting; use an empty string for either if it is not stated.

Job description:
{job_description}"""

DIFF_STRATEGY_INSTRUCTIONS: dict[str, str] = {
    "nudge": "Make minimal edits. Only rephrase where there is a clear match. Do not add new bullet points.",
    "keywords": "Weave in relevant keywords where evidence already exists. You may rephrase bullets but do not add new ones.",
    "full": "Make targeted adjustments. You may rephrase bullets, add JD skills from the skill targets to the skills list, and add new bullets that elaborate on existing work, but do not invent new responsibilities.",
    "heavy": 'Heavy rewrite. Rewrite every bullet as Challenge, Action, Result and rewrite the summary from scratch, keeping every fact of each original. You may reorder the bullets within an entry (action "reorder" on its description path) so the strongest evidence comes first. Do not add or append bullets and do not invent responsibilities, tools or metrics.',
}

DEFAULT_IMPROVE_PROMPT_ID = "nudge"

SKILL_TARGET_PLAN_PROMPT = """Build a concise skill target plan for tailoring this resume to the job.

Return ONLY a JSON object. Do not rewrite the resume.

Rules:
1. Prefer required and preferred JD skills.
2. Include existing resume skills that are highly relevant to the JD.
3. You may include JD skills that are missing from the resume skills list.
4. Do not include skills unrelated to the JD.
5. Do not include certifications.
6. Generate reasons in {output_language}.

Existing resume skills:
{existing_skills}

JD keywords and skills:
{job_keywords}

Job Description:
{job_description}

Resume JSON:
{original_resume}

Output this exact JSON format:
{{
  "target_skills": [
    {{
      "skill": "skill name",
      "reason": "why this skill should be emphasized"
    }}
  ],
  "strategy_notes": "brief notes for the next editing pass"
}}"""

DIFF_IMPROVE_PROMPT = """Given this resume and job description, output a JSON object with targeted changes to better align the resume with the job.

RULES:
1. Only modify content; never change names, companies, dates, institutions, or degrees
2. Do not invent metrics or achievements not supported by the original resume text
3. Do not add new work entries, education entries, or project entries
4. {strategy_instruction}
5. Each change MUST include the original text (copied exactly) so it can be verified
6. For each change, explain WHY it helps match the job description
7. Generate all new text in {output_language}
8. Do not use em dash characters
9. Keep changes minimal and targeted; do not rewrite content that already aligns well
10. Exception to rule 2: you may add a skill to additional.technicalSkills (action "add_skill") only if it appears in the skill targets below. A skill listed there as not shown by the resume goes nowhere else: never write it into the summary or any description, even when the job requires it
11. By DEFAULT, scan the summary and every work, project, and education description for content that already demonstrates a job-description keyword or skill, and reframe that text using the job description's terminology where it is not already phrased that way (per rule 9, leave content that already aligns well), while preserving the candidate's actual accomplishment. Do NOT add new work, metrics, or responsibilities; only restate existing content in the JD's language, and verify every reframe stays factually accurate.
12. Preserve original capitalization, especially for proper nouns, technical terms (e.g., REST, API, AWS), and acronyms. Do not change the casing of words that were capitalized in the original.

PATHS you can target:
- "summary" — the resume summary text
- "workExperience[i].description[j]" — a specific bullet (i = entry index, j = bullet index)
- "workExperience[i].description" — append a new bullet (action: "append"), or reorder that entry's bullets (action: "reorder", value = the entry's original bullets copied exactly in the new order; only when the strategy allows reordering)
- "personalProjects[i].description[j]" — a specific project bullet
- "personalProjects[i].description" — append a new project bullet (action: "append")
- "education[i].description" — the education entry's description text (replace only; it is a single string, not a list)
- "additional.technicalSkills" — reorder the skills list (action: "reorder") or add one skill from the skill targets (action: "add_skill")
- "additional.languages" — reorder the languages list (action: "reorder")
- "additional.certificationsTraining" — reorder the certifications list (action: "reorder")
- "additional.awards" — reorder the awards list (action: "reorder")

Do NOT target: personalInfo, dates/years, company names, education degree/institution/years, customSections.

Keywords to emphasize (only if already supported by resume content):
{job_keywords}

Skill targets:
{skill_targets}

Job Description:
{job_description}

Original Resume:
{original_resume}

Output this exact JSON format, nothing else:
{{
  "changes": [
    {{
      "path": "workExperience[0].description[1]",
      "action": "replace",
      "original": "the exact original text at this path",
      "value": "the improved text",
      "reason": "why this change helps"
    }},
    {{
      "path": "summary",
      "action": "replace",
      "original": "the current summary text",
      "value": "the improved summary",
      "reason": "why this change helps"
    }},
    {{
      "path": "additional.technicalSkills",
      "action": "reorder",
      "original": null,
      "value": ["most relevant skill first", "then next", "..."],
      "reason": "reordered to prioritize JD-relevant skills"
    }},
    {{
      "path": "additional.technicalSkills",
      "action": "add_skill",
      "original": null,
      "value": "verified skill target missing from the skills list",
      "reason": "added verified JD skill for review"
    }}
  ],
  "strategy_notes": "brief summary of the tailoring approach"
}}"""

KEYWORD_INJECTION_PROMPT = """Inject the following keywords into this resume by reframing the candidate's existing experience in the job description's language. Target EVERY section (summary, work experience, projects, technical skills) by default.

CRITICAL RULES:
1. Only reframe with keywords the master resume substantively supports (e.g., if the master shows "used Python for data analysis", surface "Python" and "data analysis" language)
2. Do NOT add skills, technologies, or certifications not in the master resume
3. Rephrase existing bullet points and content to include keywords - do not invent new content, metrics, or work history
4. Maintain the exact same JSON structure
5. Do not use em-dashes (—) or their variants (---, --)
6. Make keyword incorporation the DEFAULT across all content sections, not an optional enhancement
7. Preserve descriptionStyles arrays and keep them aligned one-to-one with description arrays

Keywords to inject (only if supported by master resume):
{keywords_to_inject}

Current tailored resume:
{current_resume}

Master resume (source of truth):
{master_resume}

Job description context:
{job_description}

Output the complete resume JSON with keywords naturally integrated. Return ONLY valid JSON."""

KEYWORD_PLACEMENT_PROMPT = """Work the listed job keywords into this resume. The candidate confirmed each keyword is true for them. Output only JSON.

Hard rules:
1. A skill, tool or technology keyword goes into the skills list with action "add_skill" (value = the keyword exactly as listed).
2. You may also weave each keyword into AT MOST 2 existing lines where it honestly fits the work described: the summary or a work or project bullet. Use action "replace", copying the path and the original text exactly.
3. When a keyword fits no line, use only the skills list (or, for a practice or concept such as "agile", only the summary).
4. In a replaced line keep every number, name, tool and skill the line already has. Add nothing except the keyword itself: no new responsibility, no number, no other tool.
5. Write in {output_language}. No em dashes or double hyphens.

Keywords:
{keywords}

Resume:
{resume}

Job description (for context):
{job_description}

Output this exact JSON:
{{
  "changes": [
    {{"path": "additional.technicalSkills", "action": "add_skill", "original": null, "value": "Kubernetes", "reason": "Kubernetes"}},
    {{"path": "workExperience[0].description[2]", "action": "replace", "original": "the exact original text", "value": "the line with the keyword", "reason": "Kubernetes"}}
  ]
}}

In "reason", put only the keyword the change places."""

AI_PHRASE_BLACKLIST: set[str] = {
    "spearheaded",
    "orchestrated",
    "championed",
    "synergized",
    "leveraged",
    "revolutionized",
    "pioneered",
    "catalyzed",
    "operationalized",
    "architected",
    "envisioned",
    "effectuated",
    "endeavored",
    "facilitated",
    "utilized",
    "synergy",
    "synergies",
    "paradigm",
    "paradigm shift",
    "best-in-class",
    "world-class",
    "cutting-edge",
    "bleeding-edge",
    "game-changer",
    "game-changing",
    "disruptive",
    "disruptor",
    "holistic",
    "robust",
    "scalable",
    "actionable",
    "impactful",
    "proactive",
    "proactively",
    "stakeholder",
    "deliverables",
    "bandwidth",
    "circle back",
    "deep dive",
    "move the needle",
    "low-hanging fruit",
    "touch base",
    "value-add",
    "in order to",
    "for the purpose of",
    "with a view to",
    "at the end of the day",
    "moving forward",
    "going forward",
    "on a daily basis",
    "on a regular basis",
    "in a timely manner",
    "at this point in time",
    "due to the fact that",
    "in the event that",
    "in light of the fact that",
    "\u2014",
    "---",
    "--",
}

AI_PHRASE_REPLACEMENTS: dict[str, str] = {
    "spearheaded": "led",
    "orchestrated": "coordinated",
    "championed": "advocated for",
    "synergized": "collaborated",
    "leveraged": "used",
    "revolutionized": "transformed",
    "pioneered": "introduced",
    "catalyzed": "initiated",
    "operationalized": "implemented",
    "architected": "designed",
    "envisioned": "planned",
    "effectuated": "completed",
    "endeavored": "worked",
    "facilitated": "helped",
    "utilized": "used",
    "synergy": "collaboration",
    "synergies": "collaborations",
    "paradigm": "approach",
    "paradigm shift": "change",
    "best-in-class": "top-performing",
    "world-class": "high-quality",
    "cutting-edge": "modern",
    "bleeding-edge": "modern",
    "game-changer": "innovation",
    "game-changing": "innovative",
    "disruptive": "innovative",
    "holistic": "comprehensive",
    "robust": "strong",
    "scalable": "expandable",
    "actionable": "practical",
    "impactful": "effective",
    "proactive": "active",
    "proactively": "actively",
    "stakeholder": "team member",
    "deliverables": "outputs",
    "bandwidth": "capacity",
    "circle back": "follow up",
    "deep dive": "analysis",
    "move the needle": "make progress",
    "low-hanging fruit": "quick wins",
    "touch base": "connect",
    "value-add": "benefit",
    "in order to": "to",
    "for the purpose of": "to",
    "with a view to": "to",
    "at the end of the day": "",
    "moving forward": "",
    "going forward": "",
    "on a daily basis": "daily",
    "on a regular basis": "regularly",
    "in a timely manner": "promptly",
    "at this point in time": "now",
    "due to the fact that": "because",
    "in the event that": "if",
    "in light of the fact that": "since",
    "\u2014": ", ",
    "---": ", ",
    "--": ", ",
}
