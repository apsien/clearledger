"use client";

import { useEffect, useState } from "react";

import { fetchJournalEntries } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatMoney } from "@/lib/format";
import type { JournalEntryItem } from "@/lib/types";

export function JournalEntriesView({ entityCode }: { entityCode: string }) {
  const { token } = useAuth();
  const [entries, setEntries] = useState<JournalEntryItem[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    async function load() {
      if (!token) return;
      setLoading(true);
      try {
        const data = await fetchJournalEntries(token, entityCode || undefined);
        if (active) setEntries(data);
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [token, entityCode]);

  if (loading) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-xs text-slate-400">
        Loading journal entries...
      </div>
    );
  }

  if (entries.length === 0) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-xs text-slate-400">
        No adjusting journal entries have been posted yet. Approve an exception with a proposed
        journal entry from the Exception Review Queue to see it recorded here.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {entries.map((je) => {
        const currency = je.entity_code === "EU-SUB" ? "EUR" : "USD";
        return (
          <div
            key={je.je_id}
            className="rounded-xl border border-slate-800 bg-slate-900/80 p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div>
                <div className="flex items-center gap-2">
                  <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-200">
                    {je.entity_code}
                  </span>
                  <span className="font-mono text-xs text-slate-400">Period {je.period_code}</span>
                  <span className="rounded-full border border-emerald-500/30 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                    {je.status}
                  </span>
                </div>
                <div className="mt-1.5 text-sm font-semibold text-white">{je.description}</div>
              </div>
              <div className="text-right text-xs text-slate-400">
                <div>
                  Prepared by: <strong className="text-slate-200">{je.created_by}</strong>
                </div>
                <div>
                  Approved by:{" "}
                  <strong className="text-emerald-300">{je.approved_by ?? "Pending"}</strong>
                </div>
              </div>
            </div>
            <table className="mt-3 w-full text-left text-xs">
              <thead className="text-slate-400">
                <tr>
                  <th className="py-1.5 pr-3">GL Account</th>
                  <th className="py-1.5 pr-3">Memo</th>
                  <th className="py-1.5 pr-3 text-right">Debit</th>
                  <th className="py-1.5 text-right">Credit</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-slate-200">
                {je.lines.map((ln) => (
                  <tr key={ln.je_line_id}>
                    <td className="py-1.5 pr-3 font-mono text-emerald-300">{ln.gl_account_code}</td>
                    <td className="py-1.5 pr-3 text-slate-300">{ln.memo}</td>
                    <td className="py-1.5 pr-3 text-right font-mono">
                      {Number(ln.debit) > 0 ? formatMoney(ln.debit, currency) : "—"}
                    </td>
                    <td className="py-1.5 text-right font-mono">
                      {Number(ln.credit) > 0 ? formatMoney(ln.credit, currency) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}
