export class PcmPlaybackQueue {
  private ctx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private analyserData: Uint8Array<ArrayBuffer> | null = null;
  private nextStartTime = 0;
  private activeSources: Set<AudioBufferSourceNode> = new Set();
  private onSpeakingChange?: (speaking: boolean) => void;
  private onLevelChange?: (rms: number) => void;
  private levelRafId: number | null = null;

  constructor(
    onSpeakingChange?: (speaking: boolean) => void,
    onLevelChange?: (rms: number) => void
  ) {
    this.onSpeakingChange = onSpeakingChange;
    this.onLevelChange = onLevelChange;
  }

  private ensureContext(): AudioContext {
    if (!this.ctx || this.ctx.state === 'closed') {
      this.ctx = new AudioContext({ sampleRate: 24000 });
      this.nextStartTime = this.ctx.currentTime;
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 256;
      this.analyser.connect(this.ctx.destination);
      this.analyserData = new Uint8Array(new ArrayBuffer(this.analyser.frequencyBinCount));
    }
    if (this.ctx.state === 'suspended') {
      void this.ctx.resume();
    }
    return this.ctx;
  }

  private startLevelLoop(): void {
    if (this.levelRafId !== null || !this.onLevelChange) return;
    const tick = () => {
      if (this.activeSources.size === 0 || !this.analyser || !this.analyserData) {
        this.onLevelChange?.(0);
        this.levelRafId = null;
        return;
      }
      this.analyser.getByteTimeDomainData(this.analyserData);
      let sum = 0;
      for (let i = 0; i < this.analyserData.length; i++) {
        const v = (this.analyserData[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / this.analyserData.length);
      this.onLevelChange?.(rms);
      this.levelRafId = requestAnimationFrame(tick);
    };
    this.levelRafId = requestAnimationFrame(tick);
  }

  enqueueBase64Pcm24k(base64Data: string): void {
    const ctx = this.ensureContext();
    const binaryStr = atob(base64Data);
    const byteLen = binaryStr.length;
    const bytes = new Uint8Array(byteLen);
    for (let i = 0; i < byteLen; i++) {
      bytes[i] = binaryStr.charCodeAt(i);
    }
    const sampleCount = Math.floor(bytes.byteLength / 2);
    if (sampleCount === 0) return;

    const view = new DataView(bytes.buffer, bytes.byteOffset, sampleCount * 2);
    const float32 = new Float32Array(sampleCount);
    for (let i = 0; i < sampleCount; i++) {
      float32[i] = view.getInt16(i * 2, true) / 32768.0;
    }

    const buffer = ctx.createBuffer(1, sampleCount, 24000);
    buffer.copyToChannel(float32, 0);

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    if (this.analyser) {
      source.connect(this.analyser);
    } else {
      source.connect(ctx.destination);
    }

    const now = ctx.currentTime;
    const startTime = Math.max(now + 0.01, this.nextStartTime);
    this.nextStartTime = startTime + buffer.duration;

    this.activeSources.add(source);
    this.onSpeakingChange?.(true);
    this.startLevelLoop();

    source.onended = () => {
      this.activeSources.delete(source);
      if (this.activeSources.size === 0) {
        this.onSpeakingChange?.(false);
        this.onLevelChange?.(0);
      }
    };
    source.start(startTime);
  }

  flush(): void {
    for (const src of this.activeSources) {
      try {
        src.stop();
        src.disconnect();
      } catch {
        // already stopped
      }
    }
    this.activeSources.clear();
    if (this.levelRafId !== null) {
      cancelAnimationFrame(this.levelRafId);
      this.levelRafId = null;
    }
    if (this.ctx) {
      this.nextStartTime = this.ctx.currentTime;
    } else {
      this.nextStartTime = 0;
    }
    this.onLevelChange?.(0);
    this.onSpeakingChange?.(false);
  }

  close(): void {
    this.flush();
    if (this.ctx && this.ctx.state !== 'closed') {
      void this.ctx.close();
    }
    this.analyser = null;
    this.analyserData = null;
    this.ctx = null;
  }
}
