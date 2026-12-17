import { StrictMode, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { assistantApi, type AssistantMessage } from '@/api/assistant.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import AssistantScreen, { EMPTY } from './AssistantScreen';
import {
    HandedQuestionContext,
    QUESTION_LIMIT,
    withHanded,
    type HandedQuestion,
} from './useHandedQuestion';

vi.mock('@/api/assistant.api', () => ({
    assistantApi: {
        status: vi.fn(),
        threads: vi.fn(),
        thread: vi.fn(),
        ask: vi.fn(),
        hide: vi.fn(),
    },
}));

// «ПМ-3»: the status carries the presets; one is enough here.
const READY = {
    status: 'success',
    configured: true,
    can_manage: false,
    web_search: false,
    presets: [
        {
            id: 'everyday',
            name: 'Повсякденні задачі',
            model: 'Sonnet 5.5',
            answers: 0,
            median_usd: null,
            median_seconds: null,
            times: null,
            limit_seconds: 90,
            stopped: false,
        },
    ],
    default_preset: 'everyday',
};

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
    created_at: '2026-12-11T10:00:00+02:00',
    ...over,
});

/**
 * The panel's side of the hand-over, as `PanelApp` holds it: a slot in state,
 * emptied by `take`. «open-with» is the search's row pressed from another
 * section (the screen mounts with the question waiting), «hand» is the row
 * pressed while «Асистент» is already open.
 */
function Panel() {
    const [handed, setHanded] = useState<HandedQuestion | null>(null);
    const [shown, setShown] = useState(false);
    return (
        <HandedQuestionContext.Provider value={{ handed, take: () => setHanded(null) }}>
            <button
                type="button"
                onClick={() => {
                    setHanded({ text: 'як закрити зміну' });
                    setShown(true);
                }}
            >
                open-with
            </button>
            <button type="button" onClick={() => setHanded({ text: 'скільки зробили вчора' })}>
                hand
            </button>
            <button type="button" onClick={() => setShown((now) => !now)}>
                toggle
            </button>
            <p>slot:{handed === null ? 'empty' : handed.text}</p>
            {shown && <AssistantScreen />}
        </HandedQuestionContext.Provider>
    );
}

function renderPanel({ strict = false } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const tree = (
        <QueryClientProvider client={queryClient}>
            <MemoryRouter>
                <ToastProvider>
                    <ConfirmProvider>
                        <Panel />
                    </ConfirmProvider>
                </ToastProvider>
            </MemoryRouter>
        </QueryClientProvider>
    );
    return render(strict ? <StrictMode>{tree}</StrictMode> : tree);
}

const field = () => screen.findByLabelText<HTMLTextAreaElement>('Питання асистенту');

/** The field holds the focus and the caret stands at the end of its text. */
async function expectCaretAtEnd(area: HTMLTextAreaElement) {
    await waitFor(() => expect(area).toHaveFocus());
    expect(area.selectionStart).toBe(area.value.length);
    expect(area.selectionEnd).toBe(area.value.length);
}

describe('useHandedQuestion («ПМ-2f», plan P-199 D4)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(assistantApi.status).mockResolvedValue(READY);
        vi.mocked(assistantApi.threads).mockResolvedValue([]);
    });

    it('opens on a new conversation with the question in the field, focused, and sends nothing', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(screen.getByRole('button', { name: 'open-with' }));

        const area = await field();
        expect(area).toHaveValue('як закрити зміну');
        await expectCaretAtEnd(area);
        expect(await screen.findByText(EMPTY)).toBeInTheDocument();
        expect(screen.getByText('slot:empty')).toBeInTheDocument();
        expect(assistantApi.ask).not.toHaveBeenCalled();
        expect(assistantApi.thread).not.toHaveBeenCalled();
    });

    it('is taken once: the screen mounted again shows an empty field', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(screen.getByRole('button', { name: 'open-with' }));
        expect(await field()).toHaveValue('як закрити зміну');

        await user.click(screen.getByRole('button', { name: 'toggle' }));
        expect(screen.queryByLabelText('Питання асистенту')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'toggle' }));

        expect(await field()).toHaveValue('');
        expect(assistantApi.ask).not.toHaveBeenCalled();
    });

    it('keeps an open conversation and the words in its field, and adds the question after an empty line', async () => {
        vi.mocked(assistantApi.threads).mockResolvedValue([
            { id: 5, title: 'Залишки', updated_at: '2026-12-11T10:00:00+02:00', pending: false },
        ]);
        vi.mocked(assistantApi.thread).mockResolvedValue({
            id: 5,
            title: 'Залишки',
            updated_at: '2026-12-11T10:00:00+02:00',
            messages: [
                message({ id: 1, role: 'user', text: 'Де залишки?' }),
                message({ id: 2, text: 'На складі.' }),
            ],
        });
        const user = userEvent.setup();
        renderPanel();
        await user.click(screen.getByRole('button', { name: 'toggle' }));
        await user.click(await screen.findByRole('button', { name: 'Залишки' }));
        expect(await screen.findByText('На складі.')).toBeInTheDocument();
        const area = await field();
        await user.type(area, 'А клей?');

        await user.click(screen.getByRole('button', { name: 'hand' }));

        await waitFor(() => expect(area).toHaveValue('А клей?\n\nскільки зробили вчора'));
        await expectCaretAtEnd(area);
        expect(screen.getByText('На складі.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Залишки' })).toHaveAttribute(
            'aria-current',
            'true',
        );
        expect(screen.getByText('slot:empty')).toBeInTheDocument();
        expect(assistantApi.ask).not.toHaveBeenCalled();
    });

    it('fills an empty field of an open screen with the question alone', async () => {
        const user = userEvent.setup();
        renderPanel();
        await user.click(screen.getByRole('button', { name: 'toggle' }));
        const area = await field();

        await user.click(screen.getByRole('button', { name: 'hand' }));

        await waitFor(() => expect(area).toHaveValue('скільки зробили вчора'));
        await expectCaretAtEnd(area);
    });

    it('places the question once under StrictMode, where effects run twice', async () => {
        const user = userEvent.setup();
        renderPanel({ strict: true });

        await user.click(screen.getByRole('button', { name: 'open-with' }));

        const area = await field();
        expect(area).toHaveValue('як закрити зміну');
        await expectCaretAtEnd(area);
        expect(assistantApi.ask).not.toHaveBeenCalled();
    });
});

describe('withHanded', () => {
    it('takes the text into an empty or blank field', () => {
        expect(withHanded('', 'питання')).toBe('питання');
        expect(withHanded('  \n', 'питання')).toBe('питання');
    });

    it('keeps the words already there and adds the text after an empty line', () => {
        expect(withHanded('моє питання\n', 'нове')).toBe('моє питання\n\nнове');
    });

    it('cuts the result to the field’s limit', () => {
        expect(withHanded('', 'я'.repeat(2100))).toHaveLength(QUESTION_LIMIT);
        expect(withHanded('а'.repeat(1990), 'нове питання')).toBe(
            `${'а'.repeat(1990)}\n\nнове пит`,
        );
    });
});
