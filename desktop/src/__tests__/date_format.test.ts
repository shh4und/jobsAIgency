import { afterEach, describe, expect, it } from "vitest";
import {
  DEFAULT_DATE_LOCALE,
  formatDate,
  formatDateTime,
  formatPeriodBucket,
  formatRelativeDate,
  formatShortDate,
  formatTime,
  fromEpochSeconds,
  getActiveDateLocale,
  setActiveDateLocale,
} from "../lib/dateFormat";

describe("dateFormat — BR & USA presets", () => {
  afterEach(() => {
    setActiveDateLocale(DEFAULT_DATE_LOCALE);
  });

  it("defaults to BR locale and allows switching active locale", () => {
    expect(DEFAULT_DATE_LOCALE).toBe("BR");
    expect(getActiveDateLocale()).toBe("BR");

    setActiveDateLocale("USA");
    expect(getActiveDateLocale()).toBe("USA");
    expect(formatDate("2026-12-31")).toBe("12/31/2026");
  });

  it("formats date-only YYYY-MM-DD strings without timezone shift", () => {
    // Critical regression guard: date-only strings must NEVER shift to previous day in negative UTC offsets
    expect(formatDate("2026-12-31", { locale: "BR" })).toBe("31/12/2026");
    expect(formatDate("2026-01-01", { locale: "BR" })).toBe("01/01/2026");
    expect(formatShortDate("2026-12-31", { locale: "BR" })).toBe("31/12");

    expect(formatDate("2026-12-31", { locale: "USA" })).toBe("12/31/2026");
    expect(formatDate("2026-01-01", { locale: "USA" })).toBe("01/01/2026");
    expect(formatShortDate("2026-12-31", { locale: "USA" })).toBe("Dec 31");
    expect(formatShortDate("2026-01-05", { locale: "USA" })).toBe("Jan 05");

    // formatDateTime on date-only returns date part cleanly without fabricated 00:00
    expect(formatDateTime("2026-12-31", { locale: "BR" })).toBe("31/12/2026");
    expect(formatDateTime("2026-12-31", { locale: "USA" })).toBe("12/31/2026");
  });

  it("formats local Date objects in BR (24h) and USA (12h AM/PM)", () => {
    const morning = new Date(2026, 11, 31, 9, 5, 7, 42);
    const midnight = new Date(2026, 0, 1, 0, 15, 0);
    const noon = new Date(2026, 5, 15, 12, 30, 45);
    const afternoon = new Date(2026, 11, 31, 23, 53, 9, 123);

    // BR
    expect(formatDate(morning, { locale: "BR" })).toBe("31/12/2026");
    expect(formatShortDate(morning, { locale: "BR" })).toBe("31/12");
    expect(formatDateTime(morning, { locale: "BR" })).toBe("31/12/2026 09:05");
    expect(formatDateTime(afternoon, { locale: "BR" })).toBe("31/12/2026 23:53");
    expect(formatDateTime(afternoon, { locale: "BR", seconds: true })).toBe(
      "31/12/2026 23:53:09",
    );
    expect(formatDateTime(afternoon, { locale: "BR", compact: true })).toBe(
      "31/12 23:53",
    );
    expect(formatTime(morning, { locale: "BR" })).toBe("09:05:07");
    expect(formatTime(morning, { locale: "BR", seconds: false })).toBe("09:05");
    expect(formatTime(morning, { locale: "BR", ms: true })).toBe("09:05:07.042");

    // USA
    expect(formatDate(morning, { locale: "USA" })).toBe("12/31/2026");
    expect(formatShortDate(morning, { locale: "USA" })).toBe("Dec 31");
    expect(formatDateTime(morning, { locale: "USA" })).toBe(
      "12/31/2026 09:05 AM",
    );
    expect(formatDateTime(midnight, { locale: "USA" })).toBe(
      "01/01/2026 12:15 AM",
    );
    expect(formatDateTime(noon, { locale: "USA" })).toBe(
      "06/15/2026 12:30 PM",
    );
    expect(formatDateTime(afternoon, { locale: "USA" })).toBe(
      "12/31/2026 11:53 PM",
    );
    expect(formatTime(afternoon, { locale: "USA" })).toBe("11:53:09 PM");
    expect(formatTime(afternoon, { locale: "USA", ms: true })).toBe(
      "11:53:09.123 PM",
    );
  });

  it("converts UTC ISO strings (Z and +00:00) to local timezone consistently", () => {
    const isoZ = "2026-12-31T14:53:09Z";
    const isoOffset = "2026-12-31T14:53:09+00:00";
    const expected = new Date(isoZ);

    const dd = String(expected.getDate()).padStart(2, "0");
    const mm = String(expected.getMonth() + 1).padStart(2, "0");
    const yyyy = expected.getFullYear();
    const hh = String(expected.getHours()).padStart(2, "0");
    const min = String(expected.getMinutes()).padStart(2, "0");
    const sec = String(expected.getSeconds()).padStart(2, "0");

    expect(formatDateTime(isoZ, { locale: "BR" })).toBe(
      `${dd}/${mm}/${yyyy} ${hh}:${min}`,
    );
    expect(formatDateTime(isoOffset, { locale: "BR", seconds: true })).toBe(
      `${dd}/${mm}/${yyyy} ${hh}:${min}:${sec}`,
    );
    expect(formatTime(isoZ, { locale: "BR" })).toBe(`${hh}:${min}:${sec}`);
  });

  it("handles epoch seconds via fromEpochSeconds and invalid/empty inputs gracefully", () => {
    const dt = fromEpochSeconds(1767193200); // 2025-12-31T15:00:00Z
    expect(dt).toBeInstanceOf(Date);
    expect(formatDate(dt, { locale: "BR" })).toMatch(/^\d{2}\/\d{2}\/\d{4}$/);

    expect(fromEpochSeconds(null)).toBeNull();
    expect(fromEpochSeconds(Number.NaN)).toBeNull();
    expect(formatDate(null)).toBe("—");
    expect(formatDate("", { fallback: "" })).toBe("");
    expect(formatDate("not-a-date")).toBe("—");
    expect(formatDate("2026-02-31")).toBe("—"); // invalid calendar date
    expect(formatTime("2026-12-31")).toBe("—");
  });

  it("formats relative dates in BR and USA with fallback to full date-time after 24h", () => {
    const now = new Date(2026, 11, 31, 12, 0, 0).getTime();

    expect(
      formatRelativeDate(new Date(now - 20_000), { locale: "BR", now }),
    ).toBe("agora");
    expect(
      formatRelativeDate(new Date(now - 20_000), { locale: "USA", now }),
    ).toBe("just now");

    expect(
      formatRelativeDate(new Date(now - 15 * 60_000), { locale: "BR", now }),
    ).toBe("há 15 min");
    expect(
      formatRelativeDate(new Date(now - 15 * 60_000), { locale: "USA", now }),
    ).toBe("15m ago");

    expect(
      formatRelativeDate(new Date(now - 5 * 3600_000), { locale: "BR", now }),
    ).toBe("há 5h");
    expect(
      formatRelativeDate(new Date(now - 5 * 3600_000), { locale: "USA", now }),
    ).toBe("5h ago");

    const twoDaysAgo = new Date(2026, 11, 29, 10, 30, 0);
    expect(formatRelativeDate(twoDaysAgo, { locale: "BR", now })).toBe(
      "29/12/2026 10:30",
    );
    expect(formatRelativeDate(twoDaysAgo, { locale: "USA", now })).toBe(
      "12/29/2026 10:30 AM",
    );
  });

  it("formats cost time-series buckets (day, month, week)", () => {
    expect(formatPeriodBucket("2026-12-31", { locale: "BR" })).toBe("31/12");
    expect(formatPeriodBucket("2026-12-31", { locale: "USA" })).toBe("Dec 31");
    expect(formatPeriodBucket("2026-12", { locale: "BR" })).toBe("12/2026");
    expect(formatPeriodBucket("2026-12", { locale: "USA" })).toBe("Dec 2026");
    expect(formatPeriodBucket("2026-W53", { locale: "BR" })).toBe("2026-W53");
  });
});
