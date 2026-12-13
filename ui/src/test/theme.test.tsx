// Dark and light (white) mode theme tests for GOA terminal UI (PRE-3135):
//   - WCAG AA >= 4.5:1 contrast for every dark and light palette token;
//   - COLORFGBG, env, saved ready.theme, and live DEC 2031/997 + OSC 11 terminal detection;
//   - /theme slash command, interactive ThemePicker (en & ko, zero narrow-width overflow), and live redraws.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {PassThrough} from 'node:stream';
import {fileURLToPath} from 'node:url';
import {dirname, join} from 'node:path';
import {render} from 'ink-testing-library';
import {renderToString} from 'ink';
import {App} from '../app.js';
import {Header, ThemePicker} from '../components.js';
import type {Ready} from '../engine.js';
import {strings} from '../i18n.js';
import {MarkdownText, displayWidth} from '../markdown.js';
import {
	DARK_PALETTE,
	DEC_COLOR_SCHEME_DISABLE,
	DEC_COLOR_SCHEME_ENABLE,
	DEC_COLOR_SCHEME_QUERY,
	LIGHT_PALETTE,
	OSC_BG_QUERY,
	ThemeProvider,
	createThemeSubscription,
	detectEnvTheme,
	detectFromColorFgBg,
	normalizeThemeMode,
	parseColorSchemeReply,
	resolveTheme,
	stripColorSchemeReplies,
	type ResolvedTheme,
} from '../theme.js';
import {FakeEngine, KEY, READY, auth, frameWith, type} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

const stripAnsi = (s: string) => s.replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, '');

function luminance(hex: string): number {
	const h = hex.replace(/^#/, '');
	const [r, g, b] = [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255) as [number, number, number];
	const lin = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
	return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

function contrast(a: string, b: string): number {
	const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
	return (hi + 0.05) / (lo + 0.05);
}

test('every dark and light palette token meets WCAG AA 4.5:1 contrast on its target background', () => {
	assert.deepEqual(Object.keys(DARK_PALETTE).sort(), Object.keys(LIGHT_PALETTE).sort());
	for (const [name, hex] of Object.entries(DARK_PALETTE)) {
		assert.match(hex, /^#[0-9a-f]{6}$/i, `dark.${name} must be a 6-digit hex color`);
		assert.ok(contrast(hex, '#151619') >= 4.5, `dark.${name} (${hex}) contrast on #151619 = ${contrast(hex, '#151619').toFixed(2)}`);
		assert.ok(contrast(hex, '#000000') >= 4.5, `dark.${name} (${hex}) contrast on #000000 = ${contrast(hex, '#000000').toFixed(2)}`);
	}
	for (const [name, hex] of Object.entries(LIGHT_PALETTE)) {
		assert.match(hex, /^#[0-9a-f]{6}$/i, `light.${name} must be a 6-digit hex color`);
		assert.ok(contrast(hex, '#FFFFFF') >= 4.5, `light.${name} (${hex}) contrast on #FFFFFF = ${contrast(hex, '#FFFFFF').toFixed(2)}`);
		assert.ok(contrast(hex, '#F5F6F8') >= 4.5, `light.${name} (${hex}) contrast on #F5F6F8 = ${contrast(hex, '#F5F6F8').toFixed(2)}`);
	}
	assert.notEqual(DARK_PALETTE.accent, LIGHT_PALETTE.accent);
	assert.notEqual(DARK_PALETTE.code, LIGHT_PALETTE.code);
	assert.notEqual(DARK_PALETTE.link, LIGHT_PALETTE.link);
	assert.notEqual(DARK_PALETTE.muted, LIGHT_PALETTE.muted);
});

test('normalizeThemeMode, COLORFGBG, env hints, and resolveTheme priority', () => {
	assert.equal(normalizeThemeMode('auto'), 'auto');
	assert.equal(normalizeThemeMode('system'), 'auto');
	assert.equal(normalizeThemeMode('DARK'), 'dark');
	assert.equal(normalizeThemeMode('light'), 'light');
	assert.equal(normalizeThemeMode('white'), 'light');
	assert.equal(normalizeThemeMode('neon'), null);
	assert.equal(normalizeThemeMode(''), null);

	assert.equal(detectFromColorFgBg('15;0'), 'dark');
	assert.equal(detectFromColorFgBg('0;15'), 'light');
	assert.equal(detectFromColorFgBg('15;default;0'), 'dark');
	assert.equal(detectFromColorFgBg('0;default;15'), 'light');
	assert.equal(detectFromColorFgBg('default;default'), null);

	assert.equal(detectEnvTheme({COLORFGBG: '0;15'}), 'light');
	assert.equal(detectEnvTheme({COLORFGBG: '15;0'}), 'dark');
	assert.equal(detectEnvTheme({TERM_BACKGROUND: 'light'}), 'light');
	assert.equal(detectEnvTheme({BAT_THEME: 'GitHub-Light'}), 'light');

	assert.equal(resolveTheme('dark', 'light', {COLORFGBG: '0;15'}), 'dark');
	assert.equal(resolveTheme('light', 'dark', {COLORFGBG: '15;0'}), 'light');
	assert.equal(resolveTheme('auto', 'light', {COLORFGBG: '15;0'}), 'light');
	assert.equal(resolveTheme('auto', null, {COLORFGBG: '0;15'}), 'light');
	assert.equal(resolveTheme('auto', null, {}), 'dark');
});

test('parseColorSchemeReply and stripColorSchemeReplies handle DEC 997, OSC 11, chunk splits, and normal input', () => {
	assert.equal(parseColorSchemeReply('\x1b[?997;1n'), 'dark');
	assert.equal(parseColorSchemeReply('\x1b[?997;2n'), 'light');
	assert.equal(parseColorSchemeReply('\x1b]11;rgb:1515/1616/1919\x07'), 'dark');
	assert.equal(parseColorSchemeReply('\x1b]11;rgb:ffff/ffff/ffff\x1b\\'), 'light');
	assert.equal(parseColorSchemeReply('\x1b[A'), null);

	// Split every byte boundary of DEC 997 and OSC 11 interleaved with normal keys and arrow keys
	for (const [reply, want] of [
		['\x1b[?997;2n', 'light'],
		['\x1b[?997;1n', 'dark'],
		['\x1b]11;rgb:ffff/ffff/ffff\x07', 'light'],
		['\x1b]11;rgb:1515/1616/1919\x1b\\', 'dark'],
	] as const) {
		const stream = `hi${reply}\x1b[Aok`;
		for (let cut = 1; cut < stream.length; cut++) {
			const r1 = stripColorSchemeReplies(stream.slice(0, cut), '');
			const r2 = stripColorSchemeReplies(stream.slice(cut), r1.carry);
			assert.equal(r2.carry, '', `cut=${cut} left carry`);
			assert.equal(r1.pass + r2.pass, 'hi\x1b[Aok', `cut=${cut} corrupted pass-through input`);
			assert.deepEqual([...r1.schemes, ...r2.schemes], [want], `cut=${cut} missed scheme`);
		}
	}
});

test('createThemeSubscription sends DEC 2031/996/OSC 11 probes, strips replies, notifies live, and cleans up on close', async () => {
	const rawIn = new PassThrough();
	const rawOut = new PassThrough();
	Object.assign(rawIn, {isTTY: true, isRaw: false, setRawMode: () => rawIn});
	Object.assign(rawOut, {isTTY: true});

	let outText = '';
	rawOut.on('data', chunk => {
		outText += chunk.toString('utf8');
	});

	const sub = createThemeSubscription(
		rawIn as unknown as NodeJS.ReadStream,
		rawOut as unknown as NodeJS.WriteStream,
		15,
	);
	assert.equal(outText, DEC_COLOR_SCHEME_ENABLE + DEC_COLOR_SCHEME_QUERY + OSC_BG_QUERY);

	const seen: ResolvedTheme[] = [];
	const unsub = sub.subscribe(s => seen.push(s));
	let passed = '';
	sub.stdin.on('data', chunk => {
		passed += chunk.toString('utf8');
	});

	rawIn.write('abc\x1b[?997;2ndef\x1b]11;rgb:1515/1616/1919\x07ghi');
	await new Promise(r => setTimeout(r, 25));
	assert.deepEqual(seen, ['light', 'dark']);
	assert.equal(passed, 'abcdefghi');
	assert.equal(sub.getLatest(), 'dark');

	// Lone Escape key flushes cleanly after flushDelayMs
	rawIn.write('\x1b');
	await new Promise(r => setTimeout(r, 35));
	assert.equal(passed, 'abcdefghi\x1b');

	unsub();
	sub.close();
	assert.ok(outText.endsWith(DEC_COLOR_SCHEME_DISABLE));
});

test('Header and MarkdownText render cleanly under both Dark and Light ThemeProvider', () => {
	const t = strings('en');
	const ready = READY as Ready;
	const darkHeader = renderToString(
		<ThemeProvider mode="dark" resolved="dark">
			<Header ready={ready} t={t} first />
		</ThemeProvider>,
		{columns: 72},
	);
	const lightHeader = renderToString(
		<ThemeProvider mode="light" resolved="light">
			<Header ready={ready} t={t} first />
		</ThemeProvider>,
		{columns: 72},
	);
	assert.match(stripAnsi(darkHeader), /Git Ontology Agent/);
	assert.match(stripAnsi(lightHeader), /Git Ontology Agent/);

	const md = '## Heading\n- `code` and [link](https://example.com)\n> quote';
	const lightMd = renderToString(
		<ThemeProvider mode="light" resolved="light">
			<MarkdownText text={md} />
		</ThemeProvider>,
		{columns: 60},
	);
	assert.match(stripAnsi(lightMd), /Heading/);
	assert.match(stripAnsi(lightMd), /code/);
	assert.match(stripAnsi(lightMd), /link \(https:\/\/example\.com\)/);
});

test('/theme command, interactive ThemePicker, saved ready.theme, and live terminal switch in App', async () => {
	const engine = new FakeEngine();
	const schemeHook: {push?: (s: ResolvedTheme) => void} = {};
	const ui = render(
		<App
			boot={{llm: 'claude-code', terminalTheme: 'light'}}
			deps={{
				listConnections: async () => auth(),
				saveDefault: async () => {},
				subscribeTerminalTheme: fn => {
					schemeHook.push = fn;
					return () => {
						schemeHook.push = undefined;
					};
				},
				start: () => engine,
			}}
		/>,
	);

	// Ready with default auto mode resolves to light from terminalTheme
	engine.emit({...(READY as Ready), theme: 'auto'});
	await frameWith(ui.lastFrame, 'Git Ontology Agent');

	// /status reports active light theme (auto)
	await type(ui.stdin, '/status', KEY.enter);
	engine.emit({
		type: 'status',
		version: '0.1.0',
		llm: 'claude-code',
		model: 'sonnet',
		effort: 'medium',
		decision: 'llm/claude-code',
		lang: 'en',
		theme: 'auto',
		repo: '/tmp/x/.goa',
		workspace: '/tmp/project',
		writes: true,
		agents_md: [],
		skills: ['llm'],
		requests: 0,
		claims: {total: 0, confirmed: 0, in_progress: 0, conflict: 0, invalid: 0, superseded: 0},
		open: [],
		cancelled: [],
		pending: null,
		policy: {relation_confidence: 0.8, intent_change: 0.7},
		head: 'abcdef1',
	});
	let f = await frameWith(ui.lastFrame, 'Theme: light (white mode) (auto)');
	assert.match(stripAnsi(f), /Theme: light \(white mode\) \(auto\)/);

	// Live terminal notification flips auto mode from light -> dark
	assert.ok(schemeHook.push, 'App subscribed to terminal theme changes');
	schemeHook.push('dark');
	await type(ui.stdin, '/status', KEY.enter);
	engine.emit({
		type: 'status',
		version: '0.1.0',
		llm: 'claude-code',
		model: 'sonnet',
		effort: 'medium',
		decision: 'llm/claude-code',
		lang: 'en',
		theme: 'auto',
		repo: '/tmp/x/.goa',
		workspace: '/tmp/project',
		writes: true,
		agents_md: [],
		skills: ['llm'],
		requests: 0,
		claims: {total: 0, confirmed: 0, in_progress: 0, conflict: 0, invalid: 0, superseded: 0},
		open: [],
		cancelled: [],
		pending: null,
		policy: {relation_confidence: 0.8, intent_change: 0.7},
		head: 'abcdef1',
	});
	await frameWith(ui.lastFrame, 'Theme: dark (auto)');

	// /theme opens interactive picker; moving down twice picks light and sends {type: 'theme', mode: 'light'}
	await type(ui.stdin, '/theme', KEY.enter);
	f = await frameWith(ui.lastFrame, '◆ Theme');
	assert.match(stripAnsi(f), /❯ ● auto/);
	await type(ui.stdin, KEY.down, KEY.down, KEY.enter);
	await frameWith(ui.lastFrame, '✓ Theme set to light');
	assert.deepEqual(engine.sent.at(-1), {type: 'theme', mode: 'light'});

	// Explicit /theme dark and /theme white (alias -> light) and invalid usage
	await type(ui.stdin, '/theme dark', KEY.enter);
	await frameWith(ui.lastFrame, '✓ Theme set to dark');
	assert.deepEqual(engine.sent.at(-1), {type: 'theme', mode: 'dark'});

	await type(ui.stdin, '/theme white', KEY.enter);
	await frameWith(ui.lastFrame, '✓ Theme set to light');
	assert.deepEqual(engine.sent.at(-1), {type: 'theme', mode: 'light'});

	await type(ui.stdin, '/theme invalid', KEY.enter);
	await frameWith(ui.lastFrame, 'Usage: /theme [auto|dark|light].');

	ui.unmount();
});

test('ThemePicker renders Korean labels and stays within narrow 50-column terminal width', () => {
	const t = strings('ko');
	const out = renderToString(
		<ThemeProvider mode="light" resolved="light">
			<ThemePicker current="light" resolved="light" t={t} onPick={() => {}} onCancel={() => {}} />
		</ThemeProvider>,
		{columns: 50},
	);
	const plain = stripAnsi(out);
	assert.match(plain, /◆ 테마 · 화이트 모드/);
	assert.match(plain, /화이트 모드/);
	assert.match(plain, /다크 모드/);
	for (const line of plain.split('\n')) {
		assert.ok(displayWidth(line) <= 50, `ThemePicker line overflowed 50 cols: ${line}`);
	}
});

test('saved ready.theme restores light mode on boot and explicit boot.theme wins over ready.theme', async () => {
	const engine = new FakeEngine();
	const ui = render(
		<App
			boot={{llm: 'claude-code', terminalTheme: 'dark'}}
			deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine}}
		/>,
	);
	engine.emit({...(READY as Ready), theme: 'light'});
	await frameWith(ui.lastFrame, 'Git Ontology Agent');
	await type(ui.stdin, '/status', KEY.enter);
	engine.emit({
		type: 'status',
		version: '0.1.0',
		llm: 'claude-code',
		model: 'sonnet',
		effort: 'medium',
		decision: 'llm/claude-code',
		lang: 'en',
		theme: 'light',
		repo: '/tmp/x/.goa',
		workspace: '/tmp/project',
		writes: true,
		agents_md: [],
		skills: ['llm'],
		requests: 0,
		claims: {total: 0, confirmed: 0, in_progress: 0, conflict: 0, invalid: 0, superseded: 0},
		open: [],
		cancelled: [],
		pending: null,
		policy: {relation_confidence: 0.8, intent_change: 0.7},
		head: 'abcdef1',
	});
	await frameWith(ui.lastFrame, 'Theme: light (white mode)');
	ui.unmount();

	const engine2 = new FakeEngine();
	const ui2 = render(
		<App
			boot={{llm: 'claude-code', theme: 'dark', terminalTheme: 'light'}}
			deps={{listConnections: async () => auth(), saveDefault: async () => {}, start: () => engine2}}
		/>,
	);
	engine2.emit({...(READY as Ready), theme: 'light'});
	await frameWith(ui2.lastFrame, 'Git Ontology Agent');
	await type(ui2.stdin, '/status', KEY.enter);
	engine2.emit({
		type: 'status',
		version: '0.1.0',
		llm: 'claude-code',
		model: 'sonnet',
		effort: 'medium',
		decision: 'llm/claude-code',
		lang: 'en',
		theme: 'light',
		repo: '/tmp/x/.goa',
		workspace: '/tmp/project',
		writes: true,
		agents_md: [],
		skills: ['llm'],
		requests: 0,
		claims: {total: 0, confirmed: 0, in_progress: 0, conflict: 0, invalid: 0, superseded: 0},
		open: [],
		cancelled: [],
		pending: null,
		policy: {relation_confidence: 0.8, intent_change: 0.7},
		head: 'abcdef1',
	});
	await frameWith(ui2.lastFrame, 'Theme: dark');
	ui2.unmount();
});

test('Ink emits distinct 24-bit RGB ANSI codes for Dark vs Light mode under truecolor', () => {
	const distDir = join(dirname(fileURLToPath(import.meta.url)), '..');
	const script = `
		import React from 'react';
		import {renderToString} from 'ink';
		import {ThemeProvider} from ${JSON.stringify(join(distDir, 'theme.js'))};
		import {MarkdownText} from ${JSON.stringify(join(distDir, 'markdown.js'))};
		const md = '## Title\\n- \`code\` [link](https://example.com)';
		const dark = renderToString(React.createElement(ThemeProvider, {mode: 'dark', resolved: 'dark'}, React.createElement(MarkdownText, {text: md})), {columns: 60});
		const light = renderToString(React.createElement(ThemeProvider, {mode: 'light', resolved: 'light'}, React.createElement(MarkdownText, {text: md})), {columns: 60});
		console.log(JSON.stringify({dark, light}));
	`;
	const raw = execFileSync(process.execPath, ['--input-type=module', '-e', script], {
		env: {...process.env, FORCE_COLOR: '3', COLORTERM: 'truecolor'},
		encoding: 'utf8',
	});
	const {dark, light} = JSON.parse(raw) as {dark: string; light: string};
	assert.match(dark, /38;2;155;130;255/, 'dark heading accent #9b82ff');
	assert.match(dark, /38;2;56;189;248/, 'dark inline code #38bdf8');
	assert.match(light, /38;2;91;60;230/, 'light heading accent #5b3ce6');
	assert.match(light, /38;2;3;105;161/, 'light inline code #0369a1');
	assert.doesNotMatch(light, /38;2;56;189;248/, 'light mode never leaks dark sky-blue code color');
});
