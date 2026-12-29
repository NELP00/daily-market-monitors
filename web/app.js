'use strict';

(() => {
  const state = {
    monitors: [],
    selectedMonitorId: 'nbis',
    fetchedAt: null,
    positions: [],
    sortBy: 'value',
  };

  // --- Navigation ---
  const navBtns = document.querySelectorAll('.nav-btn');
  navBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      navBtns.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      const target = btn.dataset.view;
      document.querySelectorAll('.view').forEach((v) => v.classList.remove('active'));
      document.getElementById(`view-${target}`)?.classList.add('active');
    });
  });

  // --- Safe HTML / Markdown Renderer ---
  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function formatInline(raw) {
    let s = escapeHtml(raw);
    // Only allow our own proxied trend SVGs (block arbitrary external images)
    s = s.replace(
      /!\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)/g,
      (_, alt, url) => {
        if (url.includes('gpu-rent-trend.svg')) {
          return `<img src="/api/gpu-trend.svg?t=${Date.now()}" alt="${alt}" loading="lazy" />`;
        }
        if (url.includes('ai-credit-trend.svg')) {
          return `<img src="/api/ai-credit-trend.svg?t=${Date.now()}" alt="${alt}" loading="lazy" />`;
        }
        if (url.includes('positioning-trend.svg')) {
          return `<img src="/api/positioning-trend.svg?t=${Date.now()}" alt="${alt}" loading="lazy" />`;
        }
        if (url.includes('fedwatch-trend.svg')) {
          return `<img src="/api/fedwatch-trend.svg?t=${Date.now()}" alt="${alt}" loading="lazy" />`;
        }
        if (url.includes('cybersecurity-trend.svg')) {
          return `<img src="/api/cybersecurity-trend.svg?t=${Date.now()}" alt="${alt}" loading="lazy" />`;
        }
        return '';
      }
    );
    // Links
    s = s.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    // Catalyst tags like `[EARNINGS]`
    s = s.replace(/`\[([A-Z0-9 /]+)\]`/g, '<span class="tag-badge">$1</span>');
    // Inline code
    s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
    // Bold
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    // Italic
    s = s.replace(/(^|[^*])_([^_]+)_/g, '$1<em>$2</em>');
    return s;
  }

  function renderMarkdown(md) {
    if (!md || !md.trim()) {
      return '<p class="muted">No briefing content posted yet.</p>';
    }
    const lines = md.replace(/\r\n/g, '\n').split('\n');
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i].trim();

      if (!line) {
        i++;
        continue;
      }

      if (line === '---') {
        out.push('<hr />');
        i++;
        continue;
      }

      if (line.startsWith('## ')) {
        out.push(`<h2>${formatInline(line.slice(3))}</h2>`);
        i++;
        continue;
      }
      if (line.startsWith('### ')) {
        out.push(`<h3>${formatInline(line.slice(4))}</h3>`);
        i++;
        continue;
      }

      // Markdown table
      if (line.startsWith('|') && i + 1 < lines.length && lines[i + 1].trim().startsWith('|')) {
        const headerCells = line.split('|').slice(1, -1).map((c) => c.trim());
        const alignCells = lines[i + 1].trim().split('|').slice(1, -1).map((c) => c.trim());
        const aligns = alignCells.map((a) => (a.endsWith(':') && !a.startsWith(':') ? 'num' : ''));
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith('|')) {
          rows.push(lines[i].trim().split('|').slice(1, -1).map((c) => c.trim()));
          i++;
        }
        let html = '<div class="table-wrap"><table><thead><tr>';
        headerCells.forEach((c, idx) => {
          html += `<th class="${aligns[idx] || ''}">${formatInline(c)}</th>`;
        });
        html += '</tr></thead><tbody>';
        rows.forEach((r) => {
          html += '<tr>';
          r.forEach((c, idx) => {
            html += `<td class="${aligns[idx] || ''}">${formatInline(c)}</td>`;
          });
          html += '</tr>';
        });
        html += '</tbody></table></div>';
        out.push(html);
        continue;
      }

      // Bullet list
      if (line.startsWith('- ')) {
        let html = '<ul>';
        while (i < lines.length && lines[i].trim().startsWith('- ')) {
          html += `<li>${formatInline(lines[i].trim().slice(2))}</li>`;
          i++;
        }
        html += '</ul>';
        out.push(html);
        continue;
      }

      out.push(`<p>${formatInline(line)}</p>`);
      i++;
    }
    return out.join('\n');
  }

  function formatHktTime(iso) {
    if (!iso) return 'Not yet run';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString('en-HK', {
      timeZone: 'Asia/Hong_Kong',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }) + ' HKT';
  }

  function renderOverviewCards() {
    const grid = document.getElementById('overviewGrid');
    grid.innerHTML = '';

    state.monitors.forEach((m) => {
      const card = document.createElement('div');
      card.className = `monitor-card ${m.id === state.selectedMonitorId ? 'selected' : ''}`;
      card.addEventListener('click', () => {
        state.selectedMonitorId = m.id;
        renderOverviewCards();
        renderTabs();
        renderMonitorDetail();
      });

      const s = m.summary || {};
      let primaryHtml = '<span class="muted">View report</span>';
      let footHtml = `Updated ${formatHktTime(m.updatedAt)}`;

      if (m.category === 'stock') {
        const chg = s.changePct || '';
        const pillClass = chg.startsWith('+') ? 'pill-pos' : chg.startsWith('-') ? 'pill-neg' : 'pill-neu';
        primaryHtml = `<span>${escapeHtml(s.price || '—')}</span>${chg ? `<span class="${pillClass}">${escapeHtml(chg)}</span>` : ''}`;
        const footParts = [];
        if (s.sizingDirective) {
          const shortDir = s.sizingDirective.split('/')[0].trim();
          footParts.push(shortDir);
        }
        if (s.shortFloat) footParts.push(`SI ${s.shortFloat}`);
        if (s.iv30d) footParts.push(`IV ${s.iv30d}`);
        if (s.tauricStance) {
          footParts.push(`Tauric ${s.tauricStance}`);
        } else if (s.sentiment) {
          footParts.push(s.sentiment);
        }
        footHtml = footParts.length ? escapeHtml(footParts.join(' · ')) : footHtml;
      } else if (m.id === 'gpu-rent') {
        primaryHtml = `<span>${escapeHtml(s.h100 || '—')}</span><span class="pill-neu">H100</span>`;
        const parts = [];
        if (s.h200) parts.push(`H200 ${s.h200}`);
        if (s.b200) parts.push(`B200 ${s.b200}`);
        footHtml = parts.length ? `Nebius · ${escapeHtml(parts.join(' · '))}` : footHtml;
      } else if (m.id === 'fedwatch') {
        const regime = s.regime || '';
        const isShock = regime.includes('SHOCK') || regime.includes('UNANCHORING') || regime.includes('HAWKISH');
        const isGood = regime.includes('GOLDILOCKS') || regime.includes('EASING');
        const pillClass = isShock ? 'pill-neg' : isGood ? 'pill-pos' : 'pill-neu';
        const pillLabel = s.real10y ? `Real ${s.real10y}` : '10Y UST';
        primaryHtml = `<span>${escapeHtml(s.us10y || '—')}</span><span class="${pillClass}">${escapeHtml(pillLabel)}</span>`;
        footHtml = s.nextMeeting && s.baseCase
          ? escapeHtml(`${s.nextMeeting}: ${s.baseCase}`)
          : footHtml;
      } else if (m.id === 'ai-credit') {
        const regime = s.regime || 'CDS';
        const pillClass =
          regime === 'ACUTE STRESS' ||
          regime === 'HYPERSCALER CONTAGION' ||
          regime === 'ELEVATED (WIDENING)'
            ? 'pill-neg'
            : regime === 'NORMALIZING'
              ? 'pill-pos'
              : 'pill-neu';
        primaryHtml = `<span>${escapeHtml(s.orclCds || '—')}</span><span class="${pillClass}">${escapeHtml(regime)}</span>`;
        const parts = [];
        if (s.creditScore) parts.push(`Score ${s.creditScore}`);
        if (s.crwvCds) parts.push(`CRWV ${s.crwvCds}`);
        if (s.orclFordPrem) parts.push(`vs F ${s.orclFordPrem}`);
        else if (s.orclCds) parts.push(`ORCL ${s.orclCds}`);
        footHtml = parts.length ? escapeHtml(parts.join(' · ')) : footHtml;
      } else if (m.id === 'positioning') {
        const regime = s.regime || 'FLOWS';
        const pillClass =
          regime === 'MECHANICAL FLUSH' ||
          regime === 'CROWDED / AIR-POCKET' ||
          regime === 'FRAGILE / TRIGGER CLIFF'
            ? 'pill-neg'
            : regime === 'ASYMMETRIC LONG'
              ? 'pill-pos'
              : 'pill-neu';
        primaryHtml = `<span>${escapeHtml(s.vix ? `VIX ${s.vix}` : '—')}</span><span class="${pillClass}">${escapeHtml(regime)}</span>`;
        const parts = [];
        if (s.pmScore) parts.push(`PM ${s.pmScore}`);
        if (s.vixRatio) parts.push(`VIX/3M ${s.vixRatio}`);
        if (s.cor1m) parts.push(`COR1M ${s.cor1m}`);
        else if (s.skew) parts.push(`SKEW ${s.skew}`);
        if (s.ctaScore) parts.push(`CTA ${s.ctaScore}`);
        footHtml = parts.length ? escapeHtml(parts.join(' · ')) : footHtml;
      } else if (m.id === 'cybersecurity') {
        const regime = s.regime || 'THEME';
        const isWarn = regime.includes('PARABOLIC') || regime.includes('COMPRESSION');
        const isPos = regime.includes('LEADERSHIP') || regime.includes('DEMAND');
        const pillClass = isWarn ? 'pill-neg' : isPos ? 'pill-pos' : 'pill-neu';
        const shortRegime = regime
          .replace('PARABOLIC / CROWDED BREAKOUT', 'PARABOLIC')
          .replace('MULTIPLE COMPRESSION / RISK-OFF', 'RISK-OFF')
          .replace('AI-SAFE-HAVEN LEADERSHIP', 'LEADING');
        primaryHtml = `<span>${escapeHtml(s.cibr1m ? `CIBR ${s.cibr1m}` : '—')}</span><span class="${pillClass}">${escapeHtml(shortRegime)}</span>`;
        const parts = [];
        if (s.pmScore) parts.push(`PM ${s.pmScore}`);
        if (s.vsIgv1m) parts.push(`vs IGV ${s.vsIgv1m}`);
        if (s.medPs) parts.push(`P/S ${s.medPs}`);
        if (s.kev30d) parts.push(`KEV ${s.kev30d}`);
        footHtml = parts.length ? escapeHtml(parts.join(' · ')) : footHtml;
      }

      card.innerHTML = `
        <div class="card-top">
          <span class="card-ticker">${escapeHtml(m.label)}</span>
          <span class="card-time">${escapeHtml(m.scheduleHkt)}</span>
        </div>
        <div class="card-sub">${escapeHtml(m.subtitle)}</div>
        <div class="card-primary">${primaryHtml}</div>
        <div class="card-foot">${footHtml}</div>
      `;
      grid.appendChild(card);
    });
  }

  function renderTabs() {
    const tabsEl = document.getElementById('monitorTabs');
    tabsEl.innerHTML = '';
    state.monitors.forEach((m) => {
      const btn = document.createElement('button');
      btn.className = `tab-btn ${m.id === state.selectedMonitorId ? 'active' : ''}`;
      btn.textContent = `${m.label} — ${m.subtitle}`;
      btn.addEventListener('click', () => {
        state.selectedMonitorId = m.id;
        renderOverviewCards();
        renderTabs();
        renderMonitorDetail();
      });
      tabsEl.appendChild(btn);
    });
  }

  function renderMonitorDetail() {
    const el = document.getElementById('monitorDetail');
    const m = state.monitors.find((x) => x.id === state.selectedMonitorId) || state.monitors[0];
    if (!m) {
      el.innerHTML = '<p class="muted">No monitors loaded yet.</p>';
      return;
    }

    let chartBanner = '';
    if (m.id === 'gpu-rent' && !m.markdown.includes('gpu-rent-trend.svg')) {
      chartBanner = `<h3>Price Trend</h3><img src="/api/gpu-trend.svg?t=${Date.now()}" alt="Cloud GPU Rental Price Trend" />`;
    } else if (m.id === 'ai-credit' && !m.markdown.includes('ai-credit-trend.svg')) {
      chartBanner = `<h3>5-Year CDS Trend</h3><img src="/api/ai-credit-trend.svg?t=${Date.now()}" alt="AI Credit Stress 5Y CDS Trend" />`;
    } else if (m.id === 'positioning' && !m.markdown.includes('positioning-trend.svg')) {
      chartBanner = `<h3>VIX Term Structure</h3><img src="/api/positioning-trend.svg?t=${Date.now()}" alt="VIX vs VIX3M Term Structure" />`;
    } else if (m.id === 'fedwatch' && !m.markdown.includes('fedwatch-trend.svg')) {
      chartBanner = `<h3>US Rates & Real Yield Trend</h3><img src="/api/fedwatch-trend.svg?t=${Date.now()}" alt="US Treasury Nominal, Real Yield and Breakeven Trend" />`;
    } else if (m.id === 'cybersecurity' && !m.markdown.includes('cybersecurity-trend.svg')) {
      chartBanner = `<h3>Threat Velocity & Theme Strength</h3><img src="/api/cybersecurity-trend.svg?t=${Date.now()}" alt="Cybersecurity Threat Velocity and Theme Strength" />`;
    }

    el.innerHTML = `
      <div class="detail-meta-bar">
        <span><strong>${escapeHtml(m.label)}</strong> (${escapeHtml(m.subtitle)}) · Daily at ${escapeHtml(m.scheduleHkt)} · Last updated ${escapeHtml(formatHktTime(m.updatedAt))}</span>
        <a href="${escapeHtml(m.issueUrl)}" target="_blank" rel="noopener noreferrer">Open History Thread (#${m.issueNumber}) ↗</a>
      </div>
      <div class="md-content">
        ${chartBanner}
        ${m.error ? `<p class="neg">Error loading briefing: ${escapeHtml(m.error)}</p>` : renderMarkdown(m.markdown)}
      </div>
    `;
  }

  async function fetchMonitors(force = false) {
    const btn = document.getElementById('refreshBtn');
    const meta = document.getElementById('monitorsMeta');
    const badge = document.getElementById('monitorCountBadge');
    btn.disabled = true;
    btn.textContent = '↻ Loading...';
    try {
      const headers = {};
      const token = getSavedToken();
      if (token) headers['X-GitHub-Token'] = token;
      const res = await fetch(`/api/monitors${force ? '?refresh=1' : ''}`, { headers });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.monitors = data.monitors || [];
      state.watchlist = data.watchlist || [];
      state.fetchedAt = data.fetchedAt;
      if (badge) badge.textContent = String(state.monitors.length);
      if (!state.monitors.some((m) => m.id === state.selectedMonitorId) && state.monitors.length) {
        state.selectedMonitorId = state.monitors[0].id;
      }
      meta.textContent = `Showing latest automated briefings · Synced ${formatHktTime(data.fetchedAt)}`;
      renderOverviewCards();
      renderTabs();
      renderMonitorDetail();
      renderWatchlistModalRows();
      if (state.positions.length) renderPortfolio();
    } catch (err) {
      meta.textContent = `Unable to load monitors: ${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = '↻ Refresh';
    }
  }

  document.getElementById('refreshBtn').addEventListener('click', () => fetchMonitors(true));

  // --- Manage Tickers Modal (Owner-Only Authorization via GitHub API) ---
  const TOKEN_KEY = 'ibkr_monitor_gh_token';
  const manageModal = document.getElementById('manageModal');
  const modalStatus = document.getElementById('modalStatus');
  const tokenStatusPill = document.getElementById('tokenStatusPill');
  const ghTokenInput = document.getElementById('ghTokenInput');
  let authorizedUser = null;

  function getSavedToken() {
    try {
      return (localStorage.getItem(TOKEN_KEY) || '').trim();
    } catch {
      return '';
    }
  }

  function setControlsLocked(locked) {
    const ids = ['newTickerInput', 'newCompanyInput', 'addTickerSubmit', 'runAllStocksBtn'];
    ids.forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.disabled = locked;
    });
    document.querySelectorAll('#watchlistRows .js-run-ticker, #watchlistRows .js-remove-ticker').forEach((btn) => {
      btn.disabled = locked;
    });
  }

  function updateTokenStatusUi() {
    if (authorizedUser) {
      tokenStatusPill.className = 'pill-pos';
      tokenStatusPill.textContent = `✓ Authorized (${authorizedUser})`;
      ghTokenInput.placeholder = `Verified as ${authorizedUser}`;
      setControlsLocked(false);
    } else if (getSavedToken()) {
      tokenStatusPill.className = 'pill-neu';
      tokenStatusPill.textContent = 'Verifying…';
      ghTokenInput.placeholder = '•••••••••••• (verifying saved token)';
      setControlsLocked(true);
    } else {
      tokenStatusPill.className = 'pill-neu';
      tokenStatusPill.textContent = 'Locked — Read Only';
      ghTokenInput.placeholder = 'github_pat_...';
      setControlsLocked(true);
    }
  }

  async function verifyTokenWithServer(token) {
    const res = await fetch('/api/auth/verify', {
      method: 'POST',
      headers: { 'X-GitHub-Token': token },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Authorization failed (HTTP ${res.status})`);
    }
    return data.user;
  }

  function setModalStatus(msg, type = 'info') {
    if (!msg) {
      modalStatus.classList.add('hidden');
      return;
    }
    modalStatus.textContent = msg;
    modalStatus.className = `status-banner ${type}`;
  }

  function renderWatchlistModalRows() {
    const container = document.getElementById('watchlistRows');
    if (!container) return;
    const list = state.watchlist || [];
    if (!list.length) {
      container.innerHTML = '<p class="muted small">No stock tickers configured yet.</p>';
      return;
    }
    const disabledAttr = authorizedUser ? '' : ' disabled';
    container.innerHTML = list
      .map(
        (w) => `
        <div class="watchlist-item">
          <div class="watchlist-item-info">
            <strong>${escapeHtml(w.ticker)} <span class="muted small" style="font-weight:400;">— ${escapeHtml(w.companyName || w.ticker)}</span></strong>
            <span class="muted small">${w.cik ? `SEC CIK ${escapeHtml(w.cik)}` : 'SEC CIK auto'}</span>
          </div>
          <div class="watchlist-item-actions">
            <button type="button" class="btn-secondary btn-sm js-run-ticker" data-ticker="${escapeHtml(w.ticker)}"${disabledAttr}>▶ Run</button>
            <button type="button" class="btn-danger-outline btn-sm js-remove-ticker" data-ticker="${escapeHtml(w.ticker)}"${disabledAttr}>Remove</button>
          </div>
        </div>`
      )
      .join('');

    container.querySelectorAll('.js-remove-ticker').forEach((btn) => {
      btn.addEventListener('click', () => handleRemoveTicker(btn.dataset.ticker));
    });
    container.querySelectorAll('.js-run-ticker').forEach((btn) => {
      btn.addEventListener('click', () => handleRunTicker(btn.dataset.ticker));
    });
  }

  async function apiMutate(endpoint, payload) {
    const token = getSavedToken();
    if (!token || !authorizedUser) {
      setModalStatus('Unauthorized: verify with an authorized owner token above first.', 'err');
      ghTokenInput.focus();
      return null;
    }
    const res = await fetch(endpoint, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-GitHub-Token': token,
      },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401 || res.status === 403) {
        authorizedUser = null;
        updateTokenStatusUi();
      }
      throw new Error(data.error || `Request failed (HTTP ${res.status})`);
    }
    return data;
  }

  async function handleAddTicker(e) {
    e.preventDefault();
    if (!authorizedUser) {
      setModalStatus('Unauthorized: verify with your owner token above first.', 'err');
      return;
    }
    const tickerEl = document.getElementById('newTickerInput');
    const companyEl = document.getElementById('newCompanyInput');
    const submitBtn = document.getElementById('addTickerSubmit');
    const ticker = tickerEl.value.trim().toUpperCase();
    const companyName = companyEl.value.trim();
    if (!ticker) return;

    submitBtn.disabled = true;
    setModalStatus(`Adding ${ticker} and looking up SEC CIK...`, 'info');
    try {
      const data = await apiMutate('/api/watchlist/add', { ticker, companyName });
      if (!data) return;
      tickerEl.value = '';
      companyEl.value = '';
      const entry = data.entry;
      const runMsg = data.triggeredRun
        ? 'First briefing job triggered — click Refresh in ~20s to view it.'
        : `Saved to watchlist (manual trigger note: ${data.triggerWarning || 'runs at 06:00 HKT'}).`;
      setModalStatus(`Added ${entry.ticker} (${entry.companyName}). ${runMsg}`, 'ok');
      state.selectedMonitorId = entry.ticker.toLowerCase();
      await fetchMonitors(true);
    } catch (err) {
      setModalStatus(err.message, 'err');
    } finally {
      submitBtn.disabled = !authorizedUser;
    }
  }

  async function handleRemoveTicker(ticker) {
    if (!ticker || !authorizedUser) return;
    if (!confirm(`Remove ${ticker} from your daily stock monitors?`)) return;
    setModalStatus(`Removing ${ticker}...`, 'info');
    try {
      const data = await apiMutate('/api/watchlist/remove', { ticker });
      if (!data) return;
      setModalStatus(`Removed ${ticker} from your daily watchlist.`, 'ok');
      await fetchMonitors(true);
    } catch (err) {
      setModalStatus(err.message, 'err');
    }
  }

  async function handleRunTicker(ticker) {
    if (!authorizedUser) return;
    setModalStatus(`Triggering daily monitor for ${ticker || 'all tickers'}...`, 'info');
    try {
      const data = await apiMutate('/api/watchlist/run', { ticker: ticker || '' });
      if (!data) return;
      setModalStatus(`Triggered run for ${data.ticker}. Click Refresh in ~20s to see the latest briefing.`, 'ok');
    } catch (err) {
      setModalStatus(err.message, 'err');
    }
  }

  document.getElementById('manageTickersBtn').addEventListener('click', async () => {
    setModalStatus('');
    updateTokenStatusUi();
    renderWatchlistModalRows();
    manageModal.classList.remove('hidden');

    const saved = getSavedToken();
    if (saved && !authorizedUser) {
      try {
        authorizedUser = await verifyTokenWithServer(saved);
        updateTokenStatusUi();
        renderWatchlistModalRows();
      } catch (err) {
        authorizedUser = null;
        localStorage.removeItem(TOKEN_KEY);
        updateTokenStatusUi();
        renderWatchlistModalRows();
        setModalStatus(`Saved token was rejected and cleared: ${err.message}`, 'err');
      }
    }
  });

  document.getElementById('closeModalBtn').addEventListener('click', () => {
    manageModal.classList.add('hidden');
  });

  manageModal.addEventListener('click', (e) => {
    if (e.target === manageModal) manageModal.classList.add('hidden');
  });

  document.getElementById('addTickerForm').addEventListener('submit', handleAddTicker);
  document.getElementById('runAllStocksBtn').addEventListener('click', () => handleRunTicker(''));

  document.getElementById('saveTokenBtn').addEventListener('click', async () => {
    const val = ghTokenInput.value.trim();
    if (!val) {
      setModalStatus('Paste a valid GitHub Fine-Grained Token first.', 'err');
      return;
    }
    const btn = document.getElementById('saveTokenBtn');
    btn.disabled = true;
    setModalStatus('Verifying GitHub identity & repository write permission…', 'info');
    try {
      const login = await verifyTokenWithServer(val);
      localStorage.setItem(TOKEN_KEY, val);
      authorizedUser = login;
      ghTokenInput.value = '';
      updateTokenStatusUi();
      renderWatchlistModalRows();
      setModalStatus(`Authorized as ${login}. You can now add, remove, or run monitors.`, 'ok');
    } catch (err) {
      authorizedUser = null;
      updateTokenStatusUi();
      renderWatchlistModalRows();
      setModalStatus(err.message, 'err');
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById('clearTokenBtn').addEventListener('click', () => {
    localStorage.removeItem(TOKEN_KEY);
    authorizedUser = null;
    ghTokenInput.value = '';
    updateTokenStatusUi();
    renderWatchlistModalRows();
    setModalStatus('Locked. Token cleared from this browser.', 'info');
  });

  updateTokenStatusUi();

  // --- Client-Side IBKR CSV Portfolio Analyzer ---
  function parseCsv(text) {
    const rows = [];
    let cur = [];
    let field = '';
    let inQuotes = false;

    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (inQuotes) {
        if (ch === '"' && text[i + 1] === '"') {
          field += '"';
          i++;
        } else if (ch === '"') {
          inQuotes = false;
        } else {
          field += ch;
        }
      } else if (ch === '"') {
        inQuotes = true;
      } else if (ch === ',') {
        cur.push(field.trim());
        field = '';
      } else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && text[i + 1] === '\n') i++;
        cur.push(field.trim());
        if (cur.some((c) => c !== '')) rows.push(cur);
        cur = [];
        field = '';
      } else {
        field += ch;
      }
    }
    if (field !== '' || cur.length > 0) {
      cur.push(field.trim());
      if (cur.some((c) => c !== '')) rows.push(cur);
    }
    if (rows.length < 2) return [];

    const headers = rows[0].map((h) => h.replace(/^\uFEFF/, '').trim());
    return rows.slice(1).map((r) => {
      const obj = {};
      headers.forEach((h, idx) => {
        obj[h] = r[idx] !== undefined ? r[idx] : '';
      });
      return obj;
    });
  }

  function parseOccOption(symbol) {
    const m = symbol.match(/^([A-Z.]+)\s+(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/);
    if (!m) return null;
    return {
      underlying: m[1],
      expiry: `20${m[2]}-${m[3]}-${m[4]}`,
      right: m[5] === 'C' ? 'Call' : 'Put',
      strike: Number(m[6]) / 1000,
    };
  }

  function normalizePositions(rawRows) {
    const parsed = [];
    const warnings = [];
    let csvCashUsd = 0;
    const csvCashByCcy = {};
    for (const r of rawRows) {
      const symbol = (r.Symbol || '').trim();
      if (!symbol) continue;

      const isFlex = r.PositionValue !== undefined || r.FifoPnlUnrealized !== undefined;
      const ccy = (r.CurrencyPrimary || r.Currency || 'USD').trim().toUpperCase();
      const rawFxCandidate = r.FXRateToBase !== undefined && String(r.FXRateToBase).trim() !== ''
        ? r.FXRateToBase
        : (r.FxRateToBase !== undefined && String(r.FxRateToBase).trim() !== ''
          ? r.FxRateToBase
          : (r.FxRateToUSD !== undefined && String(r.FxRateToUSD).trim() !== '' ? r.FxRateToUSD : null));
      const rawFx = rawFxCandidate !== null ? Number(rawFxCandidate) : null;
      let fxRate = 1;
      if (isFlex && ccy && ccy !== 'USD') {
        if (rawFx !== null && Number.isFinite(rawFx) && rawFx > 0) {
          fxRate = rawFx;
        } else {
          warnings.push(`Missing FXRateToBase for ${symbol} (${ccy}); defaulted to 1.0.`);
        }
      } else if (rawFx !== null && Number.isFinite(rawFx) && rawFx > 0) {
        fxRate = rawFx;
      }
      // Non-Flex exports (ValueUSD / MarketValueUSD / C# CsvReportExporter) are already denominated in USD.
      const multFx = isFlex ? fxRate : 1;

      const rawClass = (r.AssetClass || '').trim().toUpperCase();
      const rawSecType = (r.SecType || '').trim().toUpperCase();
      const nonFlexValRaw = r.ValueUSD !== undefined && String(r.ValueUSD).trim() !== ''
        ? r.ValueUSD
        : (r.MarketValueUSD !== undefined && String(r.MarketValueUSD).trim() !== '' ? r.MarketValueUSD : 0);
      const rawVal = Number(isFlex ? r.PositionValue : nonFlexValRaw);
      const value = rawVal * multFx;
      if (!Number.isFinite(value) || value === 0) continue;

      if (rawClass === 'CASH' || rawSecType === 'CASH') {
        csvCashUsd += value;
        csvCashByCcy[ccy] = (csvCashByCcy[ccy] || 0) + value;
        continue;
      }

      const qty = Number(r.Quantity || 0);
      const rawPnl = Number(isFlex ? r.FifoPnlUnrealized : (r.UnrealizedPnlUSD !== undefined ? r.UnrealizedPnlUSD : 0));
      const pnl = (Number.isFinite(rawPnl) ? rawPnl : 0) * multFx;

      const occ = parseOccOption(symbol);
      const isOption = (
        rawClass === 'OPT' || rawClass === 'FOP' || rawClass.includes('OPTION')
        || rawSecType === 'OPT' || rawSecType === 'FOP' || Boolean(occ)
      );
      const assetClass = isOption ? 'Options' : (rawClass === 'STK' ? 'Equities' : (rawClass || 'Equities'));
      const rawCostBasis = isFlex && r.CostBasisMoney !== undefined && String(r.CostBasisMoney).trim() !== ''
        ? Number(r.CostBasisMoney) * multFx
        : value - pnl;
      const costBasis = Number.isFinite(rawCostBasis) ? rawCostBasis : value - pnl;
      const rawMult = Number(r.Multiplier || 0);
      const mult = Number.isFinite(rawMult) && rawMult > 0 ? rawMult : (isOption ? 100 : 1);
      const mark = isFlex && r.MarkPrice !== undefined && String(r.MarkPrice).trim() !== ''
        ? Number(r.MarkPrice)
        : (r.MarketPriceNative !== undefined && String(r.MarketPriceNative).trim() !== ''
          ? Number(r.MarketPriceNative)
          : (qty ? rawVal / (qty * mult) : 0));
      const avgCost = isFlex && r.CostBasisPrice !== undefined && String(r.CostBasisPrice).trim() !== ''
        ? Number(r.CostBasisPrice)
        : (qty ? (costBasis / multFx) / (qty * mult) : 0);
      const retPct = Math.abs(costBasis) > 0 ? (pnl / Math.abs(costBasis)) * 100 : 0;
      const underlying = occ ? occ.underlying : (r.UnderlyingSymbol ? String(r.UnderlyingSymbol).trim().toUpperCase() : symbol.split(/\s+/)[0].toUpperCase());

      const rawDelta = r.Delta !== undefined && String(r.Delta).trim() !== '' ? Number(r.Delta) : null;
      const rawUndPx = r.UnderlyingPrice !== undefined && String(r.UnderlyingPrice).trim() !== '' ? Number(r.UnderlyingPrice) : null;
      const rawPreDeltaExp = r.DeltaAdjustedExposureUSD !== undefined && String(r.DeltaAdjustedExposureUSD).trim() !== ''
        ? Number(r.DeltaAdjustedExposureUSD)
        : null;
      const rawRight = String(r.PutCall || r['Put/Call'] || r.OptionRight || '').trim().toUpperCase();
      const isPut = rawRight.startsWith('P') || Boolean(occ && occ.right === 'Put');

      parsed.push({
        symbol,
        underlying,
        currency: ccy,
        fxRate,
        assetClass,
        isOption,
        isPut,
        occ,
        qty,
        mult,
        mark: Number.isFinite(mark) ? mark : 0,
        avgCost: Number.isFinite(avgCost) ? avgCost : 0,
        value,
        costBasis,
        pnl,
        retPct,
        delta: rawDelta !== null && Number.isFinite(rawDelta) ? rawDelta : null,
        underlyingPrice: rawUndPx !== null && Number.isFinite(rawUndPx) && rawUndPx > 0 ? rawUndPx : null,
        precomputedDeltaExp: rawPreDeltaExp !== null && Number.isFinite(rawPreDeltaExp) ? rawPreDeltaExp : null,
      });
    }
    parsed.csvCashUsd = csvCashUsd;
    parsed.csvCashByCcy = csvCashByCcy;
    parsed.warnings = warnings;
    return parsed;
  }

  function _extractDirectiveText(mon, label) {
    if (!mon) return '';
    const md = String(mon.markdown || '');
    const re = new RegExp(`${label}:\\s*(?:\\*\\*)?\\s*\`([^\`]+)\``, 'i');
    const m = md.match(re);
    return m ? m[1].trim() : '';
  }

  function _round1(n) {
    return Math.round(n * 10) / 10;
  }

  function _computeSizingGuideForUnderlying(u, mon) {
    if (!mon) return null;
    const md = String(mon.markdown || '');
    const guideLine = md.match(/Vol-Budget Weight Guide[^:\n]*:\*?\*?\s*([^\n]+)/i);
    let wVolPct = null;
    let targetPctNav = null;
    let coreHoldCapPct = null;
    let deadbandPct = null;

    if (guideLine) {
      const txt = guideLine[1];
      const mW = txt.match(/W_vol\s+\*\*([\d.]+)%\*\*/i);
      const mT = txt.match(/Target\s+\*\*([\d.]+)%\*\*/i);
      const mC = txt.match(/core hold cap\s+\*\*([\d.]+)%\*\*/i);
      const mD = txt.match(/Drift band\s+±\*\*([\d.]+)%\*\*/i);
      if (mW) wVolPct = Number(mW[1]);
      if (mT) targetPctNav = Number(mT[1]);
      if (mC) coreHoldCapPct = Number(mC[1]);
      if (mD) deadbandPct = Number(mD[1]);
    }

    if (wVolPct === null || targetPctNav === null) {
      const mWk = md.match(/1σ 1W Move\s+\*\*±\$?[\d.,]+\*\*\s*\(±([\d.]+)%/i);
      const mIv = md.match(/30d IV\s+\*\*([\d.]+)%\*\*/i);
      const sqrt52 = Math.sqrt(52);
      let wkSigma = null;
      if (mWk && Number(mWk[1]) > 0) {
        wkSigma = Math.max(Number(mWk[1]), 25.0 / sqrt52);
      } else if (mIv && Number(mIv[1]) > 0) {
        wkSigma = Math.max(Number(mIv[1]), 25.0) / sqrt52;
      }
      if (wkSigma === null) return null;
      wVolPct = _round1(Math.min(100.0 / wkSigma, 10.0));
      const sd = _extractDirectiveText(mon, 'PM Sizing Directive').toUpperCase();
      const trend = _extractDirectiveText(mon, 'Setup Trend').toUpperCase();
      let mStock = 0.0;
      if (sd.includes('NO NEW ADDS')) {
        mStock = 0.0;
        coreHoldCapPct = _round1(0.25 * wVolPct);
      } else if (sd.includes('QUARTER WEIGHT')) {
        mStock = 0.25;
      } else if (sd.includes('HALF WEIGHT')) {
        mStock = 0.50;
      } else if (sd.includes('STANDARD WEIGHT')) {
        mStock = (trend.includes('PULLBACK') || trend.includes('UNCLASSIFIED')) ? 0.75 : 0.85;
      } else if (sd.includes('FULL WEIGHT')) {
        mStock = 1.00;
      } else {
        return null;
      }
      targetPctNav = _round1(mStock * wVolPct);
      deadbandPct = _round1(Math.max(1.0, 0.20 * targetPctNav));
    }
    if (deadbandPct === null) {
      deadbandPct = _round1(Math.max(1.0, 0.20 * targetPctNav));
    }

    const curPct = u.pctOfNav;
    let rebalanceNote;
    if (coreHoldCapPct !== null) {
      if (curPct > coreHoldCapPct) {
        rebalanceNote = `Trim ${(curPct - coreHoldCapPct).toFixed(1)}pp (>core cap ${coreHoldCapPct.toFixed(1)}%)`;
      } else if (curPct > 0) {
        rebalanceNote = `Hold ≤${coreHoldCapPct.toFixed(1)}% core cap (no adds)`;
      } else if (curPct < 0) {
        rebalanceNote = `Net short (${curPct.toFixed(1)}%) — no long adds`;
      } else {
        rebalanceNote = 'Flat — no new adds';
      }
    } else if (curPct < 0) {
      rebalanceNote = `Net short (${curPct.toFixed(1)}%) vs long target ${targetPctNav.toFixed(1)}%`;
    } else if (Math.abs(curPct - targetPctNav) <= deadbandPct) {
      rebalanceNote = `In band (±${deadbandPct.toFixed(1)}%)`;
    } else if (curPct > targetPctNav) {
      rebalanceNote = `Trim ${(curPct - targetPctNav).toFixed(1)}pp`;
    } else {
      rebalanceNote = `Room +${(targetPctNav - curPct).toFixed(1)}pp`;
    }
    return { wVolPct, targetPctNav, coreHoldCapPct, deadbandPct, rebalanceNote };
  }

  function computePortfolioAnalytics(positions, options = {}) {
    const warnings = [...(positions.warnings || [])];
    const cashInput = Number(options.cashUsd);
    const hasManualCash = options.cashUsd !== undefined && options.cashUsd !== '' && Number.isFinite(cashInput);
    const csvCash = Number(positions.csvCashUsd || 0);
    const effectiveCashUsd = csvCash + (hasManualCash ? cashInput : 0);

    const asOfDate = options.asOfDate instanceof Date
      ? options.asOfDate
      : (options.asOfDate ? new Date(options.asOfDate) : new Date());
    const asOfUtcMid = Date.UTC(asOfDate.getUTCFullYear(), asOfDate.getUTCMonth(), asOfDate.getUTCDate());

    const spotByUnd = new Map(
      positions.filter((p) => !p.isOption && p.mark > 0).map((p) => [p.underlying, p.mark])
    );

    let premiumFallbackOptCount = 0;
    const enriched = positions.map((p) => {
      let deltaExposure = p.value;
      let dte = null;
      let pinRisk = false;
      if (p.isOption) {
        const undPx = p.underlyingPrice || spotByUnd.get(p.underlying) || null;
        if (p.precomputedDeltaExp !== null && p.precomputedDeltaExp !== undefined) {
          deltaExposure = p.precomputedDeltaExp;
        } else if (p.delta !== null && undPx !== null && undPx > 0) {
          deltaExposure = p.qty * p.mult * p.delta * undPx * (p.fxRate || 1);
        } else if (p.isPut || (p.occ && p.occ.right === 'Put')) {
          // Long put has positive market value but negative directional delta exposure.
          deltaExposure = -p.value;
          premiumFallbackOptCount += 1;
        } else {
          deltaExposure = p.value;
          premiumFallbackOptCount += 1;
        }
        if (p.occ && p.occ.expiry) {
          const parts = p.occ.expiry.split('-').map(Number);
          if (parts.length === 3 && parts.every(Number.isFinite)) {
            const expMid = Date.UTC(parts[0], parts[1] - 1, parts[2]);
            dte = Math.round((expMid - asOfUtcMid) / 86400000);
            pinRisk = dte >= 0 && dte <= 14;
          }
        }
      }
      return { ...p, deltaExposure, dte, pinRisk };
    });
    if (premiumFallbackOptCount > 0) {
      warnings.push(
        `${premiumFallbackOptCount} option leg(s) missing Delta/UnderlyingPrice — using signed market value fallback (may substantially understate ATM delta notional).`
      );
    }

    const netMarketVal = enriched.reduce((a, p) => a + p.value, 0);
    const longMktVal = enriched.filter((p) => p.value > 0).reduce((a, p) => a + p.value, 0);
    const shortMktVal = enriched.filter((p) => p.value < 0).reduce((a, p) => a + p.value, 0);
    const grossMktVal = longMktVal + Math.abs(shortMktVal);
    const longOptPrem = enriched.filter((p) => p.isOption && p.value > 0).reduce((a, p) => a + p.value, 0);
    const totalCost = enriched.reduce((a, p) => a + Math.abs(p.costBasis), 0);
    const totalPnl = enriched.reduce((a, p) => a + p.pnl, 0);
    const totalRet = totalCost > 0 ? (totalPnl / totalCost) * 100 : 0;

    const deltaLong = enriched.filter((p) => p.deltaExposure > 0).reduce((a, p) => a + p.deltaExposure, 0);
    const deltaShort = enriched.filter((p) => p.deltaExposure < 0).reduce((a, p) => a + p.deltaExposure, 0);
    const deltaGross = deltaLong + Math.abs(deltaShort);
    const deltaNet = deltaLong + deltaShort;

    const nav = netMarketVal + effectiveCashUsd;
    const navDenom = nav > 0 ? nav : (grossMktVal > 0 ? grossMktVal : 1);
    if (nav <= 0) {
      warnings.push('Net Liquidation Value (NAV) is non-positive — percentages fall back to Gross Market Value.');
    }

    enriched.forEach((p) => {
      p.weightPct = navDenom > 0 ? (p.value / navDenom) * 100 : 0;
      p.weightGrossPct = grossMktVal > 0 ? (Math.abs(p.value) / grossMktVal) * 100 : 0;
    });

    const undMap = new Map();
    for (const p of enriched) {
      undMap.set(p.underlying, (undMap.get(p.underlying) || 0) + p.deltaExposure);
    }
    const totalAbsUnd = [...undMap.values()].reduce((a, v) => a + Math.abs(v), 0);
    const underlyings = [...undMap.entries()]
      .map(([sym, val]) => ({
        sym,
        val,
        pctOfNav: navDenom > 0 ? (val / navDenom) * 100 : 0,
        pctOfGross: totalAbsUnd > 0 ? (Math.abs(val) / totalAbsUnd) * 100 : 0,
      }))
      .sort((a, b) => Math.abs(b.val) - Math.abs(a.val));

    const rawHhi = totalAbsUnd > 0
      ? underlyings.reduce((acc, u) => acc + Math.pow(Math.abs(u.val) / totalAbsUnd, 2), 0) * 10000
      : 0;
    const hhi = Math.min(10000, Math.max(0, rawHhi));
    const effN = hhi > 0 ? Math.max(1.0, 10000 / hhi) : 0;

    const eqVal = enriched.filter((p) => !p.isOption).reduce((a, p) => a + Math.abs(p.value), 0);
    const optVal = enriched.filter((p) => p.isOption).reduce((a, p) => a + Math.abs(p.value), 0);
    const grossPctNav = navDenom > 0 ? (grossMktVal / navDenom) * 100 : 0;
    const netPctNav = navDenom > 0 ? (netMarketVal / navDenom) * 100 : 0;
    const deltaGrossPctNav = navDenom > 0 ? (deltaGross / navDenom) * 100 : 0;
    const deltaNetPctNav = navDenom > 0 ? (deltaNet / navDenom) * 100 : 0;
    const cashPctNav = navDenom > 0 ? (effectiveCashUsd / navDenom) * 100 : 0;
    const freeCashUsd = effectiveCashUsd - Math.abs(shortMktVal);
    const freeCashPctNav = navDenom > 0 ? (freeCashUsd / navDenom) * 100 : 0;

    // PM Policy Compliance Checks against live loaded monitor reports
    const monitors = Array.isArray(options.monitors) ? options.monitors : [];
    const monById = new Map(monitors.map((m) => [String(m.id || '').toLowerCase(), m]));
    underlyings.forEach((u) => {
      const guide = _computeSizingGuideForUnderlying(u, monById.get(u.sym.toLowerCase()));
      if (guide) u.sizingGuide = guide;
    });
    const compliance = [];

    // Level 1: Positioning envelope (§3.1) + FedWatch -10pp Net overlay (§3.2)
    const posMon = monById.get('positioning');
    const posDir = _extractDirectiveText(posMon, 'PM Book Directive');
    let envMaxGross = 125;
    let envMaxNet = 95;
    let envMinCash = 5;
    let envLabel = 'Default (no positioning report)';
    if (posDir) {
      const up = posDir.toUpperCase();
      if (up.includes('MAX DEFENSIVE') || up.includes('HOLD / VERIFY')) {
        envMaxGross = 65; envMaxNet = 35; envMinCash = 35; envLabel = posDir;
      } else if (up.includes('DEFENSIVE')) {
        envMaxGross = 90; envMaxNet = 55; envMinCash = 20; envLabel = posDir;
      } else if (up.includes('NEUTRAL')) {
        envMaxGross = 110; envMaxNet = 75; envMinCash = 10; envLabel = posDir;
      } else if (up.includes('CONSTRUCTIVE')) {
        envMaxGross = 125; envMaxNet = 95; envMinCash = 5; envLabel = posDir;
      } else if (up.includes('EXPAND')) {
        envMaxGross = 140; envMaxNet = 115; envMinCash = 0; envLabel = posDir;
      }
    }
    const fwMon = monById.get('fedwatch');
    const fwRegime = _extractDirectiveText(fwMon, 'Rates Regime') || String(fwMon?.summary?.regime || '');
    const fwTight = /REAL-RATE SHOCK|INFLATION UNANCHORING|RECESSIONARY FLIGHT-TO-SAFETY/i.test(fwRegime);
    if (fwTight) {
      envMaxNet = Math.max(10, envMaxNet - 10);
    }

    // 20D Peak NAV Drawdown Circuit Breaker (§7.4 — in-memory only)
    const peakRaw = options.peakNavUsd;
    const peakNavUsd = (peakRaw !== undefined && peakRaw !== '' && Number.isFinite(Number(peakRaw)) && Number(peakRaw) > 0)
      ? Number(peakRaw)
      : 0;
    let drawdownPct = null;
    let ddNote = '';
    if (peakNavUsd > 0 && nav > 0) {
      drawdownPct = ((nav / peakNavUsd) - 1) * 100;
      let ddStatus = 'ok';
      let ddBadge = 'PASS';
      let ddDetail = `DD ${drawdownPct.toFixed(1)}% vs 20D peak (triggers at -5% / -8% / -12%)`;
      if (drawdownPct <= -12) {
        envMaxGross = Math.min(envMaxGross, 65);
        envMaxNet = Math.min(envMaxNet, 35);
        envMinCash = Math.max(envMinCash, 35);
        ddStatus = 'breach';
        ddBadge = 'BREAKER -12%';
        ddNote = ' · DD -12% clamp';
        ddDetail = `DD ${drawdownPct.toFixed(1)}% ≤ -12% — clamped L1 envelope to ≤65% gross / ≤35% net / ≥35% cash`;
      } else if (drawdownPct <= -8) {
        envMaxGross = Math.min(envMaxGross, 90);
        envMaxNet = Math.min(envMaxNet, 55);
        envMinCash = Math.max(envMinCash, 20);
        ddStatus = 'breach';
        ddBadge = 'BREAKER -8%';
        ddNote = ' · DD -8% clamp';
        ddDetail = `DD ${drawdownPct.toFixed(1)}% ≤ -8% — clamped L1 envelope to ≤90% gross / ≤55% net / ≥20% cash`;
      } else if (drawdownPct <= -5) {
        envMaxNet = Math.max(10, envMaxNet - 15);
        ddStatus = 'warn';
        ddBadge = 'WARN -5%';
        ddNote = ' · -15pp DD';
        ddDetail = `DD ${drawdownPct.toFixed(1)}% ≤ -5% — tightened L1 Δ-Net ceiling by -15pp`;
      }
      compliance.push({
        id: 'drawdown',
        title: '§7.4 · 20D Drawdown Breaker',
        status: ddStatus,
        badge: ddBadge,
        detail: ddDetail,
      });
    }

    const l1CashText = shortMktVal < 0
      ? `Free Cash ${freeCashPctNav.toFixed(1)}% (≥${envMinCash}%, total cash ${cashPctNav.toFixed(1)}%)`
      : `Cash ${cashPctNav.toFixed(1)}% (≥${envMinCash}%)`;
    const l1Breach = deltaGrossPctNav > envMaxGross || deltaNetPctNav > envMaxNet || freeCashPctNav < envMinCash;
    compliance.push({
      id: 'level1',
      title: 'Level 1 · Book Envelope',
      status: l1Breach ? 'breach' : 'ok',
      badge: l1Breach ? 'BREACH' : 'PASS',
      detail: `Δ-Gross ${deltaGrossPctNav.toFixed(1)}% (≤${envMaxGross}%) · Δ-Net ${deltaNetPctNav.toFixed(1)}% (≤${envMaxNet}%${fwTight ? ' incl. -10pp rates' : ''}${ddNote}) · ${l1CashText} — ${envLabel}`,
    });

    // Level 2: Single-name concentration (10% entry / 12% MTM trim cap)
    const maxSingle = underlyings[0];
    const maxSingleAbsPct = maxSingle ? Math.abs(maxSingle.pctOfNav) : 0;
    compliance.push({
      id: 'level2',
      title: 'Level 2 · Single-Name Cap',
      status: maxSingleAbsPct > 12 ? 'breach' : (maxSingleAbsPct > 10 ? 'warn' : 'ok'),
      badge: maxSingleAbsPct > 12 ? 'TRIM >12%' : (maxSingleAbsPct > 10 ? 'WATCH >10%' : 'PASS'),
      detail: maxSingle ? `Top: ${maxSingle.sym} ${maxSingle.pctOfNav.toFixed(1)}% NAV (10% entry / 12% trim)` : 'No positions',
    });

    const _fmtCluster = (netAbs, gross) => (
      gross > netAbs + 0.05 ? `net Δ ${netAbs.toFixed(1)}% (gross ${gross.toFixed(1)}%)` : `net Δ ${netAbs.toFixed(1)}%`
    );

    // Level 3: AI Infra/Power cluster cap & credit-scaled sub-caps (§4.1, net signed so OLS pair hedges offset)
    const aiSet = new Set(['NBIS', 'BE', 'EROC', 'CRWV', 'ORCL', 'NVDA', 'AVGO', 'SMH', 'GRID']);
    const aiUnds = underlyings.filter((u) => aiSet.has(u.sym));
    const aiNetAbs = Math.abs(aiUnds.reduce((a, u) => a + u.pctOfNav, 0));
    const aiGross = aiUnds.reduce((a, u) => a + Math.abs(u.pctOfNav), 0);
    const neocloudSet = new Set(['NBIS', 'CRWV']);
    const powerSet = new Set(['BE', 'EROC', 'GRID']);
    const neocloudUnds = underlyings.filter((u) => neocloudSet.has(u.sym));
    const powerUnds = underlyings.filter((u) => powerSet.has(u.sym));
    const neocloudNetAbs = Math.abs(neocloudUnds.reduce((a, u) => a + u.pctOfNav, 0));
    const powerNetAbs = Math.abs(powerUnds.reduce((a, u) => a + u.pctOfNav, 0));
    const gpuMon = monById.get('gpu-rent');
    const gpuImpaired = /Collateral Regime:\s*`IMPAIRED/i.test(String(gpuMon?.markdown || ''));

    const credMon = monById.get('ai-credit');
    const credDir = _extractDirectiveText(credMon, 'PM Directive') || _extractDirectiveText(credMon, 'Desk Directive');
    const transStage = _extractDirectiveText(credMon, 'Transmission Stage');
    const stressReg = _extractDirectiveText(credMon, 'Stress Regime') || String(credMon?.summary?.regime || '');
    let clusterCap = 30.0;
    let credNote = '';
    if (/DEFENSIVE \/ CUT/i.test(credDir) || /SYSTEMIC HYPERSCALER CONTAGION/i.test(transStage)) {
      clusterCap = 7.5; credNote = ' (credit DEFENSIVE/contagion)';
    } else if (/CAUTIOUS \/ NO NEW NEOCLOUD ADDS|HOLD \/ VERIFY/i.test(credDir) || (!credDir && /ELEVATED|ACUTE STRESS|HYPERSCALER/i.test(stressReg))) {
      clusterCap = 15.0; credNote = ' (credit CAUTIOUS/elevated)';
    } else if (/SELECTIVE/i.test(credDir)) {
      clusterCap = 22.5; credNote = ' (credit SELECTIVE)';
    }
    const creditMult = clusterCap / 30.0;
    const neocloudCap = Number(((gpuImpaired ? 11.25 : 15.0) * creditMult).toFixed(2));
    const powerCap = Number((20.0 * creditMult).toFixed(2));
    const l3Breach = aiNetAbs > clusterCap || neocloudNetAbs > neocloudCap || powerNetAbs > powerCap;
    compliance.push({
      id: 'level3',
      title: 'Level 3 · AI/Power Cluster Cap',
      status: l3Breach ? 'breach' : 'ok',
      badge: l3Breach ? 'BREACH' : 'PASS',
      detail: `AI/Power ${_fmtCluster(aiNetAbs, aiGross)} vs max ${clusterCap.toFixed(1)}% NAV${credNote} · Neocloud ${neocloudNetAbs.toFixed(1)}% (≤${neocloudCap.toFixed(2)}%${gpuImpaired ? ' GPU impaired' : ''}) · Power ${powerNetAbs.toFixed(1)}% (≤${powerCap.toFixed(2)}%)`,
    });

    // Level 3: Cybersecurity cluster cap (§4.2, net signed)
    const cyberSet = new Set(['CRWD', 'PANW', 'FTNT', 'CHKP', 'ZS', 'NET', 'NTSK', 'OKTA', 'SAIL', 'RBRK', 'VRNS', 'S', 'QLYS', 'TENB', 'CIBR', 'HACK', 'BUG']);
    const cyberUnds = underlyings.filter((u) => cyberSet.has(u.sym));
    const cyberNetAbs = Math.abs(cyberUnds.reduce((a, u) => a + u.pctOfNav, 0));
    const cyberGross = cyberUnds.reduce((a, u) => a + Math.abs(u.pctOfNav), 0);
    const cyberMon = monById.get('cybersecurity');
    const cyberCall = _extractDirectiveText(cyberMon, 'PM Sizing Call');
    let cyberCap = 10.0;
    if (/OVERWEIGHT/i.test(cyberCall)) cyberCap = 20.0;
    else if (/CONSTRUCTIVE/i.test(cyberCall)) cyberCap = 15.0;
    else if (/UNDERWEIGHT/i.test(cyberCall)) cyberCap = 5.0;
    compliance.push({
      id: 'level3_cyber',
      title: 'Level 3 · Cyber Cluster Cap',
      status: cyberNetAbs > cyberCap ? 'breach' : 'ok',
      badge: cyberNetAbs > cyberCap ? 'BREACH' : 'PASS',
      detail: `Cyber ${_fmtCluster(cyberNetAbs, cyberGross)} vs max ${cyberCap.toFixed(1)}% NAV${cyberCall ? ` (${cyberCall})` : ' (default NEUTRAL)'}`,
    });

    // Level 3: Rates & Housing cluster cap (§4.3, net signed)
    const ratesSet = new Set(['RKT', 'UWMC', 'COOP', 'PFSI', 'ITB', 'XHB', 'MBB']);
    const ratesUnds = underlyings.filter((u) => ratesSet.has(u.sym));
    const ratesNetAbs = Math.abs(ratesUnds.reduce((a, u) => a + u.pctOfNav, 0));
    const ratesGross = ratesUnds.reduce((a, u) => a + Math.abs(u.pctOfNav), 0);
    let ratesCap = 11.25;
    if (/GOLDILOCKS|EASING \/ CUT CYCLE/i.test(fwRegime)) {
      ratesCap = 15.0;
    } else if (/REAL-RATE SHOCK|INFLATION UNANCHORING|RECESSIONARY|DATA UNAVAILABLE/i.test(fwRegime)) {
      ratesCap = 7.5;
    } else if (/RESTRICTIVE|HAWKISH/i.test(fwRegime)) {
      ratesCap = 11.25;
    }
    compliance.push({
      id: 'level3_rates',
      title: 'Level 3 · Rates & Housing Cap',
      status: ratesNetAbs > ratesCap ? 'breach' : 'ok',
      badge: ratesNetAbs > ratesCap ? 'BREACH' : 'PASS',
      detail: `Rates/Housing ${_fmtCluster(ratesNetAbs, ratesGross)} vs max ${ratesCap.toFixed(2)}% NAV${fwRegime ? ` (${fwRegime})` : ' (default)'}`,
    });

    // FX: Non-Base Currency Exposure Cap (§8)
    const nonUsdPosAbs = enriched
      .filter((p) => p.currency && p.currency !== 'USD')
      .reduce((a, p) => a + Math.abs(p.value), 0);
    const csvCashByCcy = positions.csvCashByCcy || {};
    const nonUsdCashAbs = Object.entries(csvCashByCcy)
      .filter(([ccy]) => ccy !== 'USD')
      .reduce((a, [, val]) => a + Math.abs(Number(val) || 0), 0);
    const nonUsdPctNav = navDenom > 0 ? ((nonUsdPosAbs + nonUsdCashAbs) / navDenom) * 100 : 0;
    compliance.push({
      id: 'fx_cap',
      title: 'FX · Non-USD Exposure Cap',
      status: nonUsdPctNav > 15.0 ? 'warn' : 'ok',
      badge: nonUsdPctNav > 15.0 ? 'WATCH >15%' : 'PASS',
      detail: `Non-USD positions+cash ${nonUsdPctNav.toFixed(1)}% NAV (≤15.0% guideline)`,
    });

    // INV-PM-7: Unhedged long option premium caps (<=2% single-name / <=10% book) + <=14 DTE pin risk
    const longOptByUnd = new Map();
    for (const p of enriched) {
      if (p.isOption && p.value > 0) {
        longOptByUnd.set(p.underlying, (longOptByUnd.get(p.underlying) || 0) + p.value);
      }
    }
    const longOptBookPct = navDenom > 0 ? (longOptPrem / navDenom) * 100 : 0;
    const overPremNames = [...longOptByUnd.entries()]
      .map(([sym, val]) => ({ sym, pct: navDenom > 0 ? (val / navDenom) * 100 : 0 }))
      .filter((x) => x.pct > 2.0);
    const pinRiskOpts = enriched.filter((p) => p.isOption && p.pinRisk);
    const optPremBreach = longOptBookPct > 10.0 || overPremNames.length > 0;
    const inv7Status = optPremBreach ? 'breach' : (pinRiskOpts.length ? 'warn' : 'ok');
    const inv7Badge = optPremBreach ? 'BREACH' : (pinRiskOpts.length ? 'PIN RISK' : 'PASS');
    compliance.push({
      id: 'invpm7',
      title: 'INV-PM-7 · Long Option Premium',
      status: inv7Status,
      badge: inv7Badge,
      detail: `Book ${longOptBookPct.toFixed(1)}% (≤10%) · ${overPremNames.length ? `Over 2%: ${overPremNames.map((x) => `${x.sym} ${x.pct.toFixed(1)}%`).join(', ')}` : 'All names ≤2.0% NAV'}${pinRiskOpts.length ? ` · ${pinRiskOpts.length} leg(s) ≤14 DTE pin risk` : ''}`,
    });

    // INV-PM-3/8: Held names with active NO NEW ADDS veto
    const vetoedHeld = [];
    for (const u of underlyings) {
      if (u.val <= 0) continue;
      const sm = monById.get(u.sym.toLowerCase());
      const sd = _extractDirectiveText(sm, 'PM Sizing Directive');
      if (sd && sd.toUpperCase().includes('NO NEW ADDS')) {
        vetoedHeld.push(`${u.sym} (${sd})`);
      }
    }
    compliance.push({
      id: 'invpm8',
      title: 'INV-PM-3/8 · No-New-Adds Vetoes',
      status: vetoedHeld.length ? 'warn' : 'ok',
      badge: vetoedHeld.length ? `${vetoedHeld.length} VETO` : 'CLEAR',
      detail: vetoedHeld.length ? `Freeze adds: ${vetoedHeld.join(', ')}` : 'No held monitored names under NO NEW ADDS veto',
    });

    return {
      positions: enriched,
      warnings,
      effectiveCashUsd,
      freeCashUsd,
      csvCash,
      drawdownPct,
      netMarketVal,
      longMktVal,
      shortMktVal,
      grossMktVal,
      longOptPrem,
      deltaLong,
      deltaShort,
      deltaGross,
      deltaNet,
      nav,
      grossPctNav,
      netPctNav,
      deltaGrossPctNav,
      deltaNetPctNav,
      cashPctNav,
      freeCashPctNav,
      totalCost,
      totalPnl,
      totalRet,
      underlyings,
      hhi,
      effN,
      eqVal,
      optVal,
      compliance,
      spotByUnd,
    };
  }

  const fmtUsd = (n, signed = false) => {
    const abs = Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (signed) return `${n >= 0 ? '+' : '-'}$${abs}`;
    return `${n < 0 ? '-' : ''}$${abs}`;
  };

  function renderPortfolio() {
    const positions = state.positions;
    if (!positions.length) return;

    document.getElementById('portfolioResults').classList.remove('hidden');
    const cashEl = document.getElementById('cashUsdInput');
    const cashVal = cashEl ? cashEl.value : '0';
    const peakEl = document.getElementById('peakNavUsdInput');
    const peakVal = peakEl ? peakEl.value : '';
    const analytics = computePortfolioAnalytics(positions, {
      cashUsd: cashVal,
      peakNavUsd: peakVal,
      monitors: state.monitors,
    });

    const warnEl = document.getElementById('portfolioWarnings');
    if (warnEl) {
      if (analytics.warnings.length) {
        warnEl.innerHTML = analytics.warnings.map((w) => `<div>⚠ ${escapeHtml(w)}</div>`).join('');
        warnEl.classList.remove('hidden');
      } else {
        warnEl.classList.add('hidden');
        warnEl.innerHTML = '';
      }
    }

    const winners = analytics.positions.filter((p) => p.pnl >= 0).length;
    document.getElementById('portfolioKpis').innerHTML = `
      <div class="kpi-card">
        <div class="kpi-label">NAV (Market + Cash)</div>
        <div class="kpi-value">${fmtUsd(analytics.nav)}</div>
        <div class="kpi-sub">Cash ${fmtUsd(analytics.effectiveCashUsd)} (${analytics.cashPctNav.toFixed(1)}%) · ${analytics.positions.length} legs</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Gross / Net Exposure</div>
        <div class="kpi-value">${analytics.grossPctNav.toFixed(1)}% / ${analytics.netPctNav.toFixed(1)}%</div>
        <div class="kpi-sub">Δ-Adj: ${analytics.deltaGrossPctNav.toFixed(1)}% gross / ${analytics.deltaNetPctNav.toFixed(1)}% net</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Unrealized P&amp;L</div>
        <div class="kpi-value ${analytics.totalPnl >= 0 ? 'pos' : 'neg'}">${fmtUsd(analytics.totalPnl, true)}</div>
        <div class="kpi-sub ${analytics.totalRet >= 0 ? 'pos' : 'neg'}">${analytics.totalRet >= 0 ? '+' : ''}${analytics.totalRet.toFixed(2)}% vs |cost| · ${winners}/${analytics.positions.length} green</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Underlying HHI (Δ-Adj)</div>
        <div class="kpi-value">${Math.round(analytics.hhi).toLocaleString()}</div>
        <div class="kpi-sub">Effective N = ${analytics.effN.toFixed(2)} · Top 1: ${escapeHtml(analytics.underlyings[0]?.sym || '—')} (${(analytics.underlyings[0]?.pctOfNav || 0).toFixed(1)}% NAV)</div>
      </div>
    `;

    const compEl = document.getElementById('pmComplianceBox');
    if (compEl) {
      compEl.classList.remove('hidden');
      compEl.innerHTML = `
        <h3>PM Framework Compliance Checks (Client-Side)</h3>
        <div class="compliance-grid">
          ${analytics.compliance.map((c) => `
            <div class="compliance-item ${c.status}">
              <div class="compliance-title">
                <span>${escapeHtml(c.title)}</span>
                <span class="${c.status === 'ok' ? 'pill-pos' : (c.status === 'warn' ? 'pill-neu' : 'pill-neg')}">${escapeHtml(c.badge)}</span>
              </div>
              <div class="muted small">${escapeHtml(c.detail)}</div>
            </div>`).join('')}
        </div>
      `;
    }

    // Underlying delta-adjusted exposure bars (bounded widths, short hedges styled red)
    document.getElementById('underlyingBars').innerHTML = analytics.underlyings
      .map((u) => {
        const isShort = u.val < 0;
        const widthPct = Math.min(100, Math.abs(u.pctOfNav));
        const guideNote = u.sizingGuide
          ? `<div class="muted small" style="margin-top:0.2rem;">Target ${u.sizingGuide.targetPctNav.toFixed(1)}% (W_vol ${u.sizingGuide.wVolPct.toFixed(1)}%) · ${escapeHtml(u.sizingGuide.rebalanceNote)}</div>`
          : '';
        return `
        <div class="bar-row">
          <div class="bar-meta">
            <strong>${escapeHtml(u.sym)}${isShort ? ' <span class="pill-neg">(SHORT)</span>' : ''}</strong>
            <span>${fmtUsd(u.val, isShort)} (${u.pctOfNav.toFixed(2)}% NAV)</span>
          </div>
          <div class="bar-track"><div class="bar-fill${isShort ? ' bar-fill-short' : ''}" style="width:${widthPct}%"></div></div>
          ${guideNote}
        </div>`;
      })
      .join('');

    // Asset mix box
    const top3AbsPct = analytics.underlyings.slice(0, 3).reduce((a, u) => a + Math.abs(u.pctOfNav), 0);
    document.getElementById('assetMixBox').innerHTML = `
      <div class="mix-item"><span>Gross Equity (|MV|)</span><strong>${fmtUsd(analytics.eqVal)}</strong></div>
      <div class="mix-item"><span>Long Option Premium</span><strong>${fmtUsd(analytics.longOptPrem)}</strong></div>
      <div class="mix-item"><span>Gross Options (|MV|)</span><strong>${fmtUsd(analytics.optVal)}</strong></div>
      <div class="mix-item"><span>Top 1 Underlying (% NAV)</span><strong>${escapeHtml(analytics.underlyings[0]?.sym || '—')} (${(analytics.underlyings[0]?.pctOfNav || 0).toFixed(1)}%)</strong></div>
      <div class="mix-item"><span>Top 3 Underlyings (|Δ|% NAV)</span><strong>${top3AbsPct.toFixed(1)}%</strong></div>
    `;

    // Holdings table
    const sorted = [...analytics.positions].sort((a, b) => {
      if (state.sortBy === 'pnl') return a.pnl - b.pnl;
      if (state.sortBy === 'ret') return a.retPct - b.retPct;
      if (state.sortBy === 'symbol') return a.symbol.localeCompare(b.symbol);
      return Math.abs(b.value) - Math.abs(a.value);
    });

    const tbody = document.querySelector('#holdingsTable tbody');
    tbody.innerHTML = sorted
      .map(
        (p) => `
        <tr>
          <td><strong>${escapeHtml(p.symbol)}</strong>${p.qty < 0 ? ' <span class="pill-neg">SHORT</span>' : ''}</td>
          <td>${escapeHtml(p.assetClass)}</td>
          <td class="num">${p.qty.toLocaleString()}</td>
          <td class="num">$${p.mark.toFixed(2)}</td>
          <td class="num">$${p.avgCost.toFixed(2)}</td>
          <td class="num"><strong>${fmtUsd(p.value)}</strong></td>
          <td class="num">${p.weightPct.toFixed(2)}%</td>
          <td class="num ${p.pnl >= 0 ? 'pos' : 'neg'}">${fmtUsd(p.pnl, true)}</td>
          <td class="num ${p.retPct >= 0 ? 'pos' : 'neg'}">${p.retPct >= 0 ? '+' : ''}${p.retPct.toFixed(2)}%</td>
        </tr>`
      )
      .join('');

    // Options breakeven & signed delta-adjusted exposure section
    const opts = analytics.positions.filter((p) => p.isOption && p.occ);
    const optSec = document.getElementById('optionsSection');
    if (opts.length) {
      optSec.classList.remove('hidden');
      document.getElementById('optionsList').innerHTML = opts
        .map((o) => {
          const isShort = o.qty < 0;
          const sideLbl = isShort ? 'SHORT' : 'LONG';
          const pinPill = o.pinRisk ? ` <span class="pill-neu">PIN RISK ${o.dte} DTE</span>` : '';
          const spot = o.underlyingPrice || analytics.spotByUnd.get(o.underlying);
          const curBe = o.occ.right === 'Call' ? o.occ.strike + o.mark : o.occ.strike - o.mark;
          const entryBe = o.occ.right === 'Call' ? o.occ.strike + Math.abs(o.avgCost) : o.occ.strike - Math.abs(o.avgCost);
          const notionalShares = Math.abs(o.qty) * o.mult;
          const dirNote = isShort
            ? (o.occ.right === 'Call' ? `Short Call — profit if ${o.occ.underlying} ≤ $${curBe.toFixed(2)}` : `Short Put — profit if ${o.occ.underlying} ≥ $${curBe.toFixed(2)}`)
            : (o.occ.right === 'Call' ? `Long Call — profit if ${o.occ.underlying} ≥ $${curBe.toFixed(2)}` : `Long Put — profit if ${o.occ.underlying} ≤ $${curBe.toFixed(2)}`);
          const spotInfo = spot
            ? `Spot $${spot.toFixed(2)} · To current BE: <strong>${(((curBe / spot) - 1) * 100).toFixed(1)}%</strong>`
            : '';
          return `
            <div class="option-card">
              <div><strong>${escapeHtml(o.symbol)}</strong> <span class="${isShort ? 'pill-neg' : 'pill-pos'}">${sideLbl}</span>${pinPill} — ${o.qty}x ${o.occ.underlying} ${o.occ.expiry} $${o.occ.strike} ${o.occ.right}</div>
              <div class="muted small" style="margin-top:0.35rem;">
                Δ-Adj Exposure: <strong>${fmtUsd(o.deltaExposure, true)}</strong> ·
                Notional: <strong>${notionalShares.toLocaleString()} shares</strong> ·
                Current BE: <strong>$${curBe.toFixed(2)}</strong> ·
                Entry BE: <strong>$${entryBe.toFixed(2)}</strong>
                ${spotInfo ? ` · ${spotInfo}` : ''}
                · ${escapeHtml(dirNote)}
              </div>
            </div>`;
        })
        .join('');
    } else {
      optSec.classList.add('hidden');
    }
  }

  function handleCsvText(text) {
    const raw = parseCsv(text);
    const normalized = normalizePositions(raw);
    if (!normalized.length) {
      alert('Could not find valid IBKR position rows in that CSV file.');
      return;
    }
    state.positions = normalized;
    renderPortfolio();
  }

  const cashInputEl = document.getElementById('cashUsdInput');
  if (cashInputEl) {
    cashInputEl.addEventListener('input', () => {
      if (state.positions.length) renderPortfolio();
    });
  }
  const peakNavInputEl = document.getElementById('peakNavUsdInput');
  if (peakNavInputEl) {
    peakNavInputEl.addEventListener('input', () => {
      if (state.positions.length) renderPortfolio();
    });
  }

  document.getElementById('csvFileInput').addEventListener('change', (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => handleCsvText(String(reader.result || ''));
    reader.readAsText(file);
  });

  const dropZone = document.getElementById('dropZone');
  dropZone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropZone.classList.add('dragover');
  });
  dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
  dropZone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropZone.classList.remove('dragover');
    const file = e.dataTransfer?.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => handleCsvText(String(reader.result || ''));
    reader.readAsText(file);
  });

  document.getElementById('sortSelect').addEventListener('change', (e) => {
    state.sortBy = e.target.value;
    renderPortfolio();
  });

  document.getElementById('loadDemoBtn').addEventListener('click', () => {
    const sampleCsv = [
      'Symbol,AssetClass,Quantity,MarkPrice,PositionValue,CostBasisPrice,CostBasisMoney,FifoPnlUnrealized,CurrencyPrimary,FXRateToBase',
      'NVDA,STK,400,140.00,56000,115.00,46000,10000,USD,1',
      'MSFT,STK,120,440.00,52800,390.00,46800,6000,USD,1',
      'VOO,STK,60,545.00,32700,490.00,29400,3300,USD,1',
      'NVDA  271217C00180000,OPT,5,24.50,12250,31.00,15500,-3250,USD,1',
      'SGOV,STK,150,100.40,15060,100.20,15030,30,USD,1',
    ].join('\n');
    handleCsvText(sampleCsv);
  });

  globalThis.__ibkrPortfolioHelpers = {
    parseCsv,
    parseOccOption,
    normalizePositions,
    computePortfolioAnalytics,
  };

  // --- Copy for Gemini Skills buttons ---
  document.querySelectorAll('.brief-copy-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const hub = btn.dataset.hub;
      if (!hub) return;
      const origText = btn.textContent;
      btn.disabled = true;
      btn.textContent = '⏳ Fetching…';
      try {
        const res = await fetch(`/brief/${encodeURIComponent(hub)}.md`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const text = await res.text();
        await navigator.clipboard.writeText(text);
        btn.textContent = '✓ Copied!';
        btn.classList.add('copied');
      } catch (err) {
        btn.textContent = '⚠ Copy failed';
        console.error('[warn] Failed to copy briefing:', err);
      } finally {
        btn.disabled = false;
        setTimeout(() => {
          btn.textContent = origText;
          btn.classList.remove('copied');
        }, 1800);
      }
    });
  });

  // Initial load
  fetchMonitors(false);
})();
