import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    assistantApi,
    type AssistantMessage,
    type AssistantPreset,
    type AssistantStatus,
} from '@/api/assistant.api';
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
import { PRICE_LATER } from './presets';
import { presetKey } from './usePresetChoice';

vi.mock('@/api/assistant.api', () => ({
    assistantApi: {
        status: vi.fn(),
        threads: vi.fn(),
        thread: vi.fn(),
        ask: vi.fn(),
        hide: vi.fn(),
    },
}));

const preset = (over: Partial<AssistantPreset>): AssistantPreset => ({
    id: 'everyday',
    name: 'Повсякденні задачі',
    model: 'Sonnet 5.5',
    answers: 0,
    median_usd: null,
    median_seconds: null,
    times: null,
    limit_seconds: 90,
    stopped: false,
    ...over,
});

/** As shipped («ПМ-3»): three presets, none answered yet. */
const PRESETS: AssistantPreset[] = [
    preset({}),
    preset({
        id: 'engineering',
        name: 'Інженерні рішення',
        model: 'Opus 5.5',
        limit_seconds: 180,
    }),
    preset({
        id: 'hardest',
        name: 'Найскладніші задачі',
        model: 'Fable 5.2',
        limit_seconds: 420,
    }),
];

const READY: AssistantStatus = {
    status: 'success',
    configured: true,
    can_manage: false,
    web_search: false,
    presets: PRESETS,
    default_preset: 'everyday',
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
    preset: null,
    preset_name: null,
    cost_usd: null,
    seconds: null,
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
            expect(assistantApi.ask).toHaveBeenCalledWith(
                'Скільки\nклею?',
                null,
                'panel',
                'everyday',
            ),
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
                'everyday',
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
                'everyday',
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
            expect(assistantApi.ask).toHaveBeenCalledWith(
                'Струм 21700?',
                null,
                'web',
                'everyday',
            ),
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

    describe('the three presets («ПМ-3» A1-A3, A8)', () => {
        const answered = (over: Partial<AssistantMessage>) => {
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
                    message({ id: 2, text: 'Нічого.', ...over }),
                ],
            });
        };

        beforeEach(() => {
            window.localStorage.clear();
        });

        it('draws the three presets and no model or level picker', async () => {
            renderScreen();
            const group = await screen.findByRole('group', { name: 'Набір' });
            const radios = screen.getAllByRole('radio');
            expect(radios).toHaveLength(3);
            expect(group).toHaveTextContent('Повсякденні задачі');
            expect(group).toHaveTextContent('Інженерні рішення');
            expect(group).toHaveTextContent('Найскладніші задачі');
            expect(screen.getByRole('radio', { name: /Повсякденні задачі/ })).toBeChecked();
            expect(screen.queryByLabelText('Модель')).toBeNull();
            expect(screen.queryByLabelText('Рівень роздумів')).toBeNull();
        });

        it('says the price comes after three answers, and the time by the preset limit', async () => {
            renderScreen();
            await screen.findByRole('group', { name: 'Набір' });
            expect(screen.getAllByText(PRICE_LATER)).toHaveLength(3);
            expect(screen.getByText('до 1 хв 30 с')).toBeInTheDocument();
            expect(screen.getByText('до 3 хв')).toBeInTheDocument();
            expect(screen.getByText('до 7 хв')).toBeInTheDocument();
        });

        it('from the third answer says the usual price, how many times dearer and the usual time', async () => {
            vi.mocked(assistantApi.status).mockResolvedValue({
                ...READY,
                presets: [
                    preset({ answers: 12, median_usd: 0.023, median_seconds: 6 }),
                    preset({
                        id: 'engineering',
                        name: 'Інженерні рішення',
                        answers: 4,
                        median_usd: 0.21,
                        median_seconds: 94,
                        times: 9,
                        limit_seconds: 180,
                    }),
                    preset({
                        id: 'hardest',
                        name: 'Найскладніші задачі',
                        answers: 2,
                        limit_seconds: 420,
                    }),
                ],
            });
            renderScreen();
            await screen.findByRole('group', { name: 'Набір' });
            expect(screen.getByText('≈ $0,02 за відповідь')).toBeInTheDocument();
            expect(screen.getByText('кілька секунд')).toBeInTheDocument();
            expect(screen.getByText('≈ $0,21 за відповідь, у 9 разів дорожче')).toBeInTheDocument();
            expect(screen.getByText('зазвичай 1 хв 34 с')).toBeInTheDocument();
            // Two answers are not enough for a price.
            expect(screen.getAllByText(PRICE_LATER)).toHaveLength(1);
            expect(screen.getByText('до 7 хв')).toBeInTheDocument();
        });

        it('sends the chosen preset and keeps it per person', async () => {
            answered({});
            const user = userEvent.setup();
            const first = renderScreen(7);
            await user.click(await screen.findByRole('radio', { name: /Інженерні рішення/ }));
            expect(window.localStorage.getItem(presetKey('7'))).toBe('engineering');
            await user.type(screen.getByLabelText('Питання асистенту'), 'Що нового?{Enter}');
            await waitFor(() =>
                expect(assistantApi.ask).toHaveBeenCalledWith(
                    'Що нового?',
                    null,
                    'panel',
                    'engineering',
                ),
            );
            first.unmount();

            renderScreen(8);
            expect(await screen.findByRole('radio', { name: /Повсякденні задачі/ })).toBeChecked();
        });

        it('a stopped preset says why, cannot be chosen, and a remembered one falls back', async () => {
            vi.mocked(assistantApi.status).mockResolvedValue({
                ...READY,
                presets: [
                    PRESETS[0] as AssistantPreset,
                    preset({
                        id: 'engineering',
                        name: 'Інженерні рішення',
                        limit_seconds: 180,
                        stopped: true,
                    }),
                    preset({
                        id: 'hardest',
                        name: 'Найскладніші задачі',
                        model: null,
                        limit_seconds: 420,
                        stopped: true,
                    }),
                ],
            });
            window.localStorage.setItem(presetKey('7'), 'engineering');
            renderScreen(7);
            const engineering = await screen.findByRole('radio', { name: /Інженерні рішення/ });
            expect(engineering).toBeDisabled();
            expect(screen.getByRole('radio', { name: /Повсякденні задачі/ })).toBeChecked();
            expect(
                screen.getByText('Зупинено до 1 числа: гроші місяця витрачено'),
            ).toBeInTheDocument();
            expect(screen.getByText(/Модель не вибрано/)).toBeInTheDocument();
        });

        it('under an answer says the preset, the wait and the price', async () => {
            answered({
                preset: 'engineering',
                preset_name: 'Інженерні рішення',
                seconds: 94,
                cost_usd: 0.2104,
            });
            const user = userEvent.setup();
            renderScreen();
            await user.type(await screen.findByLabelText('Питання асистенту'), 'Що нового?{Enter}');
            expect(
                await screen.findByText('Інженерні рішення · 1 хв 34 с · $0,21'),
            ).toBeInTheDocument();
        });

        it('a price under a cent is said as such', async () => {
            answered({
                preset: 'everyday',
                preset_name: 'Повсякденні задачі',
                seconds: 4,
                cost_usd: 0.004,
            });
            const user = userEvent.setup();
            renderScreen();
            await user.type(await screen.findByLabelText('Питання асистенту'), 'Що нового?{Enter}');
            expect(
                await screen.findByText('Повсякденні задачі · 4 с · менше $0,01'),
            ).toBeInTheDocument();
        });

        it('an answer made before the presets keeps its pair line', async () => {
            answered({ made_with: 'Sonnet 5.5 · середній' });
            const user = userEvent.setup();
            renderScreen();
            await user.type(await screen.findByLabelText('Питання асистенту'), 'Що нового?{Enter}');
            expect(await screen.findByText('Sonnet 5.5 · середній')).toBeInTheDocument();
        });

        it('while an answer is made, says how long its preset usually takes', async () => {
            vi.mocked(assistantApi.ask).mockResolvedValue({
                status: 'success',
                thread_id: 7,
                question: message({ id: 1, role: 'user', text: 'Що нового?' }),
                answer: message({ id: 2, status: 'pending', preset: 'hardest' }),
            });
            vi.mocked(assistantApi.thread).mockResolvedValue({
                id: 7,
                title: 'Що нового?',
                updated_at: '2026-12-11T10:00:00+02:00',
                messages: [
                    message({ id: 1, role: 'user', text: 'Що нового?' }),
                    message({ id: 2, status: 'pending', preset: 'hardest' }),
                ],
            });
            const user = userEvent.setup();
            renderScreen();
            await user.type(await screen.findByLabelText('Питання асистенту'), 'Що нового?{Enter}');
            expect(await screen.findByText('Може тривати до 7 хв.')).toBeInTheDocument();
        });
    });
});
