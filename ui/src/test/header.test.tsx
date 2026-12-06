// The header names the folder GOA works on, not the folder its conversation is kept in (PRE-2301).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {render} from 'ink-testing-library';
import {Header, place} from '../components.js';
import {strings} from '../i18n.js';
import {READY} from './helpers.js';

const ready = READY as Extract<typeof READY, {type: 'ready'}>;

test('the header shows the workspace folder, else the conversation repo', () => {
	assert.equal(place({repo: '/pq/sessions/ab12/goa/.goa', workspace: '/Users/me/preconquer-gogoymh'}), 'preconquer-gogoymh');
	assert.equal(place({repo: 'C:\\pq\\goa\\.goa', workspace: 'C:\\work\\shop\\'}), 'shop');
	assert.equal(place({repo: '/pq/sessions/ab12/goa/.goa', workspace: ''}), 'goa/.goa');
	assert.equal(place({repo: '/tmp/x/.goa'}), 'x/.goa');
	const ui = render(<Header ready={{...ready, repo: '/pq/sessions/ab12/goa/.goa', workspace: '/Users/me/preconquer-gogoymh'}} t={strings('en')} first />);
	const frame = ui.lastFrame() ?? '';
	assert.match(frame, /preconquer-gogoymh/);
	assert.doesNotMatch(frame, /goa\/\.goa/);
	ui.unmount();
});
