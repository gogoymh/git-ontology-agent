// English log lines for every UI event, in one user-private file per session
// (GOA_UI_LOG, default $XDG_STATE_HOME/goa/goa-ui.log or ~/.local/state/goa/goa-ui.log).
import {appendFileSync, lstatSync, mkdirSync, writeFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {dirname, join} from 'node:path';

let path: string | null = null;

function defaultLogPath(): string {
	const base =
		process.platform === 'win32'
			? process.env['LOCALAPPDATA'] || join(homedir(), '.local', 'state')
			: process.env['XDG_STATE_HOME'] || join(homedir(), '.local', 'state');
	return join(base, 'goa', 'goa-ui.log');
}

function isNullDevice(p: string): boolean {
	return p === '/dev/null' || p.toUpperCase() === 'NUL';
}

function ensureSafeTarget(target: string): boolean {
	if (isNullDevice(target)) return true;
	mkdirSync(dirname(target), {recursive: true, mode: 0o700});
	try {
		if (lstatSync(target).isSymbolicLink()) return false;
	} catch {
		// file does not exist yet
	}
	return true;
}

/** Read on first use, not at import: a test sets GOA_UI_LOG after its (hoisted) imports. */
export function logPath(): string {
	return (path ??= process.env['GOA_UI_LOG'] || defaultLogPath());
}

/** Reset cached log path (for tests). */
export function resetLogPathForTest(): void {
	path = null;
}

export function log(msg: string): void {
	try {
		const line = `${new Date().toISOString()} ${msg}\n`;
		if (path !== null) {
			if (!ensureSafeTarget(path)) return;
			appendFileSync(path, line, {mode: 0o600});
		} else {
			const target = logPath();
			if (!ensureSafeTarget(target)) return;
			writeFileSync(target, line, {mode: 0o600}); // a fresh file per session keeps it small
		}
	} catch {
		// logging must never break the UI
	}
}
