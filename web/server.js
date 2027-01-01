'use strict';

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const PORT = Number(process.env.PORT || 8080);
const HOST = process.env.K_SERVICE ? '0.0.0.0' : '127.0.0.1';
const GITHUB_REPO = process.env.GITHUB_REPO || 'NELP00/daily-market-monitors';
const WATCHLIST_PATH = 'data/watchlist.json';
const WORKFLOW_FILE = 'stocks-daily-monitor.yml';
const CACHE_TTL_MS = 5 * 60 * 1000; // 5 minutes
const UNAUTH_REFRESH_COOLDOWN_MS = 60 * 1000; // 60s cooldown for unauthenticated ?refresh=1
const SEC_TICKERS_TTL_MS = 24 * 60 * 60 * 1000; // 24 hours
const MAX_WATCHLIST_SIZE = 25;

const REPO_OWNER = GITHUB_REPO.split('/')[0];
const AUTHORIZED_USERS = new Set(
  (process.env.AUTHORIZED_GITHUB_USERS || REPO_OWNER)
    .split(',')
    .map((u) => u.trim().toLowerCase())
    .filter(Boolean)
);
const TRUSTED_ISSUE_AUTHORS = new Set(['github-actions[bot]', REPO_OWNER]);
const TRUSTED_COMMENT_AUTHORS = new Set(['github-actions[bot]']);
const authCache = new Map(); // sha256(token) -> { login, expiresAt }

const SECURITY_HEADERS = {
  'Content-Security-Policy':
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'no-referrer',
  'Permissions-Policy': 'geolocation=(), microphone=(), camera=()',
};

const MACRO_MONITORS = [
  {
    id: 'gpu-rent',
    label: 'GPU Rent',
    subtitle: 'Cloud GPU Pricing',
    category: 'macro',
    scheduleHkt: '06:20 HKT',
    issueTitle: 'GPU Rental Pricing Daily Monitor',
    fallbackIssueNumber: 7,
  },
  {
    id: 'fedwatch',
    label: 'FedWatch',
    subtitle: 'FOMC & US Rates',
    category: 'macro',
    scheduleHkt: '06:20 HKT',
    issueTitle: 'FedWatch & US Rates Daily Monitor',
    fallbackIssueNumber: 6,
  },
  {
    id: 'ai-credit',
    label: 'AI Credit',
    subtitle: 'CDS & Bond Spreads',
    category: 'macro',
    scheduleHkt: '06:20 HKT',
    issueTitle: 'AI Credit Stress Daily Monitor',
    fallbackIssueNumber: 8,
  },
  {
    id: 'positioning',
    label: 'Positioning',
    subtitle: 'CTAs, Vol-Ctrl & COT',
    category: 'macro',
    scheduleHkt: '06:20 HKT',
    issueTitle: 'Systematic Flows & Positioning Daily Monitor',
    fallbackIssueNumber: 9,
  },
  {
    id: 'cybersecurity',
    label: 'Cybersecurity',
    subtitle: 'ETFs, Comps & CISA KEV',
    category: 'macro',
    scheduleHkt: '06:20 HKT',
    issueTitle: 'Cybersecurity Theme Daily Monitor',
    fallbackIssueNumber: 10,
  },
];

const DEFAULT_WATCHLIST = [
  { ticker: 'NBIS', companyName: 'Nebius Group', cik: '0001513845' },
  { ticker: 'EROC', companyName: 'ERock, Inc.', cik: '0002110029' },
  { ticker: 'BE', companyName: 'Bloom Energy', cik: '0001664703' },
  { ticker: 'RKT', companyName: 'Rocket Companies', cik: '0001805284' },
  { ticker: 'NVDA', companyName: 'NVIDIA Corporation', cik: '0001045810' },
  { ticker: 'AVGO', companyName: 'Broadcom Inc.', cik: '0001730168' },
];

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png',
  '.json': 'application/json; charset=utf-8',
  '.ico': 'image/x-icon',
};

let monitorsCache = { fetchedAt: 0, payload: null };
let svgCache = { fetchedAt: 0, body: null };
let gpuOtpiSvgCache = { fetchedAt: 0, body: null };
let aiCreditSvgCache = { fetchedAt: 0, body: null };
let positioningSvgCache = { fetchedAt: 0, body: null };
let fedwatchSvgCache = { fetchedAt: 0, body: null };
let cybersecuritySvgCache = { fetchedAt: 0, body: null };
let secTickersCache = { fetchedAt: 0, map: new Map() };
const csvCache = new Map(); // filename -> { fetchedAt, body }
let metadataTokenCache = { token: '', expiresAt: 0 };

const CSV_FILE_RE = /^[a-z0-9][a-z0-9-]{0,60}\.csv$/;
const SVG_FILE_RE = /^[a-z0-9][a-z0-9-]{0,60}\.svg$/;
const REPORT_ID_RE = /^[a-z0-9][a-z0-9-]{0,30}$/;
const MAX_INGEST_BYTES = 4 * 1024 * 1024; // 4 MiB
const MAX_DOC_CONTENT_BYTES = 900 * 1024; // stay safely under Firestore 1 MiB doc limit

const ORNN_API_BASE = 'https://api.ornnai.com';
const ORNN_OCPI_TTL_MS = 15 * 60 * 1000; // 15 min (Ornn OCPI settles once daily)
const ORNN_OCPI_GPUS = [
  { key: 'B300', apiName: 'B300', color: '#a78bfa', core: true },
  { key: 'B200', apiName: 'B200', color: '#38bdf8', core: true },
  { key: 'H200 SXM', apiName: 'H200', color: '#34d399', core: true },
  { key: 'H100 SXM', apiName: 'H100 SXM', color: '#fbbf24', core: true },
  { key: 'RTX PRO 6000 WS', apiName: 'RTX PRO 6000 WS', color: '#fb7185', core: false },
  { key: 'A100 SXM4', apiName: 'A100 SXM4', color: '#94a3b8', core: false },
];
let ornnOcpiCache = { fetchedAt: 0, payload: null };
let ornnOcpiInflight = null;

const ORNN_OTPI_CLASSES = [
  { id: 'closed', key: 'Closed Composite', group: 'composite', weightClass: 'closed', color: '#a78bfa' },
  { id: 'open', key: 'Open Composite', group: 'composite', weightClass: 'open', color: '#22d3ee' },
];
const ORNN_OTPI_LABS = [
  { id: 'anthropic', key: 'Anthropic', group: 'lab', weightClass: 'closed', color: '#fb923c' },
  { id: 'google', key: 'Google', group: 'lab', weightClass: 'closed', color: '#38bdf8' },
  { id: 'openai', key: 'OpenAI', group: 'lab', weightClass: 'closed', color: '#34d399' },
  { id: 'deepseek', key: 'DeepSeek', group: 'lab', weightClass: 'open', color: '#f472b6' },
];
let ornnOtpiCache = { fetchedAt: 0, payload: null };
let ornnOtpiInflight = null;

function githubHeaders(token = '') {
  const headers = {
    'User-Agent': 'ibkr-portfolio-analyzer-web/1.0',
    Accept: 'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28',
  };
  const authToken = token || process.env.GITHUB_TOKEN || '';
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  return headers;
}

async function fetchJson(url, token = '') {
  const res = await fetch(url, { headers: githubHeaders(token) });
  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    const err = new Error(`GitHub API HTTP ${res.status}${errText ? `: ${errText.slice(0, 160)}` : ''}`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

function isGitHubHost(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    return (
      parsed.protocol === 'https:' &&
      (parsed.hostname === 'raw.githubusercontent.com' || parsed.hostname === 'api.github.com')
    );
  } catch {
    return false;
  }
}

function githubRawHeaders(rawUrl, token = '') {
  const headers = { 'User-Agent': 'ibkr-portfolio-analyzer-web/1.0' };
  const authToken = (token || process.env.GITHUB_TOKEN || '').trim();
  if (authToken && isGitHubHost(rawUrl)) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  return headers;
}

function safeEqualString(a, b) {
  const hashA = crypto.createHash('sha256').update(String(a)).digest();
  const hashB = crypto.createHash('sha256').update(String(b)).digest();
  return crypto.timingSafeEqual(hashA, hashB);
}

function isDashboardAuthorized(authHeader) {
  const expectedPass = String(process.env.DASHBOARD_AUTH_PASS || '').trim();
  if (!expectedPass) return true;
  const expectedUser = String(process.env.DASHBOARD_AUTH_USER || 'admin').trim();
  if (typeof authHeader !== 'string' || !authHeader.startsWith('Basic ')) return false;
  const encoded = authHeader.slice(6).trim();
  if (!encoded) return false;
  const decoded = Buffer.from(encoded, 'base64').toString('utf8');
  const sep = decoded.indexOf(':');
  if (sep < 0) return false;
  const user = decoded.slice(0, sep);
  const pass = decoded.slice(sep + 1);
  // Evaluate both comparisons before combining to avoid short-circuit timing leaks.
  const userOk = safeEqualString(user, expectedUser);
  const passOk = safeEqualString(pass, expectedPass);
  return userOk && passOk;
}

async function fetchText(url, token = '') {
  const res = await fetch(url, { headers: githubRawHeaders(url, token) });
  if (!res.ok) {
    const err = new Error(`HTTP ${res.status} for ${url}`);
    err.status = res.status;
    throw err;
  }
  return res.text();
}

function useFirestore() {
  return String(process.env.DATA_STORE || '').trim().toLowerCase() === 'firestore';
}

function firestoreProject() {
  return String(process.env.GCP_PROJECT || process.env.GOOGLE_CLOUD_PROJECT || 'synthetic-ocean-r3zd3').trim();
}

function firestoreDatabase() {
  return String(process.env.FIRESTORE_DATABASE || 'ibkr-portfolio-db').trim();
}

function firestoreBaseUrl() {
  return `https://firestore.googleapis.com/v1/projects/${encodeURIComponent(
    firestoreProject()
  )}/databases/${encodeURIComponent(firestoreDatabase())}/documents`;
}

async function getFirestoreAccessToken() {
  const override = String(process.env.FIRESTORE_ACCESS_TOKEN || '').trim();
  if (override) return override;
  const now = Date.now();
  if (metadataTokenCache.token && now < metadataTokenCache.expiresAt) {
    return metadataTokenCache.token;
  }
  const res = await fetch(
    'http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token',
    { headers: { 'Metadata-Flavor': 'Google' } }
  );
  if (!res.ok) {
    const err = new Error(`Metadata token fetch failed (HTTP ${res.status})`);
    err.status = 502;
    throw err;
  }
  const data = await res.json();
  const tok = String(data.access_token || '').trim();
  const expiresIn = Math.max(Number(data.expires_in || 300) - 60, 30);
  if (!tok) {
    const err = new Error('Metadata server returned empty access_token');
    err.status = 502;
    throw err;
  }
  metadataTokenCache = { token: tok, expiresAt: now + expiresIn * 1000 };
  return tok;
}

function encodeFirestoreFields(obj) {
  const fields = {};
  for (const [k, v] of Object.entries(obj)) {
    fields[k] = { stringValue: String(v ?? '') };
  }
  return { fields };
}

function decodeFirestoreFields(doc) {
  const out = {};
  const fields = (doc && doc.fields) || {};
  for (const [k, v] of Object.entries(fields)) {
    if (v && typeof v.stringValue === 'string') out[k] = v.stringValue;
    else if (v && v.integerValue !== undefined) out[k] = String(v.integerValue);
    else if (v && v.doubleValue !== undefined) out[k] = String(v.doubleValue);
    else if (v && v.booleanValue !== undefined) out[k] = String(v.booleanValue);
  }
  return out;
}

async function firestoreGetDoc(collection, docId) {
  const tok = await getFirestoreAccessToken();
  const url = `${firestoreBaseUrl()}/${encodeURIComponent(collection)}/${encodeURIComponent(docId)}`;
  const res = await fetch(url, {
    headers: {
      Authorization: `Bearer ${tok}`,
      'X-Goog-User-Project': firestoreProject(),
    },
  });
  if (res.status === 404) return null;
  if (!res.ok) {
    const body = await res.text().catch(() => '');
    const err = new Error(`Firestore GET ${collection}/${docId} HTTP ${res.status}${body ? `: ${body.slice(0, 160)}` : ''}`);
    err.status = res.status;
    throw err;
  }
  return decodeFirestoreFields(await res.json());
}

async function firestoreSetDoc(collection, docId, fieldsObj) {
  const tok = await getFirestoreAccessToken();
  const url = `${firestoreBaseUrl()}/${encodeURIComponent(collection)}/${encodeURIComponent(docId)}`;
  const res = await fetch(url, {
    method: 'PATCH',
    headers: {
      Authorization: `Bearer ${tok}`,
      'X-Goog-User-Project': firestoreProject(),
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(encodeFirestoreFields(fieldsObj)),
  });
  if (!res.ok) {
    const body = await res.text().catch(() => '');
    const err = new Error(`Firestore PATCH ${collection}/${docId} HTTP ${res.status}${body ? `: ${body.slice(0, 160)}` : ''}`);
    err.status = res.status;
    throw err;
  }
  return decodeFirestoreFields(await res.json());
}

async function firestoreListCollection(collection, pageSize = 300) {
  const tok = await getFirestoreAccessToken();
  const docs = [];
  let pageToken = '';
  do {
    const params = new URLSearchParams({ pageSize: String(pageSize) });
    if (pageToken) params.set('pageToken', pageToken);
    const url = `${firestoreBaseUrl()}/${encodeURIComponent(collection)}?${params.toString()}`;
    const res = await fetch(url, {
      headers: {
        Authorization: `Bearer ${tok}`,
        'X-Goog-User-Project': firestoreProject(),
      },
    });
    if (res.status === 404) break;
    if (!res.ok) {
      const body = await res.text().catch(() => '');
      const err = new Error(`Firestore LIST ${collection} HTTP ${res.status}${body ? `: ${body.slice(0, 160)}` : ''}`);
      err.status = res.status;
      throw err;
    }
    const data = await res.json();
    const items = Array.isArray(data.documents) ? data.documents : [];
    for (const doc of items) {
      if (doc && typeof doc.name === 'string') {
        const parts = doc.name.split('/');
        const id = decodeURIComponent(parts[parts.length - 1] || '');
        docs.push({ id, fields: decodeFirestoreFields(doc) });
      }
    }
    pageToken = typeof data.nextPageToken === 'string' ? data.nextPageToken : '';
  } while (pageToken);
  return docs;
}

function isIngestAuthorized(authHeader) {
  const expected = String(process.env.MONITOR_INGEST_TOKEN || '').trim();
  if (!expected) return { configured: false, ok: false };
  if (typeof authHeader !== 'string' || !authHeader.startsWith('Bearer ')) {
    return { configured: true, ok: false };
  }
  const provided = authHeader.slice(7).trim();
  if (!provided) return { configured: true, ok: false };
  return { configured: true, ok: safeEqualString(provided, expected) };
}

function invalidateDataCaches() {
  monitorsCache = { fetchedAt: 0, payload: null };
  svgCache = { fetchedAt: 0, body: null };
  gpuOtpiSvgCache = { fetchedAt: 0, body: null };
  aiCreditSvgCache = { fetchedAt: 0, body: null };
  positioningSvgCache = { fetchedAt: 0, body: null };
  fedwatchSvgCache = { fetchedAt: 0, body: null };
  cybersecuritySvgCache = { fetchedAt: 0, body: null };
  csvCache.clear();
}

async function loadHistoryCsv(filename, forceRefresh = false, token = '') {
  if (!CSV_FILE_RE.test(filename)) {
    const err = new Error(`Unknown history CSV: ${filename}`);
    err.status = 404;
    throw err;
  }
  const now = Date.now();
  const cached = csvCache.get(filename);
  const canBypass =
    forceRefresh && (!cached || Boolean(token) || now - cached.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypass && cached && now - cached.fetchedAt < CACHE_TTL_MS) {
    return cached.body;
  }
  let body = '';
  if (useFirestore()) {
    const doc = await firestoreGetDoc('monitor_history_csv', filename);
    if (!doc) {
      const err = new Error(`CSV not found in Firestore: ${filename}`);
      err.status = 404;
      throw err;
    }
    body = doc.content || '';
  } else {
    const rawBase = `https://raw.githubusercontent.com/${GITHUB_REPO}/main`;
    body = await fetchText(`${rawBase}/data/${encodeURIComponent(filename)}${canBypass ? `?t=${now}` : ''}`);
  }
  csvCache.set(filename, { fetchedAt: now, body });
  return body;
}

async function readBodyJson(req, maxBytes = 64 * 1024) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > maxBytes) {
      const err = new Error('Request body too large');
      err.status = 413;
      throw err;
    }
    chunks.push(chunk);
  }
  const raw = Buffer.concat(chunks).toString('utf8').trim();
  return raw ? JSON.parse(raw) : {};
}

async function lookupSecTicker(ticker) {
  const now = Date.now();
  if (secTickersCache.map.size === 0 || now - secTickersCache.fetchedAt > SEC_TICKERS_TTL_MS) {
    try {
      const res = await fetch('https://www.sec.gov/files/company_tickers.json', {
        headers: {
          'User-Agent': 'IbkrPortfolioAnalyzer contact@ibkr-analyzer.local',
          Accept: 'application/json',
        },
      });
      if (res.ok) {
        const data = await res.json();
        const map = new Map();
        for (const entry of Object.values(data)) {
          if (entry && entry.ticker) {
            map.set(String(entry.ticker).toUpperCase(), {
              cik: String(entry.cik_str).padStart(10, '0'),
              companyName: String(entry.title || entry.ticker).trim(),
            });
          }
        }
        secTickersCache = { fetchedAt: now, map };
      }
    } catch (err) {
      console.error('[warn] SEC company_tickers lookup failed:', err.message);
    }
  }
  return secTickersCache.map.get(ticker.toUpperCase()) || null;
}

async function fetchWatchlistFromGitHub(token = '') {
  if (!token) {
    try {
      const raw = await fetchText(
        `https://raw.githubusercontent.com/${GITHUB_REPO}/main/${WATCHLIST_PATH}`
      );
      const list = JSON.parse(raw);
      return { watchlist: Array.isArray(list) ? list : DEFAULT_WATCHLIST, sha: null };
    } catch (err) {
      console.error('[warn] Raw watchlist.json fetch failed:', err.message);
      return { watchlist: DEFAULT_WATCHLIST, sha: null };
    }
  }
  const fileData = await fetchJson(
    `https://api.github.com/repos/${GITHUB_REPO}/contents/${WATCHLIST_PATH}`,
    token
  );
  const decoded = Buffer.from(fileData.content || '', 'base64').toString('utf8');
  const list = JSON.parse(decoded);
  return {
    watchlist: Array.isArray(list) ? list : DEFAULT_WATCHLIST,
    sha: fileData.sha || null,
  };
}

async function saveWatchlistToGitHub(watchlist, sha, commitMessage, token) {
  const contentB64 = Buffer.from(`${JSON.stringify(watchlist, null, 2)}\n`, 'utf8').toString('base64');
  const payload = {
    message: commitMessage,
    content: contentB64,
    branch: 'main',
  };
  if (sha) payload.sha = sha;

  const res = await fetch(
    `https://api.github.com/repos/${GITHUB_REPO}/contents/${WATCHLIST_PATH}`,
    {
      method: 'PUT',
      headers: {
        ...githubHeaders(token),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    }
  );
  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    const err = new Error(`Failed to update watchlist on GitHub (HTTP ${res.status}): ${errText.slice(0, 180)}`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

async function triggerStockWorkflow(ticker, token) {
  const res = await fetch(
    `https://api.github.com/repos/${GITHUB_REPO}/actions/workflows/${WORKFLOW_FILE}/dispatches`,
    {
      method: 'POST',
      headers: {
        ...githubHeaders(token),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        ref: 'main',
        inputs: { ticker: ticker || '' },
      }),
    }
  );
  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    const err = new Error(`Failed to trigger workflow (HTTP ${res.status}): ${errText.slice(0, 180)}`);
    err.status = res.status;
    throw err;
  }
  return true;
}

function extractSummaryMetrics(monitor, markdown) {
  const summary = {};
  if (!markdown) return summary;

  if (monitor.category === 'stock') {
    const priceMatch = markdown.match(
      /\|\s*\*\*Last Price\*\*\s*\|\s*\*\*\$([\d.,]+)\*\*(?:\s*\(\*\*([+-]?[\d.]+%)\*\*)?/
    );
    if (priceMatch) {
      summary.price = `$${priceMatch[1]}`;
      summary.changePct = priceMatch[2] || null;
    }
    const siMatch = markdown.match(/\|\s*\*\*Short Interest\*\*\s*\|\s*\*\*([\d.]+%)\*\*/);
    if (siMatch) summary.shortFloat = siMatch[1];

    const ivMatch = markdown.match(
      /30d IV\s+\*\*([\d.]+%)\*\*(?:\s*\(IV Rank\s+\*\*([\d.]+)\*\*\))?/
    );
    if (ivMatch) {
      summary.iv30d = ivMatch[1];
      summary.ivRank = ivMatch[2] || null;
    }

    const pcMatch = markdown.match(/Put\/Call Vol\s+\*\*([\d.]+)\*\*/);
    if (pcMatch) summary.pcVol = pcMatch[1];

    const sentMatch = markdown.match(/\|\s*\*\*Headline Sentiment\*\*\s*\|\s*\*\*([^*]+)\*\*/);
    if (sentMatch) summary.sentiment = sentMatch[1].trim();

    const targetMatch = markdown.match(/Mean Target\s+\*\*\$([\d.,]+)\*\*/);
    if (targetMatch) summary.target = `$${targetMatch[1]}`;

    const trendMatch = markdown.match(/\*\*Setup Trend:\s*`([^`]+)`\*\*/);
    if (trendMatch) summary.setupTrend = trendMatch[1].trim();

    const sizingMatch = markdown.match(/\*\*PM Sizing Directive:\s*`([^`]+)`\*\*/);
    if (sizingMatch) summary.sizingDirective = sizingMatch[1].trim();

    const stanceMatch = markdown.match(/\*\*Tauric Research Stance:\*\*[^`]*`([^`]+)`/);
    if (stanceMatch) summary.tauricStance = stanceMatch[1].trim();
  } else if (monitor.id === 'gpu-rent') {
    const b200 = markdown.match(/\|\s*\*\*B200\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/);
    const h200 = markdown.match(/\|\s*\*\*H200 SXM\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/);
    const h100 = markdown.match(/\|\s*\*\*H100 SXM\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/);
    if (b200) summary.b200 = `$${b200[1]}/hr`;
    if (h200) summary.h200 = `$${h200[1]}/hr`;
    if (h100) summary.h100 = `$${h100[1]}/hr`;
  } else if (monitor.id === 'fedwatch') {
    const regimeMatch = markdown.match(/\*\*Rates Regime:\s*`([^`]+)`\*\*/);
    if (regimeMatch) summary.regime = regimeMatch[1].trim();
    const nextRow = markdown.match(
      /\|\s*\*\*([A-Z][a-z]{2}\s+\d{4})\*\*\s*\|[^|]+\|[^|]+\|[^|]+\|[^|]+\|[^|]+\|\s*\*\*([^*]+)\*\*/
    );
    if (nextRow) {
      summary.nextMeeting = nextRow[1];
      summary.baseCase = nextRow[2].trim();
    }
    const y10 = markdown.match(/\|\s*\*\*10 Yr\*\*\s*\|\s*\*\*([\d.]+%)\*\*\s*\|\s*([^|]+)\|/);
    if (y10) {
      summary.us10y = y10[1];
      summary.us10yWow = y10[2].trim();
    }
    const real10 = markdown.match(/Real\s+\*\*([\d.]+%)\*\*/);
    if (real10) summary.real10y = real10[1].trim();
  } else if (monitor.id === 'ai-credit') {
    const regimeMatch = markdown.match(/\*\*Stress Regime:\s*`([^`]+)`\*\*/);
    if (regimeMatch) summary.regime = regimeMatch[1].trim();
    const orclMatch = markdown.match(
      /\|\s*\*\*Oracle\s*\(`ORCL`\)\*\*\s*\|\s*\*\*([\d.,]+\s*bp)\*\*\|?[^|]*\|[^|]*\|\s*\*\*([+-]?[\d.,]+\s*bp|—)\*\*/
    );
    if (orclMatch) {
      summary.orclCds = orclMatch[1].trim();
      summary.orclWow = orclMatch[2].trim();
    }
    const crwvMatch = markdown.match(
      /\|\s*\*\*CoreWeave\s*\(`CRWV`\)\*\*\s*\|\s*\*\*([\d.,]+\s*bp)\*\*\|?[^|]*\|[^|]*\|\s*\*\*([+-]?[\d.,]+\s*bp|—)\*\*/
    );
    if (crwvMatch) {
      summary.crwvCds = crwvMatch[1].trim();
      summary.crwvWow = crwvMatch[2].trim();
    }
    const scoreMatch = markdown.match(/\*\*Credit Scorecard:\s*`([+-]?\d+)`/);
    if (scoreMatch) summary.creditScore = scoreMatch[1].trim();
    const dirMatch = markdown.match(/PM Directive:\s*`([^`]+)`/);
    if (dirMatch) summary.deskDirective = dirMatch[1].trim();
    const fordPremMatch = markdown.match(/`ORCL\s*[−-]\s*Ford`\s*\*\*([+-]?[\d.,]+\s*bp)\*\*/);
    if (fordPremMatch) summary.orclFordPrem = fordPremMatch[1].trim();
    const crwvBondMatch = markdown.match(
      /\|\s*\*\*CoreWeave\*\*\s*\(`CRWV`\)\s*\|[^|]+\|[^|]+\|\s*([\d.]+)\s*\|/
    );
    if (crwvBondMatch) summary.crwvBondPx = crwvBondMatch[1].trim();
  } else if (monitor.id === 'positioning') {
    const regimeMatch = markdown.match(/\*\*Positioning Regime:\s*`([^`]+)`\*\*/);
    if (regimeMatch) summary.regime = regimeMatch[1].trim();
    const vixMatch = markdown.match(/VIX\s+\*\*([\d.]+)\*\*/);
    if (vixMatch) summary.vix = vixMatch[1].trim();
    const ratioMatch = markdown.match(/Ratio\s+\*\*([\d.]+)\*\*/);
    if (ratioMatch) summary.vixRatio = ratioMatch[1].trim();
    const skewMatch = markdown.match(/SKEW\s+\*\*([\d.]+)\*\*/);
    if (skewMatch) summary.skew = skewMatch[1].trim();
    const ctaMatch = markdown.match(/Composite Score\s+\*\*([+-]?\d+)\s*\/\s*100\*\*/);
    if (ctaMatch) summary.ctaScore = ctaMatch[1].trim();
    const corMatch = markdown.match(/COR1M\s+\*\*([\d.]+%)\*\*/);
    if (corMatch) summary.cor1m = corMatch[1].trim();
    const pmScoreMatch = markdown.match(/Scorecard\s+\*\*([+-]?\d+)\*\*/);
    if (pmScoreMatch) summary.pmScore = pmScoreMatch[1].trim();
  } else if (monitor.id === 'cybersecurity') {
    const regimeMatch = markdown.match(/\*\*Theme Regime:\s*`([^`]+)`\*\*/);
    if (regimeMatch) summary.regime = regimeMatch[1].trim();
    const cibrMatch = markdown.match(/`CIBR`\s+\*\*([+-]?[\d.]+%)\*\*\s+1M/);
    if (cibrMatch) summary.cibr1m = cibrMatch[1].trim();
    const vsIgvMatch = markdown.match(/vs\s+`IGV`\s+\*\*([+-]?[\d.]+%)\*\*\s+1M/);
    if (vsIgvMatch) summary.vsIgv1m = vsIgvMatch[1].trim();
    const kevMatch = markdown.match(/\*\*30D:\s*(\d+)\*\*/);
    if (kevMatch) summary.kev30d = kevMatch[1].trim();
    const psMatch = markdown.match(/Median P\/S\s+\*\*([\d.]+x)\*\*/);
    if (psMatch) summary.medPs = psMatch[1].trim();
    const pmCallMatch = markdown.match(/\*\*PM Sizing Call:\s*`([^`]+)`\*\*/);
    if (pmCallMatch) summary.pmCall = pmCallMatch[1].trim();
    const pmScoreMatch = markdown.match(/Scorecard\s+\*\*([+-]?\d+)\*\*/);
    if (pmScoreMatch) summary.pmScore = pmScoreMatch[1].trim();
  }
  return summary;
}

async function loadMonitorsData(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - monitorsCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (canBypassCache) {
    svgCache = { fetchedAt: 0, body: null };
    gpuOtpiSvgCache = { fetchedAt: 0, body: null };
    aiCreditSvgCache = { fetchedAt: 0, body: null };
    positioningSvgCache = { fetchedAt: 0, body: null };
    fedwatchSvgCache = { fetchedAt: 0, body: null };
    cybersecuritySvgCache = { fetchedAt: 0, body: null };
    ornnOcpiCache = { fetchedAt: 0, payload: null };
    ornnOtpiCache = { fetchedAt: 0, payload: null };
  }
  if (!canBypassCache && monitorsCache.payload && now - monitorsCache.fetchedAt < CACHE_TTL_MS) {
    return monitorsCache.payload;
  }

  const cacheBust = canBypassCache ? `?t=${now}` : '';
  const rawBase = `https://raw.githubusercontent.com/${GITHUB_REPO}/main`;

  const { watchlist } = await fetchWatchlistFromGitHub('');

  const stockMonitors = watchlist.map((item) => {
    const ticker = String(item.ticker || '').trim().toUpperCase();
    return {
      id: ticker.toLowerCase(),
      ticker,
      label: ticker,
      subtitle: item.companyName || ticker,
      cik: item.cik || '',
      category: 'stock',
      scheduleHkt: '06:20 HKT',
      issueTitle: `${ticker} Daily News & Catalyst Monitor`,
      fallbackIssueNumber: null,
    };
  });

  const allMonitors = [...stockMonitors, ...MACRO_MONITORS];

  let reportsIndex = {};
  let reportsIndexError = null;
  if (useFirestore()) {
    try {
      const idxDoc = await firestoreGetDoc('monitor_meta', 'reports_index');
      if (idxDoc && idxDoc.json) {
        const parsed = JSON.parse(idxDoc.json);
        if (parsed && typeof parsed === 'object') reportsIndex = parsed;
      }
    } catch (err) {
      reportsIndexError = err;
      console.error('[warn] Failed to load Firestore monitor_meta/reports_index:', err.message);
    }
  } else {
    try {
      const idxRaw = await fetchText(`${rawBase}/data/reports/index.json${cacheBust}`);
      const parsed = JSON.parse(idxRaw);
      if (parsed && typeof parsed === 'object') reportsIndex = parsed;
    } catch (err) {
      reportsIndexError = err;
      console.error('[warn] Failed to load data/reports/index.json:', err.message);
    }
  }

  const results = await Promise.all(
    allMonitors.map(async (m) => {
      const meta = reportsIndex[m.id] || {};
      const issueNumber = meta.issueNumber || m.fallbackIssueNumber || null;
      const issueUrl =
        meta.issueUrl ||
        (issueNumber
          ? `https://github.com/${GITHUB_REPO}/issues/${issueNumber}`
          : `https://github.com/${GITHUB_REPO}/issues`);

      if (useFirestore()) {
        try {
          const doc = await firestoreGetDoc('monitor_reports', m.id);
          if (!doc) {
            return {
              ...m,
              issueNumber,
              issueUrl,
              updatedAt: meta.updatedAt || null,
              markdown: '',
              historyCount: 0,
              summary: {},
              pendingFirstRun: !reportsIndexError,
              error: reportsIndexError ? reportsIndexError.message : null,
            };
          }
          const markdown = doc.markdown || '';
          return {
            ...m,
            issueNumber,
            issueUrl,
            updatedAt: doc.updatedAt || meta.updatedAt || null,
            markdown,
            historyCount: markdown ? 1 : 0,
            summary: extractSummaryMetrics(m, markdown),
            pendingFirstRun: !markdown,
            error: null,
          };
        } catch (err) {
          return {
            ...m,
            issueNumber,
            issueUrl,
            updatedAt: meta.updatedAt || null,
            markdown: '',
            historyCount: 0,
            summary: {},
            pendingFirstRun: false,
            error: err.message,
          };
        }
      }

      try {
        const mdUrl = `${rawBase}/data/reports/${encodeURIComponent(m.id)}.md${cacheBust}`;
        const res = await fetch(mdUrl, {
          headers: githubRawHeaders(mdUrl),
        });
        if (res.status === 404) {
          if (reportsIndexError && [401, 403, 404].includes(reportsIndexError.status)) {
            return {
              ...m,
              issueNumber,
              issueUrl,
              updatedAt: meta.updatedAt || null,
              markdown: '',
              historyCount: 0,
              summary: {},
              pendingFirstRun: false,
              error: `HTTP ${res.status} loading report (check GITHUB_TOKEN access for ${GITHUB_REPO})`,
            };
          }
          return {
            ...m,
            issueNumber,
            issueUrl,
            updatedAt: meta.updatedAt || null,
            markdown: '',
            historyCount: 0,
            summary: {},
            pendingFirstRun: true,
            error: null,
          };
        }
        if (!res.ok) {
          throw new Error(`HTTP ${res.status} loading report`);
        }
        const markdown = await res.text();
        return {
          ...m,
          issueNumber,
          issueUrl,
          updatedAt: meta.updatedAt || null,
          markdown,
          historyCount: markdown ? 1 : 0,
          summary: extractSummaryMetrics(m, markdown),
          pendingFirstRun: !markdown,
          error: null,
        };
      } catch (err) {
        return {
          ...m,
          issueNumber,
          issueUrl,
          updatedAt: meta.updatedAt || null,
          markdown: '',
          historyCount: 0,
          summary: {},
          pendingFirstRun: false,
          error: err.message,
        };
      }
    })
  );

  let gpuHistoryCsv = '';
  try {
    gpuHistoryCsv = await loadHistoryCsv('gpu-rent-history.csv', canBypassCache, token);
  } catch (err) {
    console.error('[warn] Failed to load GPU history CSV:', err.message);
  }

  let aiCreditHistoryCsv = '';
  try {
    aiCreditHistoryCsv = await loadHistoryCsv('ai-credit-history.csv', canBypassCache, token);
  } catch (err) {
    console.error('[warn] Failed to load AI credit history CSV:', err.message);
  }

  const payload = {
    repo: GITHUB_REPO,
    fetchedAt: new Date().toISOString(),
    watchlist,
    monitors: results,
    gpuHistoryCsv,
    aiCreditHistoryCsv,
  };

  monitorsCache = { fetchedAt: now, payload };
  return payload;
}

async function fetchSvgArtifact(filename) {
  if (useFirestore()) {
    const doc = await firestoreGetDoc('monitor_charts', filename);
    if (!doc || !doc.content) {
      const err = new Error(`Chart not found in Firestore: ${filename}`);
      err.status = 404;
      throw err;
    }
    return doc.content;
  }
  return fetchText(`https://raw.githubusercontent.com/${GITHUB_REPO}/main/data/${filename}`);
}

async function loadGpuSvg(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - svgCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && svgCache.body && now - svgCache.fetchedAt < CACHE_TTL_MS) {
    return svgCache.body;
  }
  // Referenced by verify_gates.py svg-chain check: data/gpu-rent-trend.svg
  const body = await fetchSvgArtifact('gpu-rent-trend.svg');
  svgCache = { fetchedAt: now, body };
  return body;
}

async function loadGpuOtpiSvg(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - gpuOtpiSvgCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && gpuOtpiSvgCache.body && now - gpuOtpiSvgCache.fetchedAt < CACHE_TTL_MS) {
    return gpuOtpiSvgCache.body;
  }
  // Referenced by verify_gates.py svg-chain check: data/gpu-rent-otpi-trend.svg
  const body = await fetchSvgArtifact('gpu-rent-otpi-trend.svg');
  gpuOtpiSvgCache = { fetchedAt: now, body };
  return body;
}

async function loadAiCreditSvg(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - aiCreditSvgCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && aiCreditSvgCache.body && now - aiCreditSvgCache.fetchedAt < CACHE_TTL_MS) {
    return aiCreditSvgCache.body;
  }
  // Referenced by verify_gates.py svg-chain check: data/ai-credit-trend.svg
  const body = await fetchSvgArtifact('ai-credit-trend.svg');
  aiCreditSvgCache = { fetchedAt: now, body };
  return body;
}

async function loadPositioningSvg(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - positioningSvgCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && positioningSvgCache.body && now - positioningSvgCache.fetchedAt < CACHE_TTL_MS) {
    return positioningSvgCache.body;
  }
  // Referenced by verify_gates.py svg-chain check: data/positioning-trend.svg
  const body = await fetchSvgArtifact('positioning-trend.svg');
  positioningSvgCache = { fetchedAt: now, body };
  return body;
}

async function loadFedwatchSvg(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - fedwatchSvgCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && fedwatchSvgCache.body && now - fedwatchSvgCache.fetchedAt < CACHE_TTL_MS) {
    return fedwatchSvgCache.body;
  }
  // Referenced by verify_gates.py svg-chain check: data/fedwatch-trend.svg
  const body = await fetchSvgArtifact('fedwatch-trend.svg');
  fedwatchSvgCache = { fetchedAt: now, body };
  return body;
}

async function loadCybersecuritySvg(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - cybersecuritySvgCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && cybersecuritySvgCache.body && now - cybersecuritySvgCache.fetchedAt < CACHE_TTL_MS) {
    return cybersecuritySvgCache.body;
  }
  // Referenced by verify_gates.py svg-chain check: data/cybersecurity-trend.svg
  const body = await fetchSvgArtifact('cybersecurity-trend.svg');
  cybersecuritySvgCache = { fetchedAt: now, body };
  return body;
}

function computeSeriesPctChg(pts, lookbackDays) {
  if (!Array.isArray(pts) || pts.length < 2) return null;
  const latVal = pts[pts.length - 1][1];
  if (!Number.isFinite(latVal) || latVal <= 0) return null;
  if (lookbackDays === 1) {
    const prev = pts[pts.length - 2][1];
    return Number.isFinite(prev) && prev > 0 ? Math.round(((latVal / prev) - 1) * 1000) / 10 : null;
  }
  const latMs = Date.parse(`${pts[pts.length - 1][0]}T00:00:00Z`);
  if (Number.isNaN(latMs)) return null;
  const minAge = lookbackDays <= 10 ? Math.max(lookbackDays - 2, 1) : Math.max(lookbackDays - 5, 1);
  const maxAge = lookbackDays <= 10 ? lookbackDays + 5 : lookbackDays + 15;
  let bestDiff = Infinity;
  let bestPrev = null;
  for (let i = 0; i < pts.length - 1; i++) {
    const [ds, val] = pts[i];
    if (!Number.isFinite(val) || val <= 0) continue;
    const dMs = Date.parse(`${ds}T00:00:00Z`);
    if (Number.isNaN(dMs)) continue;
    const ageDays = Math.round((latMs - dMs) / 86400000);
    if (ageDays >= minAge && ageDays <= maxAge) {
      const diff = Math.abs(ageDays - lookbackDays);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestPrev = val;
      }
    }
  }
  if (bestPrev === null || bestPrev <= 0) return null;
  return Math.round(((latVal / bestPrev) - 1) * 1000) / 10;
}

async function fetchOrnnJson(pathName) {
  const res = await fetch(`${ORNN_API_BASE}${pathName}`, {
    headers: { 'User-Agent': 'ibkr-portfolio-analyzer-web/1.0', Accept: 'application/json' },
    signal: AbortSignal.timeout(12000),
  });
  if (!res.ok) {
    throw new Error(`Ornn HTTP ${res.status} for ${pathName}`);
  }
  return res.json();
}

async function loadOrnnOcpiTrend(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - ornnOcpiCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && ornnOcpiCache.payload && now - ornnOcpiCache.fetchedAt < ORNN_OCPI_TTL_MS) {
    return ornnOcpiCache.payload;
  }
  if (ornnOcpiInflight) {
    return ornnOcpiInflight;
  }
  ornnOcpiInflight = (async () => {
    try {
      const dailyMap = new Map();
      try {
        const dailyJson = await fetchOrnnJson('/api/daily-index/all');
        for (const row of dailyJson?.data || []) {
          const name = String(row?.gpu_type || '').trim();
          const val = Number(row?.index_value);
          const ds = String(row?.date || dailyJson?.date || '').slice(0, 10);
          if (name && Number.isFinite(val) && val > 0) {
            dailyMap.set(name, { settle: Math.round(val * 100) / 100, date: ds });
          }
        }
      } catch (err) {
        console.error('[warn] Ornn daily index fetch failed:', err.message);
      }

      const series = [];
      let latestAsOf = '';
      // Sequential fetches keep anonymous requests polite to Ornn's 60 req/min/IP limit.
      for (const g of ORNN_OCPI_GPUS) {
        try {
          const histJson = await fetchOrnnJson(
            `/api/gpu/${encodeURIComponent(g.apiName)}/index-history`
          );
          const byDate = new Map();
          for (const entry of histJson?.data || []) {
            const ds = String(entry?.timestamp || '').slice(0, 10);
            const val = Number(entry?.index_value);
            if (/^\d{4}-\d{2}-\d{2}$/.test(ds) && Number.isFinite(val) && val > 0) {
              byDate.set(ds, Math.round(val * 100) / 100);
            }
          }
          const pts = [...byDate.entries()].sort((a, b) => a[0].localeCompare(b[0]));
          if (pts.length < 2) continue;
          const dailyInfo = dailyMap.get(g.apiName);
          const lastDate = pts[pts.length - 1][0];
          if (lastDate > latestAsOf) latestAsOf = lastDate;
          if (dailyInfo?.date && dailyInfo.date > latestAsOf) latestAsOf = dailyInfo.date;
          series.push({
            key: g.key,
            color: g.color,
            core: g.core,
            settle: dailyInfo ? dailyInfo.settle : pts[pts.length - 1][1],
            d1: computeSeriesPctChg(pts, 1),
            d7: computeSeriesPctChg(pts, 7),
            d30: computeSeriesPctChg(pts, 30),
            d90: computeSeriesPctChg(pts, 90),
            pts,
          });
        } catch (err) {
          console.error(`[warn] Ornn OCPI history failed for ${g.key}:`, err.message);
        }
      }

      if (series.length === 0) {
        throw new Error('No Ornn OCPI history available');
      }

      const payload = {
        asOf: latestAsOf,
        fetchedAt: new Date(now).toISOString(),
        series,
      };
      ornnOcpiCache = { fetchedAt: now, payload };
      return payload;
    } catch (err) {
      if (ornnOcpiCache.payload) {
        console.error('[warn] Serving stale Ornn OCPI cache after error:', err.message);
        return { ...ornnOcpiCache.payload, stale: true };
      }
      throw err;
    } finally {
      ornnOcpiInflight = null;
    }
  })();
  return ornnOcpiInflight;
}

function computeMedian(values) {
  const arr = values.filter((v) => Number.isFinite(v)).sort((a, b) => a - b);
  if (!arr.length) return null;
  const mid = Math.floor(arr.length / 2);
  return arr.length % 2 === 1 ? arr[mid] : (arr[mid - 1] + arr[mid]) / 2;
}

function computeRollingMedianPts(pts, windowSize = 5) {
  const out = [];
  for (let i = 0; i < pts.length; i++) {
    const start = Math.max(0, i - windowSize + 1);
    const med = computeMedian(pts.slice(start, i + 1).map((p) => p[1]));
    if (med !== null && med > 0) {
      out.push([pts[i][0], Math.round(med * 10000) / 10000]);
    }
  }
  return out;
}

function computeSmoothedPctChg(pts, targetDays, windowSize = 5) {
  if (!Array.isArray(pts) || pts.length < 2) return null;
  const latMs = Date.parse(`${pts[pts.length - 1][0]}T00:00:00Z`);
  if (Number.isNaN(latMs)) return null;
  const minAge = targetDays <= 10 ? Math.max(targetDays - 2, 1) : Math.max(targetDays - 5, 1);
  const maxAge = targetDays <= 10 ? targetDays + 5 : targetDays + 15;
  let bestDiff = Infinity;
  let bestIdx = -1;
  for (let i = 0; i < pts.length - 1; i++) {
    const dMs = Date.parse(`${pts[i][0]}T00:00:00Z`);
    if (Number.isNaN(dMs)) continue;
    const ageDays = Math.round((latMs - dMs) / 86400000);
    if (ageDays >= minAge && ageDays <= maxAge) {
      const diff = Math.abs(ageDays - targetDays);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestIdx = i;
      }
    }
  }
  if (bestIdx < 0) return null;
  if (pts.length >= windowSize * 2) {
    const curMed = computeMedian(pts.slice(-windowSize).map((p) => p[1]));
    const prevStart = bestIdx >= windowSize - 1 ? bestIdx - windowSize + 1 : 0;
    const prevEnd = bestIdx >= windowSize - 1 ? bestIdx + 1 : Math.min(pts.length, windowSize);
    const prevMed = computeMedian(pts.slice(prevStart, prevEnd).map((p) => p[1]));
    if (curMed === null || prevMed === null || prevMed <= 0) return null;
    return Math.round(((curMed / prevMed) - 1) * 1000) / 10;
  }
  const prevV = pts[bestIdx][1];
  const curV = pts[pts.length - 1][1];
  if (!Number.isFinite(prevV) || prevV <= 0 || !Number.isFinite(curV)) return null;
  return Math.round(((curV / prevV) - 1) * 1000) / 10;
}

function summarizeOtpiSeries(meta, byDateMap) {
  const rawPts = [...byDateMap.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([ds, v]) => [ds, Math.round(v * 10000) / 10000]);
  if (rawPts.length < 2) return null;
  const medPts = computeRollingMedianPts(rawPts, 5);
  const lastDate = rawPts[rawPts.length - 1][0];
  return {
    id: meta.id,
    key: meta.key,
    group: meta.group,
    weightClass: meta.weightClass,
    color: meta.color,
    lastDate,
    latest: rawPts[rawPts.length - 1][1],
    med5d: medPts.length ? medPts[medPts.length - 1][1] : rawPts[rawPts.length - 1][1],
    d7: computeSmoothedPctChg(rawPts, 7, 5),
    d30: computeSmoothedPctChg(rawPts, 30, 5),
    d90: computeSmoothedPctChg(rawPts, 90, 5),
    rawPts,
    medPts,
  };
}

function pickNearestRatio(pts, targetDays) {
  if (!pts.length) return null;
  const latMs = Date.parse(`${pts[pts.length - 1][0]}T00:00:00Z`);
  if (Number.isNaN(latMs)) return null;
  const minAge = Math.max(targetDays - 5, 1);
  const maxAge = targetDays + 15;
  let bestDiff = Infinity;
  let bestVal = null;
  for (let i = 0; i < pts.length - 1; i++) {
    const dMs = Date.parse(`${pts[i][0]}T00:00:00Z`);
    if (Number.isNaN(dMs)) continue;
    const ageDays = Math.round((latMs - dMs) / 86400000);
    if (ageDays >= minAge && ageDays <= maxAge) {
      const diff = Math.abs(ageDays - targetDays);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestVal = pts[i][1];
      }
    }
  }
  return bestVal;
}

async function loadOrnnOtpiTrend(forceRefresh = false, token = '') {
  const now = Date.now();
  const canBypassCache =
    forceRefresh && (Boolean(token) || now - ornnOtpiCache.fetchedAt >= UNAUTH_REFRESH_COOLDOWN_MS);
  if (!canBypassCache && ornnOtpiCache.payload && now - ornnOtpiCache.fetchedAt < ORNN_OCPI_TTL_MS) {
    return ornnOtpiCache.payload;
  }
  if (ornnOtpiInflight) {
    return ornnOtpiInflight;
  }
  ornnOtpiInflight = (async () => {
    try {
      const endDate = new Date(now).toISOString().slice(0, 10);
      const startDate = new Date(now - 95 * 86400000).toISOString().slice(0, 10);
      const series = [];
      let latestAsOf = '';

      try {
        const wcJson = await fetchOrnnJson(
          `/api/otpi/weight-class?startDate=${startDate}&endDate=${endDate}`
        );
        const byCls = new Map();
        for (const row of wcJson?.data || []) {
          const cls = String(row?.class || '').trim().toLowerCase();
          const ds = String(row?.date || '').slice(0, 10);
          const val = Number(row?.indexPerMtok);
          if (!cls || !/^\d{4}-\d{2}-\d{2}$/.test(ds) || !Number.isFinite(val) || val <= 0) continue;
          if (!byCls.has(cls)) byCls.set(cls, new Map());
          byCls.get(cls).set(ds, val);
        }
        for (const meta of ORNN_OTPI_CLASSES) {
          const map = byCls.get(meta.id);
          if (!map) continue;
          const entry = summarizeOtpiSeries(meta, map);
          if (entry) {
            if (entry.lastDate > latestAsOf) latestAsOf = entry.lastDate;
            series.push(entry);
          }
        }
      } catch (err) {
        console.error('[warn] Ornn OTPI weight-class fetch failed:', err.message);
      }

      try {
        const labJson = await fetchOrnnJson(
          `/api/otpi?startDate=${startDate}&endDate=${endDate}`
        );
        const byLab = new Map();
        for (const row of labJson?.data || []) {
          const lab = String(row?.lab || '').trim().toLowerCase();
          const ds = String(row?.date || '').slice(0, 10);
          const val = Number(row?.indexPerMtok);
          if (!lab || !/^\d{4}-\d{2}-\d{2}$/.test(ds) || !Number.isFinite(val) || val <= 0) continue;
          if (!byLab.has(lab)) byLab.set(lab, new Map());
          byLab.get(lab).set(ds, val);
        }
        for (const meta of ORNN_OTPI_LABS) {
          const map = byLab.get(meta.id);
          if (!map) continue;
          const entry = summarizeOtpiSeries(meta, map);
          if (entry) {
            if (entry.lastDate > latestAsOf) latestAsOf = entry.lastDate;
            series.push(entry);
          }
        }
      } catch (err) {
        console.error('[warn] Ornn OTPI per-lab fetch failed:', err.message);
      }

      if (series.length === 0) {
        throw new Error('No Ornn OTPI history available');
      }

      const closedS = series.find((s) => s.id === 'closed');
      const openS = series.find((s) => s.id === 'open');
      const moatPts = [];
      if (closedS && openS) {
        const openMedMap = new Map(openS.medPts);
        for (const [ds, cv] of closedS.medPts) {
          const ov = openMedMap.get(ds);
          if (ov != null && ov > 0 && cv > 0) {
            moatPts.push([ds, Math.round((cv / ov) * 10) / 10]);
          }
        }
      }
      const moat = {
        latest: moatPts.length ? moatPts[moatPts.length - 1][1] : null,
        d30Ago: pickNearestRatio(moatPts, 30),
        d90Ago: pickNearestRatio(moatPts, 90),
        pts: moatPts,
      };

      const payload = {
        asOf: latestAsOf,
        fetchedAt: new Date(now).toISOString(),
        series,
        moat,
      };
      ornnOtpiCache = { fetchedAt: now, payload };
      return payload;
    } catch (err) {
      if (ornnOtpiCache.payload) {
        console.error('[warn] Serving stale Ornn OTPI cache after error:', err.message);
        return { ...ornnOtpiCache.payload, stale: true };
      }
      throw err;
    } finally {
      ornnOtpiInflight = null;
    }
  })();
  return ornnOtpiInflight;
}

function sendJson(res, status, data) {
  const body = JSON.stringify(data);
  res.writeHead(status, {
    ...SECURITY_HEADERS,
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

function serveStatic(res, filePath, cacheControl = '') {
  const resolved = path.resolve(__dirname, filePath);
  if (!resolved.startsWith(__dirname + path.sep)) {
    res.writeHead(403, SECURITY_HEADERS);
    res.end('Forbidden');
    return;
  }
  fs.readFile(resolved, (err, content) => {
    if (err) {
      res.writeHead(404, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Not Found');
      return;
    }
    const ext = path.extname(resolved).toLowerCase();
    const headers = {
      ...SECURITY_HEADERS,
      'Content-Type': MIME_TYPES[ext] || 'application/octet-stream',
      'Content-Length': content.length,
    };
    if (cacheControl) {
      headers['Cache-Control'] = cacheControl;
    }
    res.writeHead(200, headers);
    res.end(content);
  });
}

async function verifyAuthorizedToken(token) {
  if (!token) {
    const err = new Error('Authorization required. Only authorized users can manage daily monitors.');
    err.status = 401;
    throw err;
  }

  const key = crypto.createHash('sha256').update(token).digest('hex');
  const cached = authCache.get(key);
  if (cached && Date.now() < cached.expiresAt) {
    return cached.login;
  }

  let user;
  try {
    user = await fetchJson('https://api.github.com/user', token);
  } catch {
    const err = new Error('Invalid or expired GitHub token.');
    err.status = 401;
    throw err;
  }

  const login = String(user?.login || '').trim();
  if (!login || !AUTHORIZED_USERS.has(login.toLowerCase())) {
    const err = new Error(`Access denied: GitHub account "${login || 'unknown'}" is not authorized to manage monitors.`);
    err.status = 403;
    throw err;
  }

  let repoInfo;
  try {
    repoInfo = await fetchJson(`https://api.github.com/repos/${GITHUB_REPO}`, token);
  } catch {
    const err = new Error(`Token does not have access to ${GITHUB_REPO}.`);
    err.status = 403;
    throw err;
  }

  if (!repoInfo?.permissions?.push) {
    const err = new Error(`Token lacks write (push) permission on ${GITHUB_REPO}.`);
    err.status = 403;
    throw err;
  }

  // Keep cache bounded and short-lived (5 min)
  if (authCache.size > 50) authCache.clear();
  authCache.set(key, { login, expiresAt: Date.now() + CACHE_TTL_MS });
  return login;
}

const server = http.createServer(async (req, res) => {
  try {
    const reqUrl = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
    const pathname = reqUrl.pathname;
    const reqToken = String(req.headers['x-github-token'] || '').trim();

    if (pathname === '/health') {
      return sendJson(res, 200, { status: 'ok', timestamp: new Date().toISOString() });
    }

    if (pathname === '/internal/sync/export' && req.method === 'GET') {
      const auth = isIngestAuthorized(req.headers.authorization);
      if (!auth.configured) {
        return sendJson(res, 503, { error: 'MONITOR_INGEST_TOKEN is not configured on this server' });
      }
      if (!auth.ok) {
        return sendJson(res, 401, { error: 'Unauthorized' });
      }
      const csvs = {};
      const docs = await firestoreListCollection('monitor_history_csv');
      for (const doc of docs) {
        if (CSV_FILE_RE.test(doc.id) && typeof doc.fields.content === 'string') {
          csvs[doc.id] = doc.fields.content;
        }
      }
      return sendJson(res, 200, { csvs });
    }

    if (pathname === '/internal/sync/ingest' && req.method === 'POST') {
      const auth = isIngestAuthorized(req.headers.authorization);
      if (!auth.configured) {
        return sendJson(res, 503, { error: 'MONITOR_INGEST_TOKEN is not configured on this server' });
      }
      if (!auth.ok) {
        return sendJson(res, 401, { error: 'Unauthorized' });
      }
      const body = await readBodyJson(req, MAX_INGEST_BYTES);
      const nowIso = new Date().toISOString();
      const written = { csvs: 0, charts: 0, reports: 0, index: false };

      if (body.csvs && typeof body.csvs === 'object') {
        for (const [name, content] of Object.entries(body.csvs)) {
          if (!CSV_FILE_RE.test(name)) {
            return sendJson(res, 400, { error: `Invalid CSV artifact name: ${name}` });
          }
          const text = String(content ?? '');
          if (Buffer.byteLength(text, 'utf8') > MAX_DOC_CONTENT_BYTES) {
            return sendJson(res, 413, { error: `CSV exceeds document size limit: ${name}` });
          }
          await firestoreSetDoc('monitor_history_csv', name, { name, content: text, updatedAt: nowIso });
          written.csvs++;
        }
      }

      if (body.charts && typeof body.charts === 'object') {
        for (const [name, content] of Object.entries(body.charts)) {
          if (!SVG_FILE_RE.test(name)) {
            return sendJson(res, 400, { error: `Invalid chart artifact name: ${name}` });
          }
          const text = String(content ?? '');
          if (Buffer.byteLength(text, 'utf8') > MAX_DOC_CONTENT_BYTES) {
            return sendJson(res, 413, { error: `Chart exceeds document size limit: ${name}` });
          }
          await firestoreSetDoc('monitor_charts', name, { name, content: text, updatedAt: nowIso });
          written.charts++;
        }
      }

      if (body.reports && typeof body.reports === 'object') {
        for (const [id, entry] of Object.entries(body.reports)) {
          if (!REPORT_ID_RE.test(id)) {
            return sendJson(res, 400, { error: `Invalid report id: ${id}` });
          }
          const markdown = typeof entry === 'string' ? entry : String((entry && entry.markdown) || '');
          const updatedAt =
            typeof entry === 'object' && entry && entry.updatedAt ? String(entry.updatedAt) : nowIso;
          if (Buffer.byteLength(markdown, 'utf8') > MAX_DOC_CONTENT_BYTES) {
            return sendJson(res, 413, { error: `Report exceeds document size limit: ${id}` });
          }
          await firestoreSetDoc('monitor_reports', id, { id, markdown, updatedAt });
          written.reports++;
        }
      }

      if (body.reportsIndex && typeof body.reportsIndex === 'object') {
        let merged = {};
        if (body.mergeIndex !== false) {
          const existing = await firestoreGetDoc('monitor_meta', 'reports_index');
          if (existing && existing.json) {
            try {
              const parsed = JSON.parse(existing.json);
              if (parsed && typeof parsed === 'object') merged = parsed;
            } catch {
              merged = {};
            }
          }
        }
        const nextIndex = { ...merged, ...body.reportsIndex };
        const jsonText = JSON.stringify(nextIndex);
        if (Buffer.byteLength(jsonText, 'utf8') > MAX_DOC_CONTENT_BYTES) {
          return sendJson(res, 413, { error: 'reports_index exceeds document size limit' });
        }
        await firestoreSetDoc('monitor_meta', 'reports_index', { json: jsonText, updatedAt: nowIso });
        written.index = true;
      }

      invalidateDataCaches();
      return sendJson(res, 200, { ok: true, written, updatedAt: nowIso });
    }

    if (!isDashboardAuthorized(req.headers.authorization)) {
      res.writeHead(401, {
        ...SECURITY_HEADERS,
        'Cache-Control': 'no-store',
        'WWW-Authenticate': 'Basic realm="Daily Market Monitors", charset="UTF-8"',
        'Content-Type': 'text/plain; charset=utf-8',
      });
      res.end('Authentication required');
      return;
    }

    if (pathname.startsWith('/api/history/') && req.method === 'GET') {
      const name = pathname.slice('/api/history/'.length);
      if (!CSV_FILE_RE.test(name)) {
        return sendJson(res, 404, { error: 'History CSV not found' });
      }
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const csv = await loadHistoryCsv(name, force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'text/csv; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(csv);
      } catch (err) {
        res.writeHead(err.status === 404 ? 404 : 502, {
          ...SECURITY_HEADERS,
          'Content-Type': 'text/plain; charset=utf-8',
        });
        res.end(err.status === 404 ? 'CSV not found' : 'History CSV temporarily unavailable');
      }
      return;
    }

    if (pathname === '/api/auth/verify' && req.method === 'POST') {
      const login = await verifyAuthorizedToken(reqToken);
      return sendJson(res, 200, { ok: true, user: login, repo: GITHUB_REPO });
    }

    if (pathname === '/api/monitors' && req.method === 'GET') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      const data = await loadMonitorsData(force, reqToken);
      return sendJson(res, 200, data);
    }

    if (pathname === '/api/watchlist/add' && req.method === 'POST') {
      await verifyAuthorizedToken(reqToken);
      const body = await readBodyJson(req);
      const ticker = String(body.ticker || '').trim().toUpperCase();
      if (!/^[A-Z0-9.-]{1,10}$/.test(ticker)) {
        return sendJson(res, 400, { error: 'Invalid ticker symbol (use 1–10 letters/numbers, e.g. PGY or COIN).' });
      }

      const { watchlist, sha } = await fetchWatchlistFromGitHub(reqToken);
      if (watchlist.length >= MAX_WATCHLIST_SIZE) {
        return sendJson(res, 400, { error: `Watchlist limit reached (max ${MAX_WATCHLIST_SIZE} tickers).` });
      }
      if (watchlist.some((w) => String(w.ticker).toUpperCase() === ticker)) {
        return sendJson(res, 409, { error: `${ticker} is already in your daily watchlist.` });
      }

      const secInfo = await lookupSecTicker(ticker);
      const rawCompany = String(body.companyName || '').replace(/[\r\n\t]/g, ' ').trim();
      const companyName = (rawCompany || secInfo?.companyName || ticker).slice(0, 80);
      const rawCik = String(body.cik || '').trim();
      if (rawCik && !/^\d{1,10}$/.test(rawCik)) {
        return sendJson(res, 400, { error: 'Invalid SEC CIK format (digits only, up to 10 digits).' });
      }
      const cik = rawCik ? rawCik.padStart(10, '0') : (secInfo?.cik || '');

      const newEntry = { ticker, companyName, cik };
      const updatedList = [...watchlist, newEntry];
      await saveWatchlistToGitHub(updatedList, sha, `Add ${ticker} to daily stock watchlist`, reqToken);

      let triggeredRun = false;
      let triggerWarning = null;
      try {
        await triggerStockWorkflow(ticker, reqToken);
        triggeredRun = true;
      } catch (err) {
        triggerWarning = err.message;
      }

      monitorsCache = { fetchedAt: 0, payload: null };
      return sendJson(res, 200, {
        ok: true,
        entry: newEntry,
        watchlist: updatedList,
        triggeredRun,
        triggerWarning,
      });
    }

    if (pathname === '/api/watchlist/remove' && req.method === 'POST') {
      await verifyAuthorizedToken(reqToken);
      const body = await readBodyJson(req);
      const ticker = String(body.ticker || '').trim().toUpperCase();
      if (!ticker) {
        return sendJson(res, 400, { error: 'Missing ticker symbol.' });
      }

      const { watchlist, sha } = await fetchWatchlistFromGitHub(reqToken);
      const updatedList = watchlist.filter((w) => String(w.ticker).toUpperCase() !== ticker);
      if (updatedList.length === watchlist.length) {
        return sendJson(res, 404, { error: `${ticker} was not found in the watchlist.` });
      }

      await saveWatchlistToGitHub(updatedList, sha, `Remove ${ticker} from daily stock watchlist`, reqToken);
      monitorsCache = { fetchedAt: 0, payload: null };
      return sendJson(res, 200, { ok: true, ticker, watchlist: updatedList });
    }

    if (pathname === '/api/watchlist/run' && req.method === 'POST') {
      await verifyAuthorizedToken(reqToken);
      const body = await readBodyJson(req);
      const ticker = String(body.ticker || '').trim().toUpperCase();
      await triggerStockWorkflow(ticker, reqToken);
      return sendJson(res, 200, { ok: true, ticker: ticker || 'ALL' });
    }

    if (pathname === '/api/gpu-trend.svg') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const svg = await loadGpuSvg(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'image/svg+xml; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(svg);
      } catch (err) {
        res.writeHead(502, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('GPU trend chart temporarily unavailable');
      }
      return;
    }

    if (pathname === '/api/gpu-rent-otpi-trend.svg') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const svg = await loadGpuOtpiSvg(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'image/svg+xml; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(svg);
      } catch (err) {
        res.writeHead(502, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Ornn OTPI trend chart temporarily unavailable');
      }
      return;
    }

    if (pathname === '/api/ai-credit-trend.svg') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const svg = await loadAiCreditSvg(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'image/svg+xml; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(svg);
      } catch (err) {
        res.writeHead(502, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('AI credit trend chart temporarily unavailable');
      }
      return;
    }

    if (pathname === '/api/positioning-trend.svg') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const svg = await loadPositioningSvg(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'image/svg+xml; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(svg);
      } catch (err) {
        res.writeHead(502, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Positioning trend chart temporarily unavailable');
      }
      return;
    }

    if (pathname === '/api/fedwatch-trend.svg') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const svg = await loadFedwatchSvg(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'image/svg+xml; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(svg);
      } catch (err) {
        res.writeHead(502, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('FedWatch rates trend chart temporarily unavailable');
      }
      return;
    }

    if (pathname === '/api/cybersecurity-trend.svg') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const svg = await loadCybersecuritySvg(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'image/svg+xml; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(svg);
      } catch (err) {
        res.writeHead(502, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Cybersecurity trend chart temporarily unavailable');
      }
      return;
    }

    if (pathname === '/api/ornn-ocpi-trend' && req.method === 'GET') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const payload = await loadOrnnOcpiTrend(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(JSON.stringify(payload));
      } catch (err) {
        sendJson(res, 502, { error: 'Ornn OCPI trend temporarily unavailable' });
      }
      return;
    }

    if (pathname === '/api/ornn-otpi-trend' && req.method === 'GET') {
      const force = reqUrl.searchParams.get('refresh') === '1';
      try {
        const payload = await loadOrnnOtpiTrend(force, reqToken);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(JSON.stringify(payload));
      } catch (err) {
        sendJson(res, 502, { error: 'Ornn OTPI trend temporarily unavailable' });
      }
      return;
    }

    if (pathname.startsWith('/brief/') && req.method === 'GET') {
      const rawSlug = pathname.slice('/brief/'.length).replace(/\/+$/, '');
      const wantsMd = rawSlug.endsWith('.md') || reqUrl.searchParams.get('format') === 'md';
      const hubKey = rawSlug.replace(/\.md$/, '').toLowerCase();
      const hubDefs = {
        'ai-infra': {
          title: 'AI Infra & Neocloud Hub Briefing',
          ids: ['nbis', 'nvda', 'avgo', 'gpu-rent', 'ai-credit', 'positioning'],
          includeCsvs: ['gpu', 'ai-credit'],
        },
        'power-grid': {
          title: 'Power, Grid & Industrial Infra Hub Briefing',
          ids: ['be', 'eroc', 'fedwatch', 'ai-credit', 'positioning'],
          includeCsvs: [],
        },
        'rates-housing': {
          title: 'US Rates & Mortgage/Housing Beta Hub Briefing',
          ids: ['rkt', 'fedwatch', 'positioning'],
          includeCsvs: [],
        },
        positioning: {
          title: 'Systematic Flows & Institutional Positioning Briefing',
          ids: ['positioning', 'fedwatch', 'ai-credit'],
          includeCsvs: [],
        },
        cybersecurity: {
          title: 'Cybersecurity Theme & Threat Telemetry Briefing',
          ids: ['cybersecurity', 'positioning', 'fedwatch'],
          includeCsvs: [],
        },
        all: {
          title: 'Full Daily Market Monitors Briefing',
          ids: null,
          includeCsvs: ['gpu', 'ai-credit'],
        },
      };
      const hub = hubDefs[hubKey];
      if (!hub) {
        res.writeHead(404, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Unknown brief hub. Valid hubs: ai-infra, power-grid, rates-housing, positioning, cybersecurity, all');
        return;
      }

      const force = reqUrl.searchParams.get('refresh') === '1';
      const data = await loadMonitorsData(force, reqToken);
      const selected = hub.ids
        ? hub.ids
            .map((id) => data.monitors.find((m) => m.id === id))
            .filter(Boolean)
        : data.monitors;

      const tailCsv = (csvText, maxRows = 12) => {
        if (!csvText || !csvText.trim()) return '';
        const lines = csvText.trim().split(/\r?\n/);
        if (lines.length <= maxRows + 1) return lines.join('\n');
        return [lines[0], ...lines.slice(-maxRows)].join('\n');
      };

      const sections = [
        `# ${hub.title}`,
        `Source: https://daily-market-monitors.cloud.run/brief/${hubKey} | Repo: ${data.repo} | Served: ${data.fetchedAt}`,
        '',
      ];
      for (const m of selected) {
        sections.push('---');
        sections.push(m.markdown && m.markdown.trim() ? m.markdown.trim() : `## ${m.label}\n_No report available yet._`);
        sections.push('');
      }
      if (hub.includeCsvs.includes('gpu') && data.gpuHistoryCsv) {
        sections.push('---');
        sections.push('### Recent GPU Rent History (CSV — Latest 12 Rows)');
        sections.push('```csv');
        sections.push(tailCsv(data.gpuHistoryCsv, 12));
        sections.push('```');
        sections.push('');
      }
      if (hub.includeCsvs.includes('ai-credit') && data.aiCreditHistoryCsv) {
        sections.push('---');
        sections.push('### Recent AI Credit 5Y CDS History (CSV — Latest 12 Rows)');
        sections.push('```csv');
        sections.push(tailCsv(data.aiCreditHistoryCsv, 12));
        sections.push('```');
        sections.push('');
      }

      const md = sections.join('\n');
      if (wantsMd) {
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'text/markdown; charset=utf-8',
          'Cache-Control': 'public, max-age=300',
        });
        res.end(md);
        return;
      }

      const esc = (s) =>
        String(s)
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;');
      const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#0b1120" />
  <title>${esc(hub.title)} — Daily Market Monitors</title>
  <meta name="description" content="Automated institutional daily briefing: ${esc(hub.title)}." />
  <meta property="og:type" content="article" />
  <meta property="og:site_name" content="Daily Market Monitors" />
  <meta property="og:title" content="${esc(hub.title)} — Daily Market Monitors" />
  <meta property="og:description" content="Automated institutional daily market intelligence briefing served live from Daily Market Monitors." />
  <meta property="og:url" content="https://daily-market-monitors.cloud.run/brief/${esc(hubKey)}" />
  <meta property="og:image" content="https://daily-market-monitors.cloud.run/og-image.png" />
  <meta property="og:image:secure_url" content="https://daily-market-monitors.cloud.run/og-image.png" />
  <meta property="og:image:type" content="image/png" />
  <meta property="og:image:width" content="1200" />
  <meta property="og:image:height" content="630" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="${esc(hub.title)} — Daily Market Monitors" />
  <meta name="twitter:image" content="https://daily-market-monitors.cloud.run/og-image.png" />
  <link rel="icon" type="image/svg+xml" href="/favicon.svg" />
  <link rel="icon" href="/favicon.ico" sizes="any" />
  <link rel="apple-touch-icon" href="/apple-touch-icon.png" />
  <style>
    body { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; background: #0b1120; color: #e2e8f0; max-width: 960px; margin: 0 auto; padding: 24px; line-height: 1.5; }
    a { color: #60a5fa; }
    nav { margin-bottom: 16px; font-family: system-ui, sans-serif; font-size: 14px; }
    pre { white-space: pre-wrap; word-break: break-word; background: #111827; padding: 20px; border-radius: 10px; border: 1px solid #1f2937; }
  </style>
</head>
<body>
  <nav>
    <a href="/">← Dashboard</a> ·
    <a href="/brief/ai-infra">AI Infra</a> ·
    <a href="/brief/power-grid">Power &amp; Grid</a> ·
    <a href="/brief/rates-housing">Rates &amp; Housing</a> ·
    <a href="/brief/all">All</a> ·
    <a href="/brief/${esc(hubKey)}.md">Raw Markdown (.md)</a>
  </nav>
  <main><pre>${esc(md)}</pre></main>
</body>
</html>`;
      res.writeHead(200, {
        ...SECURITY_HEADERS,
        'Content-Type': 'text/html; charset=utf-8',
        'Cache-Control': 'public, max-age=300',
      });
      res.end(html);
      return;
    }

    if (pathname === '/' || pathname === '/index.html') {
      return serveStatic(res, 'index.html');
    }
    if (pathname === '/styles.css') {
      return serveStatic(res, 'styles.css');
    }
    if (pathname === '/app.js') {
      return serveStatic(res, 'app.js');
    }
    if (pathname === '/favicon.svg') {
      return serveStatic(res, 'favicon.svg', 'public, max-age=86400');
    }
    if (pathname === '/favicon.ico') {
      return serveStatic(res, 'favicon.ico', 'public, max-age=86400');
    }
    if (pathname === '/apple-touch-icon.png') {
      return serveStatic(res, 'apple-touch-icon.png', 'public, max-age=86400');
    }
    if (pathname === '/og-image.png') {
      return serveStatic(res, 'og-image.png', 'public, max-age=86400');
    }

    res.writeHead(404, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Not Found');
  } catch (err) {
    console.error('[error] Request handler failed:', err.message);
    const status = err.status && err.status >= 400 && err.status < 600 ? err.status : 500;
    sendJson(res, status, { error: err.message || 'Internal server error' });
  }
});

if (require.main === module) {
  server.listen(PORT, HOST, () => {
    console.log(`Server listening on http://localhost:${PORT}`);
  });
}

module.exports = {
  isGitHubHost,
  githubRawHeaders,
  isDashboardAuthorized,
  isIngestAuthorized,
  useFirestore,
  encodeFirestoreFields,
  decodeFirestoreFields,
  firestoreListCollection,
  CSV_FILE_RE,
  SVG_FILE_RE,
  invalidateDataCaches,
  fetchText,
  loadMonitorsData,
  loadHistoryCsv,
};
