// UI strings. The engine writes the answers in any language; these cover the chrome around them.
const en = {
	tagline: 'every request is a branch, every answer is a merge',
	placeholder: 'Talk any time, even while it works',
	replyTo: (n: number) => `Your next message answers the question about R${n}`,
	hints: 'enter send · /clear · /model · /effort · /resume · /help · ctrl+c quit',
	starting: 'Starting the engine…',
	checking: 'Checking your sign-ins and API keys…',
	reading: 'Reading your message…',
	open: (n: number) => (n === 1 ? '1 open request' : `${n} open requests`),
	idle: 'idle',
	pickTitle: 'Connect a model',
	pickHint: '↑↓ choose · enter connect · esc cancel',
	signIn: 'Sign in',
	apiKey: 'API key',
	offline: 'Offline',
	signInHelp: 'Not listed? Run goa login claude or goa login codex, then /connect.',
	connected: 'Connected',
	judge: 'judge',
	help: [
		'/clear     start a fresh conversation (previous one stays in /resume)',
		'/connect   pick a sign-in or API key (saved for next time)',
		'/logout    sign out of Claude Code or Codex (/logout [claude|codex])',
		'/model     pick a model with ↑↓ + enter (or /model <name>, saved)',
		'/effort    pick an effort level with ↑↓ + enter (or /effort <level>, saved)',
		'/log       the conversation as a git graph',
		'/history N load N older turns (default 50)',
		'/resume    open an earlier conversation and carry on (/resume N: the Nth in the list)',
		'/quit      leave (ctrl+c works too)',
		'Send a message any time: follow-ups join the request in progress or run as their own branch.',
	],
	unknown: (c: string) => `Unknown command ${c}. Try /help.`,
	earlier: '── earlier turns ──',
	earlierEnd: (more: boolean): string => (more ? '── /history for more ──' : '── start of the conversation ──'),
	noOlder: 'No older turns.',
	historyUsage: 'Usage: /history [N], N a positive number.',
	exited: (code: number | null) => `The engine stopped (exit ${code ?? '?'}).`,
	resumeTitle: 'Resume a conversation',
	resumeHint: '↑↓ choose · enter resume · esc cancel',
	resumeLoading: 'Finding earlier conversations…',
	resumeNone: 'No earlier conversation to resume yet.',
	resumeUsage: (n: number) => `Usage: /resume [N], N from 1 to ${n}.`,
	resuming: (title: string) => `Resuming “${title}”`,
	requests: (n: number) => (n === 1 ? '1 request' : `${n} requests`),
	ago: (s: number) => (s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)}m ago` : s < 86400 ? `${Math.floor(s / 3600)}h ago` : `${Math.floor(s / 86400)}d ago`),
	untitled: '(untitled)',
	effort: 'effort',
	current: 'current',
	fromNext: 'from the next request',
	modelTitle: 'Models',
	effortTitle: 'Effort',
	tuneHint: '↑↓ choose · enter select · esc cancel',
	modelUsage: (c: string[]) => `Usage: /model [name], one of ${c.join(', ')}.`,
	effortUsage: (c: string[]) => `Usage: /effort [level], one of ${c.join(', ')}.`,
	noModel: (llm: string) => `${llm} has no model to pick.`,
	noEffort: (llm: string) => `${llm} has no effort setting; /effort works with claude-code and codex.`,
	cleared: (archived: boolean): string => (archived ? 'Conversation cleared. Previous conversation is available in /resume.' : 'Conversation cleared.'),
	clearUsage: 'Usage: /clear (takes no arguments).',
	loggingOut: (tool: string) => `Signing out of ${tool}…`,
	loggedOut: (tool: string, switched: boolean) =>
		switched
			? `Signed out of ${tool}. Run goa login ${tool} to sign in again, or pick another model below.`
			: `Signed out of ${tool}. Run goa login ${tool} to sign in again.`,
	logoutUsage: 'Usage: /logout [claude|codex].',
	logoutNotSignIn: (llm: string) => `${llm} is not a sign-in provider. Run /logout claude or /logout codex, or /connect to switch.`,
	final: 'final',
	interim: 'interim',
};

const ko: typeof en = {
	tagline: '요청마다 브랜치, 답마다 머지',
	placeholder: '작업 중에도 언제든 말을 걸 수 있습니다',
	replyTo: (n: number) => `다음 메시지는 R${n} 질문의 답변으로 쓰입니다`,
	hints: 'enter 보내기 · /clear · /model · /effort · /resume · /help · ctrl+c 종료',
	starting: '엔진을 시작하는 중…',
	checking: '로그인과 API 키를 확인하는 중…',
	reading: '메시지를 읽는 중…',
	open: (n: number) => `진행 중 요청 ${n}개`,
	idle: '대기 중',
	pickTitle: '연결할 모델',
	pickHint: '↑↓ 고르기 · enter 연결 · esc 취소',
	signIn: '로그인',
	apiKey: 'API 키',
	offline: '오프라인',
	signInHelp: '목록에 없으면 goa login claude 또는 goa login codex 후 /connect.',
	connected: '연결됨',
	judge: '판단',
	help: [
		'/clear     대화를 비우고 새로 시작 (이전 대화는 /resume에 남음)',
		'/connect   로그인이나 API 키 고르기 (다음에도 기억)',
		'/logout    Claude Code나 Codex 로그아웃 (/logout [claude|codex])',
		'/model     ↑↓ + enter로 모델 고르기 (/model <이름>도 가능, 기억)',
		'/effort    ↑↓ + enter로 노력 수준 고르기 (/effort <수준>도 가능, 기억)',
		'/log       대화를 git 그래프로 보기',
		'/history N 이전 대화 N건 더 보기 (기본 50)',
		'/resume    예전 대화를 다시 불러와 이어서 하기 (/resume N: 목록의 N번째)',
		'/quit      나가기 (ctrl+c도 됩니다)',
		'작업 중에도 메시지를 보내면, 진행 중 요청에 합쳐지거나 따로 브랜치로 처리됩니다.',
	],
	unknown: (c: string) => `${c}는 없는 명령입니다. /help를 보세요.`,
	earlier: '── 이전 대화 ──',
	earlierEnd: (more: boolean) => (more ? '── 더 보려면 /history ──' : '── 대화의 처음 ──'),
	noOlder: '더 이전 대화가 없습니다.',
	historyUsage: '사용법: /history [N], N은 양의 정수.',
	exited: (code: number | null) => `엔진이 멈췄습니다 (exit ${code ?? '?'}).`,
	resumeTitle: '이어서 할 대화',
	resumeHint: '↑↓ 고르기 · enter 불러오기 · esc 취소',
	resumeLoading: '예전 대화를 찾는 중…',
	resumeNone: '아직 불러올 예전 대화가 없습니다.',
	resumeUsage: (n: number) => `사용법: /resume [N], N은 1부터 ${n}까지.`,
	resuming: (title: string) => `“${title}” 대화를 이어갑니다`,
	requests: (n: number) => `요청 ${n}개`,
	ago: (s: number) => (s < 60 ? '방금' : s < 3600 ? `${Math.floor(s / 60)}분 전` : s < 86400 ? `${Math.floor(s / 3600)}시간 전` : `${Math.floor(s / 86400)}일 전`),
	untitled: '(제목 없음)',
	effort: '노력',
	current: '현재',
	fromNext: '다음 요청부터 적용',
	modelTitle: '모델',
	effortTitle: '노력 수준',
	tuneHint: '↑↓ 고르기 · enter 선택 · esc 취소',
	modelUsage: (c: string[]) => `사용법: /model [이름], ${c.join(', ')} 중 하나.`,
	effortUsage: (c: string[]) => `사용법: /effort [수준], ${c.join(', ')} 중 하나.`,
	noModel: (llm: string) => `${llm}에는 고를 모델이 없습니다.`,
	noEffort: (llm: string) => `${llm}에는 노력 수준 설정이 없습니다. /effort는 claude-code와 codex에서 됩니다.`,
	cleared: (archived: boolean) => (archived ? '대화를 비웠습니다. 이전 대화는 /resume에서 다시 열 수 있습니다.' : '대화를 비웠습니다.'),
	clearUsage: '사용법: /clear (인자 없이 입력).',
	loggingOut: (tool: string) => `${tool}에서 로그아웃하는 중…`,
	loggedOut: (tool: string, switched: boolean) =>
		switched
			? `${tool}에서 로그아웃했습니다. 다시 로그인하려면 goa login ${tool} 명령을 실행하거나 아래에서 다른 모델을 고르세요.`
			: `${tool}에서 로그아웃했습니다. 다시 로그인하려면 goa login ${tool} 명령을 실행하세요.`,
	logoutUsage: '사용법: /logout [claude|codex].',
	logoutNotSignIn: (llm: string) => `${llm}은(는) 로그인 방식이 아닙니다. /logout claude 또는 /logout codex를 실행하거나 /connect로 전환하세요.`,
	final: '최종',
	interim: '중간',
};

export type Strings = typeof en;

/** Same order as the engine: GOA_LANG, then the system locale. */
export function detectLang(explicit = ''): string {
	for (const v of [explicit, process.env['GOA_LANG'], process.env['LC_ALL'], process.env['LANG']]) {
		if (v) return v.split('.')[0]!.split('_')[0]!.split('-')[0]!.toLowerCase() || 'en';
	}
	try {
		return Intl.DateTimeFormat().resolvedOptions().locale.split('-')[0]!.toLowerCase();
	} catch {
		return 'en';
	}
}

export function strings(lang: string): Strings {
	return lang === 'ko' ? ko : en;
}
