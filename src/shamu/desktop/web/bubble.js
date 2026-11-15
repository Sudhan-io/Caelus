// S.H.A.M.U. Floating Anchored Speech Bubble
(() => {
  class SpeechBubble {
    constructor() {
      this.el = document.getElementById('speech-bubble');
      this.content = document.getElementById('sb-content');
      this.title = document.getElementById('sb-title');
      this.isOpen = false;
      this.isPinned = false;
      this.text = '';
      this.lingerTimer = null;

      this._initListeners();
    }

    _initListeners() {
      const closeBtn = document.getElementById('sb-close');
      if (closeBtn) {
        closeBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          this.hide();
        });
      }

      const pinBtn = document.getElementById('sb-pin');
      if (pinBtn) {
        pinBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          this.togglePin();
        });
      }

      const expandBtn = document.getElementById('sb-expand');
      if (expandBtn) {
        expandBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (window.workspace) {
            window.workspace.show();
            window.workspace.switchTab('chat');
          }
        });
      }
    }

    togglePin() {
      this.isPinned = !this.isPinned;
      const pinBtn = document.getElementById('sb-pin');
      if (pinBtn) {
        if (this.isPinned) {
          pinBtn.classList.add('pinned');
          pinBtn.title = 'Unpin bubble';
          this.cancelLinger();
        } else {
          pinBtn.classList.remove('pinned');
          pinBtn.title = 'Pin bubble';
          this.startLinger();
        }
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
      this.isPinned = false;
      const pinBtn = document.getElementById('sb-pin');
      if (pinBtn) {
        pinBtn.classList.remove('pinned');
      }
      this.el.classList.remove('active');
      this.text = '';
      if (this.content) this.content.innerHTML = '';
      this.cancelLinger();
    }

    _renderText() {
      if (!this.content) return;
      this.content.innerHTML = this._formatMarkdown(this.text);
      this.content.scrollTop = this.content.scrollHeight;
    }

    _formatMarkdown(text) {
      if (!text) return '';
      // Escape HTML special characters
      let escaped = text
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');

      // Code blocks (```lang ... ```)
      escaped = escaped.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
        return `<pre class="sb-code-block"><code>${code.trim()}</code></pre>`;
      });

      // Inline code (`...`)
      escaped = escaped.replace(/`([^`]+)`/g, '<code class="sb-inline-code">$1</code>');

      // Bold (**...**)
      escaped = escaped.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');

      // Italic (*...*)
      escaped = escaped.replace(/\*([^*]+)\*/g, '<em>$1</em>');

      // Paragraphs & line breaks
      escaped = escaped.replace(/\n\n+/g, '</p><p>');
      escaped = escaped.replace(/\n/g, '<br>');

      return `<p>${escaped}</p>`;
    }

    appendToken(token) {
      if (!this.isOpen) {
        this.show();
      }
      this.text += token;
      this._renderText();
      this.cancelLinger();
    }

    setText(text, title = 'SHAMU') {
      this.show(title);
      this.text = text;
      this._renderText();
      this.startLinger();
    }

    startLinger(explicitSeconds = null) {
      if (this.isPinned) return;
      this.cancelLinger();

      let durationSec = explicitSeconds;
      if (!durationSec) {
        const words = (this.text || '').trim().split(/\s+/).length;
        durationSec = Math.max(7, Math.min(35, Math.round(words * 0.35)));
      }

      this.lingerTimer = setTimeout(() => {
        if (!this.isPinned) {
          this.hide();
        }
      }, durationSec * 1000);
    }

    cancelLinger() {
      if (this.lingerTimer) {
        clearTimeout(this.lingerTimer);
        this.lingerTimer = null;
      }
    }

    updateAnchor(orbX, orbY, orbRadius) {
      if (!this.isOpen) return;

      const w = 420;
      const h = this.el.offsetHeight || 140;

      // Prefer placing to the left of the orb
      let x = orbX - orbRadius - w - 24;
      let y = orbY - h / 2;

      // If near left screen edge, flip to right of the orb
      if (x < 24) {
        x = orbX + orbRadius + 24;
      }

      // If bottom edge touches Windows taskbar area (bottom 65px), reposition above orb
      if (y + h > window.innerHeight - 65) {
        y = orbY - orbRadius - h - 16;
      }
      if (y < 24) {
        y = 24;
      }
      if (x + w > window.innerWidth - 24) {
        x = window.innerWidth - w - 24;
      }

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
