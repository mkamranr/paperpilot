import { useRef, useState } from "react";
import type { DragEvent } from "react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Alert, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import { ApiError, uploadFiles } from "@/services/api";
import type { UploadErrorItem } from "@/types/api";

const ACCEPT = ".pdf,.docx,.txt,.md,.png,.jpg,.jpeg";
const MAX_MB = 100; // display only; the server enforces the configured limit

export function UploadZone() {
  const { t } = usePrefs();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [errors, setErrors] = useState<UploadErrorItem[]>([]);
  const [fatal, setFatal] = useState<string | null>(null);
  const [okCount, setOkCount] = useState(0);

  async function send(list: FileList | File[] | null) {
    const files = Array.from(list ?? []);
    if (!files.length) return;
    setErrors([]);
    setFatal(null);
    setOkCount(0);
    setProgress(0);
    try {
      const result = await uploadFiles(files, setProgress);
      setOkCount(result.documents.length);
      setErrors(result.errors);
    } catch (e) {
      // When every file is rejected the server answers with the first error.
      const err = e instanceof ApiError ? e : null;
      if (err?.details?.length && err.details.every((d) => "filename" in d)) {
        setErrors(err.details as unknown as UploadErrorItem[]);
      } else if (err && files.length === 1) {
        setErrors([{ filename: files[0].name, code: err.code, message: err.message, existing_document_id: null }]);
      } else {
        setFatal(err?.message ?? t("common.error"));
      }
    } finally {
      setProgress(null);
      if (input.current) input.current.value = "";
      qc.invalidateQueries({ queryKey: ["documents"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["my-usage"] });
    }
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    send(e.dataTransfer.files);
  };

  return (
    <div className="space-y-3">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={cx(
          "flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors",
          dragging ? "border-brand-600 bg-brand-50 dark:bg-brand-800/10" : "border-slate-300 bg-white dark:border-slate-700 dark:bg-slate-900",
        )}
      >
        <svg viewBox="0 0 24 24" className="mb-2 size-8 text-slate-400" fill="none" stroke="currentColor" strokeWidth={1.5} aria-hidden>
          <path d="M12 16V4m0 0l-4 4m4-4l4 4M4 16v3a1 1 0 001 1h14a1 1 0 001-1v-3" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        {progress !== null ? (
          <div className="w-full max-w-xs" role="status">
            <p className="mb-2 text-sm">{t("docs.uploading")}</p>
            <div className="h-2 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
              <div className="h-full bg-brand-600 transition-[width]" style={{ width: `${Math.round(progress * 100)}%` }} />
            </div>
          </div>
        ) : (
          <>
            <p className="text-sm">
              {t("docs.drop")}{" "}
              <button type="button" className="font-medium text-brand-700 underline dark:text-brand-500" onClick={() => input.current?.click()}>
                {t("docs.browse")}
              </button>
            </p>
            <p className="mt-1 text-xs text-slate-500">{t("docs.limits", { mb: String(MAX_MB) })}</p>
          </>
        )}
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          aria-label={t("docs.browse")}
          data-testid="file-input"
          onChange={(e) => send(e.target.files)}
        />
      </div>
      {okCount > 0 && <Alert kind="success">{t("docs.uploadedOk", { n: String(okCount) })}</Alert>}
      {fatal && <Alert>{fatal}</Alert>}
      {errors.map((e, i) => (
        <Alert key={i}>
          <span className="font-medium">{e.filename}:</span> {e.message}{" "}
          {e.existing_document_id && (
            <Link className="underline" to={`/documents/${e.existing_document_id}`}>
              {t("docs.openExisting")}
            </Link>
          )}
        </Alert>
      ))}
    </div>
  );
}
