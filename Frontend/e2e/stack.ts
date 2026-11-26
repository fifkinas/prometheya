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
 * The four things a machine may need to move, read here and nowhere else
 * («CI-2»): `E2E_PROJECT`, `E2E_FRONTEND_PORT`, `E2E_BACKEND_PORT` and
 * `E2E_SUBNET` (the older `E2E_SUBNET_OCTET` still works). The defaults are
 * the stack as documented; a machine where 3099/8099 are taken (Hyper-V
 * reserves both on some Windows hosts), or where another network already
 * holds 172.29.77.0/24 or the whole 172.29.0.0/16, sets them, and compose()
 * hands them to docker-compose.e2e.yml, which interpolates the ports, the
 * image tags, FRONTEND_URL, the subnet and FACTORY_LAN_CIDRS from them.
 */
const env = (name: string, fallback: string): string => process.env[name]?.trim() || fallback;

/**
 * The stack's compose project, by default the file's `name:` line. Passed as
 * `-p` on every call because compose ranks COMPOSE_PROJECT_NAME above `name:`,
 * and this file's services are called db, redis, backend and frontend, as in
 * docker-compose.yml: with that variable set to the dev project, the first
 * `down -v --remove-orphans` would take the local app down with its volumes.
 * For the same reason an override must say «e2e» in its name.
 */
export const PROJECT = env('E2E_PROJECT', 'prometheya-e2e');
if (!PROJECT.includes('e2e')) {
    throw new Error(`E2E_PROJECT=${PROJECT} does not name an e2e stack; down -v would reach it.`);
}
export const FRONTEND_PORT = env('E2E_FRONTEND_PORT', '3099');
export const BACKEND_PORT = env('E2E_BACKEND_PORT', '8099');
/**
 * The first three octets of the stack's /24, the network FACTORY_LAN_CIDRS has
 * to name: `E2E_SUBNET`, else `172.29.{E2E_SUBNET_OCTET}`, else `172.29.77`.
 * It must lie inside 172.16.0.0/12, because the stack keeps the production
 * TRUSTED_PROXY_CIDRS and the backend would not trust nginx outside it.
 */
export const SUBNET = env('E2E_SUBNET', `172.29.${env('E2E_SUBNET_OCTET', '77')}`);
{
    const octets = SUBNET.split('.');
    const valid =
        octets.length === 3 &&
        octets.every((octet) => /^\d{1,3}$/.test(octet) && Number(octet) <= 255);
    const second = Number(octets[1]);
    if (!valid || octets[0] !== '172' || second < 16 || second > 31) {
        throw new Error(
            `E2E_SUBNET=${SUBNET} is not the first three octets of a /24 inside 172.16.0.0/12.`,
        );
    }
}
/** Loopback only, and clear of 80/443/3000, which the local app holds. */
export const BASE_URL = `http://localhost:${FRONTEND_PORT}`;
/**
 * The backend without nginx in front, published by the stack for one caller:
 * the print agent double of «М». The agent routes refuse a request nginx has
 * stamped `X-Forwarded-Proto: http`, and this stack serves no certificate, so
 * the double dials the backend the way a developer's own uvicorn is dialled.
 * No browser may point here -- a phone and a station go through BASE_URL.
 */
export const BACKEND_URL = `http://localhost:${BACKEND_PORT}`;
/** Written by global-setup, read by the specs, deleted by global-teardown. */
export const STATE_FILE = path.join(HERE, '.output', 'seed.json');

export interface Person {
    unique_code: string;
    full_name: string;
    /** The `worker_code` session cookie, minted by scripts/e2e_seed.py. */
    cookie: string;
    /** The login screen's one field, for the person who signs in without a cookie («СК-44»). */
    phone: string | null;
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
    /** The one card with components and stock («У-9a» live walk); `battery` has none. */
    order_battery: { id: number; name: string };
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
        | 'vtk_solder'
        | 'forecast'
        | 'door',
        Place
    >;
    people: Record<
        | 'admin'
        | 'welder'
        | 'holder'
        | 'taker'
        | 'reader'
        | 'assembler'
        | 'seeker'
        | 'badged'
        | 'forecast'
        | 'door_seated'
        | 'door_new'
        | 'door_holder'
        | 'door_late',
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
export function compose(
    args: string[],
    extra: Record<string, string> = {},
    capture = false,
): string {
    const result = spawnSync('docker', ['compose', '-p', PROJECT, '-f', COMPOSE_FILE, ...args], {
        cwd: REPO_ROOT,
        env: {
            ...process.env,
            E2E_PROJECT: PROJECT,
            E2E_FRONTEND_PORT: FRONTEND_PORT,
            E2E_BACKEND_PORT: BACKEND_PORT,
            E2E_SUBNET: SUBNET,
            ...extra,
        },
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
