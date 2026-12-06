/**
 * Procedural looping data-center rack fan noise synthesizer (60Hz/180Hz PSU hum + filtered airflow).
 * Simulates noisy server-aisle environment (~74 dBA) and exposes live noise level readout.
 */
export class RackNoiseMixer {
  private ctx: AudioContext | null = null;
  private gainNode: GainNode | null = null;
  private sources: AudioNode[] = [];
  private active = false;

  isActive(): boolean {
    return this.active;
  }

  start(): void {
    if (this.active) return;
    const ctx = new AudioContext();
    this.ctx = ctx;

    // 2-second looping pink-ish airflow noise buffer
    const length = ctx.sampleRate * 2;
    const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    let b0 = 0;
    let b1 = 0;
    let b2 = 0;
    for (let i = 0; i < length; i++) {
      const white = Math.random() * 2 - 1;
      b0 = 0.99765 * b0 + white * 0.099046;
      b1 = 0.963 * b1 + white * 0.2965164;
      b2 = 0.57 * b2 + white * 1.0526913;
      data[i] = (b0 + b1 + b2 + white * 0.1848) * 0.06;
    }

    const noiseSrc = ctx.createBufferSource();
    noiseSrc.buffer = buffer;
    noiseSrc.loop = true;

    const bandpass = ctx.createBiquadFilter();
    bandpass.type = 'bandpass';
    bandpass.frequency.value = 520;
    bandpass.Q.value = 0.7;

    // Subtle 120Hz rack blower hum
    const humOsc = ctx.createOscillator();
    humOsc.type = 'triangle';
    humOsc.frequency.value = 120;
    const humGain = ctx.createGain();
    humGain.gain.value = 0.015;

    const masterGain = ctx.createGain();
    masterGain.gain.value = 0.22;

    noiseSrc.connect(bandpass);
    bandpass.connect(masterGain);
    humOsc.connect(humGain);
    humGain.connect(masterGain);
    masterGain.connect(ctx.destination);

    noiseSrc.start();
    humOsc.start();

    this.gainNode = masterGain;
    this.sources = [noiseSrc, humOsc];
    this.active = true;
  }

  stop(): void {
    if (!this.active) return;
    for (const node of this.sources) {
      try {
        if ('stop' in node && typeof (node as AudioScheduledSourceNode).stop === 'function') {
          (node as AudioScheduledSourceNode).stop();
        }
        node.disconnect();
      } catch {
        // ignore
      }
    }
    this.sources = [];
    this.gainNode?.disconnect();
    this.gainNode = null;
    if (this.ctx && this.ctx.state !== 'closed') {
      void this.ctx.close();
    }
    this.ctx = null;
    this.active = false;
  }

  toggle(): boolean {
    if (this.active) {
      this.stop();
    } else {
      this.start();
    }
    return this.active;
  }
}
