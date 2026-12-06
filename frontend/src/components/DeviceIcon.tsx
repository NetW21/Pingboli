import React, { useEffect, useRef, useState } from 'react';
import {
  ShieldCheck,
  Split,
  Server,
  Router,
  Cable,
  Ticket,
  ScrollText,
} from 'lucide-react';
import type { InterfaceInfo } from '../types';

export type DeviceTileStatus = 'healthy' | 'warning' | 'fault';

export function normalizeDeviceStatus(raw?: string): DeviceTileStatus {
  const s = (raw || '').toUpperCase();
  if (s === 'CRITICAL' || s === 'FAULT' || s === 'ERROR' || s === 'P1' || s === 'DOWN') {
    return 'fault';
  }
  if (s === 'WARNING' || s === 'WARN' || s === 'DEGRADED' || s === 'P2') {
    return 'warning';
  }
  return 'healthy';
}

function resolveIconComponent(typeOrName: string) {
  const t = typeOrName.toLowerCase();
  if (t.includes('fortigate') || t.includes('checkpoint') || t.includes('firewall')) {
    return ShieldCheck;
  }
  if (t.includes('f5') || t.includes('lb') || t.includes('load')) {
    return Split;
  }
  if (t.includes('switch') || t.includes('core-sw')) {
    return Server;
  }
  if (t.includes('router')) {
    return Router;
  }
  if (t.includes('cable') || t.includes('sfp')) {
    return Cable;
  }
  if (t.includes('ticket')) {
    return Ticket;
  }
  if (t.includes('log') || t.includes('note') || t.includes('audit')) {
    return ScrollText;
  }
  return Server;
}

interface DeviceIconProps {
  type: string;
  status?: DeviceTileStatus | string;
  allowLoop?: boolean;
  className?: string;
}

export const DeviceIcon: React.FC<DeviceIconProps> = ({
  type,
  status = 'healthy',
  allowLoop = false,
  className = '',
}) => {
  const resolvedStatus: DeviceTileStatus =
    status === 'healthy' || status === 'warning' || status === 'fault'
      ? status
      : normalizeDeviceStatus(status);

  const prevStatusRef = useRef<DeviceTileStatus>(resolvedStatus);
  const [shakeFault, setShakeFault] = useState(false);

  useEffect(() => {
    if (prevStatusRef.current !== 'fault' && resolvedStatus === 'fault') {
      setShakeFault(true);
      const timer = window.setTimeout(() => setShakeFault(false), 420);
      prevStatusRef.current = resolvedStatus;
      return () => clearTimeout(timer);
    }
    prevStatusRef.current = resolvedStatus;
  }, [resolvedStatus]);

  const IconComp = resolveIconComponent(type);

  const tileTone =
    resolvedStatus === 'fault'
      ? 'bg-red-500/15 text-red-600 dark:bg-red-500/20 dark:text-red-400'
      : resolvedStatus === 'warning'
        ? 'bg-amber-500/15 text-amber-600 dark:bg-amber-500/20 dark:text-amber-400'
        : 'bg-emerald-500/15 text-emerald-600 dark:bg-emerald-500/20 dark:text-emerald-400';

  const dotTone =
    resolvedStatus === 'fault'
      ? 'bg-red-500'
      : resolvedStatus === 'warning'
        ? 'bg-amber-500'
        : 'bg-emerald-500';

  const animClass = shakeFault
    ? 'anim-tile-shake'
    : allowLoop
      ? resolvedStatus === 'fault'
        ? 'anim-tile-fault'
        : resolvedStatus === 'warning'
          ? 'anim-tile-warning'
          : 'anim-tile-healthy'
      : '';

  return (
    <div
      data-testid="device-icon-tile"
      data-status={resolvedStatus}
      className={`relative w-10 h-10 rounded-xl flex items-center justify-center shrink-0 transition-colors duration-200 ease-out ${tileTone} ${animClass} ${className}`}
    >
      <IconComp className="w-5 h-5" aria-hidden="true" />
      <span
        aria-hidden="true"
        className={`absolute -bottom-0.5 -right-0.5 w-2.5 h-2.5 rounded-full ring-2 ring-white dark:ring-slate-900 ${dotTone}`}
      />
    </div>
  );
};

interface PortDotsProps {
  interfaces: InterfaceInfo[];
  allowLoop?: boolean;
}

export const PortDots: React.FC<PortDotsProps> = ({ interfaces, allowLoop = false }) => {
  if (!interfaces || interfaces.length === 0) return null;
  return (
    <span className="inline-flex items-center gap-1 ml-2 align-middle" aria-hidden="true">
      {interfaces.slice(0, 6).map((iface, idx) => {
        const isFault =
          iface.crc_errors > 1000 ||
          iface.link_state.toUpperCase() !== 'UP' ||
          (iface.sfp_flag && iface.sfp_flag.includes('LOW'));
        const isWarn =
          !isFault && (iface.crc_errors > 100 || (iface.sfp_flag && iface.sfp_flag !== 'OK'));

        const colorClass = isFault
          ? `bg-red-500 ${allowLoop ? 'anim-port-fault' : ''}`
          : isWarn
            ? 'bg-amber-500'
            : `bg-emerald-500 ${allowLoop && idx === 0 ? 'anim-port-blink' : ''}`;

        return (
          <span
            key={iface.name}
            className={`w-1.5 h-1.5 rounded-full transition-colors duration-200 ${colorClass}`}
          />
        );
      })}
    </span>
  );
};

interface CountUpNumberProps {
  value: number;
  className?: string;
}

export const CountUpNumber: React.FC<CountUpNumberProps> = ({ value, className = '' }) => {
  const [displayValue, setDisplayValue] = useState(value);
  const currentRef = useRef(value);

  useEffect(() => {
    const startVal = currentRef.current;
    if (startVal === value) return;

    const reducedMotion =
      typeof window !== 'undefined' &&
      (window.matchMedia('(prefers-reduced-motion: reduce)').matches ||
        document.documentElement.getAttribute('data-animations') === 'off');

    if (reducedMotion) {
      currentRef.current = value;
      setDisplayValue(value);
      return;
    }

    const duration = 340;
    const startTime = performance.now();
    let rafId = 0;

    const step = (now: number) => {
      const progress = Math.min(1, (now - startTime) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      const next = Math.round(startVal + (value - startVal) * eased);
      currentRef.current = next;
      setDisplayValue(next);
      if (progress < 1) {
        rafId = requestAnimationFrame(step);
      } else {
        currentRef.current = value;
        setDisplayValue(value);
      }
    };

    rafId = requestAnimationFrame(step);
    return () => cancelAnimationFrame(rafId);
  }, [value]);

  return <span className={`tabular-nums ${className}`}>{displayValue.toLocaleString()}</span>;
};
