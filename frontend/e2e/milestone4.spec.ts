import { expect, test } from "@playwright/test";
import path from "node:path";

// Runs against scripts/dev-single-process.sh, whose model-free "extractive_dev" provider
// quotes passages with citations. The pipeline (retrieval, citation validation, SSE, UI) is
// the real one; answer wording comes from a real model in production.
const password = "e2e-password-123";
const fixtures = path.join(import.meta.dirname, "fixtures");

test("ask a scanned document, get a cited answer, open the cited passage, summarise", async ({ page, request }) => {
  const email = `m4-${Date.now()}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email, password } });
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Documents" }).click();
  await page.getByTestId("file-input").setInputFiles(path.join(fixtures, "scanned-ar-en.pdf"));
  const row = page.getByTestId("document-row").filter({ hasText: "scanned-ar-en.pdf" });
  await expect(row.getByText("Ready")).toBeVisible({ timeout: 60_000 });
  await row.getByRole("link", { name: "scanned-ar-en.pdf" }).click();

  // The Ask tab opens by default for ready documents.
  await page.getByRole("textbox", { name: "Ask" }).fill("What is the notice period?");
  await page.getByRole("button", { name: "Send" }).click();
  const answer = page.getByTestId("assistant-message").last();
  await expect(answer).toHaveAttribute("data-status", "complete", { timeout: 30_000 });
  await expect(answer.getByText("Sources")).toBeVisible();
  await expect(answer.getByText(/scanned-ar-en\.pdf · p\. \d/)).toBeVisible();

  // Clicking a citation scrolls the viewer and highlights the OCR'd passage.
  await answer.getByTestId("citation-chip").first().click();
  await expect(page.getByTestId("pdf-highlight").first()).toBeVisible();

  // An unrelated question is answered honestly.
  await page.getByRole("textbox", { name: "Ask" }).fill("What is the capital of Japan?");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByTestId("assistant-message").last()).toHaveAttribute("data-status", "not_found", { timeout: 30_000 });
  await expect(page.getByText("I couldn't find this in the selected document(s).")).toBeVisible();

  // The conversation is listed in Chat history.
  await page.getByRole("link", { name: "Chat history" }).click();
  await expect(page.getByTestId("conversation-item").first()).toContainText("What is the notice period?");

  // Summary tab.
  await page.goBack();
  await page.getByRole("tab", { name: "Summary" }).click();
  await page.getByRole("button", { name: "Generate summary" }).click();
  await expect(page.getByTestId("citation-chip").first()).toBeVisible({ timeout: 30_000 });
});
