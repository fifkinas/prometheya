import { ApiError, NetworkError } from '@/api/client';
import type { DraftPayload } from '@/api/orderDrafts.api';
import { stationErrorText } from '@/features/stations/stationErrors';

import {
    listLocal,
    refuseLocal,
    removeLocal,
    removeLocalIfSame,
    toPayload,
    writeLocal,
} from './draftStore';
import type { DraftFields } from './useOrderDraft';

/**
 * A draft saves itself («ЗВ-8», P-211): one `DraftSaver` per open form, under
 * the form's one-press token.
 *
 * - A change is written to this browser at once and to the server
 *   `SAVE_DELAY_MS` after the last one. One save is in the air at a time; what
 *   was typed meanwhile goes after it, so an older text never lands on top of
 *   a newer one.
 * - No answer at all (`NetworkError`) leaves the copy `waiting`: it is sent
 *   again every `RETRY_MS`, when the browser says the network is back, and
 *   with the next change.
 * - An answer that says no is shown and never sent again by itself (invariant
 *   29): only a change, or the person, makes another save.
 * - The placement goes after `settle()`: the waiting save is dropped and the
 *   one in the air is awaited, because the server takes the draft away inside
 *   the placement and a save landing after it would bring it back.
 *
 * Plain timers and no React, so the order of things is tested as arithmetic;
 * `useDraftAutosave` joins it to the form.
 *
 * A save is deliberately not a React Query mutation and not a transfer of
 * `lib/transfers.ts`: both hold the site's self-update, and a form that saves
 * every few seconds would hold it all day. The copy in the browser and the
 * `keepalive` of the request are what a reload meets instead.
 */

/** The server is told this long after the last change. */
export const SAVE_DELAY_MS = 1_500;
/** How often a save that met no network is tried again while the form is open. */
export const RETRY_MS = 15_000;

/**
 * `DRAFT_PLACED` of `services/order_drafts.py`: the refusal of a save that
 * arrives after its order. The route sends no code beside it, so the sentence
 * is the tag; if it is ever reworded, the form shows the new one as a refusal
 * and keeps the copy, and nothing is lost.
 */
const ALREADY_PLACED = 'Це замовлення вже розміщено, чернетка більше не потрібна';

export const isAlreadyPlaced = (error: unknown): boolean =>
    error instanceof ApiError && error.status === 409 && error.message === ALREADY_PLACED;

export type DraftStatus =
    /** Nothing worth keeping has been typed. */
    | { kind: 'idle' }
    /** There is text the server does not have yet. */
    | { kind: 'saving' }
    /** The server has everything the form holds, since `at`. */
    | { kind: 'saved'; at: string }
    | {
          kind: 'failed';
          reason: string;
          /** No answer came: the copy is sent again by itself. */
          offline: boolean;
          /** This browser holds the copy. */
          kept: boolean;
      };

export interface DraftSaverOptions {
    owner: string | null;
    token: string;
    /** Writes the draft and answers the moment the server wrote it. */
    save: (payload: DraftPayload) => Promise<string>;
    /** Deletes the draft on the server. */
    remove: (token: string) => Promise<unknown>;
    /** The fields the form opened with, when the server already has exactly these. */
    stored?: { fields: DraftFields; at: string } | undefined;
    /** The form was opened on a draft: the server may hold an older text of it. */
    opened?: boolean | undefined;
    /** The server took a save; `first` is true for a draft it did not have. */
    onSaved?: ((first: boolean) => void) | undefined;
}

/** The fields as one comparable string: the same text is never saved twice. */
const keyOf = (fields: DraftFields): string => JSON.stringify(toPayload(fields, ''));

/** The tokens of the forms open in this tab: their own savers send their copies. */
const openForms = new Set<string>();

export class DraftSaver {
    private status: DraftStatus = { kind: 'idle' };
    private readonly listeners = new Set<() => void>();

    /** The form now; null while there is nothing worth keeping. */
    private latest: { key: string; payload: DraftPayload } | null = null;
    private lastKey: string | null = null;
    private accepted: { key: string; at: string } | null = null;
    private refusedKey: string | null = null;
    private kept = false;
    /** The server may hold a row: the form was opened on one, or a save has been sent. */
    private maybeStored: boolean;

    private sending: Promise<void> | null = null;
    private timer: ReturnType<typeof setTimeout> | null = null;
    private retry: ReturnType<typeof setTimeout> | null = null;
    private open = false;
    private held = false;
    private over = false;
    private readonly options: DraftSaverOptions;

    constructor(options: DraftSaverOptions) {
        this.options = options;
        this.maybeStored = options.opened === true || options.stored !== undefined;
        if (options.stored) {
            this.accepted = { key: keyOf(options.stored.fields), at: options.stored.at };
            this.status = { kind: 'saved', at: options.stored.at };
        }
    }

    readonly subscribe = (listener: () => void): (() => void) => {
        this.listeners.add(listener);
        return () => {
            this.listeners.delete(listener);
        };
    };

    readonly getStatus = (): DraftStatus => this.status;

    /** The form is on screen. */
    enter(): void {
        this.open = true;
        openForms.add(this.options.token);
    }

    /** The person leaves the form: what is not saved goes now, not in 1.5 s. */
    leave(): void {
        this.open = false;
        openForms.delete(this.options.token);
        this.clearRetry();
        this.flush();
    }

    /**
     * The form as it stands. `worth` is `isWorthKeeping`: a form emptied again
     * is not saved, and the draft on the server stays as it was last saved;
     * deleting is the person's own press.
     */
    change(fields: DraftFields, worth: boolean): void {
        if (this.over) return;
        const key = worth ? keyOf(fields) : '';
        if (key === this.lastKey) return;
        this.lastKey = key;
        this.clearTimer();

        if (!worth) {
            this.latest = null;
            this.clearRetry();
            removeLocal(this.options.owner, this.options.token);
            if (!this.sending) this.set({ kind: 'idle' });
            return;
        }

        const payload = toPayload(fields, new Date().toISOString());
        this.latest = { key, payload };
        this.refusedKey = null;
        if (!this.sending && this.accepted?.key === key) {
            // Back to the text the server already has.
            this.clearRetry();
            removeLocal(this.options.owner, this.options.token);
            this.set({ kind: 'saved', at: this.accepted.at });
            return;
        }
        this.kept = writeLocal(this.options.owner, { payload, state: 'waiting', reason: null });
        if (!this.held) this.schedule();
    }

    /** Sends what is not saved without waiting: leaving, a hidden page, the network back. */
    flush(): void {
        this.clearTimer();
        if (this.held || this.over || this.sending || !this.isDirty()) return;
        if (this.latest?.key === this.refusedKey) return;
        this.send();
    }

    /** «Зберегти ще раз»: the person's own press may repeat a save the server refused. */
    saveNow(): void {
        this.refusedKey = null;
        this.flush();
    }

    /**
     * Before «Розмістити замовлення» sends: the waiting save is cancelled, the
     * one in the air is awaited whatever its answer, and no other starts until
     * `resume()`. Never rejects.
     */
    async settle(): Promise<void> {
        this.held = true;
        this.clearTimer();
        this.clearRetry();
        await this.sending;
    }

    /** The placement was refused: the order is not placed and the draft goes on saving itself. */
    resume(): void {
        if (this.over) return;
        this.held = false;
        if (this.isDirty() && this.latest?.key !== this.refusedKey) this.schedule();
    }

    /** The order is placed: the server took the draft with it, and the copy here is spent. */
    placed(): void {
        this.finish();
    }

    /**
     * «Почати з чистого», «Видалити» on the open form: the draft goes from the
     * server and from here. Rejects when the server could not be asked, and
     * the form then keeps saving.
     */
    async discard(): Promise<void> {
        await this.settle();
        if (this.maybeStored) {
            try {
                await this.options.remove(this.options.token);
            } catch (error) {
                if (!(error instanceof ApiError && error.status === 404)) {
                    this.resume();
                    throw error;
                }
            }
        }
        this.finish();
    }

    private finish(): void {
        this.over = true;
        this.latest = null;
        this.clearTimer();
        this.clearRetry();
        removeLocal(this.options.owner, this.options.token);
        this.set({ kind: 'idle' });
    }

    private isDirty(): boolean {
        return this.latest !== null && this.latest.key !== this.accepted?.key;
    }

    private schedule(): void {
        this.clearTimer();
        this.timer = setTimeout(() => {
            this.timer = null;
            this.flush();
        }, SAVE_DELAY_MS);
        // «Не збережено» stays until a save succeeds: typing on is not a cure.
        if (this.status.kind !== 'failed') this.set({ kind: 'saving' });
    }

    private send(): void {
        const going = this.latest;
        if (going === null) return;
        this.clearRetry();
        this.maybeStored = true;
        this.set({ kind: 'saving' });
        this.sending = this.options.save(going.payload).then(
            (at) => {
                this.sending = null;
                this.onAccepted(going, at);
            },
            (error: unknown) => {
                this.sending = null;
                this.onFailed(going, error);
            },
        );
    }

    private onAccepted(sent: { key: string; payload: DraftPayload }, at: string): void {
        if (this.over) return;
        const first = this.accepted === null;
        this.accepted = { key: sent.key, at };
        this.options.onSaved?.(first);
        removeLocalIfSame(this.options.owner, sent.payload);
        if (this.latest === null) this.set({ kind: 'idle' });
        else if (this.isDirty()) this.next();
        else this.set({ kind: 'saved', at });
    }

    private onFailed(sent: { key: string; payload: DraftPayload }, error: unknown): void {
        if (this.over) return;
        if (isAlreadyPlaced(error)) {
            // The placement's answer was lost, or the order was placed from
            // another tab: the person has to read it, and nothing is left to save.
            this.finish();
            this.set({
                kind: 'failed',
                reason: stationErrorText(error),
                offline: false,
                kept: false,
            });
            return;
        }
        if (this.latest === null) {
            this.set({ kind: 'idle' });
            return;
        }
        const offline = error instanceof NetworkError;
        const reason = stationErrorText(error);
        if (!offline) {
            this.refusedKey = sent.key;
            this.kept = refuseLocal(this.options.owner, sent.payload, reason);
        }
        this.set({ kind: 'failed', reason, offline, kept: this.kept });
        if (this.latest.key !== sent.key) {
            this.next();
        } else if (offline && this.open && !this.held) {
            this.retry = setTimeout(() => {
                this.retry = null;
                this.flush();
            }, RETRY_MS);
        }
    }

    /** Text typed while a save was in the air: its own delay is running, or has run out. */
    private next(): void {
        if (this.timer === null) this.flush();
    }

    private set(status: DraftStatus): void {
        this.status = status;
        for (const listener of [...this.listeners]) listener();
    }

    private clearTimer(): void {
        if (this.timer !== null) clearTimeout(this.timer);
        this.timer = null;
    }

    private clearRetry(): void {
        if (this.retry !== null) clearTimeout(this.retry);
        this.retry = null;
    }
}

/**
 * Sends the copies no server has answered yet, the oldest first: a form closed
 * without the network, a page reloaded before its save went out. A form open
 * in this tab sends its own.
 *
 * Stops at the first one the network does not carry, for the rest would meet
 * the same; a refused one is marked with the server's sentence and left for
 * the person. Answers how many the server took and how many still wait.
 */
export async function sendWaiting(
    owner: string | null,
    save: (payload: DraftPayload) => Promise<string>,
): Promise<{ sent: number; waiting: number }> {
    const copies = () =>
        listLocal(owner)
            .filter((draft) => draft.state === 'waiting' && !openForms.has(draft.payload.token))
            .reverse();
    let sent = 0;
    for (const { payload } of copies()) {
        // The person may have opened it while the one before was in the air.
        if (openForms.has(payload.token)) continue;
        try {
            await save(payload);
            removeLocalIfSame(owner, payload);
            sent += 1;
        } catch (error) {
            if (error instanceof NetworkError) break;
            if (isAlreadyPlaced(error)) removeLocal(owner, payload.token);
            else refuseLocal(owner, payload, stationErrorText(error));
        }
    }
    return { sent, waiting: copies().length };
}
