import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * The dedicated compose stack the browser flows run against
 * (`docker-compose.e2e.yml`, docs/testing.md «Browser flows run on their own
 * stack»). Nothing in this directory may point a browser at any other backend.
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = path.resolve(HERE, '..', '..');
export const COMPOSE_FILE = path.join(REPO_ROOT, 'docker-compose.e2e.yml');
/**
 * The stack's compose project, the same as the file's `name:` line. Passed as
 * `-p` on every call because compose ranks COMPOSE_PROJECT_NAME above `name:`,
 * and this file's services are called db, redis, backend and frontend, as in
 * docker-compose.yml: with that variable set to the dev project, the first
 * `down -v --remove-orphans` would take the local app down with its volumes.
 */
export const PROJECT = 'prometheya-e2e';
/** Loopback only, and clear of 80/443/3000, which the local app holds. */
export const BASE_URL = 'http://localhost:3099';
/**
 * The backend without nginx in front, published by the stack for one caller:
 * the print agent double of «М». The agent routes refuse a request nginx has
 * stamped `X-Forwarded-Proto: http`, and this stack serves no certificate, so
 * the double dials the backend the way a developer's own uvicorn is dialled.
 * No browser may point here -- a phone and a station go through BASE_URL.
 */
export const BACKEND_URL = 'http://localhost:8099';
/** Written by global-setup, read by the specs, deleted by global-teardown. */
export const STATE_FILE = path.join(HERE, '.output', 'seed.json');

export interface Person {
    unique_code: string;
    full_name: string;
    /** The `worker_code` session cookie, minted by scripts/e2e_seed.py. */
    cookie: string;
}

export interface Place {
    id: number;
    code: string;
    label: string;
}

export interface SeedState {
    kiosk_password: string;
    /** The director's password, minted by global-setup per run («CI-2»). */
    admin_password: string;
    /** The director's email, the login screen's one field. */
    admin_contact: string;
    battery: { id: number; name: string };
    workplaces: Record<
        | 'weld'
        | 'solder'
        | 'assembly'
        | 'bind'
        | 'print'
        | 'take'
        | 'badge'
        | 'testing'
        | 'vtk_weld'
        | 'vtk_solder',
        Place
    >;
    people: Record<
        'admin' | 'welder' | 'holder' | 'taker' | 'reader' | 'assembler' | 'seeker' | 'badged',
        Person
    >;
    /** The 25 digits each badge carries, as the sticker would («СК-6»). */
    badges: Record<'badged', string>;
}

/**
 * `docker compose -p prometheya-e2e -f docker-compose.e2e.yml …`, synchronously.
 * Throws on a non-zero exit; with `capture` the command's stdout is returned
 * instead of shown.
 */
export function compose(args: string[], env: Record<string, string> = {}, capture = false): string {
    const result = spawnSync('docker', ['compose', '-p', PROJECT, '-f', COMPOSE_FILE, ...args], {
        cwd: REPO_ROOT,
        env: { ...process.env, ...env },
        encoding: 'utf8',
        stdio: capture ? ['ignore', 'pipe', 'inherit'] : 'inherit',
        maxBuffer: 64 * 1024 * 1024,
    });
    if (result.error) throw result.error;
    if (result.status !== 0) {
        if (capture) process.stdout.write(result.stdout);
        throw new Error(`docker compose ${args.join(' ')} exited with ${String(result.status)}`);
    }
    return capture ? result.stdout : '';
}

let cached: SeedState | null = null;

/** What the seed made for this run. Read lazily: the file exists only after global-setup. */
export function readSeed(): SeedState {
    cached ??= JSON.parse(readFileSync(STATE_FILE, 'utf8')) as SeedState;
    return cached;
}
