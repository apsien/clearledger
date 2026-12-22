"use client";

import { useEffect, useState } from "react";

import { ApiError, fetchAuditBundle, fetchAuditEvents } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AuditEventItem } from "@/lib/types";

function formatAuditAction(action: string): string {
  const map: Record<string, string> = {
    tier1_reconciled: "Automatic Match",
    tier1_exception_routed: "Exception Routed",
    tier2_awaiting_hitl: "Queued for Approval",
    tier2_auto_posted: "Guardrailed Auto-Post",
    hitl_approve: "Approved by Reviewer",
    hitl_reject: "Rejected by Reviewer",
    hitl_escalate: "Escalated by Reviewer",
    rollout_mode_updated: "Rollout Policy Updated",
  };
  return map[action] || action.replace(/_/g, " ");
}

export function AuditTrailView({ entityCode }: { entityCode: string }) {
  const { token } = useAuth();
  const [events, setEvents] = useState<AuditEventItem[]>([]);
  const [actionFilter, setActionFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshTick, setRefreshTick] = useState(0);
  const [selectedEvent, setSelectedEvent] = useState<AuditEventItem | null>(null);
  const [bundlePreview, setBundlePreview] = useState<Record<string, unknown> | null>(null);
  const [bundleError, setBundleError] = useState<string | null>(null);
  const [loadingBundle, setLoadingBundle] = useState(false);

  useEffect(() => {
    let active = true;
    async function load() {
      if (!token) return;
      try {
        const data = await fetchAuditEvents(token, {
          entity_code: entityCode || undefined,
          action: actionFilter || undefined,
          limit: 150,
        });
        if (!active) return;
        setEvents(data);
        setSelectedEvent((prev) => {
          if (prev && data.some((ev) => ev.event_id === prev.event_id)) return prev;
          return data[0] ?? null;
        });
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [token, entityCode, actionFilter, refreshTick]);

  async function handleInspectBundle(exceptionId: string, download: boolean) {
    if (!token) return;
    setLoadingBundle(true);
    setBundleError(null);
    try {
      const data = await fetchAuditBundle(token, exceptionId);
      setBundlePreview(data);
      if (download) {
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `audit-bundle-${exceptionId}.json`;
        link.click();
        URL.revokeObjectURL(url);
      }
    } catch (err) {
      setBundleError(err instanceof ApiError ? err.detail : "Unable to load audit bundle.");
    } finally {
      setLoadingBundle(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/70 px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-slate-400">
            <span>Activity</span>
            <select
              value={actionFilter}
              onChange={(e) => {
                setLoading(true);
                setActionFilter(e.target.value);
              }}
              className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
            >
              <option value="">All Audit Events</option>
              <option value="hitl_approve">Approved by Reviewer</option>
              <option value="hitl_reject">Rejected by Reviewer</option>
              <option value="hitl_escalate">Escalated by Reviewer</option>
              <option value="tier2_awaiting_hitl">Queued for Approval</option>
              <option value="tier1_reconciled">Automatic Match</option>
              <option value="tier1_exception_routed">Exception Routed</option>
              <option value="rollout_mode_updated">Rollout Policy Updated</option>
            </select>
          </label>
          <button
            type="button"
            onClick={() => {
              setLoading(true);
              setRefreshTick((t) => t + 1);
            }}
            className="rounded-md border border-slate-700 px-3 py-1 text-xs text-slate-200 transition hover:border-slate-500"
          >
            Refresh
          </button>
        </div>
        <span className="text-xs text-slate-400">
          {events.length} immutable SOX audit record(s)
        </span>
      </div>

      <div className="grid gap-5 lg:grid-cols-12">
        <div className="lg:col-span-7">
          {loading ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-xs text-slate-400">
              Loading audit trail...
            </div>
          ) : events.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-xs text-slate-400">
              No audit events recorded for the current filter.
            </div>
          ) : (
            <div className="max-h-[70vh] space-y-2 overflow-y-auto pr-1">
              {events.map((ev) => {
                const isSelected = selectedEvent?.event_id === ev.event_id;
                return (
                  <button
                    key={ev.event_id}
                    type="button"
                    onClick={() => {
                      setSelectedEvent(ev);
                      setBundlePreview(null);
                      setBundleError(null);
                    }}
                    className={`w-full rounded-lg border p-3.5 text-left transition ${
                      isSelected
                        ? "border-emerald-500/60 bg-slate-900"
                        : "border-slate-800 bg-slate-900/50 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-white">
                        {formatAuditAction(ev.action)}
                      </span>
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                        {ev.entity_code}
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                      <span>
                        Actor: <strong className="text-slate-200">{ev.actor_id}</strong> (
                        {ev.actor_role})
                      </span>
                      <span>{new Date(ev.created_at).toLocaleString()}</span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] text-slate-500">
                      <span>SHA-256: {ev.evidence_hash.slice(0, 16)}…</span>
                      {ev.s3_bundle_key && (
                        <span className="text-emerald-400">Audit Bundle Archived</span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="lg:col-span-5">
          {selectedEvent ? (
            <div className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/80 p-5">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  {formatAuditAction(selectedEvent.action)}
                </h2>
                <p className="mt-1 font-mono text-[11px] text-slate-400">
                  Hash: {selectedEvent.evidence_hash}
                </p>
              </div>

              {selectedEvent.exception_id && selectedEvent.s3_bundle_key && (
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={loadingBundle}
                    onClick={() =>
                      void handleInspectBundle(selectedEvent.exception_id as string, false)
                    }
                    className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                  >
                    {loadingBundle ? "Loading..." : "Inspect Archived Bundle"}
                  </button>
                  <button
                    type="button"
                    disabled={loadingBundle}
                    onClick={() =>
                      void handleInspectBundle(selectedEvent.exception_id as string, true)
                    }
                    className="rounded-md bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                  >
                    Download JSON
                  </button>
                </div>
              )}

              {bundleError && (
                <div className="rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                  {bundleError}
                </div>
              )}

              <div>
                <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  {bundlePreview ? "Archived SOX Audit Bundle (JSON)" : "Event Evidence Payload"}
                </div>
                <pre className="mt-2 max-h-[50vh] overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-200">
                  {JSON.stringify(bundlePreview ?? selectedEvent.payload_json, null, 2)}
                </pre>
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-xs text-slate-400">
              Select an audit event to inspect its cryptographic hash, payload, and archived audit
              bundle.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
