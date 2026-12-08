// Answers, user turns and headers in Static stay within the terminal width with no stray wrap indent (PRE-2641).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {Static, render, renderToString} from 'ink';
import {App} from '../app.js';
import {AnswerLine, Header, Note, UserLine} from '../components.js';
import type {AnswerEvent, Ready} from '../engine.js';
import {strings} from '../i18n.js';
import {FakeEngine, READY, auth, frameWith} from './helpers.js';

const ready = READY as Ready;

const SAMPLE_TEXT =
	'Preconquer는 Goyodrive의 데스크톱 앱(비공개 독점 라이선스, 상업 판매 목표, 슬로건 "End to end workplace for AI Agent")으로, Claude Code·Codex·Antigravity·Grok·Muse 에이전트를 각자 git worktree에서 동시에 돌리고, 완료 기준 검사(Auto 모드면 기준은 에이전트가 정함)를 모두 통과하면 `preconquer-<GitHub 로그인>` 브랜치에 병합하며(실패하면 같은 세션에 돌려보내고, `main`은 원할 때나 매일 02:00에 반영), 브라우저·컴퓨터 사용, 메신저·문서·이슈·CRM·캘린더, 예약 워크플로, 암호화 보관함, 아이폰 연동, 자동 업데이트도 제공합니다.\n\n' +
	'실행은 `./scripts/make-app.sh` 후 `open build/Preconquer.app`, 개발 모드는 `cd desktop && npm ci && npx tauri dev`, 코어 검사는 `sh scripts/check-desktop.sh core`이며, CLAUDE.md상 새 데스크톱 개발은 `desktop/`에서만 하고(새 Swift Mac 코드 금지) GitHub 글은 영어로 쓰며 사용자 경험, 메모리·속도 효율, 포커스를 뺏지 않는 테스트를 중시합니다.';

const SAMPLE_ANSWER: AnswerEvent = {
	type: 'answer',
	kind: 'final',
	text: SAMPLE_TEXT,
	request: 'req/1',
	relation: '',
	relation_name: '',
	source: 'main@d0fc15c',
	commit: 'd0fc15c',
};

const stripAnsi = (s: string) => s.replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, '');

/** Display columns of a terminal line (East Asian wide characters take 2 columns). */
function displayWidth(line: string): number {
	let w = 0;
	for (const ch of stripAnsi(line)) {
		const cp = ch.codePointAt(0) ?? 0;
		const wide =
			(cp >= 0x1100 && cp <= 0x115f) ||
			(cp >= 0x2e80 && cp <= 0xa4cf) ||
			(cp >= 0xac00 && cp <= 0xd7a3) ||
			(cp >= 0xf900 && cp <= 0xfaff) ||
			(cp >= 0xfe10 && cp <= 0xfe6f) ||
			(cp >= 0xff01 && cp <= 0xff60) ||
			(cp >= 0xffe0 && cp <= 0xffe6);
		w += wide ? 2 : 1;
	}
	return w;
}

/** Minimal writable stdout with a fixed column width for testing the full App layout. */
class FixedStdout extends EventEmitter {
	frames: string[] = [];
	isTTY = true;
	constructor(public columns: number, public rows = 40) {
		super();
	}
	write(chunk: string) {
		this.frames.push(chunk);
		return true;
	}
}

test('answers wrap inside Static without overflowing terminal width', async () => {
	// Test full App rendering at 82 columns (the width where the original Static overflow reproduced).
	const eng = new FakeEngine();
	const stdout = new FixedStdout(82);
	const stdin = Object.assign(new EventEmitter(), {
		isTTY: true,
		setRawMode() {},
		resume() {},
		pause() {},
		ref() {},
		unref() {},
		read() {
			return null;
		},
	});
	const app = render(
		<App
			boot={{llm: 'claude-code'}}
			deps={{listConnections: async () => auth('saved'), saveDefault: async () => {}, start: () => eng}}
		/>,
		{
			stdout: stdout as unknown as NodeJS.WriteStream,
			stdin: stdin as unknown as NodeJS.ReadStream,
			exitOnCtrlC: false,
		},
	);
	try {
		eng.emit(ready);
		eng.emit(SAMPLE_ANSWER);
		await frameWith(() => stdout.frames.join(''), 'main@d0fc15c');
		const rendered = stripAnsi(stdout.frames.join(''));
		assert.match(rendered, /Preconquer는/);
		assert.match(rendered, /중시합니다\./);
		for (const line of rendered.split('\n')) {
			assert.ok(displayWidth(line) <= 82, `App line exceeded 82 cols (${displayWidth(line)}): ${JSON.stringify(line)}`);
		}
	} finally {
		app.unmount();
	}

	// Sweep Static + AnswerLine across narrow and typical widths.
	for (const cols of [40, 60, 80, 82, 83, 84, 100]) {
		const out = renderToString(
			<Static items={[SAMPLE_ANSWER]} style={{width: '100%'}}>
				{(item, i) => <AnswerLine key={i} a={item} t={strings('en')} />}
			</Static>,
			{columns: cols},
		);
		for (const line of out.split('\n')) {
			assert.ok(displayWidth(line) <= cols, `AnswerLine at ${cols} cols exceeded width (${displayWidth(line)}): ${JSON.stringify(line)}`);
		}
	}
});

test('wrapped lines have no stray leading space and keep paragraph breaks', () => {
	for (const cols of [40, 60, 80, 82, 83, 84]) {
		const out = renderToString(
			<Static items={[SAMPLE_ANSWER]} style={{width: '100%'}}>
				{(item, i) => <AnswerLine key={i} a={item} t={strings('en')} />}
			</Static>,
			{columns: cols},
		);
		const lines = out.split('\n').map(stripAnsi);
		// Every continuation text line starts at column 5 (paddingLeft=3 + marker width=2), never column 6+.
		for (const line of lines.slice(1)) {
			assert.doesNotMatch(line, /^ {6,}\S/, `stray leading space at ${cols} cols: ${JSON.stringify(line)}`);
		}
		// The blank line between the two paragraphs stays intact.
		const blankIdx = lines.findIndex((l, idx) => idx > 0 && idx < lines.length - 1 && l.trim() === '');
		assert.ok(blankIdx > 0, `expected blank line between paragraphs at ${cols} cols`);
	}

	// Intentional paragraph-initial indentation (such as /model choices) is preserved.
	const choices = 'Models · claude-code\n  ● sonnet  current\n  ○ opus';
	const noteOut = renderToString(
		<Static items={[choices]} style={{width: '100%'}}>
			{(text, i) => <Note key={i} text={text} />}
		</Static>,
		{columns: 60},
	);
	const noteLines = noteOut.split('\n').map(stripAnsi);
	assert.ok(noteLines.some(l => l.startsWith('     ● sonnet')), `expected preserved list indent in Note:\n${noteOut}`);
	assert.ok(noteLines.some(l => l.startsWith('     ○ opus')), `expected preserved list indent in Note:\n${noteOut}`);
});

test('user turns and header stay within terminal width without clipping labels', () => {
	const longPrompt =
		'이 레포지토리의 전체 구조와 데스크톱 앱 빌드 방법, 테스트 실행 명령을 한국어로 자세히 설명해줘';
	for (const cols of [40, 60, 82]) {
		const out = renderToString(
			<Static items={[longPrompt]} style={{width: '100%'}}>
				{(text, i) => <UserLine key={i} n={1} text={text} />}
			</Static>,
			{columns: cols},
		);
		const lines = out.split('\n').map(stripAnsi).filter(l => l.length > 0);
		assert.ok(lines[0]?.startsWith('R1 › '), `UserLine label was clipped at ${cols} cols: ${JSON.stringify(lines[0])}`);
		for (const line of lines) {
			assert.ok(displayWidth(line) <= cols, `UserLine exceeded ${cols} cols (${displayWidth(line)}): ${JSON.stringify(line)}`);
		}
		for (const line of lines.slice(1)) {
			assert.doesNotMatch(line, /^ {6,}\S/, `stray leading space in UserLine at ${cols} cols: ${JSON.stringify(line)}`);
		}
	}

	for (const cols of [40, 50, 80]) {
		const out = renderToString(
			<Static items={[{...ready, workspace: '/Users/me/preconquer-gogoymh'}]} style={{width: '100%'}}>
				{(r, i) => <Header key={i} ready={r} t={strings('en')} first />}
			</Static>,
			{columns: cols},
		);
		for (const line of out.split('\n')) {
			assert.ok(displayWidth(line) <= cols, `Header exceeded ${cols} cols (${displayWidth(line)}): ${JSON.stringify(line)}`);
		}
		const plain = stripAnsi(out);
		assert.match(plain, /●━━╮/, `Header top mark clipped at ${cols} cols:\n${plain}`);
		assert.match(plain, /┃ ━━/, `Header middle dash clipped at ${cols} cols:\n${plain}`);
		assert.match(plain, /●━━╯/, `Header bottom mark clipped at ${cols} cols:\n${plain}`);
	}
});
