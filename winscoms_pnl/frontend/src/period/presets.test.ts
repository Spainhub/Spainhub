import { describe, expect, it } from "vitest";
import { presets } from "./PeriodContext";

describe("быстрые периоды", () => {
  it("«Последние 3 месяца» — текущий и два предыдущих календарных месяца до сегодня", () => {
    const p = presets(new Date(2026, 6, 15)).find((x) => x.id === "3m")!;
    expect(p.label).toBe("Последние 3 месяца");
    expect([p.from, p.to]).toEqual(["2026-05-01", "2026-07-15"]);
  });
  it("переход через границу года", () => {
    const p = presets(new Date(2027, 0, 10)).find((x) => x.id === "3m")!;
    expect([p.from, p.to]).toEqual(["2026-11-01", "2027-01-10"]);
  });
});
