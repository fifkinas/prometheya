import { MutationObserver, QueryClient } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { dialogStack } from '@/components/ui/dialogStack';
import {
    isSafeToReload,
    isTypingInto,
    noteOutbox,
    noteServerBuild,
    SERVER_BUILD_CHECK_MS,
    startAppUpdates,
    UPDATE_CHECK_MS,
    UPDATE_IDLE_MS,
    UPDATE_IDLE_UNATTENDED_MS,
    type ReloadSafety,
} from './appUpdate';
import { beginTransfer, TRANSFERS_SETTLE_MS } from './transfers';

/**
 * «Ю-7»: the site updates itself at a safe moment. jsdom has no service
 * worker, so `workbox-window` is replaced by an emitter the tests drive by
 * hand; the real lifecycle in a browser is not covered here.
 */
interface FakeWorkbox {
    emit: (type: string, data?: Record<string, unknown>) => void;
    messageSkipWaiting: ReturnType<typeof vi.fn>;
    update: ReturnType<typeof vi.fn>;
}

const holder = vi.hoisted(() => ({ wb: undefined as FakeWorkbox | undefined }));

vi.mock('workbox-window', () => ({
    Workbox: class {
        private listeners = new Map<string, ((event: unknown) => void)[]>();
        messageSkipWaiting = vi.fn();
        update = vi.fn(() => Promise.resolve());
        constructor() {
            holder.wb = this;
        }
        addEventListener(type: string, fn: (event: unknown) => void) {
            this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
        }
        register() {
            return Promise.resolve({ update: this.update });
        }
        emit(type: string, data: Record<string, unknown> = {}) {
            for (const fn of this.listeners.get(type) ?? []) fn({ type, ...data });
        }
    },
}));

const wb = (): FakeWorkbox => {
    if (!holder.wb) throw new Error('the worker was never registered');
    return holder.wb;
};

const BASE: ReloadSafety = {
    hidden: false,
    unattended: false,
    idleMs: UPDATE_IDLE_MS,
    openDialogs: 0,
    mutating: 0,
    typing: false,
    outboxEmpty: true,
    transferring: false,
};

describe('isSafeToReload', () => {
    it.each<[string, Partial<ReloadSafety>, boolean]>([
        [
            'a hidden tab, whatever else is going on',
            { hidden: true, idleMs: 0, openDialogs: 2, typing: true },
            true,
        ],
        // «АУ-1»: the write lives in the page's memory; a reload drops it unsaid.
        ['a write in flight on a hidden tab', { hidden: true, mutating: 1 }, false],
        ['attended, idle 59 s', { idleMs: 59_000 }, false],
        ['attended, idle 60 s', { idleMs: 60_000 }, true],
        ['unattended, idle 9 s', { unattended: true, idleMs: 9_000 }, false],
        ['unattended, idle 10 s', { unattended: true, idleMs: UPDATE_IDLE_UNATTENDED_MS }, true],
        ['a dialog open', { openDialogs: 1 }, false],
        ['a write in flight', { mutating: 1 }, false],
        ['a half-typed field', { typing: true }, false],
        // «СК-21»: scans still to deliver hold the reload, even on a hidden tab.
        ['scans held on the device', { outboxEmpty: false }, false],
        ['scans held on a hidden tab', { hidden: true, outboxEmpty: false }, false],
        // «Ю-7c»: a reload would cut the upload off, so it holds even a hidden tab.
        ['a file transfer in flight', { transferring: true }, false],
        ['a file transfer in flight on a hidden tab', { hidden: true, transferring: true }, false],
    ])('%s', (_case, patch, safe) => {
        expect(isSafeToReload({ ...BASE, ...patch })).toBe(safe);
    });
});

describe('isTypingInto', () => {
    afterEach(() => document.body.replaceChildren());

    it('counts only a text field that holds something', () => {
        const input = document.createElement('input');
        const box = document.createElement('input');
        box.type = 'checkbox';
        const area = document.createElement('textarea');
        document.body.append(input, box, area);

        expect(isTypingInto(input)).toBe(false);
        input.value = '12';
        expect(isTypingInto(input)).toBe(true);
        expect(isTypingInto(box)).toBe(false);
        area.value = 'нотатка';
        expect(isTypingInto(area)).toBe(true);
        expect(isTypingInto(document.body)).toBe(false);
        expect(isTypingInto(null)).toBe(false);
    });
});

describe('startAppUpdates', () => {
    let hidden = false;
    let queryClient: QueryClient;
    let reload: ReturnType<typeof vi.fn<() => void>>;
    let stop: () => void;

    const setHidden = (value: boolean) => {
        hidden = value;
        document.dispatchEvent(new Event('visibilitychange'));
    };

    const start = (controller: object | null = {}) => {
        Object.defineProperty(navigator, 'serviceWorker', {
            configurable: true,
            value: { controller },
        });
        stop = startAppUpdates({ queryClient, reload });
    };

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubEnv('PROD', true);
        hidden = false;
        Object.defineProperty(document, 'visibilityState', {
            configurable: true,
            get: () => (hidden ? 'hidden' : 'visible'),
        });
        queryClient = new QueryClient();
        reload = vi.fn<() => void>();
        holder.wb = undefined;
    });

    afterEach(() => {
        stop();
        vi.useRealTimers();
        vi.unstubAllEnvs();
        Reflect.deleteProperty(navigator, 'serviceWorker');
        Reflect.deleteProperty(document, 'visibilityState');
        window.history.pushState({}, '', '/');
        sessionStorage.clear();
        noteOutbox(0);
    });

    it('applies a waiting build at once in a hidden tab, and reloads when it takes over', () => {
        start();
        setHidden(true);
        wb().emit('waiting');

        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
        expect(reload).not.toHaveBeenCalled();

        wb().emit('controlling', { isUpdate: true });
        expect(reload).toHaveBeenCalledOnce();
    });

    it('waits while a dialog is open, and applies once it is closed and a minute is quiet', () => {
        start();
        const token = Symbol('dialog');
        dialogStack.push(token);
        wb().emit('waiting');

        vi.advanceTimersByTime(UPDATE_IDLE_MS + 5_000);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        dialogStack.remove(token);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('counts a touch as use: the minute starts again from it', () => {
        start();
        wb().emit('waiting');
        vi.advanceTimersByTime(50_000);
        window.dispatchEvent(new Event('pointerdown'));

        vi.advanceTimersByTime(20_000);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        vi.advanceTimersByTime(UPDATE_IDLE_MS);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('takes ten quiet seconds on an unattended screen', () => {
        window.history.pushState({}, '', '/station/weld_1');
        start();
        wb().emit('waiting');

        vi.advanceTimersByTime(9_000);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();
        vi.advanceTimersByTime(1_000);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('does not reload under a write when another tab applied the build, and reloads when it settles', async () => {
        start();
        let finish: (value: string) => void = () => undefined;
        const gate = new Promise<string>((resolve) => {
            finish = resolve;
        });
        const write = new MutationObserver(queryClient, { mutationFn: () => gate });
        void write.mutate();
        await vi.advanceTimersByTimeAsync(0);
        expect(queryClient.isMutating()).toBe(1);

        await vi.advanceTimersByTimeAsync(UPDATE_IDLE_MS + 1_000);
        wb().emit('controlling', { isExternal: true });
        await vi.advanceTimersByTimeAsync(10_000);
        expect(reload).not.toHaveBeenCalled();
        // A tab moved to the new worker by another one has nothing to skip.
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        finish('ok');
        await vi.advanceTimersByTimeAsync(10);
        expect(reload).toHaveBeenCalledOnce();
    });

    it('holds a waiting build on a hidden tab while a write is open, and applies it once it settles («АУ-1»)', async () => {
        start();
        let finish: (value: string) => void = () => undefined;
        const gate = new Promise<string>((resolve) => {
            finish = resolve;
        });
        const write = new MutationObserver(queryClient, { mutationFn: () => gate });
        void write.mutate();
        await vi.advanceTimersByTimeAsync(0);
        expect(queryClient.isMutating()).toBe(1);

        setHidden(true);
        wb().emit('waiting');
        await vi.advanceTimersByTimeAsync(UPDATE_IDLE_MS * 2);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        finish('ok');
        await vi.advanceTimersByTimeAsync(10);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('has no fallback: a dialog kept open for an hour holds the build back, and closing it lets it in', () => {
        start();
        const token = Symbol('dialog kept open');
        dialogStack.push(token);
        wb().emit('waiting');

        vi.advanceTimersByTime(60 * 60_000);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        // Nobody touched the page all that hour, so the quiet minute is long past.
        dialogStack.remove(token);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('asks the server for a new build every five minutes while visible', async () => {
        start();
        await vi.advanceTimersByTimeAsync(0);

        setHidden(true);
        await vi.advanceTimersByTimeAsync(UPDATE_CHECK_MS);
        expect(wb().update).not.toHaveBeenCalled();

        setHidden(false);
        expect(wb().update).toHaveBeenCalledOnce();
        await vi.advanceTimersByTimeAsync(UPDATE_CHECK_MS);
        expect(wb().update).toHaveBeenCalledTimes(2);
    });

    it('reloads at once when a lazy chunk of the old build is gone, but not in a loop', () => {
        start();
        const first = new Event('vite:preloadError', { cancelable: true });
        window.dispatchEvent(first);
        expect(first.defaultPrevented).toBe(true);
        expect(reload).toHaveBeenCalledOnce();

        const second = new Event('vite:preloadError', { cancelable: true });
        window.dispatchEvent(second);
        expect(second.defaultPrevented).toBe(false);
        expect(reload).toHaveBeenCalledOnce();
    });

    it('asks for the new build at once when the server names another one («СК-21»), at most every 10 s', async () => {
        start();
        await vi.advanceTimersByTimeAsync(0);

        // The same build as this tab's (`dev` in a test): nothing to fetch.
        noteServerBuild('dev');
        expect(wb().update).not.toHaveBeenCalled();

        noteServerBuild('1.02.12');
        expect(wb().update).toHaveBeenCalledOnce();
        noteServerBuild('1.02.12');
        expect(wb().update).toHaveBeenCalledOnce();

        await vi.advanceTimersByTimeAsync(SERVER_BUILD_CHECK_MS);
        noteServerBuild('1.02.12');
        expect(wb().update).toHaveBeenCalledTimes(2);

        // Once a build waits, the «Ю-7» rules decide; no more checks.
        const token = Symbol('dialog');
        dialogStack.push(token);
        wb().emit('waiting');
        await vi.advanceTimersByTimeAsync(SERVER_BUILD_CHECK_MS);
        noteServerBuild('1.02.12');
        expect(wb().update).toHaveBeenCalledTimes(2);
        dialogStack.remove(token);
    });

    it('holds a waiting build while the station outbox holds scans, and applies it once emptied («СК-21»)', () => {
        window.history.pushState({}, '', '/station/weld_1');
        start();
        noteOutbox(3);
        wb().emit('waiting');

        vi.advanceTimersByTime(UPDATE_IDLE_UNATTENDED_MS * 3);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();
        setHidden(true);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        noteOutbox(0);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('holds a waiting build on a hidden tab while a file transfer is open, and applies it once the transfer ends («Ю-7c»)', () => {
        start();
        const endTransfer = beginTransfer();
        setHidden(true);
        wb().emit('waiting');

        vi.advanceTimersByTime(UPDATE_IDLE_MS * 2);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        endTransfer();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('keeps holding between two files sent one after another («Ю-7c»)', () => {
        start();
        const first = beginTransfer();
        setHidden(true);
        wb().emit('waiting');

        first();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS / 2);
        const second = beginTransfer();
        vi.advanceTimersByTime(UPDATE_IDLE_MS * 2);
        expect(wb().messageSkipWaiting).not.toHaveBeenCalled();

        second();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(wb().messageSkipWaiting).toHaveBeenCalledOnce();
    });

    it('registers no worker outside a production build', () => {
        vi.stubEnv('PROD', false);
        start();
        expect(holder.wb).toBeUndefined();
    });
});
