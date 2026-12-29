import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { me, mockFetch } from "../../test/fixtures";
import { renderApp } from "../../test/render";

beforeEach(() => localStorage.clear());
const gen = (code: string, name: string) => ({ code, name, output_type: "currency", is_active: true, position: 0, display: {}, expressions: {}, versions: {} });

describe("админка: блоки аналитики", () => {
  it("суперадмин создаёт блок: вид, показатели, порядок; кнопка недоступна без показателей", async () => {
    const { calls } = mockFetch({
      "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [], "GET /api/v1/admin/users": [],
      "GET /api/v1/admin/analytics-widgets": [{ id: "w1", title: "Старый блок", kind: "pie", fields: ["rev"], wide: true, position: 1, is_active: true }],
      "GET /api/v1/admin/calculations/general": [gen("rev", "Выручка"), gen("tax", "Налог")],
      "POST /api/v1/admin/analytics-widgets": { id: "w2" },
    });
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("tab", { name: "Аналитика" }));
    const t = await screen.findByRole("table", { name: "Блоки аналитики" });
    expect(t).toHaveTextContent("Старый блок"); expect(t).toHaveTextContent("Доли показателей"); expect(t).toHaveTextContent("Выручка");
    const form = screen.getByRole("form", { name: "Блок аналитики" });
    const add = within(form).getByRole("button", { name: "Добавить блок" });
    await userEvent.type(within(form).getByLabelText("Название"), "Выручка и налог");
    expect(add).toBeDisabled();
    await userEvent.click(within(form).getByLabelText("Выручка")); await userEvent.click(within(form).getByLabelText("Налог"));
    await userEvent.selectOptions(within(form).getByLabelText("Вид диаграммы"), "combo");
    await userEvent.click(add);
    const post = calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("analytics-widgets"))!;
    expect(JSON.parse(post.init!.body as string)).toMatchObject({ title: "Выручка и налог", kind: "combo", fields: ["rev", "tax"], wide: true });
  });
});
