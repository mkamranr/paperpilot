import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api } from "@/services/api";
import { downloadFile } from "@/services/download";
import type { CellStatus, DocumentList, ExtractedCell, ExtractionItem, ExtractionResult, ExtractionTemplate } from "@/types/api";
import { dateFormatter } from "@/features/documents/format";

const STATUS_STYLE: Record<CellStatus, string> = {
  verified: "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200",
  supported: "bg-emerald-50 text-emerald-700 dark:bg-emerald-900/20 dark:text-emerald-300",
  relocated: "bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-200",
  corrected: "bg-violet-100 text-violet-800 dark:bg-violet-900/40 dark:text-violet-200",
  unverified: "bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200",
  invalid: "bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-200",
  not_found: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
  added: "bg-violet-50 text-violet-700 dark:bg-violet-900/20 dark:text-violet-300",
};

function StatusBadge({ cell }: { cell: ExtractedCell }) {
  const { t } = usePrefs();
  const showConf = !cell.corrected && cell.value !== null && cell.status !== "added";
  return (
    <span className={cx("whitespace-nowrap rounded px-1.5 py-0.5 text-[11px] font-medium", STATUS_STYLE[cell.status])} title={cell.note ?? undefined}>
      {t(`ex.status.${cell.status}` as MessageKey)}
      {showConf && ` · ${Math.round(cell.confidence * 100)}%`}
    </span>
  );
}

// --------------------------------------------------------------------------- list + new
function NewExtraction() {
  const { t } = usePrefs();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [doc, setDoc] = useState(params.get("document") ?? "");
  const [schema, setSchema] = useState("");
  const docs = useQuery({ queryKey: ["documents", "", "READY"], queryFn: () => api<DocumentList>("/documents?status=READY&limit=200") });
  const templates = useQuery({ queryKey: ["extraction-templates"], queryFn: () => api<ExtractionTemplate[]>("/extraction-templates") });
  const suggestion = useQuery({
    queryKey: ["extraction-suggest", doc],
    queryFn: () => api<{ suggested: string | null }>(`/extraction-templates/suggest?document_id=${doc}`),
    enabled: !!doc,
  });
  useEffect(() => {
    if (suggestion.data?.suggested) setSchema(suggestion.data.suggested);
  }, [suggestion.data]);
  const create = useMutation({
    mutationFn: () => api<ExtractionItem>("/extractions", { method: "POST", body: { document_id: doc, schema_name: schema } }),
    onSuccess: (e) => navigate(`/extractions/${e.id}`),
  });
  const chosen = templates.data?.find((x) => x.name === schema);
  const selectCls = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-700 dark:bg-slate-900";
  return (
    <Card title={t("ex.new")}>
      <div className="space-y-3">
        <label className="block text-sm">
          <span className="mb-1 block font-medium">{t("ex.document")}</span>
          <select value={doc} onChange={(e) => setDoc(e.target.value)} data-testid="ex-document" className={selectCls}>
            <option value="">{t("cmp.choose")}</option>
            {docs.data?.items.map((d) => (
              <option key={d.id} value={d.id}>
                {d.filename}
              </option>
            ))}
          </select>
        </label>
        <label className="block text-sm">
          <span className="mb-1 flex items-center gap-2 font-medium">
            {t("ex.template")}
            {suggestion.data?.suggested && suggestion.data.suggested === schema && (
              <span className="rounded bg-brand-50 px-1.5 text-[11px] font-normal text-brand-700 dark:bg-brand-800/30 dark:text-brand-200" data-testid="ex-suggested">
                {t("ex.suggested")}
              </span>
            )}
          </span>
          <select value={schema} onChange={(e) => setSchema(e.target.value)} data-testid="ex-template" className={selectCls}>
            <option value="">{t("cmp.choose")}</option>
            {templates.data?.map((x) => (
              <option key={x.name} value={x.name}>
                {x.title}
              </option>
            ))}
          </select>
        </label>
        {chosen && (
          <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-800/50 dark:text-slate-300">
            <p className="mb-1">{chosen.description}</p>
            <p className="text-slate-500">{chosen.fields.map((f) => f.label).join(" · ")}</p>
          </div>
        )}
        {create.isError && <Alert>{create.error instanceof ApiError ? create.error.message : t("common.error")}</Alert>}
        <Button disabled={!doc || !schema} loading={create.isPending} onClick={() => create.mutate()}>
          {t("ex.start")}
        </Button>
      </div>
    </Card>
  );
}

export function ExtractionsPage() {
  const { t, lang } = usePrefs();
  const list = useQuery({
    queryKey: ["extractions"],
    queryFn: () => api<ExtractionItem[]>("/extractions"),
    refetchInterval: (q) => (q.state.data?.some((e) => e.status === "queued" || e.status === "running") ? 2000 : false),
  });
  const templates = useQuery({ queryKey: ["extraction-templates"], queryFn: () => api<ExtractionTemplate[]>("/extraction-templates") });
  const title = (name: string) => templates.data?.find((x) => x.name === name)?.title ?? name;
  const fmt = dateFormatter(lang);
  return (
    <div className="mx-auto grid max-w-5xl gap-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{t("ex.title")}</h1>
          <p className="mt-1 text-sm text-slate-500">{t("ex.subtitle")}</p>
        </div>
        {list.data?.length === 0 && <p className="text-sm text-slate-500">{t("ex.none")}</p>}
        <ul className="space-y-2">
          {list.data?.map((e) => (
            <li key={e.id}>
              <Link
                to={`/extractions/${e.id}`}
                data-testid="extraction-item"
                className="block rounded-xl border border-slate-200 bg-white p-4 hover:border-brand-600 dark:border-slate-800 dark:bg-slate-900"
              >
                <p className="font-medium">
                  <bdi>{e.document_name}</bdi> <span className="text-sm font-normal text-slate-500">· {title(e.schema_name)}</span>
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {e.status === "complete"
                    ? t(e.stats.method === "llm" ? "ex.byModel" : "ex.byRules")
                    : e.status === "failed"
                      ? t("ex.failed")
                      : t("ex.working")}
                  {e.corrections > 0 && ` · ${t("ex.correctionsN", { n: String(e.corrections) })}`} · {fmt.format(new Date(e.created_at))}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      </div>
      <NewExtraction />
    </div>
  );
}

// --------------------------------------------------------------------------- workspace
function ValueEditor({ cell, onSave, onCancel, busy, error }: { cell: ExtractedCell; onSave: (v: string) => void; onCancel: () => void; busy: boolean; error?: string }) {
  const { t } = usePrefs();
  const [v, setV] = useState(cell.value === null ? "" : String(cell.value));
  const cls = "w-full rounded border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-950";
  return (
    <form
      className="space-y-1"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(v);
      }}
    >
      {cell.kind === "text" ? (
        <textarea value={v} onChange={(e) => setV(e.target.value)} rows={3} className={cls} dir="auto" autoFocus aria-label={cell.label} />
      ) : (
        <input
          type={cell.kind === "date" ? "date" : "text"}
          inputMode={cell.kind === "number" || cell.kind === "integer" ? "decimal" : undefined}
          value={v}
          onChange={(e) => setV(e.target.value)}
          className={cls}
          dir="auto"
          autoFocus
          aria-label={cell.label}
          data-testid="ex-input"
        />
      )}
      {error && <p className="text-xs text-red-600">{error}</p>}
      <div className="flex gap-1">
        <Button loading={busy} type="submit" data-testid="ex-save">
          {t("ex.save")}
        </Button>
        <Button variant="ghost" type="button" onClick={onCancel}>
          {t("common.cancel")}
        </Button>
      </div>
    </form>
  );
}

function shown(cell: ExtractedCell, lang: string) {
  if (cell.value === null) return null;
  if (cell.kind === "number" && typeof cell.value === "number") return cell.value.toLocaleString(lang === "ar" ? "ar-AE" : "en-GB", { maximumFractionDigits: 4 });
  return String(cell.value);
}

export function ExtractionPage() {
  const { id = "" } = useParams();
  const { t, lang } = usePrefs();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<string | null>(null);
  const [onlyReview, setOnlyReview] = useState(false);
  const [editError, setEditError] = useState<string | undefined>();

  const ext = useQuery({
    queryKey: ["extraction", id],
    queryFn: () => api<ExtractionItem>(`/extractions/${id}`),
    refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 2000 : false),
  });
  const done = ext.data?.status === "complete";
  const result = useQuery({ queryKey: ["extraction-result", id, lang], queryFn: () => api<ExtractionResult>(`/extractions/${id}/result`), enabled: done });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["extraction-result", id] });
    qc.invalidateQueries({ queryKey: ["extraction", id] });
  };
  const save = useMutation({
    mutationFn: ({ path, value }: { path: string; value: string }) => api(`/extractions/${id}/fields`, { method: "PATCH", body: { path, value } }),
    onSuccess: () => {
      setEditing(null);
      setEditError(undefined);
      refresh();
    },
    onError: (e) => setEditError(e instanceof ApiError ? e.message : t("common.error")),
  });
  const revert = useMutation({ mutationFn: (path: string) => api(`/extractions/${id}/fields/${encodeURIComponent(path)}`, { method: "DELETE" }), onSuccess: refresh });
  const addRow = useMutation({ mutationFn: (field: string) => api(`/extractions/${id}/rows`, { method: "POST", body: { field } }), onSuccess: refresh });
  const removeRow = useMutation({ mutationFn: ({ field, index }: { field: string; index: number }) => api(`/extractions/${id}/rows/${field}/${index}`, { method: "DELETE" }), onSuccess: refresh });
  const remove = useMutation({
    mutationFn: () => api(`/extractions/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["extractions"] });
      navigate("/extractions");
    },
  });

  const r = result.data;
  const fields = useMemo(() => (r?.fields ?? []).filter((c) => !onlyReview || c.review), [r, onlyReview]);
  const openSource = (cell: ExtractedCell) =>
    cell.source && ext.data && navigate(`/documents/${ext.data.document_id}?page=${cell.source.page}`, { state: { highlights: cell.source.bboxes } });

  const valueCell = (cell: ExtractedCell) =>
    editing === cell.path ? (
      <ValueEditor
        cell={cell}
        busy={save.isPending}
        error={editError}
        onSave={(value) => save.mutate({ path: cell.path, value })}
        onCancel={() => {
          setEditing(null);
          setEditError(undefined);
        }}
      />
    ) : (
      <div className="group flex items-start gap-2">
        <button
          type="button"
          onClick={() => {
            setEditing(cell.path);
            setEditError(undefined);
          }}
          className="min-w-0 flex-1 rounded px-1 text-start hover:bg-slate-100 dark:hover:bg-slate-800"
          title={t("ex.edit")}
          data-testid={`ex-value-${cell.path}`}
          dir="auto"
        >
          {shown(cell, lang) ?? <span className="text-slate-400">—</span>}
        </button>
        {cell.corrected && (
          <button type="button" onClick={() => revert.mutate(cell.path)} className="shrink-0 text-[11px] text-slate-500 underline" title={t("ex.revertHint", { v: String(cell.model_value ?? "—") })}>
            {t("ex.revert")}
          </button>
        )}
      </div>
    );

  const sourceCell = (cell: ExtractedCell) =>
    cell.source ? (
      <button type="button" onClick={() => openSource(cell)} className="text-xs text-brand-700 hover:underline dark:text-brand-400">
        {t("ex.page", { n: String(cell.source.page) })}
      </button>
    ) : (
      <span className="text-xs text-slate-400">—</span>
    );

  if (ext.isError) return <Alert>{t("common.error")}</Alert>;
  const e = ext.data;
  if (!e) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Link to="/extractions" className="text-sm text-slate-500" aria-label={t("ex.title")}>
          ←
        </Link>
        <h1 className="text-xl font-semibold">
          <bdi>{e.document_name}</bdi>
          {r && <span className="ms-2 text-base font-normal text-slate-500">· {r.template.title}</span>}
        </h1>
        {done && (
          <div className="ms-auto flex flex-wrap gap-1">
            {(["json", "csv", "xlsx"] as const).map((f) => (
              <Button key={f} variant="secondary" onClick={() => downloadFile(`/extractions/${id}/export?format=${f}`, `extraction-${e.schema_name}.${f}`)}>
                {t(`ex.export.${f}` as MessageKey)}
              </Button>
            ))}
            <Button variant="dangerGhost" onClick={() => window.confirm(t("ex.confirmDelete")) && remove.mutate()}>
              {t("ex.delete")}
            </Button>
          </div>
        )}
      </div>

      {!done ? (
        e.status === "failed" ? (
          <Alert>{e.error ?? t("ex.failed")}</Alert>
        ) : (
          <p className="text-sm text-slate-500" role="status">
            {t("ex.working")}
          </p>
        )
      ) : !r ? (
        <p className="text-sm text-slate-500">{t("common.loading")}</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm dark:border-slate-800 dark:bg-slate-900" data-testid="ex-summary">
            <span>{t("ex.filled", { n: String(r.counts.filled), m: String(r.counts.fields) })}</span>
            <span className={cx(r.counts.review > 0 && "font-medium text-amber-700 dark:text-amber-300")}>{t("ex.reviewN", { n: String(r.counts.review) })}</span>
            <span>{t("ex.correctionsN", { n: String(r.counts.corrected) })}</span>
            <label className="ms-auto flex items-center gap-1 text-xs">
              <input type="checkbox" checked={onlyReview} onChange={(ev) => setOnlyReview(ev.target.checked)} data-testid="ex-only-review" />
              {t("ex.onlyReview")}
            </label>
            <p className="basis-full text-[11px] text-slate-500">
              {e.stats.method === "llm" ? t("ex.methodLlm", { m: e.model_name ?? "" }) : t("ex.methodRules")}
              {e.stats.notes?.includes("llm_unavailable") && ` ${t("ex.llmDown")}`}
              {e.stats.notes?.includes("long_document") && ` ${t("ex.longDoc")}`} {t("ex.disclaimer")}
            </p>
          </div>

          {r.checks.some((c) => c.status === "failed") && (
            <div className="space-y-1" data-testid="ex-checks">
              {r.checks
                .filter((c) => c.status === "failed")
                .map((c) => (
                  <Alert key={c.name} kind="info">
                    ⚠ {c.message}
                  </Alert>
                ))}
            </div>
          )}

          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 dark:bg-slate-950">
                <tr>
                  <th className="w-1/4 px-4 py-2 text-start font-medium">{t("ex.field")}</th>
                  <th className="px-4 py-2 text-start font-medium">{t("ex.value")}</th>
                  <th className="w-44 px-4 py-2 text-start font-medium">{t("ex.status")}</th>
                  <th className="w-20 px-4 py-2 text-start font-medium">{t("ex.source")}</th>
                </tr>
              </thead>
              <tbody>
                {fields.map((cell) => (
                  <tr key={cell.path} className={cx("border-t border-slate-100 align-top dark:border-slate-800", cell.review && "bg-amber-50/60 dark:bg-amber-900/10")} data-testid="ex-field">
                    <td className="px-4 py-2 text-slate-600 dark:text-slate-300">
                      {cell.label}
                      {cell.important && <span className="text-red-500"> *</span>}
                    </td>
                    <td className="px-3 py-1.5">{valueCell(cell)}</td>
                    <td className="px-4 py-2">
                      <StatusBadge cell={cell} />
                    </td>
                    <td className="px-4 py-2">{sourceCell(cell)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {r.template.fields
            .filter((f) => f.kind === "array")
            .map((f) => {
              const rows = (r.rows[f.name] ?? []).filter((row) => !onlyReview || row.cells.some((c) => c.review));
              return (
                <section key={f.name} className="overflow-x-auto rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900" data-testid={`ex-table-${f.name}`}>
                  <div className="flex items-center justify-between px-4 py-2">
                    <h2 className="text-sm font-semibold">{f.label}</h2>
                    <Button variant="ghost" onClick={() => addRow.mutate(f.name)} loading={addRow.isPending}>
                      + {t("ex.addRow")}
                    </Button>
                  </div>
                  <table className="w-full text-sm">
                    <thead className="bg-slate-50 text-xs text-slate-500 dark:bg-slate-950">
                      <tr>
                        {f.items?.map((i) => (
                          <th key={i.name} className="px-3 py-2 text-start font-medium">
                            {i.label}
                          </th>
                        ))}
                        <th className="w-28 px-3 py-2 text-start font-medium">{t("ex.source")}</th>
                        <th className="w-10" />
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row) => (
                        <tr key={row.index} className={cx("border-t border-slate-100 align-top dark:border-slate-800", row.cells.some((c) => c.review) && "bg-amber-50/60 dark:bg-amber-900/10")} data-testid="ex-row">
                          {row.cells.map((cell) => (
                            <td key={cell.path} className="px-2 py-1.5">
                              {valueCell(cell)}
                              {(cell.review || cell.corrected) && (
                                <div className="mt-0.5 ps-1">
                                  <StatusBadge cell={cell} />
                                </div>
                              )}
                            </td>
                          ))}
                          <td className="px-3 py-2">{row.cells.find((c) => c.source) ? sourceCell(row.cells.find((c) => c.source)!) : <span className="text-xs text-slate-400">—</span>}</td>
                          <td className="px-2 py-1.5">
                            <button
                              type="button"
                              onClick={() => window.confirm(t("ex.confirmRemoveRow")) && removeRow.mutate({ field: f.name, index: row.index })}
                              className="text-slate-400 hover:text-red-600"
                              aria-label={t("ex.removeRow")}
                            >
                              ✕
                            </button>
                          </td>
                        </tr>
                      ))}
                      {rows.length === 0 && (
                        <tr>
                          <td colSpan={(f.items?.length ?? 0) + 2} className="px-4 py-3 text-xs text-slate-500">
                            {t("ex.noRows")}
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </section>
              );
            })}
        </>
      )}
    </div>
  );
}
