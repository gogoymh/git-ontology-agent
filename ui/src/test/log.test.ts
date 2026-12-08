import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {log, logPath, resetLogPathForTest} from '../log.js';

test('default log path uses user-private state dir instead of shared tmpdir', () => {
	const dir = mkdtempSync(join(tmpdir(), 'goa-log-test-'));
	const prevUiLog = process.env['GOA_UI_LOG'];
	const prevXdg = process.env['XDG_STATE_HOME'];
	try {
		delete process.env['GOA_UI_LOG'];
		process.env['XDG_STATE_HOME'] = dir;
		resetLogPathForTest();

		const p = logPath();
		assert.notEqual(p, join(tmpdir(), 'goa-ui.log'));
		assert.equal(p, join(dir, 'goa', 'goa-ui.log'));

		log('private-entry');
		assert.match(readFileSync(p, 'utf8'), /private-entry/);
		if (process.platform !== 'win32') {
			assert.equal(statSync(join(dir, 'goa')).mode & 0o077, 0);
			assert.equal(statSync(p).mode & 0o077, 0);
		}
	} finally {
		if (prevUiLog === undefined) delete process.env['GOA_UI_LOG'];
		else process.env['GOA_UI_LOG'] = prevUiLog;
		if (prevXdg === undefined) delete process.env['XDG_STATE_HOME'];
		else process.env['XDG_STATE_HOME'] = prevXdg;
		resetLogPathForTest();
		rmSync(dir, {recursive: true, force: true});
	}
});

test('log refuses to overwrite a symlink target', () => {
	const dir = mkdtempSync(join(tmpdir(), 'goa-log-symlink-'));
	const prevUiLog = process.env['GOA_UI_LOG'];
	try {
		const victim = join(dir, 'victim.txt');
		const link = join(dir, 'goa-ui.log');
		writeFileSync(victim, 'untouched\n');
		symlinkSync(victim, link);

		process.env['GOA_UI_LOG'] = link;
		resetLogPathForTest();
		log('should-not-write');

		assert.equal(readFileSync(victim, 'utf8'), 'untouched\n');
	} finally {
		if (prevUiLog === undefined) delete process.env['GOA_UI_LOG'];
		else process.env['GOA_UI_LOG'] = prevUiLog;
		resetLogPathForTest();
		rmSync(dir, {recursive: true, force: true});
	}
});
