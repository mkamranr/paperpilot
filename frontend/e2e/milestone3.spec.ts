import { expect, test } from "@playwright/test";
import path from "node:path";

const password = "e2e-password-123";
const fixtures = path.join(import.meta.dirname, "fixtures");

test("scanned Arabic/English PDF is OCR'd, indexed and searchable", async ({ page, request }) => {
  const email = `m3-${Date.now()}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email, password } });
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Documents" }).click();

  await page.getByTestId("file-input").setInputFiles([
    path.join(fixtures, "scanned-ar-en.pdf"),
    path.join(fixtures, "sample-contract.pdf"),
  ]);
  const scanned = page.getByTestId("document-row").filter({ hasText: "scanned-ar-en.pdf" });
  await expect(scanned.getByText("Ready")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("document-row").filter({ hasText: "sample-contract.pdf" }).getByText("Ready")).toBeVisible({ timeout: 30_000 });

  // OCR text is shown and labelled as recognised from a scan.
  await scanned.getByRole("link", { name: "scanned-ar-en.pdf" }).click();
  await page.getByRole("tab", { name: "Extracted text" }).click();
  await expect(page.getByTestId("ocr-note").first()).toContainText("Recognised from scan (OCR)");
  await expect(page.getByText(/مدة الإشعار ثلاثون/)).toBeVisible();
  await page.getByRole("tab", { name: "Details" }).click();
  await expect(page.getByText("tesseract")).toBeVisible();

  // Arabic search with a spelling variant (no hamza) finds the scanned page.
  await page.getByRole("link", { name: "Search" }).click();
  await page.getByRole("searchbox", { name: "Search" }).fill("مدة الاشعار");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const hit = page.getByTestId("search-hit").first();
  await expect(hit).toHaveText("scanned-ar-en.pdf");
  await expect(page.getByText("From scanned text").first()).toBeVisible();

  // English search finds the digital contract; the result opens the document at its page.
  await page.getByRole("searchbox", { name: "Search" }).fill("notice period thirty days");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByTestId("search-hit").first()).toBeVisible();
  await page.getByTestId("search-hit").filter({ hasText: "sample-contract.pdf" }).first().click();
  await expect(page).toHaveURL(/\/documents\/.+\?page=1/);
  await expect(page.getByTestId("pdf-scroller").locator("canvas")).toHaveCount(2);
});
