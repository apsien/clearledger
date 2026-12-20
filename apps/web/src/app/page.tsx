export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-4xl flex-col justify-center px-6 py-16">
      <p className="text-xs font-semibold uppercase tracking-widest text-emerald-400">
        ClearLedger
      </p>
      <h1 className="mt-3 text-4xl font-semibold tracking-tight text-white">
        Autonomous Financial Reconciliation &amp; Controls Platform
      </h1>
      <p className="mt-4 max-w-2xl text-base text-slate-300">
        Process and reconcile purchase orders, goods receipts, invoices, and bank
        payments across your finance systems—catching variances, enforcing
        accounting controls, and generating audit-ready trails.
      </p>
      <div className="mt-8 grid gap-4 sm:grid-cols-3">
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs font-medium uppercase text-slate-400">
            Reconciliation
          </div>
          <div className="mt-1 text-sm text-slate-200">
            Tier-1 exact matching &amp; Tier-2 exception investigation
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs font-medium uppercase text-slate-400">
            Controls &amp; Audit
          </div>
          <div className="mt-1 text-sm text-slate-200">
            Segregation of duties, balanced JEs, immutable SOX bundles
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
          <div className="text-xs font-medium uppercase text-slate-400">
            Shadow Mode
          </div>
          <div className="mt-1 text-sm text-slate-200">
            Run reconciliations in parallel without affecting live ledgers,
            comparing results against your current process before rollout.
          </div>
        </div>
      </div>
    </main>
  );
}
