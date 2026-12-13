// Dark and light (white) theme palettes, terminal look detection, live DEC 2031 / OSC 11 protocol handling,
// and React context for GOA's Ink terminal UI (PRE-3135).
import React, {createContext, useContext} from 'react';
import {PassThrough} from 'node:stream';
import {log} from './log.js';

export type ThemeMode = 'auto' | 'dark' | 'light';
export type ResolvedTheme = 'dark' | 'light';

export const THEME_MODES: readonly ThemeMode[] = ['auto', 'dark', 'light'];

export type ThemePalette = {
	accent: string;
	subHeading: string;
	interim: string;
	final: string;
	error: string;
	code: string;
	link: string;
	quote: string;
	muted: string;
	border: string;
};

/** Dark-background palette tuned for #151619 / #000000 (every token >= 4.5:1 WCAG AA contrast). */
export const DARK_PALETTE: ThemePalette = {
	accent: '#9b82ff',
	subHeading: '#c4b5fd',
	interim: '#fbbf24',
	final: '#4ade80',
	error: '#f87171',
	code: '#38bdf8',
	link: '#60a5fa',
	quote: '#9ca3af',
	muted: '#9ca3af',
	border: '#8b74f7',
};

/** Light (white)-background palette tuned for #FFFFFF / #F5F6F8 (every token >= 4.5:1 WCAG AA contrast). */
export const LIGHT_PALETTE: ThemePalette = {
	accent: '#5b3ce6',
	subHeading: '#6d28d9',
	interim: '#9a5400',
	final: '#157a3a',
	error: '#c41e2a',
	code: '#0369a1',
	link: '#0b6bc4',
	quote: '#52525b',
	muted: '#5b5f66',
	border: '#6d52e8',
};

export const PALETTES: Record<ResolvedTheme, ThemePalette> = {
	dark: DARK_PALETTE,
	light: LIGHT_PALETTE,
};

export const DEC_COLOR_SCHEME_ENABLE = '\x1b[?2031h';
export const DEC_COLOR_SCHEME_DISABLE = '\x1b[?2031l';
export const DEC_COLOR_SCHEME_QUERY = '\x1b[?996n';
export const OSC_BG_QUERY = '\x1b]11;?\x07';

const MODE_ALIASES: Record<string, ThemeMode> = {
	auto: 'auto',
	system: 'auto',
	dark: 'dark',
	light: 'light',
	white: 'light',
};

/** Normalize a theme name (`auto`/`system`, `dark`, `light`/`white`), or return null if invalid. */
export function normalizeThemeMode(raw?: string | null): ThemeMode | null {
	if (!raw) return null;
	return MODE_ALIASES[raw.trim().toLowerCase()] ?? null;
}

/** Infer 'dark' or 'light' from rxvt/iTerm2/Preconquer `COLORFGBG` (e.g. `15;0` dark, `0;15` light). */
export function detectFromColorFgBg(value?: string): ResolvedTheme | null {
	if (!value) return null;
	const parts = value
		.split(';')
		.map(p => p.trim())
		.filter(Boolean);
	for (let i = parts.length - 1; i >= 0; i--) {
		const tok = parts[i]!;
		if (/^\d+$/.test(tok)) {
			const bg = Number(tok);
			if (bg === 7 || (bg >= 9 && bg <= 15)) return 'light';
			if (bg >= 0 && bg <= 8) return 'dark';
			return null;
		}
	}
	return null;
}

/** Infer terminal look from environment hints (`COLORFGBG`, `TERM_BACKGROUND`, `BAT_THEME`). */
export function detectEnvTheme(env: NodeJS.ProcessEnv = process.env): ResolvedTheme | null {
	const fgbg = detectFromColorFgBg(env['COLORFGBG']);
	if (fgbg) return fgbg;
	const tb = (env['TERM_BACKGROUND'] ?? '').trim().toLowerCase();
	if (tb === 'dark' || tb === 'light') return tb;
	const bat = (env['BAT_THEME'] ?? '').trim().toLowerCase();
	if (bat.includes('light')) return 'light';
	if (bat.includes('dark')) return 'dark';
	return null;
}

/** Resolve user theme mode (`auto`/`dark`/`light`) to concrete `'dark'` or `'light'`. */
export function resolveTheme(
	mode: ThemeMode,
	terminal: ResolvedTheme | null,
	env: NodeJS.ProcessEnv = process.env,
): ResolvedTheme {
	if (mode === 'dark' || mode === 'light') return mode;
	return terminal ?? detectEnvTheme(env) ?? 'dark';
}

function channelNorm(hex: string): number {
	const max = (1 << (hex.length * 4)) - 1;
	return max > 0 ? parseInt(hex, 16) / max : 0;
}

function relativeLuminance(r: number, g: number, b: number): number {
	const lin = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
	return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

const DEC_997_RE = /^\x1b\[\?997;([12])n$/;
const OSC_11_RE = /^\x1b\]11;rgb:([0-9a-fA-F]{1,4})\/([0-9a-fA-F]{1,4})\/([0-9a-fA-F]{1,4})(?:\x07|\x1b\\)$/;

/** Parse a single complete DEC 997 (`CSI ? 997 ; 1|2 n`) or OSC 11 background reply. */
export function parseColorSchemeReply(seq: string): ResolvedTheme | null {
	const dec = DEC_997_RE.exec(seq);
	if (dec) return dec[1] === '1' ? 'dark' : 'light';
	const osc = OSC_11_RE.exec(seq);
	if (osc) {
		const lum = relativeLuminance(channelNorm(osc[1]!), channelNorm(osc[2]!), channelNorm(osc[3]!));
		return lum >= 0.45 ? 'light' : 'dark';
	}
	return null;
}

const MAX_CARRY = 64;
const DEC_PREFIX = '\x1b[?997;';
const OSC_PREFIX = '\x1b]11;';

/**
 * Strip complete DEC 997 (`CSI ? 997 ; 1|2 n`) and OSC 11 (`OSC 11 ; rgb:... BEL|ST`) terminal color-scheme
 * replies from an input chunk without corrupting normal keystrokes, arrow keys, or bracketed pastes.
 * Any partial prefix of those exact two replies at the end of the chunk is returned in `carry`.
 */
export function stripColorSchemeReplies(
	chunk: string,
	carry = '',
): {pass: string; carry: string; schemes: ResolvedTheme[]} {
	const text = carry + chunk;
	const schemes: ResolvedTheme[] = [];
	let pass = '';
	let i = 0;

	while (i < text.length) {
		const esc = text.indexOf('\x1b', i);
		if (esc === -1) {
			pass += text.slice(i);
			return {pass, carry: '', schemes};
		}
		if (esc > i) {
			pass += text.slice(i, esc);
			i = esc;
		}
		const rem = text.slice(i);
		// Lone ESC at end of chunk: wait briefly in case a split reply follows.
		if (rem.length === 1) {
			return {pass, carry: rem, schemes};
		}
		const second = rem[1]!;

		// Candidate 1: DEC Mode 2031 notification `CSI ? 997 ; 1|2 n`
		if (second === '[') {
			if (rem.length < DEC_PREFIX.length) {
				if (DEC_PREFIX.startsWith(rem)) return {pass, carry: rem, schemes};
				pass += rem[0]!;
				i += 1;
				continue;
			}
			if (rem.startsWith(DEC_PREFIX)) {
				const end = rem.indexOf('n', DEC_PREFIX.length);
				if (end === -1) {
					if (rem.length <= 16 && /^\x1b\[\?997;[0-9]*$/.test(rem)) {
						return {pass, carry: rem, schemes};
					}
					pass += rem[0]!;
					i += 1;
					continue;
				}
				const seq = rem.slice(0, end + 1);
				const parsed = parseColorSchemeReply(seq);
				if (parsed) {
					schemes.push(parsed);
					i += seq.length;
					continue;
				}
			}
			pass += rem[0]!;
			i += 1;
			continue;
		}

		// Candidate 2: OSC 11 reply `ESC ] 11 ; rgb:rrrr/gggg/bbbb (BEL | ESC \)`
		if (second === ']') {
			if (rem.length < OSC_PREFIX.length) {
				if (OSC_PREFIX.startsWith(rem)) return {pass, carry: rem, schemes};
				pass += rem[0]!;
				i += 1;
				continue;
			}
			if (rem.startsWith(OSC_PREFIX)) {
				let endIdx = -1;
				let endLen = 0;
				for (let k = OSC_PREFIX.length; k < rem.length && k < MAX_CARRY; k++) {
					if (rem[k] === '\x07') {
						endIdx = k;
						endLen = 1;
						break;
					}
					if (rem[k] === '\x1b') {
						if (k + 1 >= rem.length) {
							return {pass, carry: rem, schemes};
						}
						if (rem[k + 1] === '\\') {
							endIdx = k;
							endLen = 2;
							break;
						}
						break;
					}
				}
				if (endIdx !== -1) {
					const seq = rem.slice(0, endIdx + endLen);
					const parsed = parseColorSchemeReply(seq);
					if (parsed) {
						schemes.push(parsed);
						i += seq.length;
						continue;
					}
				} else if (rem.length < MAX_CARRY && /^\x1b\]11;[a-zA-Z0-9:/]*$/.test(rem)) {
					return {pass, carry: rem, schemes};
				}
			}
			pass += rem[0]!;
			i += 1;
			continue;
		}

		// Any other ESC sequence: pass the ESC byte through untouched.
		pass += rem[0]!;
		i += 1;
	}
	return {pass, carry: '', schemes};
}

export type ThemeSubscription = {
	stdin: NodeJS.ReadStream;
	getLatest(): ResolvedTheme | null;
	subscribe(fn: (scheme: ResolvedTheme) => void): () => void;
	close(): void;
};

/**
 * Wrap a TTY `stdin` so DEC 2031 (`CSI ? 997 ; 1|2 n`) and OSC 11 (`OSC 11 ; rgb:...`) replies are captured
 * before Ink consumes them, and send the subscription + initial probe on `stdout`.
 */
export function createThemeSubscription(
	source: NodeJS.ReadStream,
	stdout: NodeJS.WriteStream,
	flushDelayMs = 15,
): ThemeSubscription {
	const listeners = new Set<(scheme: ResolvedTheme) => void>();
	let latest: ResolvedTheme | null = null;
	const emitScheme = (s: ResolvedTheme) => {
		if (latest === s) return;
		latest = s;
		log(`terminal color scheme detected: ${s}`);
		for (const fn of listeners) fn(s);
	};

	if (!source.isTTY || !stdout.isTTY) {
		return {
			stdin: source,
			getLatest: () => latest,
			subscribe: fn => {
				listeners.add(fn);
				return () => listeners.delete(fn);
			},
			close() {},
		};
	}

	const proxy = new PassThrough();
	Object.defineProperties(proxy, {
		isTTY: {get: () => Boolean(source.isTTY), configurable: true},
		isRaw: {get: () => Boolean(source.isRaw), configurable: true},
		setRawMode: {
			value: (mode: boolean) => {
				if (typeof source.setRawMode === 'function') source.setRawMode(mode);
				return proxy;
			},
			configurable: true,
		},
		ref: {
			value: () => {
				source.ref?.();
				return proxy;
			},
			configurable: true,
		},
		unref: {
			value: () => {
				source.unref?.();
				return proxy;
			},
			configurable: true,
		},
	});

	let carry = '';
	let flushTimer: ReturnType<typeof setTimeout> | null = null;
	const clearFlush = () => {
		if (flushTimer) {
			clearTimeout(flushTimer);
			flushTimer = null;
		}
	};
	const flushCarry = () => {
		clearFlush();
		if (carry) {
			const out = carry;
			carry = '';
			proxy.write(out);
		}
	};
	const onData = (chunk: Buffer | string) => {
		clearFlush();
		const text = typeof chunk === 'string' ? chunk : chunk.toString('utf8');
		const res = stripColorSchemeReplies(text, carry);
		carry = res.carry;
		for (const s of res.schemes) emitScheme(s);
		if (res.pass) proxy.write(res.pass);
		if (carry) {
			flushTimer = setTimeout(flushCarry, flushDelayMs);
			flushTimer.unref?.();
		}
	};
	const onEnd = () => {
		flushCarry();
		proxy.end();
	};
	source.on('data', onData);
	source.on('end', onEnd);

	let closed = false;
	try {
		stdout.write(DEC_COLOR_SCHEME_ENABLE + DEC_COLOR_SCHEME_QUERY + OSC_BG_QUERY);
	} catch {
		// ignore closed stdout
	}

	return {
		stdin: proxy as unknown as NodeJS.ReadStream,
		getLatest: () => latest,
		subscribe(fn) {
			listeners.add(fn);
			if (latest) fn(latest);
			return () => listeners.delete(fn);
		},
		close() {
			if (closed) return;
			closed = true;
			clearFlush();
			source.off('data', onData);
			source.off('end', onEnd);
			try {
				stdout.write(DEC_COLOR_SCHEME_DISABLE);
			} catch {
				// ignore closed stdout
			}
		},
	};
}

export type ThemeState = {
	mode: ThemeMode;
	resolved: ResolvedTheme;
	palette: ThemePalette;
};

const ThemeContext = createContext<ThemeState>({
	mode: 'auto',
	resolved: 'dark',
	palette: DARK_PALETTE,
});

export function ThemeProvider({
	mode,
	resolved,
	children,
}: {
	mode: ThemeMode;
	resolved: ResolvedTheme;
	children: React.ReactNode;
}) {
	const value: ThemeState = {mode, resolved, palette: PALETTES[resolved]};
	return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

/** Active dark or light color palette for the current GOA terminal theme. */
export function useTheme(): ThemePalette {
	return useContext(ThemeContext).palette;
}

/** Full theme state (`mode`, `resolved`, and `palette`). */
export function useThemeState(): ThemeState {
	return useContext(ThemeContext);
}
