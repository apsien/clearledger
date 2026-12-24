"use client";

import { useState } from "react";

import { ApiError, fetchAuditBundle, submitExceptionDecision } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import {
  formatActionLabel,
  formatExceptionType,
  formatMoney,
  formatStatusLabel,
  getStatusBannerMeta,
  statusBadgeClass,
} from "@/lib/format";
import type { ExceptionDetailResponse } from "@/lib/types";

interface ExceptionDetailProps {
  detail: ExceptionDetailResponse;
  onDecisionCompleted: () => Promise<void>;
}

export function ExceptionDetail({ detail, onDecisionCompleted }: ExceptionDetailProps) {
  const { token, user } = useAuth();
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const { exception: exc, audit_events: events } = detail;
  const res = exc.resolution_json || {};
  const proposal = res.proposal;
  const verdict = res.control_verdict;
  const citations = res.policy_citations ?? [];
  const proposedJe = proposal?.proposed_je;
  const disputeDraft = res.dispute_draft;

  const isControllerOrAdmin =
    user?.roles.includes("controller") || user?.roles.includes("admin") || false;
  const isReadOnly = user?.is_read_only ?? true;
  const requiresController =
    Boolean(verdict?.requires_controller) ||
    Boolean(verdict?.has_fraud_flag) ||
    Boolean(proposedJe);
  const canApprove =
    !isReadOnly &&
    exc.status === "pending_approval" &&
    (!requiresController || isControllerOrAdmin);

  const totalDebits = proposedJe
    ? proposedJe.lines.reduce((acc, ln) => acc + Number(ln.debit || 0), 0)
    : 0;
  const totalCredits = proposedJe
    ? proposedJe.lines.reduce((acc, ln) => acc + Number(ln.credit || 0), 0)
    : 0;
  const statusBanner = getStatusBannerMeta(exc.status);

  async function handleDecision(decision: "approve" | "reject" | "escalate") {
    if (!token) return;
    setSubmitting(true);
    setFeedback(null);
    try {
      const out = await submitExceptionDecision(token, exc.exception_id, {
        decision,
        notes: notes.trim(),
      });
      setNotes("");
      const jeNotice = out.posted_je_id ? ` Posted Journal Entry ${out.posted_je_id.slice(0, 8)}.` : "";
      setFeedback({
        kind: "ok",
        text: `Decision recorded (${formatStatusLabel(out.status)}).${jeNotice}`,
      });
      await onDecisionCompleted();
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "Failed to submit decision.",
      });
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDownloadBundle() {
    if (!token) return;
    try {
      const data = await fetchAuditBundle(token, exc.exception_id);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `audit-bundle-${exc.exception_id}.json`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "Unable to download audit bundle.",
      });
    }
  }

  return (
    <div className="space-y-5 rounded-xl border border-slate-800 bg-slate-900/80 p-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800 pb-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs font-semibold text-slate-200">
              Entity: {exc.entity_code}
            </span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${statusBadgeClass(
                exc.status,
              )}`}
            >
              {exc.status === "investigating" && (
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-sky-400" />
              )}
              {formatStatusLabel(exc.status)}
            </span>
            {verdict?.has_fraud_flag && (
              <span className="rounded-full border border-rose-500/40 bg-rose-500/15 px-2.5 py-0.5 text-xs font-semibold text-rose-300">
                Fraud / Control Hold
              </span>
            )}
          </div>
          <h2 className="mt-2 text-lg font-semibold text-white">
            {res.invoice_number || res.bank_ref || exc.exception_id.slice(0, 12)}
          </h2>
          <p className="mt-1 text-xs text-slate-300">
            <span className="text-slate-400">Exception Type: </span>
            {formatExceptionType(exc.exception_type)}
            <span className="text-slate-500"> · </span>
            <span className="text-slate-400">Purchase Order: </span>
            {res.po_number ? res.po_number : "None (Non-PO)"}
          </p>
        </div>

        <div className="text-right">
          <div className="text-xs uppercase tracking-wide text-slate-400">Variance Amount</div>
          <div className="mt-0.5 text-xl font-semibold text-white">
            {formatMoney(exc.variance_amount, exc.currency_code)}
          </div>
          <div className="text-[11px] text-slate-400">Currency: {exc.currency_code}</div>
        </div>
      </div>

      {/* Prominent Status Banner */}
      <div className={`rounded-lg border px-4 py-3 ${statusBanner.containerClass}`}>
        <div className="flex items-center gap-2 text-xs font-semibold">
          <span
            className={`h-2 w-2 rounded-full ${statusBanner.dotClass} ${
              statusBanner.pulse ? "animate-pulse" : ""
            }`}
          />
          <span>{statusBanner.headline}</span>
        </div>
        <p className="mt-1 text-xs opacity-90">{statusBanner.description}</p>
      </div>

      {/* Control / Fraud Hold Banners */}
      {verdict && (verdict.hard_blocks.length > 0 || verdict.escalations.length > 0) && (
        <div className="space-y-2">
          {verdict.hard_blocks.map((flag) => (
            <div
              key={flag.code}
              className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200"
            >
              <div className="font-semibold uppercase tracking-wide text-rose-300">
                Control Block: {flag.code.replace(/_/g, " ")}
              </div>
              <p className="mt-1">{flag.message}</p>
            </div>
          ))}
          {verdict.escalations.map((flag) => (
            <div
              key={flag.code}
              className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200"
            >
              <div className="font-semibold uppercase tracking-wide text-amber-300">
                Review Required: {flag.code.replace(/_/g, " ")}
              </div>
              <p className="mt-1">{flag.message}</p>
            </div>
          ))}
        </div>
      )}

      {/* Recommended Resolution */}
      <section className="rounded-lg border border-slate-800 bg-slate-950/60 p-4">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Recommended Action
          </h3>
          <span className="text-xs font-semibold text-emerald-300">
            {formatActionLabel(verdict?.effective_action || proposal?.proposed_action)}
          </span>
        </div>
        <p className="mt-2 text-sm leading-relaxed text-slate-200">
          {proposal?.rationale ||
            res.reason ||
            "Exception queued for automated accounting investigation and policy verification."}
        </p>
      </section>

      {/* Balanced Adjusting Journal Entry Preview */}
      {proposedJe && (
        <section className="rounded-lg border border-slate-800 bg-slate-950/60 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Adjusting Journal Entry Preview
            </h3>
            <span className="text-xs text-slate-400">
              Period: <strong className="text-slate-200">{proposedJe.period_code}</strong> ·
              Prepared by: <strong className="text-slate-200">{proposedJe.created_by}</strong>
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-300">{proposedJe.description}</p>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-3">#</th>
                  <th className="py-2 pr-3">GL Account</th>
                  <th className="py-2 pr-3">Line Memo</th>
                  <th className="py-2 pr-3 text-right">Debit</th>
                  <th className="py-2 text-right">Credit</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-200">
                {proposedJe.lines.map((ln) => (
                  <tr key={ln.line_number}>
                    <td className="py-2 pr-3 text-slate-400">{ln.line_number}</td>
                    <td className="py-2 pr-3 font-mono font-semibold text-emerald-300">
                      {ln.gl_account_code}
                    </td>
                    <td className="py-2 pr-3 text-slate-300">{ln.memo}</td>
                    <td className="py-2 pr-3 text-right font-mono">
                      {Number(ln.debit) > 0 ? formatMoney(ln.debit, exc.currency_code) : "—"}
                    </td>
                    <td className="py-2 text-right font-mono">
                      {Number(ln.credit) > 0 ? formatMoney(ln.credit, exc.currency_code) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot className="border-t border-slate-700 font-semibold text-white">
                <tr>
                  <td colSpan={3} className="py-2 pr-3 text-slate-300">
                    Balanced Entry Verification (Debits = Credits)
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-emerald-300">
                    {formatMoney(totalDebits, exc.currency_code)}
                  </td>
                  <td className="py-2 text-right font-mono text-emerald-300">
                    {formatMoney(totalCredits, exc.currency_code)}
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
        </section>
      )}

      {/* Vendor Dispute Preview */}
      {disputeDraft && (
        <section className="rounded-lg border border-sky-500/30 bg-sky-500/5 p-4">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-sky-300">
            Draft Vendor Dispute Notice
          </h3>
          <div className="mt-1.5 text-sm font-medium text-white">{disputeDraft.subject}</div>
          <p className="mt-1.5 whitespace-pre-wrap text-xs leading-relaxed text-slate-300">
            {disputeDraft.body_markdown}
          </p>
        </section>
      )}

      {/* Policy & Contract Citations */}
      {citations.length > 0 && (
        <section className="space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Applicable Policy &amp; Contract Citations
          </h3>
          <div className="grid gap-2">
            {citations.slice(0, 3).map((cit, idx) => (
              <div
                key={`${cit.doc_id ?? idx}-${cit.section_ref}`}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-slate-100">
                    {cit.title} — {cit.section_ref}
                  </span>
                  <span className="font-mono text-[11px] text-emerald-400">
                    v{cit.version}
                    {cit.effective_from ? ` · Eff. ${cit.effective_from}` : ""}
                    {cit.effective_to ? ` to ${cit.effective_to}` : " (Active)"}
                  </span>
                </div>
                {cit.snippet && <p className="mt-1.5 text-slate-300">{cit.snippet}</p>}
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Approval & Segregation of Duties Panel */}
      <section className="rounded-lg border border-slate-800 bg-slate-950/80 p-4">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Review &amp; Approval Controls
        </h3>

        {feedback && (
          <div
            role="status"
            className={`mt-3 rounded-md border px-3 py-2 text-xs ${
              feedback.kind === "ok"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                : "border-rose-500/40 bg-rose-500/10 text-rose-200"
            }`}
          >
            {feedback.text}
          </div>
        )}

        {exc.status !== "pending_approval" ? (
          <div className="mt-2 space-y-2 text-xs text-slate-300">
            {res.human_decision ? (
              <p>
                Reviewed by <strong className="text-white">{res.human_decision.approver}</strong> (
                {res.human_decision.approver_role}) — Decision:{" "}
                <strong className="text-white">{res.human_decision.decision}</strong>
                {res.posted_je_id ? ` · Posted JE: ${res.posted_je_id}` : ""}
              </p>
            ) : (
              <p>
                Current status is <strong>{formatStatusLabel(exc.status)}</strong>. Approval
                controls activate once an item is awaiting review.
              </p>
            )}
            {res.s3_bundle_key && (
              <button
                type="button"
                onClick={() => void handleDownloadBundle()}
                className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-1 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/20"
              >
                Download Audit Bundle (.json)
              </button>
            )}
          </div>
        ) : isReadOnly ? (
          <p className="mt-2 text-xs text-slate-400">
            Signed in as read-only Auditor. You can inspect all variance details, citations, and
            audit records, but cannot approve or modify accounting entries.
          </p>
        ) : (
          <div className="mt-3 space-y-3">
            {!canApprove && (
              <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                Controller sign-off is required for adjusting journal entries, fraud holds, and
                variances above your approval authority. Switch to a Controller account to approve,
                or reject/escalate this item below.
              </div>
            )}
            <div>
              <label htmlFor="decision-notes" className="block text-xs text-slate-400">
                Review Notes (recorded in audit log)
              </label>
              <textarea
                id="decision-notes"
                rows={2}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Add approval rationale or dispute/escalation context..."
                className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-emerald-500 focus:outline-none"
              />
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={submitting || !canApprove}
                onClick={() => void handleDecision("approve")}
                className="rounded-md bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {submitting ? "Processing..." : "Approve & Post"}
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleDecision("reject")}
                className="rounded-md border border-rose-500/50 bg-rose-500/10 px-4 py-1.5 text-xs font-semibold text-rose-200 transition hover:bg-rose-500/20 disabled:opacity-40"
              >
                Reject
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleDecision("escalate")}
                className="rounded-md border border-amber-500/50 bg-amber-500/10 px-4 py-1.5 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/20 disabled:opacity-40"
              >
                Escalate
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Chronological Audit Trail */}
      <section className="space-y-2">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Audit Activity ({events.length})
        </h3>
        {events.length === 0 ? (
          <p className="text-xs text-slate-500">No audit events recorded yet for this exception.</p>
        ) : (
          <ul className="space-y-1.5 text-xs">
            {events.map((ev) => (
              <li
                key={ev.event_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800 bg-slate-950/50 px-3 py-2"
              >
                <div>
                  <span className="font-medium text-slate-100">{ev.action.replace(/_/g, " ")}</span>
                  <span className="ml-2 text-slate-400">
                    by {ev.actor_id} ({ev.actor_role})
                  </span>
                </div>
                <div className="font-mono text-[11px] text-slate-500">
                  SHA-256: {ev.evidence_hash.slice(0, 12)}…
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
