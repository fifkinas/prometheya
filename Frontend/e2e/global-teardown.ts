import { rmSync } from 'node:fs';

import { compose, STATE_FILE } from './stack.ts';

/**
 * `down -v` after every run, passed or failed: the volume holds `stage_events`,
 * which no route can delete, and nothing about one run may reach the next. The
 * seed file goes too — the session cookies in it die with the database anyway.
 */
export default function globalTeardown(): void {
    rmSync(STATE_FILE, { force: true });
    compose(['down', '-v', '--remove-orphans']);
}
