// /resume: pick an earlier conversation and the engine starts again on it, with the same model.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import type {Conversation} from '../engine.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

const now = Math.floor(Date.now() / 1000);
const EARLIER: Conversation[] = [
	{repo: '/w/b/.goa', title: 'What time is tomorrow’s meeting?', updated: now - 120, requests: 1},
	{repo: '/w/a/.goa', title: 'Plan my Busan business trip next week', updated: now - 7200, requests: 3},
];

function setup(list: Conversation[] = EARLIER) {
	const engines: FakeEngine[] = [];
	const started: (string | undefined)[][] = [];
	const asked: string[] = [];
	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{
				listConnections: async () => auth(),
				saveDefault: async () => {},
				listConversations: async exclude => (asked.push(exclude), list),
				start: (l, d, repo) => {
					started.push([l, d, repo]);
					const e = new FakeEngine();
					engines.push(e);
					return e;
				},
			}}
		/>,
	);
	return {ui, engines, started, asked};
}

test('/resume lists earlier conversations and reopens the chosen one on the same model', async () => {
	const {ui, engines, started, asked} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/resume', KEY.enter);
	let f = await frameWith(ui.lastFrame, 'Resume a conversation');
	assert.deepEqual(asked, ['/tmp/x/.goa'], 'the conversation already open is left out');
	assert.match(f, /❯ 1\s+What time is tomorrow’s meeting\?\s+2m ago · 1 request/);
	assert.match(f, /2\s+Plan my Busan business trip next week\s+2h ago · 3 requests/);
	await type(ui.stdin, KEY.down, KEY.enter);
	f = await frameWith(ui.lastFrame, 'Resuming “Plan my Busan business trip next week”');
	assert.equal(engines[0]!.stopped, true, 'the old conversation’s engine stops');
	assert.deepEqual(started.at(-1), ['claude-code', 'auto', '/w/a/.goa']);
	engines[1]!.emit({...READY, repo: '/w/a/.goa'} as typeof READY);
	engines[1]!.emit({type: 'history', items: [
		{type: 'user', n: 1, text: 'Plan my Busan business trip next week'},
		{type: 'answer', kind: 'final', text: 'Hotel A, KTX at 9.', request: 'req.1', relation: '', relation_name: '', source: 'main@1', commit: 'h1'},
	], more: false});
	f = await frameWith(ui.lastFrame, 'Hotel A, KTX at 9.');
	assert.match(f, /R1 › Plan my Busan business trip next week/);
	await type(ui.stdin, 'Make it Daegu instead', KEY.enter);
	assert.deepEqual(engines[1]!.sent, [{type: 'submit', text: 'Make it Daegu instead'}], 'talking carries on in the resumed one');
	ui.unmount();
});

test('/resume N opens the Nth at once; esc, an empty list and a bad N leave the conversation as it is', async () => {
	const {ui, engines, started} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/resume', KEY.enter);
	await frameWith(ui.lastFrame, 'Resume a conversation');
	await type(ui.stdin, '\u001B');
	await frameWith(ui.lastFrame, 'Talk any time');
	await type(ui.stdin, '/resume 9', KEY.enter);
	await frameWith(ui.lastFrame, 'Usage: /resume [N], N from 1 to 2.');
	await type(ui.stdin, '/resume x', KEY.enter);
	await frameWith(ui.lastFrame, /Usage: \/resume \[N\].*\n[\s\S]*Usage: \/resume \[N\]/);
	assert.equal(started.length, 1);
	await type(ui.stdin, '/resume 1', KEY.enter);
	await frameWith(ui.lastFrame, 'Resuming “What time is tomorrow’s meeting?”');
	assert.deepEqual(started.at(-1), ['claude-code', 'auto', '/w/b/.goa']);
	ui.unmount();

	const none = setup([]);
	none.engines[0]!.emit(READY);
	await frameWith(none.ui.lastFrame, 'Git Ontology Agent');
	await type(none.ui.stdin, '/resume', KEY.enter);
	await frameWith(none.ui.lastFrame, 'No earlier conversation to resume yet.');
	assert.equal(none.started.length, 1);
	none.ui.unmount();
});
