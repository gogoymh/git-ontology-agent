// Empties dist/ before tsc, so a test moved or deleted in src/ cannot linger in dist/ and run under the wrong command.
import {rmSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

rmSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'dist'), {recursive: true, force: true});
