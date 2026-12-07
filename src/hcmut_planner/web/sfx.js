/* BK Plan — Butler Sonic UX Engine (100% Procedural Web Audio API, Zero External Assets) */

(() => {
  "use strict";

  const STORAGE_KEY = "bkplan_sfx";
  const MIN_GAIN = 0.001;
  const STOP_PAD_SEC = 0.01;
  const NOISE_DURATION_SEC = 0.1;

  const DEBOUNCE_MS = {
    tap: 90,
    toggle: 90,
    pop: 90,
    success: 350,
    error: 350,
  };

  let audioCtx = null;
  let memoryMuteOverride = null; // Fallback only if localStorage is unavailable
  const lastPlayedAt = Object.create(null);
  const noiseBufferCache = typeof WeakMap !== "undefined" ? new WeakMap() : null;

  /* ---- Preference & Reduced-Motion State ---- */

  function readStoredPref() {
    try {
      if (typeof localStorage === "undefined") return memoryMuteOverride;
      const val = localStorage.getItem(STORAGE_KEY);
      if (val === "on" || val === "off") return val;
      return null;
    } catch {
      return memoryMuteOverride;
    }
  }

  function writeStoredPref(pref) {
    memoryMuteOverride = pref;
    try {
      if (typeof localStorage !== "undefined") {
        localStorage.setItem(STORAGE_KEY, pref);
      }
    } catch {
      // Ignore storage quota or privacy-mode errors.
    }
  }

  function prefersReducedMotion() {
    try {
      return Boolean(
        typeof window !== "undefined" &&
          typeof window.matchMedia === "function" &&
          window.matchMedia("(prefers-reduced-motion: reduce)").matches
      );
    } catch {
      return false;
    }
  }

  function isMuted() {
    const stored = readStoredPref();
    if (stored === "off") return true;
    if (stored === "on") return false;
    return prefersReducedMotion();
  }

  /* ---- AudioContext Singleton & Reusable Noise Buffer ---- */

  function getAudioContextCtor() {
    if (typeof window === "undefined") return null;
    return window.AudioContext || window.webkitAudioContext || null;
  }

  function getOfflineAudioContextCtor() {
    if (typeof window === "undefined") return null;
    return window.OfflineAudioContext || window.webkitOfflineAudioContext || null;
  }

  function getNoiseBuffer(ctx) {
    if (!ctx) return null;
    if (noiseBufferCache && noiseBufferCache.has(ctx)) {
      return noiseBufferCache.get(ctx);
    }
    const sampleRate = ctx.sampleRate || 44100;
    const length = Math.max(1, Math.ceil(sampleRate * NOISE_DURATION_SEC));
    const buffer = ctx.createBuffer(1, length, sampleRate);
    const data = buffer.getChannelData(0);
    // Deterministic white noise (LCG) for zero random peak jitter across offline checks
    let seed = 0x1a2b3c4d;
    for (let i = 0; i < length; i++) {
      seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
      data[i] = (seed / 0xffffffff) * 2 - 1;
    }
    if (noiseBufferCache) {
      noiseBufferCache.set(ctx, buffer);
    }
    return buffer;
  }

  function ensureContext() {
    if (audioCtx && audioCtx.state !== "closed") return audioCtx;
    const Ctor = getAudioContextCtor();
    if (!Ctor) return null;
    try {
      audioCtx = new Ctor();
      getNoiseBuffer(audioCtx);
      return audioCtx;
    } catch {
      audioCtx = null;
      return null;
    }
  }

  function unlock() {
    const ctx = ensureContext();
    if (!ctx) return Promise.resolve(false);
    getNoiseBuffer(ctx);
    if (ctx.state === "running") return Promise.resolve(true);
    if (ctx.state === "suspended" && typeof ctx.resume === "function") {
      try {
        const res = ctx.resume();
        if (res && typeof res.then === "function") {
          return res.then(() => ctx.state === "running").catch(() => false);
        }
      } catch {
        return Promise.resolve(false);
      }
    }
    return Promise.resolve(ctx.state === "running");
  }

  function getReadyContext() {
    if (isMuted()) return null;
    const ctx = ensureContext();
    if (!ctx) return null;
    if (ctx.state !== "running") {
      if (ctx.state === "suspended" && typeof ctx.resume === "function") {
        try {
          const res = ctx.resume();
          if (res && typeof res.catch === "function") res.catch(() => {});
        } catch {
          // Ignore autoplay restriction errors.
        }
      }
      return null;
    }
    return ctx;
  }

  function allowPlay(key, minGapMs) {
    const nowMs =
      typeof performance !== "undefined" && typeof performance.now === "function"
        ? performance.now()
        : Date.now();
    const prev = lastPlayedAt[key];
    if (typeof prev === "number" && nowMs - prev < minGapMs) {
      return false;
    }
    lastPlayedAt[key] = nowMs;
    return true;
  }

  function safeDisconnect() {
    for (let i = 0; i < arguments.length; i++) {
      const node = arguments[i];
      if (node && typeof node.disconnect === "function") {
        try {
          node.disconnect();
        } catch {
          // Ignore already-disconnected node errors.
        }
      }
    }
  }

  /* ---- Pure Synthesis Helpers (Shared by Live Playback & Offline measurePeaks) ---- */

  // Level 1 (~ -27 dBFS): Crisp 24ms bandpass-filtered noise + warm 180->110Hz sine body
  function synthTap(ctx, dest, now) {
    const noiseDur = 0.024;
    const bodyDur = 0.028;

    const buffer = getNoiseBuffer(ctx);
    if (buffer) {
      const src = ctx.createBufferSource();
      const bp = ctx.createBiquadFilter();
      const nGain = ctx.createGain();

      src.buffer = buffer;
      bp.type = "bandpass";
      bp.frequency.setValueAtTime(2400, now);
      bp.Q.setValueAtTime(2.5, now);

      nGain.gain.setValueAtTime(MIN_GAIN, now);
      nGain.gain.linearRampToValueAtTime(0.066, now + 0.002);
      nGain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + noiseDur);

      src.connect(bp);
      bp.connect(nGain);
      nGain.connect(dest);

      src.onended = () => safeDisconnect(src, bp, nGain);
      src.start(now);
      src.stop(now + noiseDur + STOP_PAD_SEC);
    }

    const osc = ctx.createOscillator();
    const bGain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(180, now);
    osc.frequency.exponentialRampToValueAtTime(110, now + noiseDur);

    bGain.gain.setValueAtTime(MIN_GAIN, now);
    bGain.gain.linearRampToValueAtTime(0.04, now + 0.002);
    bGain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + bodyDur);

    osc.connect(bGain);
    bGain.connect(dest);

    osc.onended = () => safeDisconnect(osc, bGain);
    osc.start(now);
    osc.stop(now + bodyDur + STOP_PAD_SEC);
  }

  // Level 1 (~ -26 dBFS): Clean sine pitch sweep (520->740Hz ON / 700->480Hz OFF, 95ms)
  function synthToggle(ctx, dest, now, isOn) {
    const dur = 0.095;
    const startFreq = isOn ? 520 : 700;
    const endFreq = isOn ? 740 : 480;

    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.type = "sine";
    osc.frequency.setValueAtTime(startFreq, now);
    osc.frequency.exponentialRampToValueAtTime(endFreq, now + dur);

    gain.gain.setValueAtTime(MIN_GAIN, now);
    gain.gain.linearRampToValueAtTime(0.051, now + 0.007);
    gain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + dur);

    osc.connect(gain);
    gain.connect(dest);

    osc.onended = () => safeDisconnect(osc, gain);
    osc.start(now);
    osc.stop(now + dur + STOP_PAD_SEC);
  }

  // Level 1 (~ -27 dBFS): Light percussive sine pitch drop (980->420Hz "in" / 520->320Hz "out", 55ms)
  function synthPop(ctx, dest, now, variant) {
    const dur = 0.055;
    const isOut = variant === "out";
    const startFreq = isOut ? 520 : 980;
    const endFreq = isOut ? 320 : 420;

    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.type = "sine";
    osc.frequency.setValueAtTime(startFreq, now);
    osc.frequency.exponentialRampToValueAtTime(endFreq, now + dur);

    gain.gain.setValueAtTime(MIN_GAIN, now);
    gain.gain.linearRampToValueAtTime(0.045, now + 0.004);
    gain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + dur);

    osc.connect(gain);
    gain.connect(dest);

    osc.onended = () => safeDisconnect(osc, gain);
    osc.start(now);
    osc.stop(now + dur + STOP_PAD_SEC);
  }

  // Level 2 (~ -20 dBFS): Warm ascending acoustic-glass triad C5 -> E5 -> G5 (+5c shimmer on G5)
  function synthSuccess(ctx, dest, now) {
    const notes = [
      { freq: 523.25, offset: 0.0, dur: 0.165, amp: 0.068, shimmer: false },
      { freq: 659.25, offset: 0.065, dur: 0.185, amp: 0.072, shimmer: false },
      { freq: 783.99, offset: 0.13, dur: 0.21, amp: 0.064, shimmer: true },
    ];

    for (let i = 0; i < notes.length; i++) {
      const n = notes[i];
      const t0 = now + n.offset;
      const tEnd = t0 + n.dur;

      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(n.freq, t0);

      gain.gain.setValueAtTime(MIN_GAIN, t0);
      gain.gain.linearRampToValueAtTime(n.amp, t0 + 0.009);
      gain.gain.exponentialRampToValueAtTime(MIN_GAIN, tEnd);

      osc.connect(gain);
      gain.connect(dest);

      osc.onended = () => safeDisconnect(osc, gain);
      osc.start(t0);
      osc.stop(tEnd + STOP_PAD_SEC);

      if (n.shimmer) {
        const shimOsc = ctx.createOscillator();
        const shimGain = ctx.createGain();
        shimOsc.type = "sine";
        shimOsc.frequency.setValueAtTime(n.freq, t0);
        shimOsc.detune.setValueAtTime(5, t0);

        shimGain.gain.setValueAtTime(MIN_GAIN, t0);
        shimGain.gain.linearRampToValueAtTime(0.024, t0 + 0.012);
        shimGain.gain.exponentialRampToValueAtTime(MIN_GAIN, tEnd);

        shimOsc.connect(shimGain);
        shimGain.connect(dest);

        shimOsc.onended = () => safeDisconnect(shimOsc, shimGain);
        shimOsc.start(t0);
        shimOsc.stop(tEnd + STOP_PAD_SEC);
      }
    }
  }

  // Level 2.5 (~ -18 dBFS): Calm lowpass-filtered (1100Hz) triangle two-pulse descending cadence
  function synthError(ctx, dest, now) {
    const pulses = [
      { startFreq: 340, endFreq: 240, offset: 0.0, dur: 0.105, amp: 0.13 },
      { startFreq: 260, endFreq: 195, offset: 0.115, dur: 0.125, amp: 0.12 },
    ];

    for (let i = 0; i < pulses.length; i++) {
      const p = pulses[i];
      const t0 = now + p.offset;
      const tEnd = t0 + p.dur;

      const osc = ctx.createOscillator();
      const lp = ctx.createBiquadFilter();
      const gain = ctx.createGain();

      osc.type = "triangle";
      osc.frequency.setValueAtTime(p.startFreq, t0);
      osc.frequency.exponentialRampToValueAtTime(p.endFreq, tEnd);

      lp.type = "lowpass";
      lp.frequency.setValueAtTime(1100, t0);
      lp.Q.setValueAtTime(0.85, t0);

      gain.gain.setValueAtTime(MIN_GAIN, t0);
      gain.gain.linearRampToValueAtTime(p.amp, t0 + 0.008);
      gain.gain.exponentialRampToValueAtTime(MIN_GAIN, tEnd);

      osc.connect(lp);
      lp.connect(gain);
      gain.connect(dest);

      osc.onended = () => safeDisconnect(osc, lp, gain);
      osc.start(t0);
      osc.stop(tEnd + STOP_PAD_SEC);
    }
  }

  /* ---- Public Playback API ---- */

  function playTap() {
    const ctx = getReadyContext();
    if (!ctx) return false;
    if (!allowPlay("tap", DEBOUNCE_MS.tap)) return false;
    const now = ctx.currentTime;
    synthTap(ctx, ctx.destination, now);
    return true;
  }

  function playToggle(isOn) {
    const ctx = getReadyContext();
    if (!ctx) return false;
    if (!allowPlay("toggle", DEBOUNCE_MS.toggle)) return false;
    const now = ctx.currentTime;
    synthToggle(ctx, ctx.destination, now, Boolean(isOn));
    return true;
  }

  function playPop(variant = "in") {
    const ctx = getReadyContext();
    if (!ctx) return false;
    if (!allowPlay("pop", DEBOUNCE_MS.pop)) return false;
    const now = ctx.currentTime;
    synthPop(ctx, ctx.destination, now, variant);
    return true;
  }

  function playSuccess() {
    const ctx = getReadyContext();
    if (!ctx) return false;
    if (!allowPlay("success", DEBOUNCE_MS.success)) return false;
    const now = ctx.currentTime;
    synthSuccess(ctx, ctx.destination, now);
    return true;
  }

  function playError() {
    const ctx = getReadyContext();
    if (!ctx) return false;
    if (!allowPlay("error", DEBOUNCE_MS.error)) return false;
    const now = ctx.currentTime;
    synthError(ctx, ctx.destination, now);
    return true;
  }

  function setMuted(next, options = {}) {
    const nextMuted = Boolean(next);
    const silent = Boolean(options && options.silent);
    writeStoredPref(nextMuted ? "off" : "on");
    if (!nextMuted && !silent) {
      if (!playToggle(true)) {
        unlock().then((ready) => {
          if (ready && !isMuted()) {
            playToggle(true);
          }
        });
      }
    }
    return isMuted();
  }

  /* ---- Offline Calibration Measurement (ux-sound §4 & §9) ---- */

  async function renderPeakDbfs(synthFn) {
    const OfflineCtor = getOfflineAudioContextCtor();
    if (!OfflineCtor) return null;
    const sampleRate = 44100;
    const length = Math.ceil(sampleRate * 0.5);
    const offline = new OfflineCtor(1, length, sampleRate);
    synthFn(offline, offline.destination, 0.005);
    const rendered = await offline.startRendering();
    const data = rendered.getChannelData(0);
    let maxAbs = 0;
    for (let i = 0; i < data.length; i++) {
      const a = Math.abs(data[i]);
      if (a > maxAbs) maxAbs = a;
    }
    const dbfs = 20 * Math.log10(maxAbs + 1e-12);
    return Math.round(dbfs * 10) / 10;
  }

  async function measurePeaks() {
    const [tap, toggleOn, toggleOff, pop, success, error] = await Promise.all([
      renderPeakDbfs((ctx, dest, t) => synthTap(ctx, dest, t)),
      renderPeakDbfs((ctx, dest, t) => synthToggle(ctx, dest, t, true)),
      renderPeakDbfs((ctx, dest, t) => synthToggle(ctx, dest, t, false)),
      renderPeakDbfs((ctx, dest, t) => synthPop(ctx, dest, t, "in")),
      renderPeakDbfs((ctx, dest, t) => synthSuccess(ctx, dest, t)),
      renderPeakDbfs((ctx, dest, t) => synthError(ctx, dest, t)),
    ]);
    return { tap, toggleOn, toggleOff, pop, success, error };
  }

  /* ---- Arm Gesture Unlock at Module Import (ux-sound §7) ---- */

  if (typeof document !== "undefined") {
    document.addEventListener("pointerdown", unlock, { passive: true });
    document.addEventListener("keydown", unlock, { passive: true });
  }

  if (typeof window !== "undefined") {
    window.BKPlanSFX = Object.freeze({
      isMuted,
      setMuted,
      unlock,
      playTap,
      playToggle,
      playPop,
      playSuccess,
      playError,
      measurePeaks,
    });
  }
})();
