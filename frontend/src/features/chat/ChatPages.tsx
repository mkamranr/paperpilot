import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import { api } from "@/services/api";
import type { Citation, ConversationDetail, ConversationSummary, DocumentList } from "@/types/api";
import { dateFormatter } from "@/features/documents/format";
import { ChatPanel } from "./ChatPanel";

function NewConversation() {
  const { t } = usePrefs();
  const navigate = useNavigate();
  const [selected, setSelected] = useState<string[]>([]);
  const docs = useQuery({
    queryKey: ["documents", "", "READY"],
    queryFn: () => api<DocumentList>("/documents?status=READY&limit=200"),
  });
  const create = useMutation({
    mutationFn: () => api<ConversationSummary>("/conversations", { method: "POST", body: { document_ids: selected } }),
    onSuccess: (c) => navigate(`/chat/${c.id}`),
  });
  const toggle = (id: string) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  return (
    <Card title={t("chat.newConversation")}>
      <p className="mb-3 text-sm text-slate-500">{t("chat.selectDocs")}</p>
      {docs.data?.items.length === 0 && <p className="text-sm text-slate-500">{t("dash.emptyDocs")}</p>}
      <ul className="mb-4 max-h-64 space-y-1 overflow-auto">
        {docs.data?.items
          .filter((d) => d.chunk_count)
          .map((d) => (
            <li key={d.id}>
              <label className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-slate-50 dark:hover:bg-slate-800">
                <input type="checkbox" checked={selected.includes(d.id)} onChange={() => toggle(d.id)} />
                <bdi className="truncate">{d.filename}</bdi>
                <span className="ms-auto text-xs uppercase text-slate-400">{d.file_type}</span>
              </label>
            </li>
          ))}
      </ul>
      {create.isError && <Alert>{t("common.error")}</Alert>}
      <Button disabled={!selected.length} loading={create.isPending} onClick={() => create.mutate()}>
        {t("chat.start")}
      </Button>
    </Card>
  );
}

export function ChatHistoryPage() {
  const { t, lang } = usePrefs();
  const list = useQuery({ queryKey: ["conversations"], queryFn: () => api<ConversationSummary[]>("/conversations") });
  const fmt = dateFormatter(lang);
  return (
    <div className="mx-auto grid max-w-5xl gap-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight">{t("nav.chat")}</h1>
        {list.data?.length === 0 && <p className="text-sm text-slate-500">{t("chat.noConversations")}</p>}
        <ul className="space-y-2">
          {list.data?.map((c) => (
            <li key={c.id}>
              <Link
                to={`/chat/${c.id}`}
                className="block rounded-xl border border-slate-200 bg-white p-4 hover:border-brand-600 dark:border-slate-800 dark:bg-slate-900"
                data-testid="conversation-item"
              >
                <p className="font-medium" dir="auto">
                  {c.title}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {c.documents.map((d) => d.filename).join(" · ")} · {t("chat.questions", { n: String(c.question_count) })} ·{" "}
                  {fmt.format(new Date(c.updated_at))}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      </div>
      <NewConversation />
    </div>
  );
}

export function ConversationPage() {
  const { id = "" } = useParams();
  const { t } = usePrefs();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const conv = useQuery({ queryKey: ["conversation", id], queryFn: () => api<ConversationDetail>(`/conversations/${id}`) });
  const remove = useMutation({
    mutationFn: () => api(`/conversations/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["conversations"] });
      navigate("/chat");
    },
  });
  const open = (c: Citation) =>
    navigate(`/documents/${c.document_id}?page=${c.page_start}`, {
      state: { highlights: c.bboxes.map((b) => ({ page: b.page, bbox: b.bbox })) },
    });

  if (conv.isError) return <Alert>{t("common.error")}</Alert>;
  if (!conv.data) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;
  return (
    <div className="-m-4 flex h-[calc(100dvh-3.5rem)] flex-col sm:-m-8">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
        <Link to="/chat" className="text-sm text-slate-500" aria-label={t("chat.history")}>
          ←
        </Link>
        <h1 className="truncate font-semibold" dir="auto">
          {conv.data.title}
        </h1>
        <div className="flex flex-wrap gap-1">
          {conv.data.documents.map((d) => (
            <Link key={d.id} to={`/documents/${d.id}`} className={cx("rounded-full bg-slate-100 px-2 py-0.5 text-xs hover:bg-brand-50 dark:bg-slate-800")}>
              <bdi>{d.filename}</bdi>
            </Link>
          ))}
        </div>
        <Button
          variant="dangerGhost"
          className="ms-auto"
          onClick={() => window.confirm(t("chat.confirmDelete")) && remove.mutate()}
        >
          {t("chat.delete")}
        </Button>
      </div>
      <div className="mx-auto min-h-0 w-full max-w-3xl flex-1">
        <ChatPanel conversationId={id} documentIds={conv.data.documents.map((d) => d.id)} onOpenCitation={open} />
      </div>
    </div>
  );
}
