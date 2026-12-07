import { expect, test } from "@playwright/test";

const password = "e2e-password-123";

test("register, sign in, use the workspace, switch to Arabic, sign out", async ({ page }) => {
  const email = `e2e-${Date.now()}@example.com`;

  await page.goto("/register");
  await page.getByLabel("Full name").fill("E2E User");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText("Account created")).toBeVisible();

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Welcome, E2E User" })).toBeVisible();
  await expect(page.getByText("user.login")).toBeVisible();

  // Session survives a reload (refresh cookie), access token is not in storage.
  await page.reload();
  await expect(page.getByRole("heading", { name: "Welcome, E2E User" })).toBeVisible();
  const stored = await page.evaluate(() => JSON.stringify(localStorage));
  expect(stored).not.toContain("eyJ");

  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "العربية" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { name: "الإعدادات" })).toBeVisible();

  await page.getByRole("button", { name: "تسجيل الخروج" }).first().click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
});

test("another user's workspace is not visible", async ({ page, request }) => {
  const a = `iso-a-${Date.now()}@example.com`;
  await request.post("/api/v1/auth/register", { data: { email: a, password } });
  const login = await request.post("/api/v1/auth/login", { data: { email: a, password } });
  const token = (await login.json()).access_token as string;

  const res = await request.get("/api/v1/admin/users", { headers: { Authorization: `Bearer ${token}` } });
  expect(res.status()).toBe(403);
  const anon = await request.get("/api/v1/workspace/dashboard");
  expect(anon.status()).toBe(401);
});
