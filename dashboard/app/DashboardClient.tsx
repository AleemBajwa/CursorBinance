"use client";

import { useCallback, useEffect, useState } from "react";
import { DashboardView } from "@/components/DashboardView";
import type { BotStatus } from "@/lib/types";

export default function DashboardClient() {
  const [data, setData] = useState<BotStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/status", { cache: "no-store" });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.message || `HTTP ${res.status}`);
      }
      setData((await res.json()) as BotStatus);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load");
    }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 15_000);
    return () => clearInterval(id);
  }, [load]);

  if (error) {
    return (
      <div className="dashboard">
        <div className="error-banner">
          Cannot read bot status: {error}
          <br />
          <small>Run the bot on this PC so bot/status.json updates.</small>
        </div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="dashboard" style={{ color: "#7d8aa0", padding: 24 }}>
        Loading strategist dashboard…
      </div>
    );
  }

  return <DashboardView data={data} />;
}
