"use client";

import { useState } from "react";

import { AppShell, type WorkspaceTab } from "@/components/AppShell";
import { ExceptionQueue } from "@/components/ExceptionQueue";
import { JournalEntriesView } from "@/components/JournalEntriesView";
import { SignInView } from "@/components/SignInView";
import { useAuth } from "@/lib/auth";

export default function HomePage() {
  const { user, loading } = useAuth();
  const [entityCode, setEntityCode] = useState("");
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("queue");

  if (loading) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 text-sm text-slate-400">
        Loading ClearLedger workspace...
      </main>
    );
  }

  if (!user) {
    return <SignInView />;
  }

  return (
    <AppShell
      entityCode={entityCode}
      onEntityChange={setEntityCode}
      activeTab={activeTab}
      onTabChange={setActiveTab}
    >
      {activeTab === "queue" ? (
        <ExceptionQueue entityCode={entityCode} />
      ) : (
        <JournalEntriesView entityCode={entityCode} />
      )}
    </AppShell>
  );
}
