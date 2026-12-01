// Checks GOA-91: the ui-e2e job keeps the UI and engine logs and uploads them only when it fails.
//   node ui/scripts/e2e-logs-check.mjs engine|status|guard|ci|plain
// engine and plain compile the UI into their own folder under ui/, so they never race a build of ui/dist.
import {spawnSync} from 'node:child_process';
import {existsSync, mkdtempSync, readFileSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const ui = join(dirname(fileURLToPath(import.meta.url)), '..');
const root = join(ui, '..');
const runner = join(ui, 'scripts', 'e2e-logs.mjs');
const ONE_TEST = 'a real engine answers through the UI';
const fail = msg => {
	console.error(`e2e-logs-check: FAIL ${msg}`);
	process.exit(1);
};
// fail() calls process.exit, so every folder made here is removed on exit
const made = [];
process.on('exit', () => {
	for (const d of made) rmSync(d, {recursive: true, force: true});
});
const keep = d => (made.push(d), d);
const scratch = name => keep(mkdtempSync(join(tmpdir(), `goa-e2e-logs-${name}-`)));
/** Strip GOA_* so a developer's shell cannot change what is checked. */
const cleanEnv = extra => {
	const env = {...process.env};
	for (const k of Object.keys(env)) if (k.startsWith('GOA_')) delete env[k];
	return {...env, ...extra};
};
const run = (cmd, args, env) => spawnSync(cmd, args, {cwd: root, env: env ?? cleanEnv({}), encoding: 'utf8', timeout: 180_000});

/** tsc into ui/.e2e-check-XXXX (node_modules still resolve from ui/); returns the folder. */
function compile() {
	const out = keep(mkdtempSync(join(ui, '.e2e-check-')));
	const r = run(process.execPath, [join(ui, 'node_modules', 'typescript', 'bin', 'tsc'), '-p', ui, '--outDir', out]);
	if (r.status !== 0) fail(`tsc failed:\n${r.stdout}${r.stderr}`);
	return out;
}

function engine() {
	const out = compile();
	const logs = scratch('engine');
	{
		const r = run(process.execPath, [runner, logs, process.execPath, '--test', `--test-name-pattern=${ONE_TEST}`, join(out, 'e2e', 'e2e.test.js')]);
		if (r.status !== 0) fail(`runner exited ${r.status}:\n${r.stderr.slice(-3000)}`);
		const log = readFileSync(join(logs, 'goa-ui.log'), 'utf8');
		if (!/ event answer final /.test(log)) fail('goa-ui.log has no UI answer event');
		if (!/ engine stderr: .* DEBUG goa\./.test(log)) fail('goa-ui.log has no engine DEBUG line from GOA_LOG=debug');
		if (!existsSync(join(logs, 'test-output.log'))) fail('no test-output.log');
		console.log(`ok engine: ${log.split('\n').length - 1} lines with UI events and engine DEBUG lines`);
	}
}

function status() {
	const logs = scratch('status');
	{
		const js = "require('fs').appendFileSync(process.env.GOA_UI_LOG, 'before failure GOA_LOG=' + process.env.GOA_LOG + '\\n'); console.error('test said no'); process.exit(3)";
		const r = run(process.execPath, [runner, logs, process.execPath, '-e', js]);
		if (r.status !== 3) fail(`runner exited ${r.status}, want the command's 3`);
		const log = readFileSync(join(logs, 'goa-ui.log'), 'utf8');
		if (!log.includes('before failure GOA_LOG=debug')) fail(`goa-ui.log lost what was logged before the failure: ${JSON.stringify(log)}`);
		if (!readFileSync(join(logs, 'test-output.log'), 'utf8').includes('test said no')) fail('test-output.log misses the failing output');
		console.log('ok status: exit 3 passed through, logs kept');
	}
}

function guard() {
	const logs = scratch('guard');
	{
		let r = run(process.execPath, [runner, logs, process.execPath, '-e', '']);
		if (r.status === 0) fail('runner passed although no goa-ui.log was written');
		if (!/wrote no/.test(r.stderr)) fail(`runner did not say why: ${r.stderr}`);
		r = run(process.execPath, [runner, logs, process.execPath, '-e', "require('fs').appendFileSync(process.env.GOA_UI_LOG, 'x\\n')"]);
		if (r.status !== 0) fail(`runner failed with a log written: ${r.stderr}`);
		console.log('ok guard: a passing run without goa-ui.log fails, with one passes');
	}
}

/** The ui-e2e job's steps as {run, uses, if, path}, ignoring commented lines. */
function steps() {
	const lines = readFileSync(join(root, '.github', 'workflows', 'ci.yml'), 'utf8').split('\n');
	const start = lines.findIndex(l => /^  ui-e2e:\s*$/.test(l));
	if (start < 0) fail('ci: no ui-e2e job');
	const out = [];
	for (const line of lines.slice(start + 1)) {
		if (/^  \S/.test(line) || /^\S/.test(line)) break;
		if (/^\s*#/.test(line)) continue;
		const m = /^\s*(-\s+)?(run|uses|if|path|name):\s*(.+?)\s*(#.*)?$/.exec(line);
		if (!m) continue;
		if (m[1] || !out.length) out.push({});
		out.at(-1)[m[2]] = m[3].replace(/^(['"])(.*)\1$/, '$2');
	}
	return out;
}

function ci() {
	const s = steps();
	const test = s.find(x => /npm --prefix ui run test:e2e$/.test(x.run ?? ''));
	if (!test) fail('ci: ui-e2e does not run npm --prefix ui run test:e2e');
	const m = /^node ui\/scripts\/e2e-logs\.mjs\s+("[^"]+"|\S+)\s+npm --prefix ui run test:e2e$/.exec(test.run);
	if (!m) fail(`ci: test:e2e does not run through e2e-logs.mjs: ${test.run}`);
	if (s.some(x => x.run === 'npm --prefix ui run test:e2e')) fail('ci: a bare test:e2e step still runs without logs');
	const up = s.filter(x => (x.uses ?? '').startsWith('actions/upload-artifact@'));
	if (up.length !== 1) fail(`ci: ${up.length} upload-artifact steps in ui-e2e (want 1)`);
	const [u] = up;
	if (s.indexOf(u) < s.indexOf(test)) fail('ci: upload-artifact runs before the tests');
	if (!/^\$\{\{\s*failure\(\)\s*\}\}$|^failure\(\)$/.test(u.if ?? '')) fail(`ci: upload-artifact if is ${JSON.stringify(u.if)}, want failure()`);
	const norm = p => String(p).replace(/\$\{\{\s*runner\.temp\s*\}\}|\$RUNNER_TEMP|\$\{RUNNER_TEMP\}/g, 'RUNNER_TEMP').replace(/^["']|["']$/g, '');
	if (norm(u.path) !== norm(m[1])) fail(`ci: uploads ${u.path} but logs go to ${m[1]}`);
	console.log(`ok ci: ui-e2e logs to ${m[1]} and uploads it on failure()`);
}

function plain() {
	const out = compile();
	const tmp = scratch('plain');
	{
		// no GOA_UI_LOG: the test must still pass, and log nowhere (not even <tmp>/goa-ui.log)
		const r = run(process.execPath, ['--test', `--test-name-pattern=${ONE_TEST}`, join(out, 'e2e', 'e2e.test.js')], cleanEnv({TMPDIR: tmp}));
		if (r.status !== 0) fail(`e2e test failed without GOA_UI_LOG:\n${(r.stdout + r.stderr).slice(-3000)}`);
		if (!/^(#|ℹ) pass 1$/m.test(r.stdout)) fail(`expected one passing test:\n${r.stdout.slice(-2000)}`);
		if (existsSync(join(tmp, 'goa-ui.log'))) fail('the e2e test wrote <tmp>/goa-ui.log although GOA_UI_LOG was unset');
		console.log('ok plain: e2e passes without a log folder and writes no goa-ui.log');
	}
}

const modes = {engine, status, guard, ci, plain};
const mode = process.argv[2];
if (!modes[mode]) {
	console.error(`usage: node e2e-logs-check.mjs ${Object.keys(modes).join('|')}`);
	process.exit(2);
}
modes[mode]();
