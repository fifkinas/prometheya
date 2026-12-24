import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { adminApi } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { foremanKeys, staffKeys } from '@/api/queryKeys';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { usePersonPhoto } from './usePersonPhoto';

const BOX = { x: 4, y: 2, size: 30 };

function openCard() {
    const queryClient = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
    const reread = vi.spyOn(queryClient, 'invalidateQueries');
    const [onChanged, onError] = [vi.fn(), vi.fn()];
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    const { result } = renderHook(
        () => usePersonPhoto({ workerId: 7, name: 'Тест', version: 5, onChanged, onError }),
        { wrapper },
    );
    return { result, reread, onChanged, onError };
}

describe('usePersonPhoto and the crop of a photograph somebody else changed («Ж-16d»)', () => {
    afterEach(() => vi.restoreAllMocks());

    it('names the photograph the window was drawn on, and the next one after a save', async () => {
        const recrop = vi
            .spyOn(adminApi, 'recropWorkerPhoto')
            .mockResolvedValue({ version: 6, crop: BOX });
        const { result, onChanged } = openCard();

        await act(async () => void (await result.current.crop!.onSave(BOX)));
        expect(recrop).toHaveBeenLastCalledWith(7, BOX, 5);
        expect(onChanged).toHaveBeenCalledTimes(1);

        await act(async () => void (await result.current.crop!.onSave(BOX)));
        expect(recrop).toHaveBeenLastCalledWith(7, BOX, 6);
    });

    it('hands the refusal to the editor and reads the lists again', async () => {
        const refusal = new ApiError(409, { detail: 'Фото вже замінили або видалили.' });
        vi.spyOn(adminApi, 'recropWorkerPhoto').mockRejectedValue(refusal);
        const { result, reread, onChanged, onError } = openCard();

        await act(async () => {
            await expect(result.current.crop!.onSave(BOX)).rejects.toBe(refusal);
        });

        for (const queryKey of [foremanKeys.workers(), staffKeys.photoOnly()]) {
            expect(reread).toHaveBeenCalledWith({ queryKey });
        }
        // Not taken: the card keeps its form, and the sentence stands once.
        expect(onChanged).not.toHaveBeenCalled();
        expect(onError).not.toHaveBeenCalled();
    });
});
