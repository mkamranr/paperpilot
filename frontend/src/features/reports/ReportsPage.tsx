import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { api } from "@/services/api";
import { downloadFile } from "@/services/download";
import type { ReportEntry } from "@/types/api";
import { dateFormatter } from "@/features/documents/format";

const KINDS = ["all", "comparison", "translation", "extraction", "summary"] as const;
type Kind = (typeof KINDS)[number];

const KIND_STYLE: Record<ReportEntry["kind"], string> = {
  comparison: "bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-200",
  translation: "bg-teal-100 text-teal-800 dark:bg-teal-900/40 dark:text-teal-200",
  extraction: "bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200",
  summary: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-200",
};

function detail(e: ReportEntry, t: (k: MessageKey, v?: Record<string, string>) => string) {
  if (e.kind === "comparison" || e.kind === "translation")
    return t("rep.differences", { n: String(e.detail.differences ?? 0), c: String(e.detail.critical ?? 0) });
  if (e.kind === "summary") return t(`summary.type.${e.detail.type}` as MessageKey);
  return String(e.detail.template ?? "");
}

export function ReportsPage() {
  const { t, lang } = usePrefs();
  const [kind, setKind] = useState<Kind>("all");
  const [error, setError] = useState(false);
  const list = useQuery({ queryKey: ["reports", kind], queryFn: () => api<ReportEntry[]>(`/reports?kind=${kind}`) });
  const fmt = dateFormatter(lang);
  const save = async (e: ReportEntry, format: string, url: string) => {
    setError(false);
    try {
      await downloadFile(url, `${e.kind}-${e.title.replace(/[^\w؀-ۿ.-]+/g, "_").slice(0, 60)}.${format}`);
    } catch {
      setError(true);
    }
  };
  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{t("rep.title")}</h1>
        <p className="mt-1 text-sm text-slate-500">{t("rep.subtitle")}</p>
      </div>
      <div className="flex flex-wrap gap-1" role="tablist">
        {KINDS.map((k) => (
          <button
            key={k}
            role="tab"
            aria-selected={kind === k}
            onClick={() => setKind(k)}
            data-testid={`rep-kind-${k}`}
            className={cx("rounded-full border px-3 py-1 text-xs", kind === k ? "border-brand-600 bg-brand-50 dark:bg-brand-800/20" : "border-slate-300 dark:border-slate-700")}
          >
            {t(`rep.kind.${k}` as MessageKey)}
          </button>
        ))}
      </div>
      {error && <Alert>{t("common.error")}</Alert>}
      {list.data?.length === 0 && <p className="text-sm text-slate-500">{t("rep.none")}</p>}
      <ul className="divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 bg-white dark:divide-slate-800 dark:border-slate-800 dark:bg-slate-900">
        {list.data?.map((e) => (
          <li key={`${e.kind}-${e.id}`} className="flex flex-wrap items-center gap-3 px-4 py-3" data-testid="report-item">
            <span className={cx("rounded px-1.5 py-0.5 text-[11px] font-medium", KIND_STYLE[e.kind])}>{t(`rep.kind.${e.kind}` as MessageKey)}</span>
            <div className="min-w-0 flex-1">
              <Link to={e.open} className="block truncate font-medium hover:underline">
                <bdi>{e.title}</bdi>
              </Link>
              <p className="text-xs text-slate-500">
                {detail(e, t)} · {fmt.format(new Date(e.created_at))}
              </p>
            </div>
            <div className="flex gap-1">
              {e.exports.map((x) => (
                <Button key={x.format} variant="secondary" onClick={() => save(e, x.format, x.url)}>
                  {x.format.toUpperCase()}
                </Button>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
