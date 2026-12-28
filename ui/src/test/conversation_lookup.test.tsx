import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App, type Deps} from '../app.js';
import type {AnswerEvent, Command, LookupResult, Ready} from '../engine.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

const ESC = '\x1b';
const RIGHT = '\x1b[C';
const LEFT = '\x1b[D';
const answer = (kind: 'interim' | 'final', text: string, source = ''): AnswerEvent => ({
	type: 'answer', kind, text, source, request: 'req.2', relation: '', relation_name: '', commit: kind + text,
});
const detail = {
	n: 2, text: 'Original budget instruction',
	answers: [
		answer('interim', 'Recorded interim response', 'req/1@abc1234'),
		answer('interim', 'A response without a source'),
		answer('final', 'Recorded final response', 'main@def5678'),
	],
};
const page = (rows: [number, string][], next_before: number | null = null) => ({
	rows: rows.map(([n, question]) => ({n, question, answer: null})), next_before,
});

function reply(engine: FakeEngine, command: Command, result: LookupResult) {
	assert.ok('id' in command);
	engine.emit({type: 'conversation_lookup', id: command.id, ...result});
}

function open(engine: FakeEngine, overrides: Partial<Deps> = {}, lang = 'en') {
	const ui = render(
		<App boot={{llm: 'offline', decision: 'local', lang}} deps={{
			listConnections: async () => auth(),
			saveDefault: async () => {},
			start: () => engine,
			...overrides,
		}} />,
	);
	engine.emit({...READY as Ready, lang});
	return ui;
}

test('pages the timeline, selects by arrows and Enter, and opens the same request by number', async t => {
	const engine = new FakeEngine();
	const ui = open(engine);
	t.after(() => ui.unmount());
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/timeline', KEY.enter);
	const timeline = engine.sent.at(-1)!;
	assert.deepEqual(timeline, {type: 'timeline', limit: 8, id: 1});
	reply(engine, timeline, page([[59, 'Newest request']], 59));
	await frameWith(ui.lastFrame, '❯ R59');
	await type(ui.stdin, RIGHT);
	const older = engine.sent.at(-1)!;
	assert.deepEqual(older, {type: 'timeline', before: 59, limit: 8, id: 2});
	reply(engine, older, page([[3, 'Third request'], [2, 'Second request']]));
	await frameWith(ui.lastFrame, '← newer');
	await type(ui.stdin, LEFT);
	const newer = engine.sent.at(-1)!;
	assert.equal(newer.type, 'timeline');
	assert.equal(newer.before, undefined);
	reply(engine, newer, page([[59, 'Newest request']], 59));
	await frameWith(ui.lastFrame, '❯ R59');
	await type(ui.stdin, RIGHT);
	reply(engine, engine.sent.at(-1)!, page([[3, 'Third request'], [2, 'Second request']]));
	await frameWith(ui.lastFrame, '❯ R3');
	await type(ui.stdin, KEY.down, KEY.enter);
	const request = engine.sent.at(-1)!;
	assert.ok(request.type === 'request_detail' && request.n === 2);
	reply(engine, request, detail);
	const frame = await frameWith(ui.lastFrame, 'main@def5678');
	for (const line of ['Original budget instruction', 'Interim answer', 'Recorded interim response', 'req/1@abc1234',
		'A response without a source', 'Final answer', 'Recorded final response']) {
		assert.ok(frame.includes(line), line);
	}
	assert.equal(frame.match(/Git source/g)?.length, 2);
	await type(ui.stdin, ESC);
	assert.doesNotMatch(ui.lastFrame()!, /Original budget instruction|Recorded final response/);

	await type(ui.stdin, '/timeline r2', KEY.enter);
	const direct = engine.sent.at(-1)!;
	assert.ok(direct.type === 'request_detail' && direct.n === 2);
	reply(engine, direct, {...detail, text: Array.from({length: 30}, (_, i) => `Original line ${i + 1}`).join('\n')});
	await frameWith(ui.lastFrame, 'Original line 1');
	assert.doesNotMatch(ui.lastFrame()!, /main@def5678/);
	await type(ui.stdin, '\x1b[6~', '\x1b[6~');
	await frameWith(ui.lastFrame, 'main@def5678');
	await type(ui.stdin, ESC);
	assert.equal(engine.sent.length, 6);
});

test('search overlays leave pending replies, active work, history, copy, and export alone', async t => {
	const engine = new FakeEngine();
	const copied: string[] = [];
	const exported: string[] = [];
	const ui = open(engine, {
		copyText: async text => { copied.push(text); },
		writeExport: (path, text) => { exported.push(text); return path; },
	});
	t.after(() => ui.unmount());
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	engine.emit({type: 'user', n: 2, text: 'Live request'});
	engine.emit(answer('interim', 'Live answer'));
	engine.emit({type: 'tasks', open: [{n: 1, title: 'Active trip', branch: 'req/1'}], pending: {n: 2, question: 'Which trip?'}});
	await frameWith(ui.lastFrame, 'Which trip?');
	await type(ui.stdin, '/search 예산  [A+B]?', KEY.enter);
	const search = engine.sent.at(-1)!;
	assert.deepEqual(search, {type: 'search', query: '예산  [A+B]?', limit: 8, id: 1});
	reply(engine, search, {rows: [{n: 2, question: 'Question excerpt', answer: 'Matching answer excerpt'}], next_before: null});
	await frameWith(ui.lastFrame, 'Matching answer excerpt');
	await type(ui.stdin, KEY.enter);
	reply(engine, engine.sent.at(-1)!, detail);
	await frameWith(ui.lastFrame, 'Recorded final response');
	await type(ui.stdin, ESC);
	const closed = await frameWith(ui.lastFrame, 'Which trip?');
	assert.match(closed, /Active trip/);
	assert.doesNotMatch(closed, /Recorded final response|Question excerpt/);
	await type(ui.stdin, '/copy', KEY.enter, '/export lookup.md', KEY.enter, '/history 3', KEY.enter);
	assert.deepEqual(copied, ['Live answer']);
	assert.match(exported[0]!, /Live request[\s\S]+Live answer/);
	assert.doesNotMatch(exported[0]!, /Recorded final response|Question excerpt/);
	assert.deepEqual(engine.sent.at(-1), {type: 'history', limit: 3});
	await type(ui.stdin, 'Busan', KEY.enter);
	assert.deepEqual(engine.sent.map(c => c.type), ['search', 'request_detail', 'history', 'submit']);
	assert.deepEqual(engine.sent.at(-1), {type: 'submit', text: 'Busan'});
});

test('palette search, Korean usage, clear, and resume reject stale lookup results', async t => {
	const old = new FakeEngine();
	const resumed = new FakeEngine();
	const ui = open(old, {
		start: (_l, _d, repo) => repo ? resumed : old,
		listConversations: async () => [{repo: '/tmp/y/.goa', title: 'Older conversation', updated: 0, requests: 2}],
	}, 'ko');
	t.after(() => ui.unmount());
	await frameWith(ui.lastFrame, '요청마다 브랜치');
	await type(ui.stdin, '/help', KEY.enter);
	const help = await frameWith(ui.lastFrame, '/search 검색어');
	assert.match(help, /\/timeline \[R#\]/);
	await type(ui.stdin, '/timeline R2 extra', KEY.enter);
	await frameWith(ui.lastFrame, '사용법: /timeline');
	assert.deepEqual(old.sent, []);
	await type(ui.stdin, ESC, '\x10', 'search', KEY.enter);
	await frameWith(ui.lastFrame, '요청과 답변에서 찾을 문구를 입력하세요');
	await type(ui.stdin, '예산', KEY.enter);
	const stale = old.sent.at(-1)!;
	await type(ui.stdin, ESC, '/clear', KEY.enter);
	assert.deepEqual(old.sent.at(-1), {type: 'clear'});
	old.emit({type: 'cleared', archived: '/tmp/x/archive'});
	await frameWith(ui.lastFrame, '대화를 비웠습니다');
	await type(ui.stdin, '/timeline', KEY.enter);
	reply(old, stale, page([[2, 'Stale result']]));
	reply(old, old.sent.at(-1)!, page([]));
	const empty = await frameWith(ui.lastFrame, '이 대화에는 아직 요청이 없습니다');
	assert.doesNotMatch(empty, /Stale result/);
	await type(ui.stdin, ESC, '/resume', KEY.enter);
	await frameWith(ui.lastFrame, 'Older conversation');
	await type(ui.stdin, KEY.enter);
	resumed.emit({...READY as Ready, lang: 'ko', repo: '/tmp/y/.goa'});
	await frameWith(ui.lastFrame, 'Older conversation');
	await type(ui.stdin, '/timeline R2', KEY.enter);
	reply(old, stale, page([[2, 'Stale result']]));
	reply(resumed, resumed.sent.at(-1)!, {error: 'missing'});
	const missing = await frameWith(ui.lastFrame, '이 대화에 R2 요청이 없습니다');
	assert.doesNotMatch(missing, /Stale result/);
});
