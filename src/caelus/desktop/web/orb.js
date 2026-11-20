// Caelus Luminous JARVIS-Style Orb Engine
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
      // Dimensions: intentional, prominent JARVIS companion size (configurable)
      let savedSize = 68;
      try {
        const s = parseInt(localStorage.getItem('caelus_orb_size'), 10);
        if (!isNaN(s) && s >= 40 && s <= 120) savedSize = s;
      } catch (e) {}
      this.baseRadius = savedSize;
      this.radius = this.baseRadius;

      // Position and physics: default bottom-right dock over desktop
      let defaultX = window.innerWidth - 150;
      let defaultY = window.innerHeight - 180;
      try {
        const saved = localStorage.getItem('caelus_orb_pos');
        if (saved) {
          const p = JSON.parse(saved);
          if (p && typeof p.x === 'number' && typeof p.y === 'number') {
            defaultX = clamp(p.x, this.radius + 20, window.innerWidth - this.radius - 20);
            defaultY = clamp(p.y, this.radius + 20, window.innerHeight - this.radius - 20);
          }
        }
      } catch (e) {}

      this.x = defaultX;
      this.y = defaultY;
      this.vx = 0;
      this.vy = 0;
      this.targetX = this.x;
      this.targetY = this.y;

      // State machine
      this.state = 'idle'; // idle | attention | listening | thinking | speaking | working | error
      this.audioLevel = 0.0;
      this.spin = 0;
      this.pitch = -0.32;
      this.isDragging = false;
      this.dragOffset = [0, 0];
      this.t = 0;

      // Distinct, unmistakable visual themes per state
      this.colors = {
        idle: { primary: '#00ffcc', secondary: '#008877', core: '#ffffff', glow: 'rgba(0, 255, 204, 0.25)' },
        attention: { primary: '#ffffff', secondary: '#00ffcc', core: '#ffffff', glow: 'rgba(255, 255, 255, 0.5)' },
        listening: { primary: '#00ff66', secondary: '#006622', core: '#e6fffa', glow: 'rgba(0, 255, 102, 0.35)' },
        thinking: { primary: '#ffaa00', secondary: '#cc6600', core: '#fff5cc', glow: 'rgba(255, 170, 0, 0.45)' },
        speaking: { primary: '#00c3ff', secondary: '#0066cc', core: '#ffffff', glow: 'rgba(0, 195, 255, 0.35)' },
        working: { primary: '#b544fe', secondary: '#6611aa', core: '#f5e8ff', glow: 'rgba(181, 68, 254, 0.35)' },
        error: { primary: '#ff3344', secondary: '#990011', core: '#ffffff', glow: 'rgba(255, 51, 68, 0.5)' },
      };
    }

    setState(newState) {
      const stateMap = {
        'idle': 'idle',
        'ready': 'idle',
        'listening': 'listening',
        'thinking': 'thinking',
        'processing': 'thinking',
        'speaking': 'speaking',
        'working': 'working',
        'tool_executing': 'working',
        'waiting_approval': 'attention',
        'attention': 'attention',
        'error': 'error',
      };
      const mapped = stateMap[newState] || 'idle';
      if (this.state !== mapped) {
        this.state = mapped;
        if (window.CaelusSFX) {
          if (mapped === 'error') window.CaelusSFX.play('error');
          else if (mapped === 'attention') window.CaelusSFX.play('pip');
          else if (mapped === 'thinking') window.CaelusSFX.play('whoosh');
        }
      }
    }

    setSize(size) {
      this.baseRadius = clamp(size, 40, 120);
      this.radius = this.baseRadius;
      try {
        localStorage.setItem('caelus_orb_size', this.baseRadius.toString());
      } catch (e) {}
    }

    resetPosition() {
      this.targetX = window.innerWidth - 150;
      this.targetY = window.innerHeight - 180;
      this.vx = 0;
      this.vy = 0;
      try {
        localStorage.removeItem('caelus_orb_pos');
      } catch (e) {}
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
      if (window.CaelusSFX) window.CaelusSFX.play('boop');
    }

    drag(px, py) {
      if (this.isDragging) {
        this.targetX = px + this.dragOffset[0];
        this.targetY = py + this.dragOffset[1];
      }
    }

    stopDrag() {
      this.isDragging = false;
      try {
        localStorage.setItem('caelus_orb_pos', JSON.stringify({ x: Math.round(this.targetX), y: Math.round(this.targetY) }));
      } catch (e) {}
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
      const spinRate = this.state === 'thinking' ? 4.8 : this.state === 'speaking' ? 1.4 : this.state === 'working' ? 2.5 : 0.45;
      this.spin += spinRate * dt;

      // Jitter in error state
      if (this.state === 'error') {
        this.x += (Math.random() - 0.5) * 2.0;
        this.y += (Math.random() - 0.5) * 2.0;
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

      // 4. Orbiting Dual Counter-Rotating Scanning HUD Arcs during 'thinking'
      if (this.state === 'thinking') {
        ctx.save();
        ctx.shadowColor = theme.primary;
        ctx.shadowBlur = 14;

        // Inner fast gold arc
        ctx.strokeStyle = theme.primary;
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        const startAngle = t * 5.2;
        ctx.arc(cx, cy, effectiveRadius + 14, startAngle, startAngle + 1.8);
        ctx.stroke();

        // Outer counter-rotating amber arc
        ctx.strokeStyle = theme.secondary;
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        const startAngle2 = -t * 3.8;
        ctx.arc(cx, cy, effectiveRadius + 24, startAngle2, startAngle2 + 1.2);
        ctx.stroke();

        ctx.restore();
      } else if (this.state === 'listening') {
        // Listening audio radar ripple
        ctx.save();
        ctx.strokeStyle = theme.primary;
        ctx.lineWidth = 1.5;
        ctx.globalAlpha = 0.6;
        ctx.beginPath();
        ctx.arc(cx, cy, effectiveRadius + 8 + lvl * 20, 0, TAU);
        ctx.stroke();
        ctx.restore();
      }

      ctx.restore();
    }
  }

  window.JarvisOrb = JarvisOrb;
})();
