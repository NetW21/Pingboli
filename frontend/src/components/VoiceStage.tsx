import React, { useEffect, useRef, useState } from 'react';
import { Mic, MicOff, Send, Check, X, Loader2, Volume2, Ticket } from 'lucide-react';
import type { PendingAction, TranscriptEntry, VoiceState } from '../types';

export type FlowState = 'idle' | 'running' | 'success';
export type ConfirmVisualState = 'idle' | 'executing' | 'done';

interface VoiceStageProps {
  voiceState: VoiceState;
  micActive: boolean;
  micLevel: number;
  outputLevel: number;
  micError: string | null;
  noiseMode: boolean;
  interruptedSeq: number;
  flowState: FlowState;
  confirmVisualState: ConfirmVisualState;
  onToggleMic: () => void;
  onSendText: (text: string) => void;
  pendingAction: PendingAction | null;
  onConfirmAction: () => void;
  onCancelAction: () => void;
  transcripts: TranscriptEntry[];
  runningStepLabel: string;
}

export const VoiceStage: React.FC<VoiceStageProps> = ({
  voiceState,
  micActive,
  micLevel,
  outputLevel,
  micError,
  noiseMode,
  interruptedSeq,
  flowState,
  confirmVisualState,
  onToggleMic,
  onSendText,
  pendingAction,
  onConfirmAction,
  onCancelAction,
  transcripts,
  runningStepLabel,
}) => {
  const [textInput, setTextInput] = useState('');
  const [expandedReply, setExpandedReply] = useState(false);
  const [rippleActive, setRippleActive] = useState(false);
  const [priorityFlipped, setPriorityFlipped] = useState(false);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const collapseUntilRef = useRef<number>(0);
  const prevPendingRef = useRef<{ actionId: string; priority: string } | null>(null);
  const prevInterruptedRef = useRef<number>(interruptedSeq);

  const lastAssistant = [...transcripts].reverse().find((t) => t.role === 'assistant');
  const lastUser = [...transcripts].reverse().find((t) => t.role === 'user');

  useEffect(() => {
    setExpandedReply(false);
  }, [lastAssistant?.id]);

  // Interruption: collapse waveform instantly + trigger ripple on mic
  useEffect(() => {
    if (interruptedSeq > prevInterruptedRef.current) {
      prevInterruptedRef.current = interruptedSeq;
      collapseUntilRef.current = performance.now() + 260;
      setRippleActive(true);
      const timer = window.setTimeout(() => setRippleActive(false), 380);
      return () => clearTimeout(timer);
    }
  }, [interruptedSeq]);

  // Detect priority change (e.g. P2 -> P1) on pending banner for rotate-Y flip
  useEffect(() => {
    if (!pendingAction) {
      prevPendingRef.current = null;
      setPriorityFlipped(false);
      return;
    }
    const prio = String(pendingAction.args?.priority || '');
    const prev = prevPendingRef.current;
    if (prev && prev.priority && prio && prev.priority !== prio) {
      setPriorityFlipped(true);
      const timer = window.setTimeout(() => setPriorityFlipped(false), 420);
      prevPendingRef.current = { actionId: pendingAction.action_id, priority: prio };
      return () => clearTimeout(timer);
    }
    prevPendingRef.current = { actionId: pendingAction.action_id, priority: prio };
  }, [pendingAction]);

  // Soft, calm waveform reacting to real mic & output audio levels
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let rafId = 0;
    let phase = 0;
    let currentAmp = 0.08;

    const draw = () => {
      const w = canvas.width;
      const h = canvas.height;
      ctx.clearRect(0, 0, w, h);

      const now = performance.now();
      const collapsed = now < collapseUntilRef.current;
      const reducedMotion =
        document.documentElement.getAttribute('data-animations') === 'off' ||
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;

      let targetAmp = 0.08;
      if (collapsed) {
        targetAmp = 0.02;
      } else if (voiceState === 'speaking') {
        targetAmp = Math.max(0.24, Math.min(0.96, outputLevel * 4.2 + 0.16));
      } else if (voiceState === 'listening') {
        targetAmp = Math.max(0.18, Math.min(0.95, micLevel * 4.5));
      } else if (voiceState === 'thinking') {
        targetAmp = 0.28;
      } else if (noiseMode) {
        targetAmp = 0.15;
      }

      if (collapsed || reducedMotion) {
        currentAmp = targetAmp;
      } else {
        currentAmp += (targetAmp - currentAmp) * 0.28;
      }

      if (!reducedMotion) {
        phase += voiceState === 'idle' && !noiseMode ? 0.025 : 0.1;
      }

      const bars = 24;
      const gap = 6;
      const barWidth = Math.max(4, Math.floor((w - (bars - 1) * gap) / bars));

      for (let i = 0; i < bars; i++) {
        const envelope = Math.sin((i / (bars - 1)) * Math.PI);
        const wave = reducedMotion ? 0.5 : Math.sin(phase + i * 0.42) * 0.5 + 0.5;
        const barHeight = collapsed
          ? 4
          : Math.max(4, Math.floor(h * (0.12 + currentAmp * wave * envelope * 0.85)));
        const x = i * (barWidth + gap);
        const y = Math.floor((h - barHeight) / 2);

        if (collapsed) {
          ctx.fillStyle = 'rgba(239, 68, 68, 0.55)';
        } else if (voiceState === 'listening') {
          ctx.fillStyle = 'rgba(22, 163, 74, 0.78)';
        } else if (voiceState === 'thinking') {
          ctx.fillStyle = 'rgba(217, 119, 6, 0.78)';
        } else if (voiceState === 'speaking') {
          ctx.fillStyle = 'rgba(2, 132, 199, 0.82)';
        } else {
          ctx.fillStyle = 'rgba(148, 163, 184, 0.45)';
        }
        ctx.beginPath();
        ctx.roundRect(x, y, barWidth, barHeight, 3);
        ctx.fill();
      }

      rafId = requestAnimationFrame(draw);
    };

    rafId = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(rafId);
  }, [voiceState, micLevel, outputLevel, noiseMode]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = textInput.trim();
    if (!trimmed) return;
    onSendText(trimmed);
    setTextInput('');
  };

  const stateWord =
    voiceState === 'listening'
      ? 'Listening'
      : voiceState === 'thinking'
        ? 'Thinking'
        : voiceState === 'speaking'
          ? 'Speaking'
          : 'Ready';

  const stateTone =
    voiceState === 'listening'
      ? 'text-emerald-600 dark:text-emerald-400'
      : voiceState === 'thinking'
        ? 'text-amber-600 dark:text-amber-400'
        : voiceState === 'speaking'
          ? 'text-sky-600 dark:text-sky-400'
          : 'text-slate-600 dark:text-slate-400';

  const micSurface =
    voiceState === 'listening'
      ? 'bg-emerald-600 hover:bg-emerald-700 text-white'
      : voiceState === 'thinking'
        ? 'bg-amber-600 hover:bg-amber-700 text-white'
        : pendingAction
          ? 'bg-slate-200 hover:bg-slate-300 text-slate-900 dark:bg-slate-800 dark:hover:bg-slate-700 dark:text-slate-100'
          : 'bg-sky-600 hover:bg-sky-700 text-white';

  const replyText = lastAssistant?.text || 'Tap the mic or type below to ask.';
  const showMoreToggle = Boolean(lastAssistant?.text && lastAssistant.text.length > 96);

  const renderPendingPrompt = (pa: PendingAction) => {
    const args = pa.args || {};
    if (pa.tool_name === 'create_ticket') {
      const prio = String(args.priority || 'P2');
      const dev = String(args.device || 'device');
      return (
        <>
          Open{' '}
          <span
            key={prio}
            className={`inline-block ${
              priorityFlipped
                ? 'anim-priority-flip text-red-600 dark:text-red-400'
                : ''
            }`}
          >
            {prio}
          </span>{' '}
          ticket for {dev}?
        </>
      );
    }
    if (pa.tool_name === 'set_priority') {
      const tid = String(args.ticket_id || 'ticket');
      const prio = String(args.priority || 'P1');
      return (
        <>
          Set {tid} priority to{' '}
          <span
            key={prio}
            className={`inline-block ${
              priorityFlipped
                ? 'anim-priority-flip text-red-600 dark:text-red-400'
                : ''
            }`}
          >
            {prio}
          </span>
          ?
        </>
      );
    }
    if (pa.tool_name === 'update_incident_log') {
      const tid = String(args.ticket_id || 'ticket');
      return `Add note to ${tid}?`;
    }
    if (pa.tool_name === 'generate_handover_summary') {
      return 'Save shift handover summary?';
    }
    return pa.summary_text || 'Confirm this action?';
  };

  return (
    <div className="w-full max-w-xl mx-auto flex flex-col items-center gap-6 py-4 sm:py-8">
      {/* Pending Write Confirmation Banner (gentle spring slide-up) */}
      {pendingAction && (
        <section
          role="region"
          aria-label="Pending Confirmation"
          className="anim-banner-spring w-full rounded-2xl bg-amber-50 dark:bg-amber-950/50 border border-amber-300 dark:border-amber-700 p-5 flex flex-col gap-4"
        >
          <p className="text-[32px] leading-tight font-semibold text-slate-900 dark:text-slate-100 text-balance">
            {renderPendingPrompt(pendingAction)}
          </p>
          <div className="grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={onConfirmAction}
              disabled={confirmVisualState !== 'idle'}
              className="min-h-[52px] inline-flex items-center justify-center gap-2 px-5 py-3 text-base font-semibold rounded-xl bg-sky-600 hover:bg-sky-700 disabled:opacity-90 text-white transition-transform duration-150 ease-out active:scale-[0.98] cursor-pointer whitespace-nowrap"
            >
              {confirmVisualState === 'executing' ? (
                <Loader2 className="w-5 h-5 animate-spin" />
              ) : confirmVisualState === 'done' ? (
                <svg className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M5 13l4 4L19 7" className="anim-check-draw" />
                </svg>
              ) : (
                <Check className="w-5 h-5" />
              )}
              Confirm
            </button>
            <button
              type="button"
              onClick={onCancelAction}
              disabled={confirmVisualState !== 'idle'}
              className="min-h-[52px] inline-flex items-center justify-center gap-2 px-5 py-3 text-base font-semibold rounded-xl bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 text-slate-800 dark:text-slate-100 hover:bg-slate-100 dark:hover:bg-slate-800 transition-transform duration-150 ease-out active:scale-[0.98] cursor-pointer whitespace-nowrap"
            >
              <X className="w-5 h-5" />
              Cancel
            </button>
          </div>
        </section>
      )}

      {/* Centre Voice Control + Soft Waveform */}
      <div className="w-full flex flex-col items-center gap-4">
        <div className={`inline-flex items-center gap-2 text-base font-semibold transition-colors duration-200 ${stateTone}`}>
          {voiceState === 'thinking' ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : voiceState === 'speaking' ? (
            <Volume2 className="w-4 h-4" />
          ) : (
            <Mic className="w-4 h-4" />
          )}
          <span>{stateWord}</span>
        </div>

        {/* Mic Button with Listening Pulse Ring, Thinking Dotted Arc, and Barge-in Ripple */}
        <div className="relative flex items-center justify-center">
          {voiceState === 'listening' && (
            <span
              aria-hidden="true"
              className="anim-mic-listen absolute inset-0 rounded-full border-2 border-emerald-500/60 pointer-events-none"
            />
          )}

          {voiceState === 'thinking' && (
            <svg
              aria-hidden="true"
              viewBox="0 0 128 128"
              className="anim-mic-think absolute -inset-2 w-32 h-32 text-amber-500/80 pointer-events-none"
            >
              <circle
                cx="64"
                cy="64"
                r="60"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
                strokeDasharray="6 8"
                strokeLinecap="round"
              />
            </svg>
          )}

          {rippleActive && (
            <span
              aria-hidden="true"
              className="anim-mic-ripple absolute inset-0 rounded-full border-2 border-red-500/75 pointer-events-none"
            />
          )}

          <button
            type="button"
            onClick={onToggleMic}
            aria-label={micActive ? 'Stop Microphone' : 'Start Microphone'}
            className={`relative z-10 w-28 h-28 rounded-full flex flex-col items-center justify-center gap-1.5 shadow-sm transition-all duration-300 ease-out active:scale-95 cursor-pointer ${micSurface}`}
          >
            {micActive ? <MicOff className="w-9 h-9" /> : <Mic className="w-9 h-9" />}
            <span className="text-base font-semibold whitespace-nowrap">
              {micActive ? 'Stop' : 'Speak'}
            </span>
          </button>
        </div>

        <div className="w-full max-w-xs flex flex-col items-center gap-1.5">
          <canvas
            ref={canvasRef}
            width={320}
            height={44}
            aria-label="Voice waveform"
            className="w-full h-11"
          />

          {/* Reserved Zero-Shift Data Flow Line: Mic -> Agent -> Ticket Tool */}
          <div
            aria-hidden={flowState === 'idle'}
            data-testid="data-flow-line"
            data-flow={flowState}
            className={`h-5 w-full flex items-center gap-2.5 transition-opacity duration-200 ease-out ${
              flowState === 'idle' ? 'opacity-0 pointer-events-none' : 'opacity-100'
            }`}
          >
            <Mic className="w-3.5 h-3.5 text-sky-600 dark:text-sky-400 shrink-0" />
            <div className="relative flex-1 h-[2px] rounded-full bg-slate-200 dark:bg-slate-800 overflow-hidden">
              {flowState === 'running' && (
                <span className="anim-flow-dot absolute inset-y-0 left-0 w-8 rounded-full bg-sky-500" />
              )}
              {flowState === 'success' && (
                <span className="absolute inset-0 bg-emerald-500/70 transition-opacity duration-200" />
              )}
            </div>
            {flowState === 'success' ? (
              <svg
                className="w-4 h-4 text-emerald-600 dark:text-emerald-400 shrink-0"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <path d="M5 13l4 4L19 7" className="anim-check-draw" />
              </svg>
            ) : (
              <Ticket className="w-3.5 h-3.5 text-sky-600 dark:text-sky-400 shrink-0" />
            )}
          </div>
        </div>

        {runningStepLabel && (
          <p className="text-base text-sky-700 dark:text-sky-400 text-center">
            {runningStepLabel}
          </p>
        )}

        {micError && (
          <p role="alert" className="text-base text-red-600 dark:text-red-400 text-center">
            Mic unavailable. Use text below.
          </p>
        )}
      </div>

      {/* Single Reply Card */}
      <section
        aria-label="Assistant Reply"
        key={lastAssistant?.id || 'empty-reply'}
        className="calm-fade w-full rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-5 flex flex-col gap-3"
      >
        <p
          className={`text-lg leading-relaxed text-slate-900 dark:text-slate-100 break-words ${
            expandedReply ? '' : 'line-clamp-2'
          }`}
        >
          {replyText}
        </p>

        {showMoreToggle && (
          <button
            type="button"
            onClick={() => setExpandedReply((v) => !v)}
            className="self-start min-h-[48px] px-2 -ml-2 -my-2 inline-flex items-center text-base font-semibold text-sky-600 dark:text-sky-400 hover:underline cursor-pointer"
          >
            {expandedReply ? 'Less' : 'More'}
          </button>
        )}

        {lastUser && (
          <p className="text-base text-slate-500 dark:text-slate-400 pt-2 border-t border-slate-100 dark:border-slate-800 line-clamp-1">
            You: &ldquo;{lastUser.text}&rdquo;
          </p>
        )}
      </section>

      {/* Quiet Text Input Fallback */}
      <form onSubmit={handleSubmit} className="w-full flex items-center gap-2">
        <input
          type="text"
          value={textInput}
          onChange={(e) => setTextInput(e.target.value)}
          placeholder="Ask in Hinglish, Marathi, or English..."
          aria-label="Command text input"
          className="flex-1 min-w-0 min-h-[48px] px-4 py-3 text-base rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-sky-500"
        />
        <button
          type="submit"
          aria-label="Send"
          className="min-h-[48px] min-w-[48px] px-4 py-3 inline-flex items-center justify-center rounded-xl bg-slate-900 hover:bg-slate-800 dark:bg-slate-800 dark:hover:bg-slate-700 text-white transition-transform duration-150 ease-out active:scale-95 cursor-pointer shrink-0"
        >
          <Send className="w-5 h-5" />
        </button>
      </form>
    </div>
  );
};
