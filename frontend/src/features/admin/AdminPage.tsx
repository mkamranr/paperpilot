import { Fragment, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api } from "@/services/api";
import type { AdminUser } from "@/types/api";
import { AuditCard, OverviewCard, QuotaEditor, SettingsCard } from "./AdminOps";

const TABS = ["overview", "users", "jobs", "settings", "audit"] as const;
type Tab = (typeof TABS)[number];

interface Job {
  id: string;
  job_type: string;
  document_id: string | null;
  status: string;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  updated_at: string;
}

interface AiHealth {
  llm: { provider: string; model: string; reachable: boolean };
  embeddings: { provider: string; model: string; dimension: number; ready: boolean };
  vector_index: { collection: string; reachable: boolean };
  parser: { mode: string; docling_installed: boolean; docling_pdf_models: boolean };
  ocr: { mode: string; selected: string | null; paddleocr_available: boolean; tesseract_available: boolean };
  external_ai_enabled: boolean;
}

function AiCard() {
  const { t } = usePrefs();
  const qc = useQueryClient();
  const health = useQuery({ queryKey: ["ai-health"], queryFn: () => api<AiHealth>("/health/ai") });
  const reindex = useMutation({
    mutationFn: () => api<{ queued: number }>("/admin/reindex", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin-jobs-summary"] }),
  });
  const h = health.data;
  const ok = (v: boolean) => (
    <span className={cx("rounded px-1.5 text-xs", v ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200" : "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200")}>
      {v ? t("admin.ready") : t("admin.notReady")}
    </span>
  );
  return (
    <Card title={t("admin.ai")}>
      {h && (
        <dl className="grid gap-3 text-sm sm:grid-cols-2" data-testid="ai-health">
          <div><dt className="text-xs text-slate-500">Embeddings</dt><dd>{h.embeddings.model} ({h.embeddings.provider}) {ok(h.embeddings.ready)}</dd></div>
          <div><dt className="text-xs text-slate-500">Vector index</dt><dd>{h.vector_index.collection} {ok(h.vector_index.reachable)}</dd></div>
          <div><dt className="text-xs text-slate-500">OCR</dt><dd>{h.ocr.selected ?? "—"} ({h.ocr.mode}) {ok(!!h.ocr.selected)}</dd></div>
          <div><dt className="text-xs text-slate-500">PDF layout (Docling)</dt><dd>{h.parser.mode} {ok(h.parser.docling_pdf_models)}</dd></div>
          <div><dt className="text-xs text-slate-500">LLM</dt><dd>{h.llm.model} ({h.llm.provider}) {ok(h.llm.reachable)}</dd></div>
          <div><dt className="text-xs text-slate-500">External AI</dt><dd>{h.external_ai_enabled ? "enabled" : "disabled"}</dd></div>
        </dl>
      )}
      <div className="mt-4 flex items-center gap-3">
        <Button variant="secondary" loading={reindex.isPending} onClick={() => reindex.mutate()}>
          {t("admin.reindex")}
        </Button>
        {reindex.data && <span className="text-sm text-emerald-700">{t("admin.reindexDone", { n: String(reindex.data.queued) })}</span>}
      </div>
    </Card>
  );
}

function JobsCard() {
  const { t, lang } = usePrefs();
  const qc = useQueryClient();
  const summary = useQuery({ queryKey: ["admin-jobs-summary"], queryFn: () => api<Record<string, number>>("/admin/jobs/summary") });
  const problems = useQuery({
    queryKey: ["admin-jobs", "problems"],
    queryFn: async () => [
      ...(await api<Job[]>("/admin/jobs?status=dead&limit=50")),
      ...(await api<Job[]>("/admin/jobs?status=failed&limit=50")),
    ],
  });
  const retry = useMutation({
    mutationFn: (id: string) => api(`/admin/jobs/${id}/retry`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["admin-jobs"] });
      qc.invalidateQueries({ queryKey: ["admin-jobs-summary"] });
    },
  });
  const fmt = new Intl.DateTimeFormat(lang === "ar" ? "ar-AE" : "en-GB", { dateStyle: "medium", timeStyle: "short" });
  return (
    <Card title={t("admin.jobs")}>
      <div className="mb-4 flex flex-wrap gap-2">
        {Object.entries(summary.data ?? {}).map(([k, v]) => (
          <span key={k} className="rounded-full bg-slate-100 px-3 py-1 text-xs dark:bg-slate-800">
            {k}: <span className="font-semibold tabular-nums">{v}</span>
          </span>
        ))}
        {summary.data && Object.keys(summary.data).length === 0 && <span className="text-sm text-slate-500">—</span>}
      </div>
      {problems.data && problems.data.length > 0 ? (
        <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
          {problems.data.map((j) => (
            <li key={j.id} className="flex items-center justify-between gap-3 py-2">
              <div>
                <p>
                  <code className="text-xs">{j.job_type}</code> · {j.status} · {j.attempts}/{j.max_attempts}
                </p>
                <p className="text-xs text-slate-500">
                  {j.last_error ?? ""} · {fmt.format(new Date(j.updated_at))}
                </p>
              </div>
              <Button variant="secondary" onClick={() => retry.mutate(j.id)}>
                {t("docs.retry")}
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-slate-500">{t("admin.noFailedJobs")}</p>
      )}
    </Card>
  );
}

export function AdminPage() {
  const { t } = usePrefs();
  const [tab, setTab] = useState<Tab>("overview");
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <h1 className="text-2xl font-semibold tracking-tight">{t("nav.admin")}</h1>
      <div role="tablist" className="flex flex-wrap gap-1 border-b border-slate-200 dark:border-slate-800">
        {TABS.map((k) => (
          <button
            key={k}
            role="tab"
            aria-selected={tab === k}
            onClick={() => setTab(k)}
            data-testid={`admin-tab-${k}`}
            className={cx("px-3 py-2 text-sm", tab === k ? "border-b-2 border-brand-600 font-medium" : "text-slate-500")}
          >
            {t(`admin.tab.${k}` as MessageKey)}
          </button>
        ))}
      </div>
      {tab === "overview" && (
        <>
          <OverviewCard />
          <AiCard />
        </>
      )}
      {tab === "users" && <UsersCard />}
      {tab === "jobs" && <JobsCard />}
      {tab === "settings" && <SettingsCard />}
      {tab === "audit" && <AuditCard />}
    </div>
  );
}

function UsersCard() {
  const { t, lang } = usePrefs();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [quotaFor, setQuotaFor] = useState<string | null>(null);
  const users = useQuery({
    queryKey: ["admin-users", q],
    queryFn: () => api<AdminUser[]>(`/admin/users${q ? `?q=${encodeURIComponent(q)}` : ""}`),
  });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<Pick<AdminUser, "is_active" | "role">> }) =>
      api<AdminUser>(`/admin/users/${id}`, { method: "PATCH", body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin-users"] }),
  });
  const fmt = new Intl.DateTimeFormat(lang === "ar" ? "ar-AE" : "en-GB", { dateStyle: "medium", timeStyle: "short" });

  return (
      <Card title={t("admin.users")}>
        <input
          type="search"
          placeholder={t("admin.search")}
          aria-label={t("admin.search")}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="mb-4 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
        />
        {update.isError && (
          <div className="mb-4">
            <Alert>{update.error instanceof ApiError ? update.error.message : t("common.error")}</Alert>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-start text-xs text-slate-500">
              <tr>
                <th className="py-2 text-start font-medium">{t("auth.email")}</th>
                <th className="py-2 text-start font-medium">{t("admin.role")}</th>
                <th className="py-2 text-start font-medium">{t("admin.status")}</th>
                <th className="py-2 text-start font-medium">{t("admin.lastLogin")}</th>
                <th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {users.data?.map((u) => (
                <Fragment key={u.id}>
                <tr>
                  <td className="py-2">
                    <p>{u.email}</p>
                    <p className="text-xs text-slate-500">{u.full_name}</p>
                  </td>
                  <td className="py-2">
                    <select
                      aria-label={t("admin.role")}
                      value={u.role}
                      onChange={(e) => update.mutate({ id: u.id, body: { role: e.target.value as AdminUser["role"] } })}
                      className="rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-700"
                    >
                      <option value="user">user</option>
                      <option value="admin">admin</option>
                    </select>
                  </td>
                  <td className="py-2">
                    <span className={cx("rounded px-2 py-0.5 text-xs", u.is_active ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200" : "bg-slate-200 text-slate-700")}>
                      {u.is_active ? t("admin.active") : t("admin.disabled")}
                    </span>
                  </td>
                  <td className="py-2 text-xs text-slate-500">{u.last_login_at ? fmt.format(new Date(u.last_login_at)) : "—"}</td>
                  <td className="py-2 text-end">
                    <Button variant="ghost" onClick={() => setQuotaFor(quotaFor === u.id ? null : u.id)} data-testid="quota-button">
                      {t("admin.quota")}
                    </Button>
                    <Button variant="ghost" onClick={() => update.mutate({ id: u.id, body: { is_active: !u.is_active } })}>
                      {u.is_active ? t("admin.disable") : t("admin.enable")}
                    </Button>
                  </td>
                </tr>
                {quotaFor === u.id && (
                  <tr>
                    <td colSpan={5} className="pb-3">
                      <QuotaEditor userId={u.id} onClose={() => setQuotaFor(null)} />
                    </td>
                  </tr>
                )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
  );
}
