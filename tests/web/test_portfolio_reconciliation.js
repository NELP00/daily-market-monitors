#!/usr/bin/env node
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const appPath = path.join(__dirname, '..', '..', 'web', 'app.js');
const appSrc = fs.readFileSync(appPath, 'utf8');

function makeElementStub() {
  return {
    value: '',
    textContent: '',
    innerHTML: '',
    disabled: false,
    dataset: {},
    style: {},
    className: '',
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains() { return false; },
    },
    addEventListener() {},
    appendChild() {},
    querySelectorAll() { return []; },
    querySelector() { return makeElementStub(); },
  };
}

const elCache = new Map();
const sandbox = {
  console,
  Date,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Object,
  Map,
  Set,
  RegExp,
  JSON,
  encodeURIComponent,
  setTimeout: () => 0,
  alert: (msg) => { throw new Error(`unexpected alert: ${msg}`); },
  localStorage: {
    getItem() { return null; },
    setItem() {},
    removeItem() {},
  },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async () => ({
    ok: true,
    status: 200,
    json: async () => ({ monitors: [], watchlist: [], fetchedAt: '2026-12-29T00:00:00Z' }),
    text: async () => '',
  }),
  document: {
    getElementById(id) {
      if (!elCache.has(id)) elCache.set(id, makeElementStub());
      return elCache.get(id);
    },
    querySelector(sel) {
      if (!elCache.has(sel)) elCache.set(sel, makeElementStub());
      return elCache.get(sel);
    },
    querySelectorAll() { return []; },
    createElement() { return makeElementStub(); },
  },
};
sandbox.globalThis = sandbox;
sandbox.window = sandbox;

vm.runInNewContext(appSrc, sandbox, { filename: 'web/app.js' });
const helpers = sandbox.__ibkrPortfolioHelpers;
assert.ok(helpers, 'Expected __ibkrPortfolioHelpers exported from web/app.js');

// 1. Pair-hedge short accounting (+100k BE, -80k GRID, +50k cash => NAV 70k)
{
  const csv = [
    'Symbol,AssetClass,Quantity,MarkPrice,PositionValue,CostBasisPrice,CostBasisMoney,FifoPnlUnrealized,CurrencyPrimary,FXRateToBase',
    'BE,STK,500,200,100000,180,90000,10000,USD,1',
    'GRID,STK,-1000,80,-80000,85,-85000,5000,USD,1',
  ].join('\n');
  const pos = helpers.normalizePositions(helpers.parseCsv(csv));
  assert.equal(pos.length, 2);
  const grid = pos.find((p) => p.symbol === 'GRID');
  assert.ok(Math.abs(grid.retPct - (5000 / 85000) * 100) < 1e-6, `Expected positive short retPct, got ${grid.retPct}`);

  const a = helpers.computePortfolioAnalytics(pos, { cashUsd: 50000, monitors: [] });
  assert.equal(a.nav, 70000);
  assert.ok(a.hhi >= 0 && a.hhi <= 10000, `HHI out of bounds: ${a.hhi}`);
  assert.ok(a.effN >= 1, `Effective N < 1: ${a.effN}`);
  assert.ok(Math.abs(a.grossPctNav - (180000 / 70000) * 100) < 1e-6);
  assert.ok(Math.abs(a.netPctNav - (20000 / 70000) * 100) < 1e-6);
}

// 2. Protective long puts reduce delta-adjusted Net (both explicit Delta and OCC fallback) + non-OCC PutCall
{
  const csv = [
    'Symbol,AssetClass,Quantity,MarkPrice,PositionValue,CostBasisPrice,CostBasisMoney,FifoPnlUnrealized,CurrencyPrimary,FXRateToBase,Delta,UnderlyingPrice,PutCall',
    'SPY,STK,100,500,50000,480,48000,2000,USD,1,,,',
    'SPY   270115P00480000,OPT,2,10,2000,12,2400,-400,USD,1,-0.40,500,P',
    'QQQ   270115P00400000,OPT,1,15,1500,14,1400,100,USD,1,,,',
    'IWM_CUSTOM_PUT,OPT,1,5,500,6,600,-100,USD,1,,,P',
  ].join('\n');
  const pos = helpers.normalizePositions(helpers.parseCsv(csv));
  const a = helpers.computePortfolioAnalytics(pos, { cashUsd: 46000, monitors: [] });
  assert.equal(a.nav, 100000);
  assert.equal(a.longOptPrem, 4000);
  // SPY stk +50k, SPY put 2*100*(-0.40)*500 = -40k, QQQ put fallback -1.5k, IWM PutCall fallback -0.5k => deltaNet +8k
  assert.equal(a.deltaLong, 50000);
  assert.equal(a.deltaShort, -42000);
  assert.equal(a.deltaNet, 8000);
  assert.equal(a.underlyings.find((u) => u.sym === 'SPY').val, 10000);
}

// 3. Flex FXRateToBase conversion, missing FX warning, and CASH row separation
{
  const csv = [
    'Symbol,AssetClass,Quantity,MarkPrice,PositionValue,CostBasisPrice,CostBasisMoney,FifoPnlUnrealized,CurrencyPrimary,FXRateToBase',
    'ASML,STK,10,800,8000,700,7000,1000,EUR,1.2',
    'NESN,STK,5,100,500,100,500,0,CHF,',
    'USD,CASH,1,1,20000,1,20000,0,USD,1',
    'EUR,CASH,1,1,10000,1,10000,0,EUR,1.2',
  ].join('\n');
  const pos = helpers.normalizePositions(helpers.parseCsv(csv));
  assert.equal(pos.length, 2);
  assert.equal(pos.csvCashUsd, 32000);
  assert.equal(pos.find((p) => p.symbol === 'ASML').value, 9600);
  assert.ok(pos.warnings.some((w) => w.includes('CHF') && w.includes('NESN')), 'Expected missing FX warning for NESN CHF');
  const a = helpers.computePortfolioAnalytics(pos, { cashUsd: 0, monitors: [] });
  assert.equal(a.effectiveCashUsd, 32000);
  assert.equal(a.nav, 9600 + 500 + 32000);
}

// 4. Live-format markdown compliance checks: Level 1 + Rates, Level 2, Level 3, INV-PM-7, INV-PM-3/8
{
  const csv = [
    'Symbol,AssetClass,Quantity,MarkPrice,PositionValue,CostBasisPrice,CostBasisMoney,FifoPnlUnrealized,CurrencyPrimary,FXRateToBase',
    'NBIS,STK,150,100,15000,110,16500,-1500,USD,1',
    'BE,STK,100,200,20000,190,19000,1000,USD,1',
    'NBIS  270319C00120000,OPT,3,10,3000,9,2700,300,USD,1',
    'MSFT,STK,100,400,40000,380,38000,2000,USD,1',
  ].join('\n');
  const pos = helpers.normalizePositions(helpers.parseCsv(csv));
  const monitors = [
    {
      id: 'positioning',
      markdown: '> **PM Book Directive: `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD`** (Scorecard **-10**)',
    },
    {
      id: 'fedwatch',
      markdown: '**Rates Regime: `REAL-RATE SHOCK (5%+ UST)`**',
      summary: { regime: 'REAL-RATE SHOCK (5%+ UST)' },
    },
    {
      id: 'ai-credit',
      markdown: '> **Stress Regime: `ELEVATED`**\n> **Credit Scorecard: `-6` (`7/8` signals) · PM Directive: `DEFENSIVE / CUT LEVERAGED AI BETA`**\n> **Transmission Stage:** `SYSTEMIC HYPERSCALER CONTAGION`',
      summary: { regime: 'ELEVATED' },
    },
    {
      id: 'nbis',
      markdown: '**PM Sizing Directive: `NO NEW ADDS / MACRO & EVENT VETO`** (Score **-7**, range -12..+7)',
    },
  ];
  const a = helpers.computePortfolioAnalytics(pos, { cashUsd: 22000, monitors });
  assert.equal(a.nav, 100000);
  const byId = Object.fromEntries(a.compliance.map((c) => [c.id, c]));
  assert.equal(byId.level1.status, 'breach');
  assert.ok(byId.level1.detail.includes('-10pp rates'), `Expected FedWatch overlay in detail: ${byId.level1.detail}`);
  assert.equal(byId.level2.status, 'breach'); // MSFT 40% > 12%
  assert.equal(byId.level3.status, 'breach'); // NBIS 18% + BE 20% = 38% > 7.5%
  assert.ok(byId.level3.detail.includes('7.5%'), `Expected 7.5% tightened cap: ${byId.level3.detail}`);
  assert.equal(byId.invpm7.status, 'breach'); // NBIS long option premium 3% > 2%
  assert.equal(byId.invpm8.status, 'warn');   // NBIS held under NO NEW ADDS
  assert.ok(byId.invpm8.detail.includes('NBIS'));

  // Elevated AI credit without PM Directive falls back to 15.0% CAUTIOUS cap
  const monitorsFallback = [
    {
      id: 'ai-credit',
      markdown: '> **Stress Regime: `ELEVATED`**',
      summary: { regime: 'ELEVATED' },
    },
  ];
  const aFb = helpers.computePortfolioAnalytics(pos, { cashUsd: 22000, monitors: monitorsFallback });
  const l3Fb = aFb.compliance.find((c) => c.id === 'level3');
  assert.ok(l3Fb.detail.includes('15.0%'), `Expected 15.0% elevated fallback cap: ${l3Fb.detail}`);
}

console.log('PASS  test_portfolio_reconciliation: all 4 reconciliation & compliance suites passed');
