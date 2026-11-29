import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Me } from "../api/types";
import { me, mockFetch, ORG } from "../test/fixtures";
import { renderApp } from "../test/render";

const noOrg = (platform: boolean): Me => ({ ...me("admin", platform), memberships: [] });

describe("пользователь без личного кабинета", () => {
  it("обычному пользователю — понятное объяснение", async () => {
    mockFetch({ "GET /api/v1/auth/me": noOrg(false) });
    renderApp("/pnl");
    expect(await screen.findByText("Вы пока не состоите ни в одном личном кабинете")).toBeInTheDocument();
  });

  it("суперадминистратор видит список кабинетов и открывает его только для просмотра", async () => {
    mockFetch({
      "GET /api/v1/auth/me": noOrg(true),
      "GET /api/v1/admin/organizations": [{ id: ORG, name: "Существующая", is_active: true }],
      [`POST /api/v1/admin/organizations/${ORG}/view`]: null,
      [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [],
    });
    renderApp("/connections");
    await userEvent.click(await screen.findByRole("button", { name: "Открыть кабинет Существующая" }));
    expect(await screen.findByText(/Режим просмотра: личный кабинет «Существующая»/)).toBeInTheDocument();
  });
});
