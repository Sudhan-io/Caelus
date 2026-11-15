// S.H.A.M.U. Desktop Frontend Host Bridge & Render Loop
(() => {
  let bridge = null;
  let orb = null;
  let askBar = null;
  let bubble = null;
  let cards = null;
  let workspace = null;

  let isHot = false;
  let lastTime = performance.now();
  const canvas = document.getElementById('stage');
  const ctx = canvas.getContext('2d');

  function resizeCanvas() {
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
  }
  window.addEventListener('resize', resizeCanvas);
  resizeCanvas();

  // Send an IPC message to Python backend
  function send(topic, payload = {}, type = 'command') {
    if (!bridge) {
      console.warn('Bridge not connected yet, dropping message:', topic);
      return;
    }
    const msg = {
      version: '1.0',
      id: `msg_${Math.random().toString(36).substring(2, 10)}`,
      source: 'frontend',
      type: type,
      topic: topic,
      payload: payload,
      timestamp: Date.now() / 1000,
    };
    bridge.postMessage(JSON.stringify(msg));
  }

  // Set Win32 click-through status
  function setHot(hot) {
    if (hot !== isHot) {
      isHot = hot;
      send('shell.set_hot', { hot: isHot });
    }
  }

  // Handle incoming IPC messages from Python
  function handleMessage(rawStr) {
    try {
      const msg = JSON.parse(rawStr);
      const topic = msg.topic;
      const p = msg.payload || {};

      switch (topic) {
        case 'agent.state':
        case 'companion.state_changed':
          if (p.state) orb.setState(p.state);
          break;
        case 'companion.set_size':
          if (p.size) orb.setSize(p.size);
          break;
        case 'companion.reset_position':
          orb.resetPosition();
          break;
        case 'agent.status':
          if (p.status) {
            if (p.status === 'Thinking...') orb.setState('thinking');
            else if (p.status === 'Ready') orb.setState('idle');
          }
          break;
        case 'agent.token':
          if (p.token) {
            bubble.appendToken(p.token);
            if (workspace) workspace.addMessage('assistant', p.token);
          }
          break;
        case 'agent.turn_complete':
          orb.setState('idle');
          bubble.startLinger(5);
          break;
        case 'voice.audio_level':
          orb.setAudioLevel(p.level || 0);
          break;
        case 'voice.transcription':
          if (p.text) {
            bubble.setText(p.text, 'TRANSCRIPTION');
            if (workspace) workspace.addMessage('user', p.text);
          }
          break;
        case 'task.plan_created':
          cards.createPlan(p);
          break;
        case 'task.step_progress':
          cards.updateStep(p);
          break;
        case 'workspace.toggle':
          workspace.toggle();
          break;
        case 'workspace.open_settings':
          workspace.show();
          workspace.switchTab('settings');
          setHot(true);
          break;
        case 'askbar.toggle':
          if (askBar.isOpen) {
            askBar.hide();
            setHot(false);
          } else {
            askBar.show(orb.x - 240, orb.y);
            setHot(true);
            setTimeout(() => { if (askBar.input) askBar.input.focus(); }, 40);
          }
          break;
        case 'askbar.show':
          askBar.show(orb.x - 240, orb.y);
          setHot(true);
          setTimeout(() => { if (askBar.input) askBar.input.focus(); }, 40);
          break;
        case 'askbar.hide':
          askBar.hide();
          setHot(false);
          break;
        default:
          break;
      }
    } catch (e) {
      console.error('Error parsing incoming IPC message:', e, rawStr);
    }
  }

  // ---------------- Hit-testing & Mouse Event Dispatching ----------------
  function evaluateHit(e) {
    const px = e.clientX;
    const py = e.clientY;

    const hit = (
      orb.hitTest(px, py) ||
      askBar.hitTest(px, py) ||
      bubble.hitTest(px, py) ||
      cards.hitTest(px, py) ||
      workspace.hitTest(px, py)
    );

    setHot(hit);
  }

  window.addEventListener('mousemove', (e) => {
    evaluateHit(e);
    if (orb.isDragging) {
      orb.drag(e.clientX, e.clientY);
    }
    askBar.setCursor(e.clientX, e.clientY);
  });

  let orbDownX = 0;
  let orbDownY = 0;

  window.addEventListener('mousedown', (e) => {
    if (window.ShamuSFX) window.ShamuSFX.unlock();
    if (orb.hitTest(e.clientX, e.clientY)) {
      orbDownX = e.clientX;
      orbDownY = e.clientY;
      orb.startDrag(e.clientX, e.clientY);
    }
  });

  window.addEventListener('mouseup', (e) => {
    if (orb.isDragging) {
      const moved = Math.hypot(e.clientX - orbDownX, e.clientY - orbDownY);
      orb.stopDrag();
      // Single click on orb (< 6px movement) opens the Ask Bar
      if (moved < 6 && orb.hitTest(e.clientX, e.clientY)) {
        askBar.toggle(orb.x, orb.y);
      }
    }
  });

  // Double click on orb toggles Ask Bar
  window.addEventListener('dblclick', (e) => {
    if (orb.hitTest(e.clientX, e.clientY)) {
      askBar.toggle(orb.x, orb.y);
    }
  });

  // Hotkey summon: tap space with Ctrl to open Ask Bar
  window.addEventListener('keydown', (e) => {
    if (e.ctrlKey && e.code === 'Space') {
      askBar.toggle(orb.x, orb.y);
    } else if (e.key === 'Escape') {
      send('agent.cancel', {});
    }
  });

  // ---------------- Continuous Render Loop ----------------
  function loop(now) {
    const dt = Math.min((now - lastTime) / 1000, 0.1);
    lastTime = now;

    // Clear canvas
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Update and render orb
    orb.update(dt);
    orb.render(ctx);

    // Update anchored elements
    bubble.updateAnchor(orb.x, orb.y, orb.radius);

    requestAnimationFrame(loop);
  }

  // ---------------- Initialization ----------------
  function init() {
    orb = new window.JarvisOrb();
    askBar = new window.AskBar({ send });
    bubble = new window.SpeechBubble();
    cards = new window.ActivityCards();
    workspace = new window.WorkspaceDrawer({ send });

    // Expose on window for runtime control and verification
    window.orb = orb;
    window.askBar = askBar;
    window.bubble = bubble;
    window.cards = cards;
    window.workspace = workspace;

    // Connect to Qt QWebChannel
    if (typeof QWebChannel !== 'undefined' && window.qt && window.qt.webChannelTransport) {
      new QWebChannel(window.qt.webChannelTransport, (channel) => {
        bridge = channel.objects.shamuBridge;
        bridge.messageReceived.connect(handleMessage);
        console.log('S.H.A.M.U. WebChannel Connected successfully.');
        send('agent.status_query', {}, 'command');
      });
    } else {
      console.warn('Qt WebChannel Transport not detected. Running in standalone preview mode.');
    }

    requestAnimationFrame(loop);
  }

  document.addEventListener('DOMContentLoaded', init);
})();
