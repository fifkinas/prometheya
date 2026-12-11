import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { assistantApi } from '@/api/assistant.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';

import PanelApp from './PanelApp';

/**
 * «ПМ-2f» (plan P-199): what the panel decides about the search's row to the
 * assistant. Whether the row is offered at all (D2), and how the question
 * travels (D4): in the panel's memory to the screen, never in the address and
 * never in browser storage, and never sent by the hand-over itself. The row's
 * own behaviour is `GlobalSearch.test.tsx`; here the search is a probe that
 * says whether it was given `onAsk` and presses it.
 */
const QUESTION = 'Іваненко Іван як закрити зміну';

vi.mock('@/features/control-panel/GlobalSearch', () => ({
    default: ({ onAsk }: { onAsk?: (text: string) => void }) => (
        <div>
            <p>ask:{onAsk ? 'offered' : 'absent'}</p>
            {onAsk && (
                <button type="button" onClick={() => onAsk('Іваненко Іван як закрити зміну')}>
                    search-ask
                </button>
            )}
        </div>
    ),
}));
vi.mock('@/api/assistant.api', () => ({
    assistantApi: {
        status: vi.fn(),
        threads: vi.fn(),
        thread: vi.fn(),
        ask: vi.fn(),
        hide: vi.fn(),
    },
}));
vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: vi.fn(),
}));
vi.mock('@/features/control-panel/sections/useDirectorData', () => ({
    useDirectorData: vi.fn(),
}));
vi.mock('@/features/auth/hooks/useLogout', () => ({ useLogout: () => vi.fn() }));
vi.mock('@/features/control-panel/useOpenTrialCount', () => ({
    useOpenTrialCount: vi.fn(() => 0),
}));
vi.mock('@/features/control-panel/useUnreadRequestCount', () => ({
    useUnreadRequestCount: vi.fn(() => 0),
}));
vi.mock('@/features/control-panel/changes/useChanges', () => ({
    useChanges: vi.fn(() => ({ data: undefined })),
    useMarkChangesSeen: vi.fn(() => ({ mutate: vi.fn(), isPending: false })),
}));
vi.mock('@/features/profile/MyProfileModal', () => ({ default: () => null }));
vi.mock('@/features/control-panel/sections/WarehouseTab', () => ({
    default: () => <div>warehouse-tab-stub</div>,
}));

// «ПМ-2e» added `choices`: today's one model at «Середній», so no picker is drawn.
const READY = {
    status: 'success',
    configured: true,
    can_manage: false,
    web_search: false,
    choices: {
        models: [
            {
                id: 'claude-sonnet-5-5',
                name: 'Sonnet 5.5',
                levels: [{ id: 'medium', name: 'Середній' }],
            },
        ],
        default: { model: 'claude-sonnet-5-5', effort: 'medium' },
    },
};

function withSession(permissions: string[]) {
    vi.mocked(useManagementSession).mockReturnValue({
        isLoading: false,
        isReady: true,
        workerId: '028',
        fullName: 'Груп Лідер',
        isExternal: false,
        role: 'post_12',
        rank: 4,
        roleLabel: 'Груп лідер',
        permissions,
        printFor: 'nobody',
        printRole: null,
        guards: null,
        sections: null,
        mayEndTrial: false,
        askedAboutTrials: false,
    } as unknown as ReturnType<typeof useManagementSession>);
}

const ASKER = ['access_control_panel', 'view_warehouse', 'use_assistant'];

function renderAt(path: string) {
    window.history.replaceState(null, '', path);
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <BrowserRouter>
                <ToastProvider>
                    <ConfirmProvider>
                        <Routes>
                            <Route path="/panel/*" element={<PanelApp />} />
                        </Routes>
                    </ConfirmProvider>
                </ToastProvider>
            </BrowserRouter>
        </QueryClientProvider>,
    );
}

/** Every place the browser could keep the words: the address, history, both stores. */
function kept(): string {
    const stores = [window.localStorage, window.sessionStorage].flatMap((store) =>
        Array.from({ length: store.length }, (_, i) => {
            const key = store.key(i) ?? '';
            return `${key}=${store.getItem(key) ?? ''}`;
        }),
    );
    return [
        decodeURIComponent(window.location.href),
        JSON.stringify(window.history.state),
        ...stores,
    ].join('\n');
}

beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
    vi.mocked(assistantApi.status).mockResolvedValue(READY);
    vi.mocked(assistantApi.threads).mockResolvedValue([]);
    vi.mocked(useDirectorData).mockReturnValue({
        data: { workers: [], materials: [] },
        isLoading: false,
        isError: false,
        isLive: true,
        dataUpdatedAt: 0,
        refetch: vi.fn(),
    } as unknown as ReturnType<typeof useDirectorData>);
});

afterEach(() => {
    window.history.replaceState(null, '', '/');
});

describe('The search and the assistant in the panel («ПМ-2f»)', () => {
    it('offers the row to a session whose «Асистент» is open and configured', async () => {
        withSession(ASKER);
        renderAt('/panel/warehouse/stock');

        expect(await screen.findByText('ask:offered')).toBeInTheDocument();
    });

    it('offers nothing while the status says there is no key, even to whoever sets it up', async () => {
        vi.mocked(assistantApi.status).mockResolvedValue({
            ...READY,
            configured: false,
            can_manage: true,
        });
        withSession([...ASKER, 'manage_assistant']);
        renderAt('/panel/warehouse/stock');

        await waitFor(() => expect(assistantApi.status).toHaveBeenCalled());
        // The section stays for setting it up; the search does not lead there.
        expect(await screen.findAllByRole('link', { name: /Асистент/ })).not.toHaveLength(0);
        expect(screen.getByText('ask:absent')).toBeInTheDocument();
    });

    it('offers nothing without the right, and never asks for the status', () => {
        withSession(['access_control_panel', 'view_warehouse']);
        renderAt('/panel/warehouse/stock');

        expect(screen.getByText('ask:absent')).toBeInTheDocument();
        expect(assistantApi.status).not.toHaveBeenCalled();
    });

    it('opens «Асистент» from another section with the question in the field, in memory only', async () => {
        const user = userEvent.setup();
        withSession(ASKER);
        renderAt('/panel/warehouse/stock');

        await user.click(await screen.findByRole('button', { name: 'search-ask' }));

        const field = await screen.findByLabelText<HTMLTextAreaElement>('Питання асистенту');
        expect(window.location.pathname).toBe('/panel/assistant/chat');
        expect(field).toHaveValue(QUESTION);
        await waitFor(() => expect(field).toHaveFocus());
        expect(field.selectionStart).toBe(QUESTION.length);
        expect(kept()).not.toContain('Іваненко');
        expect(kept()).not.toContain('закрити');
        expect(assistantApi.ask).not.toHaveBeenCalled();
    });

    it('adds the question to the words already in the field of an open «Асистент»', async () => {
        const user = userEvent.setup();
        withSession(ASKER);
        renderAt('/panel/assistant/chat');
        const field = await screen.findByLabelText<HTMLTextAreaElement>('Питання асистенту');
        await user.type(field, 'Спершу');

        await user.click(await screen.findByRole('button', { name: 'search-ask' }));

        await waitFor(() => expect(field).toHaveValue(`Спершу\n\n${QUESTION}`));
        expect(screen.getByLabelText('Питання асистенту')).toBe(field);
        expect(window.location.pathname).toBe('/panel/assistant/chat');
        expect(kept()).not.toContain('Іваненко');
        expect(assistantApi.ask).not.toHaveBeenCalled();
    });
});
