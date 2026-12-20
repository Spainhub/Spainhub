import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import ComboChart from "../components/ComboChart";
import CostImport from "../components/CostImport";
import PieChart from "../components/PieChart";
import ReportTable from "../components/ReportTable";
import StackedBars from "../components/StackedBars";
import { delta } from "../utils/delta";
import { me, mockFetch, ORG } from "../test/fixtures";
import { renderApp } from "../test/render";

const field = (code: string, name: string, series: Record<string, string | null>, extra = {}) => ({ code, name, color: null, unit: null, output_type: "currency" as const, decimals: 0, series, ...extra });
const combo = { periods: ["2026-06", "2026-07"], fields: [field("revenue", "Выручка", { "2026-06": "100", "2026-07": "107" }), field("margin", "Маржа", { "2026-06": "10", "2026-07": "12" }, { output_type: "percent", line: true })] };

describe("динамика +/−", () => {
  it("процент для денег и п.п. для процентов; нет базы или изменения — ничего", () => {
    expect(delta(107, 100)).toEqual({ text: "+7,0 %", dir: "up" });
    expect(delta(93, 100)).toEqual({ text: "−7,0 %", dir: "down" });
    expect(delta(12, 10, true)).toEqual({ text: "+2,0 п.п.", dir: "up" });
    expect(delta(5, 0)).toBeNull();
    expect(delta(100, 100)).toBeNull();
    expect(delta(null, 100)).toBeNull();
  });

  it("таблица P&L: изменение к предыдущему периоду зелёным/красным, отключается переключателем", async () => {
    const data = { periods: ["2026-05", "2026-06", "2026-07"], fields: [{ code: "rev", name: "Выручка", output_type: "currency" as const, decimals: 0, unit: null, show_total: true, row_style: "normal" as const, level: 0, negative_style: "red" as const, description: null, color: null, values: { "2026-05": "100", "2026-06": "107", "2026-07": "90", total: "297" } }] };
    render(<ReportTable data={data as never} label="P&L" />);
    const up = screen.getByText("+7,0 %"), down = screen.getByText("−15,9 %");
    expect(up).toHaveClass("up");
    expect(down).toHaveClass("down");
    await userEvent.click(screen.getByRole("checkbox", { name: /Изменение к предыдущему периоду/ }));
    expect(screen.queryByText("+7,0 %")).toBeNull();
  });
});

describe("легенда-переключатель", () => {
  it("комбо: клик по «Выручка» скрывает ряд и зачёркивает подпись; повторный клик возвращает", async () => {
    render(<ComboChart data={combo as never} label="Динамика" />);
    const btn = screen.getByRole("button", { name: /Выручка/ });
    expect(btn).toHaveAttribute("aria-pressed", "true");
    expect(document.querySelectorAll("svg.combo rect[fill^='url']").length).toBe(2);        // два столбца выручки
    await userEvent.click(btn);
    expect(btn).toHaveAttribute("aria-pressed", "false");
    expect(btn).toHaveClass("off");                                                          // стиль зачёркивания
    expect(document.querySelectorAll("svg.combo rect[fill^='url']").length).toBe(0);
    await userEvent.click(btn);
    expect(document.querySelectorAll("svg.combo rect[fill^='url']").length).toBe(2);
  });

  it("столбцы с накоплением и круговая: те же переключатели", async () => {
    const bars = [{ id: "a", label: "A", segs: [{ key: "wb", label: "WB", color: "#a23ee6", value: 10, text: "10" }, { key: "oz", label: "Ozon", color: "#1d6bff", value: 5, text: "5" }] }];
    const a = render(<StackedBars bars={bars} label="Магазины" />);
    expect(document.querySelectorAll("rect.seg").length).toBe(2);
    await userEvent.click(screen.getByRole("button", { name: "WB" }));
    expect(document.querySelectorAll("rect.seg").length).toBe(1);
    a.unmount();
    const pie = { slices: [{ code: "x", name: "X", color: null, unit: null, output_type: "currency" as const, decimals: 0, value: "70" }, { code: "y", name: "Y", color: null, unit: null, output_type: "currency" as const, decimals: 0, value: "30" }] };
    render(<PieChart data={pie} label="Доли" />);
    expect(document.querySelectorAll("path.seg").length).toBe(2);
    await userEvent.click(screen.getByRole("button", { name: "X" }));
    expect(screen.getByRole("button", { name: "X" })).toHaveClass("off");
    expect(document.querySelectorAll("circle.seg, path.seg").length).toBe(1);
  });
});

describe("себестоимость: шаблон Excel всегда доступен", () => {
  it("на странице себестоимости есть скачивание шаблона и загрузка файла, в т.ч. когда цены уже загружены", async () => {
    mockFetch({ "GET /api/v1/auth/me": me("admin"), [`GET /api/v1/orgs/${ORG}/costs/items`]: [{ marketplace: "wildberries", vendor_code: "ART-1", nm_id: 1, name: "Тест", sold_qty: 3, cost_id: 5, cost_per_unit: "100", valid_from: "2000-01-01", covered: true }] });
    renderApp("/costs");
    const card = (await screen.findByText("Обновить себестоимость через Excel-шаблон")).closest("section") as HTMLElement;
    expect(within(card).getByRole("button", { name: "Скачать шаблон" })).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Выбрать файл" })).toBeInTheDocument();
  });

  it("наблюдатель может скачать шаблон, но не загружать", () => {
    render(<CostImport org={ORG} canWrite={false} />);
    expect(screen.getByRole("button", { name: "Скачать шаблон" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Выбрать файл" })).toBeNull();
  });
});

describe("оформление", () => {
  it("логотип: WINS тёмным, COMS оранжевым", async () => {
    mockFetch({ "GET /api/v1/auth/me": me("admin"), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [] });
    renderApp("/connections");
    const brand = (await screen.findAllByText("COMS"))[0];
    expect(brand.tagName).toBe("SPAN");
    expect(brand.parentElement).toHaveTextContent("WINSCOMS");
    expect(brand.parentElement?.firstChild?.textContent).toBe("WINS");
  });
});
