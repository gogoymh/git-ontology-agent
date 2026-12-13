// Markdown terminal rendering: headings, inline styles, code blocks, lists, quotes, rules, and tables within terminal width.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Static, renderToString} from 'ink';
import {AnswerLine} from '../components.js';
import type {AnswerEvent} from '../engine.js';
import {strings} from '../i18n.js';
import {displayWidth, parseBlocks, parseInline} from '../markdown.js';

const stripAnsi = (s: string) => s.replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, '');

const RICH_MARKDOWN = [
	'## 핵심 추천 기능',
	'',
	'터미널 가독성을 높이기 위해 **마크다운 렌더러**와 *핵심 에이전트 기능*을 넣었습니다. `snake_case_id`는 유지하고 ~~옛 방식~~은 정리했습니다.',
	'',
	'### 주요 항목',
	'- **명령 팔레트**: `/palette` 또는 `ctrl+p`로 빠른 실행',
	'  - 하위 항목: [GOA 문서](https://example.com/goa)',
	'- [x] 마크다운 표와 코드 블록 지원',
	'- [ ] 추후 확장 아이디어',
	'',
	'1. `/state`로 온톨로지 클레임 확인',
	'2. `/diff`로 브랜치 변경점 점검',
	'',
	'> 요청마다 브랜치, 답마다 머지',
	'',
	'```bash',
	'goa ask "Check status"',
	'echo "ok"',
	'```',
	'',
	'| 기능 | 명령 | 설명 |',
	'| --- | :---: | ---: |',
	'| 상태판 | `/status` | 진단 요약 |',
	'| 정책 | `/policy` | 임계값 조정 |',
	'',
	'---',
].join('\n');

test('parseInline parses bold, italic, code, strike, links, and keeps snake_case untouched', () => {
	const tokens = parseInline('Run `goa_cmd` for **bold**, *em*, _word_, ~~old~~, snake_case_name, and [docs](https://x.io)');
	assert.deepEqual(
		tokens.filter(t => t.kind !== 'text'),
		[
			{kind: 'code', text: 'goa_cmd'},
			{kind: 'bold', text: 'bold'},
			{kind: 'italic', text: 'em'},
			{kind: 'italic', text: 'word'},
			{kind: 'strike', text: 'old'},
			{kind: 'link', label: 'docs', url: 'https://x.io'},
		],
	);
	const plainText = tokens
		.filter(t => t.kind === 'text')
		.map(t => t.text)
		.join('');
	assert.match(plainText, /snake_case_name/);
});

test('parseBlocks recognizes headings, lists, tasks, quotes, code fences, tables, and rules', () => {
	const blocks = parseBlocks(RICH_MARKDOWN);
	const kinds = blocks.map(b => b.kind);
	assert.ok(kinds.includes('heading'));
	assert.ok(kinds.includes('paragraph'));
	assert.ok(kinds.includes('list'));
	assert.ok(kinds.includes('quote'));
	assert.ok(kinds.includes('code'));
	assert.ok(kinds.includes('table'));
	assert.ok(kinds.includes('hr'));
	const table = blocks.find(b => b.kind === 'table');
	assert.equal(table?.kind, 'table');
	assert.deepEqual(table.aligns, ['left', 'center', 'right']);
	assert.equal(table.rows.length, 2);
});

test('AnswerLine renders rich Markdown cleanly and never overflows terminal width', () => {
	const answer: AnswerEvent = {
		type: 'answer',
		kind: 'final',
		text: RICH_MARKDOWN,
		request: 'req.1',
		relation: '',
		relation_name: '',
		source: 'main@1234abc',
		commit: '1234abc',
	};

	for (const cols of [40, 60, 80, 100]) {
		const raw = renderToString(
			<Static items={[answer]} style={{width: '100%'}}>
				{(item, i) => <AnswerLine key={i} a={item} t={strings('ko')} />}
			</Static>,
			{columns: cols},
		);
		const plain = stripAnsi(raw);
		// Raw markdown syntax replaced by clean terminal visuals
		assert.doesNotMatch(plain, /^ *## /m, `raw heading hash remained at ${cols} cols:\n${plain}`);
		assert.doesNotMatch(plain, /\*\*마크다운 렌더러\*\*/, `raw bold markers remained:\n${plain}`);
		assert.doesNotMatch(plain, /`snake_case_id`/, `raw backticks remained:\n${plain}`);
		assert.match(plain, /핵심 추천 기능/);
		assert.match(plain, /• 명령 팔레트:/);
		assert.match(plain, /☑ 마크다운 표와 코드 블록 지원/);
		assert.match(plain, /☐ 추후 확장 아이디어/);
		assert.match(plain, /1\. \/state로 온톨로지 클레임 확인/);
		assert.match(plain, /┃ 요청마다 브랜치, 답마다 머지/);
		assert.match(plain, /─── bash/);
		assert.match(plain, /│ goa ask "Check status"/);
		assert.match(plain, /─┼─/);
		for (const line of plain.split('\n')) {
			assert.ok(
				displayWidth(line) <= cols,
				`Markdown line exceeded ${cols} cols (${displayWidth(line)}): ${JSON.stringify(line)}`,
			);
		}
	}
});
