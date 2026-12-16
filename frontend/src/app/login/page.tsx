"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { apiFetch, AuthResponse } from "@/lib/api";
import { useAuth } from "@/lib/auth";

const DEMO_ACCOUNTS = [
  {
    label: "Firm A Owner (Apex — All 3 clients)",
    email: "owner.apex@practicedesk.demo",
    pass: "DemoApex!2026",
  },
  {
    label: "Firm A Accountant (Priya — Juniper & Cedar ONLY)",
    email: "priya.apex@practicedesk.demo",
    pass: "DemoApex!2026",
  },
  {
    label: "Firm A Client User (Juniper Transit ONLY)",
    email: "client.juniper@practicedesk.demo",
    pass: "DemoApex!2026",
  },
  {
    label: "Firm B Owner (Harborstone CPA — Isolated Tenant)",
    email: "owner.harbor@practicedesk.demo",
    pass: "DemoHarbor!2026",
  },
];

export default function LoginPage() {
  const router = useRouter();
  const { setSessionFromAuth } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const auth = await apiFetch<AuthResponse>("/auth/login", null, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setSessionFromAuth(auth);
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-100 flex items-center justify-center p-4">
      <div className="max-w-md w-full space-y-6">
        <div className="bg-white border border-slate-200 rounded-xl shadow-sm p-6 space-y-5">
          <div>
            <div className="flex items-center gap-2 mb-2">
              <span className="inline-flex h-8 w-8 items-center justify-center rounded bg-slatebrand-900 text-sky-400 font-bold text-sm">
                PD
              </span>
              <h1 className="text-xl font-bold text-slate-900">Practice Desk</h1>
            </div>
            <p className="text-xs text-slate-600">
              Multi-tenant document intelligence for accounting practices.
            </p>
          </div>

          {error && (
            <div className="bg-rose-50 border border-rose-200 text-rose-800 text-xs rounded-lg px-3 py-2">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="accountant@firm.example"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Password</label>
              <input
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500"
              />
            </div>
            <button
              type="submit"
              disabled={submitting}
              className="w-full bg-slatebrand-900 hover:bg-slate-800 disabled:opacity-50 text-white rounded-lg py-2.5 text-sm font-medium transition-colors"
            >
              {submitting ? "Signing in..." : "Sign in"}
            </button>
          </form>

          <p className="text-xs text-center text-slate-600">
            Setting up a new accounting practice?{" "}
            <Link href="/signup" className="text-sky-700 font-medium hover:underline">
              Create isolated firm account
            </Link>
          </p>
        </div>

        <div className="bg-white border border-slate-200 rounded-xl shadow-sm p-4 space-y-2">
          <p className="text-xs font-semibold text-slate-800">Demo Accounts (click to prefill)</p>
          <div className="space-y-1.5">
            {DEMO_ACCOUNTS.map((acc) => (
              <button
                key={acc.email}
                type="button"
                onClick={() => {
                  setEmail(acc.email);
                  setPassword(acc.pass);
                }}
                className="w-full text-left px-3 py-2 rounded-lg border border-slate-200 hover:bg-sky-50 hover:border-sky-300 transition-colors"
              >
                <div className="text-xs font-medium text-slate-900">{acc.label}</div>
                <div className="text-[11px] font-mono text-slate-500">{acc.email}</div>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
