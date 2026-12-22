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
    case "pending_approval":
      return "bg-amber-500/15 text-amber-300 border-amber-500/30";
    case "resolved":
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
    case "disputed":
      return "bg-sky-500/15 text-sky-300 border-sky-500/30";
    case "rejected":
    case "escalated":
      return "bg-rose-500/15 text-rose-300 border-rose-500/30";
    default:
      return "bg-slate-700/60 text-slate-300 border-slate-600";
  }
}
