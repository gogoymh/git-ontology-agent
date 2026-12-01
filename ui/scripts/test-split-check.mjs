// Checks the GOA-88 split: `npm test` runs FakeEngine tests only, `npm run test:e2e` runs the real-engine
// tests, CI runs each in its own job (the `npm test` job without Python), and the README lists both.
//   node ui/scripts/test-split-check.mjs [select|ci|readme]   # no mode: all three
import {readFileSync, readdirSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const ui = join(dirname(fileURLToPath(import.meta.url)), '..');
const root = join(ui, '..');
const read = p => readFileSync(join(root, p), 'utf8');
const fail = [];

function select() {
	const s = JSON.parse(read('ui/package.json')).scripts ?? {};
	if (s.test !== 'node --test "dist/test/*.test.js"') fail.push(`select: test script is ${JSON.stringify(s.test)}`);
	if (s['test:e2e'] !== 'node --test "dist/e2e/*.test.js"') fail.push(`select: test:e2e script is ${JSON.stringify(s['test:e2e'])}`);
	if (!/clean-dist\.mjs/.test(s.build ?? '')) fail.push('select: build does not empty dist/, so a moved test can linger');
	const tests = d => readdirSync(join(ui, 'src', d)).filter(f => /\.test\.tsx?$/.test(f));
	const unit = tests('test');
	const e2e = tests('e2e');
	if (!e2e.includes('e2e.test.tsx')) fail.push('select: e2e.test.tsx is not under ui/src/e2e');
	if (unit.some(f => f.startsWith('e2e'))) fail.push('select: an e2e test is still under ui/src/test');
	for (const f of unit) {
		const src = readFileSync(join(ui, 'src', 'test', f), 'utf8');
		if (/\bpython3?\b\s*(-c|-m)|python\(\)/.test(src)) fail.push(`select: ${f} runs Python but is in npm test`);
	}
	// every test file lives in exactly one of the two folders
	const all = readdirSync(join(ui, 'src'), {recursive: true}).filter(f => /\.test\.tsx?$/.test(String(f)));
	const stray = all.filter(f => !/^(test|e2e)[\\/][^\\/]+$/.test(String(f)));
	if (stray.length) fail.push(`select: tests outside src/test and src/e2e: ${stray.join(', ')}`);
}

/** `- run:` commands and `uses:` actions per job, ignoring commented lines. */
function jobs(text) {
	const out = {};
	let job = null;
	for (const line of text.split('\n')) {
		const j = /^  ([A-Za-z0-9_-]+):\s*$/.exec(line);
		if (j) {
			job = out[j[1]] = {runs: [], uses: []};
			continue;
		}
		if (/^\S/.test(line)) job = null;
		if (!job) continue;
		const r = /^\s*- run:\s*(.+?)\s*(#.*)?$/.exec(line);
		if (r) job.runs.push(r[1]);
		const u = /^\s*-?\s*uses:\s*(\S+)/.exec(line);
		if (u) job.uses.push(u[1]);
	}
	return out;
}

function ci() {
	const all = jobs(read('.github/workflows/ci.yml'));
	const find = re => Object.entries(all).filter(([, j]) => j.runs.some(r => re.test(r)));
	const unit = find(/npm --prefix ui test$/);
	const e2e = find(/npm --prefix ui run test:e2e$/);
	if (unit.length !== 1) fail.push(`ci: ${unit.length} jobs run npm --prefix ui test (want 1)`);
	if (e2e.length !== 1) fail.push(`ci: ${e2e.length} jobs run npm --prefix ui run test:e2e (want 1)`);
	if (unit.length === 1 && e2e.length === 1) {
		const [[un, uj], [en, ej]] = [unit[0], e2e[0]];
		if (un === en) fail.push(`ci: both commands run in the same job ${un}`);
		if (uj.uses.some(u => u.startsWith('actions/setup-python'))) fail.push(`ci: job ${un} sets up Python for npm test`);
		if (!uj.runs.some(r => r.startsWith('node ui/scripts/no-python.mjs npm --prefix ui test'))) fail.push(`ci: job ${un} does not guard npm test with no-python.mjs`);
		if (!ej.uses.some(u => u.startsWith('actions/setup-python'))) fail.push(`ci: job ${en} does not set up Python for the e2e tests`);
	}
}

function readme() {
	const t = read('README.md');
	if (!/^npm --prefix ui install && npm --prefix ui test\b.*no Python/m.test(t)) fail.push('readme: no `npm --prefix ui test` line saying it needs no Python');
	if (!/^npm --prefix ui run test:e2e\b/m.test(t)) fail.push('readme: no `npm --prefix ui run test:e2e` line');
}

const modes = {select, ci, readme};
const pick = process.argv[2] ? [process.argv[2]] : Object.keys(modes);
for (const m of pick) {
	if (!modes[m]) {
		console.error(`unknown mode ${m}; use ${Object.keys(modes).join('|')}`);
		process.exit(2);
	}
	modes[m]();
}
if (fail.length) {
	console.error(fail.join('\n'));
	process.exit(1);
}
console.log(`ok test split: ${pick.join(', ')}`);
