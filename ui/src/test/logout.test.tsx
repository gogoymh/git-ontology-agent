// /logout: sign out of Claude Code or Codex, stop the active engine and open /connect when switching away.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import type {LogoutResult} from '../engine.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

function setup(opts?: {
	llm?: string;
	logoutImpl?: (tool: 'claude' | 'codex') => Promise<LogoutResult>;
}) {
	const engines: FakeEngine[] = [];
	const loggedOut: string[] = [];
	let listed = 0;
	const ui = render(
		<App
			boot={{llm: opts?.llm ?? 'claude-code'}}
			deps={{
				listConnections: async () => {
					listed++;
					return auth();
				},
				saveDefault: async () => {},
				logoutTool: async tool => {
					loggedOut.push(tool);
					if (opts?.logoutImpl) return opts.logoutImpl(tool);
					return {
						ok: true,
						tool,
						provider: tool === 'claude' ? 'claude-code' : 'codex',
						detail: 'Logged out',
						cleared_default: true,
					};
				},
				start: () => {
					const e = new FakeEngine();
					engines.push(e);
					return e;
				},
			}}
		/>,
	);
	return {ui, engines, loggedOut, getListed: () => listed};
}

test('/logout signs out of the active claude-code provider, stops it, and opens /connect', async () => {
	const {ui, engines, loggedOut, getListed} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, '/logout', KEY.enter);
	const f = await frameWith(ui.lastFrame, 'Connect a model');
	assert.deepEqual(loggedOut, ['claude']);
	assert.equal(engines[0]!.stopped, true, 'active engine is stopped after signing out of it');
	assert.equal(getListed(), 1, 'opens the connection picker after signing out');
	assert.match(f, /Signed out of claude/);
	ui.unmount();
});

test('/logout codex while running claude-code keeps the active engine running', async () => {
	const {ui, engines, loggedOut, getListed} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, '/logout codex', KEY.enter);
	const f = await frameWith(ui.lastFrame, 'Signed out of codex');
	assert.deepEqual(loggedOut, ['codex']);
	assert.equal(engines[0]!.stopped, false, 'active engine stays running when signing out of another provider');
	assert.equal(getListed(), 0, 'does not force-open /connect');
	assert.doesNotMatch(f, /pick another model below/);
	ui.unmount();
});

test('/logout validates arguments, rejects non-sign-in defaults, and reports errors', async () => {
	const {ui, engines, loggedOut} = setup({llm: 'offline'});
	engines[0]!.emit({...READY, llm: 'offline', model: 'offline', decision: 'local'} as typeof READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, '/help', KEY.enter);
	await frameWith(ui.lastFrame, '/logout    sign out of Claude Code or Codex');

	await type(ui.stdin, '/logout', KEY.enter);
	await frameWith(ui.lastFrame, 'offline is not a sign-in provider');

	await type(ui.stdin, '/logout bogus', KEY.enter);
	await frameWith(ui.lastFrame, 'Usage: /logout [claude|codex].');

	await type(ui.stdin, '/logout claude extra', KEY.enter);
	await frameWith(ui.lastFrame, 'Usage: /logout [claude|codex].');
	assert.deepEqual(loggedOut, []);
	ui.unmount();

	const fail = setup({
		logoutImpl: async () => {
			throw new Error('claude is not installed.');
		},
	});
	fail.engines[0]!.emit(READY);
	await frameWith(fail.ui.lastFrame, 'Git Ontology Agent');
	await type(fail.ui.stdin, '/logout claude-code', KEY.enter);
	await frameWith(fail.ui.lastFrame, '✕ claude is not installed.');
	assert.deepEqual(fail.loggedOut, ['claude']);
	assert.equal(fail.engines[0]!.stopped, false, 'failed logout leaves the active engine running');
	fail.ui.unmount();
});

test('a Korean session (ready.lang=ko) shows Korean /logout help, usage, and confirmation', async () => {
	const {ui, engines, loggedOut} = setup();
	engines[0]!.emit({...READY, lang: 'ko'} as typeof READY);
	await frameWith(ui.lastFrame, '요청마다 브랜치');

	await type(ui.stdin, '/help', KEY.enter);
	await frameWith(ui.lastFrame, 'Claude Code나 Codex 로그아웃');

	await type(ui.stdin, '/logout bogus', KEY.enter);
	await frameWith(ui.lastFrame, '사용법: /logout [claude|codex].');

	await type(ui.stdin, '/logout', KEY.enter);
	const f = await frameWith(ui.lastFrame, '연결할 모델');
	assert.deepEqual(loggedOut, ['claude']);
	assert.match(f, /claude에서 로그아웃했습니다/);
	ui.unmount();
});
