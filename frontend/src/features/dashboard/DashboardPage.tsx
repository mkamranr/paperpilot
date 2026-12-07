import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { StatusBadge } from "@/features/documents/StatusBadge";
import type { DocumentStatus } from "@/types/api";
import { Alert, Card } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { api } from "@/services/api";
import type { Dashboard } from "@/types/api";
import { useAuth } from "@/features/auth/AuthProvider";

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
      <p className="text-xs font-medium text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
    </div>
  );
}

export function DashboardPage() {
  const { t, lang } = usePrefs();
  const { user } = useAuth();
  const navigate = useNavigate();
  const quickRoutes: Record<string, string> = { upload: "/documents", chat: "/chat", compare: "/comparisons", verify_translation: "/translations", extract: "/extractions" };
  const { data, isLoading, isError } = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api<Dashboard>("/workspace/dashboard"),
  });

  const name = user?.full_name || user?.email?.split("@")[0] || "";
  const fmt = new Intl.DateTimeFormat(lang === "ar" ? "ar-AE" : "en-GB", { dateStyle: "medium", timeStyle: "short" });

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{t("dash.welcome", { name })}</h1>
        <p className="mt-1 text-sm text-slate-500">{t("dash.subtitle")}</p>
      </div>

      {isError && <Alert>{t("common.error")}</Alert>}
      {isLoading && <p className="text-sm text-slate-500">{t("common.loading")}</p>}

      {data && (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label={t("dash.totalDocs")} value={data.total_documents} />
            <Stat label={t("dash.processing")} value={data.documents_processing} />
            <Stat label={t("dash.conversations")} value={data.recent_conversations.length} />
            <Stat label={t("dash.comparisons")} value={data.recent_comparisons.length} />
          </div>

          <Card title={t("dash.quickActions")}>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
              {data.quick_actions.map((qa) => (
                <button
                  key={qa.key}
                  onClick={() => quickRoutes[qa.key] && navigate(quickRoutes[qa.key])}
                  disabled={!qa.available}
                  title={qa.available ? undefined : t("nav.soon")}
                  className="rounded-lg border border-slate-200 px-3 py-3 text-start text-sm font-medium hover:border-brand-600 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-700"
                >
                  {t(`qa.${qa.key}` as MessageKey)}
                  {!qa.available && <span className="mt-1 block text-xs font-normal text-slate-500">{t("nav.soon")}</span>}
                </button>
              ))}
            </div>
          </Card>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card title={t("nav.documents")}>
              {data.recent_documents.length === 0 ? (
                <p className="text-sm text-slate-500">{t("dash.emptyDocs")}</p>
              ) : (
                <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
                  {(data.recent_documents as { id: string; filename: string; status: DocumentStatus }[]).map((d) => (
                    <li key={d.id} className="flex items-center justify-between gap-3 py-2">
                      <Link to={`/documents/${d.id}`} className="truncate hover:text-brand-700">
                        <bdi>{d.filename}</bdi>
                      </Link>
                      <StatusBadge status={d.status} />
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title={t("dash.recentActivity")}>
              {data.recent_activity.length === 0 ? (
                <p className="text-sm text-slate-500">{t("dash.noActivity")}</p>
              ) : (
                <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
                  {data.recent_activity.map((a) => (
                    <li key={a.id} className="flex justify-between gap-4 py-2">
                      <code className="text-xs text-slate-700 dark:text-slate-300">{a.action}</code>
                      <time className="text-xs text-slate-500" dateTime={a.created_at}>
                        {fmt.format(new Date(a.created_at))}
                      </time>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
