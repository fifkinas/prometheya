import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError, NetworkError } from '@/api/client';
import { authKeys } from '@/api/queryKeys';

import { BADGE_LIFETIME_MS, BADGE_OFFLINE, MyBadge } from './MyBadge';

/**
 * The phone's badge («Т-7», P-63): what it draws, and when it asks again.
 *
 * The symbol is replaced so a test can read the code it was handed; whether a
 * scanner reads the real one off a phone is the bench test «Ш-19».
 */
vi.mock('qrcode.react', () => ({
    QRCodeSVG: ({ value, marginSize }: { value: string; marginSize: number }) => (
        <svg data-testid="qr" data-value={value} data-margin={marginSize} />
    ),
}));

vi.mock('@/api/authService', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/authService')>();
    return { ...actual, authApi: { ...actual.authApi, getMyBadge: vi.fn() } };
});

const FIRST = '1111111111111111111111111';
const NEXT = '2222222222222222222222222';

function answer(code: string) {
    return { code, expires_at: '2026-11-05T12:00:00+02:00' };
}

function draw(client = new QueryClient(), onClose = vi.fn(), photoSrc?: string) {
    const view = render(
        <QueryClientProvider client={client}>
            <MyBadge
                name="Шевчук Андрій Петрович"
                post="Зварник"
                photoSrc={photoSrc}
                onClose={onClose}
            />
        </QueryClientProvider>,
    );
    return { ...view, onClose, client };
}

const shown = () => screen.queryByTestId('qr')?.getAttribute('data-value') ?? null;

beforeEach(() => {
    vi.mocked(authApi.getMyBadge).mockReset();
});

afterEach(() => {
    vi.useRealTimers();
});

describe('MyBadge', () => {
    it('draws the card: photo, full name, post, the instruction, the brightness hint', async () => {
        vi.mocked(authApi.getMyBadge).mockResolvedValue(answer(FIRST));
        const { baseElement } = draw(undefined, undefined, '/photo.jpg');

        await waitFor(() => expect(shown()).toBe(FIRST));

        expect(screen.getByText('Шевчук Андрій Петрович')).toBeInTheDocument();
        expect(screen.getByText('Зварник')).toBeInTheDocument();
        expect(screen.getByText('Покажіть сканеру на столі')).toBeInTheDocument();
        expect(screen.getByText(/додайте яскравості екрана/)).toBeInTheDocument();
        expect(screen.getByText('Код живе 90 секунд і оновлюється сам.')).toBeInTheDocument();
        expect(baseElement.querySelector('img')).toHaveAttribute('src', '/photo.jpg');
        expect(screen.getByRole('timer')).toHaveAccessibleName('Код оновиться за 90 с');
    });

    it('draws the placeholder when there is no photo', async () => {
        vi.mocked(authApi.getMyBadge).mockResolvedValue(answer(FIRST));
        const { baseElement } = draw();

        await waitFor(() => expect(shown()).toBe(FIRST));

        expect(baseElement.querySelector('img')).toBeNull();
        expect(screen.getByText('ША')).toBeInTheDocument();
    });

    it('sits the symbol on a white token with its quiet zone, the full width less the gutters', async () => {
        vi.mocked(authApi.getMyBadge).mockResolvedValue(answer(FIRST));
        draw();

        await waitFor(() => expect(shown()).toBe(FIRST));

        const block = screen.getByTestId('badge-symbol');
        expect(block.className).toContain('bg-scan-ground');
        expect(block.className).toContain('w-[min(calc(100vw-32px),60dvh)]');
        expect(screen.getByTestId('qr')).toHaveAttribute('data-margin', '4');
    });

    it('never puts the code on screen as digits and no payroll number either', async () => {
        vi.mocked(authApi.getMyBadge).mockResolvedValue(answer(FIRST));
        const { baseElement } = draw();

        await waitFor(() => expect(shown()).toBe(FIRST));

        expect(baseElement.textContent).not.toContain(FIRST);
        expect(baseElement.textContent).not.toContain('Табельний');
    });

    it('changes the code at 90 s and not before', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: false });
        vi.mocked(authApi.getMyBadge)
            .mockResolvedValueOnce(answer(FIRST))
            .mockResolvedValueOnce(answer(NEXT));
        draw();
        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(shown()).toBe(FIRST);

        await act(async () => {
            await vi.advanceTimersByTimeAsync(BADGE_LIFETIME_MS - 1_000);
        });
        expect(shown()).toBe(FIRST);
        expect(authApi.getMyBadge).toHaveBeenCalledTimes(1);
        expect(screen.getByRole('timer')).toHaveAccessibleName('Код оновиться за 1 с');

        await act(async () => {
            await vi.advanceTimersByTimeAsync(1_000);
        });
        expect(authApi.getMyBadge).toHaveBeenCalledTimes(2);
        expect(shown()).toBe(NEXT);
        expect(screen.getByRole('timer')).toHaveAccessibleName('Код оновиться за 90 с');
    });

    it('says the offline sentence, draws no symbol and keeps no dead code on screen', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: false });
        vi.mocked(authApi.getMyBadge)
            .mockResolvedValueOnce(answer(FIRST))
            .mockRejectedValueOnce(new NetworkError("Помилка з'єднання з сервером."));
        draw();
        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(shown()).toBe(FIRST);

        await act(async () => {
            await vi.advanceTimersByTimeAsync(BADGE_LIFETIME_MS);
        });

        expect(screen.getByRole('alert')).toHaveTextContent(BADGE_OFFLINE);
        expect(shown()).toBeNull();
    });

    it("says the server's own sentence when it refuses, never the offline one", async () => {
        const detail = 'Код не створено: на сервері не відповідає сховище кодів.';
        vi.mocked(authApi.getMyBadge).mockRejectedValue(new ApiError(503, { detail }));
        draw();

        expect(await screen.findByRole('alert')).toHaveTextContent(detail);
        expect(shown()).toBeNull();
    });

    it('asks again from the error without closing the card', async () => {
        vi.mocked(authApi.getMyBadge)
            .mockRejectedValueOnce(new NetworkError('немає'))
            .mockResolvedValueOnce(answer(FIRST));
        const { onClose } = draw();

        fireEvent.click(await screen.findByRole('button', { name: 'Спробувати ще раз' }));

        await waitFor(() => expect(shown()).toBe(FIRST));
        expect(onClose).not.toHaveBeenCalled();
    });

    it('closes on «Назад» and on a tap on the card', async () => {
        vi.mocked(authApi.getMyBadge).mockResolvedValue(answer(FIRST));
        const { onClose } = draw();
        await waitFor(() => expect(shown()).toBe(FIRST));

        fireEvent.click(screen.getByRole('button', { name: 'Назад' }));
        expect(onClose).toHaveBeenCalledTimes(1);

        fireEvent.click(screen.getByTestId('badge-symbol'));
        expect(onClose).toHaveBeenCalledTimes(2);
    });

    it('drops the code from the cache with the view', async () => {
        vi.mocked(authApi.getMyBadge).mockResolvedValue(answer(FIRST));
        const { unmount, client } = draw();
        await waitFor(() => expect(shown()).toBe(FIRST));

        unmount();

        await waitFor(() => expect(client.getQueryData(authKeys.myBadge())).toBeUndefined());
    });
});
