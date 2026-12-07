import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, cx } from "@/components/ui";
import type { MessageKey } from "@/i18n/messages";
import { usePrefs } from "@/i18n/I18nProvider";
import { ApiError, api, apiBlob } from "@/services/api";
import { IN_PROGRESS, type Citation, type DocPage, type DocumentItem } from "@/types/api";
import { ChatPanel } from "@/features/chat/ChatPanel";
import { SummaryPanel } from "@/features/chat/SummaryPanel";
import { PdfViewer, type Highlight } from "./PdfViewer";
import { StatusBadge } from "./StatusBadge";
import { downloadDocument } from "./DocumentsPage";
import { dateFormatter, formatBytes } from "./format";

function Preview({ doc, page, highlights, jumpKey }: { doc: DocumentItem; page?: number; highlights: Highlight[]; jumpKey: number }) {
  const { t } = usePrefs();
  const previewable = doc.file_type === "pdf" || doc.file_type === "png" || doc.file_type === "jpeg";
  const blob = useQuery({
    queryKey: ["document-blob", doc.id],
    queryFn: () => apiBlob(`/documents/${doc.id}/download?disposition=inline`),
    enabled: previewable,
    staleTime: Infinity,
  });
  const [imgUrl, setImgUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!blob.data || doc.file_type === "pdf") return;
    const url = URL.createObjectURL(blob.data);
    setImgUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [blob.data, doc.file_type]);

  if (!previewable) return <p className="p-6 text-sm text-slate-500">{t("docs.noPreview")}</p>;
  if (blob.isError) return <div className="p-6"><Alert>{t("common.error")}</Alert></div>;
  if (!blob.data) return <p className="p-6 text-sm text-slate-500">{t("common.loading")}</p>;
  if (doc.file_type === "pdf")
    return <PdfViewer blob={blob.data} scrollToPage={page} highlights={highlights} jumpKey={jumpKey} />;
  return (
    <div className="flex h-full items-start justify-center overflow-auto bg-slate-100 p-4 dark:bg-slate-950">
      {imgUrl && <img src={imgUrl} alt={doc.filename} className="max-w-full shadow-sm" />}
    </div>
  );
}

type Tab = "ask" | "summary" | "text" | "details";

function SidePanel({ doc, onOpenCitation }: { doc: DocumentItem; onOpenCitation: (c: Citation) => void }) {
  const { t, lang } = usePrefs();
  const ready = doc.status === "READY" && !!doc.chunk_count;
  const [params] = useSearchParams();
  const asked = params.get("tab") as Tab | null;
  const [tab, setTab] = useState<Tab>(asked && ["ask", "summary", "text", "details"].includes(asked) ? asked : ready ? "ask" : "text");
  const pages = useQuery({
    queryKey: ["document-pages", doc.id, doc.status],
    queryFn: () => api<DocPage[]>(`/documents/${doc.id}/pages`),
    enabled: doc.status === "READY",
  });
  const fmt = dateFormatter(lang);
  const needOcr = pages.data?.filter((p) => p.needs_ocr).length ?? 0;
  const ocrNote =
    doc.ocr_status === "failed" ? "docs.ocrFailed" : doc.ocr_status === "pending" ? "docs.ocrUnavailable" : null;
  const pct = (c: number | null) => (c === null ? "—" : `${Math.round(c * 100)}%`);
  const rows: [string, string][] = [
    [t("docs.type"), doc.file_type.toUpperCase()],
    [t("docs.size"), formatBytes(doc.file_size, lang)],
    [t("docs.pages"), doc.page_count?.toString() ?? "—"],
    [t("docs.language"), doc.language ?? "—"],
    [t("docs.uploaded"), fmt.format(new Date(doc.created_at))],
    [t("docs.processed"), doc.processed_at ? fmt.format(new Date(doc.processed_at)) : "—"],
    [t("docs.parser"), doc.parser ?? "—"],
    [t("docs.ocrEngine"), doc.ocr_engine ?? "—"],
    [t("docs.ocrConfidence"), pct(doc.ocr_confidence)],
    [t("docs.chunks"), doc.chunk_count?.toString() ?? "—"],
    [t("docs.indexed"), doc.indexed_at ? fmt.format(new Date(doc.indexed_at)) : "—"],
    [t("docs.checksum"), doc.checksum],
  ];

  return (
    <div className="flex h-full flex-col">
      <div role="tablist" className="flex border-b border-slate-200 dark:border-slate-800">
        {(["ask", "summary", "text", "details"] as const).map((k) => (
          <button
            key={k}
            role="tab"
            aria-selected={tab === k}
            onClick={() => setTab(k)}
            className={cx(
              "flex-1 px-3 py-2.5 text-sm",
              tab === k ? "border-b-2 border-brand-600 font-medium text-brand-800 dark:text-brand-100" : "text-slate-500",
            )}
          >
            {{ ask: t("chat.ask"), summary: t("summary.tab"), text: t("docs.text"), details: t("docs.details") }[k]}
          </button>
        ))}
      </div>
      {tab === "ask" ? (
        <div className="min-h-0 flex-1">
          {ready ? (
            <ChatPanel documentIds={[doc.id]} onOpenCitation={onOpenCitation} compact key={doc.id} />
          ) : (
            <p className="p-4 text-sm text-slate-500">{t("docs.processingNote")}</p>
          )}
        </div>
      ) : tab === "summary" ? (
        <div className="min-h-0 flex-1 overflow-auto">
          {ready ? (
            <SummaryPanel documentId={doc.id} onOpenCitation={onOpenCitation} />
          ) : (
            <p className="p-4 text-sm text-slate-500">{t("docs.processingNote")}</p>
          )}
        </div>
      ) : (
      <div className="flex-1 overflow-auto p-4">
        {tab === "details" ? (
          <div className="space-y-4">
            <dl className="space-y-3 text-sm">
              {rows.map(([k, v]) => (
                <div key={k}>
                  <dt className="text-xs text-slate-500">{k}</dt>
                  <dd className="break-all">{v}</dd>
                </div>
              ))}
            </dl>
            {doc.sensitive && Object.keys(doc.sensitive).length > 0 && (
              <Alert kind="info">
                <span data-testid="sensitive-note">
                  {t("docs.sensitive")}{" "}
                  {Object.entries(doc.sensitive)
                    .map(([k, v]) => `${t(`pii.${k}` as MessageKey)} ×${v.count} (${t("ex.page", { n: v.pages.join(", ") })})`)
                    .join(" · ")}
                </span>
              </Alert>
            )}
            {ready && (
              <Link to={`/extractions?document=${doc.id}`} className="inline-block text-sm text-brand-700 hover:underline dark:text-brand-400">
                {t("docs.extract")} →
              </Link>
            )}
          </div>
        ) : doc.status !== "READY" ? (
          <p className="text-sm text-slate-500">{t("docs.processingNote")}</p>
        ) : (
          <div className="space-y-4">
            {needOcr > 0 && <Alert kind="info">{t(ocrNote ?? "docs.ocrPending", { n: String(needOcr) })}</Alert>}
            {pages.data?.map((p) => (
              <section key={p.page_number} aria-label={t("docs.page", { n: String(p.page_number) })}>
                <h3 className="mb-1 text-xs font-semibold text-slate-500">
                  {doc.page_count && doc.page_count > 1 ? t("docs.page", { n: String(p.page_number) }) : null}
                </h3>
                {p.needs_ocr ? (
                  <p className="rounded bg-amber-50 px-2 py-1 text-xs text-amber-800 dark:bg-amber-900/30 dark:text-amber-200">
                    {t("docs.needsOcr")}
                  </p>
                ) : p.extracted_text ? (
                  <>
                    {p.ocr_used && (
                      <p
                        className={cx(
                          "mb-1 rounded px-2 py-1 text-xs",
                          p.low_confidence
                            ? "bg-amber-50 text-amber-800 dark:bg-amber-900/30 dark:text-amber-200"
                            : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
                        )}
                        data-testid="ocr-note"
                      >
                        {t("docs.ocrText", { c: pct(p.ocr_confidence) })}
                        {p.low_confidence && <> · {t("docs.ocrLow")}</>}
                      </p>
                    )}
                    <p
                      dir="auto"
                      className={cx(
                        "whitespace-pre-wrap text-sm leading-relaxed",
                        p.low_confidence && "decoration-amber-500 decoration-dotted underline-offset-4 [text-decoration-line:underline]",
                      )}
                    >
                      {p.extracted_text}
                    </p>
                  </>
                ) : (
                  <p className="text-xs text-slate-500">{t("docs.emptyPage")}</p>
                )}
              </section>
            ))}
          </div>
        )}
      </div>
      )}
    </div>
  );
}

export function DocumentPage() {
  const { id = "" } = useParams();
  const [search] = useSearchParams();
  const location = useLocation();
  const [target, setTarget] = useState<{ page?: number; highlights: Highlight[]; key: number }>(() => ({
    page: Number(search.get("page")) || undefined,
    highlights: ((location.state as { highlights?: Highlight[] } | null)?.highlights ?? []) as Highlight[],
    key: 0,
  }));
  // Opening a citation in another document navigates here with new params/state.
  useEffect(() => {
    setTarget((prev) => ({
      page: Number(search.get("page")) || undefined,
      highlights: ((location.state as { highlights?: Highlight[] } | null)?.highlights ?? []) as Highlight[],
      key: prev.key + 1,
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, location.key]);
  const openCitation = (c: Citation) => {
    const highlights = c.bboxes.map((b) => ({ page: b.page, bbox: b.bbox }));
    if (c.document_id === id) {
      setTarget((prev) => ({ page: highlights[0]?.page ?? c.page_start, highlights, key: prev.key + 1 }));
    } else {
      navigate(`/documents/${c.document_id}?page=${c.page_start}`, { state: { highlights } });
    }
  };
  const { t } = usePrefs();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [panel, setPanel] = useState(true);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");

  const doc = useQuery({
    queryKey: ["document", id],
    queryFn: () => api<DocumentItem>(`/documents/${id}`),
    refetchInterval: (q) => (q.state.data && IN_PROGRESS.includes(q.state.data.status) ? 2000 : false),
  });

  const rename = useMutation({
    mutationFn: (filename: string) => api<DocumentItem>(`/documents/${id}`, { method: "PATCH", body: { filename } }),
    onSuccess: (d) => {
      qc.setQueryData(["document", id], d);
      qc.invalidateQueries({ queryKey: ["documents"] });
      setEditing(false);
    },
  });
  const retry = useMutation({
    mutationFn: () => api<DocumentItem>(`/documents/${id}/retry`, { method: "POST" }),
    onSuccess: (d) => qc.setQueryData(["document", id], d),
  });
  const remove = useMutation({
    mutationFn: () => api(`/documents/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["documents"] });
      navigate("/documents");
    },
  });

  if (doc.isError) {
    const notFound = doc.error instanceof ApiError && doc.error.status === 404;
    return (
      <div className="mx-auto max-w-xl space-y-4">
        <Alert>{notFound ? doc.error.message : t("common.error")}</Alert>
        <Link to="/documents" className="text-sm text-brand-700">← {t("docs.back")}</Link>
      </div>
    );
  }
  if (!doc.data) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;
  const d = doc.data;
  const err = rename.error ?? retry.error ?? remove.error;

  return (
    <div className="-m-4 flex h-[calc(100dvh-3.5rem)] flex-col sm:-m-8">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
        <Link to="/documents" className="text-sm text-slate-500 hover:text-brand-700" aria-label={t("docs.back")}>
          ←
        </Link>
        {editing ? (
          <form
            className="flex items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              rename.mutate(name);
            }}
          >
            <input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              aria-label={t("docs.rename")}
              className="rounded border border-slate-300 bg-transparent px-2 py-1 text-sm dark:border-slate-700"
            />
            <Button type="submit" loading={rename.isPending}>{t("common.save")}</Button>
          </form>
        ) : (
          <h1
            className="max-w-md cursor-text truncate text-base font-semibold"
            dir="auto"
            title={t("docs.rename")}
            onDoubleClick={() => {
              setName(d.filename);
              setEditing(true);
            }}
          >
            {d.filename}
          </h1>
        )}
        <StatusBadge status={d.status} />
        <div className="ms-auto flex flex-wrap gap-1">
          {d.status === "FAILED" && <Button variant="secondary" onClick={() => retry.mutate()}>{t("docs.retry")}</Button>}
          <Button variant="ghost" onClick={() => { setName(d.filename); setEditing(true); }}>{t("docs.rename")}</Button>
          <Button variant="ghost" onClick={() => downloadDocument(d)}>{t("docs.download")}</Button>
          <Button
            variant="dangerGhost"
            onClick={() => window.confirm(t("docs.confirmDelete", { name: d.filename })) && remove.mutate()}
          >
            {t("docs.delete")}
          </Button>
          <Button variant="ghost" onClick={() => setPanel((p) => !p)} aria-expanded={panel}>
            {panel ? t("docs.hidePanel") : t("docs.showPanel")}
          </Button>
        </div>
      </div>
      {(err || (d.status === "FAILED" && d.processing_error)) && (
        <div className="px-4 pt-3">
          <Alert>{err instanceof ApiError ? err.message : d.processing_error}</Alert>
        </div>
      )}
      <div className="flex min-h-0 flex-1">
        <div className="min-w-0 flex-1">
          <Preview doc={d} page={target.page} highlights={target.highlights} jumpKey={target.key} />
        </div>
        {panel && (
          <aside className="hidden w-[26rem] shrink-0 flex-col border-s border-slate-200 bg-white md:block dark:border-slate-800 dark:bg-slate-900">
            <SidePanel doc={d} onOpenCitation={openCitation} />
          </aside>
        )}
      </div>
    </div>
  );
}
