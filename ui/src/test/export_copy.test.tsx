// /copy clipboard, /export Markdown file, /verbose live trace, /new alias, and Korean/English i18n.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

test('/copy copies raw Markdown of last answer, /export writes transcript, /verbose logs traces, and /new clears', async () => {
	const engine = new FakeEngine();
	const copied: string[] = [];
	const exported: Array<{path: string; content: string}> = [];

	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{
				listConnections: async () => auth(),
				saveDefault: async () => {},
				start: () => engine,
				copyText: async text => {
					copied.push(text);
				},
				writeExport: (filePath, content) => {
					exported.push({path: filePath, content});
					return filePath;
				},
			}}
		/>,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	// Before any answer: graceful notices
	await type(ui.stdin, '/copy', KEY.enter);
	await frameWith(ui.lastFrame, 'No answer to copy yet.');
	await type(ui.stdin, '/export', KEY.enter);
	await frameWith(ui.lastFrame, 'Nothing to export yet.');

	// Emit a turn with Markdown answer
	const mdAnswer = '## Summary\n- **Status**: `ok`';
	engine.emit({type: 'user', n: 1, text: 'Summarize status'});
	engine.emit({
		type: 'answer',
		kind: 'final',
		text: mdAnswer,
		request: 'req.1',
		relation: '',
		relation_name: '',
		source: 'main@1234567',
		commit: 'c1',
	});
	await frameWith(ui.lastFrame, 'Summary');

	// /copy sends raw Markdown to clipboard
	await type(ui.stdin, '/copy', KEY.enter);
	await frameWith(ui.lastFrame, `Copied last answer to clipboard (${mdAnswer.length} chars)`);
	assert.deepEqual(copied, [mdAnswer]);

	// /export saves formatted Markdown transcript
	await type(ui.stdin, '/export notes.md', KEY.enter);
	await frameWith(ui.lastFrame, 'Exported 2 turn(s) to notes.md');
	assert.equal(exported.length, 1);
	assert.equal(exported[0]!.path, 'notes.md');
	assert.match(exported[0]!.content, /# Git Ontology Agent Conversation/);
	assert.match(exported[0]!.content, /## R1/);
	assert.match(exported[0]!.content, /## Summary/);
	assert.match(exported[0]!.content, /main@1234567/);

	// /verbose toggles step trace lines and footer badge
	await type(ui.stdin, '/verbose', KEY.enter);
	let f = await frameWith(ui.lastFrame, 'Verbose step trace enabled');
	assert.match(f, /\[verbose\]/);
	engine.emit({type: 'step', branch: 'req/2', subject: 'plan.hotel: Hotel A'});
	await frameWith(ui.lastFrame, '↳ req/2 · plan.hotel: Hotel A');
	await type(ui.stdin, '/verbose', KEY.enter);
	await frameWith(ui.lastFrame, 'Verbose step trace disabled');

	// /new aliases /clear
	await type(ui.stdin, '/new', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'clear'});
	ui.unmount();
});

test('Korean session localizes /copy, /export, /verbose, and /help notices', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{
				listConnections: async () => auth(),
				saveDefault: async () => {},
				start: () => engine,
				copyText: async () => {},
				writeExport: filePath => filePath,
			}}
		/>,
	);
	engine.emit({...READY, lang: 'ko'} as typeof READY);
	await frameWith(ui.lastFrame, '요청마다 브랜치');

	await type(ui.stdin, '/copy', KEY.enter);
	await frameWith(ui.lastFrame, '복사할 응답이 아직 없습니다.');

	engine.emit({type: 'user', n: 1, text: '안녕'});
	engine.emit({
		type: 'answer',
		kind: 'final',
		text: '**안녕하세요**',
		request: 'req.1',
		relation: '',
		relation_name: '',
		source: 'main@aaaa111',
		commit: 'k1',
	});
	await frameWith(ui.lastFrame, '안녕하세요');

	await type(ui.stdin, '/copy', KEY.enter);
	await frameWith(ui.lastFrame, '마지막 응답을 클립보드에 복사했습니다');

	await type(ui.stdin, '/export chat.md', KEY.enter);
	await frameWith(ui.lastFrame, '대화 2건의 기록을 chat.md에 저장했습니다');

	await type(ui.stdin, '/verbose', KEY.enter);
	const f = await frameWith(ui.lastFrame, '실시간 단계 추적을 켰습니다');
	assert.match(f, /\[상세\]/);
	ui.unmount();
});
