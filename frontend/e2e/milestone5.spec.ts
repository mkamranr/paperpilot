import { expect, test } from "@playwright/test";
import path from "node:path";

const password = "e2e-password-123";
const fixtures = path.join(import.meta.dirname, "fixtures");

test("compare two contract versions, filter by severity, inspect and export", async ({ page, request }) => {
  const email = `m5-${Date.now()}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email, password } });
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();

  await page.getByRole("link", { name: "Documents" }).click();
  await page.getByTestId("file-input").setInputFiles([
    path.join(fixtures, "employment-v1.txt"),
    path.join(fixtures, "employment-v2.txt"),
  ]);
  await expect(page.getByTestId("document-row").getByText("Ready")).toHaveCount(2, { timeout: 30_000 });

  await page.getByRole("link", { name: "Comparisons" }).click();
  await page.getByTestId("cmp-a").selectOption({ label: "employment-v1.txt" });
  await page.getByTestId("cmp-b").selectOption({ label: "employment-v2.txt" });
  await page.getByRole("button", { name: "Compare", exact: true }).click();

  await expect(page.getByTestId("cmp-summary")).toContainText("difference(s) found", { timeout: 30_000 });
  await expect(page.getByTestId("cmp-summary")).toContainText("3 critical");

  // Only critical rows.
  await page.getByTestId("filter-critical").click();
  await expect(page.getByTestId("diff-row")).toHaveCount(3);
  await expect(page.getByTestId("cmp-rows").locator("del").first()).toBeVisible();

  // Navigate to the first difference and read its explanation.
  await page.getByTestId("next-diff").click();
  await expect(page.getByTestId("diff-detail")).toContainText("Critical");
  await expect(page.getByTestId("diff-detail")).toContainText(/Numbers changed|wording changed/);

  // Export the PDF report.
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "PDF report" }).click();
  expect((await download).suggestedFilename()).toBe("comparison.pdf");
});
