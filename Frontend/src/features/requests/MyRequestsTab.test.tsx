import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import type { WorkerRequest } from '@/api/payments.schema';

import { MyRequestsTab } from './MyRequestsTab';

/**
 * «Мій профіль › Звернення» («ЗК-2», P-180 D2, D6, D8; amendment 1 D2a–D2c,
 * D6a). The words go first and the files follow one by one; a refusal is the
 * server's sentence and never reads as «надіслано» (invariant 29).
 */

vi.mock('@/api/authService', () => ({
    authApi: {
        getMyAppeals: vi.fn(),
        createRequest: vi.fn(),
        uploadRequestFile: vi.fn(),
    },
    myRequestFileUrl: (id: number) => `/api/v1/auth/profile/requests/files/${id}`,
}));

const READERS = {
    bug: ['Програміст'],
    pay: ['Бухгалтер', 'Директор'],
    other: ['Директор', 'HR-Менеджер'],
};

const row = (over: Partial<WorkerRequest> = {}): WorkerRequest => ({
    id: 41,
    worker_id: 7,
    worker_name: 'Вигаданий Тест',
    kind: 'bug',
    work_date: null,
    message: 'Після сканування екран показує «Зачекайте…», далі нічого.',
    status: 'open',
    created_at: '2026-12-05T14:02:00+02:00',
    resolved_at: null,
    resolution_comment: null,
    seen_at: null,
    files: [],
    ...over,
});

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <MyRequestsTab />
        </QueryClientProvider>,
    );
}

const photo = () => new File([new Uint8Array(2048)], 'screen.png', { type: 'image/png' });

describe('MyRequestsTab', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(authApi.getMyAppeals).mockResolvedValue({ requests: [], readers: READERS });
    });

    it('says nothing was sent yet and opens the form inside the tab', async () => {
        const user = userEvent.setup();
        renderTab();

        expect(
            await screen.findByText('Ви ще нічого не надсилали керівництву.'),
        ).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Написати керівництву' }));

        expect(screen.getByText('Нове звернення')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /До моїх звернень/ })).toBeInTheDocument();
        expect(screen.getByText('Прочитає: Програміст.')).toBeInTheDocument();
        expect(screen.getByText('Разом із повідомленням піде')).toBeInTheDocument();
    });

    it('keeps the press inactive with its reason until there is text, and names the addressee', async () => {
        const user = userEvent.setup();
        renderTab();
        await user.click(await screen.findByRole('button', { name: 'Написати керівництву' }));

        expect(screen.getByRole('button', { name: 'Надіслати програмісту' })).toBeDisabled();
        expect(
            screen.getByText('Напишіть текст - тоді звернення можна надіслати.'),
        ).toBeInTheDocument();

        await user.click(screen.getByRole('radio', { name: 'Інше' }));
        expect(screen.getByText('Прочитають: Директор, HR-Менеджер.')).toBeInTheDocument();
        expect(screen.queryByText('Разом із повідомленням піде')).toBeNull();
        await user.type(screen.getByLabelText('Текст звернення'), 'Прошу перенести зміну.');

        expect(screen.getByRole('button', { name: 'Надіслати керівництву' })).toBeEnabled();
        expect(screen.queryByText('Напишіть текст - тоді звернення можна надіслати.')).toBeNull();
    });

    it('sends the words first, then each file with its own line', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.createRequest).mockResolvedValue(row({ id: 77 }));
        vi.mocked(authApi.uploadRequestFile).mockResolvedValue({
            id: 9,
            kind: 'photo',
            content_type: 'image/webp',
            byte_count: 2048,
            filename: 'screen.webp',
        });
        const { container } = renderTab();
        await user.click(await screen.findByRole('button', { name: 'Написати керівництву' }));

        await user.type(screen.getByLabelText('Що сталося'), 'Екран не відповідає.');
        const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
        await user.upload(input, photo());
        expect(screen.getByText('Фото 1')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Надіслати програмісту' }));

        await waitFor(() => expect(authApi.createRequest).toHaveBeenCalledTimes(1));
        const sent = vi.mocked(authApi.createRequest).mock.calls[0]![0];
        expect(sent).toMatchObject({
            kind: 'bug',
            message: 'Екран не відповідає.',
            photos: 1,
            videos: 0,
        });
        // D10: what the report carries by itself — no name, no token.
        expect(Object.keys(sent.context ?? {}).sort()).toEqual([
            'browser',
            'online',
            'page',
            'screen',
            'version',
        ]);
        await waitFor(() => expect(authApi.uploadRequestFile).toHaveBeenCalledTimes(1));
        expect(vi.mocked(authApi.uploadRequestFile).mock.calls[0]![0]).toBe(77);
        expect(await screen.findByText('Текст і 1 фото надіслано.')).toBeInTheDocument();
        expect(screen.getByText('Фото 1 - надіслано')).toBeInTheDocument();
    });

    it('a refused file keeps the words, says why in the server sentence and offers another pick', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.createRequest).mockResolvedValue(row({ id: 78 }));
        vi.mocked(authApi.uploadRequestFile).mockRejectedValue(
            new ApiError(507, {
                detail: 'Сховище файлів заповнене - звернення надіслано без цього файлу, програміст уже знає',
            }),
        );
        const { container } = renderTab();
        await user.click(await screen.findByRole('button', { name: 'Написати керівництву' }));
        await user.type(screen.getByLabelText('Що сталося'), 'Екран не відповідає.');
        await user.upload(
            container.querySelector<HTMLInputElement>('input[type="file"]')!,
            photo(),
        );
        await user.click(screen.getByRole('button', { name: 'Надіслати програмісту' }));

        expect(
            await screen.findByText(
                'Сховище файлів заповнене - звернення надіслано без цього файлу, програміст уже знає',
            ),
        ).toBeInTheDocument();
        expect(screen.getByText('Фото 1 - не надіслано')).toBeInTheDocument();
        expect(screen.getByText(/^Текст надіслано о \d\d:\d\d\.$/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вибрати інший файл' })).toBeInTheDocument();
    });

    it('refuses a HEIC photo on the phone, before a byte is sent', async () => {
        const user = userEvent.setup({ applyAccept: false });
        const { container } = renderTab();
        await user.click(await screen.findByRole('button', { name: 'Написати керівництву' }));

        await user.upload(
            container.querySelector<HTMLInputElement>('input[type="file"]')!,
            new File([new Uint8Array(10)], 'IMG_0001.HEIC', { type: 'image/heic' }),
        );

        expect(screen.getByRole('alert')).toHaveTextContent(/Фото у форматі HEIC не приймається/);
        expect(screen.queryByText('Фото 1')).toBeNull();
    });

    it('a refused request keeps the text and says the server sentence', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.createRequest).mockRejectedValue(
            new ApiError(429, {
                detail: 'Сьогодні ви вже надіслали 5 звернень. Наступне можна надіслати завтра.',
            }),
        );
        renderTab();
        await user.click(await screen.findByRole('button', { name: 'Написати керівництву' }));
        await user.type(screen.getByLabelText('Що сталося'), 'Ще одне.');
        await user.click(screen.getByRole('button', { name: 'Надіслати програмісту' }));

        expect(
            await screen.findByText(
                'Сьогодні ви вже надіслали 5 звернень. Наступне можна надіслати завтра.',
            ),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Що сталося')).toHaveValue('Ще одне.');
        expect(authApi.uploadRequestFile).not.toHaveBeenCalled();
    });

    it('lists its own written requests with their states and opens the steps of one', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyAppeals).mockResolvedValue({
            readers: READERS,
            requests: [
                row({
                    id: 51,
                    kind: 'bug',
                    files: [
                        {
                            id: 1,
                            kind: 'photo',
                            content_type: 'image/webp',
                            byte_count: 2_500_000,
                            filename: 'a.webp',
                        },
                        {
                            id: 2,
                            kind: 'video',
                            content_type: 'video/mp4',
                            byte_count: 22_000_000,
                            filename: 'b.mp4',
                            duration_ms: 14_000,
                        },
                    ],
                }),
                row({
                    id: 52,
                    kind: 'pay',
                    message: 'За 28.11 записано 6 годин, а я працювала 8.',
                    seen_at: '2026-12-04T15:10:00+02:00',
                    status: 'resolved',
                    resolved_at: '2026-12-04T16:40:00+02:00',
                    resolution_comment: 'Виправлено на 8 годин, доплата в наступній виплаті.',
                }),
                row({ id: 53, kind: 'payout', message: null }),
            ],
        });
        renderTab();

        expect(await screen.findByText('Надіслано 05.12 о 14:02')).toBeInTheDocument();
        expect(screen.getByText('1 фото, 1 відео')).toBeInTheDocument();
        expect(screen.getByText('Відповідь 04.12 о 16:40')).toBeInTheDocument();
        // A payout ask is the pay tab's, not this list's.
        expect(screen.queryByText('Виплата')).toBeNull();

        await user.click(screen.getByRole('button', { name: /Питання про оплату/ }));

        expect(screen.getByText('Надіслано 05.12 о 14:02')).toBeInTheDocument();
        expect(screen.getByText('Прочитано 04.12 о 15:10')).toBeInTheDocument();
        expect(screen.getByText('Виконано')).toBeInTheDocument();
        expect(
            screen.getByText('Виправлено на 8 годин, доплата в наступній виплаті.'),
        ).toBeInTheDocument();
    });
});
