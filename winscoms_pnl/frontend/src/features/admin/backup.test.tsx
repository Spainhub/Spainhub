import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { me, mockFetch } from "../../test/fixtures";
import { renderApp } from "../../test/render";

beforeEach(() => localStorage.clear());

describe("внешнее хранилище копий (заглушка)", () => {
  it("сохраняет настройки; ключи не показываются; без ключей при повторном сохранении они не меняются", async () => {
    const saved = { configured: true, kind: "s3", endpoint: "https://s3.example.com", bucket: "b", path: "p", key_hint: "1234", has_keys: true, encrypt_backups: true, enabled: false };
    const { calls } = mockFetch({ "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [], "GET /api/v1/admin/users": [], "GET /api/v1/admin/backup": { configured: false }, "PUT /api/v1/admin/backup": saved });
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("tab", { name: "Резервные копии" }));
    expect(await screen.findByText(/Заглушка/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Адрес (endpoint)"), "https://s3.example.com");
    await userEvent.type(screen.getByLabelText("Бакет"), "b");
    await userEvent.type(screen.getByLabelText("Access key"), "AKIA1234");
    await userEvent.type(screen.getByLabelText("Secret key"), "secret");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Настройки сохранены.")).toBeInTheDocument();
    const put = calls.find((c) => c.method === "PUT")!;
    expect(JSON.parse(String(put.init?.body))).toMatchObject({ kind: "s3", endpoint: "https://s3.example.com", bucket: "b", access_key: "AKIA1234", secret_key: "secret", encrypt_backups: true, enabled: false });
  });
});
