// The Python engine as a child process: `python -m goa serve`, JSON lines both ways.
import {spawn, execFile} from 'node:child_process';
import {existsSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createInterface} from 'node:readline';
import {log} from './log.js';

/** A clarifying question still waiting for a reply: the next message answers it instead of opening a request. */
export type Pending = {n: number; question: string};
export type Ready = {
	type: 'ready';
	version: string;
	llm: string;
	model: string;
	/** The effort level the engine's LLM runs at; empty for its default or an engine without one. */
	effort?: string;
	decision: string;
	lang: string;
	repo: string;
	/** The folder GOA's work steps read (GOA_WORKSPACE, else the folder holding `.goa`); empty when there is none. */
	workspace?: string;
	/** Persisted UI theme preference (`auto` | `dark` | `light`). */
	theme?: string;
	pending?: Pending | null;
};
export type AnswerEvent = {
	type: 'answer';
	kind: 'interim' | 'final';
	text: string;
	request: string;
	relation: string;
	relation_name: string;
	source: string;
	commit: string;
};
export type UserEvent = {type: 'user'; n: number | null; text: string};
export type HistoryItem = UserEvent | AnswerEvent;
/** `older` marks a page asked for with a history command; `more` says whether older turns remain. */
export type HistoryEvent = {type: 'history'; items: HistoryItem[]; more?: boolean; older?: boolean};
export type LookupList = (
	| {type: 'timeline'}
	| {type: 'search'; query: string}
) & {limit?: number; before?: number};
export type LookupRequest = LookupList | {type: 'request_detail'; n: number};
export type LookupRow = {n: number; question: string | null; answer: string | null};
export type LookupResult =
	| {rows: LookupRow[]; next_before: number | null}
	| {n: number; text: string; answers: AnswerEvent[]}
	| {error: 'request' | 'page' | 'query' | 'missing' | 'read'};
export type LookupEvent = {type: 'conversation_lookup'; id: number} & LookupResult;
/** The answer to a tune command: the current model and effort, the choices, and what changed or why not. */
export type TuneEvent = {
	type: 'tune';
	llm: string;
	model: string;
	models: string[];
	effort: string;
	/** null: this engine has no effort setting. */
	efforts: string[] | null;
	ask: 'model' | 'effort' | '';
	changed: 'model' | 'effort' | '';
	error: string;
};
export type OpenTask = {n: number; title: string; branch: string; check_blocked?: boolean};
export type ClaimItem = {
	id: string;
	type: string;
	value?: unknown;
	from?: string;
	status: string;
	depends_on?: string[];
	label?: string;
	check?: string;
	alternatives?: unknown[];
};
export type StateEvent = {
	type: 'state';
	ref: string;
	sha: string;
	claims: ClaimItem[];
	open: string[];
	cancelled: string[];
	policy: Record<string, number>;
};
export type McpSummary = {name: string; transport: string; summary: string};
export type StatusEvent = {
	type: 'status';
	version: string;
	llm: string;
	model: string;
	effort: string;
	decision: string;
	lang: string;
	theme?: string;
	repo: string;
	workspace: string;
	writes: boolean;
	guarded?: boolean;
	checks?: boolean;
	tools?: string[];
	mcp?: McpSummary[];
	agents_md: string[];
	skills: string[];
	requests: number;
	claims: {total: number; confirmed: number; in_progress: number; conflict: number; invalid: number; superseded: number};
	open: Array<{n: number; title: string; branch: string; requests: string[]; check_blocked: boolean}>;
	cancelled: string[];
	pending: Pending | null;
	policy: Record<string, number>;
	head: string;
};
export type ToolsEvent = {
	type: 'tools';
	llm: string;
	workspace: string;
	tools: string[];
	writes: boolean;
	guarded: boolean;
	guard_dir?: string;
	checks: boolean;
	mcp_config: string;
	mcp: McpSummary[];
};
export type BranchesEvent = {
	type: 'branches';
	main: {sha: string; subject: string; claims: number};
	open: Array<{n: number; branch: string; title: string; sha: string; subject: string; claims: number; check_blocked: boolean}>;
	cancelled: Array<{branch: string; sha: string; subject: string}>;
};
export type DiffEvent = {
	type: 'diff';
	ref: string;
	base: string;
	head: string;
	subject: string;
	added: Array<{id: string; type: string; value: unknown; label: string; status: string; from: string}>;
	changed: Array<{id: string; type: string; label: string; old_value: unknown; new_value: unknown; old_status: string; new_status: string; from: string}>;
	removed: Array<{id: string; type: string; value: unknown; label: string}>;
};
export type StoppedEvent = {
	type: 'stopped';
	tasks: Array<{n: number; branch: string; title: string; cancelled_ref: string}>;
	target: string;
};
export type PolicyEvent = {
	type: 'policy';
	policy: Record<string, number>;
	changed: string;
};
export type ThemeEvent = {
	type: 'theme';
	mode: string;
	resolved: string;
	modes: string[];
	changed: boolean;
	error: string;
};
export type EngineEvent =
	| Ready
	| HistoryEvent
	| LookupEvent
	| AnswerEvent
	| UserEvent
	| {type: 'step'; branch: string; subject: string}
	| {type: 'progress'; branch: string; text: string}
	| {type: 'tasks'; open: OpenTask[]; pending?: Pending | null}
	| TuneEvent
	| ThemeEvent
	| StateEvent
	| StatusEvent
	| ToolsEvent
	| BranchesEvent
	| DiffEvent
	| StoppedEvent
	| PolicyEvent
	| {type: 'cleared'; archived: string}
	| {type: 'submitted'}
	| {type: 'log'; text: string}
	| {type: 'error'; message: string}
	/** The engine's last line when it stops, at end of input and on quit: the question still waiting, as in `ready`. */
	| {type: 'done'; pending?: Pending | null}
	| {type: 'exit'; code: number | null; stderr: string};

/** `/model` and `/effort`: a value switches the next LLM call and is saved for the next run; '' only asks. */
export type Tune = {type: 'tune'; model: string} | {type: 'tune'; effort: string};
export type Command =
	| {type: 'submit'; text: string}
	| Tune
	| {type: 'theme'; mode: string}
	| {type: 'state'; ref?: string}
	| {type: 'status'}
	| {type: 'tools'}
	| {type: 'branches'}
	| {type: 'diff'; ref?: string}
	| {type: 'stop'; branch?: string}
	| {type: 'policy'; key?: string; value?: number}
	| {type: 'clear'}
	| {type: 'log'}
	| {type: 'history'; limit: number}
	| (LookupRequest & {id: number})
	| {type: 'quit'};

export interface Engine {
	on(fn: (e: EngineEvent) => void): () => void;
	send(cmd: Command): void;
	stop(): void | Promise<void>;
}

export type Connection = {id: string; kind: 'sign-in' | 'api-key' | 'offline'; label: string; ready: boolean; detail: string};
export type AuthInfo = {
	connections: Connection[];
	default: {llm: string; decision: string; source: 'env' | 'saved' | 'auto'};
	config: string;
};

const here = dirname(fileURLToPath(import.meta.url));

/** How to run the Python engine: GOA_PYTHON (set by `goa ui`), else python3; a source checkout goes on PYTHONPATH. */
export function python(): {cmd: string; env: NodeJS.ProcessEnv} {
	const env = {...process.env};
	const root = join(here, '..', '..');
	if (existsSync(join(root, 'goa', '__init__.py'))) {
		env['PYTHONPATH'] = [root, env['PYTHONPATH']].filter(Boolean).join(process.platform === 'win32' ? ';' : ':');
	}
	const cmd = env['GOA_PYTHON'] || (process.platform === 'win32' ? 'python' : 'python3');
	return {cmd, env};
}

/** stop() timeline: quit, then SIGTERM after `term`, SIGKILL `kill` later, and give up `giveUp` after SIGTERM. */
export const STOP_MS = {term: 1500, kill: 1500, giveUp: 3000};

/**
 * Escalates until the engine is gone, so a stuck engine can never hold /connect in 'starting'.
 * `release` resolves stop()'s promise even if the process ignores every signal. Returns a cancel.
 * The timers stay ref'd: an awaited stop() must keep Node alive until it settles; cancel clears them.
 */
export function escalateStop(kill: (sig: NodeJS.Signals) => void, exited: () => boolean, release: () => void, ms = STOP_MS): () => void {
	const timers: ReturnType<typeof setTimeout>[] = [];
	const at = (delay: number, fn: () => void) => {
		const t = setTimeout(() => {
			if (!exited()) fn();
		}, delay);
		timers.push(t);
	};
	at(ms.term, () => {
		log(`engine still running ${ms.term}ms after quit; sending SIGTERM`);
		kill('SIGTERM');
		at(ms.kill, () => {
			log(`engine ignored SIGTERM for ${ms.kill}ms; sending SIGKILL`);
			kill('SIGKILL');
		});
		at(ms.giveUp, () => {
			log(`engine did not exit ${ms.giveUp}ms after SIGTERM; releasing stop() anyway`);
			release();
		});
	});
	return () => {
		for (const t of timers) clearTimeout(t);
	};
}

export function spawnEngine(args: string[], cwd = process.cwd(), stopMs = STOP_MS): Engine {
	const py = python();
	const argv = ['-m', 'goa', 'serve', ...args];
	log(`engine start: ${py.cmd} ${argv.join(' ')}`);
	const child = spawn(py.cmd, argv, {cwd, env: py.env, stdio: ['pipe', 'pipe', 'pipe']});
	const listeners = new Set<(e: EngineEvent) => void>();
	const emit = (e: EngineEvent) => {
		for (const fn of listeners) fn(e);
	};
	let stderr = '';
	child.stderr.setEncoding('utf8');
	child.stderr.on('data', (chunk: string) => {
		stderr = (stderr + chunk).slice(-4000);
		for (const line of chunk.split('\n')) if (line.trim()) log(`engine stderr: ${line}`);
	});
	createInterface({input: child.stdout}).on('line', line => {
		if (!line.trim()) return;
		try {
			const e = JSON.parse(line) as EngineEvent;
			const waits = (e.type === 'ready' || e.type === 'tasks' || e.type === 'done') && e.pending ? ` pending R${e.pending.n}` : '';
			log(`event ${e.type}${e.type === 'answer' ? ` ${e.kind} from ${e.source}` : e.type === 'progress' ? ` ${e.branch || '-'} ${e.text}` : e.type === 'history' ? ` ${e.items.length} items` : e.type === 'tune' ? ` ${e.llm} model=${e.model} effort=${e.effort || 'default'}${e.changed ? ` changed ${e.changed}` : ''}${e.error ? ` refused: ${e.error}` : ''}` : e.type === 'cleared' ? (e.archived ? ` archived=${e.archived}` : '') : waits}`);
			emit(e);
		} catch {
			log(`engine wrote a non-JSON line: ${line.slice(0, 200)}`);
		}
	});
	let exited = false;
	let resolveDone!: () => void;
	const done = new Promise<void>(r => {
		resolveDone = r;
	});
	let cancelStop: (() => void) | null = null;
	const finish = () => {
		cancelStop?.();
		cancelStop = null;
		resolveDone();
	};
	child.on('error', err => {
		if (exited) return;
		exited = true;
		log(`engine failed to start: ${err.message}`);
		emit({type: 'exit', code: null, stderr: `${py.cmd}: ${err.message}`});
		finish();
	});
	child.on('exit', code => {
		if (exited) return;
		exited = true;
		log(`engine exit ${code}`);
		emit({type: 'exit', code, stderr});
		finish();
	});
	return {
		on(fn) {
			listeners.add(fn);
			return () => listeners.delete(fn);
		},
		send(cmd) {
			if (exited || !child.stdin.writable) return;
			log(`command ${cmd.type}${cmd.type === 'tune' ? ` ${'model' in cmd ? `model=${cmd.model}` : `effort=${cmd.effort}`}` : ''}`);
			child.stdin.write(JSON.stringify(cmd) + '\n');
		},
		stop() {
			if (exited) return Promise.resolve();
			this.send({type: 'quit'});
			child.stdin.end();
			cancelStop ??= escalateStop(sig => child.kill(sig), () => exited, resolveDone, stopMs);
			return done;
		},
	};
}

function goa(args: string[]): Promise<string> {
	const py = python();
	return new Promise((resolve, reject) => {
		execFile(py.cmd, ['-m', 'goa', ...args], {env: py.env, timeout: 60_000}, (err, stdout, stderr) => {
			for (const line of stderr.split('\n')) if (line.trim()) log(`goa ${args[0]} stderr: ${line}`);
			if (err) reject(new Error((stderr || err.message).trim().split('\n').pop()));
			else resolve(stdout);
		});
	});
}

/** `goa auth --json`: every sign-in and API key, and what `auto` would pick. */
export async function listConnections(): Promise<AuthInfo> {
	const info = JSON.parse(await goa(['auth', '--json'])) as AuthInfo;
	log(`connections: ${info.connections.filter(c => c.ready).map(c => c.id).join(', ')}; default ${info.default.llm} (${info.default.source})`);
	return info;
}

/** `goa auth --use <spec>`: remember the choice so the picker does not ask again. */
export async function saveDefault(spec: string): Promise<void> {
	await goa(['auth', '--use', spec, '--json']);
	log(`saved default ${spec}`);
}

/** Result of `goa logout <tool> --json`. */
export type LogoutResult = {
	ok: boolean;
	tool: 'claude' | 'codex';
	provider: 'claude-code' | 'codex';
	detail: string;
	cleared_default: boolean;
};

/** `goa logout <tool> --json`: sign out of Claude Code or Codex and clear its saved default if set. */
export async function logoutTool(tool: 'claude' | 'codex'): Promise<LogoutResult> {
	const res = JSON.parse(await goa(['logout', tool, '--json'])) as LogoutResult;
	log(`logged out of ${res.tool} (cleared_default=${res.cleared_default})`);
	return res;
}

/** One earlier conversation that `/resume` can open again (`goa resume --json`). */
export type Conversation = {repo: string; title: string; updated: number; requests: number};

/** `goa resume --json`: the conversations that can be resumed, newest first, without the one already open. */
export async function listConversations(exclude = ''): Promise<Conversation[]> {
	const args = ['resume', '--json', ...(exclude ? ['--exclude', exclude] : [])];
	const {conversations} = JSON.parse(await goa(args)) as {conversations: Conversation[]};
	log(`conversations: ${conversations.length} to resume`);
	return conversations;
}
