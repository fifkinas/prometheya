import { StrictMode, type ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { NetworkError } from '@/api/client';
import { orderDraftsApi } from '@/api/orderDrafts.api';
import { orderKeys } from '@/api/queryKeys';

import { RETRY_MS, SAVE_DELAY_MS } from './draftEngine';
import { listLocal, toPayload, writeLocal } from './draftStore';
import { useDraftAutosave, useWaitingDrafts } from './useDraftAutosave';
import { draftKey, type DraftFields } from './useOrderDraft';

vi.mock('@/api/orderDrafts.api', async (original) => ({
    ...(await original<typeof import('@/api/orderDrafts.api')>()),
    orderDraftsApi: { save: vi.fn(), remove: vi.fn(), get: vi.fn(), list: vi.fn() },
}));

const save = vi.mocked(orderDraftsApi.save);
const OWNER = '7';
const AT = '2026-12-14T13:40:00+02:00';

const fields = (note: string, token = 'one'): DraftFields => ({
    customer: 'Дніпро',
    external_number: '',
    due: '',
    note,
    lines: [],
    token,
    files: 0,
});

function harness() {
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    const wrapper = ({ children }: { children: ReactNode }) => (
        <StrictMode>
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        </StrictMode>
    );
    return { invalidate, wrapper };
}

const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(AT));
    window.localStorage.clear();
    save.mockReset().mockResolvedValue(AT);
    vi.mocked(orderDraftsApi.remove)
        .mockReset()
        .mockResolvedValue(undefined as never);
});

afterEach(() => {
    vi.useRealTimers();
});

describe('The form’s own draft («ЗВ-8»)', () => {
    const open = (note: string, over: { stored?: { fields: DraftFields; at: string } } = {}) => {
        const { invalidate, wrapper } = harness();
        const view = renderHook(
            (props: { note: string }) =>
                useDraftAutosave({
                    owner: OWNER,
                    fields: fields(props.note),
                    defaultCustomer: 'Дніпро',
                    ...over,
                }),
            { wrapper, initialProps: { note } },
        );
        return { ...view, invalidate };
    };

    it('asks nothing for a form just opened, and saves what is typed', async () => {
        const { result, rerender, invalidate } = open('');
        await tick(SAVE_DELAY_MS * 2);
        expect(save).not.toHaveBeenCalled();
        expect(result.current.status).toEqual({ kind: 'idle' });

        rerender({ note: 'палети' });
        expect(result.current.status).toEqual({ kind: 'saving' });
        await tick(SAVE_DELAY_MS);
        expect(save).toHaveBeenCalledTimes(1);
        expect(save.mock.calls[0]![0]).toMatchObject({ token: 'one', note: 'палети' });
        expect(result.current.status).toEqual({ kind: 'saved', at: AT });
        // A draft of its own appeared: the list and the number on its chip.
        expect(invalidate.mock.calls.map(([what]) => what?.queryKey)).toEqual([
            orderKeys.drafts(),
            orderKeys.counts(),
        ]);
    });

    it('does not save again what it was opened with', async () => {
        const { result, unmount } = open('палети', {
            stored: { fields: fields('палети'), at: AT },
        });
        await tick(SAVE_DELAY_MS * 2);
        expect(result.current.status).toEqual({ kind: 'saved', at: AT });
        unmount();
        expect(save).not.toHaveBeenCalled();
    });

    it('saves at once when the form is left and when the page is hidden', async () => {
        const left = open('палети');
        expect(save).not.toHaveBeenCalled();
        left.unmount();
        expect(save).toHaveBeenCalledTimes(1);
        await tick(0);

        open('інше');
        vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
        act(() => {
            document.dispatchEvent(new Event('visibilitychange'));
        });
        expect(save).toHaveBeenCalledTimes(2);
        await tick(0);
    });

    it('a placement stops the saving for good', async () => {
        const { result, rerender, unmount } = open('палети');
        await act(() => result.current.settle());
        act(() => {
            result.current.placed();
        });
        rerender({ note: 'палети, 2' });
        unmount();
        await tick(RETRY_MS);
        expect(save).not.toHaveBeenCalled();
        expect(listLocal(OWNER)).toEqual([]);
    });
});

describe('What the browser still holds', () => {
    const waiting = (token: string) =>
        writeLocal(OWNER, {
            payload: toPayload(fields('палети', token), '2026-12-14T10:00:00.000Z'),
            state: 'waiting',
            reason: null,
        });

    it('takes the single draft of before to the server, once', async () => {
        window.localStorage.setItem(
            draftKey(OWNER),
            JSON.stringify({ ...fields('з минулого разу', 'old'), saved_at: AT }),
        );
        const { invalidate, wrapper } = harness();
        renderHook(() => useWaitingDrafts(OWNER), { wrapper });
        await tick(0);
        expect(save.mock.calls.map(([draft]) => draft.token)).toContain('old');
        expect(window.localStorage.getItem(draftKey(OWNER))).toBeNull();
        expect(listLocal(OWNER)).toEqual([]);
        expect(invalidate).toHaveBeenCalledWith({ queryKey: orderKeys.drafts() });
    });

    it('tries again by itself until the server answers, and then stops', async () => {
        waiting('one');
        save.mockRejectedValue(new NetworkError('Немає.'));
        const { wrapper } = harness();
        const { unmount } = renderHook(() => useWaitingDrafts(OWNER), { wrapper });
        await tick(0);
        const before = save.mock.calls.length;
        await tick(RETRY_MS);
        expect(save.mock.calls.length).toBeGreaterThan(before);

        save.mockResolvedValue(AT);
        await tick(RETRY_MS);
        expect(listLocal(OWNER)).toEqual([]);
        const done = save.mock.calls.length;
        await tick(RETRY_MS * 3);
        expect(save).toHaveBeenCalledTimes(done);
        unmount();
    });

    it('goes when the network is back, and not after the tab is closed', async () => {
        const { wrapper } = harness();
        const { unmount } = renderHook(() => useWaitingDrafts(OWNER), { wrapper });
        await tick(0);
        expect(save).not.toHaveBeenCalled();
        waiting('one');
        window.dispatchEvent(new Event('online'));
        await tick(0);
        expect(save).toHaveBeenCalledTimes(1);

        unmount();
        waiting('two');
        window.dispatchEvent(new Event('online'));
        await tick(RETRY_MS);
        expect(save).toHaveBeenCalledTimes(1);
    });
});
