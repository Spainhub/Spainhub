import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { SyncJob } from "../../api/types";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const job = (i: number, status: SyncJob["status"] = "succeeded"): SyncJob => ({
  id: `j${i}`, seller_account_id: "a1", kind: "daily", period_from: "2026-08-01", period_to: "2026-11-27", status, pages_fetched: 1, records_fetched: 5, records_saved: 5,
  attempts: 0, error_code: null, error_message: status === "failed" ? "Ключ отклонён" : null, scheduled_at: "x", started_at: null, finished_at: null, created_at: `2026-11-${String(10 + i).padStart(2, "0")}T10:00:00Z`,
});

describe("журнал загрузок", () => {
  it("админка: запрашивает и показывает не более 10 последних записей, статусы по-русски", async () => {
    const { calls } = mockFetch({
      "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [], "GET /api/v1/admin/users": [],
      "GET /api/v1/admin/sync-jobs": Array.from({ length: 14 }, (_, i) => job(i, i === 0 ? "failed" : "succeeded")),
    });
    renderApp("/admin");
    const card = (await screen.findByText("Последние загрузки")).closest("section")!;
    expect(calls.find((c) => c.url.pathname.endsWith("/admin/sync-jobs"))!.url.searchParams.get("limit")).toBe("10");
    expect(await within(card).findAllByRole("row")).toHaveLength(11);                    // шапка + 10 записей
    expect(within(card).getByText("Ошибка")).toBeInTheDocument();
    expect(within(card).queryByText("failed")).toBeNull();
    expect(within(card).queryByText("succeeded")).toBeNull();
  });

  it("подключения: история загрузок магазина — последние 10 записей", async () => {
    const B = `/api/v1/orgs/${ORG}/seller-accounts`;
    mockFetch({
      "GET /api/v1/auth/me": me(),
      [`GET ${B}`]: [{ id: "a1", marketplace: "wildberries", name: "М", client_id: null, token_hint: "ab12", status: "active", last_validated_at: null, last_sync_at: null, created_at: "x" }],
      [`GET ${B}/a1/sync-jobs`]: Array.from({ length: 14 }, (_, i) => job(i)),
      [`GET ${B}/a1/normalization`]: { raw_records: 1, normalized: 1, by_status: {}, by_category: {}, needs_attention: 0 },
    });
    renderApp("/connections");
    const card = (await screen.findByText("История загрузок")).closest("section")!;
    expect(await within(card).findAllByRole("row")).toHaveLength(11);
    expect(await screen.findByText(/Показаны последние 10 записей из 14/)).toBeInTheDocument();
  });
});
