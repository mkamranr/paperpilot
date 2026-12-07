import { expect, test } from "@playwright/test";
import path from "node:path";

const password = "e2e-password-123";
const fixtures = path.join(import.meta.dirname, "fixtures");

test("extract an invoice, correct a field, export Excel and find it in Reports", async ({ page, request }) => {
  const email = `m7-${Date.now()}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email, password } });
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();

  await page.getByRole("link", { name: "Documents" }).click();
  await page.getByTestId("file-input").setInputFiles([path.join(fixtures, "invoice-en.txt")]);
  await expect(page.getByTestId("document-row").getByText("Ready")).toHaveCount(1, { timeout: 30_000 });

  await page.getByRole("link", { name: "Dashboard" }).click();
  await page.getByRole("button", { name: "Extract information" }).click();
  await page.getByTestId("ex-document").selectOption({ label: "invoice-en.txt" });
  await expect(page.getByTestId("ex-suggested")).toBeVisible(); // invoice suggested
  await expect(page.getByTestId("ex-template").locator("option:checked")).toHaveText("Invoice");
  await page.getByRole("button", { name: "Extract", exact: true }).click();

  await expect(page.getByTestId("ex-summary")).toContainText("22 of 22 fields filled", { timeout: 30_000 });
  await expect(page.getByTestId("ex-value-total")).toHaveText("10,290");
  await expect(page.getByTestId("ex-value-invoice_date")).toHaveText("2025-04-03");
  await expect(page.getByTestId("ex-table-line_items").getByTestId("ex-row")).toHaveCount(3);

  // Correct the customer name.
  await page.getByTestId("ex-value-customer_name").click();
  await page.getByTestId("ex-input").fill("Al Noor Eng.");
  await page.getByTestId("ex-save").click();
  await expect(page.getByTestId("ex-value-customer_name")).toHaveText("Al Noor Eng.");
  await expect(page.getByTestId("ex-field").filter({ hasText: "Customer" })).toContainText("Corrected");

  // A value that isn't a number is rejected with a message.
  await page.getByTestId("ex-value-tax").click();
  await page.getByTestId("ex-input").fill("about five percent");
  await page.getByTestId("ex-save").click();
  await expect(page.getByText("Tax: not a number.")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByTestId("ex-value-tax")).toHaveText("490");

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Excel" }).click();
  expect((await download).suggestedFilename()).toBe("extraction-invoice.xlsx");

  await page.getByRole("link", { name: "Reports" }).click();
  await expect(page.getByTestId("report-item")).toHaveCount(1);
  await expect(page.getByTestId("report-item")).toContainText("invoice-en.txt");
  const json = page.waitForEvent("download");
  await page.getByTestId("report-item").getByRole("button", { name: "JSON" }).click();
  expect((await json).suggestedFilename()).toMatch(/\.json$/);
});
