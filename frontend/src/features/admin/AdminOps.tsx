import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { ApiError, api } from "@/services/api";
import type { QuotaStatus } from "@/types/api";

export const LIMITS = ["storage_mb", "documents", "pages_per_month", "ai_requests_per_day"] as const;
type Limit = (typeof LIMITS)[number];
type Limits = Partial<Record<Limit, number | null>>;

interface Overview {
  users: number;
  documents: Record<string, number>;
  storage_bytes: number;
  jobs: Record<string, number>;
  queues: Record<string, number>;
  malware_scanner: { name: string; healthy: boolean };
}

interface Org {
  id: string;
  name: string;
  plan: string;
  members: number;
}

interface AdminSettings {
  quota_defaults: Limits;
  quota_env_defaults: Limits;
  retention: { document_days: number | null; audit_log_days: number | null };
}

interface AuditEntry {
  id: string;
  action: string;
  actor_id: string | null;
  resource_type: string | null;
  resource_id: string | null;
  created_at: string;
  metadata?: Record<string, unknown>;
}

function bytes(n: number) {
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
}

function Stat({ label, value, warn }: { label: string; value: string | number; warn?: boolean }) {
  return (
    <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      <p className="text-xs text-slate-500">{label}</p>
      <p className={cx("text-xl font-semibold tabular-nums", warn && "text-amber-600")}>{value}</p>
    </div>
  );
}

export function OverviewCard() {
  const { t } = usePrefs();
  const ov = useQuery({ queryKey: ["admin-overview"], queryFn: () => api<Overview>("/admin/overview"), refetchInterval: 15000 });
  const orgs = useQuery({ queryKey: ["admin-orgs"], queryFn: () => api<Org[]>("/admin/organizations") });
  const o = ov.data;
  if (!o) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;
  const docs = Object.values(o.documents).reduce((a, b) => a + b, 0);
  const waiting = Object.values(o.queues).reduce((a, b) => a + b, 0);
  const failed = (o.jobs.dead ?? 0) + (o.jobs.failed ?? 0);
  return (
    <Card title={t("admin.overview")}>
      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6" data-testid="admin-overview">
        <Stat label={t("admin.users")} value={o.users} />
        <Stat label={t("dash.totalDocs")} value={docs} />
        <Stat label={t("admin.storage")} value={bytes(o.storage_bytes)} />
        <Stat label={t("admin.queued")} value={waiting} warn={waiting > 100} />
        <Stat label={t("admin.failedJobs")} value={failed} warn={failed > 0} />
        <Stat
          label={t("admin.scanner")}
          value={o.malware_scanner.name === "none" ? t("admin.off") : o.malware_scanner.healthy ? t("admin.ready") : t("admin.notReady")}
          warn={o.malware_scanner.name !== "none" && !o.malware_scanner.healthy}
        />
      </div>
      {Object.keys(o.queues).length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2 text-xs">
          {Object.entries(o.queues).map(([q, n]) => (
            <span key={q} className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">
              {q}: <b className="tabular-nums">{n}</b>
            </span>
          ))}
        </div>
      )}
      {orgs.data && orgs.data.length > 0 && (
        <div className="mt-4">
          <p className="mb-1 text-xs font-medium text-slate-500">{t("admin.organizations")}</p>
          <ul className="text-sm">
            {orgs.data.map((g) => (
              <li key={g.id}>
                {g.name} · {g.plan} · {t("admin.members", { n: String(g.members) })}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

function LimitInputs({ value, onChange, placeholders }: { value: Limits; onChange: (v: Limits) => void; placeholders?: Limits }) {
  const { t } = usePrefs();
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {LIMITS.map((k) => (
        <label key={k} className="block text-sm">
          <span className="mb-1 block text-xs text-slate-500">{t(`quota.${k}` as MessageKey)}</span>
          <input
            type="number"
            min={0}
            inputMode="numeric"
            value={value[k] ?? ""}
            placeholder={placeholders?.[k] != null ? String(placeholders[k]) : t("quota.unlimited")}
            onChange={(e) => onChange({ ...value, [k]: e.target.value === "" ? null : Math.max(0, Number(e.target.value)) })}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            data-testid={`limit-${k}`}
          />
        </label>
      ))}
    </div>
  );
}

export function SettingsCard() {
  const { t } = usePrefs();
  const qc = useQueryClient();
  const s = useQuery({ queryKey: ["admin-settings"], queryFn: () => api<AdminSettings>("/admin/settings") });
  const [quota, setQuota] = useState<Limits>({});
  const [docDays, setDocDays] = useState<string>("");
  const [auditDays, setAuditDays] = useState<string>("");
  const loaded = useRef(false);
  useEffect(() => {
    if (!s.data || loaded.current) return;
    loaded.current = true;
    setQuota(s.data.quota_defaults);
    setDocDays(s.data.retention.document_days ? String(s.data.retention.document_days) : "");
    setAuditDays(s.data.retention.audit_log_days ? String(s.data.retention.audit_log_days) : "");
  }, [s.data]);
  const save = useMutation({
    mutationFn: () =>
      api<AdminSettings>("/admin/settings", {
        method: "PUT",
        body: {
          quota_defaults: Object.fromEntries(LIMITS.map((k) => [k, quota[k] ?? 0])),
          retention: { document_days: docDays ? Number(docDays) : null, audit_log_days: auditDays ? Number(auditDays) : null },
        },
      }),
    onSuccess: (d) => qc.setQueryData(["admin-settings"], d),
  });
  const cls = "w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 dark:border-slate-700 dark:bg-slate-900";
  return (
    <Card title={t("admin.settings")}>
      <div className="space-y-5">
        <section>
          <h3 className="mb-1 text-sm font-semibold">{t("admin.quotaDefaults")}</h3>
          <p className="mb-3 text-xs text-slate-500">{t("admin.quotaHint")}</p>
          <LimitInputs value={quota} onChange={setQuota} />
        </section>
        <section>
          <h3 className="mb-1 text-sm font-semibold">{t("admin.retention")}</h3>
          <p className="mb-3 text-xs text-slate-500">{t("admin.retentionHint")}</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-sm">
              <span className="mb-1 block text-xs text-slate-500">{t("admin.docRetention")}</span>
              <input type="number" min={1} value={docDays} placeholder={t("admin.keepForever")} onChange={(e) => setDocDays(e.target.value)} className={cls} data-testid="retention-docs" />
            </label>
            <label className="block text-sm">
              <span className="mb-1 block text-xs text-slate-500">{t("admin.auditRetention")}</span>
              <input type="number" min={30} value={auditDays} placeholder={t("admin.keepForever")} onChange={(e) => setAuditDays(e.target.value)} className={cls} />
            </label>
          </div>
        </section>
        {save.isError && <Alert>{save.error instanceof ApiError ? save.error.message : t("common.error")}</Alert>}
        {save.isSuccess && <Alert kind="success">{t("common.saved")}</Alert>}
        <Button loading={save.isPending} onClick={() => save.mutate()} data-testid="save-settings">
          {t("common.save")}
        </Button>
      </div>
    </Card>
  );
}

export function QuotaEditor({ userId, onClose }: { userId: string; onClose: () => void }) {
  const { t } = usePrefs();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["admin-quota", userId], queryFn: () => api<{ override: Limits; status: QuotaStatus }>(`/admin/users/${userId}/quota`) });
  const [limits, setLimits] = useState<Limits>({});
  const loaded = useRef(false);
  useEffect(() => {
    // Load the saved override once; later refetches (e.g. on window focus) must not wipe edits.
    if (q.data && !loaded.current) {
      loaded.current = true;
      setLimits(q.data.override);
    }
  }, [q.data]);
  const save = useMutation({
    mutationFn: () =>
      api(`/admin/users/${userId}/quota`, {
        method: "PUT",
        body: Object.fromEntries(Object.entries(limits).filter(([, v]) => v !== undefined)),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin-quota", userId] }),
  });
  const reset = useMutation({
    mutationFn: () => api(`/admin/users/${userId}/quota`, { method: "DELETE" }),
    onSuccess: () => {
      setLimits({});
      qc.invalidateQueries({ queryKey: ["admin-quota", userId] });
    },
  });
  const st = q.data?.status;
  if (!q.data) return <p className="p-4 text-sm text-slate-500">{t("common.loading")}</p>;
  return (
    <div className="space-y-3 rounded-lg bg-slate-50 p-4 dark:bg-slate-800/40" data-testid="quota-editor">
      {st && <UsageMeters quotas={st} />}
      <p className="text-xs text-slate-500">{t("admin.overrideHint")}</p>
      <LimitInputs value={limits} onChange={setLimits} placeholders={Object.fromEntries(LIMITS.map((k) => [k, st?.[k].limit ?? null]))} />
      {save.isError && <Alert>{save.error instanceof ApiError ? save.error.message : t("common.error")}</Alert>}
      <div className="flex gap-2">
        <Button loading={save.isPending} onClick={() => save.mutate()}>
          {t("common.save")}
        </Button>
        <Button variant="secondary" loading={reset.isPending} onClick={() => reset.mutate()}>
          {t("admin.useDefaults")}
        </Button>
        <Button variant="ghost" onClick={onClose}>
          {t("common.cancel")}
        </Button>
      </div>
    </div>
  );
}

export function UsageMeters({ quotas }: { quotas: QuotaStatus }) {
  const { t, lang } = usePrefs();
  const nf = new Intl.NumberFormat(lang === "ar" ? "ar-AE" : "en-GB", { maximumFractionDigits: 1 });
  return (
    <div className="grid gap-3 sm:grid-cols-2" data-testid="usage-meters">
      {LIMITS.map((k) => {
        const { used, limit } = quotas[k];
        const pct = limit ? Math.min(100, (used / limit) * 100) : 0;
        return (
          <div key={k}>
            <div className="flex justify-between text-xs">
              <span className="text-slate-600 dark:text-slate-300">{t(`quota.${k}` as MessageKey)}</span>
              <span className="tabular-nums text-slate-500">
                {nf.format(used)} / {limit ? nf.format(limit) : "∞"}
              </span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100} aria-label={t(`quota.${k}` as MessageKey)}>
              <div className={cx("h-full rounded-full", pct >= 90 ? "bg-red-500" : pct >= 75 ? "bg-amber-500" : "bg-brand-600")} style={{ width: `${pct}%` }} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function AuditCard() {
  const { t, lang } = usePrefs();
  const [filter, setFilter] = useState("");
  const logs = useQuery({ queryKey: ["admin-audit"], queryFn: () => api<AuditEntry[]>("/admin/audit-logs?limit=300") });
  const fmt = new Intl.DateTimeFormat(lang === "ar" ? "ar-AE" : "en-GB", { dateStyle: "medium", timeStyle: "medium" });
  const rows = (logs.data ?? []).filter((e) => !filter || e.action.includes(filter) || (e.resource_type ?? "").includes(filter));
  return (
    <Card title={t("admin.audit")}>
      <input
        type="search"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        placeholder={t("admin.auditFilter")}
        aria-label={t("admin.auditFilter")}
        className="mb-3 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
      />
      <div className="max-h-[32rem] overflow-auto">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-white text-slate-500 dark:bg-slate-900">
            <tr>
              <th className="py-1.5 text-start font-medium">{t("admin.when")}</th>
              <th className="py-1.5 text-start font-medium">{t("admin.action")}</th>
              <th className="py-1.5 text-start font-medium">{t("admin.resource")}</th>
              <th className="py-1.5 text-start font-medium">{t("admin.actor")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800" data-testid="audit-rows">
            {rows.map((e) => (
              <tr key={e.id}>
                <td className="whitespace-nowrap py-1.5 pe-3 text-slate-500">{fmt.format(new Date(e.created_at))}</td>
                <td className="py-1.5 pe-3">
                  <code>{e.action}</code>
                </td>
                <td className="py-1.5 pe-3 text-slate-500">
                  {e.resource_type ?? ""} {e.resource_id ? e.resource_id.slice(0, 8) : ""}
                </td>
                <td className="py-1.5 font-mono text-slate-500">{e.actor_id ? e.actor_id.slice(0, 8) : "system"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
