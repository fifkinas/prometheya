import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError } from '@/api/client';
import type { DraftPayload } from '@/api/orderDrafts.api';

import { DraftSaver, RETRY_MS, SAVE_DELAY_MS, sendWaiting } from './draftEngine';
import {
    carryOverOldDraft,
    listLocal,
    newerDraft,
    readLocal,
    toFields,
    toPayload,
    writeLocal,
} from './draftStore';
import { draftKey, type DraftFields } from './useOrderDraft';

const OWNER = '7';
const TOKEN = 'f47ac10b-58cc-4372-a567-0e02b2c3d479';
const OTHER = '0b8f9a52-1c1e-4a5c-9d1b-6f0f8c2e7a11';
const AT = '2026-12-14T13:40:00+02:00';

const fields = (over: Partial<DraftFields> = {}): DraftFields => ({
    customer: 'ВІМСАП',
    external_number: '',
    due: '',
    note: '',
    lines: [],
    token: TOKEN,
    files: 0,
    ...over,
});

const PLACED = new ApiError(409, {
    detail: 'Це замовлення вже розміщено, чернетка більше не потрібна',
});
const FULL = new ApiError(409, {
    detail: 'Чернеток уже 50. Видаліть зайві, щоб зберегти нову.',
});

/** A save the test answers by hand, so the order of things is the test's to choose. */
function server() {
    const asked: {
        payload: DraftPayload;
        yes: (at?: string) => void;
        no: (error: unknown) => void;
    }[] = [];
    const save = vi.fn(
        (payload: DraftPayload) =>
            new Promise<string>((resolve, reject) => {
                asked.push({ payload, yes: (at = AT) => resolve(at), no: reject });
            }),
    );
    const remove = vi.fn(() => Promise.resolve());
    return { asked, save, remove };
}

type Server = ReturnType<typeof server>;

function saver(on: Server, over: Partial<ConstructorParameters<typeof DraftSaver>[0]> = {}) {
    const one = new DraftSaver({
        owner: OWNER,
        token: TOKEN,
        save: on.save,
        remove: on.remove,
        ...over,
    });
    one.enter();
    open.push(one);
    return one;
}

const open: DraftSaver[] = [];
/** Lets the promises of the last answer run. */
const settled = () => vi.advanceTimersByTimeAsync(0);
const typed = (over: Partial<DraftFields> = {}) => fields({ note: 'палети', ...over });

beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(AT));
    window.localStorage.clear();
});

afterEach(() => {
    for (const one of open.splice(0)) {
        one.placed();
        one.leave();
    }
    vi.useRealTimers();
});

describe('Saving by itself', () => {
    it('saves once the typing stops, and says when the server wrote it', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed({ note: 'п' }), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS - 1);
        draft.change(typed({ note: 'па' }), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS - 1);
        expect(on.save).not.toHaveBeenCalled();
        expect(draft.getStatus()).toEqual({ kind: 'saving' });

        await vi.advanceTimersByTimeAsync(1);
        expect(on.asked.map((a) => a.payload.note)).toEqual(['па']);
        expect(draft.getStatus()).toEqual({ kind: 'saving' });
        on.asked[0]!.yes('2026-12-14T13:40:07+02:00');
        await settled();
        expect(draft.getStatus()).toEqual({ kind: 'saved', at: '2026-12-14T13:40:07+02:00' });
        // The browser's copy was for the moment before this one.
        expect(readLocal(OWNER, TOKEN)).toBeNull();
    });

    it('saves nothing of an empty form, and forgets the copy of one emptied again', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(fields(), false);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        expect(on.save).not.toHaveBeenCalled();
        expect(draft.getStatus()).toEqual({ kind: 'idle' });
        expect(listLocal(OWNER)).toEqual([]);

        draft.change(typed(), true);
        expect(listLocal(OWNER)).toHaveLength(1);
        draft.change(fields(), false);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        expect(on.save).not.toHaveBeenCalled();
        expect(listLocal(OWNER)).toEqual([]);
        expect(draft.getStatus()).toEqual({ kind: 'idle' });
    });

    it('sends one save at a time, the newest text after the one in the air', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed({ note: 'одна' }), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        draft.change(typed({ note: 'дві' }), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        expect(on.save).toHaveBeenCalledTimes(1);

        on.asked[0]!.yes();
        await settled();
        // «Saved» is not said of a text that is not the one on screen.
        expect(draft.getStatus()).toEqual({ kind: 'saving' });
        expect(on.asked.map((a) => a.payload.note)).toEqual(['одна', 'дві']);
        expect(readLocal(OWNER, TOKEN)?.payload.note).toBe('дві');
        on.asked[1]!.yes();
        await settled();
        expect(draft.getStatus()).toEqual({ kind: 'saved', at: AT });
    });

    it('saves at once when the form is left or the page hidden, and not twice', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        draft.flush();
        draft.flush();
        draft.leave();
        expect(on.save).toHaveBeenCalledTimes(1);
        on.asked[0]!.yes();
        await settled();
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        expect(on.save).toHaveBeenCalledTimes(1);
        expect(readLocal(OWNER, TOKEN)).toBeNull();
    });

    it('does not save again a draft opened and not touched', async () => {
        const on = server();
        const draft = saver(on, { stored: { fields: typed(), at: AT } });
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        draft.leave();
        expect(on.save).not.toHaveBeenCalled();
        expect(draft.getStatus()).toEqual({ kind: 'saved', at: AT });
    });

    it('tells the list of a save, and once that the draft is a new one', async () => {
        const on = server();
        const onSaved = vi.fn();
        const draft = saver(on, { onSaved });
        for (const note of ['а', 'б']) {
            draft.change(typed({ note }), true);
            await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
            on.asked.at(-1)!.yes();
            await settled();
        }
        expect(onSaved.mock.calls).toEqual([[true], [false]]);
    });
});

describe('Without the network', () => {
    it('keeps the copy, says the reason and sends it again by itself', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[0]!.no(new NetworkError('Сервер не відповідає.'));
        await settled();
        expect(draft.getStatus()).toEqual({
            kind: 'failed',
            reason: 'Сервер не відповідає.',
            offline: true,
            kept: true,
        });
        expect(readLocal(OWNER, TOKEN)).toMatchObject({ state: 'waiting', reason: null });

        await vi.advanceTimersByTimeAsync(RETRY_MS);
        expect(on.save).toHaveBeenCalledTimes(2);
        on.asked[1]!.yes();
        await settled();
        expect(draft.getStatus()).toEqual({ kind: 'saved', at: AT });
        expect(readLocal(OWNER, TOKEN)).toBeNull();
        await vi.advanceTimersByTimeAsync(RETRY_MS * 2);
        expect(on.save).toHaveBeenCalledTimes(2);
    });

    it('goes at once when the browser says the network is back', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[0]!.no(new NetworkError('Немає.'));
        await settled();
        draft.flush();
        expect(on.save).toHaveBeenCalledTimes(2);
    });

    it('saves to the server even when the browser keeps no copies', async () => {
        vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
            throw new Error('QuotaExceededError');
        });
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[0]!.no(new NetworkError('Немає.'));
        await settled();
        // Nothing holds the text but the form itself, and the status says so.
        expect(draft.getStatus()).toMatchObject({ kind: 'failed', offline: true, kept: false });
    });
});

describe('A save the server refused (invariant 29)', () => {
    it('is shown and never sent again by itself', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[0]!.no(FULL);
        await settled();
        const refused = {
            kind: 'failed',
            reason: 'Чернеток уже 50. Видаліть зайві, щоб зберегти нову.',
            offline: false,
            kept: true,
        };
        expect(draft.getStatus()).toEqual(refused);
        expect(readLocal(OWNER, TOKEN)).toMatchObject({ state: 'refused', reason: refused.reason });

        await vi.advanceTimersByTimeAsync(RETRY_MS * 2);
        draft.flush();
        draft.leave();
        expect(on.save).toHaveBeenCalledTimes(1);
        expect(draft.getStatus()).toEqual(refused);
        // Nor by the list once the form is closed.
        await sendWaiting(OWNER, on.save);
        expect(on.save).toHaveBeenCalledTimes(1);
    });

    it('the server falling over is a refusal too, whatever its status', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[0]!.no(new ApiError(502, {}));
        await settled();
        expect(draft.getStatus()).toMatchObject({
            offline: false,
            reason: 'Сервер тимчасово не відповідає. Спробуйте ще раз.',
        });
        await vi.advanceTimersByTimeAsync(RETRY_MS * 2);
        expect(on.save).toHaveBeenCalledTimes(1);
    });

    it('a change makes a save of its own, and so does the person’s press', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[0]!.no(FULL);
        await settled();
        draft.saveNow();
        expect(on.save).toHaveBeenCalledTimes(2);
        on.asked[1]!.no(FULL);
        await settled();

        draft.change(typed({ note: 'палети, 2' }), true);
        // Not «saving» yet: the last word of the server still stands.
        expect(draft.getStatus()).toMatchObject({ kind: 'failed' });
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[2]!.yes();
        await settled();
        expect(draft.getStatus()).toEqual({ kind: 'saved', at: AT });
    });
});

describe('Around the placement', () => {
    it('cancels the waiting save', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await draft.settle();
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS * 2);
        expect(on.save).not.toHaveBeenCalled();
    });

    it('waits for the save in the air, whatever its answer, before the placement goes', async () => {
        for (const answer of ['yes', 'no'] as const) {
            const on = server();
            const draft = saver(on);
            draft.change(typed({ note: answer }), true);
            await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
            const go = vi.fn();
            const wait = draft.settle().then(go);
            await settled();
            expect(go).not.toHaveBeenCalled();
            if (answer === 'yes') on.asked[0]!.yes();
            else on.asked[0]!.no(new NetworkError('Немає.'));
            await wait;
            expect(go).toHaveBeenCalled();
            // Held: neither the retry nor what was typed meanwhile starts another.
            await vi.advanceTimersByTimeAsync(RETRY_MS * 2);
            expect(on.save).toHaveBeenCalledTimes(1);
        }
    });

    it('placed: nothing is saved after it and nothing is left behind', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await draft.settle();
        draft.placed();
        draft.change(typed({ note: 'ще' }), true);
        draft.leave();
        await vi.advanceTimersByTimeAsync(RETRY_MS);
        expect(on.save).not.toHaveBeenCalled();
        expect(listLocal(OWNER)).toEqual([]);
        expect(draft.getStatus()).toEqual({ kind: 'idle' });
    });

    it('is silent about «вже розміщено» once the order is placed', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        draft.placed();
        on.asked[0]!.no(PLACED);
        await settled();
        expect(draft.getStatus()).toEqual({ kind: 'idle' });
        expect(listLocal(OWNER)).toEqual([]);
    });

    it('says it when the form did not know: the placement’s answer was lost', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await draft.settle();
        draft.resume();
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        on.asked[0]!.no(PLACED);
        await settled();
        expect(draft.getStatus()).toEqual({
            kind: 'failed',
            reason: 'Це замовлення вже розміщено, чернетка більше не потрібна',
            offline: false,
            kept: false,
        });
        expect(listLocal(OWNER)).toEqual([]);
    });

    it('a refused placement puts the saving back, with what was typed before the press', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await draft.settle();
        draft.resume();
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        expect(on.save).toHaveBeenCalledTimes(1);
    });
});

describe('«Почати з чистого»', () => {
    it('deletes the draft from the server and from here', async () => {
        const on = server();
        const draft = saver(on, { stored: { fields: typed(), at: AT } });
        draft.change(typed({ note: 'ще' }), true);
        await draft.discard();
        expect(on.remove).toHaveBeenCalledWith(TOKEN);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        expect(on.save).not.toHaveBeenCalled();
        expect(listLocal(OWNER)).toEqual([]);
    });

    it('asks the server nothing about a form it never heard of', async () => {
        const on = server();
        const draft = saver(on);
        draft.change(typed(), true);
        await draft.discard();
        expect(on.remove).not.toHaveBeenCalled();
    });

    it('a draft already gone is gone; a refused deletion is told and the saving goes on', async () => {
        const gone = server();
        gone.remove.mockRejectedValue(new ApiError(404, { detail: 'Чернетку не знайдено.' }));
        const first = saver(gone, { opened: true });
        first.change(typed(), true);
        await expect(first.discard()).resolves.toBeUndefined();
        expect(listLocal(OWNER)).toEqual([]);

        const down = server();
        down.remove.mockRejectedValue(new NetworkError('Немає.'));
        const second = saver(down, { opened: true });
        second.change(typed(), true);
        await expect(second.discard()).rejects.toThrow('Немає.');
        expect(listLocal(OWNER)).toHaveLength(1);
        await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS);
        expect(down.save).toHaveBeenCalledTimes(1);
    });
});

describe('The copies a closed form left', () => {
    const keep = (token: string, savedAt: string, state: 'waiting' | 'refused' = 'waiting') =>
        writeLocal(OWNER, {
            payload: toPayload(typed({ token }), savedAt),
            state,
            reason: state === 'refused' ? 'ні' : null,
        });

    it('are sent the oldest first, the refused ones and the open form’s left alone', async () => {
        const mine = saver(server());
        mine.change(typed(), true);
        keep('b', '2026-12-14T11:00:00.000Z');
        keep('a', '2026-12-14T10:00:00.000Z');
        keep('c', '2026-12-14T09:00:00.000Z', 'refused');
        const save = vi.fn((payload: DraftPayload) => Promise.resolve(payload.token));
        await expect(sendWaiting(OWNER, save)).resolves.toEqual({ sent: 2, waiting: 0 });
        expect(save.mock.calls.map(([payload]) => payload.token)).toEqual(['a', 'b']);
        expect(listLocal(OWNER).map((draft) => draft.payload.token)).toEqual([TOKEN, 'c']);
    });

    it('stops at the first one the network does not carry', async () => {
        keep('a', '2026-12-14T10:00:00.000Z');
        keep('b', '2026-12-14T11:00:00.000Z');
        const save = vi.fn(() => Promise.reject(new NetworkError('Немає.')));
        await expect(sendWaiting(OWNER, save)).resolves.toEqual({ sent: 0, waiting: 2 });
        expect(save).toHaveBeenCalledTimes(1);
    });

    it('marks a refused one with the reason and drops one whose order is placed', async () => {
        keep('a', '2026-12-14T10:00:00.000Z');
        keep('b', '2026-12-14T11:00:00.000Z');
        const save = vi.fn((payload: DraftPayload) =>
            Promise.reject(payload.token === 'a' ? PLACED : FULL),
        );
        await expect(sendWaiting(OWNER, save)).resolves.toEqual({ sent: 0, waiting: 0 });
        expect(listLocal(OWNER)).toEqual([
            expect.objectContaining({ state: 'refused', reason: FULL.message }),
        ]);
    });

    it('keeps a copy typed over while the older text was in the air', async () => {
        keep('a', '2026-12-14T10:00:00.000Z');
        const save = vi.fn(() => {
            keep('a', '2026-12-14T10:05:00.000Z');
            return Promise.resolve(AT);
        });
        await expect(sendWaiting(OWNER, save)).resolves.toEqual({ sent: 1, waiting: 1 });
    });
});

describe('The single copy of before', () => {
    const old = { ...typed({ token: OTHER }), saved_at: '2026-12-13T09:00:00.000Z' };

    it('becomes a draft of its own, once', () => {
        window.localStorage.setItem(draftKey(OWNER), JSON.stringify(old));
        expect(carryOverOldDraft(OWNER)).toBe(OTHER);
        expect(window.localStorage.getItem(draftKey(OWNER))).toBeNull();
        expect(readLocal(OWNER, OTHER)).toMatchObject({
            state: 'waiting',
            payload: { note: 'палети', saved_at: old.saved_at },
        });
        expect(carryOverOldDraft(OWNER)).toBeNull();
        expect(listLocal(OWNER)).toHaveLength(1);
    });

    it('stays where it is when the browser takes no new copy', () => {
        window.localStorage.setItem(draftKey(OWNER), JSON.stringify(old));
        vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
            throw new Error('QuotaExceededError');
        });
        expect(carryOverOldDraft(OWNER)).toBeNull();
        expect(window.localStorage.getItem(draftKey(OWNER))).not.toBeNull();
    });

    it('is nobody else’s, and another person’s copies are not listed', () => {
        window.localStorage.setItem(draftKey(OWNER), JSON.stringify(old));
        expect(carryOverOldDraft('70')).toBeNull();
        expect(carryOverOldDraft(null)).toBeNull();
        carryOverOldDraft(OWNER);
        expect(listLocal('70')).toEqual([]);
        expect(listLocal(null)).toEqual([]);
    });
});

describe('What the form opens on', () => {
    const stored = toPayload(typed({ note: 'сервер' }), '2026-12-14T11:00:00.000Z');
    const local = (savedAt: string) => ({
        payload: toPayload(typed({ note: 'браузер' }), savedAt),
        state: 'waiting' as const,
        reason: null,
    });

    it('is this browser’s copy while the server has not taken it', () => {
        expect(newerDraft(stored, local('2026-12-14T11:05:00.000Z'))).toMatchObject({
            from: 'browser',
            payload: { note: 'браузер' },
        });
        expect(newerDraft(null, local('2026-12-14T11:05:00.000Z'))?.from).toBe('browser');
    });

    it('is the server’s when it was changed on another computer since', () => {
        expect(newerDraft(stored, local('2026-12-14T10:00:00.000Z'))?.from).toBe('server');
        expect(newerDraft(stored, null)?.from).toBe('server');
        expect(newerDraft(null, null)).toBeNull();
    });

    it('gives the form back the fields it saved', () => {
        const all = typed({
            due: '2027-01-31',
            files: 2,
            route: {
                assembly: true,
                welding: false,
                soldering: true,
                testing: true,
                packing: false,
            },
            lines: [
                {
                    battery_id: 7,
                    article: 'PRO-8S4P',
                    display_name: null,
                    color: { bg: '#112233', fg: '#ffffff' },
                    media: { photo: 'a', model3d: null, model3d_thumb: null },
                    quantity: '1 500',
                    made: 0,
                },
            ],
        });
        expect(toFields(toPayload(all, AT))).toEqual(all);
    });
});
