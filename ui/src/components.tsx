import {useEffect, useState} from 'react';
import {Box, Text, Transform, useAnimation, useInput, usePaste} from 'ink';
import {matchCommands, type MatchedCmd} from './commands.js';
import type {AnswerEvent, BranchesEvent, Connection, Conversation, DiffEvent, PolicyEvent, Ready, StateEvent, StatusEvent, ToolsEvent} from './engine.js';
import type {Strings} from './i18n.js';
import {MarkdownText, stripWrapIndent} from './markdown.js';

// Colors chosen to read on both dark and light terminals.
export const theme = {
	accent: '#7c5cff', // violet: the brand, branches, the prompt
	interim: '#d97706', // amber: work in progress
	final: '#16a34a', // green: merged into main
	error: '#dc2626',
	code: '#38bdf8',
	muted: 'gray',
};

/** Calm non-rotating 3-dot wave loader (no spinning ring). */
export const WAVE_FRAMES = ['●··', '·●·', '··●', '·●·'];

export function Spinner({color = theme.accent}: {color?: string}) {
	const {frame} = useAnimation({interval: 180});
	return <Text color={color}>{WAVE_FRAMES[frame % WAVE_FRAMES.length]}</Text>;
}

/** Live elapsed seconds badge for an active running task. */
export function Elapsed({since}: {since: number}) {
	const [secs, setSecs] = useState(() => Math.max(0, Math.floor((Date.now() - since) / 1000)));
	useEffect(() => {
		const timer = setInterval(() => {
			setSecs(Math.max(0, Math.floor((Date.now() - since) / 1000)));
		}, 1000);
		timer.unref?.();
		return () => clearInterval(timer);
	}, [since]);
	if (secs < 1) return null;
	const label = secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${String(secs % 60).padStart(2, '0')}s`;
	return <Text color={theme.muted}> ({label})</Text>;
}

/** Multi-paragraph text that shrinks inside a flex row, preserves blank lines and paragraph indents, and never starts a wrapped line with a stray space. */
export function WrappedText({text, bold, color}: {text: string; bold?: boolean; color?: string}) {
	return (
		<Box flexDirection="column" flexShrink={1}>
			{text.split('\n').map((para, i) => {
				const clean = para.trimEnd();
				return (
					<Transform key={i} transform={stripWrapIndent}>
						<Text bold={bold} color={color}>
							{clean || ' '}
						</Text>
					</Transform>
				);
			})}
		</Box>
	);
}

/** A fork and a merge shaped like a G: the whole idea in three lines. */
function Mark() {
	return (
		<Box flexDirection="column" marginRight={2} flexShrink={0}>
			<Text color={theme.accent}>●━━╮</Text>
			<Text>
				<Text color={theme.accent}>┃ </Text>
				<Text color={theme.interim}>━━</Text>
			</Text>
			<Text color={theme.accent}>●━━╯</Text>
		</Box>
	);
}

/** Where GOA works, as the header names it: the workspace's folder name, else the last two parts of the conversation repo. */
export function place(ready: Pick<Ready, 'repo' | 'workspace'>): string {
	const parts = (path: string) => path.split(/[\\/]+/).filter(Boolean);
	const folder = parts(ready.workspace ?? '').pop();
	return folder ?? parts(ready.repo).slice(-2).join('/');
}

export function Header({ready, t, first}: {ready: Ready; t: Strings; first: boolean}) {
	const model = ready.model && ready.model !== ready.llm ? ` · ${ready.model}` : '';
	if (!first) {
		return (
			<Box marginTop={1}>
				<Text color={theme.accent}>◆ </Text>
				<Text bold>{t.connected}</Text>
				<Text color={theme.muted}>
					{'  '}
					{ready.llm}
					{model} · {t.judge} {ready.decision}
				</Text>
			</Box>
		);
	}
	return (
		<Box>
			<Box borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1}>
				<Mark />
				<Box flexDirection="column" flexShrink={1}>
					<Text>
						<Text bold>Git Ontology Agent</Text>
						<Text color={theme.muted}> v{ready.version}</Text>
					</Text>
					<Text color={theme.muted}>{t.tagline}</Text>
					<Text>
						<Text color={theme.accent}>{ready.llm}</Text>
						<Text color={theme.muted}>
							{model} · {t.judge} {ready.decision} · {place(ready)}
						</Text>
					</Text>
				</Box>
			</Box>
		</Box>
	);
}

export function UserLine({n, text}: {n: number | null; text: string}) {
	return (
		<Box marginTop={1}>
			<Box flexShrink={0}>
				<Text color={theme.accent} bold>
					{n ? `R${n}` : '↳'}
				</Text>
				<Text color={theme.accent}> › </Text>
			</Box>
			<WrappedText text={text} bold />
		</Box>
	);
}

export function AnswerLine({a, t}: {a: AnswerEvent; t: Strings}) {
	const final = a.kind === 'final';
	const color = final ? theme.final : theme.interim;
	const rel = a.relation ? ` · ${a.relation} ${a.relation_name}` : '';
	return (
		<Box flexDirection="column" paddingLeft={3}>
			<Box>
				<Box width={2} flexShrink={0}>
					<Text color={color}>{final ? '●' : '◐'}</Text>
				</Box>
				<MarkdownText text={a.text} />
			</Box>
			<Box paddingLeft={2}>
				<Text color={theme.muted}>
					{final ? t.final : t.interim} · {a.source}
					{rel}
				</Text>
			</Box>
		</Box>
	);
}

export function Note({text, color}: {text: string; color?: string}) {
	return (
		<Box paddingLeft={3} marginTop={1}>
			<WrappedText text={text} color={color ?? theme.muted} />
		</Box>
	);
}

export function TraceNote({branch, text}: {branch: string; text: string}) {
	return (
		<Box paddingLeft={5}>
			<Text color={theme.muted} wrap="truncate-end">
				↳ {branch ? `${branch} · ` : ''}
				{text}
			</Text>
		</Box>
	);
}

function claimBadge(status: string): {icon: string; color: string} {
	switch (status) {
		case 'confirmed':
			return {icon: '●', color: theme.final};
		case 'in_progress':
			return {icon: '◐', color: theme.interim};
		case 'conflict':
			return {icon: '⚠', color: theme.error};
		case 'superseded':
			return {icon: '↺', color: theme.muted};
		default:
			return {icon: '○', color: theme.muted};
	}
}

/** Structured ontology inspector card rendered for `/state [ref]`. */
export function StateCard({state, t}: {state: StateEvent; t: Strings}) {
	const claims = state.claims.filter(c => c.type !== 'Progress');
	const policyText = Object.entries(state.policy)
		.map(([k, v]) => `${k}=${v}`)
		.join(' · ');
	return (
		<Box paddingLeft={3} marginTop={1}>
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1}>
				<Text>
					<Text color={theme.accent} bold>
						◆ {t.stateTitle}
					</Text>
					<Text color={theme.muted}>
						{' '}
						· {state.ref}@{state.sha.slice(0, 7)}
					</Text>
				</Text>
				{claims.length === 0 ? (
					<Box marginTop={1}>
						<Text color={theme.muted}>{t.stateEmpty}</Text>
					</Box>
				) : (
					<Box flexDirection="column" marginTop={1}>
						{claims.map(c => {
							const badge = claimBadge(c.status);
							const deps = c.depends_on?.length ? ` ← ${c.depends_on.join(', ')}` : '';
							const val = c.value === undefined || c.value === null ? '' : String(c.value);
							return (
								<Box key={c.id} flexDirection="column">
									<Box flexShrink={1}>
										<Box flexShrink={0}>
											<Text color={badge.color}>{badge.icon} </Text>
										</Box>
										<Box flexShrink={1}>
											<Text>
												<Text color={theme.code}>{c.id}</Text>
												<Text color={theme.muted}> [{c.type}]</Text>
												{val ? <Text> {val}</Text> : null}
												{c.from ? <Text color={theme.muted}> ({c.from})</Text> : null}
												{deps ? <Text color={theme.muted}>{deps}</Text> : null}
											</Text>
										</Box>
									</Box>
									{c.check ? (
										<Box paddingLeft={2}>
											<Text color={theme.muted}>check: {c.check}</Text>
										</Box>
									) : null}
								</Box>
							);
						})}
					</Box>
				)}
				<Box marginTop={1} flexDirection="column">
					<Text color={theme.muted}>
						{t.stateOpen}: {state.open.length ? state.open.join(', ') : t.statusNone} · {t.stateCancelled}:{' '}
						{state.cancelled.length ? state.cancelled.join(', ') : t.statusNone}
					</Text>
					{policyText ? (
						<Text color={theme.muted}>
							{t.statePolicy}: {policyText}
						</Text>
					) : null}
				</Box>
			</Box>
		</Box>
	);
}

/** Live agent cockpit card rendered for `/status`. */
export function StatusCard({status, verbose, t}: {status: StatusEvent; verbose: boolean; t: Strings}) {
	const modelPart = status.model && status.model !== status.llm ? ` · ${status.model}` : '';
	const effortPart = status.effort ? ` · ${t.effort} ${status.effort}` : '';
	const policyText = Object.entries(status.policy)
		.map(([k, v]) => `${k}=${v}`)
		.join(' · ');
	const modeLabel = status.writes
		? status.guarded
			? t.statusReadWriteGuarded
			: t.statusReadWrite
		: t.statusReadOnly;
	const toolList = status.tools ?? [];
	const mcpList = status.mcp ?? [];
	return (
		<Box paddingLeft={3} marginTop={1}>
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1}>
				<Text>
					<Text color={theme.accent} bold>
						◆ {t.statusTitle}
					</Text>
					<Text color={theme.muted}>
						{' '}
						v{status.version} · main@{status.head}
						{verbose ? ` · ${t.verboseBadge}` : ''}
					</Text>
				</Text>
				<Box flexDirection="column" marginTop={1}>
					<Text>
						<Text color={theme.muted}>{t.statusProvider}: </Text>
						<Text color={theme.accent} bold>
							{status.llm}
						</Text>
						<Text>
							{modelPart}
							{effortPart} · {t.judge} {status.decision}
						</Text>
					</Text>
					<Text>
						<Text color={theme.muted}>{t.statusWorkspace}: </Text>
						<Text color={theme.code}>{status.workspace || status.repo}</Text>
						<Text color={theme.muted}> ({modeLabel})</Text>
					</Text>
					{toolList.length ? (
						<Text>
							<Text color={theme.muted}>{t.statusTools}: </Text>
							<Text>{toolList.join(', ')}</Text>
						</Text>
					) : null}
					<Text>
						<Text color={theme.muted}>{t.statusMcp}: </Text>
						<Text>{mcpList.length ? mcpList.map(m => m.name).join(', ') : t.statusNone}</Text>
					</Text>
					<Text>
						<Text color={theme.muted}>{t.statusRules}: </Text>
						<Text>{status.agents_md.length ? status.agents_md.join(', ') : t.statusNone}</Text>
						<Text color={theme.muted}> · {t.statusSkills}: </Text>
						<Text>{status.skills.join(', ')}</Text>
					</Text>
					<Text>
						<Text color={theme.muted}>{t.statusClaims}: </Text>
						<Text color={theme.final}>● {status.claims.confirmed}</Text>
						<Text color={theme.muted}> · </Text>
						<Text color={theme.interim}>◐ {status.claims.in_progress}</Text>
						<Text color={theme.muted}> · </Text>
						<Text color={status.claims.conflict ? theme.error : theme.muted}>⚠ {status.claims.conflict}</Text>
						<Text color={theme.muted}> · total {status.claims.total} ({t.requests(status.requests)})</Text>
					</Text>
					<Text>
						<Text color={theme.muted}>{t.statusBranches}: </Text>
						<Text>{status.open.length ? status.open.map(o => o.branch).join(', ') : t.idle}</Text>
						{status.cancelled.length ? <Text color={theme.muted}> · cancelled {status.cancelled.length}</Text> : null}
					</Text>
					<Text>
						<Text color={theme.muted}>{t.statusPolicy}: </Text>
						<Text>{policyText}</Text>
					</Text>
				</Box>
			</Box>
		</Box>
	);
}

/** Tools & MCP inspector card rendered for `/tools` and `/mcp`. */
export function ToolsCard({info, t}: {info: ToolsEvent; t: Strings}) {
	const modeLabel = info.writes
		? info.guarded
			? t.statusReadWriteGuarded
			: t.statusReadWrite
		: t.statusReadOnly;
	return (
		<Box paddingLeft={3} marginTop={1}>
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1}>
				<Text>
					<Text color={theme.accent} bold>
						◆ {t.toolsTitle}
					</Text>
					<Text color={theme.muted}>
						{' '}
						· {modeLabel} · {t.toolsChecks}: {info.checks ? t.toolsOn : t.toolsOff}
					</Text>
				</Text>
				<Box flexDirection="column" marginTop={1}>
					<Text>
						<Text color={theme.muted}>{t.toolsBuiltIn}: </Text>
						<Text>{info.tools.join(', ')}</Text>
					</Text>
					<Text>
						<Text color={theme.muted}>{t.toolsMcp}: </Text>
						{info.mcp.length === 0 ? <Text color={theme.muted}>{t.toolsNoMcp}</Text> : null}
					</Text>
					{info.mcp.map(m => (
						<Box key={m.name} paddingLeft={2}>
							<Text>
								<Text color={theme.final}>● </Text>
								<Text color={theme.code}>{m.name}</Text>
								<Text color={theme.muted}> ({m.transport}) </Text>
								<Text color={theme.muted}>{m.summary}</Text>
							</Text>
						</Box>
					))}
				</Box>
			</Box>
		</Box>
	);
}

/** Branches card rendered for `/branches`. */
export function BranchesCard({branches, t}: {branches: BranchesEvent; t: Strings}) {
	return (
		<Box paddingLeft={3} marginTop={1}>
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1}>
				<Text color={theme.accent} bold>
					◆ {t.branchesTitle}
				</Text>
				<Box flexDirection="column" marginTop={1}>
					<Text>
						<Text color={theme.final} bold>
							● main
						</Text>
						<Text color={theme.muted}>
							{' '}
							@{branches.main.sha} · {branches.main.claims} claims · {branches.main.subject}
						</Text>
					</Text>
					<Box marginTop={1} flexDirection="column">
						<Text color={theme.muted}>{t.branchesOpen}</Text>
						{branches.open.length === 0 ? (
							<Text color={theme.muted}>  {t.branchesNone}</Text>
						) : (
							branches.open.map(b => (
								<Text key={b.branch}>
									{'  '}
									<Text color={theme.interim}>◐ {b.branch}</Text>
									<Text color={theme.muted}> @{b.sha} · </Text>
									<Text>{b.title}</Text>
									{b.check_blocked ? <Text color={theme.error}> [check failed]</Text> : null}
								</Text>
							))
						)}
					</Box>
					{branches.cancelled.length > 0 && (
						<Box marginTop={1} flexDirection="column">
							<Text color={theme.muted}>{t.branchesCancelled}</Text>
							{branches.cancelled.map(b => (
								<Text key={b.branch} color={theme.muted}>
									{'  '}✕ {b.branch} @{b.sha} · {b.subject}
								</Text>
							))}
						</Box>
					)}
				</Box>
			</Box>
		</Box>
	);
}

/** Claim diff card rendered for `/diff [ref]`. */
export function DiffCard({diff, t}: {diff: DiffEvent; t: Strings}) {
	const empty = diff.added.length === 0 && diff.changed.length === 0 && diff.removed.length === 0;
	return (
		<Box paddingLeft={3} marginTop={1}>
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1}>
				<Text>
					<Text color={theme.accent} bold>
						◆ {t.diffTitle}
					</Text>
					<Text color={theme.muted}>
						{' '}
						· {diff.ref} ({diff.base ? `${diff.base}..${diff.head}` : diff.head})
					</Text>
				</Text>
				{diff.subject ? <Text color={theme.muted}>{diff.subject}</Text> : null}
				<Box flexDirection="column" marginTop={1}>
					{empty ? (
						<Text color={theme.muted}>{t.diffEmpty}</Text>
					) : (
						<>
							{diff.added.map(c => (
								<Text key={`+${c.id}`}>
									<Text color={theme.final} bold>
										+{' '}
									</Text>
									<Text color={theme.code}>{c.id}</Text>
									<Text color={theme.muted}> [{c.type}] </Text>
									<Text>{String(c.value ?? '')}</Text>
								</Text>
							))}
							{diff.changed.map(c => (
								<Text key={`~${c.id}`}>
									<Text color={theme.interim} bold>
										~{' '}
									</Text>
									<Text color={theme.code}>{c.id}</Text>
									<Text color={theme.muted}>: {String(c.old_value ?? '')} → </Text>
									<Text>{String(c.new_value ?? '')}</Text>
								</Text>
							))}
							{diff.removed.map(c => (
								<Text key={`-${c.id}`}>
									<Text color={theme.error} bold>
										-{' '}
									</Text>
									<Text color={theme.code}>{c.id}</Text>
									<Text color={theme.muted}> {String(c.value ?? '')}</Text>
								</Text>
							))}
						</>
					)}
				</Box>
			</Box>
		</Box>
	);
}

/** Policy card rendered for `/policy`. */
export function PolicyCard({policy, t}: {policy: PolicyEvent; t: Strings}) {
	return (
		<Box paddingLeft={3} marginTop={1}>
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1}>
				<Text color={theme.accent} bold>
					◆ {t.policyTitle}
				</Text>
				<Box flexDirection="column" marginTop={1}>
					{Object.entries(policy.policy).map(([k, v]) => (
						<Text key={k}>
							<Text color={theme.code}>{k}</Text>
							<Text color={theme.muted}>: </Text>
							<Text bold color={policy.changed === k ? theme.final : undefined}>
								{v}
							</Text>
						</Text>
					))}
				</Box>
				<Box marginTop={1}>
					<Text color={theme.muted}>{t.policyHint}</Text>
				</Box>
			</Box>
		</Box>
	);
}

/** The clarifying question still waiting for a reply, pinned right above the prompt that answers it. */
export function Asked({n, question}: {n: number; question: string}) {
	return (
		<Box paddingLeft={1}>
			<Box flexShrink={0}>
				<Text color={theme.interim} bold>
					? R{n}{' '}
				</Text>
			</Box>
			<WrappedText text={question} />
		</Box>
	);
}

/** Interactive fuzzy command palette (`Ctrl+P` or `/palette`). */
export function CommandPalette({t, onPick, onCancel}: {t: Strings; onPick: (cmd: MatchedCmd) => void; onCancel: () => void}) {
	const [query, setQuery] = useState('');
	const [idx, setIdx] = useState(0);
	const matches = matchCommands(query, t, 10);
	const safeIdx = matches.length ? Math.min(idx, matches.length - 1) : 0;

	useInput((input, key) => {
		if (key.escape || (key.ctrl && input === 'p')) {
			onCancel();
			return;
		}
		if (key.upArrow || (key.tab && key.shift)) {
			if (matches.length) setIdx(x => (x - 1 + matches.length) % matches.length);
		} else if (key.downArrow || key.tab) {
			if (matches.length) setIdx(x => (x + 1) % matches.length);
		} else if (key.return) {
			if (matches[safeIdx]) onPick(matches[safeIdx]!);
		} else if (key.backspace || key.delete) {
			setQuery(q => q.slice(0, -1));
			setIdx(0);
		} else if (input && !key.ctrl && !key.meta) {
			setQuery(q => q + input.replace(/[\r\n]/g, ''));
			setIdx(0);
		}
	});

	return (
		<Box width="100%" overflowX="hidden">
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1} overflowX="hidden">
			<Text bold wrap="truncate-end">
				<Text color={theme.accent}>◆ </Text>
				{t.paletteTitle}
			</Text>
			<Box marginTop={1}>
				<Box flexShrink={0}>
					<Text color={theme.accent}>› </Text>
				</Box>
				<Box flexShrink={1} minWidth={0}>
					{query ? (
						<Text wrap="truncate-end">
							{query}
							<Text inverse> </Text>
						</Text>
					) : (
						<Text wrap="truncate-end">
							<Text inverse> </Text>
							<Text color={theme.muted}>{t.palettePlaceholder}</Text>
						</Text>
					)}
				</Box>
			</Box>
			<Box flexDirection="column" marginTop={1}>
				{matches.length === 0 ? (
					<Text color={theme.muted}>  {t.paletteEmpty}</Text>
				) : (
					matches.map((c, k) => {
						const on = k === safeIdx;
						return (
							<Box key={c.name}>
								<Box flexShrink={0}>
									<Text color={theme.accent}>{on ? '❯ ' : '  '}</Text>
								</Box>
								<Box width={22} flexShrink={0}>
									<Text bold={on} color={on ? theme.accent : theme.code} wrap="truncate-end">
										{c.name}
										{c.args ? ` ${c.args}` : ''}
									</Text>
								</Box>
								<Box flexShrink={1} minWidth={0}>
									<Text color={on ? undefined : theme.muted} wrap="truncate-end">
										{c.desc}
										{c.shortcut ? ` (${c.shortcut})` : ''}
									</Text>
								</Box>
							</Box>
						);
					})
				)}
			</Box>
			<Box marginTop={1}>
				<Text color={theme.muted} wrap="truncate-end">{t.paletteHint}</Text>
			</Box>
			</Box>
		</Box>
	);
}

/** Multi-line prompt with cursor, history, paste, live `/` slash autocomplete, and quick Ctrl shortcuts. */
export function Prompt({
	onSubmit,
	placeholder,
	active,
	history = [],
	reply = false,
	t,
	onShortcut,
}: {
	onSubmit: (text: string) => void;
	placeholder: string;
	active: boolean;
	history?: string[];
	reply?: boolean;
	t?: Strings;
	onShortcut?: (cmd: string) => void;
}) {
	const [value, setValue] = useState('');
	const [cursor, setCursor] = useState(0);
	const [back, setBack] = useState(-1);
	const [slashIdx, setSlashIdx] = useState(0);

	const slashMode = Boolean(t && value.startsWith('/') && !value.includes(' ') && !value.includes('\n'));
	const suggestions: MatchedCmd[] = slashMode && t ? matchCommands(value, t, 6, false) : [];
	const safeSlashIdx = suggestions.length ? Math.min(slashIdx, suggestions.length - 1) : 0;

	const put = (v: string, c = v.length) => {
		setValue(v);
		setCursor(Math.max(0, Math.min(v.length, c)));
		setSlashIdx(0);
	};
	usePaste(
		text => {
			const clean = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
			put(value.slice(0, cursor) + clean + value.slice(cursor), cursor + clean.length);
		},
		{isActive: active},
	);
	const send = (text: string) => {
		if (!text.trim()) return;
		setBack(-1);
		onSubmit(text);
	};
	useInput(
		(input, key) => {
			// Global power shortcuts (OpenClaw / Hermes inspired)
			if (key.ctrl && onShortcut) {
				if (input === 'p') {
					onShortcut('/palette');
					return;
				}
				if (input === 'l') {
					onShortcut('/model');
					return;
				}
				if (input === 'o') {
					onShortcut('/verbose');
					return;
				}
				if (input === 'g') {
					onShortcut('/log');
					return;
				}
				if (input === 't') {
					onShortcut('/state');
					return;
				}
			}
			// Multiline newline insertion: Shift+Enter, Alt/Option+Enter, or Ctrl+J (raw LF '\n' in Ink)
			if ((key.return && (key.shift || key.meta)) || (key.ctrl && input === 'j') || input === '\n') {
				put(value.slice(0, cursor) + '\n' + value.slice(cursor), cursor + 1);
				return;
			}
			// Tab completes highlighted slash command
			if (key.tab && suggestions.length > 0) {
				const picked = suggestions[safeSlashIdx]!;
				const next = picked.args ? `${picked.name} ` : picked.name;
				put(next, next.length);
				return;
			}
			if (key.return) {
				if (!value.trim()) return;
				if (suggestions.length > 0) {
					const picked = suggestions[safeSlashIdx]!;
					const exact = value.trim().toLowerCase();
					const chosen =
						exact === picked.name || (picked.aliases ?? []).includes(exact) ? value : picked.name;
					put('');
					send(chosen);
					return;
				}
				put('');
				send(value);
			} else if (input && /[\r\n]/.test(input) && !key.ctrl && !key.meta) {
				// fast typing or a terminal without bracketed paste: text and Enter arrive in one chunk
				const lines = input.split(/\r\n|\r|\n/);
				const last = lines.pop()!;
				lines.forEach((line, i) => send(i === 0 ? value.slice(0, cursor) + line + value.slice(cursor) : line));
				put(last);
			} else if (key.backspace || key.delete) {
				if (cursor > 0) put(value.slice(0, cursor - 1) + value.slice(cursor), cursor - 1);
			} else if (key.leftArrow) {
				setCursor(c => Math.max(0, c - 1));
			} else if (key.rightArrow) {
				setCursor(c => Math.min(value.length, c + 1));
			} else if (key.home || (key.ctrl && input === 'a')) {
				setCursor(0);
			} else if (key.end || (key.ctrl && input === 'e')) {
				setCursor(value.length);
			} else if (key.ctrl && input === 'u') {
				put(value.slice(cursor), 0);
			} else if (key.ctrl && input === 'w') {
				const head = value.slice(0, cursor).replace(/\S+\s*$/, '');
				put(head + value.slice(cursor), head.length);
			} else if (key.upArrow || key.downArrow) {
				if (suggestions.length > 0) {
					setSlashIdx(s =>
						key.upArrow ? (s - 1 + suggestions.length) % suggestions.length : (s + 1) % suggestions.length,
					);
				} else {
					const i = Math.max(-1, Math.min(history.length - 1, back + (key.upArrow ? 1 : -1)));
					setBack(i);
					put(i < 0 ? '' : history[i]!);
				}
			} else if (key.escape) {
				put('');
			} else if (input && !key.ctrl && !key.meta && !key.tab) {
				const clean = input.replace(/[\r\n]+/g, ' ');
				put(value.slice(0, cursor) + clean + value.slice(cursor), cursor + clean.length);
			}
		},
		{isActive: active},
	);

	// Split multiline composer text and locate cursor line + column
	const lines = value.split('\n');
	let curLine = 0;
	let curCol = cursor;
	for (let i = 0; i < lines.length; i++) {
		if (curCol <= lines[i]!.length) {
			curLine = i;
			break;
		}
		curCol -= lines[i]!.length + 1;
	}

	return (
		<Box flexDirection="column" width="100%">
			<Box borderStyle="round" borderColor={!active ? theme.muted : reply ? theme.interim : theme.accent} paddingX={1}>
				<Box flexShrink={0}>
					<Text color={reply ? theme.interim : theme.accent}>{reply ? '↳ › ' : '› '}</Text>
				</Box>
				<Box flexDirection="column" flexShrink={1} minWidth={0}>
					{value ? (
						lines.map((line, lIdx) => {
							if (lIdx !== curLine) return <Text key={lIdx}>{line || ' '}</Text>;
							const at = line[curCol] ?? ' ';
							return (
								<Text key={lIdx}>
									{line.slice(0, curCol)}
									<Text inverse>{at}</Text>
									{line.slice(curCol + 1)}
								</Text>
							);
						})
					) : (
						<Text>
							<Text inverse> </Text>
							<Text color={theme.muted}>{placeholder}</Text>
						</Text>
					)}
				</Box>
			</Box>
			{suggestions.length > 0 && t && (
				<Box flexDirection="column" paddingLeft={2} marginBottom={0} width="100%" overflowX="hidden">
					{suggestions.map((c, k) => {
						const on = k === safeSlashIdx;
						return (
							<Box key={c.name}>
								<Box flexShrink={0}>
									<Text color={theme.accent}>{on ? '❯ ' : '  '}</Text>
								</Box>
								<Box width={20} flexShrink={0}>
									<Text bold={on} color={on ? theme.accent : theme.code} wrap="truncate-end">
										{c.name}
										{c.args ? ` ${c.args}` : ''}
									</Text>
								</Box>
								<Box flexShrink={1} minWidth={0}>
									<Text color={on ? undefined : theme.muted} wrap="truncate-end">
										{c.desc}
									</Text>
								</Box>
							</Box>
						);
					})}
					<Text color={theme.muted} wrap="truncate-end">  {t.slashHint}</Text>
				</Box>
			)}
		</Box>
	);
}

/** Sign-ins first, then API keys, then offline. Only ready rows can be picked. */
export function Picker({connections, initial, t, onPick, onCancel}: {
	connections: Connection[];
	initial: string;
	t: Strings;
	onPick: (c: Connection) => void;
	onCancel?: () => void;
}) {
	const ready = connections.filter(c => c.ready);
	const [i, setI] = useState(Math.max(0, ready.findIndex(c => c.id === initial)));
	useInput((_input, key) => {
		if (key.upArrow) setI(x => (x - 1 + ready.length) % ready.length);
		else if (key.downArrow || key.tab) setI(x => (x + 1) % ready.length);
		else if (key.return && ready[i]) onPick(ready[i]!);
		else if (key.escape && onCancel) onCancel();
	});
	const groups: [Connection['kind'], string][] = [
		['sign-in', t.signIn],
		['api-key', t.apiKey],
		['offline', t.offline],
	];
	const chosen = ready[i]?.id;
	return (
		<Box width="100%" overflowX="hidden">
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1} overflowX="hidden">
			<Text bold wrap="truncate-end">
				<Text color={theme.accent}>◆ </Text>
				{t.pickTitle}
			</Text>
			{groups.map(([kind, title]) => (
				<Box key={kind} flexDirection="column" marginTop={1}>
					<Text color={theme.muted} wrap="truncate-end">{title}</Text>
					{connections
						.filter(c => c.kind === kind)
						.map(c => {
							const on = c.id === chosen;
							return (
								<Box key={c.id}>
									<Box flexShrink={0}>
										<Text color={theme.accent}>{on ? '❯ ' : '  '}</Text>
										<Text color={c.ready ? theme.final : theme.muted}>{c.ready ? '● ' : '○ '}</Text>
									</Box>
									<Box width={12} flexShrink={0}>
										<Text bold={on} color={c.ready ? undefined : theme.muted} wrap="truncate-end">
											{c.label}
										</Text>
									</Box>
									<Box flexShrink={1} minWidth={0}>
										<Text color={theme.muted} wrap="truncate-end">{c.detail}</Text>
									</Box>
								</Box>
							);
						})}
				</Box>
			))}
			<Box marginTop={1} flexDirection="column">
				<Text color={theme.muted} wrap="truncate-end">{t.signInHelp}</Text>
				<Text color={theme.muted} wrap="truncate-end">{t.pickHint}</Text>
			</Box>
			</Box>
		</Box>
	);
}

/** Earlier conversations, newest first: the first request, when it last answered, how many requests. */
export function ResumePicker({conversations, t, onPick, onCancel}: {
	conversations: Conversation[];
	t: Strings;
	onPick: (c: Conversation) => void;
	onCancel: () => void;
}) {
	const [i, setI] = useState(0);
	const n = conversations.length;
	useInput((_input, key) => {
		if (key.upArrow) setI(x => (x - 1 + n) % n);
		else if (key.downArrow || key.tab) setI(x => (x + 1) % n);
		else if (key.return && conversations[i]) onPick(conversations[i]!);
		else if (key.escape) onCancel();
	});
	const now = Date.now() / 1000;
	return (
		<Box width="100%" overflowX="hidden">
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1} overflowX="hidden">
			<Text bold wrap="truncate-end">
				<Text color={theme.accent}>◆ </Text>
				{t.resumeTitle}
			</Text>
			<Box flexDirection="column" marginTop={1}>
				{conversations.map((c, k) => {
					const on = k === i;
					return (
						<Box key={c.repo}>
							<Box flexShrink={0}>
								<Text color={theme.accent}>{on ? '❯ ' : '  '}</Text>
							</Box>
							<Box width={4} flexShrink={0}>
								<Text color={theme.muted}>{k + 1}</Text>
							</Box>
							<Box flexShrink={1} minWidth={0}>
								<Text wrap="truncate-end" bold={on}>
									{c.title || t.untitled}
									<Text color={theme.muted}>
										{'  '}
										{t.ago(now - c.updated)} · {t.requests(c.requests)}
									</Text>
								</Text>
							</Box>
						</Box>
					);
				})}
			</Box>
			<Box marginTop={1}>
				<Text color={theme.muted} wrap="truncate-end">{t.resumeHint}</Text>
			</Box>
			</Box>
		</Box>
	);
}

/** Interactive model or effort picker: arrows or tab move, enter selects, esc cancels. */
export function TunePicker({title, llm, choices, current, t, onPick, onCancel}: {
	title: string;
	llm: string;
	choices: string[];
	current: string;
	t: Strings;
	onPick: (choice: string) => void;
	onCancel: () => void;
}) {
	const [i, setI] = useState(Math.max(0, choices.indexOf(current)));
	const n = choices.length;
	useInput((_input, key) => {
		if (key.upArrow || (key.tab && key.shift)) setI(x => (x - 1 + n) % n);
		else if (key.downArrow || key.tab) setI(x => (x + 1) % n);
		else if (key.return && choices[i]) onPick(choices[i]!);
		else if (key.escape) onCancel();
	});
	return (
		<Box width="100%" overflowX="hidden">
			<Box flexDirection="column" borderStyle="round" borderColor={theme.accent} paddingX={1} flexShrink={1} overflowX="hidden">
			<Text bold wrap="truncate-end">
				<Text color={theme.accent}>◆ </Text>
				{title}
				<Text color={theme.muted}> · {llm}</Text>
			</Text>
			<Box flexDirection="column" marginTop={1}>
				{choices.map((c, k) => {
					const on = k === i;
					const active = c === current;
					return (
						<Box key={c}>
							<Box flexShrink={0}>
								<Text color={theme.accent}>{on ? '❯ ' : '  '}</Text>
								<Text color={active ? theme.final : theme.muted}>{active ? '● ' : '○ '}</Text>
							</Box>
							<Box flexShrink={1} minWidth={0}>
								<Text wrap="truncate-end">
									<Text bold={on} color={on ? theme.accent : undefined}>
										{c}
									</Text>
									{active && (
										<Text color={theme.muted}>
											{'  '}
											{t.current}
										</Text>
									)}
								</Text>
							</Box>
						</Box>
					);
				})}
			</Box>
			<Box marginTop={1}>
				<Text color={theme.muted} wrap="truncate-end">{t.tuneHint}</Text>
			</Box>
			</Box>
		</Box>
	);
}
