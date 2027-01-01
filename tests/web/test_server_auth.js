'use strict';

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const net = require('node:net');
const path = require('node:path');

const {
  isGitHubHost,
  githubRawHeaders,
  isDashboardAuthorized,
  isIngestAuthorized,
  encodeFirestoreFields,
  decodeFirestoreFields,
  firestoreListCollection,
  CSV_FILE_RE,
  SVG_FILE_RE,
  invalidateDataCaches,
  fetchText,
  loadMonitorsData,
  loadHistoryCsv,
} = require('../../web/server.js');

function basic(user, pass) {
  return `Basic ${Buffer.from(`${user}:${pass}`, 'utf8').toString('base64')}`;
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      srv.close(() => resolve(addr.port));
    });
    srv.on('error', reject);
  });
}

async function runUnitTests() {
  // 1. Host allowlist for token scoping
  assert.equal(isGitHubHost('https://raw.githubusercontent.com/NELP00/repo/main/a.md'), true);
  assert.equal(isGitHubHost('https://api.github.com/repos/NELP00/repo'), true);
  assert.equal(isGitHubHost('http://raw.githubusercontent.com/NELP00/repo/main/a.md'), false);
  assert.equal(isGitHubHost('https://evil-raw.githubusercontent.com/a'), false);
  assert.equal(isGitHubHost('https://raw.githubusercontent.com.evil.com/a'), false);
  assert.equal(isGitHubHost('https://api.ornnai.com/api/daily-index/all'), false);
  assert.equal(isGitHubHost('https://www.sec.gov/files/company_tickers.json'), false);
  assert.equal(isGitHubHost('not-a-url'), false);

  // 2. githubRawHeaders scoping & precedence
  const origGhToken = process.env.GITHUB_TOKEN;
  try {
    delete process.env.GITHUB_TOKEN;
    assert.equal(
      githubRawHeaders('https://raw.githubusercontent.com/NELP00/r/main/x').Authorization,
      undefined
    );

    process.env.GITHUB_TOKEN = 'env_tok_123';
    assert.equal(
      githubRawHeaders('https://raw.githubusercontent.com/NELP00/r/main/x').Authorization,
      'Bearer env_tok_123'
    );
    assert.equal(
      githubRawHeaders('https://api.github.com/repos/NELP00/r').Authorization,
      'Bearer env_tok_123'
    );
    assert.equal(
      githubRawHeaders('https://raw.githubusercontent.com/NELP00/r/main/x', 'arg_tok_456').Authorization,
      'Bearer arg_tok_456'
    );
    assert.equal(
      githubRawHeaders('https://www.sec.gov/files/company_tickers.json').Authorization,
      undefined
    );
    assert.equal(
      githubRawHeaders('http://raw.githubusercontent.com/NELP00/r/main/x').Authorization,
      undefined
    );
  } finally {
    if (origGhToken === undefined) delete process.env.GITHUB_TOKEN;
    else process.env.GITHUB_TOKEN = origGhToken;
  }

  // 3. Optional Basic Auth checks
  const origUser = process.env.DASHBOARD_AUTH_USER;
  const origPass = process.env.DASHBOARD_AUTH_PASS;
  try {
    delete process.env.DASHBOARD_AUTH_PASS;
    delete process.env.DASHBOARD_AUTH_USER;
    assert.equal(isDashboardAuthorized(undefined), true);

    process.env.DASHBOARD_AUTH_PASS = '   ';
    assert.equal(isDashboardAuthorized(undefined), true);

    process.env.DASHBOARD_AUTH_PASS = 's3cr3t:with:colon';
    assert.equal(isDashboardAuthorized(undefined), false);
    assert.equal(isDashboardAuthorized('Bearer token'), false);
    assert.equal(isDashboardAuthorized('Basic '), false);
    assert.equal(isDashboardAuthorized(`Basic ${Buffer.from('nocolon').toString('base64')}`), false);
    assert.equal(isDashboardAuthorized(basic('admin', 'wrong')), false);
    assert.equal(isDashboardAuthorized(basic('other', 's3cr3t:with:colon')), false);
    assert.equal(isDashboardAuthorized(basic('admin', 's3cr3t:with:colon')), true);

    process.env.DASHBOARD_AUTH_USER = 'nelson';
    assert.equal(isDashboardAuthorized(basic('admin', 's3cr3t:with:colon')), false);
    assert.equal(isDashboardAuthorized(basic('nelson', 's3cr3t:with:colon')), true);
  } finally {
    if (origUser === undefined) delete process.env.DASHBOARD_AUTH_USER;
    else process.env.DASHBOARD_AUTH_USER = origUser;
    if (origPass === undefined) delete process.env.DASHBOARD_AUTH_PASS;
    else process.env.DASHBOARD_AUTH_PASS = origPass;
  }

  // 4. fetchText attaches auth headers only for GitHub and preserves status on errors
  const origFetch = global.fetch;
  const captured = [];
  process.env.GITHUB_TOKEN = 'test_pat_xyz';
  try {
    global.fetch = async (url, opts) => {
      captured.push({ url, headers: (opts && opts.headers) || {} });
      if (url.includes('fail-403')) {
        return { ok: false, status: 403, text: async () => 'Forbidden' };
      }
      return { ok: true, status: 200, text: async () => 'ok' };
    };

    const body = await fetchText('https://raw.githubusercontent.com/NELP00/r/main/a.csv');
    assert.equal(body, 'ok');
    assert.equal(captured[0].headers.Authorization, 'Bearer test_pat_xyz');

    await fetchText('https://api.ornnai.com/api/daily-index/all');
    assert.equal(captured[1].headers.Authorization, undefined);

    await assert.rejects(
      () => fetchText('https://raw.githubusercontent.com/NELP00/r/main/fail-403'),
      (err) => err.status === 403 && /HTTP 403/.test(err.message)
    );

    // 5. loadMonitorsData surfaces auth/404 failure instead of masking as pendingFirstRun
    global.fetch = async (url, opts) => {
      captured.push({ url, headers: (opts && opts.headers) || {} });
      if (url.includes('watchlist.json')) {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify([{ ticker: 'AAPL', companyName: 'Apple', cik: '0000320193' }]),
        };
      }
      return { ok: false, status: 404, text: async () => '404: Not Found' };
    };
    const broken = await loadMonitorsData(true, 'tok_broken');
    const aaplBroken = broken.monitors.find((m) => m.id === 'aapl');
    assert.equal(aaplBroken.pendingFirstRun, false);
    assert.match(aaplBroken.error || '', /GITHUB_TOKEN/);

    // Verify all raw report fetches carried Authorization
    const reportCall = captured.find((c) => c.url.includes('/data/reports/aapl.md'));
    assert.ok(reportCall);
    assert.equal(reportCall.headers.Authorization, 'Bearer test_pat_xyz');

    // When index.json loads cleanly (200), a missing report 404 still means pendingFirstRun
    global.fetch = async (url) => {
      if (url.includes('watchlist.json')) {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify([{ ticker: 'NEWCO', companyName: 'New Co', cik: '0000000001' }]),
        };
      }
      if (url.includes('index.json')) {
        return { ok: true, status: 200, text: async () => '{}' };
      }
      return { ok: false, status: 404, text: async () => '404: Not Found' };
    };
    const okIdx = await loadMonitorsData(true, 'tok_ok');
    const newco = okIdx.monitors.find((m) => m.id === 'newco');
    assert.equal(newco.pendingFirstRun, true);
    assert.equal(newco.error, null);
  } finally {
    global.fetch = origFetch;
    if (origGhToken === undefined) delete process.env.GITHUB_TOKEN;
    else process.env.GITHUB_TOKEN = origGhToken;
  }

  // 6. Live HTTP server Basic Auth gate (/health open, / & /api/monitors require Basic Auth)
  const port = await getFreePort();
  const serverPath = path.resolve(__dirname, '../../web/server.js');
  const child = spawn(process.execPath, [serverPath], {
    env: {
      ...process.env,
      PORT: String(port),
      DASHBOARD_AUTH_USER: 'owner',
      DASHBOARD_AUTH_PASS: 'pw12345',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('server start timeout')), 5000);
      child.stdout.once('data', () => {
        clearTimeout(timer);
        resolve();
      });
      child.once('exit', (code) => {
        clearTimeout(timer);
        reject(new Error(`server exited early with code ${code}`));
      });
    });

    const base = `http://127.0.0.1:${port}`;
    const healthRes = await fetch(`${base}/health`);
    assert.equal(healthRes.status, 200);

    const rootUnauth = await fetch(`${base}/`);
    assert.equal(rootUnauth.status, 401);
    assert.match(rootUnauth.headers.get('www-authenticate') || '', /^Basic /);

    const apiUnauth = await fetch(`${base}/api/monitors`);
    assert.equal(apiUnauth.status, 401);

    const rootWrong = await fetch(`${base}/`, {
      headers: { Authorization: basic('owner', 'wrong') },
    });
    assert.equal(rootWrong.status, 401);

    const rootOk = await fetch(`${base}/`, {
      headers: { Authorization: basic('owner', 'pw12345') },
    });
    assert.equal(rootOk.status, 200);
  } finally {
    child.kill('SIGTERM');
    await new Promise((resolve) => child.once('exit', resolve));
  }

  // 7. Firestore encode/decode & ingest bearer auth checks
  const enc = encodeFirestoreFields({ name: 'a.csv', content: 'x,y\n1,2\n' });
  assert.deepEqual(decodeFirestoreFields(enc), { name: 'a.csv', content: 'x,y\n1,2\n' });

  const origIngest = process.env.MONITOR_INGEST_TOKEN;
  const origStore = process.env.DATA_STORE;
  const origFsTok = process.env.FIRESTORE_ACCESS_TOKEN;
  const origFetch2 = global.fetch;
  try {
    delete process.env.MONITOR_INGEST_TOKEN;
    assert.deepEqual(isIngestAuthorized('Bearer abc'), { configured: false, ok: false });
    process.env.MONITOR_INGEST_TOKEN = 'ing_secret_999';
    assert.deepEqual(isIngestAuthorized(undefined), { configured: true, ok: false });
    assert.deepEqual(isIngestAuthorized('Basic ing_secret_999'), { configured: true, ok: false });
    assert.deepEqual(isIngestAuthorized('Bearer wrong'), { configured: true, ok: false });
    assert.deepEqual(isIngestAuthorized('Bearer ing_secret_999'), { configured: true, ok: true });

    process.env.DATA_STORE = 'firestore';
    process.env.FIRESTORE_ACCESS_TOKEN = 'fs_tok_abc';
    invalidateDataCaches();
    global.fetch = async (url, opts) => {
      assert.match(String(url), /firestore\.googleapis\.com/);
      assert.equal(opts.headers.Authorization, 'Bearer fs_tok_abc');
      return {
        ok: true,
        status: 200,
        json: async () => ({ fields: { content: { stringValue: 'date,val\n2026-12-31,9\n' } } }),
      };
    };
    const csv = await loadHistoryCsv('gpu-rent-history.csv', true);
    assert.equal(csv, 'date,val\n2026-12-31,9\n');
    const newCsv = await loadHistoryCsv('new-theme-history.csv', true);
    assert.equal(newCsv, 'date,val\n2026-12-31,9\n');
    assert.equal(CSV_FILE_RE.test('gpu-rent-history.csv'), true);
    assert.equal(CSV_FILE_RE.test('new-theme-history.csv'), true);
    assert.equal(CSV_FILE_RE.test('../evil.csv'), false);
    assert.equal(CSV_FILE_RE.test('UPPER.csv'), false);
    assert.equal(CSV_FILE_RE.test('evil.json'), false);
    assert.equal(SVG_FILE_RE.test('new-theme-trend.svg'), true);
    assert.equal(SVG_FILE_RE.test('a/b.svg'), false);
    assert.equal(SVG_FILE_RE.test('.hidden.svg'), false);
    await assert.rejects(() => loadHistoryCsv('../evil.csv', true), (err) => err.status === 404);
    await assert.rejects(() => loadHistoryCsv('UPPER.csv', true), (err) => err.status === 404);

    // Paginated firestoreListCollection
    let pageCalls = 0;
    global.fetch = async (url) => {
      pageCalls++;
      if (!String(url).includes('pageToken=p2')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            documents: [
              {
                name: 'projects/p/databases/d/documents/monitor_history_csv/a.csv',
                fields: { content: { stringValue: 'col\n1\n' } },
              },
            ],
            nextPageToken: 'p2',
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          documents: [
            {
              name: 'projects/p/databases/d/documents/monitor_history_csv/b.csv',
              fields: { content: { stringValue: 'col\n2\n' } },
            },
          ],
        }),
      };
    };
    const listed = await firestoreListCollection('monitor_history_csv');
    assert.equal(pageCalls, 2);
    assert.deepEqual(listed.map((d) => d.id), ['a.csv', 'b.csv']);
    assert.equal(listed[1].fields.content, 'col\n2\n');
  } finally {
    global.fetch = origFetch2;
    invalidateDataCaches();
    if (origIngest === undefined) delete process.env.MONITOR_INGEST_TOKEN;
    else process.env.MONITOR_INGEST_TOKEN = origIngest;
    if (origStore === undefined) delete process.env.DATA_STORE;
    else process.env.DATA_STORE = origStore;
    if (origFsTok === undefined) delete process.env.FIRESTORE_ACCESS_TOKEN;
    else process.env.FIRESTORE_ACCESS_TOKEN = origFsTok;
  }

  console.log('PASS: test_server_auth.js (all private-repo auth, Basic Auth & Firestore checks passed)');
}

runUnitTests().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
