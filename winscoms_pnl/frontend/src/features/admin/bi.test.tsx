import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { BiData } from "../../api/types";
import BiView from "../../components/BiView";
import { dashboard, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

beforeEach(() => localStorage.clear());
const m = { code: "rev", name: "Выручка", color: null, unit: null, output_type: "currency" as const, decimals: null };
const cfg = { rows: "vendor_code", columns: "measures" as const, measures: ["rev"], granularity: "month" as const, top_n: 20, other: true, totals: true, heat: true };
const data = (over: Partial<BiData> = {}): BiData => ({ kind: "pivot", config: cfg, rows: "vendor_code", columns: [{ key: "total", label: "Итого" }], measures: [m], marketplaces: ["Wildberries"], hidden_rows: 1, totals: { rev: "1285.00" },
  table: [{ key: "A", label: "A", cells: { total: { rev: "1230.00" } } }, { key: "__other__", label: "Прочее", cells: { total: { rev: "55.00" } } }], ...over });

describe("конструктор отчётов", () => {
  it("сводная: строки, «Прочее», итоги и пометка о свёрнутых строках", () => {
    render(<BiView d={data()} title="Артикулы" />);
    const t = screen.getByRole("table", { name: "Артикулы" });
    expect(within(t).getByText("Прочее")).toBeInTheDocument();
    expect(t).toHaveTextContent("1 230,00"); expect(t).toHaveTextContent("Итого"); expect(t).toHaveTextContent("1 285,00");
    expect(screen.getByText(/ещё 1 свёрнуты/)).toBeInTheDocument();
  });
  it("сводная «строка × период»: столбцы-периоды и итоговый столбец", () => {
    const d = data({ config: { ...cfg, columns: "period" }, columns: [{ key: "2026-07", label: "2026-07" }, { key: "total", label: "Итого" }], hidden_rows: 0,
      table: [{ key: "B", label: "B", cells: { "2026-07": { rev: "50.00" }, total: { rev: "70.00" } } }] });
    render(<BiView d={d} title="Сводная" />);
    const t = screen.getByRole("table", { name: "Сводная" });
    expect(within(t).getAllByRole("columnheader")).toHaveLength(3);
    expect(t).toHaveTextContent("50,00"); expect(t).toHaveTextContent("70,00");
  });
  it("столбцы рядом: диаграмма по периодам выводится", () => {
    const d = data({ kind: "columns", config: { ...cfg, rows: "period", totals: false }, rows: "period", hidden_rows: 0,
      table: [{ key: "2026-06", label: "2026-06", cells: { total: { rev: "10.00" } } }, { key: "2026-07", label: "2026-07", cells: { total: { rev: "20.00" } } }] });
    const { container } = render(<BiView d={d} title="Рядом" />);
    expect(container.querySelector("svg, [role=img]")).not.toBeNull();
  });
  it("ABC: классы, доли и накопленная доля", () => {
    const d = data({ kind: "abc", hidden_rows: 0, table: [{ key: "x1", label: "ART-1", cells: { total: { rev: "900.00" } } }, { key: "x2", label: "ART-2", cells: { total: { rev: "100.00" } } }],
      abc: { rows: { x1: { share: "90.00", cum: "90.00", cls: "A" }, x2: { share: "10.00", cum: "100.00", cls: "C" } }, counts: { A: 1, B: 0, C: 1 }, positive_total: "1000.00" } });
    render(<BiView d={d} title="ABC по артикулам" />);
    const t = screen.getByRole("table", { name: "ABC по артикулам" });
    expect(t).toHaveTextContent("90,00 %"); expect(t).toHaveTextContent("100,00 %"); expect(within(t).getAllByText(/^[ABC]$/).map((x) => x.textContent)).toEqual(["A", "C"]);
    expect(screen.getByText(/первые 80 %/)).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("undef");          // подписи оси — названия строк, а не «undef»
  });
  it("карточки показателей и пустое состояние", () => {
    const { unmount } = render(<BiView d={data({ kind: "kpi" })} title="Карточки" />);
    expect(screen.getByText("Выручка")).toBeInTheDocument(); expect(screen.getByText(/1 285,00/)).toBeInTheDocument();
    unmount();
    render(<BiView d={data({ table: [] })} title="Пусто" />);
    expect(screen.getByText("Нет данных за период")).toBeInTheDocument();
  });
  it("админка: отчёт создаётся только с названием и показателем, предпросмотр просит организацию", async () => {
    const { calls } = mockFetch({
      "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [{ id: ORG, name: "ООО Ромашка", is_active: true }], "GET /api/v1/admin/users": [],
      "GET /api/v1/admin/bi/catalog": { dimensions: [{ key: "vendor_code", title: "Артикул продавца", reports: ["wildberries", "ozon"] }, { key: "brand", title: "Бренд", reports: ["wildberries"] }], kinds: ["bar", "pivot"], granularities: ["month"] },
      "GET /api/v1/admin/bi/reports": [], "GET /api/v1/admin/calculations/general": [{ code: "rev", name: "Выручка", output_type: "currency", is_active: true, position: 0, display: {}, expressions: {}, versions: {} }],
      "POST /api/v1/admin/bi/reports": { id: "r1" }, [`POST /api/v1/orgs/${ORG}/bi/preview`]: data(),
    });
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("tab", { name: "Конструктор отчётов" }));
    const form = await screen.findByRole("form", { name: "Отчёт конструктора" });
    const add = within(form).getByRole("button", { name: "Добавить отчёт" });
    await userEvent.type(within(form).getByLabelText("Название"), "Топ артикулов");
    expect(add).toBeDisabled();
    await userEvent.click(within(form).getByLabelText("Выручка"));
    expect(add).toBeEnabled();
    await userEvent.click(within(form).getByRole("button", { name: /Показать/ }));
    expect(await within(form).findByText("Выберите организацию для предпросмотра")).toBeInTheDocument();
    await userEvent.selectOptions(within(form).getByLabelText("Организация для предпросмотра"), ORG);
    await userEvent.click(within(form).getByRole("button", { name: /Показать/ }));
    expect(await within(form).findByRole("table", { name: "Топ артикулов" })).toBeInTheDocument();
    await userEvent.click(add);
    const post = calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/admin/bi/reports"))!;
    expect(JSON.parse(post.init!.body as string)).toMatchObject({ title: "Топ артикулов", kind: "pivot", config: { rows: "vendor_code", measures: ["rev"], top_n: 20 } });
  });
});

describe("водопад", () => {
  it("шаги: начало, вычет по модулю, прибавка и итог; таблица значений", async () => {
    const { buildSteps } = await import("../../components/Waterfall");
    const mm = (code: string, name: string) => ({ code, name, color: null, unit: null, output_type: "currency" as const, decimals: null });
    const steps = buildSteps([mm("rev", "Выручка"), mm("comm", "Комиссия"), mm("bonus", "Бонусы")], { rev: "1000.00", comm: "-200.00", bonus: "50.00" }, ["comm"]);
    expect(steps.map((s) => [s.name, s.value, s.kind])).toEqual([["Выручка", 1000, "start"], ["Комиссия", -200, "down"], ["Бонусы", 50, "up"], ["Итог", 850, "end"]]);
    render(<BiView d={data({ kind: "waterfall", config: { ...cfg, negate: ["comm"] }, measures: [mm("rev", "Выручка"), mm("comm", "Комиссия")], totals: { rev: "1000.00", comm: "200.00" }, table: [] })} title="Водопад" />);
    const t = screen.getByRole("table", { name: "Водопад: значения" });
    expect(t).toHaveTextContent("Итог"); expect(t).toHaveTextContent("800,00");
    expect(screen.getByRole("img", { name: "Водопад" })).toBeInTheDocument();
  });
});
