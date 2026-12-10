/* BK Plan — Butler Sonic UX Engine (100% Procedural Web Audio API, Zero External Assets) */

(() => {
  "use strict";

  const STORAGE_KEY = "bkplan_sfx";
  const VOLUME_STORAGE_KEY = "bkplan_sfx_volume";
  const DEFAULT_VOLUME = 1.0;
  const MIN_GAIN = 0.001;
  const STOP_PAD_SEC = 0.01;
  const NOISE_DURATION_SEC = 0.1;
  const RESUME_MAX_DELAY_MS = 250;

  const DEBOUNCE_MS = {
    tap: 90,
    toggle: 90,
    pop: 90,
    success: 350,
    error: 350,
  };

  let audioCtx = null;
  let masterGain = null;
  let memoryMuteOverride = null; // Fallback & in-memory cache
  let memoryVolumeOverride = null;
  let muteCacheLoaded = false;
  let volumeCacheLoaded = false;
  const lastPlayedAt = Object.create(null);
  const noiseBufferCache = typeof WeakMap !== "undefined" ? new WeakMap() : null;

  /* ---- Preference State (Respects prefers-reduced-motion unless explicitly overridden) ---- */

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

  function readStoredPref() {
    if (muteCacheLoaded) return memoryMuteOverride;
    muteCacheLoaded = true;
    try {
      if (typeof localStorage === "undefined") return memoryMuteOverride;
      const val = localStorage.getItem(STORAGE_KEY);
      memoryMuteOverride = val === "on" || val === "off" ? val : null;
      return memoryMuteOverride;
    } catch {
      return memoryMuteOverride;
    }
  }

  function writeStoredPref(pref) {
    memoryMuteOverride = pref;
    muteCacheLoaded = true;
    try {
      if (typeof localStorage !== "undefined") {
        localStorage.setItem(STORAGE_KEY, pref);
      }
    } catch {
      // Ignore storage quota or privacy-mode errors.
    }
  }

  function clampVolume(raw) {
    const num = Number(raw);
    if (!Number.isFinite(num)) return DEFAULT_VOLUME;
    return Math.round(Math.max(0, Math.min(1, num)) * 100) / 100;
  }

  function readStoredVolume() {
    if (volumeCacheLoaded) {
      return memoryVolumeOverride == null ? DEFAULT_VOLUME : clampVolume(memoryVolumeOverride);
    }
    volumeCacheLoaded = true;
    try {
      if (typeof localStorage === "undefined") {
        return memoryVolumeOverride == null ? DEFAULT_VOLUME : clampVolume(memoryVolumeOverride);
      }
      const raw = localStorage.getItem(VOLUME_STORAGE_KEY);
      if (raw === null || raw === "") {
        return memoryVolumeOverride == null ? DEFAULT_VOLUME : clampVolume(memoryVolumeOverride);
      }
      const num = Number(raw);
      memoryVolumeOverride = Number.isFinite(num) ? clampVolume(num) : DEFAULT_VOLUME;
      return memoryVolumeOverride;
    } catch {
      return memoryVolumeOverride == null ? DEFAULT_VOLUME : clampVolume(memoryVolumeOverride);
    }
  }

  function writeStoredVolume(vol) {
    const clean = clampVolume(vol);
    memoryVolumeOverride = clean;
    volumeCacheLoaded = true;
    try {
      if (typeof localStorage !== "undefined") {
        localStorage.setItem(VOLUME_STORAGE_KEY, String(clean));
      }
    } catch {
      // Ignore storage quota or privacy-mode errors.
    }
    return clean;
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("storage", (e) => {
      if (e.key === STORAGE_KEY) muteCacheLoaded = false;
      if (e.key === VOLUME_STORAGE_KEY) volumeCacheLoaded = false;
    });
  }

  function getVolume() {
    return readStoredVolume();
  }

  function isReducedMotionMuted() {
    return readStoredPref() === null && prefersReducedMotion();
  }

  function isMuted() {
    const pref = readStoredPref();
    if (pref === "off") return true;
    if (pref === "on") return getVolume() <= 0;
    if (prefersReducedMotion()) return true;
    return getVolume() <= 0;
  }

  /* ---- AudioContext Singleton & Reusable Noise Buffer ---- */

  function nowMillis() {
    return typeof performance !== "undefined" && typeof performance.now === "function"
      ? performance.now()
      : Date.now();
  }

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
    // Deterministic white noise (LCG) for repeatable offline peak calibration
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
      masterGain = null;
      getNoiseBuffer(audioCtx);
      return audioCtx;
    } catch {
      audioCtx = null;
      masterGain = null;
      return null;
    }
  }

  function getMasterOutput(ctx) {
    if (!ctx) return null;
    if (typeof ctx.createGain !== "function") return ctx.destination;
    if (!masterGain || masterGain.context !== ctx) {
      masterGain = ctx.createGain();
      masterGain.connect(ctx.destination);
    }
    const vol = getVolume();
    try {
      masterGain.gain.setValueAtTime(vol, ctx.currentTime || 0);
    } catch {
      masterGain.gain.value = vol;
    }
    return masterGain;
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

  function allowPlay(key, minGapMs) {
    const t = nowMillis();
    const prev = lastPlayedAt[key];
    if (typeof prev === "number" && t - prev < minGapMs) {
      return false;
    }
    lastPlayedAt[key] = t;
    return true;
  }

  function schedulePlay(key, minGapMs, synthFn) {
    if (isMuted()) return false;
    const ctx = ensureContext();
    if (!ctx) return false;
    const out = getMasterOutput(ctx);
    if (!out) return false;

    // Synchronous fast-path when AudioContext is already running
    if (ctx.state === "running") {
      if (!allowPlay(key, minGapMs)) return false;
      const now = ctx.currentTime;
      synthFn(ctx, out, now);
      return true;
    }

    // Bounded async resume retry prevents first-click drop on Windows WASAPI/Edge
    if (ctx.state === "suspended") {
      const tStart = nowMillis();
      unlock().then((ready) => {
        if (
          ready &&
          !isMuted() &&
          audioCtx &&
          audioCtx.state === "running" &&
          nowMillis() - tStart < RESUME_MAX_DELAY_MS &&
          allowPlay(key, minGapMs)
        ) {
          const liveOut = getMasterOutput(audioCtx);
          if (!liveOut) return;
          const now = audioCtx.currentTime;
          synthFn(audioCtx, liveOut, now);
        }
      });
    }
    return false;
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

  // Level 1 (-16..-14 dBFS): Crisp 34ms bandpass noise (2200Hz, Q=2.4) + warm 340->190Hz body
  function synthTap(ctx, dest, now) {
    const noiseDur = 0.034;
    const bodyDur = 0.036;

    const buffer = getNoiseBuffer(ctx);
    if (buffer) {
      const src = ctx.createBufferSource();
      const bp = ctx.createBiquadFilter();
      const nGain = ctx.createGain();

      src.buffer = buffer;
      bp.type = "bandpass";
      bp.frequency.setValueAtTime(2200, now);
      bp.Q.setValueAtTime(2.4, now);

      nGain.gain.setValueAtTime(MIN_GAIN, now);
      nGain.gain.linearRampToValueAtTime(0.27, now + 0.002);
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
    osc.frequency.setValueAtTime(340, now);
    osc.frequency.exponentialRampToValueAtTime(190, now + noiseDur);

    bGain.gain.setValueAtTime(MIN_GAIN, now);
    bGain.gain.linearRampToValueAtTime(0.165, now + 0.002);
    bGain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + bodyDur);

    osc.connect(bGain);
    bGain.connect(dest);

    osc.onended = () => safeDisconnect(osc, bGain);
    osc.start(now);
    osc.stop(now + bodyDur + STOP_PAD_SEC);
  }

  // Level 1 (-16..-14 dBFS): Fuller warm sine/triangle sweep (540->820Hz ON / 760->480Hz OFF, 105ms)
  function synthToggle(ctx, dest, now, isOn) {
    const dur = 0.105;
    const startFreq = isOn ? 540 : 760;
    const endFreq = isOn ? 820 : 480;

    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(startFreq, now);
    osc.frequency.exponentialRampToValueAtTime(endFreq, now + dur);

    gain.gain.setValueAtTime(MIN_GAIN, now);
    gain.gain.linearRampToValueAtTime(0.155, now + 0.006);
    gain.gain.setValueAtTime(0.155, now + 0.016); // Brief 10ms sustain for laptop clarity
    gain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + dur);

    osc.connect(gain);
    gain.connect(dest);

    osc.onended = () => safeDisconnect(osc, gain);
    osc.start(now);
    osc.stop(now + dur + STOP_PAD_SEC);

    // Subtle lowpassed triangle harmonic layer for tactile warmth
    const tri = ctx.createOscillator();
    const lp = ctx.createBiquadFilter();
    const tGain = ctx.createGain();
    tri.type = "triangle";
    tri.frequency.setValueAtTime(startFreq, now);
    tri.frequency.exponentialRampToValueAtTime(endFreq, now + dur);

    lp.type = "lowpass";
    lp.frequency.setValueAtTime(1800, now);
    lp.Q.setValueAtTime(0.7, now);

    tGain.gain.setValueAtTime(MIN_GAIN, now);
    tGain.gain.linearRampToValueAtTime(0.03, now + 0.006);
    tGain.gain.setValueAtTime(0.03, now + 0.016);
    tGain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + dur);

    tri.connect(lp);
    lp.connect(tGain);
    tGain.connect(dest);

    tri.onended = () => safeDisconnect(tri, lp, tGain);
    tri.start(now);
    tri.stop(now + dur + STOP_PAD_SEC);
  }

  // Level 1 (-16..-14 dBFS): Crisp tactile glass pop (1050->440Hz "in" / 560->320Hz "out", 65ms)
  function synthPop(ctx, dest, now, variant) {
    const dur = 0.065;
    const isOut = variant === "out";
    const startFreq = isOut ? 560 : 1050;
    const endFreq = isOut ? 320 : 440;

    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.type = "sine";
    osc.frequency.setValueAtTime(startFreq, now);
    osc.frequency.exponentialRampToValueAtTime(endFreq, now + dur);

    gain.gain.setValueAtTime(MIN_GAIN, now);
    gain.gain.linearRampToValueAtTime(0.18, now + 0.004);
    gain.gain.setValueAtTime(0.172, now + 0.01);
    gain.gain.exponentialRampToValueAtTime(MIN_GAIN, now + dur);

    osc.connect(gain);
    gain.connect(dest);

    osc.onended = () => safeDisconnect(osc, gain);
    osc.start(now);
    osc.stop(now + dur + STOP_PAD_SEC);
  }

  // Level 2 (-11..-9 dBFS): Rich ascending acoustic-glass triad C5 -> E5 -> G5 (+6c shimmer on G5)
  function synthSuccess(ctx, dest, now) {
    const notes = [
      { freq: 523.25, offset: 0.0, dur: 0.19, amp: 0.21, shimmer: false },
      { freq: 659.25, offset: 0.065, dur: 0.21, amp: 0.225, shimmer: false },
      { freq: 783.99, offset: 0.13, dur: 0.23, amp: 0.205, shimmer: true },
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
      gain.gain.linearRampToValueAtTime(n.amp, t0 + 0.008);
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
        shimOsc.detune.setValueAtTime(6, t0);

        shimGain.gain.setValueAtTime(MIN_GAIN, t0);
        shimGain.gain.linearRampToValueAtTime(0.075, t0 + 0.012);
        shimGain.gain.exponentialRampToValueAtTime(MIN_GAIN, tEnd);

        shimOsc.connect(shimGain);
        shimGain.connect(dest);

        shimOsc.onended = () => safeDisconnect(shimOsc, shimGain);
        shimOsc.start(t0);
        shimOsc.stop(tEnd + STOP_PAD_SEC);
      }
    }
  }

  // Level 2.5 (-10..-8 dBFS): Informative two-pulse lowpass-filtered (1400Hz) triangle cadence
  function synthError(ctx, dest, now) {
    const pulses = [
      { startFreq: 360, endFreq: 250, offset: 0.0, dur: 0.115, amp: 0.365 },
      { startFreq: 270, endFreq: 200, offset: 0.125, dur: 0.135, amp: 0.335 },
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
      lp.frequency.setValueAtTime(1400, t0);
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
    return schedulePlay("tap", DEBOUNCE_MS.tap, synthTap);
  }

  function playToggle(isOn) {
    const flag = Boolean(isOn);
    return schedulePlay("toggle", DEBOUNCE_MS.toggle, (ctx, dest, now) =>
      synthToggle(ctx, dest, now, flag)
    );
  }

  function playPop(variant = "in") {
    return schedulePlay("pop", DEBOUNCE_MS.pop, (ctx, dest, now) =>
      synthPop(ctx, dest, now, variant)
    );
  }

  function playSuccess() {
    return schedulePlay("success", DEBOUNCE_MS.success, synthSuccess);
  }

  function playError() {
    return schedulePlay("error", DEBOUNCE_MS.error, synthError);
  }

  function setMuted(next, options = {}) {
    const nextMuted = Boolean(next);
    const silent = Boolean(options && options.silent);
    if (!nextMuted && getVolume() <= 0) {
      writeStoredVolume(0.7);
    }
    writeStoredPref(nextMuted ? "off" : "on");
    if (audioCtx && masterGain && audioCtx.state !== "closed") {
      try {
        masterGain.gain.setValueAtTime(nextMuted ? 0 : getVolume(), audioCtx.currentTime || 0);
      } catch {
        masterGain.gain.value = nextMuted ? 0 : getVolume();
      }
    }
    if (!nextMuted && !silent) {
      playToggle(true);
    }
    return isMuted();
  }

  function setVolume(nextVol, options = {}) {
    const clean = writeStoredVolume(nextVol);
    const keepMuted = Boolean(options && options.keepMuted);
    if (clean > 0 && !keepMuted && (readStoredPref() === "off" || isReducedMotionMuted())) {
      writeStoredPref("on");
    }
    if (audioCtx && masterGain && audioCtx.state !== "closed") {
      try {
        masterGain.gain.setValueAtTime(isMuted() ? 0 : clean, audioCtx.currentTime || 0);
      } catch {
        masterGain.gain.value = isMuted() ? 0 : clean;
      }
    }
    if (options && options.preview && clean > 0 && !isMuted()) {
      playTap();
    }
    return clean;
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

  /* ---- Arm Gesture Unlock at Module Import ---- */

  function unlockIfEnabled() {
    if (isMuted()) return;
    unlock();
  }

  if (typeof document !== "undefined") {
    document.addEventListener("pointerdown", unlockIfEnabled, { passive: true });
    document.addEventListener("keydown", unlockIfEnabled, { passive: true });
  }

  if (typeof window !== "undefined") {
    window.BKPlanSFX = Object.freeze({
      isMuted,
      isReducedMotionMuted,
      setMuted,
      getVolume,
      setVolume,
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
