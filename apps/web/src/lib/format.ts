import type { Role } from "./types";

export function formatMoney(amount: string | number, currency = "USD"): string {
  const numeric = typeof amount === "number" ? amount : Number(amount);
  if (Number.isNaN(numeric)) return `${amount} ${currency}`;
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(numeric);
  } catch {
    return `${numeric.toFixed(2)} ${currency}`;
  }
}

export function formatRoleLabel(role: Role | string): string {
  switch (role) {
    case "ap_clerk":
      return "AP Clerk";
    case "controller":
      return "Controller";
    case "auditor":
      return "Auditor (Read-Only)";
    case "admin":
      return "Administrator";
    default:
      return role;
  }
}

export function formatExceptionType(raw: string): string {
  const map: Record<string, string> = {
    price_variance: "Unit Price Variance",
    quantity_variance: "Quantity / Partial Receipt Variance",
    freight_surcharge: "Uncoded Freight Surcharge",
    tax_or_total_variance: "Tax or Total Variance",
    bank_settlement_variance: "Bank Settlement / FX or Discount Variance",
    unapplied_credit_memo: "Open Credit Memo Offset",
    unmatched_bank_settlement: "Unmatched Bank Settlement",
    lump_sum_remittance: "Lump-Sum Wire Remittance",
    missing_po: "Non-PO Invoice",
    closed_fiscal_period: "Closed Fiscal Period",
    currency_or_po_mismatch: "Currency or PO Mismatch",
    multi_po_or_sku_mismatch: "Multi-PO / SKU Mismatch",
    duplicate_invoice: "Duplicate / Near-Duplicate Invoice",
    split_invoice_structuring: "Split-Invoice Structuring Hold",
    suspicious_bank_change: "Recent Vendor Bank Change Hold",
    suspended_vendor: "Suspended Vendor Block",
    inactive_gl_account: "Inactive GL Account Block",
  };
  return map[raw] || raw.replace(/_/g, " ");
}

export function formatActionLabel(raw: string | undefined): string {
  switch (raw) {
    case "AUTO_MATCH_TOLERANCE":
      return "Match Within Tolerance";
    case "PROPOSE_AJE":
      return "Propose Adjusting Journal Entry";
    case "DRAFT_VENDOR_DISPUTE":
      return "Draft Vendor Dispute Notice";
    case "ESCALATE_FRAUD_OR_POLICY":
      return "Escalate for Control / Fraud Review";
    default:
      return raw ? raw.replace(/_/g, " ") : "Under Investigation";
  }
}

export function formatStatusLabel(raw: string): string {
  const map: Record<string, string> = {
    open: "Open",
    investigating: "Investigating",
    pending_approval: "Pending Approval",
    resolved: "Resolved",
    disputed: "Disputed",
    rejected: "Rejected",
    escalated: "Escalated",
  };
  return map[raw] || raw.replace(/_/g, " ");
}

export function statusBadgeClass(status: string): string {
  switch (status) {
    case "investigating":
      return "bg-sky-500/15 text-sky-300 border-sky-500/40";
    case "pending_approval":
      return "bg-amber-500/15 text-amber-300 border-amber-500/40";
    case "resolved":
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/40";
    case "disputed":
      return "bg-indigo-500/15 text-indigo-300 border-indigo-500/40";
    case "rejected":
    case "escalated":
      return "bg-rose-500/15 text-rose-300 border-rose-500/40";
    default:
      return "bg-slate-800/90 text-slate-300 border-slate-600";
  }
}

export function getStatusBannerMeta(status: string): {
  headline: string;
  description: string;
  containerClass: string;
  dotClass: string;
  pulse?: boolean;
} {
  switch (status) {
    case "open":
      return {
        headline: "Open — Queued for Investigation",
        description:
          "Waiting in the background queue for automated variance analysis, contract policy lookup, and control checks. Click Refresh shortly to check progress.",
        containerClass: "border-slate-600/80 bg-slate-800/70 text-slate-200",
        dotClass: "bg-slate-400",
      };
    case "investigating":
      return {
        headline: "Investigating — Analysis in Progress",
        description:
          "Actively reviewing purchase order, goods receipt, bank history, and active contract policies before preparing a recommendation.",
        containerClass: "border-sky-500/50 bg-sky-500/15 text-sky-100",
        dotClass: "bg-sky-400",
        pulse: true,
      };
    case "pending_approval":
      return {
        headline: "Pending Approval — Ready for Human Review",
        description:
          "Investigation and control checks are complete. Review the recommended action, cited contract clauses, and journal entry preview below.",
        containerClass: "border-amber-500/50 bg-amber-500/15 text-amber-100",
        dotClass: "bg-amber-400",
      };
    case "resolved":
      return {
        headline: "Resolved — Reconciled & Recorded",
        description:
          "Approved or matched within policy tolerance, with a tamper-evident audit trail recorded.",
        containerClass: "border-emerald-500/50 bg-emerald-500/15 text-emerald-100",
        dotClass: "bg-emerald-400",
      };
    case "disputed":
      return {
        headline: "Disputed — Vendor Notice Prepared",
        description:
          "Payment is held while a formal vendor billing dispute is issued with supporting contract citations.",
        containerClass: "border-indigo-500/50 bg-indigo-500/15 text-indigo-100",
        dotClass: "bg-indigo-400",
      };
    case "escalated":
    case "rejected":
      return {
        headline:
          status === "escalated"
            ? "Escalated — Control / Fraud Hold Active"
            : "Rejected — Held from Posting",
        description:
          "Automatic posting is blocked by accounting or fraud controls. Requires manual resolution before any payment or ledger entry.",
        containerClass: "border-rose-500/50 bg-rose-500/15 text-rose-100",
        dotClass: "bg-rose-400",
      };
    default:
      return {
        headline: formatStatusLabel(status),
        description: "Review exception details and audit activity below.",
        containerClass: "border-slate-700 bg-slate-800/60 text-slate-200",
        dotClass: "bg-slate-400",
      };
  }
}
