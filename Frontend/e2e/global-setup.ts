import { randomBytes } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';

import { compose, STATE_FILE } from './stack.ts';

const MARKER = 'E2E_SEED_JSON ';

/**
 * Build the stack's own images, bring it up, seed it, and leave the seed's
 * answer where the specs read it.
 *
 * The order is the point. The seed runs after the database is up and before
 * the backend starts, because the backend reads the kiosk password once at
 * startup; seeded afterwards, every station would stay open and the unlock
 * screen the flows assert would never appear.
 *
 * The secrets are minted here per run and never written down: the JWT key
 * the backend and the seed share, the kiosk password the stations ask for,
 * and the director's password («CI-2») — the last two land in the seed file
 * the specs read, and die with it in the teardown.
 */
export default function globalSetup(): void {
    const env = {
        E2E_JWT_SECRET: randomBytes(32).toString('hex'),
        E2E_KIOSK_PASSWORD: `e2e-${randomBytes(4).toString('hex')}`,
        // Eight characters at least, the floor every person's password keeps
        // («M2-20k»); the seed refuses a shorter one.
        E2E_ADMIN_PASSWORD: `e2e-${randomBytes(8).toString('hex')}`,
    };

    // A run killed before its teardown leaves its volume behind; start clean.
    compose(['down', '-v', '--remove-orphans']);
    try {
        compose(['build', 'backend', 'frontend'], env);
        compose(['up', '-d', '--wait', 'db', 'redis'], env);

        const out = compose(['run', '--rm', '--no-deps', 'seed'], env, true);
        const line = out.split(/\r?\n/).find((l) => l.startsWith(MARKER));
        if (!line) {
            process.stdout.write(out);
            throw new Error('The seed printed no E2E_SEED_JSON line; its output is above.');
        }
        const seed = JSON.parse(line.slice(MARKER.length)) as Record<string, unknown>;

        compose(['up', '-d', '--wait', '--wait-timeout', '300', 'backend', 'frontend'], env);

        mkdirSync(path.dirname(STATE_FILE), { recursive: true });
        writeFileSync(
            STATE_FILE,
            JSON.stringify(
                {
                    ...seed,
                    kiosk_password: env.E2E_KIOSK_PASSWORD,
                    admin_password: env.E2E_ADMIN_PASSWORD,
                },
                null,
                2,
            ),
        );
    } catch (error) {
        // Playwright may not run the teardown after a failed setup, and a
        // half-built stack must not outlive the run that built it.
        try {
            compose(['down', '-v', '--remove-orphans']);
        } catch {
            // The original failure is the one worth reporting.
        }
        throw error;
    }
}
