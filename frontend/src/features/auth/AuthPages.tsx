import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { Alert, Button, Field, Logo } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import { ApiError, api } from "@/services/api";
import { useAuth } from "./AuthProvider";

function errorText(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

function fieldErrors(e: unknown): Record<string, string> {
  if (!(e instanceof ApiError) || !e.details) return {};
  return Object.fromEntries(
    e.details.filter((d) => d.field).map((d) => [d.field as string, d.message.replace(/^Value error, /, "")]),
  );
}

export function AuthShell({ title, children, footer }: { title: string; children: ReactNode; footer?: ReactNode }) {
  const { t, lang, setLang } = usePrefs();
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <Logo className="text-xl" />
          <p className="mt-2 text-sm text-slate-500">{t("app.tagline")}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <h1 className="mb-5 text-lg font-semibold">{title}</h1>
          {children}
        </div>
        {footer && <div className="mt-4 text-center text-sm text-slate-600 dark:text-slate-400">{footer}</div>}
        <div className="mt-6 text-center">
          <button className="text-xs text-slate-500 underline" onClick={() => setLang(lang === "en" ? "ar" : "en")}>
            {lang === "en" ? "العربية" : "English"}
          </button>
        </div>
      </div>
    </div>
  );
}

export function LoginPage() {
  const { t } = usePrefs();
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const notice = (location.state as { notice?: string } | null)?.notice;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
      const from = (location.state as { from?: string } | null)?.from ?? "/";
      navigate(from, { replace: true });
    } catch (err) {
      setError(errorText(err, t("common.error")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell
      title={t("auth.signin")}
      footer={
        <>
          {t("auth.noAccount")}{" "}
          <Link to="/register" className="font-medium text-brand-700 dark:text-brand-500">
            {t("auth.signup")}
          </Link>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4" noValidate>
        {notice && <Alert kind="success">{notice}</Alert>}
        {error && <Alert>{error}</Alert>}
        <Field label={t("auth.email")} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <Field label={t("auth.password")} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        <div className="flex justify-end">
          <Link to="/forgot-password" className="text-sm text-brand-700 dark:text-brand-500">
            {t("auth.forgot")}
          </Link>
        </div>
        <Button type="submit" loading={busy} className="w-full">
          {t("auth.signin")}
        </Button>
      </form>
    </AuthShell>
  );
}

export function RegisterPage() {
  const { t, lang } = usePrefs();
  const navigate = useNavigate();
  const [form, setForm] = useState({ full_name: "", email: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setErrors({});
    try {
      await api("/auth/register", { method: "POST", body: { ...form, preferred_language: lang }, auth: false });
      navigate("/login", { state: { notice: t("auth.registered") } });
    } catch (err) {
      const fe = fieldErrors(err);
      setErrors(fe);
      if (!Object.keys(fe).length) setError(errorText(err, t("common.error")));
    } finally {
      setBusy(false);
    }
  }

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  return (
    <AuthShell
      title={t("auth.signup")}
      footer={
        <>
          {t("auth.haveAccount")}{" "}
          <Link to="/login" className="font-medium text-brand-700 dark:text-brand-500">
            {t("auth.signin")}
          </Link>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4" noValidate>
        {error && <Alert>{error}</Alert>}
        <Field label={t("auth.fullName")} autoComplete="name" value={form.full_name} onChange={set("full_name")} error={errors.full_name} />
        <Field label={t("auth.email")} type="email" autoComplete="email" required value={form.email} onChange={set("email")} error={errors.email} />
        <Field
          label={t("auth.password")}
          type="password"
          autoComplete="new-password"
          required
          value={form.password}
          onChange={set("password")}
          hint={t("auth.passwordHint")}
          error={errors.password}
        />
        <Button type="submit" loading={busy} className="w-full">
          {t("auth.signup")}
        </Button>
      </form>
    </AuthShell>
  );
}

export function ForgotPasswordPage() {
  const { t } = usePrefs();
  const [email, setEmail] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ message: string }>("/auth/forgot-password", { method: "POST", body: { email }, auth: false });
      setDone(r.message);
    } catch (err) {
      setError(errorText(err, t("common.error")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title={t("auth.forgotTitle")} footer={<Link to="/login" className="text-brand-700 dark:text-brand-500">{t("auth.backToSignin")}</Link>}>
      {done ? (
        <Alert kind="success">{done}</Alert>
      ) : (
        <form onSubmit={submit} className="space-y-4" noValidate>
          <p className="text-sm text-slate-600 dark:text-slate-400">{t("auth.forgotHelp")}</p>
          {error && <Alert>{error}</Alert>}
          <Field label={t("auth.email")} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          <Button type="submit" loading={busy} className="w-full">
            {t("auth.sendLink")}
          </Button>
        </form>
      )}
    </AuthShell>
  );
}

export function ResetPasswordPage() {
  const { t } = usePrefs();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ message: string }>("/auth/reset-password", {
        method: "POST",
        body: { token: params.get("token") ?? "", new_password: password },
        auth: false,
      });
      navigate("/login", { state: { notice: r.message } });
    } catch (err) {
      setError(fieldErrors(err).new_password ?? errorText(err, t("common.error")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title={t("auth.setPassword")}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        {error && <Alert>{error}</Alert>}
        <Field label={t("auth.newPassword")} type="password" autoComplete="new-password" required value={password} onChange={(e) => setPassword(e.target.value)} hint={t("auth.passwordHint")} />
        <Button type="submit" loading={busy} className="w-full">
          {t("auth.setPassword")}
        </Button>
      </form>
    </AuthShell>
  );
}

export function VerifyEmailPage() {
  const { t } = usePrefs();
  const [params] = useSearchParams();
  const [state, setState] = useState<"pending" | "ok" | "error">("pending");
  const [message, setMessage] = useState("");
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return; // tokens are single-use; avoid a StrictMode double call
    started.current = true;
    api("/auth/verify-email", { method: "POST", body: { token: params.get("token") ?? "" }, auth: false })
      .then(() => setState("ok"))
      .catch((err) => {
        setState("error");
        setMessage(errorText(err, t("common.error")));
      });
  }, [params, t]);

  return (
    <AuthShell title={t("auth.verifying")} footer={<Link to="/login" className="text-brand-700 dark:text-brand-500">{t("auth.backToSignin")}</Link>}>
      {state === "pending" && <p className="text-sm text-slate-500">{t("common.loading")}</p>}
      {state === "ok" && <Alert kind="success">{t("auth.verified")}</Alert>}
      {state === "error" && <Alert>{message}</Alert>}
    </AuthShell>
  );
}
