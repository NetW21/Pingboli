import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, ArrowLeft, CheckCircle2, AlertTriangle, Wifi, WifiOff } from 'lucide-react';
import { PcmPlaybackQueue } from './audio/playbackQueue';
import { RackNoiseMixer } from './audio/noiseMixer';
import { type DemoScenario } from './components/DemoScenarios';
import {
  VoiceStage,
  type ConfirmVisualState,
  type FlowState,
} from './components/VoiceStage';
import { BottomDockDrawers, type ActiveDrawer } from './components/BottomDockDrawers';
import { MetricsPage } from './pages/MetricsPage';
import type {
  ConsoleState,
  PendingAction,
  TranscriptEntry,
  TurnLatencyPoint,
  VoiceState,
} from './types';

const EMPTY_STATE: ConsoleState = {
  devices: [],
  alerts: [],
  tickets: [],
  incident_log: [],
  audit_log: [],
  pending_action: null,
  ticket_provider: 'mock',
  pending_sync_count: 0,
};

interface ToastMessage {
  id: number;
  text: string;
  tone: 'info' | 'success' | 'warning';
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (let i = 0; i < bytes.byteLength; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

export default function App() {
  const [route, setRoute] = useState<'/' | '/metrics'>(() =>
    window.location.pathname === '/metrics' ? '/metrics' : '/'
  );
  const [activeDrawer, setActiveDrawer] = useState<ActiveDrawer>(null);
  const [darkMode, setDarkMode] = useState(true);
  const [animationsEnabled, setAnimationsEnabled] = useState<boolean>(() => {
    try {
      return localStorage.getItem('pingboli_animations') !== 'off';
    } catch {
      return true;
    }
  });
  const [consoleState, setConsoleState] = useState<ConsoleState>(EMPTY_STATE);
  const [initialLoading, setInitialLoading] = useState(true);
  const [transcripts, setTranscripts] = useState<TranscriptEntry[]>([]);
  const [voiceState, setVoiceState] = useState<VoiceState>('idle');
  const [micActive, setMicActive] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [outputLevel, setOutputLevel] = useState(0);
  const [micError, setMicError] = useState<string | null>(null);
  const [liveEnabled, setLiveEnabled] = useState(false);
  const [sessionStatus, setSessionStatus] = useState('connecting');
  const [noiseMode, setNoiseMode] = useState(false);
  const [lastLatencyMs, setLastLatencyMs] = useState<number | null>(null);
  const [runningScenarioId, setRunningScenarioId] = useState<string | null>(null);
  const [activeStepLabel, setActiveStepLabel] = useState('');
  const [interruptedSeq, setInterruptedSeq] = useState(0);
  const [flowState, setFlowState] = useState<FlowState>('idle');
  const [confirmVisualState, setConfirmVisualState] = useState<ConfirmVisualState>('idle');
  const [closingPendingAction, setClosingPendingAction] = useState<PendingAction | null>(null);
  const [toast, setToast] = useState<ToastMessage | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const playbackRef = useRef<PcmPlaybackQueue | null>(null);
  const noiseMixerRef = useRef<RackNoiseMixer | null>(null);
  const micCtxRef = useRef<AudioContext | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const flowTimerRef = useRef<number | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const confirmTimerRef = useRef<number | null>(null);
  const confirmStartedAtRef = useRef<number>(0);
  const pendingActionRef = useRef<PendingAction | null>(null);
  const unmountedRef = useRef(false);

  pendingActionRef.current = consoleState.pending_action;

  const showToast = useCallback((text: string, tone: ToastMessage['tone'] = 'info') => {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    setToast({ id: Date.now(), text, tone });
    toastTimerRef.current = window.setTimeout(() => setToast(null), 2400);
  }, []);

  const triggerFlowSuccess = useCallback(() => {
    if (flowTimerRef.current) clearTimeout(flowTimerRef.current);
    setFlowState('success');
    flowTimerRef.current = window.setTimeout(() => setFlowState('idle'), 1500);
  }, []);

  // Keep dark class synced on <html>
  useEffect(() => {
    const root = document.documentElement;
    if (darkMode) root.classList.add('dark');
    else root.classList.remove('dark');
  }, [darkMode]);

  // Keep data-animations synced on <html> and localStorage
  useEffect(() => {
    document.documentElement.setAttribute('data-animations', animationsEnabled ? 'on' : 'off');
    try {
      localStorage.setItem('pingboli_animations', animationsEnabled ? 'on' : 'off');
    } catch {
      // Ignore storage failures in restricted contexts
    }
  }, [animationsEnabled]);

  // Client-side routing between / and /metrics
  useEffect(() => {
    const onPop = () => {
      setRoute(window.location.pathname === '/metrics' ? '/metrics' : '/');
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const navigate = (path: '/' | '/metrics') => {
    if (window.location.pathname !== path) {
      window.history.pushState({}, '', path);
      setRoute(path);
    }
    setActiveDrawer(null);
  };

  const fetchInitialState = useCallback(async () => {
    try {
      const [hRes, sRes] = await Promise.all([fetch('/api/health'), fetch('/api/state')]);
      if (hRes.ok) {
        const h = await hRes.json();
        setLiveEnabled(Boolean(h.live_enabled));
      }
      if (sRes.ok) {
        const s = await sRes.json();
        setConsoleState((prev) => ({ ...prev, ...s }));
        setInitialLoading(false);
      }
    } catch {
      // Initial fetch retries via WebSocket state_update
    }
  }, []);

  const connectWebSocket = useCallback(() => {
    if (unmountedRef.current) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/voice`);
    wsRef.current = ws;

    ws.onopen = () => {
      setSessionStatus('connected');
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data as string);
        if (msg.type === 'session_status') {
          setLiveEnabled(Boolean(msg.live_enabled));
          setSessionStatus(String(msg.status || 'ready'));
        } else if (msg.type === 'state_update' && msg.state) {
          const nextState = msg.state as ConsoleState;
          if (!nextState.pending_action && confirmStartedAtRef.current > 0) {
            // Briefly show completed tick in Confirm button before dismissing banner
            const prevPending = pendingActionRef.current;
            if (prevPending) {
              setClosingPendingAction(prevPending);
            }
            setConfirmVisualState('done');
            confirmStartedAtRef.current = 0;
            if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current);
            confirmTimerRef.current = window.setTimeout(() => {
              setClosingPendingAction(null);
              setConfirmVisualState('idle');
            }, 300);
          }
          setConsoleState(nextState);
          setInitialLoading(false);
        } else if (msg.type === 'audio' && msg.data) {
          playbackRef.current?.enqueueBase64Pcm24k(String(msg.data));
        } else if (msg.type === 'interrupted') {
          playbackRef.current?.flush();
          setInterruptedSeq((n) => n + 1);
          setVoiceState((prev) => (prev === 'speaking' ? 'listening' : prev));
        } else if (msg.type === 'tool_event') {
          const res = (msg.result || {}) as Record<string, unknown>;
          if (msg.name === 'confirm_action' && res.executed) {
            triggerFlowSuccess();
            showToast('Action confirmed', 'success');
          } else if (msg.name === 'confirm_action' && res.cancelled) {
            setFlowState('idle');
            showToast('Action cancelled', 'warning');
          } else if (res.ok !== false) {
            triggerFlowSuccess();
          }
        } else if (msg.type === 'latency') {
          const pt: TurnLatencyPoint = {
            turn: Number(msg.turn || 1),
            latency_ms: Number(msg.latency_ms || 0),
          };
          setLastLatencyMs(pt.latency_ms);
        } else if (msg.type === 'transcript') {
          const entry: TranscriptEntry = {
            id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            role: msg.role === 'user' ? 'user' : 'assistant',
            text: String(msg.text || ''),
            lang: String(msg.lang || 'EN'),
            timestamp: String(msg.timestamp || new Date().toISOString()),
          };
          setTranscripts((prev) => [...prev.slice(-60), entry]);
          if (msg.role === 'assistant') {
            setVoiceState((prev) => (prev === 'thinking' ? 'idle' : prev));
          }
        } else if (msg.type === 'turn_complete') {
          setVoiceState((prev) => (prev === 'thinking' ? 'idle' : prev));
          setFlowState((prev) => (prev === 'running' ? 'idle' : prev));
        }
      } catch {
        // Ignore malformed frames
      }
    };

    ws.onclose = () => {
      setSessionStatus('reconnecting');
      if (!unmountedRef.current) {
        reconnectTimerRef.current = window.setTimeout(connectWebSocket, 1800);
      }
    };
  }, [showToast, triggerFlowSuccess]);

  useEffect(() => {
    unmountedRef.current = false;
    playbackRef.current = new PcmPlaybackQueue(
      (speaking) => {
        setVoiceState((prev) => {
          if (speaking) return 'speaking';
          return prev === 'speaking' ? 'idle' : prev;
        });
      },
      (rms) => {
        setOutputLevel(rms);
      }
    );
    noiseMixerRef.current = new RackNoiseMixer();

    void fetchInitialState();
    connectWebSocket();

    return () => {
      unmountedRef.current = true;
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      if (flowTimerRef.current) clearTimeout(flowTimerRef.current);
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
      if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current);
      const ws = wsRef.current;
      if (ws) {
        if (ws.readyState === WebSocket.OPEN) {
          ws.close();
        } else if (ws.readyState === WebSocket.CONNECTING) {
          ws.onopen = () => ws.close();
        }
      }
      playbackRef.current?.close();
      noiseMixerRef.current?.stop();
      micStreamRef.current?.getTracks().forEach((t) => t.stop());
      if (micCtxRef.current && micCtxRef.current.state !== 'closed') {
        void micCtxRef.current.close();
      }
    };
  }, [connectWebSocket, fetchInitialState]);

  const stopMic = () => {
    workletNodeRef.current?.disconnect();
    workletNodeRef.current = null;
    micStreamRef.current?.getTracks().forEach((t) => t.stop());
    micStreamRef.current = null;
    if (micCtxRef.current && micCtxRef.current.state !== 'closed') {
      void micCtxRef.current.close();
    }
    micCtxRef.current = null;
    setMicActive(false);
    setMicLevel(0);
    setVoiceState('idle');
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'speech_end' }));
    }
  };

  const toggleMic = async () => {
    setMicError(null);
    if (micActive) {
      stopMic();
      return;
    }
    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error('Microphone unavailable');
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      const ctx = new AudioContext({ sampleRate: 16000 });
      await ctx.audioWorklet.addModule('/pcm-processor.js');
      const source = ctx.createMediaStreamSource(stream);
      const worklet = new AudioWorkletNode(ctx, 'pcm-capture-processor', {
        processorOptions: { targetSampleRate: 16000 },
      });

      worklet.port.onmessage = (ev) => {
        if (ev.data?.type === 'level') {
          setMicLevel(Number(ev.data.rms || 0));
        } else if (ev.data?.type === 'pcm' && ev.data.buffer) {
          if (wsRef.current?.readyState === WebSocket.OPEN) {
            wsRef.current.send(
              JSON.stringify({
                type: 'audio',
                data: arrayBufferToBase64(ev.data.buffer as ArrayBuffer),
              })
            );
          }
        }
      };

      source.connect(worklet);
      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;
      worklet.connect(silentGain);
      silentGain.connect(ctx.destination);

      micStreamRef.current = stream;
      micCtxRef.current = ctx;
      workletNodeRef.current = worklet;
      setMicActive(true);
      setVoiceState('listening');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Microphone unavailable';
      setMicError(msg);
      stopMic();
    }
  };

  const sendTextCommand = (text: string) => {
    setVoiceState('thinking');
    setFlowState('running');
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'text_input', text }));
    }
  };

  const handleConfirm = () => {
    confirmStartedAtRef.current = performance.now();
    setConfirmVisualState('executing');
    setFlowState('running');
    wsRef.current?.send(JSON.stringify({ type: 'confirm_ui' }));
  };

  const handleCancel = () => {
    confirmStartedAtRef.current = 0;
    setConfirmVisualState('idle');
    setClosingPendingAction(null);
    wsRef.current?.send(JSON.stringify({ type: 'cancel_ui' }));
  };

  const handleInjectFault = async (device = 'Fortigate-01', iface = 'port2') => {
    await fetch('/inject', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ device, interface: iface, crc_delta: 2500, drops_delta: 850 }),
    });
    showToast(`Fault injected on ${device} ${iface}`, 'warning');
  };

  const handleResetDemo = async () => {
    await fetch('/api/reset-demo', { method: 'POST' });
    setTranscripts([]);
    setLastLatencyMs(null);
    setFlowState('idle');
    setConfirmVisualState('idle');
    setClosingPendingAction(null);
    showToast('Demo data reset', 'info');
  };

  const handleSyncPendingTickets = async () => {
    await fetch('/api/tickets/sync', { method: 'POST' });
    await fetchInitialState();
    showToast('Tickets synced', 'success');
  };

  const runScenario = async (scenario: DemoScenario) => {
    if (runningScenarioId) return;
    setRunningScenarioId(scenario.id);
    try {
      for (const step of scenario.steps) {
        setActiveStepLabel(step.label);
        if (step.type === 'inject') {
          await handleInjectFault(step.device || 'Fortigate-01', step.interface || 'port2');
        } else if (step.type === 'utterance' && step.text) {
          sendTextCommand(step.text);
        }
        await new Promise((resolve) => setTimeout(resolve, step.delayMs));
      }
    } finally {
      setRunningScenarioId(null);
      setActiveStepLabel('');
    }
  };

  const isConnected = sessionStatus === 'connected' || sessionStatus === 'fallback';
  const displayedPendingAction = consoleState.pending_action || closingPendingAction;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100 flex flex-col">
      {/* Top Slide-In Toast */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          key={toast.id}
          className="anim-toast-in fixed top-16 left-1/2 -translate-x-1/2 z-50 pointer-events-none px-4"
        >
          <div className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 shadow-lg text-base font-semibold text-slate-900 dark:text-slate-100 whitespace-nowrap">
            {toast.tone === 'success' ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-600 dark:text-emerald-400 shrink-0" />
            ) : toast.tone === 'warning' ? (
              <AlertTriangle className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0" />
            ) : (
              <Activity className="w-4 h-4 text-sky-600 dark:text-sky-400 shrink-0" />
            )}
            <span>{toast.text}</span>
          </div>
        </div>
      )}

      {/* Minimal Calm Header */}
      <header className="sticky top-0 z-30 h-14 bg-white/95 dark:bg-slate-900/95 backdrop-blur border-b border-slate-200 dark:border-slate-800">
        <div className="max-w-3xl mx-auto px-4 h-full flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            {route === '/metrics' ? (
              <button
                type="button"
                onClick={() => navigate('/')}
                className="min-h-[48px] inline-flex items-center gap-2 text-base font-semibold text-slate-900 dark:text-slate-100 hover:text-sky-600 dark:hover:text-sky-400 cursor-pointer whitespace-nowrap"
              >
                <ArrowLeft className="w-5 h-5" />
                Back
              </button>
            ) : (
              <a
                href="/"
                onClick={(e) => {
                  e.preventDefault();
                  navigate('/');
                }}
                className="font-display text-xl font-semibold tracking-tight text-slate-900 dark:text-slate-100 whitespace-nowrap shrink-0"
              >
                PingBoli
              </a>
            )}
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <span
              className={`inline-flex items-center gap-1.5 text-base font-semibold whitespace-nowrap ${
                isConnected
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : 'text-amber-600 dark:text-amber-400'
              }`}
            >
              {isConnected ? <Wifi className="w-4 h-4" /> : <WifiOff className="w-4 h-4" />}
              {liveEnabled ? 'Live' : isConnected ? 'Online' : 'Offline'}
            </span>

            {route === '/' && (
              <a
                href="/metrics"
                aria-label="Open Debug and Metrics"
                onClick={(e) => {
                  e.preventDefault();
                  navigate('/metrics');
                }}
                className="min-h-[48px] inline-flex items-center gap-1.5 px-3 text-base font-semibold rounded-xl text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
              >
                <Activity className="w-4 h-4 text-sky-600 dark:text-sky-400" />
                <span className="tabular-nums">
                  {lastLatencyMs !== null ? `${lastLatencyMs.toFixed(0)}ms` : 'Metrics'}
                </span>
              </a>
            )}
          </div>
        </div>
      </header>

      {route === '/metrics' ? (
        <MetricsPage />
      ) : (
        <>
          <main className="flex-1 flex flex-col justify-center px-4 pb-24">
            <VoiceStage
              voiceState={voiceState}
              micActive={micActive}
              micLevel={micLevel}
              outputLevel={outputLevel}
              micError={micError}
              noiseMode={noiseMode}
              interruptedSeq={interruptedSeq}
              flowState={flowState}
              confirmVisualState={confirmVisualState}
              onToggleMic={() => void toggleMic()}
              onSendText={sendTextCommand}
              pendingAction={displayedPendingAction}
              onConfirmAction={handleConfirm}
              onCancelAction={handleCancel}
              transcripts={transcripts}
              runningStepLabel={activeStepLabel}
            />
          </main>

          <BottomDockDrawers
            activeDrawer={activeDrawer}
            onSelectDrawer={setActiveDrawer}
            state={consoleState}
            initialLoading={initialLoading}
            darkMode={darkMode}
            onToggleDarkMode={() => setDarkMode((d) => !d)}
            noiseMode={noiseMode}
            onToggleNoiseMode={() => {
              const next = noiseMixerRef.current?.toggle() ?? false;
              setNoiseMode(next);
            }}
            animationsEnabled={animationsEnabled}
            onToggleAnimations={() => setAnimationsEnabled((a) => !a)}
            onSyncPendingTickets={() => void handleSyncPendingTickets()}
            onInjectDeviceFault={(d, i) => void handleInjectFault(d, i)}
            runningScenarioId={runningScenarioId}
            onRunScenario={(sc) => void runScenario(sc)}
            onResetDemo={() => void handleResetDemo()}
          />
        </>
      )}
    </div>
  );
}
