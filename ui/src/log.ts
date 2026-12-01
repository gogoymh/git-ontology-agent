// English log lines for every UI event, in one file per session (GOA_UI_LOG, default <tmp>/goa-ui.log).
import {appendFileSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

let path: string | null = null;

/** Read on first use, not at import: a test sets GOA_UI_LOG after its (hoisted) imports. */
export function logPath(): string {
	return (path ??= process.env['GOA_UI_LOG'] || join(tmpdir(), 'goa-ui.log'));
}

export function log(msg: string): void {
	try {
		const line = `${new Date().toISOString()} ${msg}\n`;
		if (path !== null) {
			appendFileSync(path, line);
		} else {
			writeFileSync(logPath(), line); // a fresh file per session keeps it small
		}
	} catch {
		// logging must never break the UI
	}
}
