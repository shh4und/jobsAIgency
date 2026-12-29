import type { CandidateProfile, EssentialFieldCheck } from "./types";

const E164_PHONE_RE = /^\+\d{8,15}$/;
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

const PLACEHOLDER_VALUES = new Set([
  "n/a",
  "na",
  "none",
  "null",
  "unknown",
  "tbd",
  "todo",
  "xxx",
  "nao informado",
  "nao informada",
  "a definir",
  "seu nome",
  "seu nome completo",
  "nome completo",
  "your name",
  "full name",
  "john doe",
  "jane doe",
  "email@example.com",
  "seu@email.com",
  "user@example.com",
  "example@example.com",
  "+5511999999999",
  "5511999999999",
  "00000-000",
  "00000000",
  "12345-678",
  "cidade",
  "estado",
  "uf",
  "cep",
]);

const VALID_SENIORITIES = new Set([
  "intern",
  "junior",
  "mid",
  "senior",
  "staff",
  "principal",
  "lead",
]);

function fold(value: string): string {
  return value
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

function isPlaceholder(value: string): boolean {
  const folded = fold(value);
  if (!folded) return false;
  if (PLACEHOLDER_VALUES.has(folded)) return true;
  return folded.startsWith("example@") || folded.endsWith("@example.com");
}

function digitsOnly(value: string): string {
  return value.replace(/\D+/g, "");
}

export function evaluateEssentialProfileFields(
  profile: CandidateProfile,
): EssentialFieldCheck[] {
  const personal = profile.personal;
  const tech = profile.tech_stack;
  const experience = Array.isArray(profile.experience) ? profile.experience : [];
  const education = Array.isArray(profile.education) ? profile.education : [];
  const location = profile.location;
  const salary = profile.salary;
  const strict = profile.strict_constraints;
  const diversity = profile.diversity;

  const fullName = (personal?.full_name ?? "").trim();
  const email = (personal?.email ?? "").trim();
  const phone = (personal?.phone ?? "").trim();
  const city = (personal?.city ?? "").trim();
  const state = (personal?.state ?? "").trim();
  const zipCode = (personal?.zip_code ?? "").trim();

  const primaryRole = (tech?.primary_role ?? "").trim();
  const seniority = (tech?.seniority ?? "").trim();
  const totalYears = tech?.total_years_of_experience;
  const skills = Array.isArray(tech?.skills)
    ? tech.skills.filter((s) => Boolean(s?.name?.trim()))
    : [];

  const validExp = experience.filter(
    (item) =>
      Boolean(item?.role?.trim()) &&
      Boolean(item?.company?.trim()) &&
      Boolean(item?.start_date?.trim()),
  );
  const validEdu = education.filter(
    (item) =>
      Boolean(item?.institution?.trim()) &&
      Boolean(item?.degree?.trim()) &&
      Boolean(item?.start_date?.trim()),
  );
  const expComplete = experience.every(
    (item) =>
      Boolean(item?.role?.trim()) &&
      Boolean(item?.company?.trim()) &&
      Boolean(item?.start_date?.trim()),
  );
  const eduComplete = education.every(
    (item) =>
      Boolean(item?.institution?.trim()) &&
      Boolean(item?.degree?.trim()) &&
      Boolean(item?.start_date?.trim()),
  );
  const hasCareerHistory =
    (validExp.length > 0 || validEdu.length > 0) && expComplete && eduComplete;

  const currentLocation = (location?.current_location ?? "").trim();
  const workModels = Array.isArray(location?.work_models)
    ? location.work_models
    : [];
  const contractTypes = Array.isArray(salary?.contract_types)
    ? salary.contract_types
    : [];
  const unknownPolicy = (strict?.unknown_answer_policy ?? "").trim();
  const pcdValid = typeof diversity?.is_pcd === "boolean";

  return [
    {
      id: "personal.full_name",
      group: "Identidade & Contato",
      label: "Nome completo",
      ok: fullName.length >= 2 && !isPlaceholder(fullName),
      message:
        fullName.length >= 2 && !isPlaceholder(fullName)
          ? null
          : "Informe seu nome completo.",
    },
    {
      id: "personal.email",
      group: "Identidade & Contato",
      label: "E-mail válido",
      ok: EMAIL_RE.test(email) && !isPlaceholder(email),
      message:
        EMAIL_RE.test(email) && !isPlaceholder(email)
          ? null
          : "Informe um e-mail de contato válido.",
    },
    {
      id: "personal.phone",
      group: "Identidade & Contato",
      label: "Telefone em formato E.164 (ex.: +5511988887777)",
      ok: E164_PHONE_RE.test(phone) && !isPlaceholder(phone),
      message:
        E164_PHONE_RE.test(phone) && !isPlaceholder(phone)
          ? null
          : "Informe o telefone com DDI no formato E.164 (ex.: +5511988887777).",
    },
    {
      id: "personal.city_state",
      group: "Identidade & Contato",
      label: "Cidade e Estado",
      ok: Boolean(city) && Boolean(state),
      message: city && state ? null : "Preencha cidade e estado.",
    },
    {
      id: "personal.zip_code",
      group: "Identidade & Contato",
      label: "CEP / Código postal",
      ok: digitsOnly(zipCode).length >= 5 && !isPlaceholder(zipCode),
      message:
        digitsOnly(zipCode).length >= 5 && !isPlaceholder(zipCode)
          ? null
          : "Informe seu CEP / código postal.",
    },
    {
      id: "tech_stack.primary_role",
      group: "Stack & Senioridade",
      label: "Cargo principal e senioridade",
      ok:
        Boolean(primaryRole) &&
        VALID_SENIORITIES.has(seniority) &&
        typeof totalYears === "number" &&
        Number.isFinite(totalYears) &&
        totalYears >= 0,
      message: primaryRole
        ? null
        : "Defina cargo principal, senioridade e anos de experiência.",
    },
    {
      id: "tech_stack.skills",
      group: "Stack & Senioridade",
      label: "Pelo menos 1 skill técnica cadastrada",
      ok: skills.length >= 1,
      message:
        skills.length >= 1
          ? null
          : "Adicione ao menos uma skill técnica em Stack Técnica.",
    },
    {
      id: "career.history",
      group: "Experiências & Formação",
      label: "Histórico com datas e cargos/instituições preenchidos",
      ok: hasCareerHistory,
      message: hasCareerHistory
        ? null
        : "Inclua ao menos 1 experiência ou formação com datas, cargo/curso e empresa/instituição.",
    },
    {
      id: "location.work_models",
      group: "Localização, Modelo & Pretensão",
      label: "Localização atual e modelo de trabalho",
      ok: Boolean(currentLocation) && workModels.length >= 1,
      message:
        currentLocation && workModels.length >= 1
          ? null
          : "Preencha localização atual e selecione ao menos 1 modelo (Remoto/Híbrido/Presencial).",
    },
    {
      id: "salary.contract_types",
      group: "Localização, Modelo & Pretensão",
      label: "Tipo(s) de contrato (CLT / PJ / etc.)",
      ok: contractTypes.length >= 1,
      message:
        contractTypes.length >= 1
          ? null
          : "Selecione ao menos um tipo de contrato aceito.",
    },
    {
      id: "diversity.is_pcd",
      group: "Diversidade & Regras",
      label: "Declaração PcD (Sim/Não) definida",
      ok: pcdValid,
      message: pcdValid ? null : "Confirme o campo obrigatório PcD (Sim ou Não).",
    },
    {
      id: "strict_constraints.unknown_answer_policy",
      group: "Diversidade & Regras",
      label: "Política anti-alucinação configurada",
      ok:
        unknownPolicy === "leave_blank_and_flag_hitl" ||
        unknownPolicy === "abort_application",
      message:
        unknownPolicy === "leave_blank_and_flag_hitl" ||
        unknownPolicy === "abort_application"
          ? null
          : "Defina a política para perguntas desconhecidas.",
    },
  ];
}
