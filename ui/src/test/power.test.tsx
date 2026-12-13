// Power commands UI cards: /state, /status, /branches, /diff, /stop, and /policy (English & Korean).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

test('/state, /status, /branches, /diff, /stop, and /policy send protocol commands and render cards', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	// /state req/1
	await type(ui.stdin, '/state req/1', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'state', ref: 'req/1'});
	engine.emit({
		type: 'state',
		ref: 'req/1',
		sha: 'abcdef1234567',
		claims: [
			{id: 'trip.city', type: 'Assumption', value: 'Busan', from: 'req.1', status: 'confirmed'},
			{id: 'plan.hotel', type: 'Decision', value: 'Hotel A', from: 'req.1', status: 'confirmed', depends_on: ['trip.city'], check: 'pytest -q'},
		],
		open: ['req/1'],
		cancelled: [],
		policy: {relation_confidence: 0.8, intent_change: 0.7},
	});
	let f = await frameWith(ui.lastFrame, 'Ontology State');
	assert.match(f, /req\/1@abcdef1/);
	assert.match(f, /trip\.city/);
	assert.match(f, /check: pytest -q/);

	// /status
	await type(ui.stdin, '/status', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'status'});
	engine.emit({
		type: 'status',
		version: '0.1.0',
		llm: 'claude-code',
		model: 'sonnet',
		effort: 'medium',
		decision: 'llm/claude-code',
		lang: 'en',
		repo: '/tmp/x/.goa',
		workspace: '/tmp/project',
		writes: true,
		agents_md: ['AGENTS.md'],
		skills: ['llm'],
		requests: 2,
		claims: {total: 4, confirmed: 3, in_progress: 1, conflict: 0, invalid: 0, superseded: 0},
		open: [{n: 1, title: 'Busan trip', branch: 'req/1', requests: ['req.1'], check_blocked: false}],
		cancelled: [],
		pending: null,
		policy: {relation_confidence: 0.8, intent_change: 0.7},
		head: '7cf5561',
	});
	f = await frameWith(ui.lastFrame, 'Agent Cockpit');
	assert.match(f, /AGENTS\.md/);
	assert.match(f, /read-write/);
	assert.match(f, /2 requests/);

	// /branches
	await type(ui.stdin, '/branches', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'branches'});
	engine.emit({
		type: 'branches',
		main: {sha: '7cf5561', subject: 'Merge req/1', claims: 4},
		open: [{n: 2, branch: 'req/2', title: 'Add tests', sha: '111aaaa', subject: 'open req.2', claims: 1, check_blocked: false}],
		cancelled: [{branch: 'cancelled/req/0', sha: '000bbbb', subject: 'req.0: cancel'}],
	});
	f = await frameWith(ui.lastFrame, '◆ Branches');
	assert.match(f, /main @7cf5561/);
	assert.match(f, /req\/2 @111aaaa/);
	assert.match(f, /cancelled\/req\/0/);

	// /diff
	await type(ui.stdin, '/diff req/2', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'diff', ref: 'req/2'});
	engine.emit({
		type: 'diff',
		ref: 'req/2',
		base: '7cf5561',
		head: '111aaaa',
		subject: 'add test plan',
		added: [{id: 'test.plan', type: 'Decision', value: 'Add UI tests', label: 'test plan', status: 'confirmed', from: 'req.2'}],
		changed: [{id: 'trip.city', type: 'Assumption', label: 'city', old_value: 'Busan', new_value: 'Daegu', old_status: 'confirmed', new_status: 'confirmed', from: 'req.2'}],
		removed: [],
	});
	f = await frameWith(ui.lastFrame, 'Claim Diff');
	assert.match(f, /\+ test\.plan/);
	assert.match(f, /~ trip\.city: Busan → Daegu/);

	// /stop req/2
	await type(ui.stdin, '/stop req/2', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'stop', branch: 'req/2'});
	engine.emit({type: 'stopped', target: 'req/2', tasks: [{n: 2, branch: 'req/2', title: 'Add tests', cancelled_ref: 'cancelled/req/2'}]});
	await frameWith(ui.lastFrame, 'Stopped req/2 (preserved at cancelled/req/2)');

	// /policy view, update, and invalid usage
	await type(ui.stdin, '/policy', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'policy'});
	engine.emit({type: 'policy', policy: {relation_confidence: 0.8, intent_change: 0.7}, changed: ''});
	await frameWith(ui.lastFrame, 'Decision Policy');

	await type(ui.stdin, '/policy relation_confidence 0.75', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'policy', key: 'relation_confidence', value: 0.75});
	engine.emit({type: 'policy', policy: {relation_confidence: 0.75, intent_change: 0.7}, changed: 'relation_confidence'});
	await frameWith(ui.lastFrame, 'Policy updated: relation_confidence = 0.75');

	await type(ui.stdin, '/policy invalid', KEY.enter);
	await frameWith(ui.lastFrame, 'Usage: /policy');
	ui.unmount();
});

test('power cards render Korean labels when ready.lang is ko', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	engine.emit({...READY, lang: 'ko'} as typeof READY);
	await frameWith(ui.lastFrame, '요청마다 브랜치');

	await type(ui.stdin, '/claims', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'state', ref: 'main'});
	engine.emit({
		type: 'state',
		ref: 'main',
		sha: '1234567',
		claims: [],
		open: [],
		cancelled: [],
		policy: {relation_confidence: 0.8, intent_change: 0.7},
	});
	const f = await frameWith(ui.lastFrame, '온톨로지 상태');
	assert.match(f, /기록된 클레임이 아직 없습니다/);

	await type(ui.stdin, '/mcp', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'tools'});
	engine.emit({
		type: 'tools',
		llm: 'claude-code',
		workspace: '/tmp/project',
		tools: ['Read', 'Glob', 'Grep', 'WebFetch', 'WebSearch', 'Edit', 'Write', 'NotebookEdit', 'Bash', 'Agent'],
		writes: true,
		guarded: true,
		guard_dir: '/tmp/project',
		checks: false,
		mcp_config: '/tmp/mcp.json',
		mcp: [
			{name: 'preconquer', transport: 'stdio', summary: 'preconquer-cua mcp'},
			{name: 'meta-agentic-mcp', transport: 'stdio', summary: 'meta-agentic-mcp serve'},
		],
	});
	const tf = await frameWith(ui.lastFrame, '도구 및 MCP');
	assert.match(tf, /읽기·쓰기\(보호 훅\)/);
	assert.match(tf, /WebSearch/);
	assert.match(tf, /preconquer/);
	assert.match(tf, /meta-agentic-mcp/);
	ui.unmount();
});

test('/tools renders built-in tools and connected MCP servers in English', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, '/tools', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'tools'});
	engine.emit({
		type: 'tools',
		llm: 'claude-code',
		workspace: '/tmp/worktree',
		tools: ['Read', 'Glob', 'Grep', 'WebFetch', 'WebSearch', 'Edit', 'Write', 'NotebookEdit', 'Bash', 'Agent'],
		writes: true,
		guarded: false,
		checks: true,
		mcp_config: '/tmp/mcp.json',
		mcp: [{name: 'preconquer', transport: 'stdio', summary: 'preconquer-cua mcp'}],
	});
	const f = await frameWith(ui.lastFrame, 'Tools & MCP');
	assert.match(f, /read-write · Checks: on/);
	assert.match(f, /NotebookEdit/);
	assert.match(f, /preconquer \(stdio\)/);
	ui.unmount();
});

test('check_blocked task renders paused state without spinner, and Esc or /cancel stops open tasks', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	engine.emit({...READY, lang: 'ko'} as typeof READY);
	await frameWith(ui.lastFrame, '요청마다 브랜치');

	// Esc while idle does NOT send stop
	await type(ui.stdin, '\u001B');
	assert.equal(engine.sent.filter(c => c.type === 'stop').length, 0);

	// A check_blocked task shows paused indicator (no 3-dot wave spinner) and active Esc cancel hint
	engine.emit({
		type: 'tasks',
		open: [{n: 3, branch: 'req/3', title: 'social은 어떤 방식으로 소셜 언급을 수집해?', check_blocked: true}],
		pending: null,
	});
	const blockedFrame = await frameWith(ui.lastFrame, '검증 실패 · 일시 정지');
	assert.match(blockedFrame, /⏸ req\/3/);
	assert.match(blockedFrame, /esc 취소/);
	assert.doesNotMatch(blockedFrame, /(●··|·●·|··●)/);

	// Esc when prompt has text clears the input without cancelling the task
	await type(ui.stdin, 'draft', '\u001B');
	assert.equal(engine.sent.filter(c => c.type === 'stop').length, 0);

	// Esc on empty prompt immediately sends stop for the open/blocked task
	await type(ui.stdin, '\u001B');
	assert.deepEqual(engine.sent.at(-1), {type: 'stop', branch: ''});
	engine.emit({type: 'stopped', target: '', tasks: [{n: 3, branch: 'req/3', title: 'social', cancelled_ref: 'cancelled/req/3'}]});
	engine.emit({type: 'tasks', open: [], pending: null});
	await frameWith(ui.lastFrame, 'cancelled/req/3');

	// `/cancel` alias works for cancelling active tasks
	engine.emit({type: 'tasks', open: [{n: 4, branch: 'req/4', title: 'Build app', check_blocked: false}], pending: null});
	await frameWith(ui.lastFrame, 'req/4');
	await type(ui.stdin, '/cancel req/4', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'stop', branch: 'req/4'});
	ui.unmount();
});
