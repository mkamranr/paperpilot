import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api } from "@/services/api";
import type { SearchResponse } from "@/types/api";

type Mode = "hybrid" | "semantic" | "keyword";
const SELECT = "rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900";

export function SearchPage() {
  const { t } = usePrefs();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const mode = (params.get("mode") as Mode) || "hybrid";
  const fileType = params.get("type") ?? "";
  const language = params.get("lang") ?? "";
  const [draft, setDraft] = useState(q);

  const result = useQuery({
    queryKey: ["search", q, mode, fileType, language],
    enabled: q.trim().length > 0,
    queryFn: () =>
      api<SearchResponse>("/search", {
        method: "POST",
        body: {
          query: q,
          mode,
          limit: 20,
          filters: {
            ...(fileType ? { file_type: [fileType] } : {}),
            ...(language ? { language: [language] } : {}),
          },
        },
      }),
  });

  const update = (patch: Record<string, string>) => {
    const next = new URLSearchParams(params);
    Object.entries(patch).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
    setParams(next);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    update({ q: draft.trim() });
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{t("search.title")}</h1>
        <p className="mt-1 text-sm text-slate-500">{t("search.subtitle")}</p>
      </div>

      <form onSubmit={submit} className="space-y-3" role="search">
        <div className="flex gap-2">
          <input
            type="search"
            dir="auto"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={t("search.placeholder")}
            aria-label={t("search.title")}
            className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
          <Button type="submit">{t("search.button")}</Button>
        </div>
        <div className="flex flex-wrap gap-2">
          <select aria-label={t("search.mode")} value={mode} onChange={(e) => update({ mode: e.target.value })} className={SELECT}>
            {(["hybrid", "semantic", "keyword"] as Mode[]).map((m) => (
              <option key={m} value={m}>
                {t(`search.mode.${m}` as MessageKey)}
              </option>
            ))}
          </select>
          <select aria-label={t("docs.type")} value={fileType} onChange={(e) => update({ type: e.target.value })} className={SELECT}>
            <option value="">{t("search.allTypes")}</option>
            {["pdf", "docx", "txt", "png", "jpeg"].map((ft) => (
              <option key={ft} value={ft}>
                {ft.toUpperCase()}
              </option>
            ))}
          </select>
          <select aria-label={t("docs.language")} value={language} onChange={(e) => update({ lang: e.target.value })} className={SELECT}>
            <option value="">{t("search.allLanguages")}</option>
            {["ar", "en", "mixed"].map((l) => (
              <option key={l} value={l}>
                {t(`search.lang.${l}` as MessageKey)}
              </option>
            ))}
          </select>
        </div>
        <p className="text-xs text-slate-500">{t("search.hint")}</p>
      </form>

      {result.isError && (
        <Alert>{result.error instanceof ApiError && result.error.status === 503 ? t("search.unavailable") : t("common.error")}</Alert>
      )}
      {result.isFetching && <p className="text-sm text-slate-500">{t("common.loading")}</p>}
      {result.data && result.data.results.length === 0 && <p className="text-sm text-slate-500">{t("search.noResults")}</p>}

      <ol className="space-y-3" aria-label={t("search.title")}>
        {result.data?.results.map((hit) => (
          <li key={hit.chunk_id}>
            <Card className="p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <Link
                  to={`/documents/${hit.document_id}?page=${hit.page_start}`}
                  className="font-medium text-brand-700 hover:underline dark:text-brand-500"
                  data-testid="search-hit"
                >
                  <bdi>{hit.filename}</bdi>
                </Link>
                <span className="text-xs text-slate-500">
                  {hit.page_start === hit.page_end
                    ? t("docs.page", { n: String(hit.page_start) })
                    : t("search.pages", { a: String(hit.page_start), b: String(hit.page_end) })}
                </span>
              </div>
              {hit.section && (
                <p className="mt-0.5 text-xs text-slate-500" dir="auto">
                  {hit.section}
                </p>
              )}
              <div className="mt-2 text-sm leading-relaxed text-slate-700 dark:text-slate-300">
                {/* One bidi paragraph per line so mixed Arabic/English lines each read correctly. */}
                {hit.snippet.split("\n").map((line, i) => (
                  <p key={i} dir="auto">
                    {line}
                  </p>
                ))}
              </div>
              {hit.from_ocr && (
                <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
                  {hit.low_ocr_confidence ? t("search.lowConfidence") : t("search.ocr")}
                </p>
              )}
            </Card>
          </li>
        ))}
      </ol>
    </div>
  );
}
