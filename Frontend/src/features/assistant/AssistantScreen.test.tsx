import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { assistantApi, type AssistantMessage, type AssistantStatus } from '@/api/assistant.api';
import { foremanKeys } from '@/api/queryKeys';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import AssistantScreen, {
    COMPOSER_NOTE,
    EMPTY,
    NO_KEY,
    UNAVAILABLE,
    WEB_OFF,
    WEB_SEES_NO_PANEL,
} from './AssistantScreen';
import { WEB_HINT } from './ClarifyForm';
import { PICK_HINT, pickKey } from './useAssistantPick';

vi.mock('@/api/assistant.api', () => ({
    assistantApi: {
        status: vi.fn(),
        threads: vi.fn(),
        thread: vi.fn(),
        ask: vi.fn(),
        hide: vi.fn(),
    },
}));

const MEDIUM = { id: 'medium', name: 'Середній' };
const HIGH = { id: 'high', name: 'Високий' };
const MAX = { id: 'max', name: 'Максимальний' };

/** Shipped: today's one model at «Середній», one choice in all. */
const ONE_CHOICE: AssistantStatus['choices'] = {
    models: [{ id: 'claude-sonnet-5-5', name: 'Sonnet 5.5', levels: [MEDIUM] }],
    default: { model: 'claude-sonnet-5-5', effort: 'medium' },
};

const SEVERAL: AssistantStatus['choices'] = {
    models: [
        { id: 'claude-sonnet-5-5', name: 'Sonnet 5.5', levels: [MEDIUM, HIGH] },
        { id: 'claude-fable-5-2', name: 'Fable 5.2', levels: [MEDIUM, HIGH, MAX] },
    ],
    default: { model: 'claude-sonnet-5-5', effort: 'medium' },
};

const READY: AssistantStatus = {
    status: 'success',
    configured: true,
    can_manage: false,
    web_search: false,
    choices: ONE_CHOICE,
};
const SEARCHING = { ...READY, web_search: true };

const message = (over: Partial<AssistantMessage>): AssistantMessage => ({
    id: 1,
    role: 'assistant',
    status: 'done',
    text: null,
    reading: null,
    error_code: null,
    source: null,
    sources: null,
    web_searches: 0,
    made_with: null,
    created_at: '2026-12-10T10:00:00+02:00',
    ...over,
});

function renderScreen(workerPk?: number) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    if (workerPk !== undefined) {
        queryClient.setQueryData(foremanKeys.session(), { status: 'success', worker_pk: workerPk });
    }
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
            ...READY,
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
        await waitFor(() =>
            expect(assistantApi.ask).toHaveBeenCalledWith('Скільки\nклею?', null, 'panel'),
        );
        expect(await screen.findByText('Читаю залишки складу…')).toBeInTheDocument();
        expect(field).toHaveValue('');
    });

    it('a refused question stays in the field and the server sentence is said', async () => {
        vi.mocked(assistantApi.ask).mockRejectedValue(
            new Error('Ліміт запитів на сьогодні вичерпано. Спробуйте завтра.'),
        );
        const user = userEvent.setup();
        renderScreen();
        const field = await screen.findByLabelText('Питання асистенту');
        await user.type(field, 'Що нового?{Enter}');
        expect(
            await screen.findByText('Ліміт запитів на сьогодні вичерпано. Спробуйте завтра.'),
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
    const CLARIFYING = [
        'Уточню два моменти.',
        'Питання: Який струм розряду?',
        'Варіанти: 10 А | 20 А | 30 А',
        'Питання: Яка температура в цеху?',
        'Варіанти: до 25 °C | до 40 °C',
    ].join('\n');

    function openClarifying(extra: Partial<AssistantMessage> = {}) {
        vi.mocked(assistantApi.threads).mockResolvedValue([
            {
                id: 5,
                title: 'Збірка 6S3P',
                updated_at: '2026-12-11T10:00:00+02:00',
                pending: false,
            },
        ]);
        vi.mocked(assistantApi.thread).mockResolvedValue({
            id: 5,
            title: 'Збірка 6S3P',
            updated_at: '2026-12-11T10:00:00+02:00',
            messages: [
                message({ id: 1, role: 'user', text: 'Зберіть мені 6S3P', source: 'panel' }),
                message({ id: 2, text: CLARIFYING, ...extra }),
            ],
        });
    }

    it('the last answer asks one question at a time and sends the round to its thread', async () => {
        openClarifying();
        vi.mocked(assistantApi.ask).mockResolvedValue({
            status: 'success',
            thread_id: 5,
            question: message({ id: 3, role: 'user', text: 'x' }),
            answer: message({ id: 4, status: 'pending' }),
        });
        const user = userEvent.setup();
        renderScreen();
        await user.click(await screen.findByRole('button', { name: 'Збірка 6S3P' }));
        expect(await screen.findByText('Питання 1 з 2')).toBeInTheDocument();
        expect(screen.queryByText('Яка температура в цеху?')).toBeNull();
        await user.click(screen.getByRole('button', { name: '20 А' }));
        expect(screen.getByText('Питання 2 з 2')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Пропустити' }));
        expect(assistantApi.ask).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Отримати відповідь' }));
        await waitFor(() =>
            expect(assistantApi.ask).toHaveBeenCalledWith(
                [
                    'Відповіді на уточнення:',
                    '1. Який струм розряду? 20 А',
                    '2. Яка температура в цеху? не важливо',
                ].join('\n'),
                5,
                'panel',
            ),
        );
    });

    it('a refused round keeps the answers and the place, and says the sentence', async () => {
        openClarifying();
        vi.mocked(assistantApi.ask).mockRejectedValue(new Error('Ліміт запитів вичерпано.'));
        const user = userEvent.setup();
        renderScreen();
        await user.click(await screen.findByRole('button', { name: 'Збірка 6S3P' }));
        await user.click(await screen.findByRole('button', { name: '20 А' }));
        await user.click(screen.getByRole('button', { name: 'Досить питань, відповідайте' }));
        await waitFor(() =>
            expect(assistantApi.ask).toHaveBeenCalledWith(
                [
                    'Відповіді на уточнення:',
                    '1. Який струм розряду? 20 А',
                    '2. Яка температура в цеху? не важливо',
                ].join('\n'),
                5,
                'panel',
            ),
        );
        expect(await screen.findByText('Ліміт запитів вичерпано.')).toBeInTheDocument();
        expect(screen.getByText('Питання 2 з 2')).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Змінити відповідь на питання 1' }),
        ).toBeEnabled();
        await user.click(screen.getByRole('button', { name: 'Пропустити' }));
        await user.click(screen.getByRole('button', { name: 'Отримати відповідь' }));
        await waitFor(() => expect(assistantApi.ask).toHaveBeenCalledTimes(2));
    });

    it("an earlier answer's questions stay plain text, not a step", async () => {
        vi.mocked(assistantApi.threads).mockResolvedValue([
            { id: 6, title: 'Стара', updated_at: '2026-12-11T10:00:00+02:00', pending: false },
        ]);
        vi.mocked(assistantApi.thread).mockResolvedValue({
            id: 6,
            title: 'Стара',
            updated_at: '2026-12-11T10:00:00+02:00',
            messages: [
                message({ id: 1, role: 'user', text: 'Зберіть 6S3P' }),
                message({ id: 2, text: CLARIFYING }),
                message({ id: 3, role: 'user', text: 'Відповідайте без уточнень.' }),
                message({ id: 4, text: 'Ось збірка.' }),
            ],
        });
        const user = userEvent.setup();
        renderScreen();
        await user.click(await screen.findByRole('button', { name: 'Стара' }));
        expect(await screen.findByText('Ось збірка.')).toBeInTheDocument();
        expect(screen.getByText('Який струм розряду?')).toBeInTheDocument();
        expect(screen.getByText('Яка температура в цеху?')).toBeInTheDocument();
        expect(screen.getByText('Варіанти: 10 А | 20 А | 30 А')).toBeInTheDocument();
        expect(screen.queryByText(/Питання 1 з/)).toBeNull();
        expect(screen.queryByRole('button', { name: '20 А' })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Уточнити вручну' })).toBeNull();
    });

    it('offers «Де шукати» only while the search is on, and sends the pick', async () => {
        vi.mocked(assistantApi.status).mockResolvedValue(SEARCHING);
        vi.mocked(assistantApi.ask).mockResolvedValue({
            status: 'success',
            thread_id: 8,
            question: message({ id: 1, role: 'user', text: 'Струм 21700?' }),
            answer: message({ id: 2, status: 'pending' }),
        });
        vi.mocked(assistantApi.thread).mockResolvedValue({
            id: 8,
            title: 'Струм 21700?',
            updated_at: '2026-12-11T10:00:00+02:00',
            messages: [message({ id: 1, role: 'user', text: 'Струм 21700?' })],
        });
        const user = userEvent.setup();
        renderScreen();
        const web = await screen.findByRole('button', { name: 'В інтернеті' });
        expect(screen.queryByText(WEB_HINT)).toBeNull();
        await user.click(web);
        expect(screen.getByText(WEB_HINT)).toBeInTheDocument();
        // A new conversation holds no panel answer to warn about.
        expect(screen.queryByText(WEB_SEES_NO_PANEL)).toBeNull();
        await user.type(screen.getByLabelText('Питання асистенту'), 'Струм 21700?{Enter}');
        await waitFor(() =>
            expect(assistantApi.ask).toHaveBeenCalledWith('Струм 21700?', null, 'web'),
        );
    });

    it('says a web search does not see the panel answers only in a mixed thread', async () => {
        vi.mocked(assistantApi.status).mockResolvedValue(SEARCHING);
        vi.mocked(assistantApi.threads).mockResolvedValue([
            { id: 10, title: 'Змішана', updated_at: '2026-12-11T10:00:00+02:00', pending: false },
            { id: 11, title: 'Інтернет', updated_at: '2026-12-11T10:00:00+02:00', pending: false },
        ]);
        vi.mocked(assistantApi.thread).mockImplementation((id: number) =>
            Promise.resolve(
                id === 10
                    ? {
                          id: 10,
                          title: 'Змішана',
                          updated_at: '2026-12-11T10:00:00+02:00',
                          messages: [
                              message({ id: 1, role: 'user', text: 'Скільки клею?' }),
                              message({ id: 2, text: 'На складі 12 кг.' }),
                          ],
                      }
                    : {
                          id: 11,
                          title: 'Інтернет',
                          updated_at: '2026-12-11T10:00:00+02:00',
                          messages: [
                              message({ id: 3, role: 'user', text: 'Струм?', source: 'web' }),
                              message({ id: 4, text: 'До 15 А.' }),
                          ],
                      },
            ),
        );
        const user = userEvent.setup();
        renderScreen();

        await user.click(await screen.findByRole('button', { name: 'Змішана' }));
        expect(await screen.findByText('На складі 12 кг.')).toBeInTheDocument();
        expect(screen.queryByText(WEB_SEES_NO_PANEL)).toBeNull();
        await user.click(screen.getByRole('button', { name: 'В інтернеті' }));
        expect(screen.getByText(WEB_SEES_NO_PANEL)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'У панелі' }));
        expect(screen.queryByText(WEB_SEES_NO_PANEL)).toBeNull();

        await user.click(screen.getByRole('button', { name: 'В інтернеті' }));
        await user.click(screen.getByRole('button', { name: 'Інтернет' }));
        expect(await screen.findByText('До 15 А.')).toBeInTheDocument();
        expect(screen.getByText(WEB_HINT)).toBeInTheDocument();
        expect(screen.queryByText(WEB_SEES_NO_PANEL)).toBeNull();
    });

    it('hides «Де шукати» while the search is off', async () => {
        renderScreen();
        expect(await screen.findByText(EMPTY)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'В інтернеті' })).toBeNull();
    });

    it('lists the cited pages as outside links, drops a non-http one, says web_off', async () => {
        vi.mocked(assistantApi.threads).mockResolvedValue([
            { id: 9, title: 'Даташит', updated_at: '2026-12-11T10:00:00+02:00', pending: false },
        ]);
        vi.mocked(assistantApi.thread).mockResolvedValue({
            id: 9,
            title: 'Даташит',
            updated_at: '2026-12-11T10:00:00+02:00',
            messages: [
                message({ id: 1, role: 'user', text: 'Струм?', source: 'web' }),
                message({
                    id: 2,
                    text: 'До 15 А.',
                    web_searches: 1,
                    sources: [
                        { title: 'Datasheet TPM2B', url: 'https://maker.example/ds.pdf' },
                        { title: 'Script', url: 'javascript:alert(1)' },
                    ],
                }),
                message({ id: 3, role: 'user', text: 'А температура?', source: 'web' }),
                message({ id: 4, status: 'failed', error_code: 'web_off' }),
            ],
        });
        const user = userEvent.setup();
        renderScreen();
        await user.click(await screen.findByRole('button', { name: 'Даташит' }));
        expect(await screen.findByText('Джерела з інтернету')).toBeInTheDocument();
        const link = screen.getByRole('link', { name: 'Datasheet TPM2B' });
        expect(link).toHaveAttribute('href', 'https://maker.example/ds.pdf');
        expect(link).toHaveAttribute('target', '_blank');
        expect(link).toHaveAttribute('rel', 'noopener noreferrer');
        expect(screen.getByText('maker.example')).toBeInTheDocument();
        expect(screen.queryByRole('link', { name: 'Script' })).toBeNull();
        expect(screen.getByText(WEB_OFF)).toBeInTheDocument();
    });

    describe('«Модель» and «Рівень роздумів» («ПМ-2e» D2)', () => {
        const answered = (madeWith: string | null) => {
            vi.mocked(assistantApi.ask).mockResolvedValue({
                status: 'success',
                thread_id: 7,
                question: message({ id: 1, role: 'user', text: 'Що нового?' }),
                answer: message({ id: 2, status: 'pending' }),
            });
            vi.mocked(assistantApi.thread).mockResolvedValue({
                id: 7,
                title: 'Що нового?',
                updated_at: '2026-12-11T10:00:00+02:00',
                messages: [
                    message({ id: 1, role: 'user', text: 'Що нового?' }),
                    message({ id: 2, text: 'Нічого.', made_with: madeWith }),
                ],
            });
        };

        beforeEach(() => {
            window.localStorage.clear();
        });

        it('draws no picker with one choice and sends the question without a pick', async () => {
            answered(null);
            const user = userEvent.setup();
            renderScreen();
            const field = await screen.findByLabelText('Питання асистенту');
            expect(screen.queryByLabelText('Модель')).toBeNull();
            expect(screen.queryByLabelText('Рівень роздумів')).toBeNull();
            expect(screen.queryByText(PICK_HINT)).toBeNull();
            await user.type(field, 'Що нового?{Enter}');
            await waitFor(() =>
                expect(assistantApi.ask).toHaveBeenCalledWith('Що нового?', null, 'panel'),
            );
            expect(await screen.findByText('Нічого.')).toBeInTheDocument();
        });

        it('draws both pickers with several choices, levels follow the model, the pick is sent', async () => {
            vi.mocked(assistantApi.status).mockResolvedValue({ ...READY, choices: SEVERAL });
            answered('Fable 5.2 · максимальний');
            const user = userEvent.setup();
            renderScreen();
            const model = await screen.findByLabelText('Модель');
            const level = screen.getByLabelText('Рівень роздумів');
            expect(screen.getByText(PICK_HINT)).toBeInTheDocument();
            expect(model).toHaveValue('claude-sonnet-5-5');
            expect(level).toHaveValue('medium');
            expect(screen.queryByRole('option', { name: 'Максимальний' })).toBeNull();

            await user.selectOptions(model, 'claude-fable-5-2');
            expect(screen.getByRole('option', { name: 'Максимальний' })).toBeInTheDocument();
            await user.selectOptions(level, 'max');
            await user.type(screen.getByLabelText('Питання асистенту'), 'Що нового?{Enter}');
            await waitFor(() =>
                expect(assistantApi.ask).toHaveBeenCalledWith('Що нового?', null, 'panel', {
                    model: 'claude-fable-5-2',
                    effort: 'max',
                }),
            );
            // The answer says the pair it was made with, under its text.
            expect(await screen.findByText('Fable 5.2 · максимальний')).toBeInTheDocument();
        });

        it('a level the next model lacks falls back to the default', async () => {
            vi.mocked(assistantApi.status).mockResolvedValue({ ...READY, choices: SEVERAL });
            const user = userEvent.setup();
            renderScreen();
            await user.selectOptions(await screen.findByLabelText('Модель'), 'claude-fable-5-2');
            await user.selectOptions(screen.getByLabelText('Рівень роздумів'), 'max');
            await user.selectOptions(screen.getByLabelText('Модель'), 'claude-sonnet-5-5');
            expect(screen.getByLabelText('Рівень роздумів')).toHaveValue('medium');
        });

        it('keeps the pick per person and drops one the card no longer allows', async () => {
            vi.mocked(assistantApi.status).mockResolvedValue({ ...READY, choices: SEVERAL });
            window.localStorage.setItem(
                pickKey('7'),
                JSON.stringify({ model: 'claude-fable-5-2', effort: 'high' }),
            );
            window.localStorage.setItem(
                pickKey('8'),
                JSON.stringify({ model: 'claude-opus-5-5', effort: 'xhigh' }),
            );
            const user = userEvent.setup();
            const first = renderScreen(7);
            expect(await screen.findByLabelText('Модель')).toHaveValue('claude-fable-5-2');
            expect(screen.getByLabelText('Рівень роздумів')).toHaveValue('high');
            await user.selectOptions(screen.getByLabelText('Рівень роздумів'), 'max');
            expect(JSON.parse(window.localStorage.getItem(pickKey('7')) ?? '{}')).toEqual({
                model: 'claude-fable-5-2',
                effort: 'max',
            });
            first.unmount();

            renderScreen(8);
            expect(await screen.findByLabelText('Модель')).toHaveValue('claude-sonnet-5-5');
            expect(screen.getByLabelText('Рівень роздумів')).toHaveValue('medium');
        });

        it('an older answer shows no pair line', async () => {
            answered(null);
            const user = userEvent.setup();
            renderScreen();
            await user.type(await screen.findByLabelText('Питання асистенту'), 'Що нового?{Enter}');
            expect(await screen.findByText('Нічого.')).toBeInTheDocument();
            expect(screen.queryByText(/ · /)).toBeNull();
        });
    });
});
