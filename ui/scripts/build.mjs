// Race-safe incremental build for goa-ui: serializes concurrent builds with a lock in os.tmpdir(),
// skips redundant rebuilds when src/, package.json, and tsconfig.json match dist/.manifest,
// and compiles into a temporary folder before replacing dist/ so parallel test runners never see an empty dist/.
import {createHash} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import {existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname, join, relative} from 'node:path';
import {fileURLToPath} from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const distDir = join(root, 'dist');
const manifestPath = join(distDir, '.manifest');

function walkFiles(dir, out = []) {
	if (!existsSync(dir)) return out;
	for (const entry of readdirSync(dir, {withFileTypes: true})) {
		const full = join(dir, entry.name);
		if (entry.isDirectory()) walkFiles(full, out);
		else if (entry.isFile()) out.push(full);
	}
	return out;
}

function fingerprint() {
	const files = [
		...walkFiles(join(root, 'src')).sort(),
		join(root, 'tsconfig.json'),
		join(root, 'package.json'),
	].filter(f => existsSync(f));
	const h = createHash('sha256');
	for (const f of files) {
		const st = statSync(f);
		h.update(`${relative(root, f)}:${st.size}:${Math.trunc(st.mtimeMs)}\n`);
	}
	return h.digest('hex');
}

function isFresh(want) {
	if (!existsSync(join(distDir, 'cli.js')) || !existsSync(manifestPath)) return false;
	try {
		return readFileSync(manifestPath, 'utf8').trim() === want;
	} catch {
		return false;
	}
}

const lockHash = createHash('sha256').update(root).digest('hex').slice(0, 16);
const lockDir = join(tmpdir(), `goa-ui-build-${lockHash}.lock`);

function sleepMs(ms) {
	Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function acquireLock() {
	const deadline = Date.now() + 60_000;
	for (;;) {
		try {
			mkdirSync(lockDir);
			return;
		} catch (err) {
			if (err && err.code !== 'EEXIST') throw err;
			// Break stale lock older than 60s
			try {
				if (Date.now() - statSync(lockDir).mtimeMs > 60_000) {
					rmSync(lockDir, {recursive: true, force: true});
					continue;
				}
			} catch {}
			if (Date.now() > deadline) {
				rmSync(lockDir, {recursive: true, force: true});
				continue;
			}
			sleepMs(50);
		}
	}
}

function main() {
	const want = fingerprint();
	if (isFresh(want)) return;

	acquireLock();
	try {
		const current = fingerprint();
		if (isFresh(current)) return;

		const stageDir = join(root, `.dist-stage-${process.pid}`);
		rmSync(stageDir, {recursive: true, force: true});
		const tscBin = join(root, 'node_modules', '.bin', process.platform === 'win32' ? 'tsc.cmd' : 'tsc');
		const res = spawnSync(tscBin, ['-p', '.', '--outDir', stageDir], {
			cwd: root,
			stdio: 'inherit',
			shell: process.platform === 'win32',
		});
		if (res.status !== 0) {
			rmSync(stageDir, {recursive: true, force: true});
			process.exitCode = res.status ?? 1;
			return;
		}
		writeFileSync(join(stageDir, '.manifest'), `${current}\n`, 'utf8');
		rmSync(distDir, {recursive: true, force: true});
		renameSync(stageDir, distDir);
	} finally {
		rmSync(lockDir, {recursive: true, force: true});
	}
}

main();
