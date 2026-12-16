"use client";

import { useCallback, useEffect, useState } from "react";
import { UserPlus, Link2, Activity } from "lucide-react";
import { apiFetch, FirmMember } from "@/lib/api";
import { useAuth } from "@/lib/auth";

interface MetricsSnapshot {
  queue: Record<string, unknown>;
  firm_jobs_by_status: Record<string, number>;
  firm_jobs_by_stage: Record<string, number>;
  runtime: {
    counters: Record<string, number>;
    timings: Record<string, { count: number; avg_ms: number; p95_ms: number; max_ms: number }>;
  };
}

export default function AdminPage() {
  const { token, activeFirm, workspaces } = useAuth();
  const [members, setMembers] = useState<FirmMember[]>([]);
  const [metrics, setMetrics] = useState<MetricsSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("DemoPass123!");
  const [role, setRole] = useState("accountant");

  const [assignUserId, setAssignUserId] = useState("");
  const [assignWsId, setAssignWsId] = useState("");
  const [assignRole, setAssignRole] = useState("accountant");
  const [notice, setNotice] = useState<string | null>(null);

  const isOwnerOrAdmin = activeFirm?.role === "owner" || activeFirm?.role === "admin";

  const loadData = useCallback(async () => {
    if (!token || !activeFirm) return;
    try {
      const [mList, obs] = await Promise.all([
        apiFetch<FirmMember[]>(`/firms/${activeFirm.firm_id}/members`, token),
        apiFetch<MetricsSnapshot>("/observability/metrics", token),
      ]);
      setMembers(mList);
      setMetrics(obs);
      if (mList.length > 0 && !assignUserId) setAssignUserId(mList[0].user_id);
      if (workspaces.length > 0 && !assignWsId) setAssignWsId(workspaces[0].id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load admin data");
    }
  }, [token, activeFirm, workspaces, assignUserId, assignWsId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !activeFirm) return;
    setError(null);
    setNotice(null);
    try {
      await apiFetch(`/firms/${activeFirm.firm_id}/members`, token, {
        method: "POST",
        body: JSON.stringify({ email, full_name: fullName, password, role }),
      });
      setNotice(`Added ${email} as ${role}.`);
      setEmail("");
      setFullName("");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invite failed");
    }
  };

  const handleAssign = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !assignUserId || !assignWsId) return;
    setError(null);
    setNotice(null);
    try {
      await apiFetch(`/clients/${assignWsId}/assignments`, token, {
        method: "POST",
        body: JSON.stringify({ user_id: assignUserId, assignment_role: assignRole }),
      });
      setNotice("Updated client workspace assignment.");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Assignment failed");
    }
  };

  const wsNameMap = Object.fromEntries(workspaces.map((w) => [w.id, w.name]));

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">
          Firm Members &amp; System Observability
        </h1>
        <p className="text-xs text-slate-600 mt-1">
          Firm: <strong>{activeFirm?.firm_name}</strong> ({activeFirm?.role})
        </p>
      </div>

      {error && (
        <div className="bg-rose-50 border border-rose-200 text-rose-800 text-xs rounded-lg p-3">{error}</div>
      )}
      {notice && (
        <div className="bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs rounded-lg p-3">
          {notice}
        </div>
      )}

      {/* Members Table */}
      <div className="bg-white border border-slate-200 rounded-xl shadow-sm overflow-x-auto">
        <div className="px-4 py-3 border-b border-slate-200">
          <h2 className="text-sm font-semibold text-slate-900">Practice Members &amp; Workspace Assignments</h2>
        </div>
        <table className="w-full text-left text-xs border-collapse">
          <thead>
            <tr className="bg-slate-50 border-b border-slate-200 text-slate-600">
              <th className="py-2.5 px-4 font-semibold">Member</th>
              <th className="py-2.5 px-3 font-semibold">Email</th>
              <th className="py-2.5 px-3 font-semibold">Firm Role</th>
              <th className="py-2.5 px-4 font-semibold">Client Scope</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {members.map((m) => (
              <tr key={m.user_id}>
                <td className="py-2.5 px-4 font-medium text-slate-900">{m.full_name}</td>
                <td className="py-2.5 px-3 font-mono text-slate-600">{m.email}</td>
                <td className="py-2.5 px-3">
                  <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 font-medium">{m.role}</span>
                </td>
                <td className="py-2.5 px-4 text-slate-600">
                  {m.role === "owner" || m.role === "admin"
                    ? "All firm workspaces (firm admin)"
                    : m.assigned_workspace_ids.length > 0
                      ? m.assigned_workspace_ids.map((id) => wsNameMap[id] || id).join(", ")
                      : "No assigned workspaces"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {isOwnerOrAdmin && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <form onSubmit={handleInvite} className="bg-white border border-slate-200 rounded-xl p-4 space-y-3 text-xs">
            <div className="flex items-center gap-2 font-semibold text-slate-900 text-sm">
              <UserPlus className="w-4 h-4 text-sky-700" /> Add / Invite Practice Member
            </div>
            <input
              type="text"
              required
              placeholder="Full name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="w-full rounded border border-slate-300 px-3 py-1.5"
            />
            <input
              type="email"
              required
              placeholder="Email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded border border-slate-300 px-3 py-1.5"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                type="password"
                required
                minLength={6}
                placeholder="Initial password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="rounded border border-slate-300 px-3 py-1.5"
              />
              <select
                value={role}
                onChange={(e) => setRole(e.target.value)}
                className="rounded border border-slate-300 px-3 py-1.5"
              >
                <option value="accountant">accountant</option>
                <option value="client_user">client_user</option>
                <option value="admin">admin</option>
              </select>
            </div>
            <button type="submit" className="px-4 py-2 rounded bg-slatebrand-900 text-white font-medium">
              Add Member
            </button>
          </form>

          <form onSubmit={handleAssign} className="bg-white border border-slate-200 rounded-xl p-4 space-y-3 text-xs">
            <div className="flex items-center gap-2 font-semibold text-slate-900 text-sm">
              <Link2 className="w-4 h-4 text-sky-700" /> Assign Member to Client Workspace
            </div>
            <select
              value={assignUserId}
              onChange={(e) => setAssignUserId(e.target.value)}
              className="w-full rounded border border-slate-300 px-3 py-1.5"
            >
              {members.map((m) => (
                <option key={m.user_id} value={m.user_id}>
                  {m.full_name} ({m.role})
                </option>
              ))}
            </select>
            <div className="grid grid-cols-2 gap-2">
              <select
                value={assignWsId}
                onChange={(e) => setAssignWsId(e.target.value)}
                className="rounded border border-slate-300 px-3 py-1.5"
              >
                {workspaces.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
              <select
                value={assignRole}
                onChange={(e) => setAssignRole(e.target.value)}
                className="rounded border border-slate-300 px-3 py-1.5"
              >
                <option value="accountant">accountant</option>
                <option value="client_user">client_user</option>
                <option value="lead">lead</option>
              </select>
            </div>
            <button type="submit" className="px-4 py-2 rounded bg-sky-700 text-white font-medium">
              Save Assignment
            </button>
          </form>
        </div>
      )}

      {/* Observability Metrics */}
      {metrics && (
        <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Activity className="w-4 h-4 text-emerald-600" /> Queue &amp; Pipeline Observability
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            <div className="bg-slate-50 border border-slate-200 rounded p-3">
              <p className="font-semibold text-slate-700 mb-1">Redis Queue Depths</p>
              <pre className="font-mono text-[11px] text-slate-700">
                {JSON.stringify(metrics.queue, null, 2)}
              </pre>
            </div>
            <div className="bg-slate-50 border border-slate-200 rounded p-3">
              <p className="font-semibold text-slate-700 mb-1">Firm Jobs (Status / Stage)</p>
              <pre className="font-mono text-[11px] text-slate-700">
                {JSON.stringify(
                  { by_status: metrics.firm_jobs_by_status, by_stage: metrics.firm_jobs_by_stage },
                  null,
                  2
                )}
              </pre>
            </div>
            <div className="bg-slate-50 border border-slate-200 rounded p-3">
              <p className="font-semibold text-slate-700 mb-1">Cache &amp; Latency Timings</p>
              <pre className="font-mono text-[11px] text-slate-700">
                {JSON.stringify(metrics.runtime, null, 2)}
              </pre>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
