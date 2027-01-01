'use strict';

(() => {
  const state = {
    monitors: [],
    selectedMonitorId: 'nbis',
    fetchedAt: null,
    positions: [],
    sortBy: 'value',
    ornnOcpi: {
      status: 'idle', // 'idle' | 'loading' | 'ready' | 'error'
      data: null,
      error: null,
      range: 90,
      tier: 'core',
      showNebius: true,
      hiddenKeys: new Set(),
    },
    ornnOtpi: {
      status: 'idle', // 'idle' | 'loading' | 'ready' | 'error'
      data: null,
      error: null,
      range: 90,
      segment: 'all', // 'all' | 'composite' | 'lab' | 'moat'
      scale: 'log', // 'log' | 'linear'
      smoothed: true,
      hiddenKeys: new Set(),
    },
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
        if (url.includes('gpu-rent-otpi-trend.svg')) {
          return `<img src="/api/gpu-rent-otpi-trend.svg?t=${Date.now()}" alt="${alt}" loading="lazy" />`;
        }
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

      if (line === '>') {
        i++;
        continue;
      }

      if (line.startsWith('> ')) {
        out.push(`<blockquote>${formatInline(line.slice(2))}</blockquote>`);
        i++;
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
            : regime === 'ASYMMETRIC LONG' || regime === 'SYSTEMATIC RE-RISKING'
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

  function extractNebiusRates(markdown) {
    const rates = {};
    if (!markdown) return rates;
    for (const gpu of ['B300', 'B200', 'H200 SXM', 'H100 SXM']) {
      const escGpu = gpu.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const m = markdown.match(new RegExp(`\\|\\s*\\*\\*${escGpu}\\*\\*\\s*\\|\\s*\\*\\*\\$([\\d.]+)\\*\\*`));
      if (m) {
        const v = Number(m[1]);
        if (Number.isFinite(v) && v > 0) rates[gpu] = v;
      }
    }
    return rates;
  }

  function fmtOrnnPct(val) {
    if (val == null || !Number.isFinite(val)) return '—';
    return `${val >= 0 ? '+' : ''}${val.toFixed(1)}%`;
  }

  function ornnDeltaClass(val) {
    if (val == null || !Number.isFinite(val)) return 'ornn-delta-na';
    if (val <= -8) return 'ornn-delta-neg';
    if (val < 0) return 'ornn-delta-warn';
    return 'ornn-delta-pos';
  }

  function fmtOrnnShortDate(iso) {
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const parts = String(iso || '').split('-');
    if (parts.length !== 3) return iso;
    const mo = parseInt(parts[1], 10);
    const day = parseInt(parts[2], 10);
    return `${months[mo - 1] || parts[1]} ${day}`;
  }

  async function fetchOrnnOcpiTrend(force = false) {
    if (state.ornnOcpi.status === 'loading' && !force) return;
    state.ornnOcpi.status = 'loading';
    state.ornnOcpi.error = null;
    const gpuMonitor = state.monitors.find((x) => x.id === 'gpu-rent');
    if (!state.ornnOcpi.data && state.selectedMonitorId === 'gpu-rent' && gpuMonitor) {
      renderOrnnOcpiWidget(gpuMonitor);
    }
    try {
      const headers = {};
      const token = getSavedToken();
      if (token) headers['X-GitHub-Token'] = token;
      const res = await fetch(`/api/ornn-ocpi-trend${force ? '?refresh=1' : ''}`, { headers });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.error || `HTTP ${res.status}`);
      }
      state.ornnOcpi.data = await res.json();
      state.ornnOcpi.status = 'ready';
    } catch (err) {
      state.ornnOcpi.error = err.message || 'Unable to load Ornn OCPI trend';
      state.ornnOcpi.status = state.ornnOcpi.data ? 'ready' : 'error';
    }
    const activeGpu = state.monitors.find((x) => x.id === 'gpu-rent');
    if (state.selectedMonitorId === 'gpu-rent' && activeGpu) {
      renderOrnnOcpiWidget(activeGpu);
    }
  }

  function renderOrnnOcpiWidget(monitor) {
    const host = document.getElementById('ornnOcpiWidget');
    if (!host) return;
    host.innerHTML = '';

    const ocpi = state.ornnOcpi;
    if (ocpi.status === 'loading' && !ocpi.data) {
      host.innerHTML = '<div class="ornn-status-bar"><span>Loading live Ornn OCPI 90-day clearing trend…</span></div>';
      return;
    }
    if (ocpi.status === 'error' && !ocpi.data) {
      const bar = document.createElement('div');
      bar.className = 'ornn-status-bar';
      const msg = document.createElement('span');
      msg.textContent = `Ornn OCPI live trend unavailable (${ocpi.error || 'network error'}).`;
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'btn-secondary btn-sm';
      retryBtn.textContent = 'Retry';
      retryBtn.addEventListener('click', () => fetchOrnnOcpiTrend(true));
      bar.appendChild(msg);
      bar.appendChild(retryBtn);
      host.appendChild(bar);
      return;
    }
    if (!ocpi.data || !Array.isArray(ocpi.data.series) || !ocpi.data.series.length) {
      return;
    }

    const nebiusRates = extractNebiusRates(monitor?.markdown || '');
    const hasNebius = Object.keys(nebiusRates).length > 0;
    const tierSeries = ocpi.data.series.filter((s) => ocpi.tier === 'all' || s.core);
    const visibleSeries = tierSeries.filter((s) => !ocpi.hiddenKeys.has(s.key));

    // Control header
    const head = document.createElement('div');
    head.className = 'ornn-chart-head';

    const titleWrap = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'ornn-chart-title';
    title.textContent = 'Ornn OCPI Clearing Trend';
    const sub = document.createElement('div');
    sub.className = 'ornn-chart-sub';
    sub.textContent = `Settled transacted neocloud trades ($/GPU-hr) · as of ${ocpi.data.asOf || 'latest'}${ocpi.data.stale ? ' (cached)' : ''}`;
    titleWrap.appendChild(title);
    titleWrap.appendChild(sub);

    const controls = document.createElement('div');
    controls.className = 'ornn-chart-controls';

    const rangeGroup = document.createElement('div');
    rangeGroup.className = 'ornn-seg-group';
    rangeGroup.setAttribute('role', 'group');
    rangeGroup.setAttribute('aria-label', 'Date range');
    for (const [label, days] of [['1W', 7], ['1M', 30], ['3M', 90]]) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `ornn-seg-btn${ocpi.range === days ? ' active' : ''}`;
      btn.textContent = label;
      btn.addEventListener('click', () => {
        ocpi.range = days;
        renderOrnnOcpiWidget(monitor);
      });
      rangeGroup.appendChild(btn);
    }
    controls.appendChild(rangeGroup);

    const tierGroup = document.createElement('div');
    tierGroup.className = 'ornn-seg-group';
    tierGroup.setAttribute('role', 'group');
    tierGroup.setAttribute('aria-label', 'GPU tiers');
    for (const [label, tierKey] of [['Core 4', 'core'], ['All 6', 'all']]) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `ornn-seg-btn${ocpi.tier === tierKey ? ' active' : ''}`;
      btn.textContent = label;
      btn.addEventListener('click', () => {
        ocpi.tier = tierKey;
        renderOrnnOcpiWidget(monitor);
      });
      tierGroup.appendChild(btn);
    }
    controls.appendChild(tierGroup);

    if (hasNebius) {
      const lbl = document.createElement('label');
      lbl.className = 'ornn-check-toggle';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = ocpi.showNebius;
      cb.addEventListener('change', () => {
        ocpi.showNebius = cb.checked;
        renderOrnnOcpiWidget(monitor);
      });
      const span = document.createElement('span');
      span.textContent = 'Nebius OD';
      lbl.appendChild(cb);
      lbl.appendChild(span);
      controls.appendChild(lbl);
    }

    head.appendChild(titleWrap);
    head.appendChild(controls);
    host.appendChild(head);

    // SVG plot
    const svgWrap = document.createElement('div');
    svgWrap.className = 'ornn-svg-wrap';
    host.appendChild(svgWrap);

    if (!visibleSeries.length) {
      const empty = document.createElement('div');
      empty.className = 'ornn-empty-msg';
      empty.textContent = 'Click a GPU below to show its series.';
      svgWrap.appendChild(empty);
    } else {
      const SVG_NS = 'http://www.w3.org/2000/svg';
      const W = 760;
      const H = 275;
      const PL = 48;
      const PR = 24;
      const PT = 14;
      const PB = 32;
      const PW = W - PL - PR;
      const PH = H - PT - PB;
      const count = ocpi.range === 7 ? 8 : ocpi.range === 30 ? 31 : 90;

      const slicedMaps = new Map();
      const dateSet = new Set();
      let rawMax = 0;
      let rawMin = Infinity;

      for (const s of visibleSeries) {
        const arr = (s.pts || []).slice(-count);
        const byDate = new Map();
        for (const [ds, val] of arr) {
          byDate.set(ds, val);
          dateSet.add(ds);
          if (val > rawMax) rawMax = val;
          if (val < rawMin) rawMin = val;
        }
        if (ocpi.showNebius && hasNebius && nebiusRates[s.key] != null) {
          const nbVal = nebiusRates[s.key];
          if (nbVal > rawMax) rawMax = nbVal;
          if (nbVal < rawMin) rawMin = nbVal;
        }
        slicedMaps.set(s.key, byDate);
      }

      const dates = [...dateSet].sort().slice(-count);
      const n = dates.length;
      if (rawMax <= 0) rawMax = 4;
      if (!Number.isFinite(rawMin)) rawMin = 0;
      const yMin = ocpi.range === 90 ? 0 : Math.max(0, Math.floor(rawMin - 0.5));
      const yMax = Math.max(yMin + 2, Math.ceil(rawMax + (rawMax - yMin) * 0.08));
      const xPos = (i) => PL + (n <= 1 ? PW / 2 : (i / (n - 1)) * PW);
      const yPos = (v) => PT + PH - ((v - yMin) / (yMax - yMin)) * PH;

      const svgEl = (tag, attrs = {}) => {
        const node = document.createElementNS(SVG_NS, tag);
        for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
        return node;
      };

      const svg = svgEl('svg', {
        class: 'ornn-svg',
        viewBox: `0 0 ${W} ${H}`,
        role: 'img',
        'aria-label': 'Interactive Ornn OCPI GPU rental clearing trend chart',
      });

      const steps = 4;
      for (let st = 0; st <= steps; st++) {
        const val = yMin + ((yMax - yMin) * st) / steps;
        const y = yPos(val);
        svg.appendChild(svgEl('line', {
          x1: PL,
          y1: y.toFixed(1),
          x2: PL + PW,
          y2: y.toFixed(1),
          stroke: st === 0 ? '#334155' : '#1e293b',
          'stroke-width': st === 0 ? '1.2' : '1',
          ...(st === 0 ? {} : { 'stroke-dasharray': '3,4' }),
        }));
        const lbl = svgEl('text', {
          x: PL - 8,
          y: (y + 4).toFixed(1),
          fill: '#94a3b8',
          'font-size': '11',
          'text-anchor': 'end',
        });
        lbl.textContent = `$${val % 1 === 0 ? val.toFixed(0) : val.toFixed(1)}`;
        svg.appendChild(lbl);
      }

      const tickCount = Math.min(5, n);
      const tickIdxs = [...new Set(Array.from({ length: tickCount }, (_, i) =>
        Math.round((i * (n - 1)) / Math.max(tickCount - 1, 1))
      ))];
      for (const idx of tickIdxs) {
        const x = xPos(idx);
        svg.appendChild(svgEl('line', {
          x1: x.toFixed(1),
          y1: PT + PH,
          x2: x.toFixed(1),
          y2: PT + PH + 5,
          stroke: '#475569',
          'stroke-width': '1',
        }));
        const t = svgEl('text', {
          x: x.toFixed(1),
          y: PT + PH + 19,
          fill: '#94a3b8',
          'font-size': '11',
          'text-anchor': idx === 0 ? 'start' : idx === n - 1 ? 'end' : 'middle',
        });
        t.textContent = fmtOrnnShortDate(dates[idx]);
        svg.appendChild(t);
      }

      for (const s of visibleSeries) {
        const byDate = slicedMaps.get(s.key);
        const coords = [];
        let lastCoord = null;
        for (let i = 0; i < n; i++) {
          const val = byDate.get(dates[i]);
          if (val != null) {
            const c = [xPos(i), yPos(val)];
            coords.push(`${c[0].toFixed(1)},${c[1].toFixed(1)}`);
            lastCoord = c;
          }
        }
        if (coords.length >= 2) {
          svg.appendChild(svgEl('polyline', {
            fill: 'none',
            stroke: s.color,
            'stroke-width': '2.3',
            'stroke-linejoin': 'round',
            'stroke-linecap': 'round',
            points: coords.join(' '),
          }));
        }
        if (lastCoord) {
          svg.appendChild(svgEl('circle', {
            cx: lastCoord[0].toFixed(1),
            cy: lastCoord[1].toFixed(1),
            r: '3.8',
            fill: s.color,
            stroke: '#0f172a',
            'stroke-width': '1.2',
          }));
        }
        if (ocpi.showNebius && hasNebius && nebiusRates[s.key] != null) {
          const lx = xPos(n - 1);
          const ny = yPos(nebiusRates[s.key]);
          svg.appendChild(svgEl('polygon', {
            points: `${lx.toFixed(1)},${(ny - 4.5).toFixed(1)} ${(lx + 4.5).toFixed(1)},${ny.toFixed(1)} ${lx.toFixed(1)},${(ny + 4.5).toFixed(1)} ${(lx - 4.5).toFixed(1)},${ny.toFixed(1)}`,
            fill: '#0f172a',
            stroke: s.color,
            'stroke-width': '1.8',
          }));
        }
      }

      const cross = svgEl('line', {
        x1: PL,
        y1: PT,
        x2: PL,
        y2: PT + PH,
        stroke: '#64748b',
        'stroke-width': '1',
        'stroke-dasharray': '2,3',
        visibility: 'hidden',
      });
      svg.appendChild(cross);
      const hit = svgEl('rect', {
        x: PL,
        y: PT,
        width: PW,
        height: PH,
        fill: 'transparent',
        style: 'cursor:crosshair',
      });
      svg.appendChild(hit);

      const tooltip = document.createElement('div');
      tooltip.className = 'ornn-tooltip hidden';

      const showAt = (clientX) => {
        if (n < 1) return;
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const relX = ((clientX - rect.left) / rect.width) * W;
        const frac = Math.max(0, Math.min(1, (relX - PL) / PW));
        const idx = Math.round(frac * (n - 1));
        const cx = xPos(idx);
        cross.setAttribute('x1', cx.toFixed(1));
        cross.setAttribute('x2', cx.toFixed(1));
        cross.setAttribute('visibility', 'visible');

        const ds = dates[idx];
        let rowsHtml = `<div class="ornn-tooltip-date">${escapeHtml(ds)}</div>`;
        for (const s of visibleSeries) {
          const val = slicedMaps.get(s.key)?.get(ds);
          if (val == null) continue;
          const nbTag = ocpi.showNebius && hasNebius && nebiusRates[s.key] != null
            ? ` <span class="ornn-tooltip-nb">(NBIS $${nebiusRates[s.key].toFixed(2)})</span>`
            : '';
          rowsHtml += `<div class="ornn-tooltip-row"><span class="ornn-tooltip-label"><span class="ornn-swatch" style="background:${escapeHtml(s.color)}"></span>${escapeHtml(s.key)}</span><span class="ornn-tooltip-val">$${val.toFixed(2)}${nbTag}</span></div>`;
        }
        tooltip.innerHTML = rowsHtml;
        tooltip.classList.remove('hidden');

        const wrapW = svgWrap.clientWidth || rect.width;
        const pxLeft = (cx / W) * wrapW;
        if (pxLeft > wrapW * 0.56) {
          tooltip.style.left = 'auto';
          tooltip.style.right = `${Math.max(wrapW - pxLeft + 10, 4)}px`;
        } else {
          tooltip.style.right = 'auto';
          tooltip.style.left = `${Math.min(pxLeft + 10, Math.max(wrapW - 195, 4))}px`;
        }
      };

      const hideTip = () => {
        cross.setAttribute('visibility', 'hidden');
        tooltip.classList.add('hidden');
      };

      hit.addEventListener('pointermove', (e) => showAt(e.clientX));
      hit.addEventListener('pointerdown', (e) => showAt(e.clientX));
      hit.addEventListener('pointerleave', hideTip);

      svgWrap.appendChild(svg);
      svgWrap.appendChild(tooltip);
    }

    // Clickable legend & delta strip
    const legend = document.createElement('div');
    legend.className = 'ornn-legend-grid';
    for (const s of tierSeries) {
      const hidden = ocpi.hiddenKeys.has(s.key);
      const item = document.createElement('button');
      item.type = 'button';
      item.className = `ornn-legend-item${hidden ? ' is-hidden' : ''}`;
      item.setAttribute('aria-pressed', String(!hidden));
      item.addEventListener('click', () => {
        if (ocpi.hiddenKeys.has(s.key)) {
          ocpi.hiddenKeys.delete(s.key);
        } else {
          ocpi.hiddenKeys.add(s.key);
        }
        renderOrnnOcpiWidget(monitor);
      });
      item.innerHTML = `
        <div class="ornn-legend-top">
          <span class="ornn-legend-name"><span class="ornn-swatch" style="background:${escapeHtml(s.color)}"></span>${escapeHtml(s.key)}</span>
          <span class="ornn-price">$${Number(s.settle).toFixed(2)}</span>
        </div>
        <div class="ornn-deltas">
          1D <span class="${ornnDeltaClass(s.d1)}">${fmtOrnnPct(s.d1)}</span> ·
          1W <span class="${ornnDeltaClass(s.d7)}">${fmtOrnnPct(s.d7)}</span> ·
          1M <span class="${ornnDeltaClass(s.d30)}">${fmtOrnnPct(s.d30)}</span> ·
          3M <span class="${ornnDeltaClass(s.d90)}">${fmtOrnnPct(s.d90)}</span>
        </div>
      `;
      legend.appendChild(item);
    }
    host.appendChild(legend);
  }

  function fmtOtpiPrice(val) {
    if (val == null || !Number.isFinite(val)) return '—';
    return `$${Number(val).toFixed(4)}`;
  }

  function otpiDeltaClass(val) {
    if (val == null || !Number.isFinite(val)) return 'ornn-delta-na';
    if (val <= -20) return 'ornn-delta-neg';
    if (val < 0) return 'ornn-delta-warn';
    return 'ornn-delta-pos';
  }

  async function fetchOrnnOtpiTrend(force = false) {
    if (state.ornnOtpi.status === 'loading' && !force) return;
    state.ornnOtpi.status = 'loading';
    state.ornnOtpi.error = null;
    const gpuMonitor = state.monitors.find((x) => x.id === 'gpu-rent');
    if (!state.ornnOtpi.data && state.selectedMonitorId === 'gpu-rent' && gpuMonitor) {
      renderOrnnOtpiWidget(gpuMonitor);
    }
    try {
      const headers = {};
      const token = getSavedToken();
      if (token) headers['X-GitHub-Token'] = token;
      const res = await fetch(`/api/ornn-otpi-trend${force ? '?refresh=1' : ''}`, { headers });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.error || `HTTP ${res.status}`);
      }
      state.ornnOtpi.data = await res.json();
      state.ornnOtpi.status = 'ready';
    } catch (err) {
      state.ornnOtpi.error = err.message || 'Unable to load Ornn OTPI trend';
      state.ornnOtpi.status = state.ornnOtpi.data ? 'ready' : 'error';
    }
    const activeGpu = state.monitors.find((x) => x.id === 'gpu-rent');
    if (state.selectedMonitorId === 'gpu-rent' && activeGpu) {
      renderOrnnOtpiWidget(activeGpu);
    }
  }

  function renderOrnnOtpiWidget(monitor) {
    const host = document.getElementById('ornnOtpiWidget');
    if (!host) return;
    host.innerHTML = '';

    const otpi = state.ornnOtpi;
    if (otpi.status === 'loading' && !otpi.data) {
      host.innerHTML = '<div class="ornn-status-bar"><span>Loading live Ornn OTPI 90-day token pricing trend…</span></div>';
      return;
    }
    if (otpi.status === 'error' && !otpi.data) {
      const bar = document.createElement('div');
      bar.className = 'ornn-status-bar';
      const msg = document.createElement('span');
      msg.textContent = `Ornn OTPI live trend unavailable (${otpi.error || 'network error'}).`;
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'btn-secondary btn-sm';
      retryBtn.textContent = 'Retry';
      retryBtn.addEventListener('click', () => fetchOrnnOtpiTrend(true));
      bar.appendChild(msg);
      bar.appendChild(retryBtn);
      host.appendChild(bar);
      return;
    }
    if (!otpi.data || !Array.isArray(otpi.data.series) || !otpi.data.series.length) {
      return;
    }

    const isMoat = otpi.segment === 'moat';
    const moatData = otpi.data.moat || {};
    const segSeries = isMoat
      ? []
      : otpi.data.series.filter((s) => otpi.segment === 'all' || s.group === otpi.segment);
    const visibleSeries = segSeries.filter((s) => !otpi.hiddenKeys.has(s.key));

    // Control header
    const head = document.createElement('div');
    head.className = 'ornn-chart-head';

    const titleWrap = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'ornn-chart-title';
    title.textContent = 'Ornn OTPI Token Pricing Trend';
    if (moatData.latest != null && Number.isFinite(moatData.latest)) {
      const badge = document.createElement('span');
      badge.className = 'ornn-moat-badge';
      badge.textContent = `Closed/Open Moat: ${Number(moatData.latest).toFixed(1)}×`;
      title.appendChild(badge);
    }
    const sub = document.createElement('div');
    sub.className = 'ornn-chart-sub';
    sub.textContent = isMoat
      ? `Closed vs. Open frontier price multiple (5D median) · as of ${otpi.data.asOf || 'latest'}${otpi.data.stale ? ' (cached)' : ''}`
      : `Inference output pricing ($/Mtok, ${otpi.smoothed ? '5D median' : 'daily raw'}) · as of ${otpi.data.asOf || 'latest'}${otpi.data.stale ? ' (cached)' : ''}`;
    titleWrap.appendChild(title);
    titleWrap.appendChild(sub);

    const controls = document.createElement('div');
    controls.className = 'ornn-chart-controls';

    const rangeGroup = document.createElement('div');
    rangeGroup.className = 'ornn-seg-group';
    rangeGroup.setAttribute('role', 'group');
    rangeGroup.setAttribute('aria-label', 'OTPI date range');
    for (const [label, days] of [['1W', 7], ['1M', 30], ['3M', 90]]) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `ornn-seg-btn${otpi.range === days ? ' active' : ''}`;
      btn.textContent = label;
      btn.addEventListener('click', () => {
        otpi.range = days;
        renderOrnnOtpiWidget(monitor);
      });
      rangeGroup.appendChild(btn);
    }
    controls.appendChild(rangeGroup);

    const segGroup = document.createElement('div');
    segGroup.className = 'ornn-seg-group';
    segGroup.setAttribute('role', 'group');
    segGroup.setAttribute('aria-label', 'OTPI segment');
    for (const [label, segKey] of [['All', 'all'], ['Composites', 'composite'], ['Frontier Labs', 'lab'], ['Moat (×)', 'moat']]) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `ornn-seg-btn${otpi.segment === segKey ? ' active' : ''}`;
      btn.textContent = label;
      btn.addEventListener('click', () => {
        otpi.segment = segKey;
        renderOrnnOtpiWidget(monitor);
      });
      segGroup.appendChild(btn);
    }
    controls.appendChild(segGroup);

    if (!isMoat) {
      const scaleGroup = document.createElement('div');
      scaleGroup.className = 'ornn-seg-group';
      scaleGroup.setAttribute('role', 'group');
      scaleGroup.setAttribute('aria-label', 'OTPI Y-axis scale');
      for (const [label, scKey] of [['Log', 'log'], ['Linear', 'linear']]) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `ornn-seg-btn${otpi.scale === scKey ? ' active' : ''}`;
        btn.textContent = label;
        btn.addEventListener('click', () => {
          otpi.scale = scKey;
          renderOrnnOtpiWidget(monitor);
        });
        scaleGroup.appendChild(btn);
      }
      controls.appendChild(scaleGroup);

      const lbl = document.createElement('label');
      lbl.className = 'ornn-check-toggle';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = otpi.smoothed;
      cb.addEventListener('change', () => {
        otpi.smoothed = cb.checked;
        renderOrnnOtpiWidget(monitor);
      });
      const span = document.createElement('span');
      span.textContent = '5D Med';
      lbl.appendChild(cb);
      lbl.appendChild(span);
      controls.appendChild(lbl);
    }

    head.appendChild(titleWrap);
    head.appendChild(controls);
    host.appendChild(head);

    // SVG plot
    const svgWrap = document.createElement('div');
    svgWrap.className = 'ornn-svg-wrap';
    host.appendChild(svgWrap);

    const SVG_NS = 'http://www.w3.org/2000/svg';
    const svgEl = (tag, attrs = {}) => {
      const node = document.createElementNS(SVG_NS, tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
      return node;
    };

    const W = 760;
    const H = 275;
    const PL = 56;
    const PR = 24;
    const PT = 14;
    const PB = 32;
    const PW = W - PL - PR;
    const PH = H - PT - PB;
    const count = otpi.range === 7 ? 8 : otpi.range === 30 ? 31 : 90;

    const plotSeries = isMoat
      ? (Array.isArray(moatData.pts) && moatData.pts.length
          ? [{ key: 'Closed / Open Moat', color: '#fbbf24', pts: moatData.pts }]
          : [])
      : visibleSeries.map((s) => ({
          key: s.key,
          color: s.color,
          pts: (otpi.smoothed ? s.medPts : s.rawPts) || [],
        }));

    if (!plotSeries.length) {
      const empty = document.createElement('div');
      empty.className = 'ornn-empty-msg';
      empty.textContent = isMoat ? 'Closed/Open moat ratio unavailable.' : 'Click a series below to show it.';
      svgWrap.appendChild(empty);
    } else {
      const slicedMaps = new Map();
      const dateSet = new Set();
      let rawMax = 0;
      let rawMin = Infinity;

      for (const s of plotSeries) {
        const arr = (s.pts || []).slice(-count);
        const byDate = new Map();
        for (const [ds, val] of arr) {
          if (val == null || !Number.isFinite(val) || val <= 0) continue;
          byDate.set(ds, val);
          dateSet.add(ds);
          if (val > rawMax) rawMax = val;
          if (val < rawMin) rawMin = val;
        }
        slicedMaps.set(s.key, byDate);
      }

      const dates = [...dateSet].sort().slice(-count);
      const n = dates.length;
      if (rawMax <= 0) rawMax = isMoat ? 20 : 1;
      if (!Number.isFinite(rawMin) || rawMin <= 0) rawMin = isMoat ? 0 : 0.01;

      const useLog = !isMoat && otpi.scale === 'log';
      let yTicks = [];
      let yPos;

      if (useLog) {
        const logMin = Math.log10(rawMin * 0.85);
        const logMax = Math.log10(rawMax * 1.15);
        const span = Math.max(0.2, logMax - logMin);
        yPos = (v) => PT + PH - ((Math.log10(Math.max(v, 1e-6)) - logMin) / span) * PH;
        const candidates = [0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0];
        yTicks = candidates.filter((t) => Math.log10(t) >= logMin && Math.log10(t) <= logMax);
        if (yTicks.length < 2) {
          yTicks = [rawMin, Math.sqrt(rawMin * rawMax), rawMax];
        }
      } else {
        const yMin = isMoat ? 0 : Math.max(0, rawMin * 0.85);
        const yMax = Math.max(yMin + (isMoat ? 4 : 0.02), rawMax * 1.1);
        yPos = (v) => PT + PH - ((v - yMin) / (yMax - yMin)) * PH;
        const steps = 4;
        yTicks = Array.from({ length: steps + 1 }, (_, i) => yMin + ((yMax - yMin) * i) / steps);
      }

      const xPos = (i) => PL + (n <= 1 ? PW / 2 : (i / (n - 1)) * PW);

      const svg = svgEl('svg', {
        class: 'ornn-svg',
        viewBox: `0 0 ${W} ${H}`,
        role: 'img',
        'aria-label': isMoat
          ? 'Interactive Ornn OTPI Closed/Open frontier moat trend chart'
          : 'Interactive Ornn OTPI inference token pricing trend chart',
      });

      yTicks.forEach((val, idx) => {
        const y = yPos(val);
        svg.appendChild(svgEl('line', {
          x1: PL,
          y1: y.toFixed(1),
          x2: PL + PW,
          y2: y.toFixed(1),
          stroke: idx === 0 ? '#334155' : '#1e293b',
          'stroke-width': idx === 0 ? '1.2' : '1',
          ...(idx === 0 ? {} : { 'stroke-dasharray': '3,4' }),
        }));
        const lbl = svgEl('text', {
          x: PL - 8,
          y: (y + 4).toFixed(1),
          fill: isMoat ? '#fbbf24' : '#94a3b8',
          'font-size': '11',
          'text-anchor': 'end',
        });
        lbl.textContent = isMoat
          ? `${val.toFixed(0)}×`
          : `$${val < 0.05 && val > 0 ? val.toFixed(3) : val.toFixed(2)}`;
        svg.appendChild(lbl);
      });

      const tickCount = Math.min(5, n);
      const tickIdxs = [...new Set(Array.from({ length: tickCount }, (_, i) =>
        Math.round((i * (n - 1)) / Math.max(tickCount - 1, 1))
      ))];
      for (const idx of tickIdxs) {
        const x = xPos(idx);
        svg.appendChild(svgEl('line', {
          x1: x.toFixed(1),
          y1: PT + PH,
          x2: x.toFixed(1),
          y2: PT + PH + 5,
          stroke: '#475569',
          'stroke-width': '1',
        }));
        const t = svgEl('text', {
          x: x.toFixed(1),
          y: PT + PH + 19,
          fill: '#94a3b8',
          'font-size': '11',
          'text-anchor': idx === 0 ? 'start' : idx === n - 1 ? 'end' : 'middle',
        });
        t.textContent = fmtOrnnShortDate(dates[idx]);
        svg.appendChild(t);
      }

      for (const s of plotSeries) {
        const byDate = slicedMaps.get(s.key);
        const coords = [];
        let lastCoord = null;
        for (let i = 0; i < n; i++) {
          const val = byDate.get(dates[i]);
          if (val != null) {
            const c = [xPos(i), yPos(val)];
            coords.push(`${c[0].toFixed(1)},${c[1].toFixed(1)}`);
            lastCoord = c;
          }
        }
        if (coords.length >= 2) {
          svg.appendChild(svgEl('polyline', {
            fill: 'none',
            stroke: s.color,
            'stroke-width': '2.3',
            'stroke-linejoin': 'round',
            'stroke-linecap': 'round',
            points: coords.join(' '),
            ...(isMoat ? { 'stroke-dasharray': '5,3' } : {}),
          }));
        }
        if (lastCoord) {
          svg.appendChild(svgEl('circle', {
            cx: lastCoord[0].toFixed(1),
            cy: lastCoord[1].toFixed(1),
            r: '3.8',
            fill: s.color,
            stroke: '#0f172a',
            'stroke-width': '1.2',
          }));
        }
      }

      const cross = svgEl('line', {
        x1: PL,
        y1: PT,
        x2: PL,
        y2: PT + PH,
        stroke: '#64748b',
        'stroke-width': '1',
        'stroke-dasharray': '2,3',
        visibility: 'hidden',
      });
      svg.appendChild(cross);
      const hit = svgEl('rect', {
        x: PL,
        y: PT,
        width: PW,
        height: PH,
        fill: 'transparent',
        style: 'cursor:crosshair',
      });
      svg.appendChild(hit);

      const tooltip = document.createElement('div');
      tooltip.className = 'ornn-tooltip hidden';

      const showAt = (clientX) => {
        if (n < 1) return;
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const relX = ((clientX - rect.left) / rect.width) * W;
        const frac = Math.max(0, Math.min(1, (relX - PL) / PW));
        const idx = Math.round(frac * (n - 1));
        const cx = xPos(idx);
        cross.setAttribute('x1', cx.toFixed(1));
        cross.setAttribute('x2', cx.toFixed(1));
        cross.setAttribute('visibility', 'visible');

        const ds = dates[idx];
        let rowsHtml = `<div class="ornn-tooltip-date">${escapeHtml(ds)}</div>`;
        for (const s of plotSeries) {
          const val = slicedMaps.get(s.key)?.get(ds);
          if (val == null) continue;
          const valTxt = isMoat ? `${val.toFixed(1)}×` : `${fmtOtpiPrice(val)}/Mtok`;
          rowsHtml += `<div class="ornn-tooltip-row"><span class="ornn-tooltip-label"><span class="ornn-swatch" style="background:${escapeHtml(s.color)}"></span>${escapeHtml(s.key)}</span><span class="ornn-tooltip-val">${valTxt}</span></div>`;
        }
        tooltip.innerHTML = rowsHtml;
        tooltip.classList.remove('hidden');

        const wrapW = svgWrap.clientWidth || rect.width;
        const pxLeft = (cx / W) * wrapW;
        if (pxLeft > wrapW * 0.56) {
          tooltip.style.left = 'auto';
          tooltip.style.right = `${Math.max(wrapW - pxLeft + 10, 4)}px`;
        } else {
          tooltip.style.right = 'auto';
          tooltip.style.left = `${Math.min(pxLeft + 10, Math.max(wrapW - 210, 4))}px`;
        }
      };

      const hideTip = () => {
        cross.setAttribute('visibility', 'hidden');
        tooltip.classList.add('hidden');
      };

      hit.addEventListener('pointermove', (e) => showAt(e.clientX));
      hit.addEventListener('pointerdown', (e) => showAt(e.clientX));
      hit.addEventListener('pointerleave', hideTip);

      svgWrap.appendChild(svg);
      svgWrap.appendChild(tooltip);
    }

    // Legend / Summary strip
    const legend = document.createElement('div');
    legend.className = 'ornn-legend-grid';
    if (isMoat) {
      const closedS = otpi.data.series.find((s) => s.id === 'closed');
      const openS = otpi.data.series.find((s) => s.id === 'open');
      const card1 = document.createElement('div');
      card1.className = 'ornn-legend-item';
      card1.innerHTML = `
        <div class="ornn-legend-top">
          <span class="ornn-legend-name"><span class="ornn-swatch" style="background:#fbbf24"></span>Closed / Open Moat</span>
          <span class="ornn-price">${moatData.latest != null ? `${Number(moatData.latest).toFixed(1)}×` : '—'}</span>
        </div>
        <div class="ornn-deltas">
          1M ago ${moatData.d30Ago != null ? `${Number(moatData.d30Ago).toFixed(1)}×` : '—'} ·
          3M ago ${moatData.d90Ago != null ? `${Number(moatData.d90Ago).toFixed(1)}×` : '—'}
        </div>
      `;
      legend.appendChild(card1);
      if (closedS && openS) {
        const card2 = document.createElement('div');
        card2.className = 'ornn-legend-item';
        card2.innerHTML = `
          <div class="ornn-legend-top">
            <span class="ornn-legend-name">5D Med Composites</span>
            <span class="ornn-price">${fmtOtpiPrice(closedS.med5d)} / ${fmtOtpiPrice(openS.med5d)}</span>
          </div>
          <div class="ornn-deltas">
            Closed 1M <span class="${otpiDeltaClass(closedS.d30)}">${fmtOrnnPct(closedS.d30)}</span> ·
            Open 1M <span class="${otpiDeltaClass(openS.d30)}">${fmtOrnnPct(openS.d30)}</span>
          </div>
        `;
        legend.appendChild(card2);
      }
    } else {
      for (const s of segSeries) {
        const hidden = otpi.hiddenKeys.has(s.key);
        const item = document.createElement('button');
        item.type = 'button';
        item.className = `ornn-legend-item${hidden ? ' is-hidden' : ''}`;
        item.setAttribute('aria-pressed', String(!hidden));
        item.addEventListener('click', () => {
          if (otpi.hiddenKeys.has(s.key)) {
            otpi.hiddenKeys.delete(s.key);
          } else {
            otpi.hiddenKeys.add(s.key);
          }
          renderOrnnOtpiWidget(monitor);
        });
        const shownPrice = otpi.smoothed ? s.med5d : s.latest;
        item.innerHTML = `
          <div class="ornn-legend-top">
            <span class="ornn-legend-name"><span class="ornn-swatch" style="background:${escapeHtml(s.color)}"></span>${escapeHtml(s.key)}</span>
            <span class="ornn-price">${fmtOtpiPrice(shownPrice)}</span>
          </div>
          <div class="ornn-deltas">
            1W <span class="${otpiDeltaClass(s.d7)}">${fmtOrnnPct(s.d7)}</span> ·
            1M <span class="${otpiDeltaClass(s.d30)}">${fmtOrnnPct(s.d30)}</span> ·
            3M <span class="${otpiDeltaClass(s.d90)}">${fmtOrnnPct(s.d90)}</span>
          </div>
        `;
        legend.appendChild(item);
      }
    }
    host.appendChild(legend);
  }

  function renderMonitorDetail() {
    const el = document.getElementById('monitorDetail');
    const m = state.monitors.find((x) => x.id === state.selectedMonitorId) || state.monitors[0];
    if (!m) {
      el.innerHTML = '<p class="muted">No monitors loaded yet.</p>';
      return;
    }

    const ornnSlot = m.id === 'gpu-rent'
      ? '<div id="ornnOcpiWidget" class="ornn-chart-panel"></div><div id="ornnOtpiWidget" class="ornn-chart-panel"></div>'
      : '';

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
        ${ornnSlot}
        ${chartBanner}
        ${m.error ? `<p class="neg">Error loading briefing: ${escapeHtml(m.error)}</p>` : renderMarkdown(m.markdown)}
      </div>
    `;

    if (m.id === 'gpu-rent') {
      renderOrnnOcpiWidget(m);
      renderOrnnOtpiWidget(m);
      if (state.ornnOcpi.status === 'idle') {
        fetchOrnnOcpiTrend(false);
      }
      if (state.ornnOtpi.status === 'idle') {
        fetchOrnnOtpiTrend(false);
      }
    }
  }

  async function fetchMonitors(force = false) {
    const btn = document.getElementById('refreshBtn');
    const meta = document.getElementById('monitorsMeta');
    const badge = document.getElementById('monitorCountBadge');
    btn.disabled = true;
    btn.textContent = '↻ Loading...';
    if (force && (state.selectedMonitorId === 'gpu-rent' || state.ornnOcpi.status === 'ready')) {
      fetchOrnnOcpiTrend(true);
    }
    if (force && (state.selectedMonitorId === 'gpu-rent' || state.ornnOtpi.status === 'ready')) {
      fetchOrnnOtpiTrend(true);
    }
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
        : `Saved to watchlist (manual trigger note: ${data.triggerWarning || 'runs at 06:20 HKT'}).`;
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
