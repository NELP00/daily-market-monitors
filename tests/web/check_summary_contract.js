#!/usr/bin/env node
'use strict';
/**
 * Markdown -> dashboard summary contract check (Node.js built-ins only).
 *
 * Slices the REAL `extractSummaryMetrics` out of web/server.js (so regexes can never
 * drift from a pasted copy) and runs it against data/reports/*.md.
 *
 *   node tests/web/check_summary_contract.js            # fail on missing keys
 *   node tests/web/check_summary_contract.js --warn     # report only (exit 0)
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..', '..');
const WARN_ONLY = process.argv.includes('--warn');

// Keys that MUST be non-null for each monitor id (headline fields the overview cards render).
const REQUIRED = {
  'gpu-rent': ['b200', 'h200', 'h100'],
  fedwatch: ['regime', 'us10y', 'real10y'],
  'ai-credit': ['regime', 'orclCds', 'crwvCds'],
  positioning: ['regime', 'vix', 'skew'],
  cybersecurity: ['regime', 'cibr1m', 'kev30d'],
};
const STOCK_REQUIRED = ['price', 'shortFloat'];

function sliceFunction(src, name) {
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`function ${name} not found in web/server.js`);
  const open = src.indexOf('{', src.indexOf(')', start));
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    const c = src[i];
    // Brace counting is safe here: regex literals in this function contain balanced or no braces.
    if (c === '{') depth++;
    else if (c === '}' && --depth === 0) return src.slice(start, i + 1);
  }
  throw new Error(`unbalanced braces while slicing ${name}`);
}

const serverSrc = fs.readFileSync(path.join(ROOT, 'web', 'server.js'), 'utf8');
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(`${sliceFunction(serverSrc, 'extractSummaryMetrics')}\nthis.fn = extractSummaryMetrics;`, sandbox);

const liveReportsDir = path.join(ROOT, 'data', 'reports');
const fixturesDir = path.join(ROOT, 'tests', 'web', 'fixtures');
const liveFiles = fs.existsSync(liveReportsDir)
  ? fs.readdirSync(liveReportsDir).filter((f) => f.endsWith('.md')).sort()
  : [];
const reportsDir = liveFiles.length ? liveReportsDir : fixturesDir;
const mdFiles = liveFiles.length
  ? liveFiles
  : fs.readdirSync(fixturesDir).filter((f) => f.endsWith('.md')).sort();
let failures = 0;
for (const file of mdFiles) {
  const id = file.replace(/\.md$/, '');
  const required = REQUIRED[id] || STOCK_REQUIRED;
  const monitor = REQUIRED[id] ? { id, category: 'macro' } : { id, category: 'stock' };
  const md = fs.readFileSync(path.join(reportsDir, file), 'utf8');
  const summary = sandbox.fn(monitor, md);
  const missing = required.filter((k) => summary[k] == null || summary[k] === '');
  if (missing.length) {
    failures++;
    console.log(`FAIL  ${id}: missing summary keys [${missing.join(', ')}]`);
  } else {
    console.log(`PASS  ${id}: ${required.map((k) => `${k}=${summary[k]}`).join(' ')}`);
  }
}
if (failures && !WARN_ONLY) {
  console.error(`${failures} report(s) break the Markdown -> dashboard contract`);
  process.exit(1);
}
