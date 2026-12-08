// The conversation screen against a scripted engine: header, turns, live branches, the prompt.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

test('draws the header, user turns, interim and final answers, and the open branch', async () => {
	const engine = new FakeEngine();
	const started: string[][] = [];
	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: (l, d) => (started.push([l, d]), engine)}}
		/>,
	);
	await frameWith(ui.lastFrame, 'Starting the engine');
	assert.deepEqual(started, [['claude-code', 'auto']]);
	engine.emit(READY);
	let f = await frameWith(ui.lastFrame, 'Git Ontology Agent');
	assert.match(f, /claude-code · sonnet · judge llm\/claude-code/);
	assert.match(f, /Talk any time, even while it works/);

	await type(ui.stdin, 'Plan my Busan trip', KEY.enter);
	assert.deepEqual(engine.sent, [{type: 'submit', text: 'Plan my Busan trip'}]);
	await frameWith(ui.lastFrame, 'Reading your message');
	engine.emit({type: 'user', n: 1, text: 'Plan my Busan trip'});
	engine.emit({type: 'answer', kind: 'interim', text: "Got it, I've started.", request: 'req.1', relation: '', relation_name: '', source: 'req/1@3d2aaef', commit: 'a'});
	engine.emit({type: 'submitted'});
	engine.emit({type: 'tasks', open: [{n: 1, title: 'Busan trip plan', branch: 'req/1'}]});
	engine.emit({type: 'step', branch: 'req/1', subject: 'hotel.candidates: find (3 hotels)'});
	f = await frameWith(ui.lastFrame, 'hotel.candidates: find');
	assert.match(f, /R1 › Plan my Busan trip/);
	assert.match(f, /◐ Got it, I've started\./);
	assert.match(f, /interim · req\/1@3d2aaef/);
	assert.match(f, /req\/1 Busan trip plan/);
	assert.match(f, /1 open request/);
	assert.doesNotMatch(f, /Reading your message/);

	engine.emit({type: 'answer', kind: 'final', text: 'Here is your plan: Hotel A.', request: 'req.1', relation: '', relation_name: '', source: 'main@7cf5561', commit: 'b'});
	engine.emit({type: 'tasks', open: []});
	f = await frameWith(ui.lastFrame, 'Here is your plan');
	assert.match(f, /● Here is your plan: Hotel A\./);
	assert.match(f, /final · main@7cf5561/);
	assert.match(f, /idle/);
	ui.unmount();
	assert.equal(engine.stopped, true);
});

test('shows live progress events on the open task row and while reading', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}}
		/>,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, 'Check oauth streaming', KEY.enter);
	await frameWith(ui.lastFrame, 'Reading your message');
	engine.emit({type: 'progress', branch: '', text: 'thinking…'});
	await frameWith(ui.lastFrame, 'thinking…');

	engine.emit({type: 'submitted'});
	engine.emit({type: 'tasks', open: [{n: 1, title: 'Check oauth streaming', branch: 'req/1'}]});
	engine.emit({type: 'progress', branch: 'req/1', text: 'Read goa/oauth.py'});
	let f = await frameWith(ui.lastFrame, 'Read goa/oauth.py');
	assert.match(f, /req\/1 Check oauth streaming · Read goa\/oauth\.py/);

	engine.emit({type: 'progress', branch: 'req/1', text: 'Bash: Run oauth tests'});
	f = await frameWith(ui.lastFrame, 'Bash: Run oauth tests');
	assert.match(f, /req\/1 Check oauth streaming · Bash: Run oauth tests/);
	ui.unmount();
});

test('edits with the cursor, recalls history, and runs slash commands', async () => {
	const engine = new FakeEngine();
	const ui = render(<App boot={{llm: 'offline'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />);
	engine.emit({...READY, llm: 'offline'} as typeof READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, 'helo', '\u001B[D', 'l', KEY.enter); // left arrow, insert: "hello"
	await type(ui.stdin, KEY.up, KEY.enter); // history: the same message again
	assert.deepEqual(engine.sent, [{type: 'submit', text: 'hello'}, {type: 'submit', text: 'hello'}]);
	await type(ui.stdin, 'fast\rtwo lines\rtail'); // Enter inside a typed chunk still sends
	assert.deepEqual(engine.sent.slice(2), [{type: 'submit', text: 'fast'}, {type: 'submit', text: 'two lines'}]);
	await frameWith(ui.lastFrame, '› tail');
	await type(ui.stdin, '\u0015', '/log', KEY.enter); // ctrl+u clears the line first
	assert.deepEqual(engine.sent.at(-1), {type: 'log'});
	engine.emit({type: 'log', text: '* 5e8059d (main) Merge req/1'});
	await frameWith(ui.lastFrame, 'Merge req/1');
	await type(ui.stdin, '/help', KEY.enter);
	await frameWith(ui.lastFrame, '/connect');
	await type(ui.stdin, '/nope', KEY.enter);
	await frameWith(ui.lastFrame, 'Unknown command /nope');
	engine.emit({type: 'error', message: 'Claude Code: Not logged in'});
	await frameWith(ui.lastFrame, '✕ Claude Code: Not logged in');
	ui.unmount();
});

test('speaks Korean when the engine does', async () => {
	const engine = new FakeEngine();
	const ui = render(<App boot={{llm: 'offline', lang: 'ko'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />);
	await frameWith(ui.lastFrame, '엔진을 시작하는 중');
	engine.emit({...READY, lang: 'ko'} as typeof READY);
	const f = await frameWith(ui.lastFrame, '요청마다 브랜치, 답마다 머지');
	assert.match(f, /작업 중에도 언제든 말을 걸 수 있습니다/);
	ui.unmount();
});

test('restores previous conversation history in order and skips duplicates on /connect', async () => {
	const engines = [new FakeEngine(), new FakeEngine()];
	let starts = 0;
	const ui = render(
		<App
			boot={{llm: 'offline'}}
			deps={{
				listConnections: async () => auth('saved'),
				saveDefault: async () => {},
				start: () => engines[starts++]!,
			}}
		/>,
	);
	const history = {
		type: 'history' as const,
		items: [
			{type: 'user' as const, n: 1, text: 'Plan my Busan trip'},
			{type: 'answer' as const, kind: 'interim' as const, text: "Got it, I've started.", request: 'req.1', relation: '', relation_name: '', source: 'req/1@1111111', commit: 'a1'},
			{type: 'answer' as const, kind: 'final' as const, text: 'Here is your plan: Hotel A.', request: 'req.1', relation: '', relation_name: '', source: 'main@2222222', commit: 'a2'},
			{type: 'user' as const, n: 2, text: "What time is tomorrow's meeting?"},
			{type: 'answer' as const, kind: 'interim' as const, text: "Checking tomorrow's meeting.", request: 'req.2', relation: '', relation_name: '', source: 'req/2@3333333', commit: 'a3'},
		],
	};
	engines[0]!.emit({...READY, llm: 'offline'} as typeof READY);
	engines[0]!.emit(history);
	let f = await frameWith(ui.lastFrame, "Checking tomorrow's meeting.");
	const order = [
		f.indexOf('R1 › Plan my Busan trip'),
		f.indexOf("Got it, I've started."),
		f.indexOf('Here is your plan: Hotel A.'),
		f.indexOf("R2 › What time is tomorrow's meeting?"),
		f.indexOf("Checking tomorrow's meeting."),
	];
	assert.ok(order.every(i => i >= 0), `missing history lines:\n${f}`);
	for (let i = 1; i < order.length; i++) assert.ok(order[i - 1]! < order[i]!, `out of order at ${i}:\n${f}`);

	engines[0]!.emit({type: 'answer', kind: 'final', text: 'Here is what I found: 2:00 PM.', request: 'req.2', relation: '', relation_name: '', source: 'main@4444444', commit: 'a4'});
	f = await frameWith(ui.lastFrame, 'Here is what I found: 2:00 PM.');
	assert.ok(f.indexOf("Checking tomorrow's meeting.") < f.indexOf('Here is what I found: 2:00 PM.'));

	await type(ui.stdin, '/connect', KEY.enter);
	await frameWith(ui.lastFrame, 'Connect a model');
	await type(ui.stdin, KEY.enter);
	engines[1]!.emit(READY);
	engines[1]!.emit(history);
	f = await frameWith(ui.lastFrame, 'Connected');
	assert.equal(f.split('R1 › Plan my Busan trip').length - 1, 1, `history duplicated on /connect:\n${f}`);
	ui.unmount();
});

const turn = (n: number, text: string, commit: string) => [
	{type: 'user' as const, n, text},
	{type: 'answer' as const, kind: 'interim' as const, text: `On it: ${text}`, request: `req.${n}`, relation: '', relation_name: '', source: `req/${n}@1111111`, commit},
];

test('history fills prompt recall after a restart and keeps it across /connect', async () => {
	const engines = [new FakeEngine(), new FakeEngine()];
	let starts = 0;
	const ui = render(
		<App boot={{llm: 'offline'}} deps={{listConnections: async () => auth('saved'), saveDefault: async () => {}, start: () => engines[starts++]!}} />,
	);
	engines[0]!.emit({...READY, llm: 'offline'} as typeof READY);
	engines[0]!.emit({type: 'history', items: [...turn(1, 'Plan my Busan trip', 'c1'), ...turn(2, 'Budget under 500k', 'c2')], more: false});
	await frameWith(ui.lastFrame, 'On it: Budget under 500k');
	await type(ui.stdin, KEY.up);
	await frameWith(ui.lastFrame, '› Budget under 500k');
	await type(ui.stdin, KEY.up);
	await frameWith(ui.lastFrame, '› Plan my Busan trip');
	await type(ui.stdin, KEY.enter);
	assert.deepEqual(engines[0]!.sent, [{type: 'submit', text: 'Plan my Busan trip'}]);

	await type(ui.stdin, '/connect', KEY.enter);
	await frameWith(ui.lastFrame, 'Connect a model');
	await type(ui.stdin, KEY.enter);
	engines[1]!.emit(READY);
	await frameWith(ui.lastFrame, 'Connected');
	await type(ui.stdin, KEY.up, KEY.up, KEY.up); // /connect, Plan my Busan trip, Budget under 500k
	await frameWith(ui.lastFrame, '› Budget under 500k');
	ui.unmount();
});

test('history command loads older turns once and says when none are left', async () => {
	const engine = new FakeEngine();
	const ui = render(<App boot={{llm: 'offline'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />);
	engine.emit({...READY, llm: 'offline'} as typeof READY);
	engine.emit({type: 'history', items: turn(3, 'Newest request', 'c3'), more: true});
	await frameWith(ui.lastFrame, 'On it: Newest request');

	await type(ui.stdin, '/history 2', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'history', limit: 2});
	const page = {type: 'history' as const, items: [...turn(1, 'Oldest request', 'c1'), ...turn(2, 'Middle request', 'c2')], more: false, older: true};
	engine.emit(page);
	let f = await frameWith(ui.lastFrame, 'start of the conversation');
	assert.ok(f.indexOf('earlier turns') < f.indexOf('R1 › Oldest request'), f);
	assert.ok(f.indexOf('R1 › Oldest request') < f.indexOf('R2 › Middle request'), f);
	await type(ui.stdin, KEY.up, KEY.up, KEY.up); // /history 2, Newest request, Middle request
	await frameWith(ui.lastFrame, '› Middle request');
	await type(ui.stdin, '\u0015');

	engine.emit(page); // the same page again (a repeated command) draws nothing twice
	await type(ui.stdin, '/history', KEY.enter);
	assert.deepEqual(engine.sent.at(-1), {type: 'history', limit: 50});
	engine.emit({type: 'history', items: [], more: false, older: true});
	f = await frameWith(ui.lastFrame, 'No older turns.');
	assert.equal(f.split('R1 › Oldest request').length - 1, 1, `older page drawn twice:\n${f}`);

	await type(ui.stdin, '/history x', KEY.enter);
	await frameWith(ui.lastFrame, 'Usage: /history [N]');
	assert.equal(engine.sent.filter(c => c.type === 'history').length, 2);
	ui.unmount();
});

/** An app whose engines all quit slowly, and whose connection listing waits until the test lets it answer. */
function slowSetup() {
	const first = new FakeEngine(true);
	const engines = [first];
	const started: string[] = [];
	const listings: (() => void)[] = [];
	const ui = render(
		<App
			boot={{llm: 'offline'}}
			deps={{
				listConnections: () => new Promise(r => listings.push(() => r(auth()))),
				saveDefault: async () => {},
				start: l => {
					started.push(l);
					if (started.length === 1) return first;
					const e = new FakeEngine(true);
					engines.push(e);
					return e;
				},
			}}
		/>,
	);
	const answerListing = async (n: number) => {
		for (const end = Date.now() + 5000; listings.length < n; ) {
			if (Date.now() > end) throw new Error(`only ${listings.length} connection listings were asked for`);
			await new Promise(r => setTimeout(r, 20));
		}
		listings[n - 1]!();
		await frameWith(ui.lastFrame, 'Connect a model');
	};
	return {ui, engines, started, answerListing};
}

const settle = () => new Promise(r => setTimeout(r, 100));
const stale = (source: string) => ({type: 'answer' as const, kind: 'final' as const, text: `Stale answer from ${source}`, request: 'req.9', relation: '', relation_name: '', source, commit: `stale-${source}`});

test('slow stop: the next engine waits and the old engine stays off screen', async () => {
	const {ui, engines, started, answerListing} = slowSetup();
	engines[0]!.emit({...READY, llm: 'offline'} as typeof READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/connect', KEY.enter);
	await answerListing(1);
	await type(ui.stdin, KEY.enter); // claude-code
	await frameWith(ui.lastFrame, 'Starting the engine');
	await settle();
	assert.equal(engines[0]!.stopped, true);
	assert.deepEqual(started, ['offline'], 'the new engine started before the old one stopped');

	engines[0]!.emit({...READY, llm: 'old-engine'} as typeof READY);
	engines[0]!.emit(stale('old-engine'));
	engines[0]!.emit({type: 'tasks', open: [{n: 9, title: 'Old engine task', branch: 'req/9'}]});
	engines[0]!.emit({type: 'exit', code: 1, stderr: 'old engine crashed'});
	await settle();
	engines[0]!.release();
	await frameWith(ui.lastFrame, () => started.length === 2);
	assert.deepEqual(started, ['offline', 'claude-code']);
	engines[1]!.emit(READY);
	const f = await frameWith(ui.lastFrame, 'Connected');
	for (const bad of ['old-engine', 'Stale answer', 'Old engine task', 'engine stopped', 'old engine crashed']) assert.ok(!f.includes(bad), `"${bad}" from the old engine reached the screen:\n${f}`);
	assert.match(f, /claude-code · sonnet/);
	ui.unmount();
});

test('slow stop: two picks in a row start only the last connection', async () => {
	const {ui, engines, started, answerListing} = slowSetup();
	engines[0]!.emit({...READY, llm: 'offline'} as typeof READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/connect\r/connect\r'); // two /connect before the first listing answers
	await answerListing(1);
	await type(ui.stdin, KEY.down, KEY.enter); // codex
	await frameWith(ui.lastFrame, 'Starting the engine');
	await answerListing(2);
	await type(ui.stdin, KEY.enter); // claude-code
	await frameWith(ui.lastFrame, 'Starting the engine');
	await settle();
	assert.deepEqual(started, ['offline'], 'a pick started before the old engine stopped');

	engines[0]!.release();
	await frameWith(ui.lastFrame, () => started.length > 1);
	await settle();
	assert.deepEqual(started, ['offline', 'claude-code'], 'only the last pick may start');
	engines[1]!.emit(READY);
	const f = await frameWith(ui.lastFrame, 'Connected');
	assert.equal(f.split('Connected').length - 1, 1, f);
	assert.ok(!f.includes('codex'), f);
	ui.unmount();
});

test('slow stop: an engine replaced before it was ready never reaches the screen', async () => {
	const {ui, engines, started, answerListing} = slowSetup();
	engines[0]!.emit({...READY, llm: 'offline'} as typeof READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/connect\r/connect\r');
	await answerListing(1);
	await type(ui.stdin, KEY.down, KEY.enter); // codex
	await frameWith(ui.lastFrame, 'Starting the engine');
	engines[0]!.release();
	await frameWith(ui.lastFrame, () => started.length === 2);
	assert.deepEqual(started, ['offline', 'codex']);

	await answerListing(2);
	await type(ui.stdin, KEY.enter); // claude-code replaces codex before codex said ready
	await frameWith(ui.lastFrame, 'Starting the engine');
	assert.equal(engines[1]!.stopped, true);
	engines[1]!.emit({...READY, llm: 'codex', model: 'late-middle'} as typeof READY);
	engines[1]!.emit(stale('middle-engine'));
	await settle();
	assert.deepEqual(started, ['offline', 'codex'], 'the last pick started before the middle engine stopped');
	engines[1]!.release();
	await frameWith(ui.lastFrame, () => started.length === 3);
	engines[2]!.emit(READY);
	const f = await frameWith(ui.lastFrame, 'Connected');
	assert.equal(f.split('Connected').length - 1, 1, `more than one engine connected:\n${f}`);
	for (const bad of ['late-middle', 'Stale answer', 'middle-engine']) assert.ok(!f.includes(bad), `"${bad}" from the middle engine reached the screen:\n${f}`);
	assert.match(f, /claude-code · sonnet/);
	ui.unmount();
});

const ASKED = {n: 2, question: 'Should I apply this to the Busan trip plan in progress, or handle it separately?'};
const BUSAN = [{n: 1, title: 'Busan trip plan', branch: 'req/1'}];
const offline = (engines: FakeEngine[], lang?: string) => {
	let starts = 0;
	return render(
		<App boot={{llm: 'offline', lang}} deps={{listConnections: async () => auth('saved'), saveDefault: async () => {}, start: () => engines[starts++]!}} />,
	);
};
/** The line right above the prompt: the prompt's box is the last one that opens in the frame. */
const abovePrompt = (frame: string) => {
	const lines = frame.split('\n');
	return lines[lines.map(l => l.startsWith('╭')).lastIndexOf(true) - 1] ?? '';
};

test('shows the pending clarification above the prompt', async () => {
	// after a restart: ready carries the question git still waits on
	const restarted = new FakeEngine();
	let ui = offline([restarted]);
	restarted.emit({...READY, llm: 'offline', pending: ASKED} as typeof READY);
	let f = await frameWith(ui.lastFrame, 'Your next message answers the question about R2');
	assert.match(abovePrompt(f), /^ \? R2 Should I apply this to the Busan trip plan in progress, or handle it separately\?\s*$/);
	assert.match(f, /│ ↳ › +Your next message answers the question about R2/);
	assert.doesNotMatch(f, /Talk any time, even while it works/);
	ui.unmount();

	// asked while it runs: the tasks event brings it, under the open branch
	const live = new FakeEngine();
	ui = offline([live]);
	live.emit({...READY, llm: 'offline'} as typeof READY);
	f = await frameWith(ui.lastFrame, 'Talk any time, even while it works');
	assert.doesNotMatch(f, /\? R2|↳/);
	live.emit({type: 'tasks', open: BUSAN, pending: ASKED});
	f = await frameWith(ui.lastFrame, 'Your next message answers the question about R2');
	assert.match(abovePrompt(f), /^ \? R2 Should I apply this/);
	assert.ok(f.indexOf('req/1 Busan trip plan') < f.indexOf('? R2'), f);
	ui.unmount();

	// Korean chrome around a Korean question
	const ko = new FakeEngine();
	ui = offline([ko], 'ko');
	ko.emit({...READY, llm: 'offline', lang: 'ko', pending: {n: 3, question: '진행 중인 부산 출장 계획에 반영할까요, 따로 처리할까요?'}} as typeof READY);
	f = await frameWith(ui.lastFrame, '다음 메시지는 R3 질문의 답변으로 쓰입니다');
	assert.match(abovePrompt(f), /^ \? R3 진행 중인 부산 출장 계획에 반영할까요, 따로 처리할까요\?\s*$/);
	assert.doesNotMatch(f, /작업 중에도 언제든 말을 걸 수 있습니다/);
	ui.unmount();
});

test('clears the pending clarification once it is answered', async () => {
	const engines = [new FakeEngine(), new FakeEngine()];
	const ui = offline(engines);
	engines[0]!.emit({...READY, llm: 'offline', pending: ASKED} as typeof READY);
	engines[0]!.emit({type: 'tasks', open: BUSAN, pending: ASKED});
	await frameWith(ui.lastFrame, 'Your next message answers the question about R2');
	await type(ui.stdin, 'yes, apply it', KEY.enter);
	assert.deepEqual(engines[0]!.sent, [{type: 'submit', text: 'yes, apply it'}]);
	engines[0]!.emit({type: 'user', n: null, text: 'yes, apply it'});
	engines[0]!.emit({type: 'answer', kind: 'interim', text: "Got it, I'll apply it.", request: 'req.2', relation: 'k1', relation_name: 'supplement', source: 'req/1@1111111', commit: 'p1'});
	engines[0]!.emit({type: 'submitted'});
	engines[0]!.emit({type: 'tasks', open: BUSAN, pending: null});
	let f = await frameWith(ui.lastFrame, 'Talk any time, even while it works');
	assert.match(f, /↳ › yes, apply it/); // drawn as a reply, not as a new request
	assert.doesNotMatch(f, /\? R2|handle it separately|Your next message answers/);
	assert.match(f, /│ › +Talk any time, even while it works/);

	// asked again, then /connect: the old engine's question never stays over the new engine's prompt
	engines[0]!.emit({type: 'tasks', open: BUSAN, pending: {n: 3, question: 'Or handle this one separately?'}});
	await frameWith(ui.lastFrame, 'Your next message answers the question about R3');
	await type(ui.stdin, '/connect', KEY.enter);
	await frameWith(ui.lastFrame, 'Connect a model');
	await type(ui.stdin, KEY.enter);
	f = await frameWith(ui.lastFrame, 'Starting the engine');
	assert.doesNotMatch(f, /\? R3|Your next message answers/);
	engines[1]!.emit(READY);
	f = await frameWith(ui.lastFrame, 'Connected');
	assert.doesNotMatch(f, /\? R3|Your next message answers/);

	// a stopped engine takes no reply
	engines[1]!.emit({type: 'tasks', open: BUSAN, pending: ASKED});
	await frameWith(ui.lastFrame, 'Your next message answers the question about R2');
	engines[1]!.emit({type: 'exit', code: 1, stderr: ''});
	f = await frameWith(ui.lastFrame, 'The engine stopped');
	assert.doesNotMatch(f, /\? R2|Your next message answers/);
	ui.unmount();
});

test('renders the startup header with a G-shaped mark using a long dash instead of a diamond', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}}
		/>,
	);
	engine.emit(READY);
	const f = await frameWith(ui.lastFrame, 'Git Ontology Agent');
	assert.match(f, /●━━╮\s+Git Ontology Agent/);
	assert.match(f, /┃ ━━\s+every request is a branch, every answer is a merge/);
	assert.match(f, /●━━╯\s+claude-code/);
	assert.doesNotMatch(f, /◆/);
	ui.unmount();
});
