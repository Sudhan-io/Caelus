// Caelus Activity and Task Trail Cards
(() => {
  class ActivityCards {
    constructor() {
      this.trailEl = document.getElementById('trail-card');
      this.trailBody = document.getElementById('tc-body');
      this.trailTitle = document.getElementById('tc-title');
      this.steps = [];
      this.isOpen = false;
      this.autoDismissTimer = null;
    }

    createPlan(data) {
      this.isOpen = true;
      this.steps = data.steps || [];
      if (this.trailTitle) {
        this.trailTitle.textContent = data.objective || 'Active Task';
      }
      this.renderSteps();
      this.trailEl.classList.add('active');
      this.updatePosition();
      if (window.CaelusSFX) window.CaelusSFX.play('whoosh');
    }

    updateStep(data) {
      const step = this.steps.find((s) => s.id === data.step_id || s.id === Number(data.step_id));
      if (step) {
        step.status = data.status;
        if (data.detail) step.detail = data.detail;
      } else {
        this.steps.push({ id: data.step_id, description: data.detail || `Step ${data.step_id}`, status: data.status });
      }
      this.renderSteps();
      if (data.status === 'ok' && window.CaelusSFX) window.CaelusSFX.play('tick');
      else if (data.status === 'bad' && window.CaelusSFX) window.CaelusSFX.play('error');

      // Check if all steps complete
      const allDone = this.steps.every((s) => s.status === 'ok' || s.status === 'bad');
      if (allDone && this.steps.length > 0) {
        this.startAutoDismiss(6);
      }
    }

    renderSteps() {
      if (!this.trailBody) return;
      this.trailBody.innerHTML = '';
      this.steps.forEach((step) => {
        const row = document.createElement('div');
        row.className = 'tc-row';

        const ring = document.createElement('span');
        ring.className = `tc-ring ${step.status || 'pending'}`;

        const desc = document.createElement('span');
        desc.className = 'tc-desc';
        desc.textContent = step.description || `Step ${step.id}`;

        row.appendChild(ring);
        row.appendChild(desc);
        this.trailBody.appendChild(row);
      });
    }

    startAutoDismiss(seconds = 5) {
      if (this.autoDismissTimer) clearTimeout(this.autoDismissTimer);
      this.autoDismissTimer = setTimeout(() => {
        this.hide();
      }, seconds * 1000);
    }

    hide() {
      this.isOpen = false;
      this.trailEl.classList.remove('active');
    }

    updatePosition() {
      // Anchored to bottom right of screen
      const w = 300;
      const h = this.trailEl.offsetHeight || 140;
      this.trailEl.style.left = `${window.innerWidth - w - 24}px`;
      this.trailEl.style.top = `${window.innerHeight - h - 32}px`;
    }

    hitTest(px, py) {
      if (!this.isOpen) return false;
      const rect = this.trailEl.getBoundingClientRect();
      return (
        px >= rect.left &&
        px <= rect.right &&
        py >= rect.top &&
        py <= rect.bottom
      );
    }
  }

  window.ActivityCards = ActivityCards;
})();
