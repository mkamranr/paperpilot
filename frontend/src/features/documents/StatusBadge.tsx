import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { IN_PROGRESS, type DocumentStatus } from "@/types/api";
import { cx } from "@/components/ui";
import { statusTone } from "./format";

export function StatusBadge({ status }: { status: DocumentStatus }) {
  const { t } = usePrefs();
  const busy = IN_PROGRESS.includes(status);
  return (
    <span className={cx("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium", statusTone(status))}>
      {busy && <span className="size-1.5 animate-pulse rounded-full bg-current" aria-hidden />}
      {t(`status.${status}` as MessageKey)}
    </span>
  );
}
