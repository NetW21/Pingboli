import React from 'react';
import { Play, Zap, RotateCcw } from 'lucide-react';

export interface DemoScriptStep {
  type: 'inject' | 'utterance';
  label: string;
  text?: string;
  device?: string;
  interface?: string;
  delayMs: number;
}

export interface DemoScenario {
  id: string;
  title: string;
  subtitle: string;
  steps: DemoScriptStep[];
}

export const DEMO_SCENARIOS: DemoScenario[] = [
  {
    id: 'hinglish-crc-interrupt',
    title: '01. Hinglish CRC Fault → P2 → Interrupt P1',
    subtitle: 'Injects fault on Fortigate-01 port2, queries in Hinglish, stages P2 ticket, interrupts to P1, confirms.',
    steps: [
      { type: 'inject', label: 'Inject Fortigate-01 port2 CRC spike', device: 'Fortigate-01', interface: 'port2', delayMs: 250 },
      { type: 'utterance', label: 'Hinglish query', text: 'Fortigate-01 port2 par CRC errors kitne hain?', delayMs: 900 },
      { type: 'utterance', label: 'Stage P2 ticket', text: 'Fortigate-01 port2 ke liye P2 ticket banao', delayMs: 1000 },
      { type: 'utterance', label: 'Barge-in P2 → P1', text: 'Ruko, isko P1 kar de', delayMs: 1100 },
      { type: 'utterance', label: 'Spoken confirmation', text: 'Haan confirm karo', delayMs: 900 },
    ],
  },
  {
    id: 'marathi-sfp-note',
    title: '02. Marathi SFP Alert → Incident Note',
    subtitle: 'Queries Checkpoint-02 alerts in Marathi, stages incident log note on INC-101, confirms.',
    steps: [
      { type: 'utterance', label: 'Marathi alert query', text: 'Checkpoint-02 वर काय alert आहे?', delayMs: 850 },
      { type: 'utterance', label: 'Log incident note', text: 'INC-101 वर note add करा: Checked Rack-A05 SFP module, reseated LC patch.', delayMs: 1100 },
      { type: 'utterance', label: 'Marathi confirmation', text: 'हो confirm करा', delayMs: 900 },
    ],
  },
  {
    id: 'shift-handover',
    title: '03. Open Tickets → Shift Handover Summary',
    subtitle: 'Reviews open tickets, stages shift handover summary across active faults, confirms.',
    steps: [
      { type: 'utterance', label: 'List open tickets', text: 'List all open tickets', delayMs: 800 },
      { type: 'utterance', label: 'Stage handover summary', text: 'Generate shift handover summary', delayMs: 1000 },
      { type: 'utterance', label: 'Confirm handover', text: 'Yes confirm', delayMs: 850 },
    ],
  },
];

interface DemoScenariosProps {
  runningScenarioId: string | null;
  activeStepLabel: string;
  onRunScenario: (scenario: DemoScenario) => void;
  onResetDemo: () => void;
}

export const DemoScenarios: React.FC<DemoScenariosProps> = ({
  runningScenarioId,
  activeStepLabel,
  onRunScenario,
  onResetDemo,
}) => {
  return (
    <section
      aria-label="Demo Scenarios"
      className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Scripted Field Scenarios
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            One-click end-to-end demonstrations of Hinglish/Marathi tool calls, barge-in interruption, and confirmation gate.
          </p>
        </div>
        <button
          type="button"
          onClick={onResetDemo}
          disabled={Boolean(runningScenarioId)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0 cursor-pointer"
        >
          <RotateCcw className="w-3.5 h-3.5" />
          Reset Demo Data
        </button>
      </div>

      {runningScenarioId && activeStepLabel && (
        <div className="mb-3 px-3 py-2 rounded-lg bg-sky-50 dark:bg-sky-950/50 border border-sky-200 dark:border-sky-800 text-xs text-sky-800 dark:text-sky-200 flex items-center gap-2">
          <Zap className="w-3.5 h-3.5 shrink-0" />
          <span>Running step: <strong className="font-semibold">{activeStepLabel}</strong></span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {DEMO_SCENARIOS.map((sc) => {
          const isRunning = runningScenarioId === sc.id;
          return (
            <button
              key={sc.id}
              type="button"
              onClick={() => onRunScenario(sc)}
              disabled={Boolean(runningScenarioId)}
              className={`text-left p-3 rounded-lg border transition-colors cursor-pointer disabled:opacity-60 ${
                isRunning
                  ? 'border-sky-500 bg-sky-50/70 dark:bg-sky-950/40'
                  : 'border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 bg-slate-50/60 dark:bg-slate-950/40'
              }`}
            >
              <div className="flex items-center justify-between gap-2 mb-1">
                <span className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                  {sc.title}
                </span>
                <Play className="w-3.5 h-3.5 text-sky-600 dark:text-sky-400 shrink-0" />
              </div>
              <p className="text-[11px] leading-relaxed text-slate-600 dark:text-slate-400">
                {sc.subtitle}
              </p>
            </button>
          );
        })}
      </div>
    </section>
  );
};
