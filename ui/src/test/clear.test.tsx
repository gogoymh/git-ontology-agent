// /clear: reset the conversation screen and state, refuse extra words, and answer in the engine's language.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

function setup() {
	const engines: FakeEngine[] = [];
	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{
				listConnections: async () => auth(),
				saveDefault: async () => {},
				start: () => {
					const e = new FakeEngine();
					engines.push(e);
					return e;
				},
			}}
		/>,
	);
	return {ui, engines};
}

test('/clear sends clear to the engine and resets open tasks, pending question, and screen', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit(READY);
	let f = await frameWith(ui.lastFrame, 'Git Ontology Agent');
	assert.match(f, /\/clear/, 'bottom hints list /clear');

	engines[0]!.emit({type: 'user', n: 1, text: 'Plan my Busan business trip next week'});
	engines[0]!.emit({type: 'tasks', open: [{n: 1, title: 'Busan trip plan', branch: 'req/1'}], pending: {n: 2, question: 'Apply to Busan trip?'}});
	await frameWith(ui.lastFrame, 'Apply to Busan trip?');

	await type(ui.stdin, '/clear', KEY.enter);
	assert.deepEqual(engines[0]!.sent, [{type: 'clear'}]);

	engines[0]!.emit({type: 'cleared', archived: '/tmp/cleared/1'});
	f = await frameWith(ui.lastFrame, 'Conversation cleared. Previous conversation is available in /resume.');
	assert.doesNotMatch(f, /Apply to Busan trip\?/, 'pending clarification is gone after /clear');
	assert.doesNotMatch(f, /req\/1 Busan trip plan/, 'open task spinner is gone after /clear');
	assert.match(f, /Git Ontology Agent/, 'fresh header stays visible after /clear');
	ui.unmount();
});

test('/clear with extra words is refused and /help lists /clear', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, '/help', KEY.enter);
	await frameWith(ui.lastFrame, '/clear     start a fresh conversation');

	await type(ui.stdin, '/clear now', KEY.enter);
	await frameWith(ui.lastFrame, 'Usage: /clear (takes no arguments).');
	assert.deepEqual(engines[0]!.sent, [], 'extra arguments are refused locally without clearing');
	ui.unmount();
});

test('a Korean session (ready.lang=ko) shows Korean /clear confirmation, usage, and /help', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit({...READY, lang: 'ko'} as typeof READY);
	let f = await frameWith(ui.lastFrame, '요청마다 브랜치');
	assert.match(f, /\/clear/);

	await type(ui.stdin, '/help', KEY.enter);
	await frameWith(ui.lastFrame, '대화를 비우고 새로 시작');

	await type(ui.stdin, '/clear extra', KEY.enter);
	await frameWith(ui.lastFrame, '사용법: /clear (인자 없이 입력).');
	assert.deepEqual(engines[0]!.sent, []);

	await type(ui.stdin, '/clear', KEY.enter);
	assert.deepEqual(engines[0]!.sent, [{type: 'clear'}]);
	engines[0]!.emit({type: 'cleared', archived: ''});
	await frameWith(ui.lastFrame, '대화를 비웠습니다.');
	ui.unmount();
});
