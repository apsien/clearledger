"use client";

import type { ReactNode } from "react";

import { getGrafanaUrl } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatRoleLabel } from "@/lib/format";

export type WorkspaceTab = "overview" | "queue" | "journals" | "audit" | "rollout";

const NAV_TABS: Array<{ id: WorkspaceTab; label: string }> = [
  { id: "overview", label: "Executive Overview" },
  { id: "queue", label: "Exception Review Queue" },
  { id: "journals", label: "Journal Entries" },
  { id: "audit", label: "Audit & Evidence" },
  { id: "rollout", label: "Parallel Rollout" },
];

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
      <header className="border-b border-slate-800 bg-slate-900/95 shadow-sm">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-emerald-500/40 bg-emerald-500/15 text-base font-bold text-emerald-300">
              CL
            </div>
            <div>
              <span className="text-xl font-bold tracking-tight text-white">
                Clear<span className="text-emerald-400">Ledger</span>
              </span>
              <p className="text-xs font-medium text-slate-300">
                Financial Reconciliation &amp; Controls
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-xs text-slate-300">
              <span>Legal Entity</span>
              <select
                value={entityCode}
                onChange={(e) => onEntityChange(e.target.value)}
                className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs font-medium text-slate-100 focus:border-emerald-500 focus:outline-none"
              >
                <option value="">All Entities</option>
                <option value="US-HQ">US-HQ (USD)</option>
                <option value="EU-SUB">EU-SUB (EUR)</option>
              </select>
            </label>

            {demoModeAvailable && quickPersonas.length > 0 && (
              <label className="flex items-center gap-2 text-xs text-slate-300">
                <span>Switch Role</span>
                <select
                  value={user.username}
                  onChange={(e) => {
                    if (e.target.value && e.target.value !== user.username) {
                      void quickSignIn(e.target.value);
                    }
                  }}
                  className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs font-medium text-slate-100 focus:border-emerald-500 focus:outline-none"
                >
                  {quickPersonas.map((p) => (
                    <option key={p.username} value={p.username}>
                      {p.display_name} ({formatRoleLabel(p.role)})
                    </option>
                  ))}
                </select>
              </label>
            )}

            <div className="flex items-center gap-2 rounded-md border border-slate-800 bg-slate-950/70 px-3 py-1.5">
              <div className="text-right">
                <div className="text-xs font-medium text-white">{user.display_name}</div>
                <div className="text-[11px] text-emerald-400">{formatRoleLabel(primaryRole)}</div>
              </div>
              <button
                type="button"
                onClick={signOut}
                className="ml-2 rounded border border-slate-700 px-2.5 py-1 text-[11px] text-slate-200 transition hover:border-slate-500 hover:text-white"
              >
                Sign Out
              </button>
            </div>
          </div>
        </div>

        <div className="border-t border-slate-800/80 bg-slate-950/50">
          <nav
            className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2 px-6"
            aria-label="Workspace navigation"
          >
            <div className="flex flex-wrap items-center gap-2">
              {NAV_TABS.map((tab) => {
                const isActive = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => onTabChange(tab.id)}
                    aria-current={isActive ? "page" : undefined}
                    className={`border-b-2 px-4 py-3 text-sm font-semibold transition ${
                      isActive
                        ? "border-emerald-400 bg-emerald-500/10 text-white"
                        : "border-transparent text-slate-300 hover:border-slate-600 hover:bg-slate-800/50 hover:text-white"
                    }`}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>

            <a
              href={getGrafanaUrl()}
              target="_blank"
              rel="noopener noreferrer"
              className="my-1.5 inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900/90 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-emerald-500/60 hover:text-emerald-300"
            >
              <span>Observability (Grafana)</span>
              <span aria-hidden="true">↗</span>
            </a>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 py-6">{children}</main>
    </div>
  );
}
