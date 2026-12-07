import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, Field, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import { ApiError, api, setAccessToken } from "@/services/api";
import type { Language, MyUsage, Session, Theme, User } from "@/types/api";
import { UsageMeters } from "@/features/admin/AdminOps";
import { useAuth } from "@/features/auth/AuthProvider";

const msg = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

function ProfileCard() {
  const { t, lang, setLang, theme, setTheme } = usePrefs();
  const { user, setUser } = useAuth();
  const [name, setName] = useState(user?.full_name ?? "");
  const save = useMutation({
    mutationFn: (body: Partial<Pick<User, "full_name" | "preferred_language" | "theme">>) =>
      api<User>("/users/me", { method: "PATCH", body }),
    onSuccess: (u) => setUser(u),
  });

  const pick = <T extends string>(current: T, value: T, onClick: () => void, label: string) => (
    <button
      type="button"
      key={value}
      onClick={onClick}
      aria-pressed={current === value}
      className={cx(
        "rounded-lg border px-3 py-1.5 text-sm",
        current === value
          ? "border-brand-600 bg-brand-50 text-brand-800 dark:bg-brand-800/20 dark:text-brand-100"
          : "border-slate-300 dark:border-slate-700",
      )}
    >
      {label}
    </button>
  );

  return (
    <Card title={t("settings.profile")}>
      <form
        className="space-y-4"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          save.mutate({ full_name: name });
        }}
      >
        <Field label={t("auth.email")} value={user?.email ?? ""} disabled readOnly />
        <Field label={t("auth.fullName")} value={name} onChange={(e) => setName(e.target.value)} />
        <div className="flex items-center gap-3">
          <Button type="submit" loading={save.isPending}>
            {t("common.save")}
          </Button>
          {save.isSuccess && <span className="text-sm text-emerald-600">{t("common.saved")}</span>}
        </div>
      </form>
      <div className="mt-6 space-y-4 border-t border-slate-100 pt-5 dark:border-slate-800">
        <div>
          <p className="mb-2 text-sm font-medium">{t("settings.language")}</p>
          <div className="flex gap-2">
            {(["en", "ar"] as Language[]).map((l) =>
              pick(lang, l, () => {
                setLang(l);
                save.mutate({ preferred_language: l });
              }, l === "en" ? "English" : "العربية"),
            )}
          </div>
        </div>
        <div>
          <p className="mb-2 text-sm font-medium">{t("settings.theme")}</p>
          <div className="flex gap-2">
            {(["light", "dark", "system"] as Theme[]).map((th) =>
              pick(theme, th, () => {
                setTheme(th);
                save.mutate({ theme: th });
              }, t(`settings.theme.${th}`)),
            )}
          </div>
        </div>
      </div>
    </Card>
  );
}

function SecurityCard() {
  const { t, lang } = usePrefs();
  const qc = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: () => api<Session[]>("/auth/sessions") });
  const change = useMutation({
    mutationFn: () =>
      api<{ message: string }>("/auth/change-password", {
        method: "POST",
        body: { current_password: current, new_password: next },
      }),
    onSuccess: () => {
      setCurrent("");
      setNext("");
      qc.invalidateQueries({ queryKey: ["sessions"] });
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/auth/sessions/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sessions"] }),
  });
  const fmt = new Intl.DateTimeFormat(lang === "ar" ? "ar-AE" : "en-GB", { dateStyle: "medium", timeStyle: "short" });

  return (
    <Card title={t("settings.security")}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          change.mutate();
        }}
      >
        {change.isError && <Alert>{msg(change.error, t("common.error"))}</Alert>}
        {change.isSuccess && <Alert kind="success">{change.data.message}</Alert>}
        <Field label={t("settings.currentPassword")} type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        <Field label={t("auth.newPassword")} type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} hint={t("auth.passwordHint")} />
        <Button type="submit" variant="secondary" loading={change.isPending}>
          {t("settings.changePassword")}
        </Button>
      </form>

      <h3 className="mb-2 mt-6 border-t border-slate-100 pt-5 text-sm font-medium dark:border-slate-800">{t("settings.sessions")}</h3>
      <ul className="divide-y divide-slate-100 dark:divide-slate-800">
        {sessions.data?.map((s) => (
          <li key={s.id} className="flex items-center justify-between gap-4 py-2 text-sm">
            <div className="min-w-0">
              <p className="truncate">{s.user_agent ?? "Unknown device"}</p>
              <p className="text-xs text-slate-500">
                {s.ip_address ?? "—"} · {fmt.format(new Date(s.last_used_at))}
              </p>
            </div>
            {s.current ? (
              <span className="text-xs font-medium text-brand-700">{t("settings.thisDevice")}</span>
            ) : (
              <Button variant="ghost" onClick={() => revoke.mutate(s.id)}>
                {t("settings.revoke")}
              </Button>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function DangerCard() {
  const { t } = usePrefs();
  const { setUser } = useAuth();
  const [password, setPassword] = useState("");
  const del = useMutation({
    mutationFn: () => api("/users/me/delete", { method: "POST", body: { password } }),
    onSuccess: () => {
      setAccessToken(null);
      setUser(null);
      window.location.assign("/login");
    },
  });
  return (
    <Card title={t("settings.danger")} className="border-red-200 dark:border-red-900">
      <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">{t("settings.dangerHelp")}</p>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          del.mutate();
        }}
      >
        {del.isError && <Alert>{msg(del.error, t("common.error"))}</Alert>}
        <Field label={t("settings.confirmPassword")} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        <Button type="submit" variant="danger" disabled={!password} loading={del.isPending}>
          {t("settings.delete")}
        </Button>
      </form>
    </Card>
  );
}

function UsageCard() {
  const { t } = usePrefs();
  const usage = useQuery({ queryKey: ["my-usage"], queryFn: () => api<MyUsage>("/users/me/usage"), staleTime: 0 });
  if (!usage.data) return null;
  return (
    <Card title={t("settings.usage")}>
      <UsageMeters quotas={usage.data.quotas} />
      <p className="mt-3 text-xs text-slate-500">
        {t("settings.usageHint")}
        {usage.data.retention_days ? ` ${t("docs.retention", { n: String(usage.data.retention_days) })}` : ""}
      </p>
    </Card>
  );
}

export function SettingsPage() {
  const { t } = usePrefs();
  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <h1 className="text-2xl font-semibold tracking-tight">{t("settings.title")}</h1>
      <ProfileCard />
      <UsageCard />
      <SecurityCard />
      <Card title={t("settings.privacy")}>
        <p className="text-sm text-slate-600 dark:text-slate-400">{t("settings.privacyBody")}</p>
      </Card>
      <DangerCard />
    </div>
  );
}
