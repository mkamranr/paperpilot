// Regenerates the README screenshots in docs/screenshots/ from the sample documents.
//
//   scripts/dev-single-process.sh            # fresh database recommended
//   cd frontend && npx vite --port 5173 &
//   node scripts/screenshots.mjs             # BASE_URL=http://localhost:5173 by default
//
// Promotes the demo account to admin with the backend CLI (ADMIN_CMD to override).
import { execSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { chromium } from "playwright";

const root = path.join(import.meta.dirname, "..", "..");
const out = path.join(root, "docs", "screenshots");
const samples = path.join(root, "samples");
const base = process.env.BASE_URL ?? "http://localhost:5173";
const email = process.env.DEMO_EMAIL ?? "layla.haddad@alnoor.example";
const password = "demo-password-123";
const adminCmd = process.env.ADMIN_CMD ?? `cd ${path.join(root, "backend")} && python3 -m app.cli create-admin --email`;

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, colorScheme: "light" });
const page = await ctx.newPage();
const api = ctx.request;

const shot = async (name, opts = {}) => {
  await page.waitForTimeout(700);
  await page.screenshot({ path: path.join(out, `${name}.png`), ...opts });
  console.log("saved", name);
};

// ---------------------------------------------------------------- account + documents
await api.post(`${base}/api/v1/auth/register`, { data: { email, password, full_name: "Layla Haddad" } });
execSync(`${adminCmd} ${email}`, { env: { ...process.env, PAPERPILOT_ADMIN_PASSWORD: password }, stdio: "ignore" });
await page.goto(`${base}/login`);
await page.getByLabel("Email").fill(email);
await page.getByLabel("Password").fill(password);
await page.getByRole("button", { name: "Sign in" }).click();
await page.getByRole("link", { name: "Documents" }).click();

const files = [
  "employment-contract-en.pdf",
  "lease-v1.pdf",
  "lease-v2.pdf",
  "invoice-gulf-office-supplies.pdf",
  "employment-contract-ar.docx",
  "employment-contract-en-translation.pdf",
  "invoice-ar.docx",
];
for (const f of files) {
  await page.getByTestId("file-input").setInputFiles({
    name: f,
    mimeType: f.endsWith(".pdf") ? "application/pdf" : "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    buffer: readFileSync(path.join(samples, f)),
  });
  await page.waitForTimeout(400);
}
await page.getByTestId("document-row").getByText("Ready").nth(files.length - 1).waitFor({ timeout: 90_000 });
await page.getByRole("link", { name: "Dashboard" }).click(); // reset hover state
await page.getByRole("link", { name: "Documents" }).click();
await shot("02-documents");

// ---------------------------------------------------------------- chat with citations
const openDoc = async (name) => {
  await page.getByRole("link", { name: "Documents" }).click();
  await page.getByTestId("document-row").getByRole("link", { name }).click();
};
await openDoc("employment-contract-en.pdf");
await page.getByRole("textbox", { name: "Ask" }).fill("What is the notice period after probation?");
await page.getByRole("button", { name: "Send" }).click();
await page.waitForSelector('[data-testid="assistant-message"][data-status="complete"]', { timeout: 60_000 });
const answer = page.getByTestId("assistant-message").last();
await answer.getByTestId("citation-chip").first().click();
// Digital PDFs parsed without layout models have no boxes; OCR/Docling pages do.
await page.getByTestId("pdf-highlight").first().waitFor({ timeout: 3000 }).catch(() => {});
await shot("03-chat-citations");

await page.getByRole("tab", { name: "Summary" }).click();
await page.getByRole("button", { name: "Generate summary" }).click();
await page.getByTestId("citation-chip").first().waitFor({ timeout: 60_000 });
await shot("04-summary");

// ---------------------------------------------------------------- search
await page.getByRole("link", { name: "Search" }).click();
await page.getByRole("searchbox", { name: "Search" }).fill("security deposit");
await page.getByRole("button", { name: "Search", exact: true }).click();
await page.getByTestId("search-hit").first().waitFor();
await shot("05-search");

// ---------------------------------------------------------------- comparison
await page.getByRole("link", { name: "Comparisons" }).click();
await page.getByTestId("cmp-a").selectOption({ label: "lease-v1.pdf" });
await page.getByTestId("cmp-b").selectOption({ label: "lease-v2.pdf" });
await page.getByRole("button", { name: "Compare", exact: true }).click();
await page.getByTestId("cmp-summary").waitFor({ timeout: 60_000 });
await page.getByTestId("next-diff").click();
await shot("06-comparison");

// ---------------------------------------------------------------- translation check
await page.getByRole("link", { name: "Translation check" }).click();
await page.getByTestId("tr-source").selectOption({ label: "employment-contract-ar.docx (AR)" });
await page.getByTestId("tr-target").selectOption({ label: "employment-contract-en-translation.pdf (EN)" });
await page.getByRole("button", { name: "Verify translation" }).click();
await page.getByTestId("tr-summary").waitFor({ timeout: 60_000 });
await page.getByTestId("tr-next").click();
await shot("07-translation-check");
const translationUrl = page.url();

// ---------------------------------------------------------------- extraction
await page.getByRole("link", { name: "Extract information" }).click();
await page.getByTestId("ex-document").selectOption({ label: "invoice-gulf-office-supplies.pdf" });
await page.getByTestId("ex-suggested").waitFor();
await page.getByRole("button", { name: "Extract", exact: true }).click();
await page.getByTestId("ex-summary").waitFor({ timeout: 60_000 });
await shot("08-extraction", { fullPage: true });

// ---------------------------------------------------------------- reports, admin, dashboard
await page.getByRole("link", { name: "Reports" }).click();
await page.getByTestId("report-item").first().waitFor();
await shot("09-reports");

await page.getByRole("link", { name: "Administration" }).click();
await page.getByTestId("admin-overview").waitFor();
await shot("10-admin");

await page.getByRole("link", { name: "Dashboard" }).click();
await page.getByRole("heading", { name: /Welcome/ }).waitFor();
await shot("01-dashboard");

// ---------------------------------------------------------------- Arabic (RTL)
await page.getByRole("link", { name: "Settings" }).click();
await page.getByRole("button", { name: "العربية" }).click();
await page.locator('html[dir="rtl"]').waitFor();

await page.getByRole("link", { name: "المستندات" }).click();
await page.getByTestId("document-row").getByRole("link", { name: "employment-contract-ar.docx" }).click();
await page.getByRole("textbox").first().fill("ما هي مدة فترة التجربة؟");
await page.keyboard.press("Enter");
await page.waitForSelector('[data-testid="assistant-message"][data-status="complete"]', { timeout: 60_000 });
await shot("11-ar-chat");

await page.goto(translationUrl);
await page.getByTestId("tr-summary").waitFor();
await page.getByTestId("tr-next").click();
await shot("12-ar-translation-check");

await page.getByRole("link", { name: "استخراج المعلومات" }).click();
await page.getByTestId("ex-document").selectOption({ label: "invoice-ar.docx" });
await page.getByTestId("ex-suggested").waitFor();
await page.locator("button", { hasText: /^استخراج$/ }).click();
await page.getByTestId("ex-summary").waitFor({ timeout: 60_000 });
await shot("13-ar-extraction", { fullPage: true });

// back to English for the next run
await page.getByRole("link", { name: "الإعدادات" }).click();
await page.getByRole("button", { name: "English" }).click();
await browser.close();
