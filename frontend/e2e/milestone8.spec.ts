import { expect, test } from "@playwright/test";
import { execSync } from "node:child_process";
import path from "node:path";

const password = "e2e-password-123";
const backend = path.join(import.meta.dirname, "..", "..", "backend");
// How to promote a user to admin. Default: the local backend's CLI. In Docker set e.g.
// E2E_ADMIN_CMD="docker compose exec -T -e PAPERPILOT_ADMIN_PASSWORD backend python -m app.cli create-admin --email"
const adminCmd = process.env.E2E_ADMIN_CMD ?? `cd ${backend} && python3 -m app.cli create-admin --email`;

async function signIn(page: import("@playwright/test").Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Dashboard" })).toBeVisible();
}

test("admin sets a user's quota and a retention policy; the user sees and hits them", async ({ browser, request }) => {
  const stamp = Date.now();
  const adminEmail = `m8-admin-${stamp}@example.com`;
  const userEmail = `m8-user-${stamp}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email: adminEmail, password } });
  await request.post("/api/v1/auth/register", { data: { email: userEmail, password } });
  execSync(`${adminCmd} ${adminEmail}`, { env: { ...process.env, PAPERPILOT_ADMIN_PASSWORD: password }, stdio: "ignore" });

  const adminPage = await (await browser.newContext()).newPage();
  await signIn(adminPage, adminEmail);
  await adminPage.getByRole("link", { name: "Administration" }).click();
  await expect(adminPage.getByTestId("admin-overview")).toContainText("Malware scanner");

  // Per-user quota: one document.
  await adminPage.getByTestId("admin-tab-users").click();
  await adminPage.getByRole("searchbox").fill(userEmail);
  await adminPage.getByTestId("quota-button").click();
  await adminPage.getByTestId("quota-editor").getByTestId("limit-documents").fill("1");
  await adminPage.getByTestId("quota-editor").getByRole("button", { name: "Save" }).click();
  await expect(adminPage.getByTestId("quota-editor").getByTestId("usage-meters")).toContainText(/Documents\s*0 \/ 1(?!\d)/);

  // Workspace retention policy (long enough not to delete anything during the tests).
  await adminPage.getByTestId("admin-tab-settings").click();
  await adminPage.getByTestId("retention-docs").fill("3650");
  await adminPage.getByTestId("save-settings").click();
  await expect(adminPage.getByText("Saved")).toBeVisible();

  const userPage = await (await browser.newContext()).newPage();
  await signIn(userPage, userEmail);
  await userPage.getByRole("link", { name: "Documents" }).click();
  await expect(userPage.getByTestId("retention-note")).toContainText("3650 days");
  await userPage.getByTestId("file-input").setInputFiles({ name: "one.txt", mimeType: "text/plain", buffer: Buffer.from("Card 4111 1111 1111 1111.") });
  await expect(userPage.getByTestId("document-row").getByText("Ready")).toHaveCount(1, { timeout: 30_000 });
  await userPage.getByTestId("file-input").setInputFiles({ name: "two.txt", mimeType: "text/plain", buffer: Buffer.from("Second document.") });
  await expect(userPage.getByText("Document limit reached (1 of 1).")).toBeVisible();

  // Sensitive-information warning on the document (counts only).
  await userPage.getByTestId("document-row").getByRole("link").first().click();
  await userPage.getByRole("tab", { name: "Details" }).click();
  await expect(userPage.getByTestId("sensitive-note")).toContainText("payment card ×1");

  await userPage.getByRole("link", { name: "Settings" }).click();
  await expect(userPage.getByTestId("usage-meters")).toContainText("1 / 1");

  // The audit log shows both admin changes; then clear the retention policy again.
  await adminPage.getByTestId("admin-tab-audit").click();
  await expect(adminPage.getByTestId("audit-rows")).toContainText("admin.quota_updated");
  await expect(adminPage.getByTestId("audit-rows")).toContainText("admin.settings_updated");
  await adminPage.getByTestId("admin-tab-settings").click();
  await adminPage.getByTestId("retention-docs").fill("");
  await adminPage.getByTestId("save-settings").click();
  await expect(adminPage.getByText("Saved")).toBeVisible();
});
