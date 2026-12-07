import { expect, test } from "@playwright/test";
import path from "node:path";

const password = "e2e-password-123";
const fixture = path.join(import.meta.dirname, "fixtures", "sample-contract.pdf");

test("upload a PDF, watch it process, view it, read its text, delete it", async ({ page, request }) => {
  const email = `m2-${Date.now()}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email, password, full_name: "Docs User" } });

  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: /Upload and analyze/ }).click();
  await expect(page).toHaveURL(/\/documents$/);

  await page.getByTestId("file-input").setInputFiles(fixture);
  await expect(page.getByText("1 file(s) uploaded")).toBeVisible();
  const row = page.getByTestId("document-row").filter({ hasText: "sample-contract.pdf" });
  // Processed by the real Celery worker; the list polls until Ready.
  await expect(row.getByText("Ready")).toBeVisible({ timeout: 20_000 });
  await expect(row.getByRole("cell", { name: "2", exact: true })).toBeVisible();

  // Duplicate upload is refused with a link to the existing document.
  await page.getByTestId("file-input").setInputFiles(fixture);
  await expect(page.getByText(/already uploaded this file/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Open existing" })).toBeVisible();

  await row.getByRole("link", { name: "sample-contract.pdf" }).click();
  await expect(page.getByTestId("pdf-scroller").locator("canvas")).toHaveCount(2);
  await page.getByRole("tab", { name: "Extracted text" }).click();
  await expect(page.getByText("The notice period is thirty (30) days.")).toBeVisible();
  await expect(page.getByText("Clause 14: Termination requires written notice.")).toBeVisible();
  await page.getByRole("tab", { name: "Details" }).click();
  await expect(page.getByText("SHA-256")).toBeVisible();

  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Delete" }).click();
  await expect(page).toHaveURL(/\/documents$/);
  await expect(page.getByText("No documents yet")).toBeVisible();
});
