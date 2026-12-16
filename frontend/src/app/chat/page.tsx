"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Send, Search, Sparkles, DatabaseZap, AlertTriangle, ExternalLink } from "lucide-react";
import {
  apiFetch,
  ChatMessageItem,
  ChatResponse,
  CitationItem,
  DocumentRecord,
  SearchHit,
  SearchResponse,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { EvidenceViewer } from "@/components/EvidenceViewer";

export default function ChatAndSearchPage() {
  const { token, activeFirm, activeWorkspace, workspaceSwitchTick } = useAuth();
  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const [selectedDocId, setSelectedDocId] = useState<string>("");
  const [mode, setMode] = useState<"chat" | "search">("chat");
  const [bypassCache, setBypassCache] = useState(false);

  const [query, setQuery] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [searchResults, setSearchResults] = useState<SearchResponse | null>(null);
  const [selectedCitation, setSelectedCitation] = useState<CitationItem | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // CLIENT SWITCHING SAFETY: Reset chat session, messages, search results, and citation preview immediately!
  useEffect(() => {
    setSessionId(null);
    setMessages([]);
    setSearchResults(null);
    setSelectedCitation(null);
    setSelectedDocId("");
    setError(null);
  }, [activeWorkspace?.id, workspaceSwitchTick]);

  const loadWorkspaceDocs = useCallback(async () => {
    if (!token || !activeWorkspace) {
      setDocs([]);
      return;
    }
    try {
      const list = await apiFetch<DocumentRecord[]>(`/clients/${activeWorkspace.id}/documents`, token);
      setDocs(list);
    } catch {
      setDocs([]);
    }
  }, [token, activeWorkspace]);

  useEffect(() => {
    void loadWorkspaceDocs();
  }, [loadWorkspaceDocs]);

  const readyDocs = docs.filter((d) => d.status === "READY");
  const pendingDocs = docs.filter((d) => d.status === "QUEUED" || d.status === "PROCESSING");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim() || !token || !activeWorkspace) return;
    setError(null);
    setSubmitting(true);
    try {
      if (mode === "chat") {
        const res = await apiFetch<ChatResponse>(`/clients/${activeWorkspace.id}/chat`, token, {
          method: "POST",
          body: JSON.stringify({
            query: query.trim(),
            session_id: sessionId,
            document_id: selectedDocId || null,
            bypass_cache: bypassCache,
          }),
        });
        setSessionId(res.session_id);
        setMessages(res.messages);
        if (res.citations.length > 0) {
          setSelectedCitation(res.citations[0]);
        }
        setQuery("");
      } else {
        const res = await apiFetch<SearchResponse>(`/clients/${activeWorkspace.id}/search`, token, {
          method: "POST",
          body: JSON.stringify({
            query: query.trim(),
            document_id: selectedDocId || null,
            top_k: 8,
            bypass_cache: bypassCache,
          }),
        });
        setSearchResults(res);
        if (res.results.length > 0) {
          const top = res.results[0];
          setSelectedCitation({
            id: top.chunk_id,
            document_id: top.document_id,
            document_name: top.document_name,
            chunk_id: top.chunk_id,
            page_number: top.page_number,
            section_title: top.section_title,
            snippet: top.snippet,
            surrounding_context: top.surrounding_context,
            bbox: top.bbox,
            score: top.score,
          });
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Query failed");
    } finally {
      setSubmitting(false);
    }
  };

  if (!activeWorkspace || !token) {
    return (
      <div className="bg-amber-50 border border-amber-200 rounded-lg p-5 text-sm text-amber-900">
        Please select an assigned client workspace to search or chat with documents.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">
            Evidence-Backed Chat &amp; Search — {activeWorkspace.name}
          </h1>
          <p className="text-xs text-slate-600">
            Firm: <strong>{activeFirm?.firm_name}</strong> &middot; Searching{" "}
            <strong>{readyDocs.length} READY</strong> document(s)
            {pendingDocs.length > 0 && (
              <span className="ml-2 text-amber-700 font-medium">
                ({pendingDocs.length} still processing — excluded until READY)
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="inline-flex rounded-lg border border-slate-300 bg-white overflow-hidden">
            <button
              type="button"
              onClick={() => setMode("chat")}
              className={`px-3 py-1.5 font-medium flex items-center gap-1 ${
                mode === "chat" ? "bg-slatebrand-900 text-white" : "text-slate-700 hover:bg-slate-50"
              }`}
            >
              <Sparkles className="w-3.5 h-3.5" /> Chat QA
            </button>
            <button
              type="button"
              onClick={() => setMode("search")}
              className={`px-3 py-1.5 font-medium flex items-center gap-1 ${
                mode === "search" ? "bg-slatebrand-900 text-white" : "text-slate-700 hover:bg-slate-50"
              }`}
            >
              <Search className="w-3.5 h-3.5" /> Hybrid Search
            </button>
          </div>

          <select
            aria-label="Document Scope Filter"
            value={selectedDocId}
            onChange={(e) => setSelectedDocId(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs max-w-[230px]"
          >
            <option value="">All READY documents ({readyDocs.length})</option>
            {readyDocs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.original_filename}
              </option>
            ))}
          </select>

          <label className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white cursor-pointer">
            <input
              type="checkbox"
              checked={bypassCache}
              onChange={(e) => setBypassCache(e.target.checked)}
            />
            <span>Bypass Cache</span>
          </label>
        </div>
      </div>

      {error && (
        <div className="bg-rose-50 border border-rose-200 text-rose-800 text-xs rounded-lg p-3 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* Left: Chat / Search Results */}
        <div className="lg:col-span-7 bg-white border border-slate-200 rounded-xl shadow-sm flex flex-col min-h-[520px]">
          <div className="flex-1 p-4 space-y-4 overflow-y-auto max-h-[600px]">
            {mode === "chat" ? (
              messages.length === 0 ? (
                <div className="text-xs text-slate-500 space-y-3 py-6">
                  <p className="font-medium text-slate-700">
                    Ask a question about {activeWorkspace.name}&apos;s indexed documents:
                  </p>
                  <ul className="list-disc pl-5 space-y-1">
                    <li>Answers are strictly grounded in READY documents inside this client workspace.</li>
                    <li>Supplier/distributor, manufacturer, buyer, and GST registrant roles are separated explicitly.</li>
                    <li>Unsupported questions return &ldquo;Not found in the indexed documents.&rdquo;</li>
                    <li>Click any citation card to highlight the exact page &amp; region in the Evidence Viewer.</li>
                  </ul>
                </div>
              ) : (
                messages.map((m) => (
                  <div
                    key={m.id}
                    className={`rounded-lg p-3.5 text-xs space-y-2.5 ${
                      m.role === "user"
                        ? "bg-sky-50 border border-sky-200 ml-8 text-slate-900"
                        : "bg-slate-50 border border-slate-200 mr-4 text-slate-800"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold uppercase tracking-wide text-[10px] text-slate-500">
                        {m.role === "user" ? "Accountant Query" : "Practice Desk Grounded Answer"}
                      </span>
                      {m.role === "assistant" && (
                        <div className="flex items-center gap-1.5 text-[10px] font-mono">
                          <span
                            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded font-semibold ${
                              m.cache_status === "HIT"
                                ? "bg-emerald-100 text-emerald-800"
                                : m.cache_status === "BYPASS"
                                  ? "bg-amber-100 text-amber-800"
                                  : "bg-sky-100 text-sky-800"
                            }`}
                          >
                            <DatabaseZap className="w-3 h-3" /> CACHE {m.cache_status || "MISS"}
                          </span>
                          {m.latency_ms != null && <span className="text-slate-500">{m.latency_ms} ms</span>}
                          {m.cache_key && (
                            <span className="text-slate-400" title={m.cache_key}>
                              key:{m.cache_key.slice(0, 8)}
                            </span>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="whitespace-pre-wrap leading-relaxed">{m.content}</div>

                    {m.citations && m.citations.length > 0 && (
                      <div className="pt-2 border-t border-slate-200 space-y-1.5">
                        <p className="text-[11px] font-semibold text-slate-600">
                          Evidence Citations ({m.citations.length}) — click to inspect source:
                        </p>
                        <div className="grid grid-cols-1 gap-1.5">
                          {m.citations.map((c, idx) => {
                            const active = selectedCitation?.id === c.id;
                            return (
                              <button
                                key={c.id}
                                type="button"
                                onClick={() => setSelectedCitation(c)}
                                className={`text-left rounded border p-2 transition-colors ${
                                  active
                                    ? "bg-amber-50 border-amber-400"
                                    : "bg-white border-slate-200 hover:border-sky-400"
                                }`}
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <span className="font-semibold text-slate-900">
                                    [{idx + 1}] {c.document_name} &middot; Page {c.page_number}
                                  </span>
                                  <span className="text-[10px] font-mono text-slate-500">
                                    {c.role_tag || "evidence"} &middot; score {c.score}
                                  </span>
                                </div>
                                {c.section_title && (
                                  <div className="text-[10px] text-sky-800 font-medium mt-0.5">
                                    {c.section_title}
                                  </div>
                                )}
                                <p className="text-[11px] text-slate-600 line-clamp-2 mt-1">{c.snippet}</p>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>
                ))
              )
            ) : (
              <div className="space-y-3">
                {searchResults ? (
                  <>
                    <div className="flex items-center justify-between text-xs bg-slate-50 border border-slate-200 rounded px-3 py-2">
                      <span>
                        <strong>{searchResults.results.length}</strong> ranked chunks (Index v
                        {searchResults.index_version})
                      </span>
                      <span className="font-mono text-[11px]">
                        CACHE {searchResults.cache_status} &middot; {searchResults.latency_ms} ms
                      </span>
                    </div>
                    {searchResults.results.map((hit: SearchHit, idx: number) => (
                      <button
                        key={hit.chunk_id}
                        type="button"
                        onClick={() =>
                          setSelectedCitation({
                            id: hit.chunk_id,
                            document_id: hit.document_id,
                            document_name: hit.document_name,
                            chunk_id: hit.chunk_id,
                            page_number: hit.page_number,
                            section_title: hit.section_title,
                            snippet: hit.snippet,
                            surrounding_context: hit.surrounding_context,
                            bbox: hit.bbox,
                            score: hit.score,
                          })
                        }
                        className="w-full text-left border border-slate-200 hover:border-sky-400 rounded-lg p-3 text-xs space-y-1 bg-white"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-slate-900">
                            #{idx + 1} {hit.document_name} (p. {hit.page_number})
                          </span>
                          <span className="font-mono text-[10px] text-slate-500">
                            total:{hit.score} | lex:{hit.lexical_score} | sem:{hit.semantic_score}
                          </span>
                        </div>
                        {hit.section_title && (
                          <div className="text-[11px] text-sky-800 font-medium">{hit.section_title}</div>
                        )}
                        <p className="text-slate-700 whitespace-pre-wrap">{hit.snippet}</p>
                      </button>
                    ))}
                  </>
                ) : (
                  <p className="text-xs text-slate-500 py-6">
                    Run a hybrid lexical + semantic search query below to inspect raw chunk scores and citations.
                  </p>
                )}
              </div>
            )}
          </div>

          <form onSubmit={handleSubmit} className="border-t border-slate-200 p-3 flex items-center gap-2 bg-slate-50">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={`Ask about ${activeWorkspace.name} documents...`}
              className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500"
            />
            <button
              type="submit"
              disabled={submitting || !query.trim()}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-slatebrand-900 hover:bg-slate-800 disabled:opacity-50 text-white text-xs font-medium"
            >
              <Send className="w-3.5 h-3.5" />
              {submitting ? "Searching..." : mode === "chat" ? "Ask" : "Search"}
            </button>
          </form>
        </div>

        {/* Right: Side-by-Side Evidence Viewer */}
        <div className="lg:col-span-5 lg:sticky lg:top-24 space-y-3">
          {selectedCitation ? (
            <>
              <EvidenceViewer
                documentId={selectedCitation.document_id}
                documentName={selectedCitation.document_name}
                pageNumber={selectedCitation.page_number}
                highlights={
                  selectedCitation.bbox
                    ? [{ bbox: selectedCitation.bbox, label: selectedCitation.section_title || "Cited passage", tone: "amber" }]
                    : []
                }
                token={token}
              />
              <div className="bg-white border border-slate-200 rounded-lg p-3 text-xs space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-900">Surrounding Context</span>
                  <Link
                    href={`/documents/${selectedCitation.document_id}?page=${selectedCitation.page_number}${
                      selectedCitation.bbox ? `&bbox=${encodeURIComponent(JSON.stringify(selectedCitation.bbox))}` : ""
                    }`}
                    className="inline-flex items-center gap-1 text-sky-700 hover:underline"
                  >
                    Open Full Inspector <ExternalLink className="w-3 h-3" />
                  </Link>
                </div>
                <pre className="whitespace-pre-wrap text-[11px] font-mono bg-slate-50 border border-slate-200 rounded p-2 max-h-[180px] overflow-auto text-slate-700">
                  {selectedCitation.surrounding_context || selectedCitation.snippet}
                </pre>
              </div>
            </>
          ) : (
            <div className="bg-white border border-slate-200 rounded-xl p-6 text-center text-xs text-slate-500 min-h-[380px] flex items-center justify-center">
              Click any citation from an answer or search hit to inspect the original document page and highlighted evidence.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
