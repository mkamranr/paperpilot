import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api, apiBlob } from "@/services/api";
import type { ComparisonItem, DocumentList, Severity, TranslationAlignment, TranslationIssue } from "@/types/api";
import { dateFormatter } from "@/features/documents/format";
import { SEVERITIES, SeverityBadge } from "@/features/comparisons/ComparisonPages";

const SEV_BORDER: Record<Severity, string> = {
  critical: "border-s-red-600",
  high: "border-s-orange-500",
  medium: "border-s-amber-400",
  low: "border-s-lime-400",
  informational: "border-s-slate-300",
};

export const FILTERS = ["all", "critical", "numeric", "missing", "meaning", "needs_review"] as const;
type Filter = (typeof FILTERS)[number];
const FILTER_TYPES: Partial<Record<Filter, string[]>> = {
  numeric: ["numeric", "date", "currency"],
  missing: ["omission", "partial_omission"],
  meaning: ["obligation", "negation", "meaning", "addition"],
};

export function matches(d: TranslationIssue, f: Filter): boolean {
  if (f === "all") return true;
  if (f === "critical") return d.severity === "critical";
  if (f === "needs_review") return d.review_recommended || d.metadata.mismatch_type === "needs_review";
  return d.metadata.types.some((x) => FILTER_TYPES[f]!.includes(x));
}

// --------------------------------------------------------------------------- list + new
function NewVerification() {
  const { t } = usePrefs();
  const navigate = useNavigate();
  const [src, setSrc] = useState("");
  const [tgt, setTgt] = useState("");
  const docs = useQuery({ queryKey: ["documents", "", "READY"], queryFn: () => api<DocumentList>("/documents?status=READY&limit=200") });
  const items = useMemo(() => docs.data?.items ?? [], [docs.data]);

  // Arabic is pre-selected as the source; the user can swap.
  useEffect(() => {
    if (src || tgt || !items.length) return;
    const ar = items.find((d) => d.language === "ar");
    const en = items.find((d) => d.language === "en");
    if (ar) setSrc(ar.id);
    if (en) setTgt(en.id);
  }, [items, src, tgt]);

  const create = useMutation({
    mutationFn: () =>
      api<ComparisonItem>("/translation-verifications", { method: "POST", body: { source_document_id: src, translation_document_id: tgt } }),
    onSuccess: (c) => navigate(`/translations/${c.id}`),
  });
  const select = (value: string, onChange: (v: string) => void, label: string, testid: string) => (
    <label className="block text-sm">
      <span className="mb-1 block font-medium">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        data-testid={testid}
        className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-700 dark:bg-slate-900"
      >
        <option value="">{t("cmp.choose")}</option>
        {items.map((d) => (
          <option key={d.id} value={d.id}>
            {d.filename}
            {d.language ? ` (${d.language.toUpperCase()})` : ""}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <Card title={t("tr.new")}>
      <div className="space-y-3">
        {select(src, setSrc, t("tr.source"), "tr-source")}
        <button
          type="button"
          onClick={() => {
            setSrc(tgt);
            setTgt(src);
          }}
          className="text-xs text-brand-700 hover:underline dark:text-brand-400"
          data-testid="tr-swap"
        >
          ⇅ {t("tr.swap")}
        </button>
        {select(tgt, setTgt, t("tr.translation"), "tr-target")}
        <p className="text-xs text-slate-500">{t("tr.pairHint")}</p>
        {create.isError && <Alert>{create.error instanceof ApiError ? create.error.message : t("common.error")}</Alert>}
        <Button disabled={!src || !tgt || src === tgt} loading={create.isPending} onClick={() => create.mutate()}>
          {t("tr.start")}
        </Button>
      </div>
    </Card>
  );
}

export function TranslationsPage() {
  const { t, lang } = usePrefs();
  const list = useQuery({
    queryKey: ["translations"],
    queryFn: () => api<ComparisonItem[]>("/translation-verifications"),
    refetchInterval: (q) => (q.state.data?.some((c) => c.status === "queued" || c.status === "running") ? 2000 : false),
  });
  const fmt = dateFormatter(lang);
  return (
    <div className="mx-auto grid max-w-5xl gap-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{t("tr.title")}</h1>
          <p className="mt-1 text-sm text-slate-500">{t("tr.subtitle")}</p>
        </div>
        {list.data?.length === 0 && <p className="text-sm text-slate-500">{t("tr.none")}</p>}
        <ul className="space-y-2">
          {list.data?.map((c) => (
            <li key={c.id}>
              <Link
                to={`/translations/${c.id}`}
                data-testid="translation-item"
                className="block rounded-xl border border-slate-200 bg-white p-4 hover:border-brand-600 dark:border-slate-800 dark:bg-slate-900"
              >
                <p className="font-medium">
                  <bdi>{c.document_a_name}</bdi> → <bdi>{c.document_b_name}</bdi>
                </p>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                  {c.status === "complete" ? (
                    <>
                      <span>{t("tr.issues", { n: String(c.stats.differences ?? 0) })}</span>
                      {SEVERITIES.slice(0, 2).map((s) =>
                        c.stats.by_severity?.[s] ? (
                          <span key={s} className="flex items-center gap-1">
                            <SeverityBadge s={s} /> {c.stats.by_severity[s]}
                          </span>
                        ) : null,
                      )}
                    </>
                  ) : c.status === "failed" ? (
                    <span className="text-red-600">{t("tr.failed")}</span>
                  ) : (
                    <span>{t(`cmp.stage.${c.progress.stage ?? "queued"}` as MessageKey)}</span>
                  )}
                  <span>· {fmt.format(new Date(c.created_at))}</span>
                </div>
              </Link>
            </li>
          ))}
        </ul>
      </div>
      <NewVerification />
    </div>
  );
}

// --------------------------------------------------------------------------- workspace
function IssueDetail({ d, c }: { d: TranslationIssue; c: ComparisonItem }) {
  const { t } = usePrefs();
  const navigate = useNavigate();
  const open = (docId: string | null, page: number | null, bboxes: number[][]) =>
    docId && page && navigate(`/documents/${docId}?page=${page}`, { state: { highlights: bboxes.map((bbox) => ({ page, bbox })) } });
  const md = d.metadata;
  return (
    <div className="space-y-3 p-4 text-sm" data-testid="tr-detail">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge s={d.severity} />
        <span className="font-semibold">#{d.number}</span>
        <span className="text-slate-500">{t(`tr.type.${md.mismatch_type}` as MessageKey)}</span>
        <span className="text-xs text-slate-400">{t("cmp.confidence", { n: String(Math.round(d.confidence * 100)) })}</span>
      </div>
      {d.review_recommended && <Alert kind="info">⚠ {t("tr.review")}</Alert>}
      <div>
        <p className="mb-1 text-xs font-medium text-slate-500">{t("cmp.explanation")}</p>
        <p dir="auto">{d.explanation}</p>
      </div>
      {(md.source_numbers?.length || md.target_numbers?.length) ? (
        <div className="text-xs tabular-nums">
          <p className="mb-1 font-medium text-slate-500">{t("cmp.numbers")}</p>
          {t("tr.source")}: {md.source_numbers?.join(", ") || "—"} · {t("tr.translation")}: {md.target_numbers?.join(", ") || "—"}
        </div>
      ) : null}
      {md.suggestion && (
        <div className="rounded-lg border border-brand-600/30 bg-brand-50 p-3 dark:bg-brand-800/20" data-testid="tr-suggestion">
          <p className="mb-1 text-xs font-medium text-brand-700 dark:text-brand-400">{t("tr.suggestion")}</p>
          <p dir="auto">{md.suggestion}</p>
          <p className="mt-2 text-[11px] text-slate-500">{t("tr.suggestionNote")}</p>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {d.original_page && (
          <Button variant="secondary" onClick={() => open(c.document_a_id, d.original_page, md.source_bbox ?? [])}>
            {t("tr.openSource", { n: String(d.original_page) })}
          </Button>
        )}
        {d.revised_page && (
          <Button variant="secondary" onClick={() => open(c.document_b_id, d.revised_page, md.target_bbox ?? [])}>
            {t("tr.openTranslation", { n: String(d.revised_page) })}
          </Button>
        )}
      </div>
    </div>
  );
}

async function download(c: ComparisonItem, format: "pdf" | "docx") {
  const blob = await apiBlob(`/translation-verifications/${c.id}/export?format=${format}`);
  const url = URL.createObjectURL(blob);
  Object.assign(document.createElement("a"), { href: url, download: `translation-check.${format}` }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function TranslationPage() {
  const { id = "" } = useParams();
  const { t } = usePrefs();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [filter, setFilter] = useState<Filter>("all");
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [current, setCurrent] = useState<number | null>(null);
  const rowRefs = useRef(new Map<number, HTMLElement>());

  const v = useQuery({
    queryKey: ["translation", id],
    queryFn: () => api<ComparisonItem>(`/translation-verifications/${id}`),
    refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 2000 : false),
  });
  const done = v.data?.status === "complete";
  const diffs = useQuery({
    queryKey: ["translation-diffs", id],
    queryFn: () => api<TranslationIssue[]>(`/translation-verifications/${id}/differences`),
    enabled: done,
  });
  const rows = useQuery({
    queryKey: ["translation-rows", id],
    queryFn: () => api<TranslationAlignment>(`/translation-verifications/${id}/alignment?limit=2000`),
    enabled: done,
  });
  const remove = useMutation({
    mutationFn: () => api(`/translation-verifications/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["translations"] });
      navigate("/translations");
    },
  });

  const all = useMemo(() => diffs.data ?? [], [diffs.data]);
  const byNumber = useMemo(() => new Map(all.map((d) => [d.number, d])), [all]);
  const visible = useMemo(() => all.filter((d) => matches(d, filter)), [all, filter]);
  const counts = useMemo(() => Object.fromEntries(FILTERS.map((f) => [f, all.filter((d) => matches(d, f)).length])), [all]);
  const selected = current != null ? byNumber.get(current) : undefined;

  useEffect(() => {
    if (current != null) rowRefs.current.get(current)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [current]);

  const step = (dir: 1 | -1) => {
    if (!visible.length) return;
    const idx = visible.findIndex((d) => d.number === current);
    const next = idx < 0 ? (dir === 1 ? 0 : visible.length - 1) : (idx + dir + visible.length) % visible.length;
    setCurrent(visible[next].number);
  };

  if (v.isError) return <Alert>{t("common.error")}</Alert>;
  const c = v.data;
  if (!c) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;
  const srcDir = rows.data?.source_language === "ar" ? "rtl" : "ltr";
  const tgtDir = rows.data?.target_language === "ar" ? "rtl" : "ltr";

  return (
    <div className="-m-4 flex h-[calc(100dvh-3.5rem)] flex-col sm:-m-8">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
        <Link to="/translations" className="text-sm text-slate-500" aria-label={t("tr.title")}>
          ←
        </Link>
        <h1 className="font-semibold">
          <bdi>{c.document_a_name}</bdi> → <bdi>{c.document_b_name}</bdi>
        </h1>
        {done && (
          <div className="ms-auto flex flex-wrap gap-1">
            <Button variant="secondary" onClick={() => download(c, "pdf")}>
              {t("cmp.exportPdf")}
            </Button>
            <Button variant="secondary" onClick={() => download(c, "docx")}>
              {t("cmp.exportDocx")}
            </Button>
            <Button variant="dangerGhost" onClick={() => window.confirm(t("tr.confirmDelete")) && remove.mutate()}>
              {t("tr.delete")}
            </Button>
          </div>
        )}
      </div>

      {!done ? (
        <div className="p-8">
          {c.status === "failed" ? (
            <Alert>{c.error ?? t("tr.failed")}</Alert>
          ) : (
            <p className="text-sm text-slate-500" role="status">
              {t(`cmp.stage.${c.progress.stage ?? "queued"}` as MessageKey)}
            </p>
          )}
        </div>
      ) : (
        <>
          <div className="space-y-2 border-b border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-800 dark:bg-slate-950">
            <p className="text-sm" dir="auto" data-testid="tr-summary">
              {c.summary}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              {FILTERS.map((f) => (
                <button
                  key={f}
                  onClick={() => setFilter(f)}
                  aria-pressed={filter === f}
                  data-testid={`tr-filter-${f}`}
                  className={cx(
                    "rounded-full border px-2.5 py-0.5 text-xs",
                    filter === f ? "border-brand-600 bg-brand-50 dark:bg-brand-800/20" : "border-slate-300 dark:border-slate-700",
                  )}
                >
                  {t(`tr.filter.${f}` as MessageKey)} {counts[f]}
                </button>
              ))}
              <label className="ms-2 flex items-center gap-1 text-xs">
                <input type="checkbox" checked={onlyIssues} onChange={(e) => setOnlyIssues(e.target.checked)} />
                {t("tr.onlyIssues")}
              </label>
              <div className="ms-auto flex gap-1">
                <Button variant="ghost" onClick={() => step(-1)}>
                  ↑ {t("cmp.prev")}
                </Button>
                <Button variant="ghost" onClick={() => step(1)} data-testid="tr-next">
                  ↓ {t("cmp.next")}
                </Button>
              </div>
            </div>
            <p className="text-[11px] text-slate-500">
              {c.stats.llm_used ? t("tr.aiNote") : t("tr.rulesNote")} {c.stats.llm_note} {t("tr.disclaimer")}
            </p>
          </div>

          <div className="flex min-h-0 flex-1">
            <div className="min-w-0 flex-1 overflow-auto" data-testid="tr-rows">
              <div className="sticky top-0 z-10 grid grid-cols-2 border-b border-slate-200 bg-white text-xs font-medium text-slate-500 dark:border-slate-800 dark:bg-slate-900">
                <div className="px-4 py-2">
                  {t("tr.source")} · <bdi>{c.document_a_name}</bdi>
                </div>
                <div className="border-s border-slate-200 px-4 py-2 dark:border-slate-800">
                  {t("tr.translation")} · <bdi>{c.document_b_name}</bdi>
                </div>
              </div>
              {rows.data?.rows.map((r, i) => {
                const d = r.d != null ? byNumber.get(r.d) : undefined;
                if (onlyIssues && !d) return null;
                if (d && !matches(d, filter)) return null;
                if (!d && filter !== "all") return null;
                return (
                  <button
                    key={i}
                    type="button"
                    ref={(el) => {
                      if (d && el) rowRefs.current.set(d.number, el);
                    }}
                    onClick={() => d && setCurrent(d.number)}
                    data-testid={d ? "tr-issue-row" : "tr-ok-row"}
                    className={cx(
                      "grid w-full grid-cols-2 border-b border-slate-100 text-start text-sm dark:border-slate-800",
                      d && `border-s-4 ${SEV_BORDER[d.severity]}`,
                      d && current === d.number && "bg-brand-50 dark:bg-brand-800/20",
                    )}
                  >
                    <div dir={srcDir} className={cx("px-4 py-2", !r.source && "bg-slate-50 italic text-slate-400 dark:bg-slate-900/50")}>
                      {r.source ? (
                        <>
                          {r.source.text}
                          <span className="ms-2 text-[10px] text-slate-400">p.{r.source.page}</span>
                        </>
                      ) : (
                        t("tr.noCounterpart")
                      )}
                    </div>
                    <div
                      dir={tgtDir}
                      className={cx(
                        "border-s border-slate-100 px-4 py-2 dark:border-slate-800",
                        !r.translation && "bg-red-50 italic text-red-700 dark:bg-red-950/40 dark:text-red-300",
                      )}
                    >
                      {d && (
                        <span className="float-end ms-2">
                          <SeverityBadge s={d.severity} />
                        </span>
                      )}
                      {r.translation ? (
                        <>
                          {r.translation.text}
                          <span className="ms-2 text-[10px] text-slate-400">p.{r.translation.page}</span>
                        </>
                      ) : (
                        t("tr.missing")
                      )}
                    </div>
                  </button>
                );
              })}
              {visible.length === 0 && <p className="p-6 text-sm text-slate-500">{t("tr.noIssues")}</p>}
            </div>
            <aside className="hidden w-80 shrink-0 overflow-auto border-s border-slate-200 bg-white lg:block dark:border-slate-800 dark:bg-slate-900">
              {selected ? <IssueDetail d={selected} c={c} /> : <p className="p-4 text-sm text-slate-500">{t("cmp.next")} ↓</p>}
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
