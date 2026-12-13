// Regression tests for PRE-3121: dynamic footer rows (tasks, spinner, busy, status bar, slash autocomplete,
// overlays) must never overflow terminal width or desync Ink's logUpdate eraseLines into blank-line gaps.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {render, renderToString} from 'ink';
import {App} from '../app.js';
import {CommandPalette, Picker, Prompt, ResumePicker, TunePicker, WAVE_FRAMES} from '../components.js';
import {strings} from '../i18n.js';
import {displayWidth} from '../markdown.js';
import {FakeEngine, READY, auth, frameWith} from './helpers.js';

process.env['GOA_UI_LOG'] = '/dev/null';

const stripAnsi = (s: string) => s.replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, '');

/**
 * Minimal VT100/xterm screen emulator matching Preconquer's TermScreen auto-wrap and Ink's eraseLines
 * (CSI 2K, CSI nA, CSI G, CR, LF, wide CJK cells). If any emitted line exceeds `cols`, the terminal
 * auto-wraps an extra physical row and Ink's `eraseLines(n)` leaks blank rows into the screen.
 */
class VirtualTerminal {
	lines: string[];
	scrollback: string[] = [];
	x = 0;
	y = 0;
	wrapNext = false;
	maxOverflow = 0;
	overflowSample = '';

	constructor(public cols: number, public rows: number) {
		this.lines = Array.from({length: rows}, () => '');
	}

	private lineFeed() {
		this.wrapNext = false;
		if (this.y === this.rows - 1) {
			this.scrollback.push(this.lines.shift()!);
			this.lines.push('');
		} else {
			this.y++;
		}
	}

	write(chunk: string) {
		for (const line of stripAnsi(chunk).split('\n')) {
			const w = displayWidth(line.replace(/\r/g, ''));
			if (w > this.cols && w > this.maxOverflow) {
				this.maxOverflow = w;
				this.overflowSample = line;
			}
		}
		for (let i = 0; i < chunk.length; ) {
			if (chunk[i] === '\x1b' && chunk[i + 1] === '[') {
				let j = i + 2;
				while (j < chunk.length && !/[a-zA-Z]/.test(chunk[j]!)) j++;
				const params = chunk.slice(i + 2, j);
				const cmd = chunk[j] ?? '';
				i = j + 1;
				if (cmd === 'K' && (params === '2' || params === '')) {
					this.lines[this.y] = '';
				} else if (cmd === 'A') {
					this.y = Math.max(0, this.y - (Number(params) || 1));
					this.wrapNext = false;
				} else if (cmd === 'G') {
					this.x = Math.max(0, (Number(params) || 1) - 1);
					this.wrapNext = false;
				} else if (cmd === 'J' && params === '2') {
					this.lines = Array.from({length: this.rows}, () => '');
				} else if (cmd === 'H') {
					this.x = 0;
					this.y = 0;
					this.wrapNext = false;
				}
				continue;
			}
			const cp = chunk.codePointAt(i)!;
			const ch = String.fromCodePoint(cp);
			i += ch.length;
			if (ch === '\r') {
				this.x = 0;
				this.wrapNext = false;
				continue;
			}
			if (ch === '\n') {
				this.x = 0;
				this.lineFeed();
				continue;
			}
			const w = displayWidth(ch);
			if (this.wrapNext || (w === 2 && this.x === this.cols - 1)) {
				this.x = 0;
				this.lineFeed();
				this.wrapNext = false;
			}
			this.lines[this.y] = (this.lines[this.y] ?? '') + ch;
			this.x += w;
			if (this.x >= this.cols) {
				this.x = this.cols - 1;
				this.wrapNext = true;
			}
		}
	}

	rowsTrimmed(): string[] {
		const all = [...this.scrollback, ...this.lines];
		while (all.length > 0 && all[all.length - 1]!.trim() === '') all.pop();
		return all;
	}
}

function makeTtyPair(cols: number, rows: number, term: VirtualTerminal) {
	const frames: string[] = [];
	const stdout = Object.assign(new EventEmitter(), {
		isTTY: true,
		columns: cols,
		rows,
		write(chunk: string) {
			frames.push(chunk);
			term.write(chunk);
			return true;
		},
	});
	const buf: string[] = [];
	const stdin = Object.assign(new EventEmitter(), {
		isTTY: true,
		setRawMode() {},
		setEncoding() {},
		resume() {},
		pause() {},
		ref() {},
		unref() {},
		read() {
			return buf.shift() ?? null;
		},
		pushData(s: string) {
			buf.push(s);
			stdin.emit('readable');
		},
	});
	return {stdout, stdin, frames};
}

test('spinner ticks with long Korean/English task progress never leave blank gaps between interim, final, and prompt', async () => {
	for (const cols of [60, 80, 113, 136]) {
		const eng = new FakeEngine();
		const term = new VirtualTerminal(cols, 58);
		const {stdout, stdin, frames} = makeTtyPair(cols, 58, term);
		const app = render(
			<App
				boot={{llm: 'claude-code', lang: 'ko'}}
				deps={{listConnections: async () => auth('saved'), saveDefault: async () => {}, start: () => eng}}
			/>,
			{
				stdout: stdout as unknown as NodeJS.WriteStream,
				stdin: stdin as unknown as NodeJS.ReadStream,
				exitOnCtrlC: false,
			},
		);
		try {
			eng.emit({...READY, llm: 'claude-code', model: 'sonnet', lang: 'ko'} as typeof READY);
			await frameWith(() => frames.join(''), 'Git Ontology Agent');

			eng.emit({type: 'user', n: 2, text: '너는 쓰기 권한 없어?'});
			eng.emit({
				type: 'answer',
				kind: 'interim',
				text: '"너는 쓰기 권한 없어?" 요청을 확인하기 시작했고, 아직 진행 중입니다.',
				request: 'req/2',
				relation: '',
				relation_name: '',
				source: 'req/2@2938944',
				commit: '2938944',
			});
			eng.emit({type: 'tasks', open: [{n: 2, branch: 'req/2', title: '너는 쓰기 권한 없어?'}], pending: null});
			eng.emit({
				type: 'progress',
				branch: 'req/2',
				text: '프로젝트 파일과 권한 설정(goa/oauth.py의 writes() 및 환경변수 GOA_WRITE)을 자세히 확인하고 분석하는 중입니다\n두 번째 줄 문구',
			});
			// Let the 180ms spinner animate for several ticks so any 1-column overflow would pile up blank rows.
			await new Promise(r => setTimeout(r, 950));

			// Emit final answer BEFORE clearing tasks (matching serve.py order), then clear tasks.
			eng.emit({
				type: 'answer',
				kind: 'final',
				text: '네, 이번 실행에서는 쓰기 권한이 없습니다.',
				request: 'req/2',
				relation: '',
				relation_name: '',
				source: 'main@4850d40',
				commit: '4850d40',
			});
			await new Promise(r => setTimeout(r, 60));
			eng.emit({type: 'tasks', open: [], pending: null});
			await frameWith(() => frames.join(''), 'main@4850d40');
			await new Promise(r => setTimeout(r, 100));

			assert.equal(
				term.maxOverflow,
				0,
				`cols=${cols}: emitted line exceeded width (${term.maxOverflow} > ${cols}): ${JSON.stringify(term.overflowSample)}`,
			);

			// Verify 3-dot wave spinner never got clipped to 2 dots in any rendered task frame.
			const taskFrames = frames.map(stripAnsi).filter(f => f.includes('req/2') && f.includes('프로젝트 파일'));
			assert.ok(taskFrames.length > 0, `cols=${cols}: expected active task frames`);
			for (const tf of taskFrames) {
				const taskLine = tf.split('\n').find(l => l.includes('req/2') && l.includes('프로젝트 파일')) ?? '';
				assert.ok(
					WAVE_FRAMES.some(wf => taskLine.includes(wf)),
					`cols=${cols}: 3-dot wave spinner was clipped in task line: ${JSON.stringify(taskLine)}`,
				);
			}

			// Inspect final terminal screen: no blank gap between interim and final, and only 1 blank margin before prompt.
			const rows = term.rowsTrimmed();
			const interimIdx = rows.findIndex(r => r.includes('req/2@2938944'));
			const finalStartIdx = rows.findIndex(r => r.includes('● 네, 이번 실행에서는 쓰기 권한이 없습니다.'));
			const finalMetaIdx = rows.findIndex(r => r.includes('main@4850d40'));
			const promptTopIdx = rows.findIndex((r, i) => i > finalMetaIdx && r.startsWith('╭'));

			assert.ok(interimIdx >= 0 && finalStartIdx > interimIdx, `cols=${cols}: missing interim/final rows:\n${rows.join('\n')}`);
			assert.equal(
				finalStartIdx - interimIdx,
				1,
				`cols=${cols}: blank gap leaked between interim (row ${interimIdx}) and final (row ${finalStartIdx}):\n${rows.join('\n')}`,
			);
			assert.ok(promptTopIdx > finalMetaIdx, `cols=${cols}: missing prompt box after final:\n${rows.join('\n')}`);
			assert.equal(
				promptTopIdx - finalMetaIdx,
				2,
				`cols=${cols}: unexpected blank lines between final (row ${finalMetaIdx}) and prompt (row ${promptTopIdx}):\n${rows.join('\n')}`,
			);
		} finally {
			app.unmount();
		}
	}
});

test('all dynamic footer UI states stay within 30..140 columns with intact borders and single-line status rows', async () => {
	const tKo = strings('ko');
	const tEn = strings('en');
	const widths = [30, 40, 50, 60, 72, 80, 90, 100, 113, 120, 136, 140];

	const overlays: Array<[string, () => ReturnType<typeof CommandPalette>]> = [
		['CommandPalette ko', () => <CommandPalette t={tKo} onPick={() => {}} onCancel={() => {}} />],
		['CommandPalette en', () => <CommandPalette t={tEn} onPick={() => {}} onCancel={() => {}} />],
		[
			'Picker ko',
			() => (
				<Picker
					connections={[
						{id: 'claude-code', label: 'Claude Code', kind: 'sign-in', ready: true, detail: 'signed in via claude CLI (sonnet / opus)'},
						{id: 'offline', label: 'Offline', kind: 'offline', ready: true, detail: 'local deterministic mode'},
					]}
					initial="claude-code"
					t={tKo}
					onPick={() => {}}
				/>
			),
		],
		[
			'ResumePicker ko',
			() => (
				<ResumePicker
					conversations={[
						{
							repo: '/tmp/a',
							title: '아주 긴 한국어 대화 제목입니다 프로젝트 구조와 권한 설정 및 UI 렌더링 버그 점검',
							updated: Date.now() / 1000,
							requests: 12,
						},
					]}
					t={tKo}
					onPick={() => {}}
					onCancel={() => {}}
				/>
			),
		],
		[
			'TunePicker ko',
			() => (
				<TunePicker
					title={tKo.modelTitle}
					llm="claude-code"
					choices={['default', 'sonnet', 'opus', 'haiku']}
					current="sonnet"
					t={tKo}
					onPick={() => {}}
					onCancel={() => {}}
				/>
			),
		],
	];

	for (const [name, mk] of overlays) {
		for (const cols of widths) {
			const lines = stripAnsi(renderToString(mk(), {columns: cols})).split('\n');
			for (const line of lines) {
				assert.ok(displayWidth(line) <= cols, `${name} overflowed ${cols} cols (${displayWidth(line)}): ${JSON.stringify(line)}`);
			}
			assert.ok(lines[0]?.startsWith('╭') && lines[0]?.endsWith('╮'), `${name} top border broken at ${cols} cols: ${JSON.stringify(lines[0])}`);
			const last = lines.at(-1) ?? '';
			assert.ok(last.startsWith('╰') && last.endsWith('╯'), `${name} bottom border broken at ${cols} cols: ${JSON.stringify(last)}`);
		}
	}

	// Verify Prompt + live `/` slash autocomplete stays within width at narrow and typical columns.
	for (const cols of [30, 40, 60, 80, 113]) {
		const term = new VirtualTerminal(cols, 40);
		const {stdout, stdin, frames} = makeTtyPair(cols, 40, term);
		const app = render(<Prompt active placeholder={tKo.placeholder} onSubmit={() => {}} t={tKo} />, {
			stdout: stdout as unknown as NodeJS.WriteStream,
			stdin: stdin as unknown as NodeJS.ReadStream,
			exitOnCtrlC: false,
		});
		try {
			await new Promise(r => setTimeout(r, 20));
			stdin.pushData('/');
			await frameWith(() => frames.join(''), '/branches');
			assert.equal(
				term.maxOverflow,
				0,
				`Prompt slash autocomplete overflowed ${cols} cols (${term.maxOverflow}): ${JSON.stringify(term.overflowSample)}`,
			);
		} finally {
			app.unmount();
		}
	}

	// Verify full App with Busy (long readingNote) + narrow status bar stays within width at 30..140 cols.
	for (const cols of [30, 40, 50, 80, 113, 140]) {
		const eng = new FakeEngine();
		const term = new VirtualTerminal(cols, 40);
		const {stdout, stdin, frames} = makeTtyPair(cols, 40, term);
		const app = render(
			<App
				boot={{llm: 'claude-code', lang: 'ko'}}
				deps={{listConnections: async () => auth('saved'), saveDefault: async () => {}, start: () => eng}}
			/>,
			{
				stdout: stdout as unknown as NodeJS.WriteStream,
				stdin: stdin as unknown as NodeJS.ReadStream,
				exitOnCtrlC: false,
			},
		);
		try {
			eng.emit({...READY, llm: 'claude-code', model: 'sonnet', effort: 'high', lang: 'ko'} as typeof READY);
			await frameWith(() => frames.join(''), 'Git Ontology Agent');
			// Submit a prompt to activate `Busy` (`reading > 0`) with a long Korean readingNote.
			stdin.pushData('테스트 메시지\r');
			await new Promise(r => setTimeout(r, 30));
			eng.emit({
				type: 'progress',
				branch: '',
				text: '매우 긴 한국어와 English 진행 문구를 읽고 분석하는 중입니다 (goa/oauth.py writes check)',
			});
			eng.emit({
				type: 'tasks',
				open: [{n: 3, branch: 'req/3', title: 'social은 어떤 방식으로 소셜 언급을 수집해?', check_blocked: true}],
				pending: null,
			});
			await new Promise(r => setTimeout(r, 260));
			assert.equal(
				term.maxOverflow,
				0,
				`App Busy+status overflowed ${cols} cols (${term.maxOverflow}): ${JSON.stringify(term.overflowSample)}`,
			);
		} finally {
			app.unmount();
		}
	}
});
