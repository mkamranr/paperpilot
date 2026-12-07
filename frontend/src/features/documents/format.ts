import type { DocumentStatus } from "@/types/api";

export function formatBytes(n: number, lang: string): string {
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  const num = new Intl.NumberFormat(lang === "ar" ? "ar-AE" : "en-GB", { maximumFractionDigits: i ? 1 : 0 }).format(v);
  return `${num} ${units[i]}`;
}

export function dateFormatter(lang: string) {
  return new Intl.DateTimeFormat(lang === "ar" ? "ar-AE" : "en-GB", { dateStyle: "medium", timeStyle: "short" });
}

export function statusTone(s: DocumentStatus): string {
  switch (s) {
    case "READY":
      return "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200";
    case "FAILED":
      return "bg-red-100 text-red-800 dark:bg-red-900/60 dark:text-red-200";
    case "DELETING":
    case "DELETED":
      return "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400";
    default:
      return "bg-amber-100 text-amber-800 dark:bg-amber-900/50 dark:text-amber-200";
  }
}
