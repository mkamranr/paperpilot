import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api } from "@/services/api";
import { downloadFile } from "@/services/download";
import type { Citation, DocSummary } from "@/types/api";
import { AnswerView } from "./AnswerView";

type Kind = "quick" | "detailed" | "executive";

export function SummaryPanel({ documentId, onOpenCitation }: { documentId: string; onOpenCitation: (c: Citation) => void }) {
  const { t } = usePrefs();
  const qc = useQueryClient();
  const [kind, setKind] = useState<Kind>("quick");
  const key = ["summary", documentId, kind];
  const summary = useQuery({
    queryKey: key,
    queryFn: async () => {
      try {
        return await api<DocSummary>(`/documents/${documentId}/summary?type=${kind}`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }
    },
    refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 3000 : false),
  });
  const generate = useMutation({
    mutationFn: () => api<DocSummary>(`/documents/${documentId}/summarize`, { method: "POST", body: { type: kind } }),
    onSuccess: (s) => qc.setQueryData(key, s),
  });
  const s = summary.data;
  const busy = s && ["queued", "running"].includes(s.status);

  return (
    <div className="space-y-4 p-4">
      <p className="text-xs text-slate-500">{t("summary.intro")}</p>
      <div role="radiogroup" className="flex gap-1">
        {(["quick", "detailed", "executive"] as Kind[]).map((k) => (
          <button
            key={k}
            role="radio"
            aria-checked={kind === k}
            onClick={() => setKind(k)}
            className={cx(
              "rounded-lg border px-2.5 py-1 text-xs",
              kind === k ? "border-brand-600 bg-brand-50 text-brand-800 dark:bg-brand-800/20 dark:text-brand-100" : "border-slate-300 dark:border-slate-700",
            )}
          >
            {t(`summary.type.${k}` as MessageKey)}
          </button>
        ))}
      </div>
      {generate.isError && <Alert>{generate.error instanceof ApiError ? generate.error.message : t("common.error")}</Alert>}
      {busy ? (
        <p className="text-sm text-slate-500" role="status">
          {t("summary.working")}
        </p>
      ) : s?.status === "complete" ? (
        <>
          <AnswerView segments={s.segments} citations={s.citations} onOpen={onOpenCitation} />
          <div className="flex flex-wrap items-center gap-1 text-xs text-slate-500">
            {t("summary.export")}:
            {(["pdf", "docx"] as const).map((f) => (
              <Button
                key={f}
                variant="ghost"
                onClick={() => downloadFile(`/documents/${documentId}/summary/export?type=${kind}&language=${s.language}&format=${f}`, `summary-${kind}.${f}`)}
              >
                {f === "pdf" ? "PDF" : "Word"}
              </Button>
            ))}
          </div>
        </>
      ) : s?.status === "failed" ? (
        <Alert>{s.error ?? t("summary.failed")}</Alert>
      ) : s?.status === "empty" ? (
        <Alert kind="info">{t("summary.empty")}</Alert>
      ) : null}
      {!busy && (
        <Button variant={s ? "secondary" : "primary"} loading={generate.isPending} onClick={() => generate.mutate()}>
          {s ? t("summary.regenerate") : t("summary.generate")}
        </Button>
      )}
    </div>
  );
}
