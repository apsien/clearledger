"use client";

import { useEffect, useMemo, useState } from "react";

import {
  ApiError,
  fetchExceptionDetail,
  fetchExceptions,
  triggerReconciliationRun,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import {
  formatExceptionType,
  formatMoney,
  formatStatusLabel,
  statusBadgeClass,
} from "@/lib/format";
import type { ExceptionDetailResponse, ReconciliationExceptionItem } from "@/lib/types";
import { ExceptionDetail } from "./ExceptionDetail";

type SortKey =
  | "action_needed"
  | "amount_desc"
  | "amount_asc"
  | "newest"
  | "oldest"
  | "type_asc";

const STATUS_PRIORITY: Record<string, number> = {
  pending_approval: 0,
  investigating: 1,
  open: 2,
  escalated: 3,
  disputed: 4,
  rejected: 5,
  resolved: 6,
};

interface ExceptionQueueProps {
  entityCode: string;
}

export function ExceptionQueue({ entityCode }: ExceptionQueueProps) {
  const { token, user } = useAuth();
  const [items, setItems] = useState<ReconciliationExceptionItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [sortBy, setSortBy] = useState<SortKey>("action_needed");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<ExceptionDetailResponse | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [runningBatch, setRunningBatch] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const [banner, setBanner] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      if (!token) return;
      try {
        const data = await fetchExceptions(token, {
          entity_code: entityCode || undefined,
          status: statusFilter || undefined,
          limit: 100,
        });
        if (!active) return;
        setItems(data);
        setSelectedId((prev) => {
          if (prev && data.some((item) => item.exception_id === prev)) return prev;
          return data[0]?.exception_id ?? null;
        });
      } catch (err) {
        if (!active) return;
        setBanner({
          kind: "error",
          text: err instanceof ApiError ? err.detail : "Unable to load exception queue.",
        });
      } finally {
        if (active) setLoadingList(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [token, entityCode, statusFilter, refreshTick]);

  useEffect(() => {
    let active = true;
    async function loadOne() {
      if (!token || !selectedId) return;
      try {
        const res = await fetchExceptionDetail(token, selectedId);
        if (active) setSelectedDetail(res);
      } catch (err) {
        if (active) {
          setBanner({
            kind: "error",
            text: err instanceof ApiError ? err.detail : "Unable to load exception details.",
          });
        }
      } finally {
        if (active) setLoadingDetail(false);
      }
    }
    void loadOne();
    return () => {
      active = false;
    };
  }, [token, selectedId, refreshTick]);

  function triggerRefresh() {
    setLoadingList(true);
    if (selectedId) setLoadingDetail(true);
    setRefreshTick((t) => t + 1);
  }

  async function handleRunReconciliation() {
    if (!token) return;
    setRunningBatch(true);
    setBanner(null);
    try {
      const res = await triggerReconciliationRun(token, {
        entity_code: entityCode || undefined,
      });
      setBanner({
        kind: "ok",
        text: `Matched ${res.total_reconciled} clean invoices automatically and routed ${res.total_exceptions} exceptions for review.`,
      });
      triggerRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "Reconciliation run failed.",
      });
    } finally {
      setRunningBatch(false);
    }
  }

  const sortedItems = useMemo(() => {
    const list = [...items];
    list.sort((a, b) => {
      const absA = Math.abs(Number(a.variance_amount) || 0);
      const absB = Math.abs(Number(b.variance_amount) || 0);
      const timeA = Date.parse(a.created_at) || 0;
      const timeB = Date.parse(b.created_at) || 0;

      switch (sortBy) {
        case "action_needed": {
          const prioA = STATUS_PRIORITY[a.status] ?? 99;
          const prioB = STATUS_PRIORITY[b.status] ?? 99;
          if (prioA !== prioB) return prioA - prioB;
          if (absB !== absA) return absB - absA;
          return timeB - timeA;
        }
        case "amount_desc":
          return absB - absA || timeB - timeA;
        case "amount_asc":
          return absA - absB || timeB - timeA;
        case "newest":
          return timeB - timeA;
        case "oldest":
          return timeA - timeB;
        case "type_asc": {
          const labelA = formatExceptionType(a.exception_type);
          const labelB = formatExceptionType(b.exception_type);
          return labelA.localeCompare(labelB) || absB - absA;
        }
      }
    });
    return list;
  }, [items, sortBy]);

  const pendingCount = items.filter((i) => i.status === "pending_approval").length;
  const resolvedCount = items.filter((i) => i.status === "resolved").length;
  const escalatedCount = items.filter(
    (i) => i.status === "escalated" || i.status === "rejected" || i.status === "disputed",
  ).length;

  return (
    <div className="space-y-5">
      {/* KPI Strip */}
      <div className="grid gap-3 sm:grid-cols-4">
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Items in Queue</div>
          <div className="mt-1 text-2xl font-semibold text-white">{items.length}</div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Pending Approval</div>
          <div className="mt-1 text-2xl font-semibold text-amber-300">{pendingCount}</div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Resolved</div>
          <div className="mt-1 text-2xl font-semibold text-emerald-300">{resolvedCount}</div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs text-slate-400">Disputed / Escalated</div>
          <div className="mt-1 text-2xl font-semibold text-rose-300">{escalatedCount}</div>
        </div>
      </div>

      {/* Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/70 px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-slate-400">
            <span>Status</span>
            <select
              value={statusFilter}
              onChange={(e) => {
                setLoadingList(true);
                setStatusFilter(e.target.value);
              }}
              className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
            >
              <option value="">All Statuses</option>
              <option value="pending_approval">Pending Approval</option>
              <option value="open">Open</option>
              <option value="investigating">Investigating</option>
              <option value="resolved">Resolved</option>
              <option value="disputed">Disputed</option>
              <option value="escalated">Escalated</option>
              <option value="rejected">Rejected</option>
            </select>
          </label>
          <label className="flex items-center gap-2 text-xs text-slate-400">
            <span>Sort by</span>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortKey)}
              className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
            >
              <option value="action_needed">Action Needed First</option>
              <option value="amount_desc">Amount: High to Low</option>
              <option value="amount_asc">Amount: Low to High</option>
              <option value="newest">Newest First</option>
              <option value="oldest">Oldest First</option>
              <option value="type_asc">Exception Type (A–Z)</option>
            </select>
          </label>
          <button
            type="button"
            onClick={triggerRefresh}
            className="rounded-md border border-slate-700 px-3 py-1 text-xs text-slate-200 transition hover:border-slate-500"
          >
            Refresh
          </button>
        </div>

        {!user?.is_read_only && (
          <button
            type="button"
            disabled={runningBatch}
            onClick={() => void handleRunReconciliation()}
            className="rounded-md bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
          >
            {runningBatch
              ? "Running Matching Batch..."
              : entityCode
                ? `Run Reconciliation (${entityCode})`
                : "Run Reconciliation (All Entities)"}
          </button>
        )}
      </div>

      {banner && (
        <div
          role="status"
          className={`rounded-lg border px-4 py-2.5 text-xs ${
            banner.kind === "ok"
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
              : "border-rose-500/40 bg-rose-500/10 text-rose-200"
          }`}
        >
          {banner.text}
        </div>
      )}

      {/* Split Pane */}
      <div className="grid gap-5 lg:grid-cols-12">
        <div className="space-y-2.5 lg:col-span-5">
          <div className="flex items-center justify-between px-1">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Exceptions Queue ({sortedItems.length})
            </h3>
            <span className="text-[11px] text-slate-400">Select an item to inspect</span>
          </div>
          {loadingList ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-xs text-slate-400">
              Loading exception queue...
            </div>
          ) : sortedItems.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-xs text-slate-400">
              No exceptions match the selected filter.{" "}
              {!user?.is_read_only &&
                "Click Run Reconciliation above to process open invoices and bank transactions."}
            </div>
          ) : (
            <div className="max-h-[70vh] space-y-2 overflow-y-auto pr-1">
              {sortedItems.map((item) => {
                const isSelected = item.exception_id === selectedId;
                const refLabel =
                  item.resolution_json?.invoice_number ||
                  item.resolution_json?.bank_ref ||
                  item.exception_id.slice(0, 10);
                return (
                  <button
                    key={item.exception_id}
                    type="button"
                    onClick={() => {
                      setLoadingDetail(true);
                      setSelectedId(item.exception_id);
                    }}
                    className={`w-full rounded-lg border p-3.5 text-left transition ${
                      isSelected
                        ? "border-emerald-500/70 bg-slate-900 ring-1 ring-emerald-500/30"
                        : "border-slate-800 bg-slate-900/50 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-white">{refLabel}</span>
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium ${statusBadgeClass(
                          item.status,
                        )}`}
                      >
                        {item.status === "investigating" && (
                          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-sky-400" />
                        )}
                        {formatStatusLabel(item.status)}
                      </span>
                    </div>
                    <div className="mt-1.5 text-xs text-slate-200">
                      <span className="text-[11px] text-slate-400">Type: </span>
                      {formatExceptionType(item.exception_type)}
                    </div>
                    <div className="mt-2 flex items-center justify-between text-[11px] text-slate-400">
                      <span>
                        Entity: <span className="font-medium text-slate-300">{item.entity_code}</span>
                      </span>
                      <span>
                        Variance:{" "}
                        <span className="font-mono font-medium text-slate-100">
                          {formatMoney(item.variance_amount, item.currency_code)}
                        </span>
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="space-y-2.5 lg:col-span-7">
          <div className="flex items-center justify-between px-1">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Exception Details
            </h3>
            <span className="text-[11px] text-slate-400">
              Evidence, policy citations &amp; approval controls
            </span>
          </div>
          {loadingDetail ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-xs text-slate-400">
              Loading exception details...
            </div>
          ) : selectedId && selectedDetail ? (
            <ExceptionDetail
              detail={selectedDetail}
              onDecisionCompleted={async () => {
                triggerRefresh();
              }}
            />
          ) : (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-xs text-slate-400">
              Select an exception from the inbox to inspect variances, applicable contract clauses,
              and approval controls.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
