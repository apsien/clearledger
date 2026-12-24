"use client";

import { useEffect, useState } from "react";

import {
  ApiError,
  fetchShadowComparisons,
  fetchShadowSummary,
  updateRolloutMode,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatActionLabel, formatMoney } from "@/lib/format";
import type { ShadowComparisonItem, ShadowSummaryResponse } from "@/lib/types";

const ROLLOUT_OPTIONS: Array<{
  value: "shadow" | "hitl_copilot" | "auto_post";
  label: string;
  description: string;
}> = [
  {
    value: "shadow",
    label: "Shadow Mode (Observe Only)",
    description:
      "Process invoices and purchase orders without affecting live outcomes to compare results against your current workflow.",
  },
  {
    value: "hitl_copilot",
    label: "Assisted Review",
    description:
      "Prepare variance analyses, citations, and draft adjustments for Controller or AP Clerk sign-off before posting.",
  },
  {
    value: "auto_post",
    label: "Guardrailed Auto-Post",
    description:
      "Automatically post low-risk adjustments within entity materiality caps ($500 US / 450 EUR EU) once $0.00 dollar leakage is proven.",
  },
];

export function ParallelRolloutView({ entityCode }: { entityCode: string }) {
  const { token, user } = useAuth();
  const [summary, setSummary] = useState<ShadowSummaryResponse | null>(null);
  const [comparisons, setComparisons] = useState<ShadowComparisonItem[]>([]);
  const [selectedMode, setSelectedMode] = useState<"shadow" | "hitl_copilot" | "auto_post">(
    "hitl_copilot",
  );
  const [mirrorEnabled, setMirrorEnabled] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const canPromote =
    user?.roles.includes("controller") || user?.roles.includes("admin") || false;

  useEffect(() => {
    let active = true;
    async function load() {
      if (!token) return;
      try {
        const [sumRes, compRes] = await Promise.all([
          fetchShadowSummary(token, entityCode || undefined),
          fetchShadowComparisons(token, entityCode || undefined),
        ]);
        if (!active) return;
        setSummary(sumRes);
        setComparisons(compRes);
        if (
          sumRes.current_rollout_mode === "shadow" ||
          sumRes.current_rollout_mode === "hitl_copilot" ||
          sumRes.current_rollout_mode === "auto_post"
        ) {
          setSelectedMode(sumRes.current_rollout_mode);
        }
        setMirrorEnabled(sumRes.shadow_mode_enabled);
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [token, entityCode, refreshTick]);

  async function handleSavePolicy() {
    if (!token) return;
    setSaving(true);
    setFeedback(null);
    try {
      const out = await updateRolloutMode(token, {
        rollout_mode: selectedMode,
        shadow_mode_enabled: mirrorEnabled,
      });
      const modeLabel =
        ROLLOUT_OPTIONS.find((opt) => opt.value === out.rollout_mode)?.label ?? out.rollout_mode;
      setFeedback({
        kind: "ok",
        text: `Rollout policy updated to "${modeLabel}" by ${out.updated_by}.`,
      });
      setRefreshTick((t) => t + 1);
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "Unable to update rollout policy.",
      });
    } finally {
      setSaving(false);
    }
  }

  if (loading && !summary) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-xs text-slate-400">
        Loading shadow mode evaluation...
      </div>
    );
  }

  const readiness = summary?.readiness;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-white">Shadow Mode &amp; Rollout Readiness</h1>
          <p className="text-xs text-slate-400">
            Evaluate reconciliation accuracy in parallel without affecting live ledgers, requiring
            $0.00 dollar leakage before enabling automated posting.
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
          Refresh
        </button>
      </div>

      {readiness && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
            <div className="text-xs text-slate-400">Comparisons Evaluated</div>
            <div className="mt-1 text-2xl font-semibold text-white">
              {readiness.total_comparisons}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
            <div className="text-xs text-slate-400">Decision Agreement</div>
            <div
              className={`mt-1 text-2xl font-semibold ${
                readiness.total_comparisons > 0 ? "text-emerald-300" : "text-slate-500"
              }`}
            >
              {readiness.total_comparisons > 0
                ? `${(readiness.decision_parity_rate * 100).toFixed(1)}%`
                : "—"}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
            <div className="text-xs text-slate-400">Exact GL Coding Match</div>
            <div
              className={`mt-1 text-2xl font-semibold ${
                readiness.total_comparisons > 0 ? "text-emerald-300" : "text-slate-500"
              }`}
            >
              {readiness.total_comparisons > 0
                ? `${(readiness.gl_exact_match_rate * 100).toFixed(1)}%`
                : "—"}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
            <div className="text-xs text-slate-400">Dollar Leakage Gate</div>
            <div
              className={`mt-1 text-2xl font-semibold ${
                Number(readiness.total_dollar_leakage) === 0 ? "text-emerald-300" : "text-rose-300"
              }`}
            >
              {formatMoney(readiness.total_dollar_leakage, "USD")}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
            <div className="text-xs text-slate-400">Promotion Status</div>
            <div className="mt-1.5">
              <span
                className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                  readiness.promotion_ready
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                }`}
              >
                {readiness.promotion_ready ? "Ready to Promote" : "Gate Not Met"}
              </span>
            </div>
          </div>
        </div>
      )}

      {/* Rollout Promotion Controls */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Rollout Policy Controls
        </h2>

        {readiness && readiness.blocking_reasons.length > 0 && (
          <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
            <div className="font-semibold text-amber-300">
              Automated Posting Gate Requirements Pending:
            </div>
            <ul className="mt-1 list-disc pl-4">
              {readiness.blocking_reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          </div>
        )}

        {feedback && (
          <div
            role="status"
            className={`mt-3 rounded-lg border px-4 py-2.5 text-xs ${
              feedback.kind === "ok"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                : "border-rose-500/40 bg-rose-500/10 text-rose-200"
            }`}
          >
            {feedback.text}
          </div>
        )}

        <div className="mt-4 grid gap-3 md:grid-cols-3">
          {ROLLOUT_OPTIONS.map((opt) => {
            const isSelected = selectedMode === opt.value;
            const isActiveSaved = summary?.current_rollout_mode === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                disabled={!canPromote}
                onClick={() => setSelectedMode(opt.value)}
                aria-pressed={isSelected}
                className={`rounded-lg border p-4 text-left transition disabled:cursor-not-allowed disabled:opacity-70 ${
                  isSelected
                    ? "border-emerald-400 bg-emerald-500/10 ring-1 ring-emerald-400/40"
                    : "border-slate-800 bg-slate-950/50 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="text-xs font-semibold text-white">{opt.label}</div>
                  {isActiveSaved ? (
                    <span className="rounded-full border border-emerald-400/50 bg-emerald-500/20 px-2 py-0.5 text-[10px] font-semibold text-emerald-200">
                      Active
                    </span>
                  ) : isSelected ? (
                    <span className="rounded-full border border-sky-400/50 bg-sky-500/20 px-2 py-0.5 text-[10px] font-semibold text-sky-200">
                      Selected
                    </span>
                  ) : null}
                </div>
                <p className="mt-1.5 text-[11px] leading-relaxed text-slate-300">
                  {opt.description}
                </p>
              </button>
            );
          })}
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <label className="flex items-center gap-2 text-xs text-slate-300">
            <input
              type="checkbox"
              disabled={!canPromote}
              checked={mirrorEnabled}
              onChange={(e) => setMirrorEnabled(e.target.checked)}
              className="rounded border-slate-600 bg-slate-950"
            />
            Mirror new reconciliation batches for parallel evaluation
          </label>

          {canPromote ? (
            <button
              type="button"
              disabled={saving}
              onClick={() => void handleSavePolicy()}
              className="rounded-md bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
            >
              {saving ? "Saving..." : "Save Rollout Policy"}
            </button>
          ) : (
            <span className="text-xs text-slate-400">
              Only a Controller or Administrator may modify rollout settings.
            </span>
          )}
        </div>
      </section>

      {/* Comparison Table */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Side-by-Side Comparison Log ({comparisons.length})
        </h2>
        {comparisons.length === 0 ? (
          <p className="mt-3 text-xs text-slate-500">
            No parallel comparisons recorded yet. Enable parallel mirroring above and run a
            reconciliation batch to populate comparisons.
          </p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Exception</th>
                  <th className="py-2 pr-3">Current Flow</th>
                  <th className="py-2 pr-3">Parallel Flow</th>
                  <th className="py-2 pr-3">Agreement</th>
                  <th className="py-2 pr-3">GL Match</th>
                  <th className="py-2 pr-3 text-right">Leakage</th>
                  <th className="py-2 text-right">Latency (ms)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-200">
                {comparisons.map((row) => (
                  <tr key={row.comparison_id}>
                    <td className="py-2 pr-3 font-mono text-slate-300">
                      {row.exception_id.slice(0, 10)}…
                    </td>
                    <td className="py-2 pr-3">{formatActionLabel(row.champion_decision)}</td>
                    <td className="py-2 pr-3">{formatActionLabel(row.challenger_decision)}</td>
                    <td className="py-2 pr-3">
                      <span
                        className={row.decision_match ? "text-emerald-300" : "text-rose-300"}
                      >
                        {row.decision_match ? "Match" : "Mismatch"}
                      </span>
                    </td>
                    <td className="py-2 pr-3">
                      <span className={row.gl_exact_match ? "text-emerald-300" : "text-rose-300"}>
                        {row.gl_exact_match ? "Exact" : "Diff"}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-right font-mono">
                      {formatMoney(row.dollar_leakage, "USD")}
                    </td>
                    <td className="py-2 text-right font-mono text-slate-400">
                      {row.champion_latency_ms} / {row.challenger_latency_ms}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
