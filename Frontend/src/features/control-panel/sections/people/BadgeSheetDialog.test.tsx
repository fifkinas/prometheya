import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi, type BadgeSheet, type BadgeSheetPerson } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import BadgeSheetDialog from './BadgeSheetDialog';
import { badgeName, sheetPages } from './badgeSheetLayout';

vi.mock('@/api/admin.api', () => ({
    adminApi: { getBadgeSheetPeople: vi.fn(), issueBadgeSheet: vi.fn() },
}));

const person = (id: number, extra: Partial<BadgeSheetPerson> = {}): BadgeSheetPerson => ({
    id,
    full_name: `Коваленко${id} Олег Петрович`,
    post: 'welder',
    post_label: 'Зварювальник',
    has_badge: false,
    ...extra,
});

const code = (id: number) => `41${String(id).padStart(23, '0')}`;

const sheetFor = (count: number): BadgeSheet => ({
    sheet_no: 4,
    items: Array.from({ length: count }, (_, index) => ({
        worker_id: index + 1,
        full_name: `Коваленко${index + 1} Олег Петрович`,
        post_label: 'Зварювальник',
        code: code(index + 1),
    })),
});

let queryClient: QueryClient;

function Host() {
    const [open, setOpen] = useState(true);
    return (
        <>
            <button type="button" onClick={() => setOpen(true)}>
                Відкрити
            </button>
            {open && <BadgeSheetDialog onClose={() => setOpen(false)} />}
        </>
    );
}

function renderDialog() {
    queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <Host />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, 'print').mockImplementation(() => undefined);
});

afterEach(() => {
    vi.restoreAllMocks();
});

describe('the A4 layout («Т-8»)', () => {
    it('puts 21 cards on a sheet and starts a second one for the 22nd', () => {
        const pages = sheetPages(sheetFor(22).items);

        expect(pages).toHaveLength(2);
        expect(pages[0]?.filter(Boolean)).toHaveLength(21);
        expect(pages[1]).toHaveLength(21);
        expect(pages[1]?.filter(Boolean)).toHaveLength(1);
        expect(pages[1]?.[0]?.worker_id).toBe(22);
    });

    it('shortens a name to the surname and initials', () => {
        expect(badgeName('Шевченко Тарас Петрович')).toBe('Шевченко Т.П.');
        expect(badgeName('Шевченко')).toBe('Шевченко');
    });
});

describe('BadgeSheetDialog («Т-8»)', () => {
    it('issues the picked people and draws one card top-left for one person', async () => {
        vi.mocked(adminApi.getBadgeSheetPeople).mockResolvedValue([person(1), person(2)]);
        vi.mocked(adminApi.issueBadgeSheet).mockResolvedValue(sheetFor(1));
        const user = userEvent.setup();
        renderDialog();

        await user.click(await screen.findByLabelText(/Коваленко1/));
        await user.click(screen.getByRole('button', { name: 'Надрукувати 1' }));

        await waitFor(() => expect(adminApi.issueBadgeSheet).toHaveBeenCalledWith([1]));
        expect(await screen.findByText('Аркуш №4: 1 бейдж')).toBeInTheDocument();
        expect(
            screen.getByText('Коди на цьому аркуші дійсні - не залишайте роздруківку без нагляду.'),
        ).toBeInTheDocument();
        const pages = document.querySelectorAll('[data-testid="badge-page"]');
        expect(pages).toHaveLength(1);
        const slots = [...(pages[0]?.children ?? [])];
        expect(slots).toHaveLength(21);
        expect(slots[0]?.getAttribute('data-testid')).toBe('badge-card');
        expect(slots[0]?.textContent).toContain('Коваленко1 О.П.');
        expect(document.querySelectorAll('[data-testid="badge-card"]')).toHaveLength(1);
        expect(window.print).toHaveBeenCalledTimes(1);
    });

    it('draws two sheets for 22 people', async () => {
        const everyone = Array.from({ length: 22 }, (_, index) => person(index + 1));
        vi.mocked(adminApi.getBadgeSheetPeople).mockResolvedValue(everyone);
        vi.mocked(adminApi.issueBadgeSheet).mockResolvedValue(sheetFor(22));
        const user = userEvent.setup();
        renderDialog();

        await user.click(await screen.findByRole('button', { name: 'Усі активні (22)' }));
        await user.click(screen.getByRole('button', { name: 'Надрукувати 22' }));

        expect(await screen.findByText('Аркуш №4: 22 бейджі')).toBeInTheDocument();
        expect(document.querySelectorAll('[data-testid="badge-page"]')).toHaveLength(2);
        expect(document.querySelectorAll('[data-testid="badge-card"]')).toHaveLength(22);
    });

    it('drops every code from the page and the cache when the sheet closes', async () => {
        vi.mocked(adminApi.getBadgeSheetPeople).mockResolvedValue([person(1)]);
        vi.mocked(adminApi.issueBadgeSheet).mockResolvedValue(sheetFor(1));
        const user = userEvent.setup();
        renderDialog();

        await user.click(await screen.findByLabelText(/Коваленко1/));
        await user.click(screen.getByRole('button', { name: 'Надрукувати 1' }));
        await screen.findByText('Аркуш №4: 1 бейдж');
        await user.click(screen.getByRole('button', { name: 'Закрити аркуш' }));

        await waitFor(() =>
            expect(document.querySelector('[data-testid="badge-page"]')).toBeNull(),
        );
        expect(document.body.innerHTML).not.toContain(code(1));
        const cached = JSON.stringify([
            ...queryClient
                .getQueryCache()
                .getAll()
                .map((query) => query.state.data),
            ...queryClient
                .getMutationCache()
                .getAll()
                .map((mutation) => mutation.state.data),
        ]);
        expect(cached).not.toContain(code(1));
        expect(
            Object.keys(window.localStorage)
                .map((key) => window.localStorage.getItem(key))
                .join('|'),
        ).not.toContain(code(1));
        expect(window.location.href).not.toContain(code(1));
    });

    it('asks first when somebody already holds a badge, and issues nothing on «Не друкувати»', async () => {
        vi.mocked(adminApi.getBadgeSheetPeople).mockResolvedValue([person(1, { has_badge: true })]);
        const user = userEvent.setup();
        renderDialog();

        await user.click(await screen.findByLabelText(/Коваленко1/));
        await user.click(screen.getByRole('button', { name: 'Надрукувати 1' }));

        expect(await screen.findByText(/У 1 з них бейдж уже є/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Не друкувати' }));
        expect(adminApi.issueBadgeSheet).not.toHaveBeenCalled();
    });

    it('says the refusal and draws no sheet when the server refuses', async () => {
        vi.mocked(adminApi.getBadgeSheetPeople).mockResolvedValue([person(1)]);
        const detail = 'Аркуш не видано, жодного бейджа не створено: 1 - в архіві (Коваленко1).';
        vi.mocked(adminApi.issueBadgeSheet).mockRejectedValue(new ApiError(409, { detail }));
        const user = userEvent.setup();
        renderDialog();

        await user.click(await screen.findByLabelText(/Коваленко1/));
        await user.click(screen.getByRole('button', { name: 'Надрукувати 1' }));

        expect(await screen.findByText(detail)).toBeInTheDocument();
        expect(document.querySelector('[data-testid="badge-page"]')).toBeNull();
        expect(window.print).not.toHaveBeenCalled();
        expect(screen.getByRole('button', { name: 'Надрукувати 1' })).toBeInTheDocument();
    });

    it('filters by post and by surname', async () => {
        vi.mocked(adminApi.getBadgeSheetPeople).mockResolvedValue([
            person(1),
            person(2, { post: 'solderer', post_label: 'Паяльщик' }),
        ]);
        const user = userEvent.setup();
        renderDialog();

        await screen.findByLabelText(/Коваленко1/);
        await user.selectOptions(screen.getByLabelText('Посада'), 'solderer');
        expect(screen.queryByLabelText(/Коваленко1/)).toBeNull();
        await user.click(screen.getByRole('button', { name: 'Додати показаних (1)' }));
        expect(screen.getByRole('button', { name: 'Надрукувати 1' })).toBeInTheDocument();

        await user.selectOptions(screen.getByLabelText('Посада'), '');
        await user.type(screen.getByLabelText('Пошук за прізвищем'), 'коваленко1');
        expect(screen.queryByLabelText(/Коваленко2/)).toBeNull();
        expect(screen.getByLabelText(/Коваленко1/)).toBeInTheDocument();
    });
});
