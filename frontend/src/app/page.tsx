"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ArrowRight, CheckCircle2, Clock, FileWarning, Files } from "lucide-react";
import { apiFetch, DocumentRecord } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export default function DashboardPage() {
  const { token, activeFirm, activeWorkspace, workspaces, refreshWorkspaces } = useAuth();
  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const [loading, setLoading] = useState(false);

  const loadDocs = useCallback(async () => {
    if (!token || !activeWorkspace) {
      setDocs([]);
      return;
    }
    setLoading(true);
    try {
      const list = await apiFetch<DocumentRecord[]>(`/clients/${activeWorkspace.id}/documents`, token);
      setDocs(list);
    } finally {
      setLoading(false);
    }
  }, [token, activeWorkspace]);

  useEffect(() => {
    void loadDocs();
  }, [loadDocs]);

  useEffect(() => {
    const hasPending = docs.some((d) => d.status === "QUEUED" || d.status === "PROCESSING");
    if (!hasPending) return;
    const timer = setInterval(() => {
      void loadDocs();
      void refreshWorkspaces();
    }, 2500);
    return () => clearInterval(timer);
  }, [docs, loadDocs, refreshWorkspaces]);

  const readyCount = docs.filter((d) => d.status === "READY").length;
  const procCount = docs.filter((d) => d.status === "QUEUED" || d.status === "PROCESSING").length;
  const failCount = docs.filter((d) => d.status === "FAILED").length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Practice Dashboard</h1>
          <p className="text-sm text-slate-600">
            Active Firm: <strong>{activeFirm?.firm_name}</strong> ({activeFirm?.role}) &middot; Active Client:{" "}
            <strong className="text-sky-800">{activeWorkspace?.name || "None selected"}</strong>
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link
            href="/documents"
            className="px-4 py-2 rounded-lg bg-slatebrand-900 hover:bg-slate-800 text-white text-xs font-medium"
          >
            Upload Documents
          </Link>
          <Link
            href="/chat"
            className="px-4 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-slate-800 text-xs font-medium"
          >
            Ask Evidence Q&amp;A
          </Link>
        </div>
      </div>

      {!activeWorkspace ? (
        <div className="bg-amber-50 border border-amber-200 rounded-lg p-5 text-sm text-amber-900">
          No client workspace is selected or assigned yet. Visit{" "}
          <Link href="/clients" className="font-semibold underline">
            Clients
          </Link>{" "}
          to create or select a client workspace.
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="bg-white border border-slate-200 rounded-lg p-4">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Total Workspace Docs</span>
                <Files className="w-4 h-4 text-slate-400" />
              </div>
              <div className="text-2xl font-bold text-slate-900 mt-1">{docs.length}</div>
              <div className="text-[11px] text-slate-500 mt-1">Index v{activeWorkspace.index_version}</div>
            </div>
            <div className="bg-white border border-slate-200 rounded-lg p-4">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>READY &amp; Searchable</span>
                <CheckCircle2 className="w-4 h-4 text-emerald-500" />
              </div>
              <div className="text-2xl font-bold text-emerald-700 mt-1">{readyCount}</div>
              <div className="text-[11px] text-slate-500 mt-1">Included in hybrid retrieval</div>
            </div>
            <div className="bg-white border border-slate-200 rounded-lg p-4">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Queued / Processing</span>
                <Clock className="w-4 h-4 text-amber-500" />
              </div>
              <div className="text-2xl font-bold text-amber-700 mt-1">{procCount}</div>
              <div className="text-[11px] text-slate-500 mt-1">Non-blocking background jobs</div>
            </div>
            <div className="bg-white border border-slate-200 rounded-lg p-4">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Failed</span>
                <FileWarning className="w-4 h-4 text-rose-500" />
              </div>
              <div className="text-2xl font-bold text-rose-700 mt-1">{failCount}</div>
              <div className="text-[11px] text-slate-500 mt-1">Isolated from search index</div>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="lg:col-span-2 bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-900">
                  Recent Activity — {activeWorkspace.name}
                </h2>
                <Link href="/documents" className="text-xs text-sky-700 hover:underline flex items-center gap-1">
                  Manage all <ArrowRight className="w-3.5 h-3.5" />
                </Link>
              </div>
              {loading && docs.length === 0 ? (
                <p className="p-4 text-xs text-slate-500">Loading workspace documents...</p>
              ) : docs.length === 0 ? (
                <p className="p-4 text-xs text-slate-500">No documents uploaded to this client workspace yet.</p>
              ) : (
                <div className="divide-y divide-slate-100">
                  {docs.slice(0, 8).map((doc) => (
                    <div key={doc.id} className="px-4 py-3 flex items-center justify-between gap-3 text-xs">
                      <div className="min-w-0">
                        <Link
                          href={`/documents/${doc.id}`}
                          className="font-medium text-slate-900 hover:text-sky-700 truncate block"
                        >
                          {doc.original_filename}
                        </Link>
                        <p className="text-[11px] text-slate-500">
                          {doc.document_type} &middot; {doc.page_count ?? "?"} pages &middot; Stage:{" "}
                          <span className="font-mono">{doc.stage}</span>
                        </p>
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                          doc.status === "READY"
                            ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                            : doc.status === "FAILED"
                              ? "bg-rose-50 text-rose-700 border border-rose-200"
                              : "bg-amber-50 text-amber-700 border border-amber-200"
                        }`}
                      >
                        {doc.status}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-200">
                <h2 className="text-sm font-semibold text-slate-900">Assigned Client Workspaces</h2>
              </div>
              <div className="divide-y divide-slate-100">
                {workspaces.map((ws) => (
                  <div key={ws.id} className="px-4 py-3 flex items-center justify-between text-xs">
                    <div>
                      <p className="font-medium text-slate-900">
                        {ws.name} <span className="text-slate-400">[{ws.code}]</span>
                      </p>
                      <p className="text-[11px] text-slate-500">
                        {ws.ready_count} READY &middot; {ws.processing_count} active &middot; {ws.failed_count} failed
                      </p>
                    </div>
                    {ws.id === activeWorkspace.id ? (
                      <span className="text-[11px] font-semibold text-sky-700">Active</span>
                    ) : (
                      <Link href="/clients" className="text-[11px] text-slate-600 hover:text-sky-700 underline">
                        Switch
                      </Link>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
