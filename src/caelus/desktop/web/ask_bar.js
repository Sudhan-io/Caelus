// Caelus Floating Ask Bar
(() => {
  class AskBar {
    constructor(host) {
      this.host = host;
      this.el = document.getElementById('ask-bar');
      this.input = document.getElementById('ask-input');
      this.isOpen = false;
      this.cursor = [window.innerWidth / 2, window.innerHeight / 2];

      this._initListeners();
    }

    _initListeners() {
      if (!this.input) return;

      this.input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault();
          this.submit();
        } else if (e.key === 'Escape') {
          e.preventDefault();
          this.hide();
        }
      });

      this.input.addEventListener('input', () => {
        this.input.style.height = 'auto';
        this.input.style.height = `${Math.min(this.input.scrollHeight, 100)}px`;
      });
    }

    show(x = null, y = null) {
      if (x !== null && y !== null) {
        this.cursor = [x, y];
      } else if (window.orb) {
        this.cursor = [Math.max(window.innerWidth / 2, window.orb.x - 240), Math.max(100, window.orb.y - 60)];
      } else {
        this.cursor = [window.innerWidth / 2, window.innerHeight * 0.45];
      }
      this.isOpen = true;
      this.el.classList.add('active');
      this.updatePosition();
      this.input.focus();
      if (this.host && typeof this.host.send === 'function') {
        this.host.send('shell.set_hot', { hot: true });
      }
      if (window.CaelusSFX) window.CaelusSFX.play('pip');
    }

    hide() {
      if (!this.isOpen) return;
      this.isOpen = false;
      this.el.classList.remove('active');
      this.input.value = '';
      this.input.style.height = '24px';
      this.input.blur();
      if (this.host && typeof this.host.send === 'function') {
        this.host.send('shell.set_hot', { hot: false });
      }
    }

    toggle(x, y) {
      if (this.isOpen) this.hide();
      else this.show(x, y);
    }

    setCursor(x, y) {
      if (!this.isOpen) {
        this.cursor = [x, y];
      }
    }

    updatePosition() {
      const [cx, cy] = this.cursor;
      const w = 440;
      const h = this.el.offsetHeight || 50;

      let x = cx - w / 2;
      let y = cy - h / 2;

      // Screen boundary collision handling
      if (x + w > window.innerWidth - 20) x = window.innerWidth - w - 20;
      if (y + h > window.innerHeight - 20) y = window.innerHeight - h - 20;
      if (x < 20) x = 20;
      if (y < 20) y = 20;

      this.el.style.left = `${Math.round(x)}px`;
      this.el.style.top = `${Math.round(y)}px`;
    }

    submit() {
      const text = this.input.value.trim();
      if (!text) return;
      if (window.CaelusSFX) window.CaelusSFX.play('boop');
      this.host.send('agent.prompt', { text });
      this.hide();
    }

    hitTest(px, py) {
      if (!this.isOpen) return false;
      const rect = this.el.getBoundingClientRect();
      return (
        px >= rect.left &&
        px <= rect.right &&
        py >= rect.top &&
        py <= rect.bottom
      );
    }
  }

  window.AskBar = AskBar;
})();
