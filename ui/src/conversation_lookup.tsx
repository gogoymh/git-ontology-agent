import {useRef, useState} from 'react';
import {Box, Text, useBoxMetrics, useInput, useWindowSize, type DOMElement} from 'ink';
import {Prompt} from './components.js';
import type {LookupRequest, LookupResult} from './engine.js';
import type {Strings} from './i18n.js';
import {useTheme} from './theme.js';

export type LookupView =
	| {input: true}
	| {request: LookupRequest; id: number; result?: LookupResult; previous: (number | undefined)[]};

type Props = {
	view: LookupView;
	t: Strings;
	onClose: () => void;
	onSearch: (query: string) => void;
	onOpen: (n: number) => void;
	onPage: (before: number | undefined, previous: (number | undefined)[]) => void;
};

const inline = (text: string) => text.replace(/[\r\n\t]/g, ' ');
// Git blobs can contain pasted terminal output. Keep its control bytes out of the renderer.
const plain = (text: string) => text.replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/g, '');

export function ConversationLookup({view, t, onClose, onSearch, onOpen, onPage}: Props) {
	const colors = useTheme();
	const {rows: terminalRows} = useWindowSize();
	const [selected, setSelected] = useState(0);
	const [scroll, setScroll] = useState(0);
	const content = useRef<DOMElement>(null);
	const {height} = useBoxMetrics(content);
	const result = 'result' in view ? view.result : undefined;
	const found = result && 'rows' in result ? result : undefined;
	const detail = result && 'answers' in result ? result : undefined;
	const request = 'request' in view ? view.request : undefined;
	const isSearch = 'input' in view || request?.type === 'search';
	const previous = 'previous' in view ? view.previous : [];
	const count = found?.rows.length ?? 0;
	const viewport = Math.max(3, Math.min(terminalRows - 7, 18));
	const bottom = Math.max(0, height - viewport);
	const offset = Math.min(scroll, bottom);
	const visibleCount = Math.max(1, Math.floor((terminalRows - 7) / (isSearch ? 2 : 1)));
	const first = Math.max(0, selected - visibleCount + 1);

	useInput((_input, key) => {
		if (key.escape) onClose();
		else if (detail) {
			const delta = key.upArrow ? -1 : key.downArrow ? 1 : key.pageUp ? -viewport : key.pageDown ? viewport : 0;
			if (delta) setScroll(s => Math.max(0, Math.min(bottom, s + delta)));
		} else if (found) {
			if (key.upArrow && count) setSelected(i => Math.max(0, i - 1));
			else if (key.downArrow && count) setSelected(i => Math.min(count - 1, i + 1));
			else if (key.return && found.rows[selected]) onOpen(found.rows[selected]!.n);
			else if ((key.rightArrow || key.pageDown) && found.next_before !== null && request?.type !== 'request_detail') {
				onPage(found.next_before, [...previous, request?.before]);
			} else if ((key.leftArrow || key.pageUp) && previous.length) {
				onPage(previous.at(-1), previous.slice(0, -1));
			}
		}
	});

	const title = isSearch ? t.lookupSearch : request?.type === 'request_detail' && request.n ? `R${request.n}` : t.lookupTimeline;
	const error = result && 'error' in result ? result.error : undefined;
	return (
		<Box width="100%" flexDirection="column" borderStyle="round" borderColor={colors.border} paddingX={1}>
			<Text bold wrap="truncate-end">
				{title}{request?.type === 'search' ? ` · ${plain(inline(request.query))}` : ''}
			</Text>
			{'input' in view ? (
				<Prompt active placeholder={t.lookupInput} onSubmit={onSearch} />
			) : error ? (
				<Text color={colors.error}>
					{error === 'request' ? t.lookupUsage : error === 'missing' && request?.type === 'request_detail'
						? t.lookupMissing(request.n) : error === 'query' ? t.lookupInput : t.lookupFailed}
				</Text>
			) : found ? (
				count ? found.rows.slice(first, first + visibleCount).map((row, i) => (
					<Box key={row.n} flexDirection="column">
						<Text bold={first + i === selected} wrap="truncate-end">
							<Text color={colors.accent}>{first + i === selected ? '❯ ' : '  '}R{row.n}  </Text>
							{row.question === null ? `${t.lookupAnswer} · ${plain(inline(row.answer ?? ''))}`
								: plain(inline(row.question || t.lookupNoText))}
						</Text>
						{row.question !== null && row.answer !== null && (
							<Text wrap="truncate-end" color={colors.muted}>    {t.lookupAnswer} · {plain(inline(row.answer))}</Text>
						)}
					</Box>
				)) : <Text>{isSearch ? t.lookupNoMatches : t.lookupEmpty}</Text>
			) : detail ? (
				// The absolutely positioned content keeps its full height inside the clipped viewport.
				<Box height={height ? Math.min(viewport, height) : viewport} overflow="hidden" contentOffsetY={offset}>
					<Box ref={content} position="absolute" width="100%" flexDirection="column">
						<Box flexShrink={0} flexDirection="column">
							<Text bold>{t.lookupQuestion}</Text>
							<Text>{plain(detail.text || t.lookupNoText)}</Text>
						</Box>
						{detail.answers.map(answer => (
							<Box key={answer.commit} marginTop={1} flexDirection="column" flexShrink={0}>
								<Text bold>{answer.kind === 'final' ? t.lookupFinal : t.lookupInterim}</Text>
								<Text>{plain(answer.text)}</Text>
								{answer.source && <Text color={colors.muted}>{t.lookupSource} · {plain(answer.source)}</Text>}
							</Box>
						))}
						{!detail.answers.length && <Text color={colors.muted}>{t.lookupNoAnswers}</Text>}
					</Box>
				</Box>
			) : <Text>{t.lookupLoading}</Text>}
			<Text color={colors.muted}>
				{count ? [t.lookupHint, previous.length ? t.lookupNewer : '', found?.next_before != null ? t.lookupOlder : ''].filter(Boolean).join(' · ')
					: previous.length ? `${t.lookupClose} · ${t.lookupNewer}`
					: detail && bottom > 0 ? t.lookupScroll : t.lookupClose}
			</Text>
		</Box>
	);
}
