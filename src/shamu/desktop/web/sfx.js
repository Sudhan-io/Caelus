// S.H.A.M.U. Web Audio Procedural Audio Synthesizer
(() => {
  let ctx = null;
  let userInteracted = false;

  function initAudioContext() {
    if (!ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        try {
          ctx = new AudioCtx();
        } catch (e) {
          ctx = null;
        }
      }
    }
    if (ctx && ctx.state === 'suspended') {
      ctx.resume().catch(() => {});
    }
    return ctx;
  }

  // Register one-time user interaction listeners to satisfy Chromium autoplay policy
  function handleUserGesture() {
    userInteracted = true;
    initAudioContext();
    if (ctx && ctx.state === 'running') {
      ['pointerdown', 'mousedown', 'keydown', 'touchstart'].forEach((ev) => {
        window.removeEventListener(ev, handleUserGesture, true);
      });
    }
  }

  ['pointerdown', 'mousedown', 'keydown', 'touchstart'].forEach((ev) => {
    window.addEventListener(ev, handleUserGesture, { capture: true, passive: true });
  });

  const SFX = {
    unlock() {
      handleUserGesture();
    },

    play(name) {
      try {
        // If user has not yet interacted with the webview, do not attempt to start AudioContext
        if (!userInteracted && (!ctx || ctx.state !== 'running')) {
          return;
        }

        const ac = initAudioContext();
        if (!ac || ac.state !== 'running') {
          return;
        }

        const now = ac.currentTime;

        if (name === 'boop') {
          const osc = ac.createOscillator();
          const gain = ac.createGain();
          osc.type = 'triangle';
          osc.frequency.setValueAtTime(640, now);
          osc.frequency.exponentialRampToValueAtTime(880, now + 0.08);
          gain.gain.setValueAtTime(0.2, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.08);
          osc.connect(gain);
          gain.connect(ac.destination);
          osc.start(now);
          osc.stop(now + 0.09);
        } else if (name === 'pip') {
          const osc = ac.createOscillator();
          const gain = ac.createGain();
          osc.type = 'sine';
          osc.frequency.setValueAtTime(1400, now);
          gain.gain.setValueAtTime(0.12, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.04);
          osc.connect(gain);
          gain.connect(ac.destination);
          osc.start(now);
          osc.stop(now + 0.05);
        } else if (name === 'tick') {
          const osc = ac.createOscillator();
          const gain = ac.createGain();
          osc.type = 'square';
          osc.frequency.setValueAtTime(1200, now);
          gain.gain.setValueAtTime(0.08, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.03);
          osc.connect(gain);
          gain.connect(ac.destination);
          osc.start(now);
          osc.stop(now + 0.04);
        } else if (name === 'error') {
          const osc = ac.createOscillator();
          const gain = ac.createGain();
          osc.type = 'sawtooth';
          osc.frequency.setValueAtTime(160, now);
          osc.frequency.linearRampToValueAtTime(110, now + 0.25);
          gain.gain.setValueAtTime(0.22, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.25);
          osc.connect(gain);
          gain.connect(ac.destination);
          osc.start(now);
          osc.stop(now + 0.26);
        } else if (name === 'whoosh') {
          const bufferSize = Math.floor(ac.sampleRate * 0.15);
          const buffer = ac.createBuffer(1, bufferSize, ac.sampleRate);
          const data = buffer.getChannelData(0);
          for (let i = 0; i < bufferSize; i++) {
            data[i] = Math.random() * 2 - 1;
          }
          const noise = ac.createBufferSource();
          noise.buffer = buffer;
          const filter = ac.createBiquadFilter();
          filter.type = 'bandpass';
          filter.frequency.setValueAtTime(1800, now);
          filter.frequency.exponentialRampToValueAtTime(400, now + 0.15);
          const gain = ac.createGain();
          gain.gain.setValueAtTime(0.15, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.15);
          noise.connect(filter);
          filter.connect(gain);
          gain.connect(ac.destination);
          noise.start(now);
          noise.stop(now + 0.16);
        }
      } catch (e) {
        // Audio error suppressed cleanly
      }
    },
  };

  window.ShamuSFX = SFX;
})();
