/**
 * Renders a validated answer: each sentence with its citation chips, unsupported sentences
 * visibly marked, general explanations set apart, and a source list with page links.
 * Shared by chat answers and summaries.
 */
import { Fragment } from "react";
import { cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { Citation, Segment } from "@/types/api";

export type OpenCitation = (c: Citation) => void;

function Chip({ c, onOpen }: { c: Citation; onOpen: OpenCitation }) {
  const { t } = usePrefs();
  return (
    <button
      type="button"
      onClick={() => onOpen(c)}
      title={`${c.filename} · ${t("chat.page", { n: String(c.page_start) })}\n${c.quote}`}
      className={cx(
        "mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded px-1 align-text-top text-[11px] font-semibold",
        c.low_ocr_confidence
          ? "bg-amber-100 text-amber-900 hover:bg-amber-200 dark:bg-amber-900/50 dark:text-amber-100"
          : "bg-brand-100 text-brand-800 hover:bg-brand-500 hover:text-white dark:bg-brand-800/40 dark:text-brand-100",
      )}
      data-testid="citation-chip"
    >
      {c.number}
    </button>
  );
}

export function AnswerView({
  segments,
  citations,
  onOpen,
}: {
  segments: Segment[];
  citations: Citation[];
  onOpen: OpenCitation;
}) {
  const { t } = usePrefs();
  const byNumber = new Map(citations.map((c) => [c.number, c]));
  // Group segments into lines (bullets/paragraphs keep their structure).
  const lines: Segment[][] = [];
  segments.forEach((s, i) => (i === 0 || s.new_line ? lines.push([s]) : lines[lines.length - 1].push(s)));

  return (
    <div className="space-y-3">
      <div className="space-y-1.5 text-sm leading-relaxed">
        {lines.map((line, li) => (
          <p key={li} dir="auto">
            {line.map((s, si) => {
              const numbers = s.issues.some((i) => i.startsWith("numbers_not_in_source"));
              const lowOcr = s.issues.includes("low_ocr_confidence");
              return (
                <Fragment key={si}>
                  {si > 0 && " "}
                  <span
                    className={cx(
                      s.kind === "unsupported" && "text-slate-500 underline decoration-amber-500 decoration-dotted underline-offset-4",
                      s.kind === "general" && "italic text-slate-500",
                      s.kind === "structure" && s.text.startsWith("#") && "font-semibold",
                      numbers && "bg-amber-50 dark:bg-amber-900/30",
                    )}
                    title={
                      s.kind === "unsupported"
                        ? t("chat.unsupported")
                        : s.kind === "general"
                          ? t("chat.general")
                          : numbers
                            ? t("chat.numberCheck")
                            : lowOcr
                              ? t("chat.lowOcr")
                              : undefined
                    }
                    data-kind={s.kind}
                  >
                    {s.text.replace(/^#{1,6}\s+/, "")}
                  </span>
                  {s.citations.map((n) => {
                    const c = byNumber.get(n);
                    return c ? <Chip key={n} c={c} onOpen={onOpen} /> : null;
                  })}
                  {(numbers || s.kind === "unsupported") && (
                    <span className="ms-1 text-xs text-amber-600" aria-label={numbers ? t("chat.numberCheck") : t("chat.unsupported")}>
                      ⚠
                    </span>
                  )}
                </Fragment>
              );
            })}
          </p>
        ))}
      </div>
      {citations.length > 0 && (
        <div className="border-t border-slate-100 pt-2 dark:border-slate-800">
          <p className="mb-1 text-xs font-medium text-slate-500">{t("chat.sources")}</p>
          <ol className="space-y-1">
            {citations.map((c) => (
              <li key={c.number} className="flex gap-2 text-xs">
                <Chip c={c} onOpen={onOpen} />
                <button type="button" onClick={() => onOpen(c)} className="min-w-0 text-start hover:underline">
                  <span className="font-medium">
                    <bdi>{c.filename}</bdi> · {t("chat.page", { n: String(c.page_start) })}
                  </span>
                  <span className="block truncate text-slate-500" dir="auto">
                    {c.quote}
                  </span>
                </button>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}
