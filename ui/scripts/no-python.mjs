// Runs a command with python3/python (and GOA_PYTHON) replaced by a stub that records the call and fails,
// then fails if the command failed or anything reached for Python. Keeps `npm test` free of the real engine.
//   node ui/scripts/no-python.mjs npm --prefix ui test
import {spawnSync} from 'node:child_process';
import {chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {delimiter, join} from 'node:path';

const [cmd, ...args] = process.argv.slice(2);
if (!cmd) {
	console.error('usage: node no-python.mjs <command> [args...]');
	process.exit(2);
}
const dir = mkdtempSync(join(tmpdir(), 'goa-no-python-'));
const calls = join(dir, 'calls.log');
const stub = `#!/bin/sh\necho "$0 $*" >> '${calls}'\necho "no-python: python was called: $0 $*" >&2\nexit 127\n`;
for (const name of ['python3', 'python']) {
	writeFileSync(join(dir, name), stub);
	chmodSync(join(dir, name), 0o755);
}
const env = {...process.env, PATH: dir + delimiter + (process.env.PATH ?? ''), GOA_PYTHON: join(dir, 'python3')};
console.error(`no-python: running ${[cmd, ...args].join(' ')} without python`);
const r = spawnSync(cmd, args, {stdio: 'inherit', env, shell: process.platform === 'win32'});
const called = existsSync(calls) ? readFileSync(calls, 'utf8').trim() : '';
rmSync(dir, {recursive: true, force: true});
if (called) {
	console.error(`no-python: FAIL, python was called:\n${called}`);
	process.exit(1);
}
if (r.status !== 0) {
	console.error(`no-python: FAIL, command exited ${r.status ?? r.signal ?? r.error}`);
	process.exit(1);
}
console.error('no-python: ok, passed without calling python');
