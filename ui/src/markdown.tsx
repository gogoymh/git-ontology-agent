// Terminal Markdown renderer for Ink: headings, bold/italic/strikethrough/inline code/links,
// fenced code blocks, bullet/ordered/task lists, blockquotes, horizontal rules, and tables.
// Zero external dependencies; East Asian wide-character aware so Korean + English never overflow.
import React from 'react';
import {Box, Text, Transform, useStdout} from 'ink';
import {DARK_PALETTE, useTheme} from './theme.js';

export const mdColors = {
	accent: DARK_PALETTE.accent,
	subHeading: DARK_PALETTE.subHeading,
	code: DARK_PALETTE.code,
	link: DARK_PALETTE.link,
	quote: DARK_PALETTE.quote,
	done: DARK_PALETTE.final,
	muted: DARK_PALETTE.muted,
};

/** Ink's wrap-ansi runs with trim: false, leaving a leading space on soft-wrapped rows; strip it after any ANSI SGR prefix. */
export const stripWrapIndent = (line: string, row: number) => (row > 0 ? line.replace(/^((?:\x1b\[[0-9;]*m)*) +/, '$1') : line);

/** Display columns of a string on a terminal (CJK / Hangul / fullwidth characters take 2 columns). */
export function displayWidth(text: string): number {
	let w = 0;
	for (const ch of text) {
		const cp = ch.codePointAt(0) ?? 0;
		if (cp === 0x200b || cp === 0x200c || cp === 0x200d || cp === 0xfeff || (cp >= 0xfe00 && cp <= 0xfe0f)) continue;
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

function clipWidth(text: string, maxCols: number): string {
	if (maxCols <= 0) return '';
	if (displayWidth(text) <= maxCols) return text;
	let out = '';
	let used = 0;
	for (const ch of text) {
		const w = displayWidth(ch);
		if (used + w > maxCols - 1) break;
		out += ch;
		used += w;
	}
	return `${out}…`;
}

function padCell(text: string, width: number, align: 'left' | 'center' | 'right' = 'left'): string {
	const clipped = clipWidth(text, width);
	const rem = Math.max(0, width - displayWidth(clipped));
	if (align === 'right') return ' '.repeat(rem) + clipped;
	if (align === 'center') {
		const left = Math.floor(rem / 2);
		return ' '.repeat(left) + clipped + ' '.repeat(rem - left);
	}
	return clipped + ' '.repeat(rem);
}

export type InlineToken =
	| {kind: 'text'; text: string}
	| {kind: 'code'; text: string}
	| {kind: 'bold'; text: string}
	| {kind: 'italic'; text: string}
	| {kind: 'strike'; text: string}
	| {kind: 'link'; label: string; url: string};

// Inline token scanner: backtick code, bold (** or __), strikethrough (~~), link ([label](url)),
// and italic (*text* or word-bounded _text_ so snake_case identifiers stay untouched).
const INLINE_RE =
	/`([^`\n]+)`|\*\*([^*\n]+)\*\*|__([^_\n]+)__|~~([^~\n]+)~~|\[([^\]\n]+)\]\(([^)\n]+)\)|\*([^*\s][^*\n]*?)\*|(?<![A-Za-z0-9_])_([^_\s][^_\n]*?)_(?![A-Za-z0-9_])/g;

export function parseInline(input: string): InlineToken[] {
	const tokens: InlineToken[] = [];
	let last = 0;
	for (const m of input.matchAll(INLINE_RE)) {
		const idx = m.index ?? 0;
		if (idx > last) tokens.push({kind: 'text', text: input.slice(last, idx)});
		if (m[1] !== undefined) tokens.push({kind: 'code', text: m[1]});
		else if (m[2] !== undefined) tokens.push({kind: 'bold', text: m[2]});
		else if (m[3] !== undefined) tokens.push({kind: 'bold', text: m[3]});
		else if (m[4] !== undefined) tokens.push({kind: 'strike', text: m[4]});
		else if (m[5] !== undefined && m[6] !== undefined) tokens.push({kind: 'link', label: m[5], url: m[6]});
		else if (m[7] !== undefined) tokens.push({kind: 'italic', text: m[7]});
		else if (m[8] !== undefined) tokens.push({kind: 'italic', text: m[8]});
		last = idx + m[0].length;
	}
	if (last < input.length) tokens.push({kind: 'text', text: input.slice(last)});
	return tokens.length ? tokens : [{kind: 'text', text: ''}];
}

/** Plain text of inline Markdown (markers removed) for width calculation in tables. */
export function inlinePlain(input: string): string {
	return parseInline(input)
		.map(tok => (tok.kind === 'link' ? `${tok.label} (${tok.url})` : tok.text))
		.join('');
}

export type Block =
	| {kind: 'blank'}
	| {kind: 'heading'; level: number; text: string}
	| {kind: 'code'; lang: string; lines: string[]}
	| {kind: 'hr'}
	| {kind: 'quote'; lines: string[]}
	| {kind: 'list'; ordered: boolean; marker: string; depth: number; task?: boolean; text: string}
	| {kind: 'table'; headers: string[]; aligns: Array<'left' | 'center' | 'right'>; rows: string[][]}
	| {kind: 'paragraph'; text: string};

const HEADING_RE = /^(#{1,4})\s+(.+?)\s*#*$/;
const FENCE_RE = /^```([A-Za-z0-9_+-]*)\s*$/;
const HR_RE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const QUOTE_RE = /^\s*>\s?(.*)$/;
const TASK_RE = /^(\s*)[-*+]\s+\[([ xX])\]\s+(.*)$/;
const BULLET_RE = /^(\s*)[-*+]\s+(.*)$/;
const ORDERED_RE = /^(\s*)(\d+)\.\s+(.*)$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$/;

function splitTableRow(line: string): string[] {
	let s = line.trim();
	if (s.startsWith('|')) s = s.slice(1);
	if (s.endsWith('|')) s = s.slice(0, -1);
	return s.split('|').map(c => c.trim());
}

function parseAligns(line: string): Array<'left' | 'center' | 'right'> {
	return splitTableRow(line).map(cell => {
		const left = cell.startsWith(':');
		const right = cell.endsWith(':');
		if (left && right) return 'center';
		if (right) return 'right';
		return 'left';
	});
}

export function parseBlocks(text: string): Block[] {
	const rawLines = text.replace(/\r\n/g, '\n').split('\n');
	const blocks: Block[] = [];
	let i = 0;
	while (i < rawLines.length) {
		const line = rawLines[i]!;
		const trimmed = line.trim();

		// Fenced code block
		const fence = FENCE_RE.exec(trimmed);
		if (fence) {
			const lang = fence[1] ?? '';
			const codeLines: string[] = [];
			i++;
			while (i < rawLines.length && !rawLines[i]!.trim().startsWith('```')) {
				codeLines.push(rawLines[i]!.trimEnd());
				i++;
			}
			if (i < rawLines.length) i++; // consume closing fence
			blocks.push({kind: 'code', lang, lines: codeLines.length ? codeLines : ['']});
			continue;
		}

		// Blank line
		if (!trimmed) {
			blocks.push({kind: 'blank'});
			i++;
			continue;
		}

		// Horizontal rule
		if (HR_RE.test(line)) {
			blocks.push({kind: 'hr'});
			i++;
			continue;
		}

		// Heading
		const hm = HEADING_RE.exec(trimmed);
		if (hm) {
			blocks.push({kind: 'heading', level: hm[1]!.length, text: hm[2]!});
			i++;
			continue;
		}

		// Markdown table (header + separator + 0..N rows)
		if (line.includes('|') && i + 1 < rawLines.length && TABLE_SEP_RE.test(rawLines[i + 1]!)) {
			const headers = splitTableRow(line);
			const aligns = parseAligns(rawLines[i + 1]!);
			i += 2;
			const rows: string[][] = [];
			while (i < rawLines.length) {
				const r = rawLines[i]!;
				if (!r.trim() || !r.includes('|') || FENCE_RE.test(r.trim())) break;
				rows.push(splitTableRow(r));
				i++;
			}
			blocks.push({kind: 'table', headers, aligns, rows});
			continue;
		}

		// Blockquote (group consecutive > lines)
		const qm = QUOTE_RE.exec(line);
		if (qm) {
			const qLines: string[] = [qm[1]!.trimEnd()];
			i++;
			while (i < rawLines.length) {
				const next = QUOTE_RE.exec(rawLines[i]!);
				if (!next) break;
				qLines.push(next[1]!.trimEnd());
				i++;
			}
			blocks.push({kind: 'quote', lines: qLines});
			continue;
		}

		// Task list item
		const tm = TASK_RE.exec(line);
		if (tm) {
			const depth = Math.min(3, Math.floor(tm[1]!.length / 2));
			blocks.push({kind: 'list', ordered: false, marker: '', depth, task: tm[2]!.toLowerCase() === 'x', text: tm[3]!.trimEnd()});
			i++;
			continue;
		}

		// Unordered list item
		const bm = BULLET_RE.exec(line);
		if (bm) {
			const depth = Math.min(3, Math.floor(bm[1]!.length / 2));
			blocks.push({kind: 'list', ordered: false, marker: '', depth, text: bm[2]!.trimEnd()});
			i++;
			continue;
		}

		// Ordered list item
		const om = ORDERED_RE.exec(line);
		if (om) {
			const depth = Math.min(3, Math.floor(om[1]!.length / 2));
			blocks.push({kind: 'list', ordered: true, marker: `${om[2]!}.`, depth, text: om[3]!.trimEnd()});
			i++;
			continue;
		}

		// Plain paragraph line
		blocks.push({kind: 'paragraph', text: line.trimEnd()});
		i++;
	}
	return blocks;
}

function InlineSpan({text, bold, color, italic}: {text: string; bold?: boolean; color?: string; italic?: boolean}) {
	const colors = useTheme();
	const tokens = parseInline(text);
	return (
		<Transform transform={stripWrapIndent}>
			<Text bold={bold} color={color} italic={italic}>
				{tokens.map((tok, idx) => {
					switch (tok.kind) {
						case 'code':
							return (
								<Text key={idx} color={colors.code}>
									{tok.text}
								</Text>
							);
						case 'bold':
							return (
								<Text key={idx} bold>
									{tok.text}
								</Text>
							);
						case 'italic':
							return (
								<Text key={idx} italic>
									{tok.text}
								</Text>
							);
						case 'strike':
							return (
								<Text key={idx} strikethrough color={colors.muted}>
									{tok.text}
								</Text>
							);
						case 'link':
							return (
								<Text key={idx}>
									<Text color={colors.link} underline>
										{tok.label}
									</Text>
									<Text color={colors.muted}> ({tok.url})</Text>
								</Text>
							);
						default:
							return <React.Fragment key={idx}>{tok.text}</React.Fragment>;
					}
				})}
			</Text>
		</Transform>
	);
}

function TableBlock({
	headers,
	aligns,
	rows,
	maxWidth,
}: {
	headers: string[];
	aligns: Array<'left' | 'center' | 'right'>;
	rows: string[][];
	maxWidth: number;
}) {
	const colCount = Math.max(headers.length, ...rows.map(r => r.length));
	const plainHeaders = Array.from({length: colCount}, (_, c) => inlinePlain(headers[c] ?? ''));
	const plainRows = rows.map(r => Array.from({length: colCount}, (_, c) => inlinePlain(r[c] ?? '')));

	// Natural column widths
	const widths = Array.from({length: colCount}, (_, c) =>
		Math.max(3, displayWidth(plainHeaders[c]!), ...plainRows.map(r => displayWidth(r[c]!))),
	);
	const sepWidth = Math.max(0, (colCount - 1) * 3); // " │ " between columns
	const budget = Math.max(colCount * 3, maxWidth - sepWidth);
	let total = widths.reduce((a, b) => a + b, 0);
	while (total > budget) {
		// Shrink widest column by 1 until total fits inside terminal width
		let maxIdx = 0;
		for (let c = 1; c < colCount; c++) {
			if (widths[c]! > widths[maxIdx]!) maxIdx = c;
		}
		if (widths[maxIdx]! <= 3) break;
		widths[maxIdx] = widths[maxIdx]! - 1;
		total--;
	}

	const colors = useTheme();
	const sepLine = widths.map(w => '─'.repeat(w)).join('─┼─');
	return (
		<Box flexDirection="column" flexShrink={1}>
			<Text>
				{plainHeaders.map((h, c) => (
					<React.Fragment key={c}>
						{c > 0 && <Text color={colors.muted}> │ </Text>}
						<Text bold color={colors.accent}>
							{padCell(h, widths[c]!, aligns[c] ?? 'left')}
						</Text>
					</React.Fragment>
				))}
			</Text>
			<Text color={colors.muted}>{sepLine}</Text>
			{plainRows.map((row, rIdx) => (
				<Text key={rIdx}>
					{row.map((cell, c) => (
						<React.Fragment key={c}>
							{c > 0 && <Text color={colors.muted}> │ </Text>}
							<Text>{padCell(cell, widths[c]!, aligns[c] ?? 'left')}</Text>
						</React.Fragment>
					))}
				</Text>
			))}
		</Box>
	);
}

const BULLETS = ['•', '◦', '▪', '‣'];

/** Render Markdown cleanly inside an Ink flex row without overflowing terminal width. */
export function MarkdownText({text, color, inset = 5}: {text: string; color?: string; inset?: number}) {
	const colors = useTheme();
	const {stdout} = useStdout();
	const cols = (stdout as {columns?: number} | undefined)?.columns || 80;
	const avail = Math.max(20, cols - inset);
	const blocks = parseBlocks(text);

	return (
		<Box flexDirection="column" flexShrink={1}>
			{blocks.map((b, idx) => {
				switch (b.kind) {
					case 'blank':
						return <Text key={idx}> </Text>;
					case 'hr':
						return (
							<Text key={idx} color={colors.muted}>
								{'─'.repeat(Math.min(32, avail))}
							</Text>
						);
					case 'heading': {
						const headingColor = b.level <= 2 ? colors.accent : colors.subHeading;
						return (
							<Box key={idx} flexDirection="column" flexShrink={1}>
								<InlineSpan text={b.text} bold color={headingColor} />
							</Box>
						);
					}
					case 'code': {
						const headerText = b.lang ? `─── ${b.lang} ` : '───';
						const barLen = Math.max(0, Math.min(32, avail) - displayWidth(headerText));
						const topRule = `${headerText}${'─'.repeat(barLen)}`;
						const bottomRule = '─'.repeat(Math.min(32, avail));
						return (
							<Box key={idx} flexDirection="column" flexShrink={1}>
								<Text color={colors.muted}>{topRule}</Text>
								{b.lines.map((codeLine, lIdx) => (
									<Box key={lIdx} flexShrink={1}>
										<Box flexShrink={0}>
											<Text color={colors.muted}>│ </Text>
										</Box>
										<Box flexShrink={1}>
											<Text color={colors.code}>{codeLine || ' '}</Text>
										</Box>
									</Box>
								))}
								<Text color={colors.muted}>{bottomRule}</Text>
							</Box>
						);
					}
					case 'quote':
						return (
							<Box key={idx} flexDirection="column" flexShrink={1}>
								{b.lines.map((ql, qIdx) => (
									<Box key={qIdx} flexShrink={1}>
										<Box flexShrink={0}>
											<Text color={colors.accent}>┃ </Text>
										</Box>
										<Box flexDirection="column" flexShrink={1}>
											<InlineSpan text={ql} color={colors.quote} italic />
										</Box>
									</Box>
								))}
							</Box>
						);
					case 'list': {
						const indent = '  '.repeat(b.depth);
						const marker =
							b.task !== undefined
								? b.task
									? '☑ '
									: '☐ '
								: b.ordered
									? `${b.marker} `
									: `${BULLETS[b.depth] ?? '•'} `;
						const markerColor = b.task === true ? colors.final : b.task === false ? colors.muted : colors.accent;
						return (
							<Box key={idx} flexShrink={1}>
								<Box flexShrink={0}>
									<Text>{indent}</Text>
									<Text color={markerColor} bold={b.ordered}>
										{marker}
									</Text>
								</Box>
								<Box flexDirection="column" flexShrink={1}>
									<InlineSpan text={b.text} color={color} />
								</Box>
							</Box>
						);
					}
					case 'table':
						return <TableBlock key={idx} headers={b.headers} aligns={b.aligns} rows={b.rows} maxWidth={avail} />;
					case 'paragraph':
						return <InlineSpan key={idx} text={b.text} color={color} />;
				}
			})}
		</Box>
	);
}
