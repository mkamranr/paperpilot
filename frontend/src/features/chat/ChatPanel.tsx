/**
 * Chat with one or more documents. Streams tokens as they arrive, then swaps in the validated
 * answer (citation chips, unsupported-sentence marks) from the server's `final` event.
 * If `conversationId` is absent, the conversation is created on the first question.
 */
import { useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, cx } from "@/components/ui";
import { usePrefs } from "@/i18n/I18nProvider";
import { ApiError, api, postSSE } from "@/services/api";
import type { ChatMsg, Citation, ConversationDetail, ConversationSummary } from "@/types/api";
import { AnswerView } from "./AnswerView";

interface Props {
  conversationId?: string;
  documentIds: string[];
  onConversation?: (id: string) => void;
  onOpenCitation: (c: Citation) => void;
  compact?: boolean;
}

function MessageActions({ m, isLast, onRegenerate }: { m: ChatMsg; isLast: boolean; onRegenerate: () => void }) {
  const { t } = usePrefs();
  const [copied, setCopied] = useState(false);
  const [rated, setRated] = useState<string | null>(null);
  const rate = async (rating: "helpful" | "not_helpful") => {
    await api(`/messages/${m.id}/feedback`, { method: "POST", body: { rating } });
    setRated(rating);
  };
  return (
    <div className="mt-1 flex gap-1 text-xs text-slate-500">
      <button
        className="rounded px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
        onClick={async () => {
          await navigator.clipboard?.writeText(m.content);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        }}
      >
        {copied ? t("chat.copied") : t("chat.copy")}
      </button>
      {isLast && (
        <button className="rounded px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800" onClick={onRegenerate}>
          {t("chat.regenerate")}
        </button>
      )}
      <button
        aria-pressed={rated === "helpful"}
        className={cx("rounded px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800", rated === "helpful" && "text-brand-700")}
        onClick={() => rate("helpful")}
        aria-label={t("chat.helpful")}
      >
        👍
      </button>
      <button
        aria-pressed={rated === "not_helpful"}
        className={cx("rounded px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800", rated === "not_helpful" && "text-red-600")}
        onClick={() => rate("not_helpful")}
        aria-label={t("chat.notHelpful")}
      >
        👎
      </button>
    </div>
  );
}

export function ChatPanel({ conversationId, documentIds, onConversation, onOpenCitation, compact }: Props) {
  const { t } = usePrefs();
  const qc = useQueryClient();
  const [convId, setConvId] = useState(conversationId);
  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState<{ question: string; text: string; phase: "search" | "write" } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => setConvId(conversationId), [conversationId]);

  const detail = useQuery({
    queryKey: ["conversation", convId],
    queryFn: () => api<ConversationDetail>(`/conversations/${convId}`),
    enabled: !!convId,
  });
  const messages = detail.data?.messages ?? [];

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages.length, streaming?.text]);

  async function run(path: string, body: unknown, question: string) {
    setError(null);
    setStreaming({ question, text: "", phase: "search" });
    abort.current = new AbortController();
    try {
      await postSSE(
        path,
        body,
        (event, data) => {
          if (event === "token") setStreaming((s) => s && { ...s, phase: "write", text: s.text + (data.text as string) });
          if (event === "error") setError(data.message as string);
        },
        abort.current.signal,
      );
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError")) {
        setError(e instanceof ApiError ? e.message : t("chat.failed"));
      }
    } finally {
      setStreaming(null);
      abort.current = null;
      await qc.invalidateQueries({ queryKey: ["conversation", convIdRef.current] });
      qc.invalidateQueries({ queryKey: ["conversations"] });
    }
  }
  const convIdRef = useRef(convId);
  convIdRef.current = convId;

  async function submit(e?: FormEvent) {
    e?.preventDefault();
    const question = draft.trim();
    if (!question || streaming) return;
    let id = convId;
    if (!id) {
      try {
        const conv = await api<ConversationSummary>("/conversations", { method: "POST", body: { document_ids: documentIds } });
        id = conv.id;
        convIdRef.current = id;
        setConvId(id);
        onConversation?.(id);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : t("common.error"));
        return;
      }
    }
    setDraft("");
    await run(`/conversations/${id}/messages`, { content: question }, question);
  }

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className={cx("flex-1 space-y-4 overflow-y-auto", compact ? "p-3" : "p-4")} data-testid="chat-log">
        {messages.length === 0 && !streaming && (
          <div className="space-y-2 py-6 text-center text-sm text-slate-500">
            <p>{t("chat.empty")}</p>
            <p className="text-xs">{t("chat.examples")}</p>
          </div>
        )}
        {messages.map((m) =>
          m.role === "user" ? (
            <div key={m.id} className="flex justify-end">
              <p dir="auto" className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-ee-sm bg-brand-700 px-3 py-2 text-sm text-white">
                {m.content}
              </p>
            </div>
          ) : (
            <div key={m.id} data-testid="assistant-message" data-status={m.status}>
              <div className="rounded-2xl rounded-es-sm border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900">
                {m.status === "complete" ? (
                  <AnswerView segments={m.segments} citations={m.citations} onOpen={onOpenCitation} />
                ) : m.status === "not_found" ? (
                  <div className="text-sm">
                    <span className="mb-1 inline-block rounded bg-slate-100 px-1.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                      {t("chat.notFound")}
                    </span>
                    <p dir="auto">{m.content}</p>
                  </div>
                ) : (
                  <p dir="auto" className="text-sm text-red-700 dark:text-red-400">
                    {m.status === "incomplete" ? t("chat.incomplete") : m.content || t("chat.failed")}
                  </p>
                )}
              </div>
              <MessageActions
                m={m}
                isLast={m.id === lastAssistant?.id && !streaming}
                onRegenerate={() =>
                  run(`/conversations/${convId}/messages/${m.id}/regenerate`, undefined, "")
                }
              />
            </div>
          ),
        )}
        {streaming && (
          <>
            {streaming.question && (
              <div className="flex justify-end">
                <p dir="auto" className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-ee-sm bg-brand-700 px-3 py-2 text-sm text-white">
                  {streaming.question}
                </p>
              </div>
            )}
            <div className="rounded-2xl rounded-es-sm border border-slate-200 bg-white px-3 py-2 text-sm dark:border-slate-800 dark:bg-slate-900" aria-live="polite">
              {streaming.text ? (
                <p dir="auto" className="whitespace-pre-wrap">
                  {/* Raw markers ([P1]) are replaced by validated citations when the answer completes. */}
                  {streaming.text.replace(/\s*[[【]P\d+(?:[,،\s]*P?\d+)*[\]】]/g, "")}
                  <span className="ms-0.5 inline-block h-4 w-1.5 animate-pulse bg-slate-400 align-text-bottom" />
                </p>
              ) : (
                <p className="text-slate-500">{streaming.phase === "search" ? t("chat.thinking") : t("chat.writing")}</p>
              )}
            </div>
          </>
        )}
        {error && <Alert>{error}</Alert>}
        <div ref={bottom} />
      </div>
      <form onSubmit={submit} className="border-t border-slate-200 p-3 dark:border-slate-800">
        <div className="flex items-end gap-2">
          <textarea
            dir="auto"
            rows={2}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKey}
            placeholder={documentIds.length > 1 ? t("chat.placeholderMulti") : t("chat.placeholder")}
            aria-label={t("chat.ask")}
            className="min-h-10 flex-1 resize-none rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
          {streaming ? (
            <Button type="button" variant="secondary" onClick={() => abort.current?.abort()}>
              {t("chat.stop")}
            </Button>
          ) : (
            <Button type="submit" disabled={!draft.trim()}>
              {t("chat.send")}
            </Button>
          )}
        </div>
        <p className="mt-1.5 text-[11px] text-slate-500">{t("chat.disclaimer")}</p>
      </form>
    </div>
  );
}
