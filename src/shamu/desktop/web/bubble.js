// S.H.A.M.U. Floating Anchored Speech Bubble
(() => {
  class SpeechBubble {
    constructor() {
      this.el = document.getElementById('speech-bubble');
      this.content = document.getElementById('sb-content');
      this.title = document.getElementById('sb-title');
      this.isOpen = false;
      this.text = '';
      this.lingerTimer = null;

      const closeBtn = document.getElementById('sb-close');
      if (closeBtn) {
        closeBtn.addEventListener('click', () => this.hide());
      }
    }

    show(title = 'SHAMU') {
      this.isOpen = true;
      if (this.title) this.title.textContent = title;
      this.el.classList.add('active');
      this.cancelLinger();
    }

    hide() {
      this.isOpen = false;
      this.el.classList.remove('active');
      this.text = '';
      if (this.content) this.content.textContent = '';
      this.cancelLinger();
    }

    appendToken(token) {
      if (!this.isOpen) {
        this.show();
      }
      this.text += token;
      if (this.content) {
        this.content.textContent = this.text;
        this.content.scrollTop = this.content.scrollHeight;
      }
      this.cancelLinger();
    }

    setText(text, title = 'SHAMU') {
      this.show(title);
      this.text = text;
      if (this.content) {
        this.content.textContent = text;
      }
      this.startLinger();
    }

    startLinger(seconds = 6) {
      this.cancelLinger();
      this.lingerTimer = setTimeout(() => {
        this.hide();
      }, seconds * 1000);
    }

    cancelLinger() {
      if (this.lingerTimer) {
        clearTimeout(this.lingerTimer);
        this.lingerTimer = null;
      }
    }

    updateAnchor(orbX, orbY, orbRadius) {
      if (!this.isOpen) return;

      const w = 400;
      const h = this.el.offsetHeight || 130;
      let x = orbX - orbRadius - w - 24;
      let y = orbY - h / 2;

      // Flip to right if hitting left screen edge
      if (x < 20) {
        x = orbX + orbRadius + 24;
      }
      if (x + w > window.innerWidth - 20) {
        x = window.innerWidth - w - 20;
      }
      if (y < 20) y = 20;
      if (y + h > window.innerHeight - 20) y = window.innerHeight - h - 20;

      this.el.style.left = `${Math.round(x)}px`;
      this.el.style.top = `${Math.round(y)}px`;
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

  window.SpeechBubble = SpeechBubble;
})();
