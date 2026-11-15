// S.H.A.M.U. Floating Ask Bar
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
      }
      this.isOpen = true;
      this.el.classList.add('active');
      this.updatePosition();
      this.input.focus();
      if (window.ShamuSFX) window.ShamuSFX.play('pip');
    }

    hide() {
      if (!this.isOpen) return;
      this.isOpen = false;
      this.el.classList.remove('active');
      this.input.value = '';
      this.input.style.height = '20px';
      this.input.blur();
    }

    toggle(x, y) {
      if (this.isOpen) this.hide();
      else this.show(x, y);
    }

    setCursor(x, y) {
      this.cursor = [x, y];
      if (this.isOpen && document.activeElement !== this.input) {
        this.updatePosition();
      }
    }

    updatePosition() {
      const [cx, cy] = this.cursor;
      const w = 340;
      const h = this.el.offsetHeight || 42;

      let x = cx + 20;
      let y = cy + 12;

      // Screen boundary collision handling
      if (x + w > window.innerWidth - 16) x = cx - w - 16;
      if (y + h > window.innerHeight - 16) y = cy - h - 16;
      if (x < 16) x = 16;
      if (y < 16) y = 16;

      this.el.style.left = `${Math.round(x)}px`;
      this.el.style.top = `${Math.round(y)}px`;
    }

    submit() {
      const text = this.input.value.trim();
      if (!text) return;
      if (window.ShamuSFX) window.ShamuSFX.play('boop');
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
