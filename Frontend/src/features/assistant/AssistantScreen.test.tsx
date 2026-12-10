import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { assistantApi, type AssistantMessage } from '@/api/assistant.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import AssistantScreen, { COMPOSER_NOTE, EMPTY, NO_KEY, UNAVAILABLE } from './AssistantScreen';

vi.mock('@/api/assistant.api', () => ({
    assistantApi: {
        status: vi.fn(),
        threads: vi.fn(),
        thread: vi.fn(),
        ask: vi.fn(),
        hide: vi.fn(),
    },
}));

const READY = { status: 'success', configured: true, can_manage: false };

const message = (over: Partial<AssistantMessage>): AssistantMessage => ({
    id: 1,
    role: 'assistant',
    status: 'done',
    text: null,
    reading: null,
    error_code: null,
    created_at: '2026-12-10T10:00:00+02:00',
    ...over,
});

function renderScreen() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter>
                <ToastProvider>
                    <ConfirmProvider>
                        <AssistantScreen />
                    </ConfirmProvider>
                </ToastProvider>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe('AssistantScreen («ПМ-1a» D10)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(assistantApi.status).mockResolvedValue(READY);
        vi.mocked(assistantApi.threads).mockResolvedValue([]);
    });

    it('starts empty, with the invitation and the note under the composer', async () => {
        renderScreen();
        expect(await screen.findByText(EMPTY)).toBeInTheDocument();
        expect(screen.getByText(COMPOSER_NOTE)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Запитати' })).toBeDisabled();
        expect(screen.getByRole('button', { name: /Нова розмова/ })).toBeInTheDocument();
    });

    it('says why it is silent when there is no key', async () => {
        vi.mocked(assistantApi.status).mockResolvedValue({
            status: 'success',
            configured: false,
            can_manage: true,
        });
        renderScreen();
        expect(await screen.findByText(NO_KEY)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Запитати' })).not.toBeInTheDocument();
    });

    it('sends on Enter, keeps Shift+Enter as a new line, and shows what is being read', async () => {
        vi.mocked(assistantApi.ask).mockResolvedValue({
            status: 'success',
            thread_id: 7,
            question: message({ id: 1, role: 'user', text: 'Скільки клею?' }),
            answer: message({ id: 2, status: 'pending' }),
        });
        vi.mocked(assistantApi.thread).mockResolvedValue({
            id: 7,
            title: 'Скільки клею?',
            updated_at: '2026-12-10T10:00:00+02:00',
            messages: [
                message({ id: 1, role: 'user', text: 'Скільки клею?' }),
                message({ id: 2, status: 'pending', reading: 'Читаю залишки складу…' }),
            ],
        });
        const user = userEvent.setup();
        renderScreen();
        const field = await screen.findByLabelText('Питання асистенту');
        await user.type(field, 'Скільки{Shift>}{Enter}{/Shift}клею?');
        expect(field).toHaveValue('Скільки\nклею?');
        expect(assistantApi.ask).not.toHaveBeenCalled();
        await user.type(field, '{Enter}');
        await waitFor(() => expect(assistantApi.ask).toHaveBeenCalledWith('Скільки\nклею?', null));
        expect(await screen.findByText('Читаю залишки складу…')).toBeInTheDocument();
        expect(field).toHaveValue('');
    });

    it('a refused question stays in the field and the server sentence is said', async () => {
        vi.mocked(assistantApi.ask).mockRejectedValue(
            new Error('Ліміт запитів на сьогодні вичерпано — спробуйте завтра.'),
        );
        const user = userEvent.setup();
        renderScreen();
        const field = await screen.findByLabelText('Питання асистенту');
        await user.type(field, 'Що нового?{Enter}');
        expect(
            await screen.findByText('Ліміт запитів на сьогодні вичерпано — спробуйте завтра.'),
        ).toBeInTheDocument();
        expect(field).toHaveValue('Що нового?');
    });

    it('draws a failed answer as its sentence and a done one as safe text with a button', async () => {
        vi.mocked(assistantApi.threads).mockResolvedValue([
            { id: 3, title: 'Залишки', updated_at: '2026-12-10T10:00:00+02:00', pending: false },
        ]);
        vi.mocked(assistantApi.thread).mockResolvedValue({
            id: 3,
            title: 'Залишки',
            updated_at: '2026-12-10T10:00:00+02:00',
            messages: [
                message({ id: 1, role: 'user', text: 'Де залишки?' }),
                message({
                    id: 2,
                    text: '<b>Склад</b> — **Залишки**.\nВідкрити: warehouse/stock',
                }),
                message({ id: 3, role: 'user', text: 'А ще?' }),
                message({ id: 4, status: 'failed', error_code: 'unavailable' }),
            ],
        });
        const user = userEvent.setup();
        renderScreen();
        await user.click(await screen.findByRole('button', { name: 'Залишки' }));
        expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();
        expect(screen.getByText(/<b>Склад<\/b>/)).toBeInTheDocument();
        expect(screen.getByText('Залишки', { selector: 'strong' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Відкрити: Склад › Залишки' })).toHaveAttribute(
            'href',
            '/panel/warehouse/stock',
        );
    });
});
