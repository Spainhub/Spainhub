import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { attachTableSort, cellValue } from "./tableSort";
import { useEffect, useRef } from "react";

function T() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => (ref.current ? attachTableSort(ref.current) : undefined), []);
  return (
    <div ref={ref}><table className="plain"><thead><tr><th>Имя</th><th className="num">Сумма</th></tr></thead>
      <tbody><tr><td>B</td><td>1 200,50 ₽</td></tr><tr><td>A</td><td>−300,00 ₽</td></tr><tr><td>C</td><td>15 000,00 ₽</td></tr>
        <tr className="bi-total"><td>Итого</td><td>999 999,00 ₽</td></tr></tbody></table></div>
  );
}
const names = () => screen.getAllByRole("row").slice(1).map((r) => (r as HTMLTableRowElement).cells[0].textContent);

describe("сортировка таблиц по заголовку", () => {
  it("число — сначала большие; повторный клик — наоборот; «Итого» остаётся внизу", async () => {
    render(<T />);
    await userEvent.click(screen.getByRole("columnheader", { name: "Сумма" }));
    expect(names()).toEqual(["C", "B", "A", "Итого"]);
    await userEvent.click(screen.getByRole("columnheader", { name: "Сумма" }));
    expect(names()).toEqual(["A", "B", "C", "Итого"]);
  });
  it("текст — по алфавиту, затем в обратном порядке", async () => {
    render(<T />);
    await userEvent.click(screen.getByRole("columnheader", { name: "Имя" }));
    expect(names()).toEqual(["A", "B", "C", "Итого"]);
    await userEvent.click(screen.getByRole("columnheader", { name: "Имя" }));
    expect(names()).toEqual(["C", "B", "A", "Итого"]);
  });
  it("разбор чисел", () => {
    expect(cellValue("1 200,50 ₽")).toBe(1200.5); expect(cellValue("−5,0 %")).toBe(-5); expect(cellValue("ART-001")).toBe("art-001"); expect(cellValue("—")).toBe("—");
  });
});
