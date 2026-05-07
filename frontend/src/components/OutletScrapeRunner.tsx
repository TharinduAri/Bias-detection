"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchOutlets,
  fetchPipelineStatus,
  OutletData,
  PipelineStatus,
  ScrapeMethod,
  triggerOutletScrape,
} from "@/lib/api";

const POLL_MS = 1500;

const METHOD_OPTIONS: Array<{ value: ScrapeMethod; label: string }> = [
  { value: "auto", label: "Auto (recommended)" },
  { value: "playwright", label: "Playwright-first" },
  { value: "http", label: "HTTP only" },
];

export default function OutletScrapeRunner() {
  const [outlets, setOutlets] = useState<OutletData[]>([]);
  const [selectedOutlet, setSelectedOutlet] = useState("");
  const [selectedMethod, setSelectedMethod] = useState<ScrapeMethod>("auto");
  const [daysBack, setDaysBack] = useState("28");
  const [isLoadingOutlets, setIsLoadingOutlets] = useState(false);
  const [isStarting, setIsStarting] = useState(false);
  const [message, setMessage] = useState<{ text: string; type: "success" | "error" } | null>(null);
  const [pipelineStatus, setPipelineStatus] = useState<PipelineStatus | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopPolling = useCallback(() => {
    if (pollRef.current !== null) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const startPolling = useCallback(() => {
    stopPolling();
    pollRef.current = setInterval(async () => {
      try {
        const status = await fetchPipelineStatus();
        setPipelineStatus(status);
        if (status.status === "done" || status.status === "error") {
          stopPolling();
        }
      } catch {
        // Ignore transient polling failures.
      }
    }, POLL_MS);
  }, [stopPolling]);

  useEffect(() => {
    const loadOutlets = async () => {
      setIsLoadingOutlets(true);
      try {
        const rows = await fetchOutlets();
        setOutlets(rows);
        setSelectedOutlet((current) => current || rows[0]?.name || "");
      } catch (error) {
        setMessage({
          text: error instanceof Error ? error.message : "Failed to load outlets.",
          type: "error",
        });
      } finally {
        setIsLoadingOutlets(false);
      }
    };

    loadOutlets();
    return () => stopPolling();
  }, [stopPolling]);

  const onRun = async () => {
    if (!selectedOutlet) {
      setMessage({ text: "Select an outlet first.", type: "error" });
      return;
    }

    const parsedDaysBack = Number.parseInt(daysBack, 10);
    if (!Number.isFinite(parsedDaysBack) || parsedDaysBack <= 0) {
      setMessage({ text: "Days back must be a positive number.", type: "error" });
      return;
    }

    setMessage(null);
    setIsStarting(true);
    try {
      const res = await triggerOutletScrape(selectedOutlet, selectedMethod, parsedDaysBack);
      setMessage({ text: res.message, type: "success" });
      const initial = await fetchPipelineStatus().catch(() => null);
      setPipelineStatus(initial);
      startPolling();
    } catch (error) {
      setMessage({
        text: error instanceof Error ? error.message : "Failed to start outlet scrape.",
        type: "error",
      });
    } finally {
      setIsStarting(false);
    }
  };

  return (
    <div className="w-full max-w-3xl rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-gray-900 p-4 shadow-sm">
      <div className="mb-3">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
          Scrape Single Outlet
        </h3>
        <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
          Pick an outlet and method, then run scraping one outlet at a time.
        </p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
        <label className="md:col-span-2">
          <span className="mb-1 block text-xs font-medium text-slate-600 dark:text-slate-300">Outlet</span>
          <select
            value={selectedOutlet}
            onChange={(e) => setSelectedOutlet(e.target.value)}
            disabled={isLoadingOutlets || isStarting || outlets.length === 0}
            className="w-full rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm text-slate-900 dark:text-slate-100"
          >
            {outlets.length === 0 ? (
              <option value="">No outlets found</option>
            ) : (
              outlets.map((outlet) => (
                <option key={outlet.id} value={outlet.name}>
                  {outlet.name}
                </option>
              ))
            )}
          </select>
        </label>

        <label>
          <span className="mb-1 block text-xs font-medium text-slate-600 dark:text-slate-300">Method</span>
          <select
            value={selectedMethod}
            onChange={(e) => setSelectedMethod(e.target.value as ScrapeMethod)}
            disabled={isStarting}
            className="w-full rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm text-slate-900 dark:text-slate-100"
          >
            {METHOD_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>

        <label>
          <span className="mb-1 block text-xs font-medium text-slate-600 dark:text-slate-300">Days Back</span>
          <input
            type="number"
            min={1}
            value={daysBack}
            onChange={(e) => setDaysBack(e.target.value)}
            disabled={isStarting}
            className="w-full rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm text-slate-900 dark:text-slate-100"
          />
        </label>
      </div>

      <div className="mt-3 flex items-center gap-3">
        <button
          onClick={onRun}
          disabled={isStarting || isLoadingOutlets || outlets.length === 0}
          className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {isStarting ? "Starting..." : "Scrape Selected Outlet"}
        </button>
        {message && (
          <span
            className={`text-xs ${
              message.type === "success"
                ? "text-emerald-600 dark:text-emerald-400"
                : "text-red-600 dark:text-red-400"
            }`}
          >
            {message.text}
          </span>
        )}
      </div>

      {pipelineStatus && (
        <div className="mt-4 rounded-md border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/50 p-3">
          <div className="text-xs text-slate-600 dark:text-slate-300">
            Status: <span className="font-semibold">{pipelineStatus.status}</span>
          </div>
          {pipelineStatus.logs.length > 0 && (
            <pre className="mt-2 max-h-28 overflow-y-auto whitespace-pre-wrap text-[11px] text-slate-700 dark:text-slate-300">
              {pipelineStatus.logs.slice(-6).join("\n")}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
