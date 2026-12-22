"use client";

import type { ReactNode } from "react";

import { useAuth } from "@/lib/auth";
import { formatRoleLabel } from "@/lib/format";

export type WorkspaceTab = "queue" | "journals";

interface AppShellProps {
  entityCode: string;
  onEntityChange: (entity: string) => void;
  activeTab: WorkspaceTab;
  onTabChange: (tab: WorkspaceTab) => void;
  children: ReactNode;
}

export function AppShell({
  entityCode,
  onEntityChange,
  activeTab,
  onTabChange,
  children,
}: AppShellProps) {
  const { user, personas, demoModeAvailable, quickSignIn, signOut } = useAuth();
  if (!user) return null;

  const primaryRole = user.roles[0] ?? "auditor";
  const quickPersonas = personas.filter((p) => p.uses_shared_demo_password);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-900/90">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-3.5">
          <div className="flex items-center gap-6">
            <div>
              <span className="text-sm font-bold tracking-wide text-emerald-400">ClearLedger</span>
              <p className="text-[11px] text-slate-400">Financial Reconciliation &amp; Controls</p>
            </div>
            <nav className="flex items-center gap-1" aria-label="Workspace navigation">
              <button
                type="button"
                onClick={() => onTabChange("queue")}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  activeTab === "queue"
                    ? "bg-slate-800 text-white"
                    : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
                }`}
              >
                Exception Review Queue
              </button>
              <button
                type="button"
                onClick={() => onTabChange("journals")}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  activeTab === "journals"
                    ? "bg-slate-800 text-white"
                    : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
                }`}
              >
                Journal Entries
              </button>
            </nav>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-xs text-slate-400">
              <span>Legal Entity</span>
              <select
                value={entityCode}
                onChange={(e) => onEntityChange(e.target.value)}
                className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs font-medium text-slate-100 focus:border-emerald-500 focus:outline-none"
              >
                <option value="">All Entities</option>
                <option value="US-HQ">US-HQ (USD)</option>
                <option value="EU-SUB">EU-SUB (EUR)</option>
              </select>
            </label>

            {demoModeAvailable && quickPersonas.length > 0 && (
              <label className="flex items-center gap-2 text-xs text-slate-400">
                <span>Switch Role</span>
                <select
                  value={user.username}
                  onChange={(e) => {
                    if (e.target.value && e.target.value !== user.username) {
                      void quickSignIn(e.target.value);
                    }
                  }}
                  className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs font-medium text-slate-100 focus:border-emerald-500 focus:outline-none"
                >
                  {quickPersonas.map((p) => (
                    <option key={p.username} value={p.username}>
                      {p.display_name} ({formatRoleLabel(p.role)})
                    </option>
                  ))}
                </select>
              </label>
            )}

            <div className="flex items-center gap-2 rounded-md border border-slate-800 bg-slate-950/70 px-3 py-1">
              <div className="text-right">
                <div className="text-xs font-medium text-white">{user.display_name}</div>
                <div className="text-[11px] text-emerald-400">{formatRoleLabel(primaryRole)}</div>
              </div>
              <button
                type="button"
                onClick={signOut}
                className="ml-2 rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-300 transition hover:border-slate-500 hover:text-white"
              >
                Sign Out
              </button>
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 py-6">{children}</main>
    </div>
  );
}
