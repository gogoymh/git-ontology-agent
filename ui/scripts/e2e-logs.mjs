// Runs the e2e tests with their logs kept in <dir>, so CI can upload them when the job fails (GOA-91):
//   <dir>/goa-ui.log       UI events and, with GOA_LOG=debug, every engine stderr line
//   <dir>/test-output.log  what the command printed (also passed through to the console)
// Exits with the command's status. A passing run that left no goa-ui.log fails too: the log wiring broke.
//   node ui/scripts/e2e-logs.mjs <dir> npm --prefix ui run test:e2e
import {spawn} from 'node:child_process';
import {createWriteStream, existsSync, mkdirSync, statSync} from 'node:fs';
import {join, resolve} from 'node:path';

const [dirArg, cmd, ...args] = process.argv.slice(2);
if (!dirArg || !cmd) {
	console.error('usage: node e2e-logs.mjs <dir> <command> [args...]');
	process.exit(2);
}
const dir = resolve(dirArg);
mkdirSync(dir, {recursive: true});
const uiLog = join(dir, 'goa-ui.log');
const out = createWriteStream(join(dir, 'test-output.log'));
const env = {...process.env, GOA_UI_LOG: uiLog, GOA_LOG: 'debug'};
console.error(`e2e-logs: running ${[cmd, ...args].join(' ')} with logs in ${dir}`);
const child = spawn(cmd, args, {env, stdio: ['ignore', 'pipe', 'pipe'], shell: process.platform === 'win32'});
for (const [from, to] of [[child.stdout, process.stdout], [child.stderr, process.stderr]]) {
	from.on('data', chunk => {
		to.write(chunk);
		out.write(chunk);
	});
}
child.on('error', err => {
	console.error(`e2e-logs: FAIL, could not start ${cmd}: ${err.message}`);
	out.end(() => process.exit(1));
});
child.on('close', (code, signal) => {
	const status = code ?? 1;
	out.end(() => {
		const size = existsSync(uiLog) ? statSync(uiLog).size : 0;
		if (status !== 0) {
			console.error(`e2e-logs: command failed (${code ?? signal}); logs kept in ${dir} (goa-ui.log ${size} bytes)`);
			process.exit(status);
		}
		if (!size) {
			console.error(`e2e-logs: FAIL, the command passed but wrote no ${uiLog}`);
			process.exit(1);
		}
		console.error(`e2e-logs: ok, goa-ui.log ${size} bytes`);
	});
});
