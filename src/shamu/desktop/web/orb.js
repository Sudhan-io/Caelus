// S.H.A.M.U. Luminous JARVIS-Style Orb Engine
(() => {
  const TAU = Math.PI * 2;
  const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);

  // Fibonacci golden spiral 3D sphere points (520 points)
  function createSphere(n = 520) {
    return Array.from({ length: n }, (_, i) => {
      const y = 1 - (2 * (i + 0.5)) / n;
      const r = Math.sqrt(1 - y * y);
      const a = i * 2.39996; // Golden ratio angle
      return [Math.cos(a) * r, y, Math.sin(a) * r];
    });
  }

  const DOTS = createSphere(520);

  class JarvisOrb {
    constructor() {
      // Position and physics
      this.x = window.innerWidth - 180;
      this.y = 180;
      this.vx = 0;
      this.vy = 0;
      this.targetX = this.x;
      this.targetY = this.y;
      this.baseRadius = 46;
      this.radius = this.baseRadius;

      // State machine
      this.state = 'idle'; // idle | attention | listening | thinking | speaking | working | error
      this.audioLevel = 0.0;
      this.spin = 0;
      this.pitch = -0.35;
      this.isDragging = false;
      this.dragOffset = [0, 0];
      this.t = 0;

      // Colors
      this.colors = {
        idle: { primary: '#78ffe2', secondary: '#28c4b8', core: '#e6fffa' },
        attention: { primary: '#a8ffed', secondary: '#78ffe2', core: '#ffffff' },
        listening: { primary: '#4fbfa9', secondary: '#1d4a48', core: '#e6fffa' },
        thinking: { primary: '#78ffe2', secondary: '#0e5c60', core: '#a8ffed' },
        speaking: { primary: '#e6fffa', secondary: '#78ffe2', core: '#ffffff' },
        working: { primary: '#28c4b8', secondary: '#0e5c60', core: '#78ffe2' },
        error: { primary: '#ff8a7a', secondary: '#d9383a', core: '#ffffff' },
      };
    }

    setState(newState) {
      if (this.state !== newState) {
        this.state = newState;
        if (window.ShamuSFX) {
          if (newState === 'error') window.ShamuSFX.play('error');
          else if (newState === 'attention') window.ShamuSFX.play('pip');
          else if (newState === 'thinking') window.ShamuSFX.play('whoosh');
        }
      }
    }

    setAudioLevel(lvl) {
      this.audioLevel = clamp(lvl, 0, 1);
    }

    hitTest(px, py) {
      const dx = px - this.x;
      const dy = py - this.y;
      return Math.hypot(dx, dy) <= this.radius * 1.25;
    }

    startDrag(px, py) {
      this.isDragging = true;
      this.dragOffset = [this.x - px, this.y - py];
      if (window.ShamuSFX) window.ShamuSFX.play('boop');
    }

    drag(px, py) {
      if (this.isDragging) {
        this.targetX = px + this.dragOffset[0];
        this.targetY = py + this.dragOffset[1];
      }
    }

    stopDrag() {
      this.isDragging = false;
    }

    update(dt) {
      this.t += dt;

      // Spring-mass-damper movement
      const k = 140, c = 12;
      const ax = (this.targetX - this.x) * k - this.vx * c;
      const ay = (this.targetY - this.y) * k - this.vy * c;
      this.vx += ax * dt;
      this.vy += ay * dt;
      this.x += this.vx * dt;
      this.y += this.vy * dt;

      // Spin velocity based on mode
      const spinRate = this.state === 'thinking' ? 2.4 : this.state === 'speaking' ? 0.9 : 0.35;
      this.spin += spinRate * dt;

      // Jitter in error state
      if (this.state === 'error') {
        this.x += (Math.random() - 0.5) * 1.5;
        this.y += (Math.random() - 0.5) * 1.5;
      }
    }

    render(ctx) {
      const theme = this.colors[this.state] || this.colors.idle;
      const cx = this.x;
      const cy = this.y;
      const t = this.t;
      const lvl = this.audioLevel;

      // Breathing harmonic scale
      const breath = 1 + 0.025 * Math.sin(t * 1.5);
      const voiceWave = (this.state === 'speaking' || this.state === 'listening') ? (lvl * 0.28) : 0.04;
      const effectiveRadius = this.baseRadius * breath * (1 + (this.state === 'thinking' ? 0.08 : 0));

      const cyw = Math.cos(this.spin), syw = Math.sin(this.spin);
      const cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);

      ctx.save();

      // 1. Ambient Glow
      const glowGrad = ctx.createRadialGradient(cx, cy, effectiveRadius * 0.2, cx, cy, effectiveRadius * 1.6);
      glowGrad.addColorStop(0, theme.primary + '33');
      glowGrad.addColorStop(0.5, theme.secondary + '15');
      glowGrad.addColorStop(1, 'transparent');
      ctx.fillStyle = glowGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, effectiveRadius * 1.6, 0, TAU);
      ctx.fill();

      // 2. Render Point Cloud
      for (let i = 0; i < DOTS.length; i++) {
        const p = DOTS[i];
        // Sinusoidal acoustic standing wave bulging points outward
        const wave = Math.sin(p[1] * 8 - t * 8) * 0.5 + Math.sin(p[0] * 6 + t * 4) * 0.5;
        const r = effectiveRadius * (1 + voiceWave * wave);

        let x = p[0] * cyw + p[2] * syw;
        let z = -p[0] * syw + p[2] * cyw;
        let y = p[1] * cp - z * sp;
        z = p[1] * sp + z * cp;

        const screenX = cx + x * r;
        const screenY = cy + y * r;

        // Depth cueing
        if (z < -0.1) {
          ctx.fillStyle = theme.secondary;
          ctx.globalAlpha = 0.28;
          ctx.fillRect(screenX, screenY, 1.4, 1.4);
        } else {
          const lam = clamp(-x * 0.4 - y * 0.6 + z * 0.7, 0, 1);
          ctx.fillStyle = lam > 0.65 ? theme.core : theme.primary;
          ctx.globalAlpha = 0.35 + lam * 0.65;
          const dotSize = z > 0.5 ? 2.4 : 1.8;
          ctx.beginPath();
          ctx.arc(screenX, screenY, dotSize / 2, 0, TAU);
          ctx.fill();
        }
      }

      // 3. Central Luminous Core ("The Heart")
      const heartRadius = 6 + (lvl * 10) + (this.state === 'attention' ? 4 : 0);
      const heartGrad = ctx.createRadialGradient(cx, cy, 1, cx, cy, heartRadius);
      heartGrad.addColorStop(0, theme.core);
      heartGrad.addColorStop(0.6, theme.primary);
      heartGrad.addColorStop(1, 'transparent');
      ctx.fillStyle = heartGrad;
      ctx.globalAlpha = 0.95;
      ctx.beginPath();
      ctx.arc(cx, cy, heartRadius, 0, TAU);
      ctx.fill();

      // 4. Orbiting Scanning HUD Beam during 'thinking'
      if (this.state === 'thinking') {
        ctx.strokeStyle = theme.primary;
        ctx.lineWidth = 1.8;
        ctx.shadowColor = theme.primary;
        ctx.shadowBlur = 8;
        ctx.beginPath();
        const startAngle = t * 3.5;
        ctx.arc(cx, cy, effectiveRadius + 8, startAngle, startAngle + 1.2);
        ctx.stroke();
      }

      ctx.restore();
    }
  }

  window.JarvisOrb = JarvisOrb;
})();
