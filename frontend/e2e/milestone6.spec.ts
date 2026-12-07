import { expect, test } from "@playwright/test";
import path from "node:path";

const password = "e2e-password-123";
const fixtures = path.join(import.meta.dirname, "fixtures");

test("verify an Arabic → English translation, filter issues and export", async ({ page, request }) => {
  const email = `m6-${Date.now()}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email, password } });
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();

  await page.getByRole("link", { name: "Documents" }).click();
  await page.getByTestId("file-input").setInputFiles([path.join(fixtures, "contract-ar.txt"), path.join(fixtures, "contract-en.txt")]);
  await expect(page.getByTestId("document-row").getByText("Ready")).toHaveCount(2, { timeout: 30_000 });

  // Dashboard quick action leads to the translation page.
  await page.getByRole("link", { name: "Dashboard" }).click();
  await page.getByRole("button", { name: "Verify translation" }).click();
  await expect(page.getByRole("heading", { name: "Translation verification" })).toBeVisible();

  // Arabic document is pre-selected as the source.
  await expect(page.getByTestId("tr-source").locator("option:checked")).toHaveText(/contract-ar\.txt/);
  await expect(page.getByTestId("tr-target").locator("option:checked")).toHaveText(/contract-en\.txt/);
  await page.getByRole("button", { name: "Verify translation" }).click();

  await expect(page.getByTestId("tr-summary")).toContainText(/issue|mismatch/i, { timeout: 30_000 });
  // Source column is right-to-left.
  await expect(page.getByTestId("tr-issue-row").first().locator("div").first()).toHaveAttribute("dir", "rtl");

  await page.getByTestId("tr-filter-numeric").click();
  await expect(page.getByTestId("tr-issue-row")).toHaveCount(1);
  await expect(page.getByTestId("tr-issue-row")).toContainText("15,800");
  await page.getByTestId("tr-next").click();
  await expect(page.getByTestId("tr-detail")).toContainText("Number mismatch");
  await expect(page.getByTestId("tr-detail")).toContainText("18500");

  await page.getByTestId("tr-filter-meaning").click();
  await expect(page.getByTestId("tr-issue-row").filter({ hasText: "may disclose" })).toHaveCount(1);

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "PDF report" }).click();
  expect((await download).suggestedFilename()).toBe("translation-check.pdf");
});
