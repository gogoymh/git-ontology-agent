// /model and /effort (PRE-2325): the UI asks the engine with a tune command and draws its answer;
// the engine puts the value on the LLM its next call uses and saves it (tests/test_chat_model_effort.py).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import type {Command, TuneEvent} from '../engine.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

const MODELS = ['sonnet', 'opus', 'haiku', 'fable'];
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'];

/** What a real `goa serve` with claude-code answers a tune command with (goa/serve.py Server.tune). */
class TuningEngine extends FakeEngine {
	model = 'sonnet';
	effort = '';
	override send(cmd: Command) {
		super.send(cmd);
		if (cmd.type !== 'tune') return;
		const ask = 'model' in cmd ? 'model' : 'effort';
		const value = 'model' in cmd ? cmd.model : cmd.effort;
		let error = '';
		let changed: TuneEvent['changed'] = '';
		if (value) {
			const ok = ask === 'model' ? MODELS.includes(value) : EFFORTS.includes(value);
			if (!ok) error = `unknown ${ask} '${value}'`;
			else {
				this[ask] = value;
				changed = ask;
			}
		}
		setTimeout(() => this.emit({type: 'tune', llm: 'claude-code', model: this.model, models: MODELS, effort: this.effort, efforts: EFFORTS, ask, changed, error}), 0);
	}
}

function setup() {
	const engines: TuningEngine[] = [];
	const ui = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{
				listConnections: async () => auth(),
				saveDefault: async () => {},
				start: () => {
					const e = new TuningEngine();
					engines.push(e);
					return e;
				},
			}}
		/>,
	);
	return {ui, engines};
}

test('/model lists the choices with the current one, and the status line names model and effort', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit(READY);
	let f = await frameWith(ui.lastFrame, 'claude-code · sonnet · idle');
	assert.match(f, /\/model · \/effort/, 'the hints line names both');
	await type(ui.stdin, '/model', KEY.enter);
	f = await frameWith(ui.lastFrame, 'Models · claude-code');
	assert.deepEqual(engines[0]!.sent, [{type: 'tune', model: ''}]);
	for (const m of MODELS) assert.match(f, new RegExp(`[●○] ${m}`));
	assert.match(f, /● sonnet\s+current/);
	assert.doesNotMatch(f, /Unknown command/);
	ui.unmount();
});

test('/model opus switches: the next message goes after the switch, on opus', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/model opus', KEY.enter);
	let f = await frameWith(ui.lastFrame, '✓ claude-code · opus  from the next request');
	assert.match(f, /claude-code · opus · idle/);
	await type(ui.stdin, 'Plan my Busan business trip', KEY.enter);
	assert.deepEqual(engines[0]!.sent, [
		{type: 'tune', model: 'opus'},
		{type: 'submit', text: 'Plan my Busan business trip'},
	]);
	assert.equal(engines[0]!.model, 'opus', 'the engine runs its next call on opus');
	assert.doesNotMatch(f, /Unknown command/);
	ui.unmount();
});

test('/effort lists and /effort high switches', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/effort', KEY.enter);
	let f = await frameWith(ui.lastFrame, 'Effort · claude-code');
	for (const e of EFFORTS) assert.match(f, new RegExp(`○ ${e}`));
	await type(ui.stdin, '/effort high', KEY.enter);
	f = await frameWith(ui.lastFrame, '✓ claude-code · sonnet · effort high');
	assert.match(f, /claude-code · sonnet · effort high · idle/);
	assert.deepEqual(engines[0]!.sent.at(-1), {type: 'tune', effort: 'high'});
	assert.doesNotMatch(f, /Unknown command/);
	ui.unmount();
});

test('an invalid value gets a usage line and changes nothing', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/model gpt-9', KEY.enter);
	let f = await frameWith(ui.lastFrame, 'Usage: /model [name], one of sonnet, opus, haiku, fable.');
	await type(ui.stdin, '/effort turbo', KEY.enter);
	f = await frameWith(ui.lastFrame, 'Usage: /effort [level], one of low, medium, high, xhigh, max.');
	assert.match(f, /claude-code · sonnet · idle/);
	assert.equal(engines[0]!.model, 'sonnet');
	assert.doesNotMatch(f, /Unknown command/);
	ui.unmount();
});

test('a restored model and effort show in the status line, and /help lists both', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit({...READY, model: 'opus', effort: 'max'} as typeof READY);
	await frameWith(ui.lastFrame, 'claude-code · opus · effort max · idle');
	await type(ui.stdin, '/help', KEY.enter);
	const f = await frameWith(ui.lastFrame, '/effort    list effort levels');
	assert.match(f, /\/model {5}list models/);
	ui.unmount();
});

test('a Korean session (ready.lang=ko, no boot lang) answers /model and /effort in Korean', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit({...READY, lang: 'ko'} as typeof READY);
	await frameWith(ui.lastFrame, '대기 중');
	await type(ui.stdin, '/model', KEY.enter);
	let f = await frameWith(ui.lastFrame, '모델 · claude-code');
	assert.match(f, /● sonnet\s+현재/);
	assert.doesNotMatch(f, /Models ·|current/);
	await type(ui.stdin, '/effort high', KEY.enter);
	f = await frameWith(ui.lastFrame, '다음 요청부터 적용');
	assert.match(f, /claude-code · sonnet · 노력 high · 대기 중/);
	ui.unmount();
});

test('/model or /effort with extra words is refused with the usage line, not cut to the first word', async () => {
	const {ui, engines} = setup();
	engines[0]!.emit(READY);
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/model opus extra', KEY.enter);
	let f = await frameWith(ui.lastFrame, 'Usage: /model [name]');
	assert.deepEqual(engines[0]!.sent, [{type: 'tune', model: 'opus extra'}]);
	assert.equal(engines[0]!.model, 'sonnet');
	await type(ui.stdin, '/effort high now', KEY.enter);
	f = await frameWith(ui.lastFrame, 'Usage: /effort [level]');
	assert.equal(engines[0]!.effort, '');
	assert.match(f, /claude-code · sonnet · idle/);
	assert.doesNotMatch(f, /✓/);
	ui.unmount();
});
