// Slash autocomplete, Ctrl+P Command Palette, Ctrl shortcuts, multiline input, and 3-dot wave loader.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import {WAVE_FRAMES} from '../components.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

const CTRL = {
	p: '\u0010',
	l: '\u000c',
	o: '\u000f',
	g: '\u0007',
	t: '\u0014',
	j: '\u000a',
	tab: '\t',
	esc: '\u001b',
};

test('typing / opens live slash autocomplete, Tab completes, and arrows pick a command', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, '/st');
	let f = await frameWith(ui.lastFrame, 'tab complete');
	assert.match(f, /\/state/);
	assert.match(f, /\/status/);
	assert.match(f, /\/stop/);

	// Move down to second match and press Enter
	await type(ui.stdin, KEY.down, KEY.enter);
	await new Promise(r => setTimeout(r, 80));
	assert.ok(
		engine.sent.some(c => c.type === 'status' || c.type === 'state' || c.type === 'stop'),
		`expected slash autocomplete command to fire: ${JSON.stringify(engine.sent)}`,
	);

	// Tab completes prefix into input
	await type(ui.stdin, '/br', CTRL.tab);
	f = await frameWith(ui.lastFrame, '› /branches');
	await type(ui.stdin, KEY.enter);
	assert.equal(engine.sent.at(-1)?.type, 'branches');
	ui.unmount();
});

test('Ctrl+P opens fuzzy Command Palette and runs the selected command; Esc closes it', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, CTRL.p);
	let f = await frameWith(ui.lastFrame, 'Command Palette');
	assert.match(f, /Type to filter commands/);

	// Filter for "diff" and press Enter
	await type(ui.stdin, 'diff');
	f = await frameWith(ui.lastFrame, /❯ \/diff/);
	await type(ui.stdin, KEY.enter);
	await new Promise(r => setTimeout(r, 80));
	assert.deepEqual(engine.sent.at(-1), {type: 'diff', ref: ''});

	// Open palette again via /palette and close with Esc
	await type(ui.stdin, '/palette', KEY.enter);
	await frameWith(ui.lastFrame, 'Command Palette');
	await type(ui.stdin, CTRL.esc);
	await frameWith(ui.lastFrame, 'Talk any time');
	ui.unmount();
});

test('Ctrl shortcuts trigger /model, /verbose, /log, and /state directly', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	await type(ui.stdin, CTRL.t);
	assert.deepEqual(engine.sent.at(-1), {type: 'state', ref: 'main'});

	await type(ui.stdin, CTRL.g);
	assert.deepEqual(engine.sent.at(-1), {type: 'log'});

	await type(ui.stdin, CTRL.l);
	assert.deepEqual(engine.sent.at(-1), {type: 'tune', model: ''});

	await type(ui.stdin, CTRL.o);
	await frameWith(ui.lastFrame, 'Verbose step trace enabled');
	ui.unmount();
});

test('Ctrl+J and Shift+Enter insert a newline in the prompt and submit multiline messages', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	try {
		engine.emit(READY);
		await frameWith(ui.lastFrame, 'Git Ontology Agent');

		await type(ui.stdin, 'first line', CTRL.j, 'second line');
		const f = await frameWith(ui.lastFrame, 'second line');
		assert.match(f, /first line/);
		assert.equal(engine.sent.length, 0, 'Ctrl+J must insert a newline without submitting');

		await type(ui.stdin, KEY.enter);
		assert.deepEqual(engine.sent, [{type: 'submit', text: 'first line\nsecond line'}]);

		// Kitty Shift+Enter (\x1b[13;2u) also inserts a newline
		await type(ui.stdin, 'alpha', '\u001b[13;2u', 'beta', KEY.enter);
		assert.deepEqual(engine.sent.at(-1), {type: 'submit', text: 'alpha\nbeta'});
	} finally {
		ui.unmount();
	}
});

test('loading indicator uses a calm 3-dot wave instead of a rotating braille ring', async () => {
	assert.deepEqual(WAVE_FRAMES, ['●··', '·●·', '··●', '·●·']);
	const engine = new FakeEngine();
	const ui = render(
		<App boot={{llm: 'claude-code'}} deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}} />,
	);
	const f = await frameWith(ui.lastFrame, 'Starting the engine');
	assert.match(f, /(●··|·●·|··●)/, `expected 3-dot wave indicator:\n${f}`);
	assert.doesNotMatch(f, /[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]/, `rotating braille spinner must not appear:\n${f}`);
	ui.unmount();
});
