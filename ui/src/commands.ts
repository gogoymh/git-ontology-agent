// Centralized slash command registry, fuzzy command matcher, clipboard copy, and Markdown conversation export.
import {spawn} from 'node:child_process';
import {writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
import type {AnswerEvent, Ready} from './engine.js';
import type {Strings} from './i18n.js';

export type CmdKey = keyof Strings['cmdDesc'];

export type SlashCmd = {
	name: `/${CmdKey}`;
	key: CmdKey;
	args?: string;
	shortcut?: string;
	aliases?: string[];
};

export const COMMANDS: SlashCmd[] = [
	{name: '/state', key: 'state', args: '[ref]', shortcut: 'ctrl+t', aliases: ['/claims', '/plan']},
	{name: '/status', key: 'status'},
	{name: '/tools', key: 'tools', aliases: ['/mcp']},
	{name: '/diff', key: 'diff', args: '[ref]'},
	{name: '/branches', key: 'branches'},
	{name: '/stop', key: 'stop', args: '[branch|all]', shortcut: 'esc', aliases: ['/cancel']},
	{name: '/policy', key: 'policy', args: '[key val]'},
	{name: '/copy', key: 'copy'},
	{name: '/export', key: 'export', args: '[path]'},
	{name: '/verbose', key: 'verbose', shortcut: 'ctrl+o'},
	{name: '/palette', key: 'palette', shortcut: 'ctrl+p'},
	{name: '/model', key: 'model', args: '[name]', shortcut: 'ctrl+l'},
	{name: '/effort', key: 'effort', args: '[level]'},
	{name: '/theme', key: 'theme', args: '[auto|dark|light]'},
	{name: '/log', key: 'log', shortcut: 'ctrl+g'},
	{name: '/history', key: 'history', args: '[N]'},
	{name: '/timeline', key: 'timeline', args: '[R#]'},
	{name: '/search', key: 'search', args: '<text>'},
	{name: '/resume', key: 'resume', args: '[N]'},
	{name: '/clear', key: 'clear'},
	{name: '/new', key: 'new'},
	{name: '/connect', key: 'connect'},
	{name: '/logout', key: 'logout', args: '[claude|codex]'},
	{name: '/help', key: 'help'},
	{name: '/quit', key: 'quit', aliases: ['/exit']},
];

export type MatchedCmd = SlashCmd & {desc: string; score: number};

/** Subsequence fuzzy score: exact > prefix > substring > fuzzy subsequence; 0 means no match. */
function fuzzyScore(needle: string, haystack: string): number {
	if (!needle) return 1;
	const n = needle.toLowerCase();
	const h = haystack.toLowerCase();
	if (h === n) return 1000;
	if (h.startsWith(n)) return 500 - (h.length - n.length);
	const idx = h.indexOf(n);
	if (idx >= 0) return 250 - idx;
	let ni = 0;
	let gaps = 0;
	for (let hi = 0; hi < h.length && ni < n.length; hi++) {
		if (h[hi] === n[ni]) ni++;
		else if (ni > 0) gaps++;
	}
	return ni === n.length ? Math.max(10, 100 - gaps) : 0;
}

/** Filter and rank slash commands.
 * When `includeDesc` is false (inline `/` autocomplete), only command names and aliases match
 * (exact/prefix/substring) so unknown commands like `/nope` never trigger a bogus match.
 * When `includeDesc` is true (`Ctrl+P` Command Palette), descriptions are also matched by substring.
 */
export function matchCommands(query: string, t: Strings, limit = 8, includeDesc = true): MatchedCmd[] {
	const raw = query.trim().toLowerCase();
	const clean = raw.startsWith('/') ? raw.slice(1) : raw;
	const out: MatchedCmd[] = [];
	for (const cmd of COMMANDS) {
		const desc = t.cmdDesc[cmd.key];
		const bare = cmd.name.slice(1);
		const aliasNames = (cmd.aliases ?? []).map(a => a.slice(1));
		let score = 0;
		if (!clean) {
			score = 1;
		} else if (!includeDesc) {
			const matchName = (h: string) =>
				h === clean ? 1000 : h.startsWith(clean) ? 500 - (h.length - clean.length) : h.includes(clean) ? 200 : 0;
			score = Math.max(matchName(bare), ...aliasNames.map(matchName));
		} else {
			const aliasScores = aliasNames.map(a => fuzzyScore(clean, a));
			const nameScore = fuzzyScore(clean, bare);
			const descScore = clean.length >= 2 && desc.toLowerCase().includes(clean) ? 150 : 0;
			score = Math.max(nameScore, ...aliasScores, descScore);
		}
		if (score > 0) out.push({...cmd, desc, score});
	}
	out.sort((a, b) => b.score - a.score || a.name.localeCompare(b.name));
	return out.slice(0, limit);
}

/** Copy text to the OS clipboard (macOS pbcopy, Windows clip, Linux wl-copy/xclip/xsel). */
export function copyToClipboard(text: string): Promise<void> {
	const candidates: Array<[string, string[]]> =
		process.platform === 'darwin'
			? [['pbcopy', []]]
			: process.platform === 'win32'
				? [['clip', []]]
				: [
						['wl-copy', []],
						['xclip', ['-selection', 'clipboard']],
						['xsel', ['--clipboard', '--input']],
					];
	const tryAt = (idx: number): Promise<void> => {
		const entry = candidates[idx];
		if (!entry) return Promise.reject(new Error('no clipboard utility found'));
		const [bin, args] = entry;
		return new Promise((resolveDone, rejectDone) => {
			const child = spawn(bin, args, {stdio: ['pipe', 'ignore', 'pipe']});
			let stderr = '';
			child.stderr?.setEncoding('utf8');
			child.stderr?.on('data', (c: string) => {
				stderr += c;
			});
			child.on('error', () => {
				if (idx + 1 < candidates.length) void tryAt(idx + 1).then(resolveDone, rejectDone);
				else rejectDone(new Error(`${bin} not available`));
			});
			child.on('close', code => {
				if (code === 0) resolveDone();
				else if (idx + 1 < candidates.length) void tryAt(idx + 1).then(resolveDone, rejectDone);
				else rejectDone(new Error((stderr || `${bin} exited ${code}`).trim()));
			});
			child.stdin?.end(text);
		});
	};
	return tryAt(0);
}

export type TranscriptEntry =
	| {kind: 'user'; n: number | null; text: string}
	| {kind: 'answer'; a: AnswerEvent};

/** Format the conversation transcript as clean, shareable Markdown. */
export function formatTranscriptMarkdown(ready: Ready | null, entries: TranscriptEntry[]): string {
	const lines: string[] = [];
	lines.push('# Git Ontology Agent Conversation');
	lines.push('');
	if (ready) {
		const meta = [
			`- **Provider**: \`${ready.llm}${ready.model && ready.model !== ready.llm ? ` (${ready.model})` : ''}\``,
			`- **Judge**: \`${ready.decision}\``,
			ready.workspace ? `- **Workspace**: \`${ready.workspace}\`` : `- **Repo**: \`${ready.repo}\``,
		];
		lines.push(...meta, '', '---', '');
	}
	for (const entry of entries) {
		if (entry.kind === 'user') {
			const tag = entry.n ? `R${entry.n}` : 'Reply';
			lines.push(`## ${tag}`, '', entry.text, '');
		} else {
			const a = entry.a;
			const rel = a.relation ? ` · ${a.relation} ${a.relation_name}` : '';
			lines.push(`### ${a.kind === 'final' ? 'Final Answer' : 'Interim Update'} (\`${a.source}\`${rel})`, '', a.text, '');
		}
	}
	return lines.join('\n').trimEnd() + '\n';
}

export function defaultExportPath(baseDir?: string): string {
	const d = new Date();
	const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}-${String(d.getHours()).padStart(2, '0')}${String(d.getMinutes()).padStart(2, '0')}${String(d.getSeconds()).padStart(2, '0')}`;
	return resolve(baseDir || process.cwd(), `goa-conversation-${stamp}.md`);
}

export function saveExportFile(filePath: string, content: string): string {
	const full = resolve(filePath);
	writeFileSync(full, content, 'utf8');
	return full;
}
