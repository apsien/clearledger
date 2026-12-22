"use client";

import { useState, type FormEvent } from "react";

import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatRoleLabel } from "@/lib/format";

export function SignInView() {
  const { personas, demoModeAvailable, signIn, quickSignIn } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await signIn(username.trim(), password);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Sign-in failed. Check API connectivity.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleQuickSignIn(personaUsername: string) {
    setError(null);
    setSubmitting(true);
    try {
      await quickSignIn(personaUsername);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to sign in with demo account.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col justify-center px-6 py-12">
      <div className="mb-8">
        <p className="text-xs font-semibold uppercase tracking-widest text-emerald-400">
          ClearLedger
        </p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">
          Autonomous Financial Reconciliation &amp; Controls Platform
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-slate-300">
          Process and reconcile purchase orders, goods receipts, vendor invoices, and bank
          settlements—reviewing variances, enforcing accounting controls, and preserving complete
          audit trails.
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="mb-6 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200"
        >
          {error}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-5">
        <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-6 lg:col-span-2">
          <h2 className="text-base font-semibold text-white">Sign In</h2>
          <p className="mt-1 text-xs text-slate-400">
            Enter your account credentials to open the reconciliation workspace.
          </p>
          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            <div>
              <label htmlFor="username" className="block text-xs font-medium text-slate-300">
                Username
              </label>
              <input
                id="username"
                type="text"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="priya.controller"
                className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-emerald-500 focus:outline-none"
              />
            </div>
            <div>
              <label htmlFor="password" className="block text-xs font-medium text-slate-300">
                Password
              </label>
              <input
                id="password"
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter password"
                className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-emerald-500 focus:outline-none"
              />
            </div>
            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
            >
              {submitting ? "Signing in..." : "Sign In"}
            </button>
          </form>
        </section>

        {demoModeAvailable && (
          <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-6 lg:col-span-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-white">Demo Accounts</h2>
              <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-300">
                Non-Production Mode
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-400">
              Select a role below to explore ClearLedger with realistic permissions and segregation
              of duties.
            </p>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {personas.map((persona) => (
                <div
                  key={persona.username}
                  className="flex flex-col justify-between rounded-lg border border-slate-800 bg-slate-950/70 p-4"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-white">
                        {persona.display_name}
                      </span>
                      <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-200">
                        {formatRoleLabel(persona.role)}
                      </span>
                    </div>
                    <p className="mt-0.5 font-mono text-xs text-slate-400">{persona.username}</p>
                    <p className="mt-2 text-xs leading-relaxed text-slate-300">
                      {persona.description}
                    </p>
                  </div>
                  <div className="mt-4">
                    {persona.uses_shared_demo_password ? (
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={() => void handleQuickSignIn(persona.username)}
                        className="w-full rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/20 disabled:opacity-50"
                      >
                        Sign in as {persona.display_name}
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          setUsername(persona.username);
                          setPassword("");
                        }}
                        className="w-full rounded-md border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-xs font-medium text-slate-300 transition hover:border-slate-500"
                      >
                        Requires admin password (enter on left)
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}
      </div>
    </main>
  );
}
