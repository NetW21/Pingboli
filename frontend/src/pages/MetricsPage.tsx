import React, { useEffect, useState } from 'react';
import { RefreshCw, Save } from 'lucide-react';
import type { MetricsSummary } from '../types';

export const MetricsPage: React.FC = () => {
  const [metrics, setMetrics] = useState<MetricsSummary | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [baselineInput, setBaselineInput] = useState('4.0');
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState('');
  const [showAllTurns, setShowAllTurns] = useState(false);

  const loadMetrics = async () => {
    setLoadError(false);
    try {
      const res = await fetch('/api/metrics');
      if (!res.ok) {
        setLoadError(true);
        return;
      }
      const data: MetricsSummary = await res.json();
      setMetrics(data);
      setBaselineInput(String(data.manual_baseline_minutes));
    } catch {
      setLoadError(true);
    }
  };

  useEffect(() => {
    void loadMetrics();
  }, []);

  const handleSaveBaseline = async (e: React.FormEvent) => {
    e.preventDefault();
    const num = parseFloat(baselineInput);
    if (Number.isNaN(num) || num < 0.5 || num > 60) return;
    setSaving(true);
    try {
      const res = await fetch('/api/metrics/baseline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ manual_baseline_minutes: num }),
      });
      if (res.ok) {
        await loadMetrics();
        setSavedNotice('Saved');
        setTimeout(() => setSavedNotice(''), 2500);
      }
    } finally {
      setSaving(false);
    }
  };

  if (loadError) {
    return (
      <main className="max-w-3xl mx-auto px-4 py-12 flex flex-col items-start gap-4">
        <p className="text-base text-red-600 dark:text-red-400">
          Metrics could not be loaded right now.
        </p>
        <button
          type="button"
          onClick={() => void loadMetrics()}
          className="min-h-[48px] px-5 py-3 text-base font-semibold rounded-xl bg-sky-600 text-white cursor-pointer"
        >
          Retry
        </button>
      </main>
    );
  }

  if (!metrics) {
    return (
      <main className="max-w-3xl mx-auto w-full px-4 py-8 flex flex-col gap-6" aria-label="Loading metrics">
        <div className="h-10 w-48 rounded-xl bg-slate-200 dark:bg-slate-800 anim-skeleton" />
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {[0, 1, 2, 3].map((k) => (
            <div
              key={k}
              className="h-32 rounded-2xl bg-slate-200/80 dark:bg-slate-900 border border-slate-200 dark:border-slate-800 anim-skeleton"
            />
          ))}
        </div>
        <div className="h-44 rounded-2xl bg-slate-200/80 dark:bg-slate-900 border border-slate-200 dark:border-slate-800 anim-skeleton" />
      </main>
    );
  }

  const visibleTurns = showAllTurns ? metrics.turns : metrics.turns.slice(0, 3);

  return (
    <main className="max-w-3xl mx-auto w-full px-4 py-8 flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-[32px] leading-tight font-semibold text-slate-900 dark:text-slate-100">
          Debug &amp; Metrics
        </h1>
        <button
          type="button"
          onClick={() => void loadMetrics()}
          className="min-h-[48px] inline-flex items-center gap-2 px-4 py-3 text-base font-semibold rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-100 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer"
        >
          <RefreshCw className="w-4 h-4" />
          Refresh
        </button>
      </div>

      {/* Key Metrics */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5">
          <div className="text-base text-slate-500 dark:text-slate-400">Avg Latency</div>
          <div className="text-[32px] leading-tight font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100 mt-1">
            {metrics.avg_latency_ms.toFixed(0)}ms
          </div>
          <div className="text-base text-slate-500 dark:text-slate-400 mt-1">
            P95 {metrics.p95_latency_ms.toFixed(0)}ms · {metrics.total_turns} turns
          </div>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5">
          <div className="text-base text-slate-500 dark:text-slate-400">Tool Success</div>
          <div className="text-[32px] leading-tight font-semibold font-mono tabular-nums text-emerald-600 dark:text-emerald-400 mt-1">
            {metrics.tool_success_rate_pct.toFixed(0)}%
          </div>
          <div className="text-base text-slate-500 dark:text-slate-400 mt-1">
            {metrics.interruption_count} interrupts · {metrics.confirmed_writes} confirmed
          </div>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5">
          <div className="text-base text-slate-500 dark:text-slate-400">Time Saved</div>
          <div className="text-[32px] leading-tight font-semibold font-mono tabular-nums text-sky-600 dark:text-sky-400 mt-1">
            {metrics.speedup_pct.toFixed(0)}%
          </div>
          <div className="text-base text-slate-500 dark:text-slate-400 mt-1">
            {metrics.avg_task_duration_sec.toFixed(1)}s vs {metrics.manual_baseline_minutes.toFixed(1)}m manual
          </div>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5">
          <div className="text-base text-slate-500 dark:text-slate-400">Cost / Turn</div>
          <div className="text-[32px] leading-tight font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100 mt-1">
            ${metrics.cost_per_interaction_usd.toFixed(4)}
          </div>
          <div className="text-base text-slate-500 dark:text-slate-400 mt-1">
            {metrics.total_input_tokens}/{metrics.total_output_tokens} tok
          </div>
        </div>
      </div>

      {/* Editable Baseline */}
      <form
        onSubmit={handleSaveBaseline}
        className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4"
      >
        <label htmlFor="baseline-min" className="text-base font-semibold text-slate-900 dark:text-slate-100">
          Manual baseline (minutes)
        </label>
        <div className="flex items-center gap-3">
          <input
            id="baseline-min"
            type="number"
            step="0.5"
            min="0.5"
            max="60"
            value={baselineInput}
            onChange={(e) => setBaselineInput(e.target.value)}
            className="w-24 min-h-[48px] px-3 py-2 text-base font-mono tabular-nums rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-700 text-slate-900 dark:text-slate-100"
          />
          <button
            type="submit"
            disabled={saving}
            className="min-h-[48px] inline-flex items-center gap-2 px-5 py-3 text-base font-semibold rounded-xl bg-sky-600 hover:bg-sky-700 text-white cursor-pointer"
          >
            <Save className="w-4 h-4" />
            Save
          </button>
          {savedNotice && (
            <span className="text-base font-semibold text-emerald-600 dark:text-emerald-400">
              {savedNotice}
            </span>
          )}
        </div>
      </form>

      {/* Recent Turns Cards (3 rows + View all) */}
      <section className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 flex flex-col gap-3">
        <h2 className="text-xl font-semibold text-slate-900 dark:text-slate-100">
          Recent Turns
        </h2>
        {visibleTurns.length === 0 ? (
          <p className="text-base text-slate-500 dark:text-slate-400">
            No turns logged yet.
          </p>
        ) : (
          <div className="flex flex-col divide-y divide-slate-200 dark:divide-slate-800">
            {visibleTurns.map((t) => (
              <div
                key={t.id}
                className="py-3.5 first:pt-0 last:pb-0 flex items-center justify-between gap-3 text-base font-mono tabular-nums"
              >
                <div className="flex items-center gap-3 min-w-0">
                  <span className="font-semibold text-slate-900 dark:text-slate-100">
                    #{t.turn_index}
                  </span>
                  <span className="text-sky-600 dark:text-sky-400">
                    {t.latency_ms.toFixed(0)}ms
                  </span>
                  <span className="text-slate-500 dark:text-slate-400">
                    {t.tool_success}/{t.tool_calls} tools
                  </span>
                </div>
                <span
                  className={
                    t.interrupted
                      ? 'text-amber-600 dark:text-amber-400 font-semibold shrink-0'
                      : 'text-slate-500 dark:text-slate-400 shrink-0'
                  }
                >
                  {t.interrupted ? 'Interrupted' : 'OK'}
                </span>
              </div>
            ))}
          </div>
        )}
        {metrics.turns.length > 3 && (
          <button
            type="button"
            onClick={() => setShowAllTurns((v) => !v)}
            className="min-h-[48px] w-full px-4 py-3 text-base font-semibold rounded-xl border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
          >
            {showAllTurns ? 'Show fewer' : `View all (${metrics.turns.length})`}
          </button>
        )}
      </section>
    </main>
  );
};
