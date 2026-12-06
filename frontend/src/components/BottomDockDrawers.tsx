import React, { useEffect, useRef, useState } from 'react';
import {
  Ticket,
  ScrollText,
  Settings,
  X,
  ExternalLink,
  RefreshCw,
  Sun,
  Moon,
  Volume2,
  VolumeX,
  Zap,
  Play,
  RotateCcw,
  Sparkles,
} from 'lucide-react';
import type { ConsoleState } from '../types';
import { DEMO_SCENARIOS, type DemoScenario } from './DemoScenarios';
import {
  CountUpNumber,
  DeviceIcon,
  PortDots,
  normalizeDeviceStatus,
} from './DeviceIcon';

export type ActiveDrawer = 'tickets' | 'log' | 'settings' | null;

interface BottomDockDrawersProps {
  activeDrawer: ActiveDrawer;
  onSelectDrawer: (drawer: ActiveDrawer) => void;
  state: ConsoleState;
  initialLoading: boolean;
  darkMode: boolean;
  onToggleDarkMode: () => void;
  noiseMode: boolean;
  onToggleNoiseMode: () => void;
  animationsEnabled: boolean;
  onToggleAnimations: () => void;
  onSyncPendingTickets: () => void;
  onInjectDeviceFault: (device: string, iface: string) => void;
  runningScenarioId: string | null;
  onRunScenario: (scenario: DemoScenario) => void;
  onResetDemo: () => void;
}

const isSafeHttpUrl = (url?: string): boolean => Boolean(url && /^https?:\/\//i.test(url.trim()));

const priorityColor = (priority: string) => {
  if (priority === 'P1') return 'text-red-600 dark:text-red-400';
  if (priority === 'P2') return 'text-amber-600 dark:text-amber-400';
  return 'text-emerald-600 dark:text-emerald-400';
};

const ticketStatusTone = (priority: string) => {
  if (priority === 'P1') return 'fault';
  if (priority === 'P2') return 'warning';
  return 'healthy';
};

export const BottomDockDrawers: React.FC<BottomDockDrawersProps> = ({
  activeDrawer,
  onSelectDrawer,
  state,
  initialLoading,
  darkMode,
  onToggleDarkMode,
  noiseMode,
  onToggleNoiseMode,
  animationsEnabled,
  onToggleAnimations,
  onSyncPendingTickets,
  onInjectDeviceFault,
  runningScenarioId,
  onRunScenario,
  onResetDemo,
}) => {
  const [showAllTickets, setShowAllTickets] = useState(false);
  const [expandedTicketIds, setExpandedTicketIds] = useState<Record<string, boolean>>({});
  const [expandedLogIds, setExpandedLogIds] = useState<Record<string, boolean>>({});
  const [logView, setLogView] = useState<'incident' | 'devices' | 'audit'>('incident');
  const [showAllLogs, setShowAllLogs] = useState(false);

  const prevPriorityMapRef = useRef<Record<string, string>>({});
  const [flippedTicketIds, setFlippedTicketIds] = useState<Record<string, boolean>>({});

  useEffect(() => {
    const nextFlipped: Record<string, boolean> = {};
    const prevMap = prevPriorityMapRef.current;
    for (const t of state.tickets) {
      if (prevMap[t.id] && prevMap[t.id] !== t.priority) {
        nextFlipped[t.id] = true;
      }
      prevMap[t.id] = t.priority;
    }
    if (Object.keys(nextFlipped).length > 0) {
      setFlippedTicketIds(nextFlipped);
      const timer = window.setTimeout(() => setFlippedTicketIds({}), 440);
      return () => clearTimeout(timer);
    }
  }, [state.tickets]);

  const sortedDevices = [...state.devices].sort((a, b) => {
    const rank = (s: string) => {
      const n = normalizeDeviceStatus(s);
      return n === 'fault' ? 0 : n === 'warning' ? 1 : 2;
    };
    return rank(a.status) - rank(b.status);
  });

  const visibleTickets = showAllTickets ? state.tickets : state.tickets.slice(0, 3);
  const visibleIncidents = showAllLogs ? state.incident_log : state.incident_log.slice(0, 5);
  const visibleAudits = showAllLogs ? state.audit_log : state.audit_log.slice(0, 5);
  const visibleDevices = showAllLogs ? sortedDevices : sortedDevices.slice(0, 3);

  const toggleTicketExpand = (id: string) => {
    setExpandedTicketIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const toggleLogExpand = (id: string) => {
    setExpandedLogIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const shortScenarioTitle = (id: string, fallback: string) => {
    if (id === 'hinglish-crc-interrupt') return '1. Hinglish CRC → P1';
    if (id === 'marathi-sfp-note') return '2. Marathi SFP → Note';
    if (id === 'shift-handover') return '3. Shift Handover';
    return fallback;
  };

  // Enforce at most 2 looping tile animations simultaneously in Sites
  let activeLoopBudget = 2;

  return (
    <>
      {/* Calm Drawer Overlay */}
      {activeDrawer && (
        <div
          className="fixed inset-0 z-40 bg-black/50 backdrop-blur-xs flex items-end sm:items-center justify-center p-0 sm:p-6"
          onClick={() => onSelectDrawer(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={
              activeDrawer === 'tickets'
                ? 'Tickets'
                : activeDrawer === 'log'
                  ? 'Activity Log'
                  : 'Settings'
            }
            onClick={(e) => e.stopPropagation()}
            className="calm-fade w-full sm:max-w-lg max-h-[82vh] flex flex-col rounded-t-2xl sm:rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xl overflow-hidden"
          >
            {/* Drawer Header */}
            <div className="flex items-center justify-between gap-4 px-5 py-4 border-b border-slate-200 dark:border-slate-800">
              <h2 className="text-xl font-semibold text-slate-900 dark:text-slate-100">
                {activeDrawer === 'tickets'
                  ? 'Tickets'
                  : activeDrawer === 'log'
                    ? 'Log & Sites'
                    : 'Settings'}
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => onSelectDrawer(null)}
                className="min-h-[48px] min-w-[48px] inline-flex items-center justify-center rounded-xl text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Drawer Body */}
            <div className="p-5 overflow-y-auto flex-1 flex flex-col gap-4">
              {activeDrawer === 'tickets' && (
                <>
                  {(state.pending_sync_count ?? 0) > 0 && (
                    <button
                      type="button"
                      onClick={onSyncPendingTickets}
                      className="min-h-[48px] w-full inline-flex items-center justify-center gap-2 px-4 py-3 text-base font-semibold rounded-xl bg-amber-50 dark:bg-amber-950/50 border border-amber-300 dark:border-amber-700 text-amber-800 dark:text-amber-300 cursor-pointer"
                    >
                      <RefreshCw className="w-4 h-4" />
                      Sync {state.pending_sync_count} pending
                    </button>
                  )}

                  {initialLoading && state.tickets.length === 0 ? (
                    <div className="flex flex-col gap-3" aria-label="Loading tickets">
                      {[0, 1, 2].map((k) => (
                        <div key={k} className="h-16 rounded-xl bg-slate-200/70 dark:bg-slate-800 anim-skeleton" />
                      ))}
                    </div>
                  ) : visibleTickets.length === 0 ? (
                    <p className="text-base text-slate-500 dark:text-slate-400">
                      No open tickets right now.
                    </p>
                  ) : (
                    <div className="flex flex-col divide-y divide-slate-200 dark:divide-slate-800">
                      {visibleTickets.map((t) => {
                        const displayId = t.external_id && t.external_id !== t.id ? t.external_id : t.id;
                        const hasUrl = isSafeHttpUrl(t.external_url);
                        const isExpanded = Boolean(expandedTicketIds[t.id]);
                        const isPending = (t.sync_status || 'synced').toLowerCase() === 'pending';
                        const isFlipped = Boolean(flippedTicketIds[t.id]);

                        return (
                          <div key={t.id} className="anim-slide-item py-4 first:pt-0 last:pb-0 flex items-start gap-3">
                            <DeviceIcon
                              type="ticket"
                              status={ticketStatusTone(t.priority)}
                              allowLoop={false}
                              className="mt-0.5"
                            />

                            <div className="flex-1 min-w-0 flex flex-col gap-1.5">
                              <div className="flex items-center justify-between gap-3">
                                <div className="flex items-center gap-2 text-base font-semibold min-w-0">
                                  {hasUrl ? (
                                    <a
                                      href={t.external_url}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      className="inline-flex items-center gap-1.5 text-sky-600 dark:text-sky-400 hover:underline shrink-0"
                                    >
                                      <span>{displayId}</span>
                                      <ExternalLink className="w-4 h-4" />
                                    </a>
                                  ) : (
                                    <span className="text-slate-900 dark:text-slate-100 shrink-0">{displayId}</span>
                                  )}
                                  <span aria-hidden="true" className="text-slate-300 dark:text-slate-700">·</span>
                                  <span className="text-slate-700 dark:text-slate-300 truncate">{t.device}</span>
                                </div>

                                <div className="flex items-center gap-2 text-base font-semibold shrink-0">
                                  <span
                                    className={`inline-block ${priorityColor(t.priority)} ${
                                      isFlipped ? 'anim-priority-flip' : ''
                                    }`}
                                  >
                                    {t.priority}
                                  </span>
                                  {isPending && (
                                    <span className="text-amber-600 dark:text-amber-400">Pending</span>
                                  )}
                                </div>
                              </div>

                              <p
                                className={`text-base text-slate-600 dark:text-slate-300 break-words ${
                                  isExpanded ? '' : 'line-clamp-2'
                                }`}
                              >
                                {t.summary}
                              </p>

                              {t.summary.length > 72 && (
                                <button
                                  type="button"
                                  onClick={() => toggleTicketExpand(t.id)}
                                  className="self-start min-h-[48px] px-1 -ml-1 -my-2 inline-flex items-center text-base font-semibold text-sky-600 dark:text-sky-400 hover:underline cursor-pointer"
                                >
                                  {isExpanded ? 'Less' : 'More'}
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {state.tickets.length > 3 && (
                    <button
                      type="button"
                      onClick={() => setShowAllTickets((v) => !v)}
                      className="min-h-[48px] w-full px-4 py-3 text-base font-semibold rounded-xl border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                    >
                      {showAllTickets ? 'Show fewer' : `View all (${state.tickets.length})`}
                    </button>
                  )}
                </>
              )}

              {activeDrawer === 'log' && (
                <>
                  {/* Clean Segmented Control */}
                  <div className="grid grid-cols-3 gap-1 p-1 rounded-xl bg-slate-100 dark:bg-slate-950 border border-slate-200 dark:border-slate-800">
                    {(
                      [
                        ['incident', 'Notes'],
                        ['devices', 'Sites'],
                        ['audit', 'Audit'],
                      ] as const
                    ).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        onClick={() => {
                          setLogView(key);
                          setShowAllLogs(false);
                        }}
                        className={`min-h-[48px] px-3 py-2 text-base font-semibold rounded-lg transition-colors cursor-pointer ${
                          logView === key
                            ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 shadow-xs'
                            : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>

                  {logView === 'incident' && (
                    <div className="flex flex-col divide-y divide-slate-200 dark:divide-slate-800">
                      {visibleIncidents.length === 0 ? (
                        <p className="text-base text-slate-500 dark:text-slate-400">
                          No incident notes recorded yet.
                        </p>
                      ) : (
                        visibleIncidents.map((entry) => {
                          const key = `inc-${entry.id}`;
                          const isExpanded = Boolean(expandedLogIds[key]);
                          const isCableIssue = /sfp|fiber|cable|lc/i.test(entry.note);
                          return (
                            <div key={entry.id} className="anim-slide-item py-3.5 first:pt-0 last:pb-0 flex items-start gap-3">
                              <DeviceIcon
                                type={isCableIssue ? 'cable' : 'log'}
                                status={isCableIssue ? 'warning' : 'healthy'}
                                allowLoop={false}
                                className="mt-0.5"
                              />
                              <div className="flex-1 min-w-0 flex flex-col gap-1">
                                <span className="text-base font-semibold text-slate-900 dark:text-slate-100">
                                  {entry.ticket_id}
                                </span>
                                <p
                                  className={`text-base text-slate-600 dark:text-slate-300 break-words ${
                                    isExpanded ? '' : 'line-clamp-2'
                                  }`}
                                >
                                  {entry.note}
                                </p>
                                {entry.note.length > 72 && (
                                  <button
                                    type="button"
                                    onClick={() => toggleLogExpand(key)}
                                    className="self-start min-h-[48px] px-1 -ml-1 -my-2 inline-flex items-center text-base font-semibold text-sky-600 dark:text-sky-400 hover:underline cursor-pointer"
                                  >
                                    {isExpanded ? 'Less' : 'More'}
                                  </button>
                                )}
                              </div>
                            </div>
                          );
                        })
                      )}
                      {state.incident_log.length > 5 && (
                        <button
                          type="button"
                          onClick={() => setShowAllLogs((v) => !v)}
                          className="mt-3 min-h-[48px] w-full px-4 py-3 text-base font-semibold rounded-xl border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                        >
                          {showAllLogs ? 'Show fewer' : `View all (${state.incident_log.length})`}
                        </button>
                      )}
                    </div>
                  )}

                  {logView === 'devices' && (
                    <div className="flex flex-col divide-y divide-slate-200 dark:divide-slate-800">
                      {initialLoading && visibleDevices.length === 0 ? (
                        <div className="flex flex-col gap-3" aria-label="Loading sites">
                          {[0, 1, 2].map((k) => (
                            <div key={k} className="h-16 rounded-xl bg-slate-200/70 dark:bg-slate-800 anim-skeleton" />
                          ))}
                        </div>
                      ) : (
                        visibleDevices.map((dev) => {
                          const badIface =
                            dev.interfaces.find((i) => i.crc_errors > 100 || i.sfp_flag !== 'OK') ||
                            dev.interfaces[0];
                          const normStatus = normalizeDeviceStatus(dev.status);
                          const isHealthy = normStatus === 'healthy';
                          const hasSfpOnlyWarn =
                            !isHealthy &&
                            badIface &&
                            badIface.crc_errors <= 100 &&
                            badIface.sfp_flag !== 'OK';

                          let allowLoop = false;
                          if (activeLoopBudget > 0 && (normStatus !== 'healthy' || visibleDevices.length <= 2)) {
                            allowLoop = true;
                            activeLoopBudget -= 1;
                          } else if (activeLoopBudget > 0 && isHealthy) {
                            allowLoop = true;
                            activeLoopBudget -= 1;
                          }

                          return (
                            <div key={dev.name} className="py-4 first:pt-0 last:pb-0 flex items-center justify-between gap-3">
                              <div className="flex items-center gap-3 min-w-0">
                                <DeviceIcon
                                  type={hasSfpOnlyWarn ? 'cable' : dev.name}
                                  status={normStatus}
                                  allowLoop={allowLoop}
                                />
                                <div className="min-w-0">
                                  <div className="flex items-center text-base font-semibold text-slate-900 dark:text-slate-100">
                                    <span className="truncate">{dev.name}</span>
                                    <PortDots interfaces={dev.interfaces} allowLoop={allowLoop} />
                                  </div>
                                  <p className="text-base text-slate-600 dark:text-slate-400 mt-0.5">
                                    {badIface ? (
                                      <>
                                        {badIface.name}: <CountUpNumber value={badIface.crc_errors} /> CRC
                                      </>
                                    ) : (
                                      dev.role
                                    )}
                                  </p>
                                </div>
                              </div>
                              <span
                                className={`text-base font-semibold shrink-0 ${
                                  isHealthy
                                    ? 'text-emerald-600 dark:text-emerald-400'
                                    : normStatus === 'fault'
                                      ? 'text-red-600 dark:text-red-400'
                                      : 'text-amber-600 dark:text-amber-400'
                                }`}
                              >
                                {isHealthy ? 'Healthy' : normStatus === 'fault' ? 'Fault' : 'Warning'}
                              </span>
                            </div>
                          );
                        })
                      )}
                      {state.devices.length > 3 && (
                        <button
                          type="button"
                          onClick={() => setShowAllLogs((v) => !v)}
                          className="mt-3 min-h-[48px] w-full px-4 py-3 text-base font-semibold rounded-xl border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                        >
                          {showAllLogs ? 'Show fewer' : `View all (${state.devices.length})`}
                        </button>
                      )}
                    </div>
                  )}

                  {logView === 'audit' && (
                    <div className="flex flex-col divide-y divide-slate-200 dark:divide-slate-800">
                      {visibleAudits.map((entry) => {
                        const key = `aud-${entry.id}`;
                        const isExpanded = Boolean(expandedLogIds[key]);
                        const statusTone =
                          entry.status === 'CONFIRMED' || entry.status === 'EXECUTED' || entry.status === 'READ'
                            ? 'healthy'
                            : entry.status === 'CANCELLED' || entry.status === 'STAGED'
                              ? 'warning'
                              : 'fault';
                        return (
                          <div key={entry.id} className="anim-slide-item py-3.5 first:pt-0 last:pb-0 flex items-start gap-3">
                            <DeviceIcon
                              type="log"
                              status={statusTone}
                              allowLoop={false}
                              className="mt-0.5"
                            />
                            <div className="flex-1 min-w-0 flex flex-col gap-1">
                              <div className="flex items-center justify-between gap-2 text-base font-semibold">
                                <span className="text-slate-900 dark:text-slate-100 truncate">
                                  {entry.what}
                                </span>
                                <span className="text-sky-600 dark:text-sky-400 shrink-0">
                                  {entry.status}
                                </span>
                              </div>
                              <p
                                className={`text-base text-slate-600 dark:text-slate-300 break-words ${
                                  isExpanded ? '' : 'line-clamp-2'
                                }`}
                              >
                                {entry.details}
                              </p>
                              {entry.details.length > 72 && (
                                <button
                                  type="button"
                                  onClick={() => toggleLogExpand(key)}
                                  className="self-start min-h-[48px] px-1 -ml-1 -my-2 inline-flex items-center text-base font-semibold text-sky-600 dark:text-sky-400 hover:underline cursor-pointer"
                                >
                                  {isExpanded ? 'Less' : 'More'}
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                      {state.audit_log.length > 5 && (
                        <button
                          type="button"
                          onClick={() => setShowAllLogs((v) => !v)}
                          className="mt-3 min-h-[48px] w-full px-4 py-3 text-base font-semibold rounded-xl border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                        >
                          {showAllLogs ? 'Show fewer' : `View all (${state.audit_log.length})`}
                        </button>
                      )}
                    </div>
                  )}
                </>
              )}

              {activeDrawer === 'settings' && (
                <div className="flex flex-col gap-3">
                  {/* Appearance, Audio & Animations */}
                  <button
                    type="button"
                    onClick={onToggleDarkMode}
                    aria-label="Toggle Light or Dark Theme"
                    className="min-h-[52px] w-full px-4 py-3 flex items-center justify-between rounded-xl border border-slate-200 dark:border-slate-700 text-base font-semibold text-slate-900 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                  >
                    <span className="inline-flex items-center gap-3">
                      {darkMode ? <Sun className="w-5 h-5" /> : <Moon className="w-5 h-5" />}
                      Theme
                    </span>
                    <span className="text-sky-600 dark:text-sky-400">
                      {darkMode ? 'Dark' : 'Light'}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={onToggleNoiseMode}
                    aria-pressed={noiseMode}
                    className="min-h-[52px] w-full px-4 py-3 flex items-center justify-between rounded-xl border border-slate-200 dark:border-slate-700 text-base font-semibold text-slate-900 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                  >
                    <span className="inline-flex items-center gap-3">
                      {noiseMode ? <Volume2 className="w-5 h-5" /> : <VolumeX className="w-5 h-5" />}
                      Rack Noise Mode
                    </span>
                    <span className={noiseMode ? 'text-amber-600 dark:text-amber-400' : 'text-slate-500'}>
                      {noiseMode ? 'On · 74 dBA' : 'Off'}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={onToggleAnimations}
                    aria-pressed={animationsEnabled}
                    aria-label="Toggle Animations"
                    className="min-h-[52px] w-full px-4 py-3 flex items-center justify-between rounded-xl border border-slate-200 dark:border-slate-700 text-base font-semibold text-slate-900 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                  >
                    <span className="inline-flex items-center gap-3">
                      <Sparkles className="w-5 h-5" />
                      Animations
                    </span>
                    <span className={animationsEnabled ? 'text-sky-600 dark:text-sky-400' : 'text-slate-500'}>
                      {animationsEnabled ? 'On' : 'Off'}
                    </span>
                  </button>

                  {/* Demo Controls */}
                  <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex flex-col gap-3">
                    <p className="text-base font-semibold text-slate-900 dark:text-slate-100">
                      Demo Tools
                    </p>

                    <div className="grid grid-cols-2 gap-3">
                      <button
                        type="button"
                        onClick={() => {
                          onInjectDeviceFault('Fortigate-01', 'port2');
                          onSelectDrawer(null);
                        }}
                        className="min-h-[48px] inline-flex items-center justify-center gap-2 px-4 py-3 text-base font-semibold rounded-xl bg-sky-600 hover:bg-sky-700 text-white cursor-pointer"
                      >
                        <Zap className="w-4 h-4" />
                        Inject Fault
                      </button>

                      <button
                        type="button"
                        onClick={() => {
                          onResetDemo();
                          onSelectDrawer(null);
                        }}
                        disabled={Boolean(runningScenarioId)}
                        className="min-h-[48px] inline-flex items-center justify-center gap-2 px-4 py-3 text-base font-semibold rounded-xl border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
                      >
                        <RotateCcw className="w-4 h-4" />
                        Reset Demo
                      </button>
                    </div>

                    <div className="flex flex-col gap-2 pt-1">
                      {DEMO_SCENARIOS.map((sc) => (
                        <button
                          key={sc.id}
                          type="button"
                          disabled={Boolean(runningScenarioId)}
                          onClick={() => {
                            onRunScenario(sc);
                            onSelectDrawer(null);
                          }}
                          className="min-h-[48px] w-full px-4 py-3 flex items-center justify-between gap-3 rounded-xl border border-slate-200 dark:border-slate-800 text-left text-base font-semibold text-slate-800 dark:text-slate-100 hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
                        >
                          <span className="truncate">{shortScenarioTitle(sc.id, sc.title)}</span>
                          <Play className="w-4 h-4 text-sky-600 dark:text-sky-400 shrink-0" />
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 3-Icon Calm Bottom Bar */}
      <nav
        aria-label="Bottom Navigation"
        className="fixed bottom-0 left-0 right-0 z-30 bg-white/95 dark:bg-slate-900/95 backdrop-blur border-t border-slate-200 dark:border-slate-800"
      >
        <div className="max-w-lg mx-auto grid grid-cols-3 h-16 px-2">
          <button
            type="button"
            onClick={() => onSelectDrawer(activeDrawer === 'tickets' ? null : 'tickets')}
            className={`min-h-[48px] flex flex-col items-center justify-center gap-0.5 cursor-pointer transition-colors ${
              activeDrawer === 'tickets'
                ? 'text-sky-600 dark:text-sky-400 font-semibold'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
            }`}
          >
            <Ticket className="w-5 h-5" />
            <span className="text-base leading-none">
              Tickets
            </span>
          </button>

          <button
            type="button"
            onClick={() => onSelectDrawer(activeDrawer === 'log' ? null : 'log')}
            className={`min-h-[48px] flex flex-col items-center justify-center gap-0.5 cursor-pointer transition-colors ${
              activeDrawer === 'log'
                ? 'text-sky-600 dark:text-sky-400 font-semibold'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
            }`}
          >
            <ScrollText className="w-5 h-5" />
            <span className="text-base leading-none">Log</span>
          </button>

          <button
            type="button"
            onClick={() => onSelectDrawer(activeDrawer === 'settings' ? null : 'settings')}
            className={`min-h-[48px] flex flex-col items-center justify-center gap-0.5 cursor-pointer transition-colors ${
              activeDrawer === 'settings'
                ? 'text-sky-600 dark:text-sky-400 font-semibold'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
            }`}
          >
            <Settings className="w-5 h-5" />
            <span className="text-base leading-none">Settings</span>
          </button>
        </div>
      </nav>
    </>
  );
};
