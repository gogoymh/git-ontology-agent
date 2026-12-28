import {useEffect, useRef, useState} from 'react';
import {Box, Static, Text, useApp} from 'ink';
import {copyToClipboard, defaultExportPath, formatTranscriptMarkdown, saveExportFile, type TranscriptEntry} from './commands.js';
import {ConversationLookup, type LookupView} from './conversation_lookup.js';
import {
	AnswerLine,
	Asked,
	BranchesCard,
	CommandPalette,
	DiffCard,
	Elapsed,
	Header,
	Note,
	Picker,
	PolicyCard,
	Prompt,
	ResumePicker,
	Spinner,
	StateCard,
	StatusCard,
	ThemePicker,
	ToolsCard,
	TraceNote,
	TunePicker,
	UserLine,
	type NoteTone,
} from './components.js';
import type {
	AnswerEvent,
	AuthInfo,
	BranchesEvent,
	Connection,
	Conversation,
	DiffEvent,
	Engine,
	EngineEvent,
	LogoutResult,
	LookupRequest,
	OpenTask,
	Pending,
	PolicyEvent,
	Ready,
	StateEvent,
	StatusEvent,
	ToolsEvent,
	TuneEvent,
} from './engine.js';
import {detectLang, strings} from './i18n.js';
import {log} from './log.js';
import {
	PALETTES,
	ThemeProvider,
	detectEnvTheme,
	normalizeThemeMode,
	resolveTheme,
	useTheme,
	type ResolvedTheme,
	type ThemeMode,
} from './theme.js';

export type Deps = {
	listConnections(): Promise<AuthInfo>;
	saveDefault(spec: string): Promise<void>;
	logoutTool?(tool: 'claude' | 'codex'): Promise<LogoutResult>;
	/** `repo`: a resumed conversation to open instead of the one the UI started on. */
	start(llm: string, decision: string, repo?: string): Engine;
	listConversations?(exclude: string): Promise<Conversation[]>;
	copyText?(text: string): Promise<void>;
	writeExport?(filePath: string, content: string): string;
	/** Subscribe to live terminal color-scheme changes (DEC 2031 / OSC 11). */
	subscribeTerminalTheme?(fn: (scheme: ResolvedTheme) => void): () => void;
};
export type Boot = {llm?: string; decision?: string; lang?: string; theme?: ThemeMode; terminalTheme?: ResolvedTheme | null};

type Item =
	| {id: number; kind: 'header'; ready: Ready; first: boolean}
	| {id: number; kind: 'user'; n: number | null; text: string}
	| {id: number; kind: 'answer'; a: AnswerEvent}
	| {id: number; kind: 'state'; state: StateEvent}
	| {id: number; kind: 'status'; status: StatusEvent; verbose: boolean}
	| {id: number; kind: 'tools'; info: ToolsEvent}
	| {id: number; kind: 'branches'; branches: BranchesEvent}
	| {id: number; kind: 'diff'; diff: DiffEvent}
	| {id: number; kind: 'policy'; policy: PolicyEvent}
	| {id: number; kind: 'trace'; branch: string; text: string}
	| {id: number; kind: 'note'; text: string; color?: string; tone?: NoteTone};
type NewItem = Item extends infer I ? (I extends {id: number} ? Omit<I, 'id'> : never) : never;
type Phase = 'checking' | 'pick' | 'finding' | 'resume' | 'tune' | 'theme' | 'palette' | 'logging-out' | 'starting' | 'ready' | 'stopped';
type TunePick = {what: 'model' | 'effort'; llm: string; choices: string[]; current: string};

export function App({boot, deps}: {boot: Boot; deps: Deps}) {
	const {exit} = useApp();
	const [phase, setPhase] = useState<Phase>('checking');
	const [items, setItems] = useState<Item[]>([]);
	const [clearSeq, setClearSeq] = useState(0);
	const [auth, setAuth] = useState<AuthInfo | null>(null);
	const [ready, setReady] = useState<Ready | null>(null);
	const [lookup, setLookup] = useState<LookupView | null>(null);
	const lookupSeq = useRef(0);
	const readyRef = useRef<Ready | null>(null);
	const [sessionLang, setSessionLang] = useState<string | null>(null);
	const [tasks, setTasks] = useState<OpenTask[]>([]);
	const [taskStarted, setTaskStarted] = useState<Record<string, number>>({});
	const [pending, setPending] = useState<Pending | null>(null); // the question the next message answers
	const [steps, setSteps] = useState<Record<string, string>>({});
	const [reading, setReading] = useState(0);
	const [readingNote, setReadingNote] = useState('');
	const [verbose, setVerbose] = useState(false);
	const verboseRef = useRef(false);
	verboseRef.current = verbose;
	const [tuned, setTuned] = useState<{model: string; effort: string}>({model: '', effort: ''}); // the status line's model · effort
	const engine = useRef<Engine | null>(null);
	const connSeq = useRef(0);
	const stopping = useRef<Promise<void> | null>(null); // every engine still quitting: the next start waits for all
	const ids = useRef(0);
	const headers = useRef(0);
	const shown = useRef(new Set<string>()); // answers commits on screen: history never draws one twice
	const lastAnswer = useRef<string>('');
	const transcript = useRef<TranscriptEntry[]>([]);
	const [earlier, setEarlier] = useState<Conversation[]>([]); // the /resume list on screen
	const [tunePick, setTunePick] = useState<TunePick | null>(null); // the /model or /effort picker on screen
	const [logoutTarget, setLogoutTarget] = useState<'claude' | 'codex'>('claude');
	const repo = useRef<string | undefined>(undefined); // the conversation /resume opened; /connect keeps it
	const model = useRef({llm: boot.llm ?? 'auto', decision: boot.decision ?? 'auto'}); // what the engine runs on
	const [recall, setRecall] = useState<string[]>([]); // prompt ↑↓, newest first
	const initialExplicitTheme = normalizeThemeMode(boot.theme) ?? normalizeThemeMode(process.env['GOA_THEME']);
	const explicitThemeRef = useRef<boolean>(initialExplicitTheme !== null);
	const [themeMode, setThemeMode] = useState<ThemeMode>(() => initialExplicitTheme ?? 'auto');
	const [terminalTheme, setTerminalTheme] = useState<ResolvedTheme | null>(() =>
		boot.terminalTheme !== undefined ? boot.terminalTheme : detectEnvTheme(),
	);
	const resolvedTheme = resolveTheme(themeMode, terminalTheme);
	const colors = PALETTES[resolvedTheme];
	const prevResolvedTheme = useRef<ResolvedTheme>(resolvedTheme);
	const t = strings(ready?.lang ?? sessionLang ?? detectLang(boot.lang));
	// The engine's events reach `handle` through the listener set at launch, a closure of that render: it reads the
	// strings of the language the engine said in `ready` through this ref, not the `t` of before `ready`.
	const strs = useRef(t);
	strs.current = t;

	useEffect(() => {
		if (!deps.subscribeTerminalTheme) return;
		return deps.subscribeTerminalTheme(scheme => {
			setTerminalTheme(scheme);
		});
	}, [deps.subscribeTerminalTheme]);

	useEffect(() => {
		if (prevResolvedTheme.current === resolvedTheme) return;
		const prev = prevResolvedTheme.current;
		prevResolvedTheme.current = resolvedTheme;
		log(`theme switched ${prev} -> ${resolvedTheme} (mode=${themeMode})`);
		if (process.stdout.isTTY) process.stdout.write('\x1b[2J\x1b[H');
		setClearSeq(n => n + 1);
	}, [resolvedTheme, themeMode]);

	const add = (...items: NewItem[]) =>
		setItems(xs => [...xs, ...items.map(i => ({...i, id: ids.current++}) as Item)]);

	const handle = (e: EngineEvent) => {
		switch (e.type) {
			case 'conversation_lookup':
				setLookup(v => v && 'id' in v && v.id === e.id ? {...v, result: e} : v);
				break;
			case 'ready': {
				readyRef.current = e;
				setReady(e);
				setSessionLang(e.lang);
				setPending(e.pending ?? null); // asked before a restart: git still waits for the reply
				setTuned({model: e.model ?? '', effort: e.effort ?? ''});
				if (!explicitThemeRef.current && e.theme) {
					const saved = normalizeThemeMode(e.theme);
					if (saved) setThemeMode(saved);
				}
				add({kind: 'header', ready: e, first: headers.current++ === 0});
				setPhase('ready');
				break;
			}
			case 'history': {
				// a user turn is drawn with the answer after it, so both are skipped when that answer is on screen
				const fresh: NewItem[] = [];
				const histEntries: TranscriptEntry[] = [];
				let users: NewItem[] = [];
				let pendingUsers: TranscriptEntry[] = [];
				for (const item of e.items) {
					if (item.type === 'user') {
						users.push({kind: 'user', n: item.n, text: item.text});
						pendingUsers.push({kind: 'user', n: item.n, text: item.text});
					} else {
						if (!shown.current.has(item.commit)) {
							shown.current.add(item.commit);
							fresh.push(...users, {kind: 'answer', a: item});
							histEntries.push(...pendingUsers, {kind: 'answer', a: item});
							if (!e.older) lastAnswer.current = item.text;
						}
						users = [];
						pendingUsers = [];
					}
				}
				if (histEntries.length) {
					transcript.current = e.older ? [...histEntries, ...transcript.current] : [...transcript.current, ...histEntries];
				}
				const asked = e.items.flatMap(i => (i.type === 'user' ? [i.text] : [])).reverse();
				setRecall(r => uniq(e.older ? [...r, ...asked] : [...r, ...asked.filter(x => !r.includes(x))]));
				log(`history ${e.older ? 'page' : 'start'}: ${e.items.length} items, ${fresh.length} new, more=${e.more ?? '?'}`);
				if (e.older) {
					if (fresh.length) add({kind: 'note', text: strs.current.earlier}, ...fresh, {kind: 'note', text: strs.current.earlierEnd(!!e.more)});
					else add({kind: 'note', text: strs.current.noOlder});
				} else if (fresh.length) add(...fresh);
				break;
			}
			case 'user':
				transcript.current.push({kind: 'user', n: e.n, text: e.text});
				add({kind: 'user', n: e.n, text: e.text});
				break;
			case 'answer':
				shown.current.add(e.commit);
				lastAnswer.current = e.text;
				transcript.current.push({kind: 'answer', a: e});
				add({kind: 'answer', a: e});
				break;
			case 'step':
				setSteps(s => ({...s, [e.branch]: e.subject}));
				if (verboseRef.current) add({kind: 'trace', branch: e.branch, text: e.subject});
				break;
			case 'progress':
				if (e.branch) setSteps(s => ({...s, [e.branch]: e.text}));
				else setReadingNote(e.text);
				if (verboseRef.current) add({kind: 'trace', branch: e.branch, text: e.text});
				break;
			case 'tasks':
				setTasks(e.open);
				setTaskStarted(prev => {
					const now = Date.now();
					const next: Record<string, number> = {};
					for (const task of e.open) next[task.branch] = prev[task.branch] ?? now;
					return next;
				});
				setPending(e.pending ?? null);
				break;
			case 'tune':
				tune(e);
				break;
			case 'theme':
				if (e.error) {
					add({kind: 'note', text: `✕ ${e.error}`, tone: 'error'});
				} else {
					const norm = normalizeThemeMode(e.mode);
					if (norm) setThemeMode(norm);
				}
				break;
			case 'state':
				add({kind: 'state', state: e});
				break;
			case 'status':
				add({kind: 'status', status: e, verbose: verboseRef.current});
				break;
			case 'tools':
				add({kind: 'tools', info: e});
				break;
			case 'branches':
				add({kind: 'branches', branches: e});
				break;
			case 'diff':
				add({kind: 'diff', diff: e});
				break;
			case 'policy':
				if (e.changed) {
					add({kind: 'note', text: `✓ ${strs.current.policyUpdated(e.changed, e.policy[e.changed]!)}`, tone: 'accent'});
				} else {
					add({kind: 'policy', policy: e});
				}
				break;
			case 'stopped':
				if (!e.tasks.length) {
					add({kind: 'note', text: strs.current.stopNone});
				} else if (e.tasks.length === 1) {
					const one = e.tasks[0]!;
					add({kind: 'note', text: `✓ ${strs.current.stoppedOne(one.branch, one.cancelled_ref)}`, tone: 'accent'});
				} else {
					add({kind: 'note', text: `✓ ${strs.current.stoppedMany(e.tasks.length)}`, tone: 'accent'});
				}
				break;
			case 'cleared': {
				log(`cleared conversation${e.archived ? ` (archived ${e.archived})` : ''}`);
				setLookup(null);
				shown.current.clear();
				lastAnswer.current = '';
				transcript.current = [];
				setTasks([]);
				setTaskStarted({});
				setPending(null);
				setSteps({});
				setReading(0);
				setReadingNote('');
				if (process.stdout.isTTY) process.stdout.write('\x1b[2J\x1b[H');
				setClearSeq(n => n + 1);
				const fresh: Item[] = [];
				if (readyRef.current) fresh.push({id: ids.current++, kind: 'header', ready: readyRef.current, first: true});
				fresh.push({id: ids.current++, kind: 'note', text: `✓ ${strs.current.cleared(!!e.archived)}`, tone: 'accent'});
				setItems(fresh);
				break;
			}
			case 'submitted':
				setReading(r => Math.max(0, r - 1));
				setReadingNote('');
				break;
			case 'log':
				add({kind: 'note', text: e.text});
				break;
			case 'error':
				add({kind: 'note', text: `✕ ${e.message}`, tone: 'error'});
				setReading(0);
				setReadingNote('');
				break;
			case 'exit': {
				const tail = e.stderr.trim().split('\n').slice(-3).join('\n');
				add({kind: 'note', text: [strings(detectLang(boot.lang)).exited(e.code), tail].filter(Boolean).join('\n'), tone: 'error'});
				setPhase('stopped');
				setLookup(null);
				setTunePick(null);
				setTasks([]);
				setTaskStarted({});
				setPending(null);
				setReading(0);
				setReadingNote('');
				break;
			}
		}
	};

	/** The engine's answer to `/model` or `/effort`: the choices, the switch, or a usage line. */
	const tune = (e: TuneEvent) => {
		const t = strs.current;
		setTuned({model: e.model, effort: e.effort});
		if (e.changed && readyRef.current) {
			readyRef.current = {...readyRef.current, model: e.model, effort: e.effort};
		}
		const what = e.ask === 'effort' ? 'effort' : 'model';
		const choices = what === 'model' ? e.models : e.efforts ?? [];
		const current = what === 'model' ? e.model : e.effort;
		if (e.error) {
			log(`${what} refused: ${e.error}`);
			const usage = what === 'model' ? t.modelUsage(choices) : t.effortUsage(choices);
			add({kind: 'note', text: choices.length ? usage : `✕ ${e.error}`, tone: 'error'});
		} else if (e.changed) {
			log(`${what} changed to ${current} on ${e.llm}`);
			add({kind: 'note', text: `✓ ${engineLine(e.llm, e.model, e.effort, t)}  ${t.fromNext}`, tone: 'accent'});
		} else if (!choices.length) {
			add({kind: 'note', text: what === 'model' ? t.noModel(e.llm) : t.noEffort(e.llm), tone: 'error'});
		} else {
			log(`${what} picker opened for ${e.llm} (${choices.length} choices, current=${current || 'default'})`);
			setTunePick({what, llm: e.llm, choices, current});
			setPhase('tune');
		}
	};

	const connect = (llm: string, decision: string) => {
		const seq = ++connSeq.current;
		const old = engine.current;
		engine.current = null;
		const quit = old?.stop();
		if (quit && typeof quit.then === 'function') {
			const all: Promise<void> = Promise.all([stopping.current, quit]).then(() => {
				if (stopping.current === all) stopping.current = null;
			});
			stopping.current = all;
		}
		const wait = stopping.current;
		model.current = {llm, decision};
		log(`connect llm=${llm} decision=${decision}${repo.current ? ` repo=${repo.current}` : ''}${wait ? ' (waiting for the previous engine to stop)' : ''}`);
		setPhase('starting');
		setLookup(null);
		setTunePick(null);
		setTasks([]);
		setTaskStarted({});
		setPending(null);
		setSteps({});
		setReading(0);
		const launch = () => {
			if (connSeq.current !== seq) return;
			const e = deps.start(llm, decision, repo.current);
			engine.current = e;
			e.on(ev => {
				if (engine.current === e) handle(ev);
			});
		};
		if (wait) {
			void wait.then(launch, launch);
		} else {
			launch();
		}
	};

	const choose = async (always: boolean) => {
		const back = phase;
		setPhase('checking');
		let info: AuthInfo;
		try {
			info = await deps.listConnections();
		} catch (err) {
			log(`listing connections failed: ${(err as Error).message}`);
			add({kind: 'note', text: `✕ ${(err as Error).message}`, tone: 'error'});
			if (!always) connect('auto', boot.decision ?? 'auto');
			else setPhase(back);
			return;
		}
		if (!always && info.default.source !== 'auto') {
			connect('auto', boot.decision ?? 'auto'); // GOA_LLM or a saved choice: no question to ask
			return;
		}
		setAuth(info);
		setPhase('pick');
	};

	useEffect(() => {
		if (boot.llm) connect(boot.llm, boot.decision ?? 'auto');
		else void choose(false);
		return () => {
			++connSeq.current;
			void engine.current?.stop();
		};
	}, []);

	const pick = (c: Connection) => {
		deps.saveDefault(c.id).catch(err => log(`saving default failed: ${(err as Error).message}`));
		connect(c.id, boot.decision ?? 'auto');
	};

	/** `/resume`: the earlier conversations to pick from, or straight to the Nth with `/resume N`. */
	const resume = async (arg?: string) => {
		const back = phase;
		const n = arg === undefined ? 0 : Number(arg);
		if (arg !== undefined && !(Number.isInteger(n) && n > 0)) {
			add({kind: 'note', text: t.resumeUsage(Math.max(1, earlier.length)), tone: 'error'});
			return;
		}
		if (!deps.listConversations) return;
		setPhase('finding');
		let list: Conversation[];
		try {
			list = await deps.listConversations(ready?.repo ?? '');
		} catch (err) {
			log(`listing conversations failed: ${(err as Error).message}`);
			add({kind: 'note', text: `✕ ${(err as Error).message}`, tone: 'error'});
			setPhase(back);
			return;
		}
		log(`resume: ${list.length} conversations${n ? `, asked for #${n}` : ''}`);
		if (!list.length) {
			add({kind: 'note', text: t.resumeNone});
			setPhase(back);
		} else if (n > list.length) {
			add({kind: 'note', text: t.resumeUsage(list.length), tone: 'error'});
			setPhase(back);
		} else if (n) {
			reopen(list[n - 1]!);
		} else {
			setEarlier(list);
			setPhase('resume');
		}
	};

	const reopen = (c: Conversation) => {
		log(`resume ${c.repo}`);
		repo.current = c.repo;
		add({kind: 'note', text: `↺ ${t.resuming(c.title || t.untitled)}`, tone: 'accent'});
		connect(model.current.llm, model.current.decision);
	};

	const applyThemeMode = (next: ThemeMode) => {
		explicitThemeRef.current = true;
		setThemeMode(next);
		engine.current?.send({type: 'theme', mode: next});
		const nextResolved = resolveTheme(next, terminalTheme);
		log(`theme set to ${next} (resolved=${nextResolved})`);
		add({kind: 'note', text: `✓ ${strs.current.themeChanged(next, nextResolved)}`, tone: 'accent'});
	};

	/** `/logout [claude|codex]`: sign out via the official CLI and open `/connect` if the active engine used it. */
	const logout = async (rawArg: string) => {
		const activeProvider = (readyRef.current?.llm ?? model.current.llm).split(':')[0]!;
		let tool: 'claude' | 'codex';
		if (rawArg) {
			const low = rawArg.trim().toLowerCase();
			if (low === 'claude' || low === 'claude-code') tool = 'claude';
			else if (low === 'codex') tool = 'codex';
			else {
				add({kind: 'note', text: t.logoutUsage, tone: 'error'});
				return;
			}
		} else if (activeProvider === 'claude-code') {
			tool = 'claude';
		} else if (activeProvider === 'codex') {
			tool = 'codex';
		} else {
			add({kind: 'note', text: t.logoutNotSignIn(activeProvider), tone: 'error'});
			return;
		}
		if (!deps.logoutTool) return;
		const back = phase;
		setLogoutTarget(tool);
		setPhase('logging-out');
		try {
			const res = await deps.logoutTool(tool);
			log(`logout ${tool} ok (cleared_default=${res.cleared_default})`);
		} catch (err) {
			log(`logout ${tool} failed: ${(err as Error).message}`);
			add({kind: 'note', text: `✕ ${(err as Error).message}`, tone: 'error'});
			setPhase(back);
			return;
		}
		const provider = tool === 'claude' ? 'claude-code' : 'codex';
		const switching = activeProvider === provider;
		if (switching) {
			++connSeq.current;
			const old = engine.current;
			engine.current = null;
			const quit = old?.stop();
			if (quit && typeof quit.then === 'function') {
				const all: Promise<void> = Promise.all([stopping.current, quit]).then(() => {
					if (stopping.current === all) stopping.current = null;
				});
				stopping.current = all;
			}
			readyRef.current = null;
			setReady(null);
			setTunePick(null);
			setTasks([]);
			setTaskStarted({});
			setPending(null);
			setSteps({});
			setReading(0);
			setReadingNote('');
			add({kind: 'note', text: `✓ ${strs.current.loggedOut(tool, true)}`, tone: 'accent'});
			void choose(true);
		} else {
			add({kind: 'note', text: `✓ ${strs.current.loggedOut(tool, false)}`, tone: 'accent'});
			setPhase(back);
		}
	};

	const copyLast = async () => {
		const text = lastAnswer.current;
		if (!text) {
			add({kind: 'note', text: strs.current.copyNone});
			return;
		}
		const copier = deps.copyText ?? copyToClipboard;
		try {
			await copier(text);
			log(`copied last answer (${text.length} chars)`);
			add({kind: 'note', text: `✓ ${strs.current.copied(text.length)}`, tone: 'accent'});
		} catch (err) {
			log(`copy failed: ${(err as Error).message}`);
			add({kind: 'note', text: `✕ ${strs.current.copyFailed((err as Error).message)}`, tone: 'error'});
		}
	};

	const exportChat = (rawPath: string) => {
		if (!transcript.current.length) {
			add({kind: 'note', text: strs.current.exportEmpty});
			return;
		}
		const md = formatTranscriptMarkdown(readyRef.current, transcript.current);
		const target = rawPath || defaultExportPath(readyRef.current?.workspace || undefined);
		const writer = deps.writeExport ?? saveExportFile;
		try {
			const saved = writer(target, md);
			log(`exported ${transcript.current.length} entries to ${saved}`);
			add({kind: 'note', text: `✓ ${strs.current.exported(saved, transcript.current.length)}`, tone: 'accent'});
		} catch (err) {
			log(`export failed: ${(err as Error).message}`);
			add({kind: 'note', text: `✕ ${strs.current.exportFailed((err as Error).message)}`, tone: 'error'});
		}
	};

	const openLookup = (request: LookupRequest, previous: (number | undefined)[] = []) => {
		const e = engine.current;
		if (!e) return;
		const id = ++lookupSeq.current;
		setLookup({id, request, previous});
		e.send({...request, id});
	};

	const runSlash = (text: string) => {
		const [head, arg] = text.split(/\s+/);
		const cmd = head!.toLowerCase();
		const rest = text.slice(head!.length).trim();
		log(`slash ${cmd}`);
		if (cmd === '/help') add({kind: 'note', text: strs.current.help.join('\n')});
		else if (cmd === '/log') engine.current?.send({type: 'log'});
		else if (cmd === '/state' || cmd === '/claims' || cmd === '/plan') {
			engine.current?.send({type: 'state', ref: rest || 'main'});
		} else if (cmd === '/status') {
			engine.current?.send({type: 'status'});
		} else if (cmd === '/tools' || cmd === '/mcp') {
			engine.current?.send({type: 'tools'});
		} else if (cmd === '/branches') {
			engine.current?.send({type: 'branches'});
		} else if (cmd === '/diff') {
			engine.current?.send({type: 'diff', ref: rest || ''});
		} else if (cmd === '/stop' || cmd === '/cancel') {
			engine.current?.send({type: 'stop', branch: rest || ''});
		} else if (cmd === '/policy') {
			if (!rest) {
				engine.current?.send({type: 'policy'});
			} else {
				const parts = rest.split(/\s+/);
				const val = Number(parts[1]);
				if (parts.length !== 2 || !Number.isFinite(val)) {
					add({kind: 'note', text: strs.current.policyUsage, tone: 'error'});
				} else {
					engine.current?.send({type: 'policy', key: parts[0]!, value: val});
				}
			}
		} else if (cmd === '/copy') {
			void copyLast();
		} else if (cmd === '/export') {
			exportChat(rest);
		} else if (cmd === '/verbose') {
			const next = !verboseRef.current;
			setVerbose(next);
			add({kind: 'note', text: `✓ ${next ? strs.current.verboseOn : strs.current.verboseOff}`, tone: 'accent'});
		} else if (cmd === '/palette') {
			setPhase('palette');
		} else if (cmd === '/theme') {
			if (!rest) {
				setPhase('theme');
			} else {
				const next = normalizeThemeMode(rest);
				if (!next) add({kind: 'note', text: strs.current.themeUsage, tone: 'error'});
				else applyThemeMode(next);
			}
		} else if (cmd === '/history') {
			const n = arg === undefined ? 50 : Number(arg);
			if (Number.isInteger(n) && n > 0) engine.current?.send({type: 'history', limit: n});
			else add({kind: 'note', text: strs.current.historyUsage, tone: 'error'});
		} else if (cmd === '/timeline') {
			if (!rest) openLookup({type: 'timeline', limit: 8});
			else {
				const n = /^r?[1-9][0-9]*$/i.test(rest) ? Number(rest.replace(/^r/i, '')) : 0;
				if (Number.isSafeInteger(n) && n > 0) openLookup({type: 'request_detail', n});
				else setLookup({id: ++lookupSeq.current, request: {type: 'request_detail', n: 0}, result: {error: 'request'}, previous: []});
			}
		} else if (cmd === '/search') {
			if (rest) openLookup({type: 'search', query: rest, limit: 8});
			else if (engine.current) setLookup({input: true});
		} else if (cmd === '/connect') void choose(true);
		else if (cmd === '/logout') void logout(rest);
		else if (cmd === '/clear' || cmd === '/new') {
			if (rest) add({kind: 'note', text: strs.current.clearUsage, tone: 'error'});
			else engine.current?.send({type: 'clear'});
		} else if (cmd === '/resume') void resume(arg);
		// the whole rest of the line: `/model opus extra` is refused as a whole, never cut to `opus`
		else if (cmd === '/model') engine.current?.send({type: 'tune', model: rest});
		else if (cmd === '/effort') engine.current?.send({type: 'tune', effort: rest});
		else if (cmd === '/quit' || cmd === '/exit') exit();
		else add({kind: 'note', text: strs.current.unknown(cmd), tone: 'error'});
	};

	const submit = (raw: string) => {
		const text = raw.trim();
		setRecall(r => uniq([raw, ...r]));
		if (text.startsWith('/')) {
			runSlash(text);
			return;
		}
		setReading(r => r + 1);
		engine.current?.send({type: 'submit', text});
	};

	const cancelActive = () => {
		if (!tasks.length) return;
		log(`esc cancel active request (${tasks[tasks.length - 1]!.branch})`);
		engine.current?.send({type: 'stop', branch: ''});
	};

	const overlayOpen = lookup !== null || phase === 'pick' || phase === 'resume' || phase === 'tune' || phase === 'theme' || phase === 'palette';

	return (
		<ThemeProvider mode={themeMode} resolved={resolvedTheme}>
			{/* Ink's Static uses position: absolute; width 100% keeps wrapped rows inside the terminal width. */}
			<Static key={clearSeq} items={items} style={{width: '100%'}}>
				{item => {
					switch (item.kind) {
						case 'header':
							return <Header key={item.id} ready={item.ready} t={t} first={item.first} />;
						case 'user':
							return <UserLine key={item.id} n={item.n} text={item.text} />;
						case 'answer':
							return <AnswerLine key={item.id} a={item.a} t={t} />;
						case 'state':
							return <StateCard key={item.id} state={item.state} t={t} />;
						case 'status':
							return <StatusCard key={item.id} status={item.status} verbose={item.verbose} t={t} />;
						case 'tools':
							return <ToolsCard key={item.id} info={item.info} t={t} />;
						case 'branches':
							return <BranchesCard key={item.id} branches={item.branches} t={t} />;
						case 'diff':
							return <DiffCard key={item.id} diff={item.diff} t={t} />;
						case 'policy':
							return <PolicyCard key={item.id} policy={item.policy} t={t} />;
						case 'trace':
							return <TraceNote key={item.id} branch={item.branch} text={item.text} />;
						default:
							return <Note key={item.id} text={item.text} color={item.color} tone={item.tone} />;
					}
				}}
			</Static>
			<Box flexDirection="column" marginTop={1} width="100%" overflowX="hidden">
				{lookup && (
					<ConversationLookup
						key={'id' in lookup ? lookup.id : 'search-input'}
						view={lookup}
						t={t}
						onClose={() => setLookup(null)}
						onSearch={query => openLookup({type: 'search', query: query.trim(), limit: 8})}
						onOpen={n => openLookup({type: 'request_detail', n})}
						onPage={(before, previous) => {
							if ('request' in lookup && lookup.request.type !== 'request_detail') {
								openLookup({...lookup.request, before}, previous);
							}
						}}
					/>
				)}
				{phase === 'checking' && <Busy text={t.checking} />}
				{phase === 'finding' && <Busy text={t.resumeLoading} />}
				{phase === 'logging-out' && <Busy text={t.loggingOut(logoutTarget)} />}
				{phase === 'resume' && (
					<ResumePicker conversations={earlier} t={t} onPick={reopen} onCancel={() => setPhase(ready && engine.current ? 'ready' : 'stopped')} />
				)}
				{phase === 'palette' && (
					<CommandPalette
						t={t}
						onPick={cmd => {
							setPhase(ready && engine.current ? 'ready' : 'stopped');
							runSlash(cmd.name);
						}}
						onCancel={() => setPhase(ready && engine.current ? 'ready' : 'stopped')}
					/>
				)}
				{phase === 'theme' && (
					<ThemePicker
						current={themeMode}
						resolved={resolvedTheme}
						t={t}
						onPick={picked => {
							setPhase(ready && engine.current ? 'ready' : 'stopped');
							applyThemeMode(picked);
						}}
						onCancel={() => setPhase(ready && engine.current ? 'ready' : 'stopped')}
					/>
				)}
				{phase === 'tune' && tunePick && (
					<TunePicker
						title={tunePick.what === 'model' ? t.modelTitle : t.effortTitle}
						llm={tunePick.llm}
						choices={tunePick.choices}
						current={tunePick.current}
						t={t}
						onPick={choice => {
							log(`${tunePick.what} picked ${choice} on ${tunePick.llm}`);
							setTunePick(null);
							setPhase(ready && engine.current ? 'ready' : 'stopped');
							engine.current?.send(tunePick.what === 'model' ? {type: 'tune', model: choice} : {type: 'tune', effort: choice});
						}}
						onCancel={() => {
							log(`${tunePick.what} picker cancelled`);
							setTunePick(null);
							setPhase(ready && engine.current ? 'ready' : 'stopped');
						}}
					/>
				)}
				{phase === 'starting' && <Busy text={t.starting} />}
				{phase === 'pick' && auth && (
					<Picker
						connections={auth.connections}
						initial={auth.default.llm}
						t={t}
						onPick={pick}
						onCancel={ready && engine.current ? () => setPhase('ready') : undefined}
					/>
				)}
				{reading > 0 && <Busy text={readingNote ? `${t.reading} · ${readingNote}` : t.reading} />}
				{!lookup && tasks.map(task => (
					<Box key={task.branch} paddingLeft={1} width="100%">
						<Box flexShrink={0}>
							{task.check_blocked ? <Text color={colors.error}>⏸</Text> : <Spinner color={colors.interim} />}
							<Text color={task.check_blocked ? colors.error : colors.accent}> {task.branch} </Text>
						</Box>
						<Box flexShrink={1} minWidth={0}>
							<Text wrap="truncate-end">
								{oneLine(task.title)}
								{task.check_blocked ? (
									<Text color={colors.error}> · {t.taskCheckBlocked}</Text>
								) : (
									<Text color={colors.muted}>{steps[task.branch] ? ` · ${oneLine(steps[task.branch]!)}` : ''}</Text>
								)}
							</Text>
						</Box>
						{!task.check_blocked && taskStarted[task.branch] ? (
							<Box flexShrink={0}>
								<Elapsed since={taskStarted[task.branch]!} />
							</Box>
						) : null}
					</Box>
				))}
				{!overlayOpen && pending && <Asked n={pending.n} question={pending.question} />}
				{!overlayOpen && (
					<Prompt
						active={phase === 'ready'}
						placeholder={pending ? t.replyTo(pending.n) : t.placeholder}
						reply={!!pending}
						onSubmit={submit}
						history={recall}
						t={t}
						onShortcut={runSlash}
						onCancel={tasks.length > 0 ? cancelActive : undefined}
					/>
				)}
				<Box paddingX={1} justifyContent="space-between" width="100%" overflowX="hidden">
					<Box flexShrink={1} minWidth={0} marginRight={2}>
						<Text color={colors.muted} wrap="truncate-end">
							{lookup ? '' : tasks.length > 0 ? t.hintsActive : t.hints}
						</Text>
					</Box>
					<Box flexShrink={0}>
						<Text color={colors.muted} wrap="truncate-end">
							{verbose ? `[${t.verboseBadge}] · ` : ''}
							{ready ? `${engineLine(ready.llm, tuned.model, tuned.effort, t)} · ` : ''}
							{tasks.length ? t.open(tasks.length) : t.idle}
						</Text>
					</Box>
				</Box>
			</Box>
		</ThemeProvider>
	);
}

/** `claude-code · opus · effort high`: what the status line and a switch say the engine runs on. */
function engineLine(llm: string, model: string, effort: string, t: {effort: string}): string {
	return [llm, model && model !== 'default' && llm !== 'offline' ? model : '', effort ? `${t.effort} ${effort}` : ''].filter(Boolean).join(' · ');
}

const RECALL = 200;
const uniq = (xs: string[]) => [...new Set(xs)].slice(0, RECALL);

/** Collapse embedded newlines so single-line live rows (tasks, busy) never grow in height or misalign logUpdate erases. */
const oneLine = (text: string) => text.replace(/[\r\n]+/g, ' ').trim();

function Busy({text}: {text: string}) {
	const colors = useTheme();
	return (
		<Box paddingLeft={1} width="100%">
			<Box flexShrink={0}>
				<Spinner />
				<Text> </Text>
			</Box>
			<Box flexShrink={1} minWidth={0}>
				<Text color={colors.muted} wrap="truncate-end">
					{oneLine(text)}
				</Text>
			</Box>
		</Box>
	);
}
