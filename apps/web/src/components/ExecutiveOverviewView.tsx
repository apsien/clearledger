"use client";

import { useEffect, useState } from "react";

import { ApiError, fetchOverviewMetrics } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatExceptionType, formatMoney, formatStatusLabel } from "@/lib/format";
import type { OverviewMetricsResponse } from "@/lib/types";

function formatRolloutLabel(mode: string): string {
  switch (mode) {
    case "shadow":
      return "Parallel Observation";
    case "hitl_copilot":
      return "Assisted Review";
    case "auto_post":
      return "Guardrailed Auto-Post";
    default:
      return mode;
  }
}

export function ExecutiveOverviewView({ entityCode }: { entityCode: string }) {
  const { token } = useAuth();
  const [metrics, setMetrics] = useState<OverviewMetricsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    let active = true;
    async function load() {
      if (!token) return;
      try {
        const res = await fetchOverviewMetrics(token, entityCode || undefined);
        if (active) {
          setMetrics(res);
          setError(null);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof ApiError ? err.detail : "Unable to load executive metrics.");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [token, entityCode, refreshTick]);

  const currency = entityCode === "EU-SUB" ? "EUR" : "USD";

  if (loading && !metrics) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-xs text-slate-400">
        Loading finance executive overview...
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-6 text-xs text-rose-200">
        {error}
      </div>
    );
  }

  if (!metrics) return null;

  const typeEntries = Object.entries(metrics.exceptions_by_type).sort((a, b) => b[1] - a[1]);
  const statusEntries = Object.entries(metrics.exceptions_by_status).sort((a, b) => b[1] - a[1]);
  const maxTypeCount = Math.max(1, ...typeEntries.map(([, c]) => c));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-white">Executive Reconciliation Overview</h1>
          <p className="text-xs text-slate-400">
            Real-time matching automation, prevented payment risk, and accounting control summary
            {entityCode ? ` for ${entityCode}` : " across all legal entities"}.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setLoading(true);
            setRefreshTick((t) => t + 1);
          }}
          className="rounded-md border border-slate-700 px-3 py-1.5 text-xs text-slate-200 transition hover:border-slate-500"
        >
          Refresh Metrics
        </button>
      </div>

      {/* Primary KPI Grid */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="text-xs font-medium text-slate-300">Reconciled Invoices</div>
          <div className="mt-1.5 flex items-baseline gap-2.5">
            <span className="text-2xl font-semibold text-emerald-300">
              {metrics.reconciled_invoices}
            </span>
            <span className="text-xs font-medium text-emerald-400">
              ({(metrics.straight_through_rate * 100).toFixed(1)}% straight-through)
            </span>
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            Out of {metrics.total_invoices} total invoices · {metrics.unmatched_invoices}{" "}
            unprocessed
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="text-xs font-medium text-slate-300">Open Exceptions</div>
          <div className="mt-1.5 flex items-baseline gap-2.5">
            <span className="text-2xl font-semibold text-amber-300">
              {metrics.open_exceptions}
            </span>
            <span className="text-xs text-slate-400">of {metrics.total_exceptions} flagged</span>
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            Total variance under review: {formatMoney(metrics.total_variance_amount, currency)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="text-xs font-medium text-slate-300">Active Control Holds</div>
          <div className="mt-1.5 flex items-baseline gap-2.5">
            <span className="text-2xl font-semibold text-rose-300">
              {metrics.active_control_holds}
            </span>
            <span className="text-xs font-medium text-rose-300/90">
              {formatMoney(metrics.blocked_risk_amount, currency)} blocked exposure
            </span>
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            Duplicates, structuring, bank holds &amp; policy blocks
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="text-xs font-medium text-slate-300">Posted Journal Entries</div>
          <div className="mt-1.5 text-2xl font-semibold text-white">
            {metrics.posted_journal_entries}
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            Balanced adjusting entries · {metrics.total_audit_events} audit events logged
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="text-xs font-medium text-slate-300">Straight-Through Match Rate</div>
          <div className="mt-1.5 text-2xl font-semibold text-emerald-300">
            {(metrics.straight_through_rate * 100).toFixed(1)}%
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            Matched automatically without manual intervention
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="text-xs font-medium text-slate-300">Est. Analyst Time Saved</div>
          <div className="mt-1.5 text-2xl font-semibold text-sky-300">
            {metrics.estimated_manual_hours_saved.toFixed(1)} hrs
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            Processing cost: ${Number(metrics.total_processing_cost_usd).toFixed(4)}
          </div>
        </div>
      </div>

      {/* Category & Status Breakdowns */}
      <div className="grid gap-5 lg:grid-cols-12">
        <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5 lg:col-span-7">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Exceptions by Category
          </h2>
          {typeEntries.length === 0 ? (
            <p className="mt-3 text-xs text-slate-500">
              No exceptions recorded yet. Run a reconciliation batch from the Exception Review Queue.
            </p>
          ) : (
            <div className="mt-4 space-y-3">
              {typeEntries.map(([excType, count]) => (
                <div key={excType} className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-200">{formatExceptionType(excType)}</span>
                    <span className="font-mono font-semibold text-slate-300">{count}</span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className="h-full rounded-full bg-emerald-500/80"
                      style={{ width: `${Math.round((count / maxTypeCount) * 100)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/80 p-5 lg:col-span-5">
          <div>
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Active Rollout Policy
            </h2>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-300">
                {formatRolloutLabel(metrics.current_rollout_mode)}
              </span>
              <span className="rounded-full border border-slate-700 bg-slate-800 px-3 py-1 text-xs text-slate-300">
                Parallel Mirroring: {metrics.shadow_mode_enabled ? "Enabled" : "Off"}
              </span>
            </div>
          </div>

          <div className="border-t border-slate-800 pt-4">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Exception Status Distribution
            </h2>
            {statusEntries.length === 0 ? (
              <p className="mt-2 text-xs text-slate-500">No active exceptions.</p>
            ) : (
              <div className="mt-3 grid grid-cols-2 gap-2">
                {statusEntries.map(([st, count]) => (
                  <div
                    key={st}
                    className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs"
                  >
                    <span className="text-slate-300">{formatStatusLabel(st)}</span>
                    <span className="font-mono font-semibold text-white">{count}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>

      {/* Recent Reconciliation Batches */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Recent Reconciliation Runs
        </h2>
        {metrics.recent_runs.length === 0 ? (
          <p className="mt-3 text-xs text-slate-500">No reconciliation batches executed yet.</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-4">Entity</th>
                  <th className="py-2 pr-4">Status</th>
                  <th className="py-2 pr-4 text-right">Evaluated</th>
                  <th className="py-2 pr-4 text-right">Matched</th>
                  <th className="py-2 pr-4 text-right">Exceptions</th>
                  <th className="py-2 text-right">Started</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-200">
                {metrics.recent_runs.map((run) => {
                  const stats = run.stats_json || {};
                  return (
                    <tr key={run.run_id}>
                      <td className="py-2 pr-4 font-mono font-semibold">{run.entity_code}</td>
                      <td className="py-2 pr-4 text-emerald-300">{run.status}</td>
                      <td className="py-2 pr-4 text-right font-mono">
                        {String(stats.invoices_evaluated ?? 0)}
                      </td>
                      <td className="py-2 pr-4 text-right font-mono text-emerald-300">
                        {String(stats.reconciled_count ?? 0)}
                      </td>
                      <td className="py-2 pr-4 text-right font-mono text-amber-300">
                        {String(
                          Number(stats.exceptions_created ?? 0) +
                            Number(stats.lump_sum_exceptions_created ?? 0),
                        )}
                      </td>
                      <td className="py-2 text-right font-mono text-slate-400">
                        {new Date(run.started_at).toLocaleString()}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
