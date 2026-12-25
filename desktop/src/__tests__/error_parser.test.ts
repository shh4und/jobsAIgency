import { describe, expect, it } from "vitest";
import { parseJobError } from "../lib/errorParser";

describe("parseJobError", () => {
  it("parses OpenRouter 429 rate-limit error with provider/model and stage", () => {
    const raw =
      "apply failed: Error code: 429 - {'error': {'message': 'google/gemma-4-31b-it is temporarily rate-limited upstream.', 'code': 429, 'metadata': {'provider_name': 'Google'}}}";
    const parsed = parseJobError(raw);

    expect(parsed.kind).toBe("rate_limit");
    expect(parsed.code).toBe("429 Rate Limit");
    expect(parsed.stage).toBe("apply");
    expect(parsed.model).toBe("google/gemma-4-31b-it");
    expect(parsed.summary).toBe(
      "google/gemma-4-31b-it is temporarily rate-limited upstream.",
    );
    expect(parsed.suggestChangeModel).toBe(true);
  });

  it("parses 402 insufficient credits error in triage", () => {
    const raw =
      "triage LLM error: HTTP 402 Insufficient credits for model='deepseek/deepseek-chat'";
    const parsed = parseJobError(raw);

    expect(parsed.kind).toBe("credits");
    expect(parsed.code).toBe("402 Créditos Insuficientes");
    expect(parsed.stage).toBe("triage");
    expect(parsed.model).toBe("deepseek/deepseek-chat");
    expect(parsed.suggestChangeModel).toBe(true);
  });

  it("parses Playwright timeout traceback cleanly", () => {
    const raw = [
      "Traceback (most recent call last):",
      '  File "src/scraper/extractor.py", line 88, in fetch_jd',
      "    page.goto(url)",
      "playwright._impl._errors.TimeoutError: Page.goto: Timeout 30000ms exceeded.",
    ].join("\n");
    const parsed = parseJobError(raw);

    expect(parsed.kind).toBe("timeout");
    expect(parsed.code).toBe("Timeout");
    expect(parsed.stage).toBe("fetch-jd");
    expect(parsed.model).toBeNull();
    expect(parsed.summary).toContain("Timeout 30000ms exceeded");
    expect(parsed.suggestChangeModel).toBe(false);
  });

  it("falls back gracefully for generic errors", () => {
    const raw = "Falha inesperada ao gerar PDF no Resume-Matcher";
    const parsed = parseJobError(raw);

    expect(parsed.kind).toBe("unknown");
    expect(parsed.code).toBe("Erro na Execução");
    expect(parsed.stage).toBe("build-cv");
    expect(parsed.summary).toBe(raw);
    expect(parsed.suggestChangeModel).toBe(false);
  });
});
