"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { FolderPlus, CheckCircle2 } from "lucide-react";
import { apiFetch, ClientWorkspace } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export default function ClientsPage() {
  const router = useRouter();
  const { token, activeFirm, workspaces, activeWorkspace, selectWorkspace, refreshWorkspaces } = useAuth();
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const canCreate = activeFirm?.role === "owner" || activeFirm?.role === "admin";

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !activeFirm) return;
    setError(null);
    setCreating(true);
    try {
      const ws = await apiFetch<ClientWorkspace>(`/firms/${activeFirm.firm_id}/clients`, token, {
        method: "POST",
        body: JSON.stringify({ name, code, description: description || null }),
      });
      await refreshWorkspaces();
      selectWorkspace(ws.id);
      setName("");
      setCode("");
      setDescription("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to create workspace");
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Client Workspaces</h1>
        <p className="text-sm text-slate-600">
          Switch among workspaces assigned to your account in <strong>{activeFirm?.firm_name}</strong>. Switching workspaces clears active chat context immediately.
        </p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {workspaces.map((ws) => {
          const isSelected = ws.id === activeWorkspace?.id;
          return (
            <div
              key={ws.id}
              className={`bg-white rounded-lg border p-4 flex flex-col justify-between gap-4 ${
                isSelected ? "border-sky-500 ring-2 ring-sky-100" : "border-slate-200"
              }`}
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-mono px-2 py-0.5 rounded bg-slate-100 text-slate-700">
                    {ws.code}
                  </span>
                  {isSelected && (
                    <span className="inline-flex items-center gap-1 text-xs font-semibold text-sky-700">
                      <CheckCircle2 className="w-3.5 h-3.5" /> Active
                    </span>
                  )}
                </div>
                <h2 className="text-base font-semibold text-slate-900 mt-2">{ws.name}</h2>
                {ws.description && <p className="text-xs text-slate-500 mt-1">{ws.description}</p>}
                <div className="mt-3 flex flex-wrap gap-2 text-[11px]">
                  <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700">
                    {ws.ready_count} READY
                  </span>
                  <span className="px-2 py-0.5 rounded bg-amber-50 text-amber-700">
                    {ws.processing_count} Processing
                  </span>
                  <span className="px-2 py-0.5 rounded bg-rose-50 text-rose-700">
                    {ws.failed_count} Failed
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-600">
                    Index v{ws.index_version}
                  </span>
                </div>
              </div>
              <div className="flex items-center gap-2 pt-2 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => {
                    selectWorkspace(ws.id);
                    router.push("/documents");
                  }}
                  className="flex-1 px-3 py-1.5 rounded bg-slatebrand-900 hover:bg-slate-800 text-white text-xs font-medium"
                >
                  Open Documents
                </button>
                <button
                  type="button"
                  onClick={() => {
                    selectWorkspace(ws.id);
                    router.push("/chat");
                  }}
                  className="flex-1 px-3 py-1.5 rounded border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 text-xs font-medium"
                >
                  Open Chat
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {canCreate && (
        <div className="bg-white border border-slate-200 rounded-lg p-5 max-w-xl space-y-4">
          <div className="flex items-center gap-2">
            <FolderPlus className="w-4 h-4 text-sky-700" />
            <h2 className="text-sm font-semibold text-slate-900">Create New Client Workspace</h2>
          </div>
          {error && (
            <div className="text-xs bg-rose-50 border border-rose-200 text-rose-700 rounded px-3 py-2">
              {error}
            </div>
          )}
          <form onSubmit={handleCreate} className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Client Name</label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Borealis Cold Chain"
                className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Client Code</label>
              <input
                type="text"
                required
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="e.g. BOREALIS"
                className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm uppercase"
              />
            </div>
            <div className="sm:col-span-2">
              <label className="block text-xs font-medium text-slate-700 mb-1">Description (optional)</label>
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="GST filing and logistics vendor contracts"
                className="w-full rounded border border-slate-300 px-3 py-1.5 text-sm"
              />
            </div>
            <div className="sm:col-span-2">
              <button
                type="submit"
                disabled={creating}
                className="px-4 py-2 rounded bg-sky-700 hover:bg-sky-800 disabled:opacity-50 text-white text-xs font-medium"
              >
                {creating ? "Creating..." : "Create Client Workspace"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
