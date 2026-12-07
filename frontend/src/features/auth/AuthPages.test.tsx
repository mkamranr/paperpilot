import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PrefsProvider } from "@/i18n/I18nProvider";
import { AuthProvider } from "./AuthProvider";
import { LoginPage, RegisterPage } from "./AuthPages";

function renderWithProviders(ui: React.ReactNode) {
  return render(
    <PrefsProvider>
      <MemoryRouter>
        <AuthProvider>{ui}</AuthProvider>
      </MemoryRouter>
    </PrefsProvider>,
  );
}

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => vi.restoreAllMocks());

describe("LoginPage", () => {
  it("shows the server's error message on failed sign-in", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(401, { error: { code: "invalid_credentials", message: "Email or password is incorrect." } }),
    );
    renderWithProviders(<LoginPage />);
    await userEvent.type(screen.getByLabelText("Email"), "a@b.com");
    await userEvent.type(screen.getByLabelText("Password"), "wrong-pass-1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Email or password is incorrect.");
  });
});

describe("RegisterPage", () => {
  it("maps validation errors to the right field", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(422, {
        error: {
          code: "validation_error",
          message: "Invalid request.",
          details: [{ field: "password", message: "Value error, Password must be at least 10 characters." }],
        },
      }),
    );
    renderWithProviders(<RegisterPage />);
    await userEvent.type(screen.getByLabelText("Email"), "a@b.com");
    await userEvent.type(screen.getByLabelText("Password"), "short1");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    await waitFor(() =>
      expect(screen.getByLabelText("Password")).toHaveAccessibleDescription("Password must be at least 10 characters."),
    );
  });
});

describe("RTL", () => {
  it("switches document direction for Arabic", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(401, {}));
    renderWithProviders(<LoginPage />);
    await userEvent.click(screen.getByRole("button", { name: "العربية" }));
    expect(document.documentElement.dir).toBe("rtl");
    expect(document.documentElement.lang).toBe("ar");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("تسجيل الدخول");
  });
});
