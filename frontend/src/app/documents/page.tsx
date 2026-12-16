"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { UploadCloud, RotateCw, RefreshCw, AlertCircle, CheckCircle2, Copy } from "lucide-react";
import { apiFetch, BatchUploadResponse, DocumentRecord, getApiBase, UploadItemResult } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export default function DocumentsPage() {
  const { token, activeFirm, activeWorkspace, refreshWorkspaces } = useAuth();
  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [simTransient, setSimTransient] = useState(0);
  const [uploadResults, setUploadResults] = useState<UploadItemResult[]>([]);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadDocs = useCallback(async () => {
    if (!token || !activeWorkspace) {
      setDocs([]);
      return;
    }
    setLoading(true);
    try {
      const list = await apiFetch<DocumentRecord[]>(`/clients/${activeWorkspace.id}/documents`, token);
      setDocs(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load documents");
    } finally {
      setLoading(false);
    }
  }, [token, activeWorkspace]);

  useEffect(() => {
    setUploadResults([]);
    setError(null);
    void loadDocs();
  }, [loadDocs]);

  // Auto-poll every 2 seconds while any document is QUEUED or PROCESSING
  useEffect(() => {
    const active = docs.some((d) => d.status === "QUEUED" || d.status === "PROCESSING");
    if (!active) return;
    const id = setInterval(() => {
      void loadDocs();
      void refreshWorkspaces();
    }, 2000);
    return () => clearInterval(id);
  }, [docs, loadDocs, refreshWorkspaces]);

  const handleUpload = async (files: FileList | null) => {
    if (!files || files.length === 0 || !token || !activeWorkspace) return;
    setError(null);
    setUploadResults([]);
    setUploading(true);
    try {
      const form = new FormData();
      Array.from(files).forEach((f) => form.append("files", f));
      form.append("simulate_transient_failures", String(simTransient));

      const res = await fetch(`${getApiBase()}/clients/${activeWorkspace.id}/documents`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Upload failed (${res.status})`);
      }
      const data = (await res.json()) as BatchUploadResponse;
      setUploadResults(data.accepted);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await loadDocs();
      await refreshWorkspaces();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const handleRetry = async (docId: string) => {
    if (!token) return;
    setError(null);
    try {
      await apiFetch(`/documents/${docId}/retry`, token, {
        method: "POST",
        body: JSON.stringify({ simulate_transient_failures: 0 }),
      });
      await loadDocs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retry failed");
    }
  };

  if (!activeWorkspace) {
    return (
      <div className="bg-amber-50 border border-amber-200 rounded-lg p-5 text-sm text-amber-900">
        Please select an assigned client workspace first.
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Documents — {activeWorkspace.name}</h1>
          <p className="text-xs text-slate-600 mt-1">
            Firm: <strong>{activeFirm?.firm_name}</strong> &middot; Accepted: PDF, PNG, JPEG (max 25 MB/file, up to 50 PDFs/workspace) &middot; Exact-byte SHA-256 deduplication enabled
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadDocs()}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Refresh
        </button>
      </div>

      {/* Upload Box */}
      <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <label className="flex-1 min-w-[260px] flex items-center gap-4 border-2 border-dashed border-slate-300 hover:border-sky-500 rounded-lg p-4 cursor-pointer transition-colors">
            <UploadCloud className="w-8 h-8 text-sky-600 shrink-0" />
            <div>
              <p className="text-sm font-semibold text-slate-900">
                {uploading ? "Uploading & enqueueing..." : "Select PDF, PNG, or JPEG files (batch supported)"}
              </p>
              <p className="text-xs text-slate-500">
                Returns immediately with stable job ID while extraction &amp; indexing run asynchronously.
              </p>
            </div>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
              disabled={uploading}
              onChange={(e) => void handleUpload(e.target.files)}
              className="sr-only"
            />
          </label>

          <div className="text-xs bg-slate-50 border border-slate-200 rounded-lg p-3 space-y-1">
            <label className="font-medium text-slate-700 block">
              Recovery Demo Option (optional):
            </label>
            <select
              value={simTransient}
              onChange={(e) => setSimTransient(Number(e.target.value))}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs"
            >
              <option value={0}>Normal processing (0 simulated transient errors)</option>
              <option value={1}>Simulate 1 transient failure &rarr; auto-retry recovery</option>
              <option value={2}>Simulate 2 transient failures &rarr; auto-retry recovery</option>
            </select>
          </div>
        </div>

        {error && (
          <div className="flex items-start gap-2 bg-rose-50 border border-rose-200 text-rose-800 text-xs rounded-lg p-3">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
        )}

        {uploadResults.length > 0 && (
          <div className="space-y-2">
            {uploadResults.map((res, idx) => (
              <div
                key={idx}
                className={`flex items-center justify-between gap-3 text-xs rounded-lg px-3 py-2 border ${
                  res.duplicate
                    ? "bg-amber-50 border-amber-200 text-amber-900"
                    : "bg-emerald-50 border-emerald-200 text-emerald-900"
                }`}
              >
                <div className="flex items-center gap-2">
                  {res.duplicate ? <Copy className="w-4 h-4 shrink-0" /> : <CheckCircle2 className="w-4 h-4 shrink-0" />}
                  <span>
                    <strong>{res.original_filename}</strong>: {res.message}
                  </span>
                </div>
                <span className="font-mono text-[11px] shrink-0">
                  {res.status} / {res.stage}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Documents Table */}
      <div className="bg-white border border-slate-200 rounded-xl shadow-sm overflow-x-auto">
        <table className="w-full text-left border-collapse text-xs">
          <thead>
            <tr className="bg-slate-50 border-b border-slate-200 text-slate-600">
              <th className="py-3 px-4 font-semibold">Document</th>
              <th className="py-3 px-3 font-semibold">Type / Pages</th>
              <th className="py-3 px-3 font-semibold">Status</th>
              <th className="py-3 px-3 font-semibold">Pipeline Stage</th>
              <th className="py-3 px-3 font-semibold">Deduplication</th>
              <th className="py-3 px-3 font-semibold">Uploaded</th>
              <th className="py-3 px-4 font-semibold text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {loading && docs.length === 0 ? (
              <tr>
                <td colSpan={7} className="py-8 text-center text-slate-500">
                  Loading workspace documents...
                </td>
              </tr>
            ) : docs.length === 0 ? (
              <tr>
                <td colSpan={7} className="py-8 text-center text-slate-500">
                  No documents in this workspace yet. Upload PDF, PNG, or JPEG files above.
                </td>
              </tr>
            ) : (
              docs.map((doc) => (
                <tr key={doc.id} className="hover:bg-slate-50/70">
                  <td className="py-3 px-4">
                    <Link
                      href={`/documents/${doc.id}`}
                      className="font-semibold text-slate-900 hover:text-sky-700 block"
                    >
                      {doc.original_filename}
                    </Link>
                    <span className="text-[11px] text-slate-500 font-mono">
                      {(doc.size_bytes / 1024).toFixed(1)} KB &middot; {doc.file_extension.toUpperCase()} &middot; sha:{doc.sha256.slice(0, 10)}
                    </span>
                    {doc.error_message && (
                      <p className="mt-1 text-[11px] text-rose-700 bg-rose-50 border border-rose-200 rounded px-2 py-1">
                        <strong>{doc.error_stage || "FAILED"}:</strong> {doc.error_message}
                      </p>
                    )}
                  </td>
                  <td className="py-3 px-3">
                    <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 font-medium">
                      {doc.document_type}
                    </span>
                    <div className="text-[11px] text-slate-500 mt-1">{doc.page_count ?? "-"} pages</div>
                  </td>
                  <td className="py-3 px-3">
                    <span
                      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                        doc.status === "READY"
                          ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                          : doc.status === "FAILED"
                            ? "bg-rose-50 text-rose-700 border border-rose-200"
                            : "bg-amber-50 text-amber-700 border border-amber-200"
                      }`}
                    >
                      {doc.status}
                    </span>
                  </td>
                  <td className="py-3 px-3 font-mono text-[11px] text-slate-700">
                    <div>{doc.stage}</div>
                    {doc.latest_job && (
                      <div className="text-[10px] text-slate-400">
                        attempts: {doc.latest_job.attempt_count}/{doc.latest_job.max_retries}
                      </div>
                    )}
                  </td>
                  <td className="py-3 px-3 text-[11px] text-slate-600">
                    {doc.duplicate_count > 0 ? (
                      <span className="px-2 py-0.5 rounded bg-amber-50 border border-amber-200 text-amber-800">
                        {doc.duplicate_count} dup blocked
                      </span>
                    ) : (
                      <span className="text-slate-400">Unique</span>
                    )}
                  </td>
                  <td className="py-3 px-3 text-[11px] text-slate-500">
                    {new Date(doc.created_at).toLocaleString()}
                  </td>
                  <td className="py-3 px-4 text-right space-x-2 whitespace-nowrap">
                    <Link
                      href={`/documents/${doc.id}`}
                      className="inline-block px-2.5 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 font-medium"
                    >
                      Inspect
                    </Link>
                    <button
                      type="button"
                      onClick={() => void handleRetry(doc.id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 font-medium"
                      title="Safely retry extraction & indexing (idempotent)"
                    >
                      <RotateCw className="w-3 h-3" /> Retry
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
