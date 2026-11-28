import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../test/fixtures";
import { renderApp } from "../test/render";

describe("левое меню", () => {
  beforeEach(() => localStorage.clear());

  it("сворачивается и разворачивается, состояние запоминается; в свёрнутом виде у пунктов есть подсказки", async () => {
    mockFetch({ "GET /api/v1/auth/me": me(), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [], [`GET /api/v1/orgs/${ORG}/reports/overview`]: { detail: "x" } });
    const { unmount } = renderApp("/connections");
    const btn = await screen.findByRole("button", { name: "Свернуть меню" });
    expect(btn).toHaveAttribute("aria-expanded", "true");
    expect(document.querySelector(".shell")).not.toHaveClass("nav-collapsed");
    await userEvent.click(btn);
    expect(document.querySelector(".shell")).toHaveClass("nav-collapsed");
    expect(screen.getByRole("button", { name: "Развернуть меню" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("link", { name: "P&L отчёт" })).toHaveAttribute("title", "P&L отчёт");   // иконка + подсказка
    unmount();
    renderApp("/connections");                                                                      // после перезагрузки остаётся свёрнутым
    await screen.findByRole("button", { name: "Развернуть меню" });
    expect(document.querySelector(".shell")).toHaveClass("nav-collapsed");
    await userEvent.click(screen.getByRole("button", { name: "Развернуть меню" }));
    expect(document.querySelector(".shell")).not.toHaveClass("nav-collapsed");
  });
});
