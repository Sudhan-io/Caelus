// S.H.A.M.U. Expanded Workspace Drawer
(() => {
  class WorkspaceDrawer {
    constructor(host) {
      this.host = host;
      this.el = document.getElementById('workspace-drawer');
      this.chatList = document.getElementById('ws-chat-list');
      this.isOpen = false;
      this.activeTab = 'chat';

      this._initListeners();
    }

    _initListeners() {
      const closeBtn = document.getElementById('ws-close');
      if (closeBtn) {
        closeBtn.addEventListener('click', () => this.hide());
      }

      const dashBtn = document.getElementById('ws-btn-open-dashboard');
      if (dashBtn) {
        dashBtn.addEventListener('click', () => {
          if (this.host && this.host.send) {
            this.host.send('shell.open_dashboard', {});
          }
        });
      }

      const tabs = document.querySelectorAll('.ws-tab');
      tabs.forEach((tab) => {
        tab.addEventListener('click', (e) => {
          tabs.forEach((t) => t.classList.remove('active'));
          e.target.classList.add('active');
          this.switchTab(e.target.getAttribute('data-tab'));
        });
      });
    }

    show() {
      this.isOpen = true;
      this.el.classList.add('open');
      if (window.ShamuSFX) window.ShamuSFX.play('whoosh');
    }

    hide() {
      this.isOpen = false;
      this.el.classList.remove('open');
    }

    toggle() {
      if (this.isOpen) this.hide();
      else this.show();
    }

    switchTab(tabId) {
      this.activeTab = tabId;
      const tabs = document.querySelectorAll('.ws-tab');
      tabs.forEach((t) => {
        if (t.getAttribute('data-tab') === tabId) {
          t.classList.add('active');
        } else {
          t.classList.remove('active');
        }
      });
      const panes = document.querySelectorAll('.ws-pane');
      panes.forEach((p) => {
        if (p.id === `pane-${tabId}`) {
          p.style.display = 'block';
        } else {
          p.style.display = 'none';
        }
      });
    }

    addMessage(role, text) {
      if (!this.chatList) return;
      const msg = document.createElement('div');
      msg.className = `chat-msg ${role}`;
      msg.textContent = `${role === 'user' ? 'YOU: ' : 'SHAMU: '} ${text}`;
      this.chatList.appendChild(msg);
      this.chatList.scrollTop = this.chatList.scrollHeight;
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

  window.WorkspaceDrawer = WorkspaceDrawer;
})();
