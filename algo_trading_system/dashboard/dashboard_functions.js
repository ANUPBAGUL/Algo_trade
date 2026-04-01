// Health check and trading control functions to append to index.html

// ── Health Check ───────────────────────────────────────────────────────────
async function fetchHealthCheck() {
  try {
    const r = await fetch('/api/health_check');
    const h = await r.json();
    
    // Update overall status
    const statusEl = document.getElementById('overall-health-status');
    statusEl.textContent = h.overall_status.toUpperCase();
    statusEl.className = 'health-status ' + h.overall_status;
    
    // Update timestamp
    document.getElementById('health-timestamp').textContent = 
      new Date(h.timestamp).toLocaleTimeString('en-IN');
    
    // Update component grid
    const grid = document.getElementById('health-grid');
    const components = h.components || {};
    
    if (Object.keys(components).length === 0) {
      grid.innerHTML = '<div class="empty-state" style="grid-column: 1 / -1; padding: 20px;">No health data available</div>';
      return;
    }
    
    grid.innerHTML = Object.entries(components).map(([name, comp]) => {
      const displayName = name.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase());
      return `<div class="health-item">
        <span class="health-item-name">${displayName}</span>
        <span class="health-status ${comp.status}">${comp.status.toUpperCase()}</span>
      </div>`;
    }).join('');
    
    // Update issues list
    const issuesDiv = document.getElementById('health-issues');
    const issuesList = document.getElementById('health-issues-list');
    
    if (h.issues && h.issues.length > 0) {
      issuesDiv.style.display = 'block';
      issuesList.innerHTML = h.issues.map(issue => `<li>${issue}</li>`).join('');
    } else {
      issuesDiv.style.display = 'none';
    }
    
  } catch(e) {
    console.error('Health check fetch error:', e);
    document.getElementById('overall-health-status').textContent = 'ERROR';
    document.getElementById('overall-health-status').className = 'health-status error';
  }
}

// ── Trading Controls ───────────────────────────────────────────────────────
async function startTrading() {
  if (!confirm('Start trading? The system will resume taking new trades.')) return;
  
  try {
    const r = await fetch('/api/trading/start', { method: 'POST' });
    const d = await r.json();
    
    if (r.ok) {
      alert(d.message || 'Trading started');
      fetchStatus();
      fetchHealthCheck();
    } else {
      alert(d.message || 'Failed to start trading');
    }
  } catch(e) {
    alert('Error starting trading: ' + e.message);
  }
}

async function stopTrading() {
  if (!confirm('Stop trading? No new trades will be taken, but existing positions will be monitored.')) return;
  
  try {
    const r = await fetch('/api/trading/stop', { method: 'POST' });
    const d = await r.json();
    
    if (r.ok) {
      alert(d.message || 'Trading stopped');
      fetchStatus();
      fetchHealthCheck();
    } else {
      alert(d.message || 'Failed to stop trading');
    }
  } catch(e) {
    alert('Error stopping trading: ' + e.message);
  }
}

// Update fetchStatus to handle trading controls
async function fetchStatusUpdated() {
  try {
    const r = await fetch('/api/system_status');
    const d = await r.json();

    const dot = document.getElementById('pulse-dot');
    const lbl = document.getElementById('status-label');

    let currentStatus = 'HALTED';
    let dotClass = ' halted';
    let cardClass = 'halted';
    
    if (d.kill_switch) {
        currentStatus = 'HALTED';
    } else if (!d.system_active) {
        currentStatus = 'INACTIVE';
    } else if (d.healing_active) {
        currentStatus = 'HEALING DATA LOOP';
        dotClass = ' healing';
        cardClass = 'healing';
    } else if (d.reconciling_active) {
        currentStatus = 'RECONCILING BROKER';
        dotClass = ' reconciling';
        cardClass = 'reconciling';
    } else {
        currentStatus = 'ACTIVE';
        dotClass = '';
        cardClass = 'active';
    }

    dot.className = 'pulse-dot' + dotClass;
    lbl.textContent = currentStatus;

    // Update start/stop buttons
    const startBtn = document.getElementById('start-btn');
    const stopBtn = document.getElementById('stop-btn');
    
    if (d.kill_switch) {
      startBtn.style.display = 'none';
      stopBtn.style.display = 'none';
    } else if (d.trading_enabled) {
      startBtn.style.display = 'none';
      stopBtn.style.display = 'inline-block';
    } else {
      startBtn.style.display = 'inline-block';
      stopBtn.style.display = 'none';
    }

    // Trading status card
    const tradingStatus = document.getElementById('m-trading-status');
    const tradingSub = document.getElementById('m-trading-sub');
    if (d.kill_switch) {
      tradingStatus.textContent = 'HALTED';
      tradingStatus.className = 'card-value halted';
      tradingSub.textContent = 'Kill switch active';
    } else if (d.trading_enabled) {
      tradingStatus.textContent = 'ENABLED';
      tradingStatus.className = 'card-value active';
      tradingSub.textContent = 'Ready to trade';
    } else {
      tradingStatus.textContent = 'PAUSED';
      tradingStatus.className = 'card-value healing';
      tradingSub.textContent = 'Manually stopped';
    }

    // Paper trading banner
    const banner = document.getElementById('paper-banner');
    if (d.paper_mode) {
      banner.classList.add('visible');
      document.title = '[PAPER] AlgoGT — Trading Control Center';
    } else {
      banner.classList.remove('visible');
    }

    const mStatus = document.getElementById('m-status');
    mStatus.textContent = currentStatus;
    mStatus.className = 'card-value ' + cardClass;

    document.getElementById('m-kill-reason').textContent = d.kill_reason || '\u00a0';

    const pnl = parseFloat(d.daily_pnl || 0);
    const pnlEl = document.getElementById('m-pnl');
    pnlEl.textContent = (pnl >= 0 ? '+' : '') + fmtPrice(pnl);
    pnlEl.className = 'card-value ' + (pnl >= 0 ? 'positive' : 'negative');
    document.getElementById('m-pnl-pct').textContent =
      (pnl >= 0 ? '+' : '') + fmtNum(d.daily_pnl_pct, 2) + '% of capital';

    document.getElementById('m-balance').textContent = fmtPrice(d.balance);
    document.getElementById('m-trades').textContent = d.trades_taken || 0;
    document.getElementById('m-trade-sub').textContent =
      (d.buys || 0) + ' BUY · ' + (d.sells || 0) + ' SELL';
    document.getElementById('m-signals').textContent = d.total_signals || 0;
    document.getElementById('m-pass-sub').textContent = (d.passes || 0) + ' passed';

    const passRate = d.total_signals > 0
      ? Math.round((d.passes / d.total_signals) * 100) + '%'
      : '—';
    document.getElementById('m-pass-rate').textContent = passRate;

    if (d.regime) {
      document.getElementById('m-regime').textContent = d.regime.regime || 'UNKNOWN';
      let sub = `Trap Bias: ${d.regime.trap_bias}% | RSI: ${d.regime.rsi_threshold}`;
      if (d.regime.reasoning) {
          sub += ' — ' + d.regime.reasoning;
        }
      if (d.regime.stale) {
          sub += ' (STALE)';
      }
      document.getElementById('m-regime-sub').textContent = sub;
    }

  } catch(e) {
    document.getElementById('status-label').textContent = 'DB ERROR';
    console.error(e);
  }
}

// Update polling to include health check
async function tickUpdated() {
  await Promise.all([fetchStatusUpdated(), fetchFeed(), fetchOpenPositions(), fetchHealthCheck()]);
}
