import assert from 'node:assert/strict';
import test from 'node:test';
import {render} from 'ink-testing-library';
import {App} from '../app.js';
import type {Command, TuneEvent} from '../engine.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

const MODELS = ['sonnet', 'opus', 'haiku', 'fable'];
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'];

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
		setTimeout(
			() => this.emit({type: 'tune', llm: 'claude-code', model: this.model, models: MODELS, effort: this.effort, efforts: EFFORTS, ask, changed, error}),
			0,
		);
	}
}

test('Korean session (ready.lang=ko without boot.lang) renders /model and /effort responses in Korean', async () => {
	const prevLang = process.env['LANG'];
	const prevGoaLang = process.env['GOA_LANG'];
	const prevLcAll = process.env['LC_ALL'];
	process.env['LANG'] = 'en_US.UTF-8';
	delete process.env['GOA_LANG'];
	delete process.env['LC_ALL'];
	try {
		const engine = new TuningEngine();
		const ui = render(
			<App
				boot={{llm: 'claude-code'}}
				deps={{
					listConnections: async () => auth(),
					saveDefault: async () => {},
					start: () => engine,
				}}
			/>,
		);
		engine.emit({...READY, lang: 'ko'} as typeof READY);
		await frameWith(ui.lastFrame, '대기 중');

		await type(ui.stdin, '/model', KEY.enter);
		const listFrame = await frameWith(ui.lastFrame, 'claude-code');
		// Wait a tick for tune event to be rendered
		await new Promise(r => setTimeout(r, 50));
		const afterList = ui.lastFrame() ?? listFrame;
		assert.match(afterList, /모델 · claude-code/, `expected Korean title, got:\n${afterList}`);
		assert.match(afterList, /● sonnet\s+현재/, `expected Korean '현재', got:\n${afterList}`);

		await type(ui.stdin, '/effort high', KEY.enter);
		await new Promise(r => setTimeout(r, 50));
		const afterEffort = ui.lastFrame() ?? '';
		assert.match(afterEffort, /✓ claude-code · sonnet · 노력 high\s+다음 요청부터 적용/, `expected Korean confirmation, got:\n${afterEffort}`);

		ui.unmount();
	} finally {
		if (prevLang === undefined) delete process.env['LANG'];
		else process.env['LANG'] = prevLang;
		if (prevGoaLang === undefined) delete process.env['GOA_LANG'];
		else process.env['GOA_LANG'] = prevGoaLang;
		if (prevLcAll === undefined) delete process.env['LC_ALL'];
		else process.env['LC_ALL'] = prevLcAll;
	}
});

test('/model with extra trailing tokens is rejected instead of silently accepted', async () => {
	const engine = new TuningEngine();
	const ui = render(
		<App
			boot={{llm: 'claude-code', lang: 'en'}}
			deps={{
				listConnections: async () => auth(),
				saveDefault: async () => {},
				start: () => engine,
			}}
		/>,
	);
	engine.emit(READY);
	await frameWith(ui.lastFrame, 'claude-code · sonnet · idle');
	await type(ui.stdin, '/model opus extra', KEY.enter);
	await new Promise(r => setTimeout(r, 50));
	const f = ui.lastFrame() ?? '';
	assert.equal(engine.model, 'sonnet', `extra token should be refused, not switch to opus; frame:\n${f}`);
	assert.match(f, /Usage: \/model/, `expected usage error, got:\n${f}`);
	ui.unmount();
});
