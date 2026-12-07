import { useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api, apiBlob } from "@/services/api";
import { IN_PROGRESS, type DocumentItem, type DocumentList, type DocumentStatus, type MyUsage } from "@/types/api";
import { StatusBadge } from "./StatusBadge";
import { UploadZone } from "./UploadZone";
import { dateFormatter, formatBytes } from "./format";

const FILTERS: (DocumentStatus | "")[] = ["", "READY", "QUEUED", "PROCESSING", "FAILED"];

export async function downloadDocument(doc: Pick<DocumentItem, "id" | "filename">) {
  const blob = await apiBlob(`/documents/${doc.id}/download`);
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: doc.filename });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function DocumentsPage() {
  const { t, lang } = usePrefs();
  const usage = useQuery({ queryKey: ["my-usage"], queryFn: () => api<MyUsage>("/users/me/usage"), staleTime: 0 });
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<DocumentStatus | "">("");

  const params = new URLSearchParams({ limit: "100" });
  if (q) params.set("q", q);
  if (status) params.set("status", status);

  const list = useQuery({
    queryKey: ["documents", q, status],
    queryFn: () => api<DocumentList>(`/documents?${params}`),
    placeholderData: keepPreviousData,
    // Poll only while something is still processing.
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => IN_PROGRESS.includes(d.status)) ? 2000 : false,
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["documents"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
  };
  const retry = useMutation({ mutationFn: (id: string) => api(`/documents/${id}/retry`, { method: "POST" }), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api(`/documents/${id}`, { method: "DELETE" }), onSuccess: refresh });
  const actionError = retry.error ?? remove.error;
  const fmt = dateFormatter(lang);

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{t("docs.title")}</h1>
        <p className="mt-1 text-sm text-slate-500">{t("docs.subtitle")}</p>
        {usage.data?.retention_days ? (
          <p className="mt-1 text-xs text-amber-700 dark:text-amber-300" data-testid="retention-note">
            {t("docs.retention", { n: String(usage.data.retention_days) })}
          </p>
        ) : null}
      </div>

      <UploadZone />

      <Card>
        <div className="mb-4 flex flex-wrap gap-3">
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t("docs.search")}
            aria-label={t("docs.search")}
            className="min-w-48 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value as DocumentStatus | "")}
            aria-label={t("docs.status")}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
          >
            {FILTERS.map((f) => (
              <option key={f} value={f}>
                {f ? t(`status.${f}` as MessageKey) : t("docs.allStatuses")}
              </option>
            ))}
          </select>
        </div>

        {actionError && (
          <div className="mb-4">
            <Alert>{actionError instanceof ApiError ? actionError.message : t("common.error")}</Alert>
          </div>
        )}
        {list.isError && <Alert>{t("common.error")}</Alert>}
        {list.isLoading && <p className="text-sm text-slate-500">{t("common.loading")}</p>}
        {list.data && list.data.items.length === 0 && (
          <p className="py-8 text-center text-sm text-slate-500">{q || status ? t("docs.noMatch") : t("docs.empty")}</p>
        )}

        {list.data && list.data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-slate-500">
                <tr className="border-b border-slate-100 dark:border-slate-800">
                  <th className="py-2 text-start font-medium">{t("docs.name")}</th>
                  <th className="py-2 text-start font-medium">{t("docs.status")}</th>
                  <th className="hidden py-2 text-start font-medium sm:table-cell">{t("docs.pages")}</th>
                  <th className="hidden py-2 text-start font-medium md:table-cell">{t("docs.size")}</th>
                  <th className="hidden py-2 text-start font-medium lg:table-cell">{t("docs.uploaded")}</th>
                  <th />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {list.data.items.map((d) => (
                  <tr key={d.id} data-testid="document-row">
                    <td className="max-w-xs py-2.5">
                      <Link to={`/documents/${d.id}`} className="block truncate font-medium hover:text-brand-700">
                        <bdi>{d.filename}</bdi>
                      </Link>
                      <span className="text-xs uppercase text-slate-500">{d.file_type}</span>
                      {d.status === "FAILED" && d.processing_error && (
                        <p className="mt-0.5 text-xs text-red-600 dark:text-red-400">{d.processing_error}</p>
                      )}
                    </td>
                    <td className="py-2.5">
                      <StatusBadge status={d.status} />
                    </td>
                    <td className="hidden py-2.5 tabular-nums sm:table-cell">{d.page_count ?? "—"}</td>
                    <td className="hidden py-2.5 tabular-nums md:table-cell">{formatBytes(d.file_size, lang)}</td>
                    <td className="hidden py-2.5 text-xs text-slate-500 lg:table-cell">{fmt.format(new Date(d.created_at))}</td>
                    <td className="py-2.5">
                      <div className="flex justify-end gap-1">
                        {d.status === "FAILED" && (
                          <Button variant="ghost" onClick={() => retry.mutate(d.id)}>
                            {t("docs.retry")}
                          </Button>
                        )}
                        <Button variant="ghost" onClick={() => downloadDocument(d)} aria-label={`${t("docs.download")} ${d.filename}`}>
                          {t("docs.download")}
                        </Button>
                        <Button
                          variant="dangerGhost"
                          aria-label={`${t("docs.delete")} ${d.filename}`}
                          onClick={() => window.confirm(t("docs.confirmDelete", { name: d.filename })) && remove.mutate(d.id)}
                        >
                          {t("docs.delete")}
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
