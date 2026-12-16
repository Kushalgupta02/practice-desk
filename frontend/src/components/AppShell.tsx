"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { Building2, FileText, FolderKanban, LogOut, MessageSquare, ShieldCheck, LayoutDashboard } from "lucide-react";
import { useAuth } from "@/lib/auth";

export function AppShell({ children }: { children: React.ReactNode }) {
  const {
    user,
    token,
    firms,
    activeFirm,
    workspaces,
    activeWorkspace,
    loading,
    selectFirm,
    selectWorkspace,
    logout,
  } = useAuth();
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (!loading && !token && pathname !== "/login" && pathname !== "/signup") {
      router.push("/login");
    }
  }, [loading, token, pathname, router]);

  if (pathname === "/login" || pathname === "/signup") {
    return <>{children}</>;
  }

  if (loading || !token) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-slate-600 text-sm">
        Loading Practice Desk session...
      </div>
    );
  }

  const navItems = [
    { href: "/", label: "Dashboard", icon: LayoutDashboard },
    { href: "/clients", label: "Clients", icon: FolderKanban },
    { href: "/documents", label: "Documents", icon: FileText },
    { href: "/chat", label: "Chat & Search", icon: MessageSquare },
    { href: "/admin", label: "Admin & Ops", icon: ShieldCheck },
  ];

  return (
    <div className="min-h-screen flex flex-col bg-slate-50">
      {/* Top Bar making Firm & Client Workspace impossible to miss */}
      <header className="bg-slatebrand-900 text-white border-b border-slate-800 sticky top-0 z-30">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-4">
          <div className="flex items-center gap-6">
            <Link href="/" className="font-semibold tracking-tight text-base flex items-center gap-2">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded bg-sky-500 text-slate-950 font-bold text-xs">
                PD
              </span>
              <span>Practice Desk</span>
            </Link>
            <nav className="hidden md:flex items-center gap-1">
              {navItems.map((item) => {
                const Icon = item.icon;
                const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={`px-3 py-1.5 rounded-md text-xs font-medium flex items-center gap-1.5 transition-colors ${
                      active
                        ? "bg-slate-800 text-sky-300"
                        : "text-slate-300 hover:text-white hover:bg-slate-800/60"
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    {item.label}
                  </Link>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-3 text-xs">
            <div className="hidden sm:flex items-center gap-1.5 bg-slate-800/80 border border-slate-700 rounded px-2.5 py-1">
              <Building2 className="w-3.5 h-3.5 text-sky-400" />
              <span className="text-slate-400">Firm:</span>
              {firms.length > 1 ? (
                <select
                  aria-label="Active Firm"
                  value={activeFirm?.firm_id || ""}
                  onChange={(e) => selectFirm(e.target.value)}
                  className="bg-transparent text-white font-medium focus:outline-none"
                >
                  {firms.map((f) => (
                    <option key={f.firm_id} value={f.firm_id} className="text-slate-900">
                      {f.firm_name} ({f.role})
                    </option>
                  ))}
                </select>
              ) : (
                <span className="font-medium text-white">
                  {activeFirm?.firm_name || "No Firm"}{" "}
                  <span className="text-sky-300">({activeFirm?.role})</span>
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5 bg-sky-950/90 border border-sky-700/70 rounded px-2.5 py-1">
              <span className="text-sky-300 font-medium">Client:</span>
              <select
                aria-label="Active Client Workspace"
                value={activeWorkspace?.id || ""}
                onChange={(e) => selectWorkspace(e.target.value)}
                className="bg-transparent text-white font-semibold focus:outline-none max-w-[190px]"
              >
                {workspaces.length === 0 && <option value="">No assigned workspace</option>}
                {workspaces.map((ws) => (
                  <option key={ws.id} value={ws.id} className="text-slate-900">
                    {ws.name} [{ws.code}]
                  </option>
                ))}
              </select>
            </div>

            <span className="hidden lg:inline text-slate-300 truncate max-w-[180px]" title={user?.email}>
              {user?.full_name}
            </span>
            <button
              type="button"
              onClick={logout}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 transition-colors"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        </div>

        {/* Active Tenant Strip */}
        <div className="bg-slate-800/90 border-t border-slate-700/70 px-4 sm:px-6 py-1.5 text-[11px] text-slate-300">
          <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="inline-block w-2 h-2 rounded-full bg-emerald-400" />
              <span>
                Tenant Scope: <strong className="text-white">{activeFirm?.firm_name}</strong> &rarr;{" "}
                <strong className="text-sky-300">{activeWorkspace ? activeWorkspace.name : "None selected"}</strong>
                {activeWorkspace && (
                  <span className="ml-2 text-slate-400">
                    (Index v{activeWorkspace.index_version} &middot; {activeWorkspace.ready_count}/
                    {activeWorkspace.document_count} READY)
                  </span>
                )}
              </span>
            </div>
            <div className="flex md:hidden items-center gap-3">
              {navItems.map((n) => (
                <Link key={n.href} href={n.href} className="hover:text-white underline">
                  {n.label}
                </Link>
              ))}
            </div>
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6">{children}</main>
    </div>
  );
}
