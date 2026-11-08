import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { peopleApi, type PersonProfileData } from '@/api/people.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import { PersonProfile } from './PersonProfile';
import { ProfileDrawerProvider, useOpenProfile } from './ProfileDrawerProvider';
import { useLendFooterAction } from './profileFooter';

/**
 * The person card («Р-27» pass 3): one component drawn three ways, fed by one
 * route. What is held here is the contract with the server — a key that
 * arrives `null` draws no section at all — and the drawer's state living in
 * the address, so the back button, a reload and a pasted link all keep it.
 */

vi.mock('@/api/people.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/people.api')>();
    return { ...actual, peopleApi: { profile: vi.fn(), myProfile: vi.fn() } };
});

vi.mock('@/MobileAuth/components/MyBadge', () => ({
    MyBadge: ({ name, onClose }: { name: string; onClose: () => void }) => (
        <button onClick={onClose}>badge-card-stub {name}</button>
    ),
}));

/** A foreman's view of a welder: the day and the journal, no money. */
const foremanView: PersonProfileData = {
    person: {
        id: 17,
        full_name: 'Тарас Мельничук',
        photo_version: null,
        tab_no: '117',
        posts: ['Зварювальник'],
        table: null,
        foreman: { id: 3, full_name: 'Богдан Кравець' },
        is_self: false,
    },
    badge: { available: false },
    page: false,
    today: {
        date: '2026-11-08',
        task: 'welding',
        unit_word: 'зварювання',
        done: 84,
        norm: 140,
        tempo_min: 5.9,
        forecast: { at_tempo: '16:10', with_evening: '16:40' },
    },
    rates: null,
    month: null,
    journal: [{ at: '2026-11-05T15:40:00+02:00', text: 'Відмітка: присутній, 8 год' }],
};

/** The holder's own card on the phone: rates, the month and the badge. */
const selfView: PersonProfileData = {
    ...foremanView,
    person: { ...foremanView.person, is_self: true, foreman: null },
    badge: { available: true },
    rates: [{ post: 'Зварювальник', grade: 'Стандарт', hourly: 150 }],
    month: { month: '2026-11', shifts: 6, total: 7200 },
    journal: [],
};

function providers(children: ReactNode) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return (
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
}

/** The address as the router holds it, so a test can read `?person=`. */
function WhereAmI() {
    const location = useLocation();
    return <output data-testid="where">{location.pathname + location.search}</output>;
}

/** A screen under the drawer: a name that opens the card, and an act it lends. */
function Roster({ lend }: { lend?: boolean }) {
    const open = useOpenProfile();
    useLendFooterAction(lend ? (id: number) => <button>lent-act {id}</button> : null);
    return <button onClick={() => open(17)}>Тарас Мельничук</button>;
}

function renderApp(route = '/foreman-dashboard', lend = false) {
    return render(
        providers(
            <MemoryRouter initialEntries={[route]}>
                <Roster lend={lend} />
                <ProfileDrawerProvider />
                <WhereAmI />
            </MemoryRouter>,
        ),
    );
}

beforeEach(() => {
    vi.mocked(peopleApi.profile).mockReset();
    vi.mocked(peopleApi.profile).mockResolvedValue(foremanView);
});

describe('PersonProfile draws what arrived and nothing else', () => {
    it('gives a foreman the day and the journal, and no «Ставки» at all', () => {
        render(providers(<PersonProfile data={foremanView} mode="drawer" />));

        expect(screen.getByRole('heading', { name: 'Тарас Мельничук' })).toBeInTheDocument();
        expect(screen.getByText('табельний № 117 · бригадир Богдан Кравець')).toBeInTheDocument();
        expect(screen.getByRole('region', { name: 'Сьогодні' })).toHaveTextContent(
            '84з 140 шт · норма зварювання',
        );
        expect(screen.getByText('5,9 хв/шт')).toBeInTheDocument();
        expect(
            screen.getByText('за темпом норма о 16:10 · з поправкою на вечір ≈ 16:40'),
        ).toBeInTheDocument();
        expect(screen.getByText('Відмітка: присутній, 8 год')).toBeInTheDocument();
        expect(screen.queryByRole('region', { name: 'Ставки' })).not.toBeInTheDocument();
        expect(screen.queryByText(/₴/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /бейдж/i })).not.toBeInTheDocument();
    });

    it('draws no day for somebody with no clock and nothing made', () => {
        render(providers(<PersonProfile data={{ ...foremanView, today: null }} mode="drawer" />));

        expect(screen.queryByRole('region', { name: 'Сьогодні' })).not.toBeInTheDocument();
    });

    it('says a norm that was never set, rather than drawing a bar against nothing', () => {
        const today = { ...foremanView.today!, norm: null, tempo_min: null, forecast: null };
        render(providers(<PersonProfile data={{ ...foremanView, today }} mode="drawer" />));

        expect(
            screen.getByText('шт · зварювання · норму для цього виробу не задано'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/за темпом/)).not.toBeInTheDocument();
    });

    it('gives the holder their rates, the month and the badge on the phone', async () => {
        const user = userEvent.setup();
        render(providers(<PersonProfile data={selfView} mode="self" />));

        const rates = screen.getByRole('region', { name: 'Мої ставки' });
        expect(within(rates).getByText('Зварювальник · Стандарт')).toBeInTheDocument();
        expect(within(rates).getByText(/150.*₴\/год/)).toBeInTheDocument();
        expect(within(rates).getByText(/7 200.*₴/)).toBeInTheDocument();
        // The month starts its line with a capital and no year.
        expect(within(rates).getByText('Листопад, 6 змін')).toBeInTheDocument();
        expect(screen.getByText('Записів у журналі ще немає.')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Мій бейдж' }));
        expect(screen.getByText('badge-card-stub Тарас Мельничук')).toBeInTheDocument();
    });
});

describe('PersonProfileDrawer lives in the address', () => {
    it('opens on a tap as `?person=` and closes on Escape, keeping the screen', async () => {
        const user = userEvent.setup();
        renderApp('/foreman-dashboard?tab=attendance');

        await user.click(screen.getByRole('button', { name: 'Тарас Мельничук' }));

        const card = await screen.findByRole('dialog', {
            name: 'Картка людини: Тарас Мельничук',
        });
        expect(screen.getByTestId('where')).toHaveTextContent(
            '/foreman-dashboard?tab=attendance&person=17',
        );
        expect(peopleApi.profile).toHaveBeenCalledWith(17);
        expect(within(card).queryByRole('link', { name: /Відкрити сторінку/ })).toBeNull();

        await user.keyboard('{Escape}');

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(screen.getByTestId('where')).toHaveTextContent('/foreman-dashboard?tab=attendance');
    });

    it('reopens from a pasted link and closes from «Закрити»', async () => {
        const user = userEvent.setup();
        renderApp('/control-panel?person=17');

        const card = await screen.findByRole('dialog', {
            name: 'Картка людини: Тарас Мельничук',
        });
        await user.click(within(card).getAllByRole('button', { name: /Закрити/ })[0]!);

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(screen.getByTestId('where')).toHaveTextContent(/^\/control-panel$/);
    });

    it('offers the page only to a viewer the server lets open it', async () => {
        vi.mocked(peopleApi.profile).mockResolvedValue({ ...foremanView, page: true });
        renderApp('/control-panel?person=17');

        const card = await screen.findByRole('dialog', {
            name: 'Картка людини: Тарас Мельничук',
        });
        expect(within(card).getByRole('link', { name: /Відкрити сторінку/ })).toHaveAttribute(
            'href',
            '/panel/people/17',
        );
    });

    it('says the refusal in the server’s own words and offers to ask again', async () => {
        vi.mocked(peopleApi.profile).mockRejectedValue(
            new ApiError(403, { detail: 'Ця людина не у вашому списку' }),
        );
        renderApp('/foreman-dashboard?person=17');

        const card = await screen.findByRole('dialog', { name: 'Картка людини' });
        expect(await within(card).findByRole('alert')).toHaveTextContent(
            'Ця людина не у вашому списку',
        );
        expect(within(card).getByRole('button', { name: 'Спробувати ще раз' })).toBeInTheDocument();
    });

    it('opens nothing for a mangled link', () => {
        renderApp('/foreman-dashboard?person=17abc');

        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(peopleApi.profile).not.toHaveBeenCalled();
    });

    it('carries the act the screen under it lends', async () => {
        renderApp('/foreman-dashboard?person=17', true);

        const card = await screen.findByRole('dialog', {
            name: 'Картка людини: Тарас Мельничук',
        });
        expect(within(card).getByRole('button', { name: 'lent-act 17' })).toBeInTheDocument();
    });

    it('keeps the S8c pair together on the right and a lent act apart from it', async () => {
        vi.mocked(peopleApi.profile).mockResolvedValue({ ...foremanView, page: true });
        renderApp('/foreman-dashboard?person=17', true);

        const card = await screen.findByRole('dialog', {
            name: 'Картка людини: Тарас Мельничук',
        });
        const pair = card.querySelector<HTMLElement>('[data-footer-pair]')!;
        const acts = Array.from(pair.querySelectorAll('a, button')).map((el) =>
            el.textContent?.trim(),
        );
        expect(acts).toEqual(['Відкрити сторінку', 'Закрити']);
        expect(within(pair).queryByRole('button', { name: 'lent-act 17' })).toBeNull();
    });
});
