import { del, get, update } from 'idb-keyval';

import { ApiError, isRetriable } from '@/api/client';
import {
    productionApi,
    type ScanAnswer,
    type ScanClock,
    type ScanDiagnostic,
    type ScanResult,
    type ScanSource,
} from '@/api/production.api';
import { noteOutbox } from '@/lib/appUpdate';

/**
 * «Р-27p»: the test label's answer rather than a recorded scan. Kept here,
 * beside its only reader, so a test that mocks the API module whole still
 * gets the guard.
 */
export function isScanDiagnostic(answer: ScanAnswer): answer is ScanDiagnostic {
    return 'diagnostic' in answer && answer.diagnostic;
}
import { log } from '@/lib/log';

import { stationErrorText } from './stationErrors';

/**
 * The station's scan outbox («СК-20», plan P-32 D1, D4–D6; the owner
 * 29.10.2026: when the server dies or deploys, the scans are kept on the
 * station's own device and sent by themselves when it is back).
 *
 * **Where it lives.** In the IndexedDB of whatever runs the station page — the
 * kiosk Chromium of a mini-PC or the table's tablet — under one key,
 * `scan_outbox`, beside the foreman's `pending_shifts` (`idb-keyval`, the same
 * library). Each device keeps its own; nothing about it is on the server until
 * it is sent. It survives a reload and a hard power-off.
 *
 * **What goes in.** A scan or a «ВТК» verdict whose request got no answer, or
 * whose answer was the server falling (`isRetriable`: no network, the 8 s
 * deadline, nginx's 502/503/504 during the container swap, the app's own
 * 5xx). Never a refusal: an `ApiError` below 500 is the server's word and is
 * shown red, as before (invariant 29). While the server is known to be down
 * (`downSince`), a new beep goes into the outbox at once instead of waiting
 * 8 s for the same silence. At `OUTBOX_CAP` rows the beep is refused with
 * `OUTBOX_FULL` — nothing is ever dropped to make room.
 *
 * **The beep's record.** Every scan gets `client_id` and `scanned_at` before
 * its first request (`newBeep`), and every send — live or replayed — carries
 * `sent_at` afresh. The server answers a `client_id` it has written with that
 * first answer (`replayed: true`), so a resend is safe.
 *
 * **The flush.** One flusher per page (`startOutboxFlusher`, a module-level
 * singleton the station screen starts and stops): on `online`, every
 * `FLUSH_EVERY_MS` while rows wait, after every live scan that was answered,
 * and when the page becomes visible. FIFO, one request at a time; a row whose
 * `next_try_at` is still ahead is skipped, never moved; the first retriable
 * failure ends the pass. **Beat before flush** (P-32 Amendment 3): the server
 * believes a device's `scanned_at` only inside a break in contact it has
 * recorded AND closed itself, and only a station beat closes one — so a pass
 * starts with the page's own beat (`setOutboxBeat`) and goes on only once that
 * beat is answered. A page whose last beat was answered under
 * `BEAT_FRESH_MS` ago, with no failure since, needs no extra one.
 *
 * **The answers.** A row the server took is removed and its answer handed to
 * `onOutboxAnswer` listeners (the station's amber line turns into it); a
 * refusal — a fresh one or the kept one (`replayed: true`) — is removed and
 * handed on the same way, red. The chain rule's 409 `chain_wait` keeps the row
 * and moves its `next_try_at` by `retry_after`. A 429 keeps the row too: the
 * server never looked at that scan and kept nothing of it. The printer's test
 * label («Р-27p») is answered `diagnostic`, live or from the outbox: nothing
 * was recorded and nothing refused, and the row leaves as a delivered one.
 */

export const OUTBOX_KEY = 'scan_outbox';
/** Rows a device may hold. Past it, the beep is refused aloud, never dropped. */
export const OUTBOX_CAP = 500;
export const FLUSH_EVERY_MS = 10_000;
/** A beat answered this recently, with no failure since, still closes the gap. */
export const BEAT_FRESH_MS = 60_000;
/** The server's `CHAIN_WAIT_UNTIL`: past it, a chain wait is the foreman's. */
export const CHAIN_WAIT_GIVE_UP_MS = 24 * 60 * 60_000;
/** What a 429 or a 409 without `retry_after` waits before the next try. */
const RETRY_LATER_MS = 60_000;

export const OUTBOX_FULL = 'Черга повна (500) — зупиніться і покличте бригадира';
const NOT_KEPT =
    "Сервер не відповідає, і зберегти скан на цьому пристрої не вдалося. Відскануйте ще раз, коли зв'язок повернеться.";

/** One scan the server has not taken yet. */
export interface OutboxRow {
    client_id: string;
    serial: string;
    workplace_code: string;
    kind: 'scan' | 'test-result';
    /** The scan route's `source`; null for a verdict. */
    source: ScanSource | null;
    /** A verdict's own fields («ВТК»); absent on a scan. */
    verdict?: 'ok' | 'defect';
    defect_reason?: string;
    defect_stage?: string;
    /** The device clock at the beep, ISO with its offset. */
    scanned_at: string;
    enqueued_at: string;
    /** Sends of this row that got no taking answer. */
    attempts: number;
    /** Epoch ms; the flush skips the row until then. */
    next_try_at: number;
    last_error: string | null;
    /** The chain rule's own count of its answers for this beep («спроба N»). */
    chain_attempts?: number | null;
}

/** What a station hands over to be sent: a scan, or a «ВТК» verdict. */
export type ScanWork =
    | { kind: 'scan'; serial: string; workplace_code: string; source: ScanSource }
    | {
          kind: 'test-result';
          serial: string;
          workplace_code: string;
          verdict: 'ok' | 'defect';
          defect_reason?: string;
          defect_stage?: string;
      };

/** The beep's identity, minted before its first request. */
export interface Beep {
    client_id: string;
    scanned_at: string;
}

/** How a live scan ended: answered by the server, or kept on this device. */
export type Delivery =
    | { status: 'sent'; result: ScanResult }
    | { status: 'queued'; row: OutboxRow }
    /** «Р-27p»: the printer's test label — the server's sentence, nothing recorded. */
    | { status: 'diagnostic'; detail: string };

/** What the flush learned about one row. */
export type OutboxAnswer =
    | { kind: 'sent'; row: OutboxRow; result: ScanResult; sentAt: number }
    | { kind: 'diagnostic'; row: OutboxRow; detail: string }
    | { kind: 'refused'; row: OutboxRow; message: string }
    | { kind: 'waiting'; row: OutboxRow };

export interface OutboxState {
    rows: readonly OutboxRow[];
    /** When the first unanswered request of this outage failed; null while the server answers. */
    downSince: number | null;
    /** The latest refusals of rows the flush sent, newest first — said on screen, never silent. */
    refused: readonly { serial: string; message: string; at: number }[];
}

const REFUSED_SHOWN = 5;

let state: OutboxState = { rows: [], downSince: null, refused: [] };
const listeners = new Set<() => void>();
const answerListeners = new Set<(answer: OutboxAnswer) => void>();

let lastBeatOkAt: number | null = null;
let lastFailureAt = 0;
let driftSeconds = 0;
let beatFn: (() => Promise<boolean>) | null = null;
let beatDevice: string | null = null;

function publish(next: Partial<OutboxState>): void {
    state = { ...state, ...next };
    noteOutbox(state.rows.length);
    for (const listener of listeners) listener();
}

export function subscribeOutbox(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
}

export function outboxState(): OutboxState {
    return state;
}

/** The answers the flush gets, for the screen that showed the amber line. */
export function onOutboxAnswer(listener: (answer: OutboxAnswer) => void): () => void {
    answerListeners.add(listener);
    return () => answerListeners.delete(listener);
}

function tell(answer: OutboxAnswer): void {
    for (const listener of answerListeners) listener(answer);
}

/** The page's clock minus the server's, from the latest scan answer; 0 before one. */
export function clockDriftSeconds(): number {
    return driftSeconds;
}

/**
 * The page's own beat, which the flush sends first (beat before flush). It
 * resolves true on a 2xx. Registered by the beat hooks; null while none runs.
 * `deviceId` is the id that beat sends («СК-20c»): every scan carries it, live
 * or replayed, because the server believes a queued time only for a scan the
 * same device declared. No beat, no id — and no backdated time.
 */
export function setOutboxBeat(
    beat: (() => Promise<boolean>) | null,
    deviceId: string | null = null,
): void {
    beatFn = beat;
    beatDevice = beat === null ? null : deviceId;
}

/** A beat of this page was answered: the server is up, and it has heard this table. */
export function noteBeatAnswered(at = Date.now()): void {
    lastBeatOkAt = at;
    if (state.downSince !== null) publish({ downSince: null });
}

function noteDown(): void {
    lastFailureAt = Date.now();
    if (state.downSince === null) publish({ downSince: lastFailureAt });
}

function noteAnswered(result?: ScanAnswer): void {
    if (result && !isScanDiagnostic(result) && result.drift_seconds !== undefined) {
        driftSeconds = Math.round(result.drift_seconds);
    }
    if (state.downSince !== null) publish({ downSince: null });
}

function beatFresh(now: number): boolean {
    return (
        lastBeatOkAt !== null && lastBeatOkAt > lastFailureAt && now - lastBeatOkAt < BEAT_FRESH_MS
    );
}

// --- storage --------------------------------------------------------------

function isRow(value: unknown): value is OutboxRow {
    if (!value || typeof value !== 'object') return false;
    const row = value as Partial<OutboxRow>;
    return (
        typeof row.client_id === 'string' &&
        typeof row.serial === 'string' &&
        typeof row.workplace_code === 'string' &&
        (row.kind === 'scan' || row.kind === 'test-result') &&
        typeof row.scanned_at === 'string'
    );
}

function sane(stored: unknown): OutboxRow[] {
    return Array.isArray(stored) ? stored.filter(isRow) : [];
}

class OutboxFullError extends Error {
    constructor() {
        super(OUTBOX_FULL);
        this.name = 'OutboxFullError';
    }
}

// Every write of this page in order: the flush removing a row and a station
// adding one must not each rewrite the list from a stale copy.
let writes: Promise<unknown> = Promise.resolve();

function mutate(change: (rows: OutboxRow[]) => OutboxRow[]): Promise<OutboxRow[]> {
    const next = writes.then(async () => {
        let out: OutboxRow[] = [];
        await update<OutboxRow[]>(OUTBOX_KEY, (stored) => {
            out = change(sane(stored));
            return out;
        });
        publish({ rows: out });
        return out;
    });
    writes = next.catch(() => undefined);
    return next;
}

/** Reads what this device holds into the page (the flusher's first step). */
export async function loadOutbox(): Promise<readonly OutboxRow[]> {
    try {
        publish({ rows: sane(await get(OUTBOX_KEY)) });
    } catch (error) {
        log.error('[outbox] IndexedDB read failed', error);
    }
    return state.rows;
}

function rowOf(work: ScanWork, beep: Beep, lastError: string | null): OutboxRow {
    const base = {
        client_id: beep.client_id,
        serial: work.serial,
        workplace_code: work.workplace_code,
        scanned_at: beep.scanned_at,
        enqueued_at: new Date().toISOString(),
        attempts: lastError === null ? 0 : 1,
        next_try_at: 0,
        last_error: lastError,
    };
    if (work.kind === 'scan') return { ...base, kind: 'scan', source: work.source };
    return {
        ...base,
        kind: 'test-result',
        source: null,
        verdict: work.verdict,
        ...(work.defect_reason === undefined ? {} : { defect_reason: work.defect_reason }),
        ...(work.defect_stage === undefined ? {} : { defect_stage: work.defect_stage }),
    };
}

async function enqueue(work: ScanWork, beep: Beep, lastError: string | null): Promise<OutboxRow> {
    if (state.rows.length >= OUTBOX_CAP) throw new OutboxFullError();
    const row = rowOf(work, beep, lastError);
    try {
        await mutate((rows) => {
            if (rows.length >= OUTBOX_CAP) throw new OutboxFullError();
            return [...rows, row];
        });
    } catch (error) {
        if (error instanceof OutboxFullError) throw error;
        log.error('[outbox] IndexedDB write failed', error);
        throw new Error(NOT_KEPT);
    }
    return row;
}

function removeRow(clientId: string): Promise<OutboxRow[]> {
    return mutate((rows) => rows.filter((row) => row.client_id !== clientId));
}

function patchRow(clientId: string, change: (row: OutboxRow) => OutboxRow): Promise<OutboxRow[]> {
    return mutate((rows) => rows.map((row) => (row.client_id === clientId ? change(row) : row)));
}

// --- sending --------------------------------------------------------------

/** A fresh id and the device clock, minted at the beep, before any request. */
export function newBeep(): Beep {
    return { client_id: crypto.randomUUID(), scanned_at: new Date().toISOString() };
}

function send(work: ScanWork | OutboxRow, beep: Beep): Promise<ScanAnswer> {
    const clock: ScanClock = {
        ...beep,
        sent_at: new Date().toISOString(),
        ...(beatDevice === null ? {} : { device_id: beatDevice }),
    };
    if (work.kind === 'scan') {
        return productionApi.scan({
            serial: work.serial,
            workplace_code: work.workplace_code,
            ...(work.source === null ? {} : { source: work.source }),
            ...clock,
        });
    }
    return productionApi.testResult({
        serial: work.serial,
        workplace_code: work.workplace_code,
        verdict: work.verdict ?? 'ok',
        ...(work.defect_reason === undefined ? {} : { defect_reason: work.defect_reason }),
        ...(work.defect_stage === undefined ? {} : { defect_stage: work.defect_stage }),
        ...clock,
    });
}

/**
 * Send one beep now. Answered → `sent`; unanswered or a falling server →
 * kept here and `queued`; refused → the `ApiError` is thrown, as before. A
 * full outbox, or storage that cannot write, throws a sentence that says so.
 */
export async function deliver(work: ScanWork): Promise<Delivery> {
    const beep = newBeep();
    if (state.downSince !== null) {
        return { status: 'queued', row: await enqueue(work, beep, null) };
    }
    try {
        const result = await send(work, beep);
        noteAnswered(result);
        // The server is there: whatever this device still holds goes now.
        if (state.rows.length > 0) void flushOutbox();
        if (isScanDiagnostic(result)) return { status: 'diagnostic', detail: result.detail };
        return { status: 'sent', result };
    } catch (error) {
        if (!isRetriable(error)) throw error;
        noteDown();
        return { status: 'queued', row: await enqueue(work, beep, stationErrorText(error)) };
    }
}

interface ChainWait {
    retryAfter: number;
    attempts: number | null;
}

function chainWaitOf(error: ApiError): ChainWait | null {
    if (error.status !== 409 || error.code !== 'chain_wait') return null;
    const body = (error.data ?? {}) as { retry_after?: unknown; attempts?: unknown };
    return {
        retryAfter: typeof body.retry_after === 'number' ? body.retry_after : 60,
        attempts: typeof body.attempts === 'number' ? body.attempts : null,
    };
}

/** One row's send. False ends the pass: the server is not there. */
async function flushRow(row: OutboxRow): Promise<boolean> {
    try {
        const result = await send(row, row);
        noteAnswered(result);
        await removeRow(row.client_id);
        if (isScanDiagnostic(result)) tell({ kind: 'diagnostic', row, detail: result.detail });
        else tell({ kind: 'sent', row, result, sentAt: Date.now() });
        return true;
    } catch (error) {
        if (!(error instanceof ApiError) || isRetriable(error)) {
            // Unanswered, a falling server — or something of this page's own
            // that is not a refusal: the row is kept either way.
            if (isRetriable(error)) noteDown();
            const lastError = stationErrorText(error);
            await patchRow(row.client_id, (r) => ({
                ...r,
                attempts: r.attempts + 1,
                last_error: lastError,
            }));
            return false;
        }
        noteAnswered();
        const wait = chainWaitOf(error);
        if (wait !== null || error.status === 429) {
            const delay = wait ? wait.retryAfter * 1000 : RETRY_LATER_MS;
            const message = stationErrorText(error);
            const rows = await patchRow(row.client_id, (r) => ({
                ...r,
                attempts: r.attempts + 1,
                next_try_at: Date.now() + delay,
                last_error: message,
                ...(wait ? { chain_attempts: wait.attempts } : {}),
            }));
            const kept = rows.find((r) => r.client_id === row.client_id);
            if (wait && kept) tell({ kind: 'waiting', row: kept });
            return error.status !== 429;
        }
        const message = stationErrorText(error);
        await removeRow(row.client_id);
        publish({
            refused: [{ serial: row.serial, message, at: Date.now() }, ...state.refused].slice(
                0,
                REFUSED_SHOWN,
            ),
        });
        tell({ kind: 'refused', row, message });
        return true;
    }
}

let flushing: Promise<void> | null = null;

async function flushPass(): Promise<void> {
    const now = Date.now();
    const due = state.rows.filter((row) => row.next_try_at <= now);
    if (due.length === 0) return;
    if (!beatFresh(now) && beatFn !== null) {
        // Beat first: only a beat the server answered closes the break in
        // contact inside which the queued device times are believed.
        let answered = false;
        try {
            answered = await beatFn();
        } catch {
            answered = false;
        }
        if (!answered) {
            noteDown();
            return;
        }
        noteBeatAnswered();
    }
    for (const row of due) {
        // A row another pass has answered since this one began is gone.
        if (!state.rows.some((r) => r.client_id === row.client_id)) continue;
        if (!(await flushRow(row))) return;
    }
}

/** One pass over the outbox; a pass already running is joined, not doubled. */
export function flushOutbox(): Promise<void> {
    flushing ??= flushPass()
        .catch((error: unknown) => log.error('[outbox] flush failed', error))
        .finally(() => {
            flushing = null;
        });
    return flushing;
}

// --- the flusher ------------------------------------------------------------

let holders = 0;
let teardown: (() => void) | null = null;

/**
 * Start the page's one flusher; returns its stop. Counted, so a station
 * screen remounting under a new table never runs two, and the last stop ends it.
 */
export function startOutboxFlusher(): () => void {
    holders += 1;
    if (holders === 1) {
        const tick = () => {
            if (state.rows.length > 0) void flushOutbox();
        };
        const visible = () => {
            if (document.visibilityState === 'visible') tick();
        };
        const timer = setInterval(tick, FLUSH_EVERY_MS);
        window.addEventListener('online', tick);
        document.addEventListener('visibilitychange', visible);
        void loadOutbox().then(tick);
        teardown = () => {
            clearInterval(timer);
            window.removeEventListener('online', tick);
            document.removeEventListener('visibilitychange', visible);
        };
    }
    let stopped = false;
    return () => {
        if (stopped) return;
        stopped = true;
        holders -= 1;
        if (holders === 0) {
            teardown?.();
            teardown = null;
        }
    };
}

/**
 * Tests only: forget everything this module holds in memory, and the stored
 * rows too unless `keepStorage` (a test of what survives a reload).
 */
export async function resetOutboxForTests({ keepStorage = false } = {}): Promise<void> {
    teardown?.();
    teardown = null;
    holders = 0;
    flushing = null;
    writes = Promise.resolve();
    lastBeatOkAt = null;
    lastFailureAt = 0;
    driftSeconds = 0;
    beatFn = null;
    beatDevice = null;
    answerListeners.clear();
    state = { rows: [], downSince: null, refused: [] };
    noteOutbox(0);
    if (!keepStorage) await del(OUTBOX_KEY);
}
