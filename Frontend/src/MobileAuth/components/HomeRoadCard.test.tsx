import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyProfile } from '@/api/authService';
import { ApiError } from '@/api/client';
import { homeApi, type HomeLoginState } from '@/api/home.api';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import { HOME_ROAD_NOT_NOW_KEY, HomeRoadCard } from './HomeRoadCard';

/**
 * «СК-50»: the card about the road home on the cabinet's first screen. It reads
 * the two blocks' own answers and nothing else, so those two reads are the only
 * thing replaced here.
 */

vi.mock('@/api/authService', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/authService')>();
    return { ...actual, authApi: { ...actual.authApi, getProfile: vi.fn() } };
});

vi.mock('@/api/home.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/home.api')>();
    return { ...actual, homeApi: { ...actual.homeApi, blockState: vi.fn() } };
});

const TITLE = 'Зарплата й виробіток з дому - два кроки';
const WHO = '042';

const PROFILE: MyProfile = {
    full_name: 'Тест Людина',
    unique_code: WHO,
    specialization: null,
    phone: null,
    email: null,
    editable: [],
    password_login: false,
    telegram_bound: false,
};

const STATE: HomeLoginState = {
    status: 'success',
    available: false,
    enabled: false,
    set_at: null,
    reason: null,
    sessions: [],
    switch_on: true,
    belt_lifts_at: null,
};

function renderCard(onOpen = vi.fn()) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
        <QueryClientProvider client={client}>
            <HomeRoadCard workerNumber={WHO} onOpen={onOpen} />
        </QueryClientProvider>,
    );
    return { ...view, onOpen };
}

beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(authApi.getProfile).mockResolvedValue(PROFILE);
    vi.mocked(homeApi.blockState).mockResolvedValue(STATE);
});

afterEach(() => {
    vi.mocked(authApi.getProfile).mockReset();
    vi.mocked(homeApi.blockState).mockReset();
    vi.restoreAllMocks();
});

/** Let both reads settle before asserting that nothing is drawn. */
async function settle() {
    await waitFor(() => expect(authApi.getProfile).toHaveBeenCalled());
    await act(async () => {});
}

describe('HomeRoadCard: the four states', () => {
    it('names both steps as presses when neither is done', async () => {
        renderCard();

        expect(await screen.findByRole('heading', { name: TITLE })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Підключити Telegram/ })).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: /Задати пароль для входу з дому/ }),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Можна буде о/)).toBeNull();
    });

    it('ticks Telegram once it is bound and leaves the password as the one press', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, telegram_bound: true });
        const { container } = renderCard();

        await screen.findByRole('heading', { name: TITLE });
        expect(screen.queryByRole('button', { name: /Підключити Telegram/ })).toBeNull();
        const done = container.querySelector('[data-step="telegram"]');
        expect(done).toHaveAttribute('data-done', 'true');
        expect(done).toHaveTextContent('Підключити Telegram');
        expect(screen.getByLabelText('Зроблено')).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: /Задати пароль для входу з дому/ }),
        ).toBeInTheDocument();
    });

    it('says when this phone may take the steps while its 2 h belt runs', async () => {
        const at = new Date(Date.now() + 75 * 60_000).toISOString();
        vi.mocked(homeApi.blockState).mockResolvedValue({ ...STATE, belt_lifts_at: at });
        renderCard();

        expect(
            await screen.findByText(
                `Можна буде о ${formatKyivMoment(at)} - цей телефон щойно прив'язано`,
            ),
        ).toBeInTheDocument();
        expect(
            formatKyivMoment('2026-12-06T12:30:00+02:00', new Date('2026-12-06T10:00:00Z')),
        ).toBe('12:30');
    });

    it('is gone once both steps are done', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, telegram_bound: true });
        vi.mocked(homeApi.blockState).mockResolvedValue({ ...STATE, enabled: true });
        renderCard();

        await settle();
        await waitFor(() => expect(homeApi.blockState).toHaveBeenCalled());
        await act(async () => {});
        expect(screen.queryByText(TITLE)).toBeNull();
    });
});

describe('HomeRoadCard: where it is not drawn', () => {
    it('is not drawn while the plant switch is off', async () => {
        vi.mocked(homeApi.blockState).mockResolvedValue({ ...STATE, switch_on: false });
        renderCard();

        await waitFor(() => expect(homeApi.blockState).toHaveBeenCalled());
        await act(async () => {});
        expect(screen.queryByText(TITLE)).toBeNull();
    });

    it('is not drawn by a rolled-back server that does not name the switch', async () => {
        const old: HomeLoginState = { ...STATE };
        delete old.switch_on;
        vi.mocked(homeApi.blockState).mockResolvedValue(old);
        renderCard();

        await waitFor(() => expect(homeApi.blockState).toHaveBeenCalled());
        await act(async () => {});
        expect(screen.queryByText(TITLE)).toBeNull();
    });

    it('is not drawn on a table session, whose profile read the server refuses', async () => {
        vi.mocked(authApi.getProfile).mockRejectedValue(
            new ApiError(403, { detail: 'Профіль недоступний за столом.' }),
        );
        renderCard();

        await settle();
        expect(screen.queryByText(TITLE)).toBeNull();
        expect(homeApi.blockState).not.toHaveBeenCalled();
    });

    it('is not drawn for an office post: its door from home is the management login', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, password_login: true });
        renderCard();

        await settle();
        expect(screen.queryByText(TITLE)).toBeNull();
        expect(homeApi.blockState).not.toHaveBeenCalled();
    });
});

describe('HomeRoadCard: the presses', () => {
    it('opens the block each step names', async () => {
        const user = userEvent.setup();
        const { onOpen } = renderCard();

        await user.click(await screen.findByRole('button', { name: /Підключити Telegram/ }));
        await user.click(screen.getByRole('button', { name: /Задати пароль для входу з дому/ }));

        expect(onOpen.mock.calls).toEqual([['telegram'], ['home']]);
    });

    it('«Не зараз» hides it on this phone, and it stays hidden on the next open', async () => {
        const user = userEvent.setup();
        const first = renderCard();

        await user.click(await screen.findByRole('button', { name: 'Не зараз' }));

        expect(screen.queryByText(TITLE)).toBeNull();
        expect(window.localStorage.getItem(HOME_ROAD_NOT_NOW_KEY(WHO))).toBe('1');
        first.unmount();

        vi.mocked(homeApi.blockState).mockClear();
        renderCard();
        await settle();
        expect(screen.queryByText(TITLE)).toBeNull();
        expect(homeApi.blockState).not.toHaveBeenCalled();
    });

    it('«Не зараз» still hides it for this visit when the browser refuses storage', async () => {
        const user = userEvent.setup();
        vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
            throw new Error('QuotaExceededError');
        });
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Не зараз' }));

        expect(screen.queryByText(TITLE)).toBeNull();
    });
});
