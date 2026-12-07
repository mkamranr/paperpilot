/**
 * PDF.js viewer. The PDF is fetched with the user's token (never via a public URL), pages are
 * rendered lazily as they scroll into view, and the worker is bundled locally (no CDN).
 * `scrollToPage` lets citations (Milestone 4) jump to a page.
 */
import { useEffect, useRef, useState } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { Button } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";

async function loadPdfJs() {
  const pdfjs = await import("pdfjs-dist");
  const worker = await import("pdfjs-dist/build/pdf.worker.min.mjs?url");
  pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
  return pdfjs;
}

export interface Highlight {
  page: number;
  bbox: number[]; // [left, top, right, bottom] in PDF points, top-left origin
}

function PdfPage({
  pdf,
  number,
  scale,
  highlights,
}: {
  pdf: PDFDocumentProxy;
  number: number;
  scale: number;
  highlights: Highlight[];
}) {
  const holder = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [visible, setVisible] = useState(false);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    pdf.getPage(number).then((page) => {
      if (cancelled) return;
      const vp = page.getViewport({ scale });
      setSize({ w: vp.width, h: vp.height });
    });
    return () => {
      cancelled = true;
    };
  }, [pdf, number, scale]);

  useEffect(() => {
    const el = holder.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => e.isIntersecting && setVisible(true), { rootMargin: "400px" });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (!visible || !canvas.current) return;
    let task: { cancel: () => void; promise: Promise<void> } | null = null;
    let cancelled = false;
    pdf.getPage(number).then((page) => {
      if (cancelled || !canvas.current) return;
      const ratio = window.devicePixelRatio || 1;
      const vp = page.getViewport({ scale: scale * ratio });
      const c = canvas.current;
      c.width = vp.width;
      c.height = vp.height;
      task = page.render({ canvas: c, viewport: vp });
      task.promise.catch(() => undefined); // cancelled renders reject; that's expected
    });
    return () => {
      cancelled = true;
      task?.cancel();
    };
  }, [pdf, number, scale, visible]);

  return (
    <div
      ref={holder}
      data-page={number}
      className="relative mx-auto mb-4 bg-white shadow-sm ring-1 ring-slate-200 dark:ring-slate-700"
      style={size ? { width: size.w, height: size.h } : { width: 600, height: 800 }}
    >
      <canvas ref={canvas} className="block h-full w-full" aria-label={`Page ${number}`} />
      {highlights.map((h, i) => (
        <div
          key={i}
          data-testid="pdf-highlight"
          className="pointer-events-none absolute rounded-sm bg-amber-300/35 ring-2 ring-amber-400"
          style={{
            left: h.bbox[0] * scale - 2,
            top: h.bbox[1] * scale - 2,
            width: (h.bbox[2] - h.bbox[0]) * scale + 4,
            height: (h.bbox[3] - h.bbox[1]) * scale + 4,
          }}
        />
      ))}
    </div>
  );
}

export function PdfViewer({
  blob,
  scrollToPage,
  onPageChange,
  highlights = [],
  jumpKey,
}: {
  blob: Blob;
  scrollToPage?: number;
  onPageChange?: (n: number) => void;
  highlights?: Highlight[];
  jumpKey?: number; // changes on every citation click so the same page can be re-targeted
}) {
  const { t } = usePrefs();
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [error, setError] = useState(false);
  const [scale, setScale] = useState(1.2);
  const [current, setCurrent] = useState(1);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let task: { destroy: () => Promise<void> } | null = null;
    let cancelled = false;
    (async () => {
      try {
        const pdfjs = await loadPdfJs();
        const data = new Uint8Array(await blob.arrayBuffer());
        const loading = pdfjs.getDocument({ data, enableXfa: false });
        task = loading;
        const doc = await loading.promise;
        if (!cancelled) setPdf(doc);
      } catch {
        if (!cancelled) setError(true);
      }
    })();
    return () => {
      cancelled = true;
      task?.destroy();
    };
  }, [blob]);

  // Track which page is in view.
  useEffect(() => {
    const root = scroller.current;
    if (!root || !pdf) return;
    const io = new IntersectionObserver(
      (entries) => {
        const top = entries.filter((e) => e.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
        if (top) {
          const n = Number((top.target as HTMLElement).dataset.page);
          setCurrent(n);
          onPageChange?.(n);
        }
      },
      { root, threshold: [0.25, 0.5, 0.75] },
    );
    root.querySelectorAll("[data-page]").forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [pdf, scale, onPageChange]);

  const goTo = (n: number) => {
    scroller.current?.querySelector(`[data-page="${n}"]`)?.scrollIntoView({ block: "start" });
  };

  useEffect(() => {
    if (pdf && scrollToPage) goTo(scrollToPage);
  }, [pdf, scrollToPage, jumpKey]);

  if (error) return <p className="p-6 text-sm text-red-600">{t("common.error")}</p>;
  if (!pdf) return <p className="p-6 text-sm text-slate-500">{t("common.loading")}</p>;

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b border-slate-200 bg-white px-3 py-2 text-sm dark:border-slate-800 dark:bg-slate-900">
        <label className="flex items-center gap-2">
          <input
            type="number"
            min={1}
            max={pdf.numPages}
            value={current}
            aria-label="Page"
            onChange={(e) => {
              const n = Math.min(Math.max(1, Number(e.target.value) || 1), pdf.numPages);
              setCurrent(n);
              goTo(n);
            }}
            className="w-16 rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-700"
          />
          <span className="text-slate-500">{t("docs.of", { n: String(pdf.numPages) })}</span>
        </label>
        <div className="ms-auto flex items-center gap-1">
          <Button variant="ghost" aria-label={t("docs.zoomOut")} onClick={() => setScale((s) => Math.max(0.5, s - 0.2))}>
            −
          </Button>
          <span className="w-12 text-center tabular-nums">{Math.round(scale * 100)}%</span>
          <Button variant="ghost" aria-label={t("docs.zoomIn")} onClick={() => setScale((s) => Math.min(3, s + 0.2))}>
            +
          </Button>
        </div>
      </div>
      {/* PDFs keep their own layout direction regardless of UI language. */}
      <div ref={scroller} dir="ltr" className="flex-1 overflow-auto bg-slate-100 p-4 dark:bg-slate-950" data-testid="pdf-scroller">
        {Array.from({ length: pdf.numPages }, (_, i) => (
          <PdfPage
            key={i + 1}
            pdf={pdf}
            number={i + 1}
            scale={scale}
            highlights={highlights.filter((h) => h.page === i + 1)}
          />
        ))}
      </div>
    </div>
  );
}
