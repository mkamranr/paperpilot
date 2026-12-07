import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api, apiBlob } from "@/services/api";
import type { AlignmentPage, ComparisonItem, Difference, DocumentList, Severity } from "@/types/api";
import { dateFormatter } from "@/features/documents/format";

export const SEVERITIES: Severity[] = ["critical", "high", "medium", "low", "informational"];
export const SEV_STYLE: Record<Severity, string> = {
  critical: "bg-red-600 text-white",
  high: "bg-orange-500 text-white",
  medium: "bg-amber-300 text-amber-950",
  low: "bg-lime-200 text-lime-900",
  informational: "bg-slate-200 text-slate-700",
};
const SEV_BORDER: Record<Severity, string> = {
  critical: "border-s-red-600",
  high: "border-s-orange-500",
  medium: "border-s-amber-400",
  low: "border-s-lime-400",
  informational: "border-s-slate-300",
};

export function SeverityBadge({ s }: { s: Severity }) {
  const { t } = usePrefs();
  return <span className={cx("whitespace-nowrap rounded px-1.5 py-0.5 text-[11px] font-semibold", SEV_STYLE[s])}>{t(`sev.${s}` as MessageKey)}</span>;
}

// --------------------------------------------------------------------------- list + new
function NewComparison() {
  const { t } = usePrefs();
  const navigate = useNavigate();
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const docs = useQuery({ queryKey: ["documents", "", "READY"], queryFn: () => api<DocumentList>("/documents?status=READY&limit=200") });
  const create = useMutation({
    mutationFn: () => api<ComparisonItem>("/comparisons", { method: "POST", body: { document_a_id: a, document_b_id: b } }),
    onSuccess: (c) => navigate(`/comparisons/${c.id}`),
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
        {docs.data?.items.map((d) => (
          <option key={d.id} value={d.id}>
            {d.filename}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <Card title={t("cmp.new")}>
      <div className="space-y-3">
        {select(a, setA, t("cmp.docA"), "cmp-a")}
        {select(b, setB, t("cmp.docB"), "cmp-b")}
        {create.isError && <Alert>{create.error instanceof ApiError ? create.error.message : t("common.error")}</Alert>}
        <Button disabled={!a || !b || a === b} loading={create.isPending} onClick={() => create.mutate()}>
          {t("cmp.start")}
        </Button>
      </div>
    </Card>
  );
}

export function ComparisonsPage() {
  const { t, lang } = usePrefs();
  const list = useQuery({
    queryKey: ["comparisons"],
    queryFn: () => api<ComparisonItem[]>("/comparisons"),
    refetchInterval: (q) => (q.state.data?.some((c) => c.status === "queued" || c.status === "running") ? 2000 : false),
  });
  const fmt = dateFormatter(lang);
  return (
    <div className="mx-auto grid max-w-5xl gap-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{t("cmp.title")}</h1>
          <p className="mt-1 text-sm text-slate-500">{t("cmp.subtitle")}</p>
        </div>
        {list.data?.length === 0 && <p className="text-sm text-slate-500">{t("cmp.none")}</p>}
        <ul className="space-y-2">
          {list.data?.map((c) => (
            <li key={c.id}>
              <Link
                to={`/comparisons/${c.id}`}
                data-testid="comparison-item"
                className="block rounded-xl border border-slate-200 bg-white p-4 hover:border-brand-600 dark:border-slate-800 dark:bg-slate-900"
              >
                <p className="font-medium">
                  <bdi>{c.document_a_name}</bdi> ↔ <bdi>{c.document_b_name}</bdi>
                </p>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                  {c.status === "complete" ? (
                    <>
                      <span>{t("cmp.differences", { n: String(c.stats.differences ?? 0) })}</span>
                      {SEVERITIES.slice(0, 2).map((s) =>
                        c.stats.by_severity?.[s] ? (
                          <span key={s} className="flex items-center gap-1">
                            <SeverityBadge s={s} /> {c.stats.by_severity[s]}
                          </span>
                        ) : null,
                      )}
                    </>
                  ) : c.status === "failed" ? (
                    <span className="text-red-600">{t("cmp.failed")}</span>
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
      <NewComparison />
    </div>
  );
}

// --------------------------------------------------------------------------- workspace
function DiffText({ ops, side }: { ops: [string, string][]; side: "a" | "b" }) {
  return (
    <>
      {ops.map(([op, text], i) =>
        op === "equal" ? (
          <span key={i}>{text}</span>
        ) : op === "delete" && side === "a" ? (
          <del key={i} className="rounded bg-red-100 text-red-800 dark:bg-red-900/50 dark:text-red-200">
            {text}
          </del>
        ) : op === "insert" && side === "b" ? (
          <ins key={i} className="rounded bg-emerald-100 text-emerald-800 no-underline dark:bg-emerald-900/50 dark:text-emerald-200">
            {text}
          </ins>
        ) : null,
      )}
    </>
  );
}

function DiffDetail({ d, cmp }: { d: Difference; cmp: ComparisonItem }) {
  const { t } = usePrefs();
  const navigate = useNavigate();
  const open = (docId: string | null, page: number | null, bbox: number[] | null) =>
    docId &&
    page &&
    navigate(`/documents/${docId}?page=${page}`, { state: { highlights: bbox ? [{ page, bbox }] : [] } });
  return (
    <div className="space-y-3 p-4 text-sm" data-testid="diff-detail">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge s={d.severity} />
        <span className="font-semibold">#{d.number}</span>
        <span className="text-slate-500">{t(`cat.${d.category}` as MessageKey)}</span>
        <span className="text-xs text-slate-400">{t("cmp.confidence", { n: String(Math.round(d.confidence * 100)) })}</span>
      </div>
      {d.review_recommended && <Alert kind="info">⚠ {t("cmp.reviewRecommended")}</Alert>}
      <div>
        <p className="mb-1 text-xs font-medium text-slate-500">{t("cmp.explanation")}</p>
        <p dir="auto">{d.explanation}</p>
      </div>
      {d.metadata.numeric_changes.length > 0 && (
        <div>
          <p className="mb-1 text-xs font-medium text-slate-500">{t("cmp.numbers")}</p>
          <ul className="text-xs">
            {d.metadata.numeric_changes.map((c, i) => (
              <li key={i} className="tabular-nums">
                {c.from ?? "—"} → {c.to ?? "—"}
                {c.relative_percent != null && ` (${c.relative_percent > 0 ? "+" : ""}${c.relative_percent}%)`}
              </li>
            ))}
          </ul>
        </div>
      )}
      {d.metadata.flags.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {d.metadata.flags.map((f) => (
            <code key={f} className="rounded bg-slate-100 px-1.5 text-[11px] dark:bg-slate-800">
              {f}
            </code>
          ))}
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {d.original_page && (
          <Button variant="secondary" onClick={() => open(cmp.document_a_id, d.original_page, d.metadata.original_bbox)}>
            {t("cmp.openA", { n: String(d.original_page) })}
          </Button>
        )}
        {d.revised_page && (
          <Button variant="secondary" onClick={() => open(cmp.document_b_id, d.revised_page, d.metadata.revised_bbox)}>
            {t("cmp.openB", { n: String(d.revised_page) })}
          </Button>
        )}
      </div>
    </div>
  );
}

async function download(cmp: ComparisonItem, format: "pdf" | "docx") {
  const blob = await apiBlob(`/comparisons/${cmp.id}/export?format=${format}`);
  const url = URL.createObjectURL(blob);
  Object.assign(document.createElement("a"), { href: url, download: `comparison.${format}` }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ComparisonPage() {
  const { id = "" } = useParams();
  const { t } = usePrefs();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [sevFilter, setSevFilter] = useState<Severity | "all">("all");
  const [onlyChanges, setOnlyChanges] = useState(true);
  const [current, setCurrent] = useState<number | null>(null);
  const rowRefs = useRef(new Map<number, HTMLElement>());

  const cmp = useQuery({
    queryKey: ["comparison", id],
    queryFn: () => api<ComparisonItem>(`/comparisons/${id}`),
    refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 2000 : false),
  });
  const done = cmp.data?.status === "complete";
  const diffs = useQuery({ queryKey: ["comparison-diffs", id], queryFn: () => api<Difference[]>(`/comparisons/${id}/differences`), enabled: done });
  const rows = useQuery({ queryKey: ["comparison-rows", id], queryFn: () => api<AlignmentPage>(`/comparisons/${id}/alignment?limit=2000`), enabled: done });
  const remove = useMutation({
    mutationFn: () => api(`/comparisons/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["comparisons"] });
      navigate("/comparisons");
    },
  });

  const byNumber = useMemo(() => new Map((diffs.data ?? []).map((d) => [d.number, d])), [diffs.data]);
  const visible = useMemo(
    () => (diffs.data ?? []).filter((d) => sevFilter === "all" || d.severity === sevFilter),
    [diffs.data, sevFilter],
  );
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

  if (cmp.isError) return <Alert>{t("common.error")}</Alert>;
  const c = cmp.data;
  if (!c) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;

  return (
    <div className="-m-4 flex h-[calc(100dvh-3.5rem)] flex-col sm:-m-8">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
        <Link to="/comparisons" className="text-sm text-slate-500" aria-label={t("cmp.title")}>
          ←
        </Link>
        <h1 className="font-semibold">
          <bdi>{c.document_a_name}</bdi> ↔ <bdi>{c.document_b_name}</bdi>
        </h1>
        {done && (
          <div className="ms-auto flex flex-wrap gap-1">
            <Button variant="secondary" onClick={() => download(c, "pdf")}>
              {t("cmp.exportPdf")}
            </Button>
            <Button variant="secondary" onClick={() => download(c, "docx")}>
              {t("cmp.exportDocx")}
            </Button>
            <Button variant="dangerGhost" onClick={() => window.confirm(t("cmp.confirmDelete")) && remove.mutate()}>
              {t("cmp.delete")}
            </Button>
          </div>
        )}
      </div>

      {!done ? (
        <div className="p-8">
          {c.status === "failed" ? (
            <Alert>{c.error ?? t("cmp.failed")}</Alert>
          ) : (
            <p className="text-sm text-slate-500" role="status">
              {t(`cmp.stage.${c.progress.stage ?? "queued"}` as MessageKey)}
            </p>
          )}
        </div>
      ) : (
        <>
          <div className="space-y-2 border-b border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-800 dark:bg-slate-950">
            <p className="text-sm" dir="auto" data-testid="cmp-summary">
              {c.summary}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() => setSevFilter("all")}
                className={cx("rounded-full border px-2.5 py-0.5 text-xs", sevFilter === "all" ? "border-brand-600 bg-brand-50 dark:bg-brand-800/20" : "border-slate-300 dark:border-slate-700")}
              >
                {t("cmp.all")} {c.stats.differences ?? 0}
              </button>
              {SEVERITIES.map((s) => (
                <button
                  key={s}
                  onClick={() => setSevFilter(s)}
                  aria-pressed={sevFilter === s}
                  data-testid={`filter-${s}`}
                  className={cx("flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs", sevFilter === s ? "border-brand-600 bg-brand-50 dark:bg-brand-800/20" : "border-slate-300 dark:border-slate-700")}
                >
                  <SeverityBadge s={s} /> {c.stats.by_severity?.[s] ?? 0}
                </button>
              ))}
              <label className="ms-2 flex items-center gap-1 text-xs">
                <input type="checkbox" checked={onlyChanges} onChange={(e) => setOnlyChanges(e.target.checked)} />
                {t("cmp.onlyChanges")}
              </label>
              <div className="ms-auto flex gap-1">
                <Button variant="ghost" onClick={() => step(-1)}>
                  ↑ {t("cmp.prev")}
                </Button>
                <Button variant="ghost" onClick={() => step(1)} data-testid="next-diff">
                  ↓ {t("cmp.next")}
                </Button>
              </div>
            </div>
            <p className="text-[11px] text-slate-500">
              {c.stats.llm_used ? t("cmp.aiNote") : t("cmp.rulesNote")} {c.stats.llm_note} {t("cmp.disclaimer")}
            </p>
          </div>

          <div className="flex min-h-0 flex-1">
            <div className="min-w-0 flex-1 overflow-auto" data-testid="cmp-rows">
              <div className="sticky top-0 z-10 grid grid-cols-2 border-b border-slate-200 bg-white text-xs font-medium text-slate-500 dark:border-slate-800 dark:bg-slate-900">
                <div className="px-4 py-2">
                  {t("cmp.docA")} · <bdi>{c.document_a_name}</bdi>
                </div>
                <div className="border-s border-slate-200 px-4 py-2 dark:border-slate-800">
                  {t("cmp.docB")} · <bdi>{c.document_b_name}</bdi>
                </div>
              </div>
              {rows.data?.rows.map((r, i) => {
                const d = r.d != null ? byNumber.get(r.d) : undefined;
                if (d && d.category === "UNCHANGED" && onlyChanges) return null;
                if (!d && onlyChanges) return null;
                if (d && sevFilter !== "all" && d.severity !== sevFilter) return null;
                const ops = d?.metadata.diff ?? [];
                return (
                  <button
                    key={i}
                    type="button"
                    ref={(el) => {
                      if (d && el) rowRefs.current.set(d.number, el);
                    }}
                    onClick={() => d && setCurrent(d.number)}
                    data-testid={d ? "diff-row" : "same-row"}
                    className={cx(
                      "grid w-full grid-cols-2 border-b border-slate-100 text-start text-sm dark:border-slate-800",
                      d && `border-s-4 ${SEV_BORDER[d.severity]}`,
                      d && current === d.number && "bg-brand-50 dark:bg-brand-800/20",
                    )}
                  >
                    <div className={cx("px-4 py-2", !r.a && "bg-slate-50 dark:bg-slate-900/50")} dir="auto">
                      {r.a && (ops.length ? <DiffText ops={ops as [string, string][]} side="a" /> : d?.category === "REMOVED" ? <del className="bg-red-100 text-red-800 dark:bg-red-900/50 dark:text-red-200">{r.a.text}</del> : r.a.text)}
                      {r.a && <span className="ms-2 text-[10px] text-slate-400">p.{r.a.page}</span>}
                    </div>
                    <div className={cx("border-s border-slate-100 px-4 py-2 dark:border-slate-800", !r.b && "bg-slate-50 dark:bg-slate-900/50")} dir="auto">
                      {d && (
                        <span className="float-end ms-2">
                          <SeverityBadge s={d.severity} />
                        </span>
                      )}
                      {r.b && (ops.length ? <DiffText ops={ops as [string, string][]} side="b" /> : d?.category === "ADDED" ? <ins className="bg-emerald-100 text-emerald-800 no-underline dark:bg-emerald-900/50 dark:text-emerald-200">{r.b.text}</ins> : r.b.text)}
                      {r.b && <span className="ms-2 text-[10px] text-slate-400">p.{r.b.page}</span>}
                    </div>
                  </button>
                );
              })}
              {visible.length === 0 && <p className="p-6 text-sm text-slate-500">{t("cmp.noDiffs")}</p>}
            </div>
            <aside className="hidden w-80 shrink-0 overflow-auto border-s border-slate-200 bg-white lg:block dark:border-slate-800 dark:bg-slate-900">
              {selected ? <DiffDetail d={selected} cmp={c} /> : <p className="p-4 text-sm text-slate-500">{t("cmp.next")} ↓</p>}
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
