import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { ApiError } from '@/api/client';
import { directorApi, type PaymentsRow } from '@/api/director.api';
import { monthStart } from '@/features/control-panel/sections/payments/payments.utils';
import { money } from '@/lib/money';
import { todayLocalISO } from '@/lib/date';
import { clearDay, enterDay } from '@/test/dateField';
import PaymentsTab from './PaymentsTab';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getPaymentsMonth: vi.fn(),
        getPaymentsPeriod: vi.fn(),
        exportSalary: vi.fn(),
        exportWorkerSalary: vi.fn(),
        getSalaryRuns: vi.fn(),
        savePayoutsFrom: vi.fn(),
    },
}));

// The rates card has its own tests (SalaryRatesPanel.test.tsx); here it is a
// stand-in, so the grid stays the only table these tests look inside.
vi.mock('@/features/control-panel/sections/widgets/SalaryRatesPanel', () => ({
    default: () => <section>Ставки зарплати</section>,
}));

const AUGUST = Array.from({ length: 31 }, (_, i) => `2026-08-${String(i + 1).padStart(2, '0')}`);

const MONTH = {
    start: '2026-08-01',
    end: '2026-08-31',
    month: '2026-08',
    days: AUGUST,
    groups: [
        { code: 'solderer', label: 'Паяльщики' },
        { code: 'welder', label: 'Зварники' },
        { code: 'handyman', label: 'Різноробочі' },
    ],
    totals: { debt_amount: 0, debt_days: 0, period_amount: 0 },
    people: [],
};

function renderTab(canPay = true, canManageRates = true) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            {/* The same pair main.tsx wraps the app in. «Запити працівників»
                sits on this tab and asks before closing an ask, so the panel
                needs the confirm primitive the way every other delete does. */}
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<PaymentsTab canPay={canPay} canOverride canManageRates={canManageRates} />, {
        wrapper,
    });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue(MONTH);
    vi.mocked(directorApi.getPaymentsPeriod).mockResolvedValue({ ...MONTH, month: null });
    vi.mocked(directorApi.getSalaryRuns).mockResolvedValue([]);
});

/**
 * The rate card moved here from «Огляд» on 28.08.2026, onto the screen whose
 * numbers it decides. Since «Щ» it is the list of rates, and the card
 * «Ставки останнього розрахунку» is gone: one pair no longer describes the plant.
 */
describe('the rates on «Оплати»', () => {
    it('draws the rates card and no pair of the last run', async () => {
        renderTab();

        expect(await screen.findByText('Ставки зарплати')).toBeInTheDocument();
        expect(await screen.findByText('Борг заводу')).toBeInTheDocument();
        expect(screen.queryByText('Ставки останнього розрахунку')).not.toBeInTheDocument();
    });
});

/**
 * «Розрахунок ЗП» was a button in the panel's header that appeared on two tabs
 * and vanished on the rest. Batch «Д6» put it on the screen it belongs to.
 */
describe('the payroll workbook', () => {
    it('asks for the period and downloads without being told the rates', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.exportSalary).mockResolvedValue(undefined);
        renderTab();

        await user.click(await screen.findByRole('button', { name: /Розрахунок ЗП/ }));
        const dialog = await screen.findByRole('dialog');
        await user.type(screen.getByLabelText('Від:'), '01.08.2026');
        await user.type(screen.getByLabelText('До:'), '31.08.2026');
        await user.click(screen.getByRole('button', { name: 'Завантажити Excel' }));

        // Two arguments and no rates: the server prices the workbook from the
        // one row the office shares.
        await waitFor(() =>
            expect(directorApi.exportSalary).toHaveBeenCalledWith('2026-08-01', '2026-08-31'),
        );
        await waitFor(() => expect(dialog).not.toBeInTheDocument());
    });

    it('says which dates are missing instead of downloading an empty period', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(await screen.findByRole('button', { name: /Розрахунок ЗП/ }));
        await user.click(await screen.findByRole('button', { name: 'Завантажити Excel' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Оберіть дати');
        expect(directorApi.exportSalary).not.toHaveBeenCalled();
    });

    it('is not offered to somebody who may not see what people earn', async () => {
        renderTab(false);

        await screen.findByText('Ставки зарплати');
        expect(screen.queryByRole('button', { name: /Розрахунок ЗП/ })).not.toBeInTheDocument();
    });
});

/**
 * «Ж-6»: one person's pay over the span the grid shows, a line per worked
 * day. The button is on the person's row and names what it does; a refusal —
 * the 413 past 92 days — is said under that row in the server's words.
 */
describe('one person\u2019s pay sheet', () => {
    const person = {
        worker_id: 31,
        full_name: 'Коваль Олег',
        specialization: 'solderer',
        is_archived: false,
        archive_reason: null,
        cells: {},
        period_hours: 8,
        period_amount: 1440,
        debt_days: 0,
        debt_amount: 0,
    };

    beforeEach(() => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({ ...MONTH, people: [person] });
    });

    it('downloads the person\u2019s sheet over the month the grid shows', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.exportWorkerSalary).mockResolvedValue(undefined);
        renderTab();

        const grid = within(await screen.findByRole('table'));
        const button = grid.getByRole('button', { name: /^Відомість за період: / });
        // The words are on the button, not only in a tooltip.
        expect(button).toHaveTextContent('Відомість за період');
        await user.click(button);

        await waitFor(() =>
            expect(directorApi.exportWorkerSalary).toHaveBeenCalledWith(
                31,
                'Коваль Олег',
                '2026-08-01',
                '2026-08-31',
            ),
        );
        expect(grid.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('says a refused period under that person, in the server\u2019s words', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.exportWorkerSalary).mockRejectedValue(
            new ApiError(413, {
                detail: 'Період не більше 92 днів - оберіть коротший проміжок або вивантажте кілька файлів',
            }),
        );
        renderTab();

        const grid = within(await screen.findByRole('table'));
        await user.click(grid.getByRole('button', { name: /^Відомість за період: / }));

        expect(await grid.findByRole('alert')).toHaveTextContent(
            'Період не більше 92 днів - оберіть коротший проміжок або вивантажте кілька файлів',
        );
    });

    it('is not offered to somebody who may not see what people earn', async () => {
        renderTab(false);

        await screen.findByRole('table');
        expect(
            screen.queryByRole('button', { name: /Відомість за період/ }),
        ).not.toBeInTheDocument();
    });
});

/**
 * The grid goes on paying for days already worked, so somebody off the roster
 * is still a row here — and the mark beside the name has to say WHICH ending
 * it was («К-N16b»). The owner, 12.09.2026: the word «архів» is never written
 * about a person who did not pass a trial, and this grid is the one live
 * screen they still appear on.
 */
describe('the mark beside somebody who is no longer on the roster', () => {
    const row = (over: Record<string, unknown> = {}) => ({
        worker_id: 21,
        full_name: 'Стажер Степан',
        specialization: 'trainee',
        is_archived: true,
        archive_reason: null,
        cells: {},
        period_hours: 8,
        period_amount: 760,
        debt_days: 1,
        debt_amount: 760,
        ...over,
    });

    it('names the ending rather than the list for a failed trainee', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [row({ archive_reason: 'internship_failed' })],
        });
        renderTab();

        // Scoped to the grid: since «Л-3» the same person is drawn twice — the
        // table from `sm` up and a list below it — and jsdom evaluates neither
        // media query, so both are in the document here.
        const grid = within(await screen.findByRole('table'));
        expect(grid.getByText('Не пройшов стажування')).toBeInTheDocument();
        expect(grid.queryByText('Архів')).not.toBeInTheDocument();
    });

    it('still says «Архів» about a leaver, including one archived before the column existed', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [row({ worker_id: 12, full_name: 'Пішов Петро' })],
        });
        renderTab();

        const grid = within(await screen.findByRole('table'));
        expect(grid.getByText('Архів')).toBeInTheDocument();
        expect(grid.queryByText('Не пройшов стажування')).not.toBeInTheDocument();
    });

    it('marks nobody who is still working', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [row({ is_archived: false })],
        });
        renderTab();

        await waitFor(() => expect(directorApi.getPaymentsMonth).toHaveBeenCalled());
        expect(screen.queryByText('Архів')).not.toBeInTheDocument();
        expect(screen.queryByText('Не пройшов стажування')).not.toBeInTheDocument();
    });
});

/**
 * «Р-12» (the owner, 20.09.2026, item #20). A day cell says who marked it and
 * when, in the same words the calendar's day modal uses — one fact, one
 * sentence, so the argument it settles cannot turn into an argument about
 * which screen to believe.
 */
describe('who marked a day, on the grid', () => {
    type Cell = PaymentsRow['cells'][string];
    const row = (cells: Record<string, Cell>) => ({
        worker_id: 31,
        full_name: 'Бражник Станіслав',
        specialization: 'welder',
        is_archived: false,
        archive_reason: null,
        cells,
        period_hours: 8,
        period_amount: 1440,
        debt_days: 1,
        debt_amount: 1440,
    });

    it('puts the name and the time under the hours and the money', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [
                row({
                    '2026-08-04': {
                        hours: 8,
                        amount: 1440,
                        paid: false,
                        marked_by: 'Шпак Жанна',
                        marked_at: '2026-08-04T14:31:00+03:00',
                    },
                }),
            ],
        });
        renderTab();

        const grid = await screen.findByRole('table');
        const cell = within(grid)
            .getAllByTitle(/^04\.08: /)
            .at(0);
        expect(cell).toHaveAttribute('title', expect.stringContaining('не оплачено'));
        expect(cell).toHaveAttribute('title', expect.stringContaining('Відмітив Шпак Жанна'));
    });

    it('leaves the line out of a cell whose mark names nobody', async () => {
        // A tooltip is not the place to explain that a record was not kept;
        // the day modal is, and it does.
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [row({ '2026-08-04': { hours: 8, amount: 1440, paid: false } })],
        });
        renderTab();

        const grid = await screen.findByRole('table');
        const cell = within(grid)
            .getAllByTitle(/^04\.08: /)
            .at(0);
        expect(cell).toHaveAttribute('title', expect.not.stringContaining('Відмітив'));
    });
});

/**
 * «Л-3»: a month is thirty-one day columns, and a phone has room for none of
 * them. Below `sm` the grid is replaced by one row per person carrying the two
 * figures that are actually read, and the calendar itself is one tap away in
 * the modal the table already opened.
 */
describe('PaymentsTab on a phone', () => {
    const person = (over: Record<string, unknown> = {}) => ({
        worker_id: 31,
        full_name: 'Бражник Станіслав',
        specialization: 'welder',
        is_archived: false,
        archive_reason: null,
        cells: {},
        period_hours: 160,
        period_amount: 12400,
        debt_days: 4,
        debt_amount: 3200,
        ...over,
    });

    const phoneRow = () =>
        screen.findByRole('button', { name: /^Відкрити календар оплат: Бражник С\./ });

    it('captions both figures, so neither is read as the other', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [person()],
        });
        renderTab();

        const button = await phoneRow();
        expect(button).toHaveTextContent(/За місяць/);
        expect(button).toHaveTextContent(/Борг .*за 4 дн\./);
    });

    it('says nothing about a debt when there is none', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [person({ debt_amount: 0, debt_days: 0 })],
        });
        renderTab();

        expect(await phoneRow()).not.toHaveTextContent('Борг');
    });

    it('opens that person\u2019s calendar on a tap', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            people: [person()],
        });
        renderTab();

        await userEvent.click(await phoneRow());

        expect(screen.getByRole('dialog')).toHaveAccessibleName(/Оплати: Бражник С\./);
    });
});

/**
 * «Р-21» (the owner, 20.09.2026, item #31): «Оплати» for any stretch up to a
 * quarter, narrowed by surname, post or group and «Оформлення», with what the
 * visible rows are owed summed at the foot.
 */
describe('narrowing the grid', () => {
    const person = (over: Record<string, unknown> = {}) => ({
        worker_id: 1,
        full_name: 'Бражник Станіслав',
        specialization: 'welder',
        post_label: 'Зварник',
        group_code: 'welder',
        employment_kind: 'official',
        is_archived: false,
        archive_reason: null,
        cells: {},
        period_hours: 80,
        period_amount: 7200,
        debt_days: 4,
        debt_amount: 3200,
        ...over,
    });
    const PEOPLE = [
        person(),
        person({
            worker_id: 2,
            full_name: 'Ковальова Наталія',
            specialization: 'solderer',
            post_label: 'Паяльщик',
            group_code: 'solderer',
            employment_kind: 'unofficial',
            period_amount: 5000,
            debt_days: 1,
            debt_amount: 1000,
        }),
        person({
            worker_id: 3,
            full_name: 'Шпак Жанна',
            specialization: 'packer',
            post_label: 'Пакувальниця',
            group_code: null,
            employment_kind: null,
            period_amount: 900,
            debt_days: 0,
            debt_amount: 0,
        }),
    ];

    beforeEach(() => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({ ...MONTH, people: PEOPLE });
    });

    const tableNames = async () => {
        const grid = within(await screen.findByRole('table'));
        return grid
            .getAllByRole('row')
            .slice(1, -1)
            .map((tr) => within(tr).getAllByRole('button')[0]?.textContent);
    };
    // toHaveTextContent collapses the element's no-break spaces to plain ones
    // and leaves the expected string alone, so the figure is flattened the
    // same way before it is compared.
    const sum = (amount: number) => money(amount).replace(/\s/g, ' ');
    const foot = async () => {
        const grid = within(await screen.findByRole('table'));
        return grid.getByText('Усього до виплати').closest('tr');
    };

    it('sums what the whole list is owed at the foot', async () => {
        renderTab();

        expect(await foot()).toHaveTextContent(sum(4200));
        expect(await foot()).toHaveTextContent(sum(13100));
    });

    it('finds a person by part of the surname and says how many are shown', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.type(await screen.findByLabelText('Пошук за прізвищем'), 'ков');

        expect(await tableNames()).toEqual(['Ковальова Н.']);
        expect(screen.getByText('Показано 1 з 3')).toBeInTheDocument();
        expect(await foot()).toHaveTextContent(sum(1000));
    });

    it('narrows to a group, and the foot counts only that group', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.selectOptions(await screen.findByLabelText('Посада або група'), 'group:welder');

        expect(await tableNames()).toEqual(['Бражник С.']);
        expect(await foot()).toHaveTextContent(sum(3200));
    });

    it('offers only the groups somebody in the grid belongs to', async () => {
        renderTab();

        const select = await screen.findByLabelText('Посада або група');
        const values = within(select)
            .getAllByRole('option')
            .map((o) => (o as HTMLOptionElement).value);
        expect(values).toEqual([
            'all',
            'group:solderer',
            'group:welder',
            'group:-',
            'post:welder',
            'post:solderer',
            'post:packer',
        ]);
    });

    it('narrows to a single post', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.selectOptions(await screen.findByLabelText('Посада або група'), 'post:packer');

        expect(await tableNames()).toEqual(['Шпак Ж.']);
    });

    it('finds the people the office has not filed yet', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.selectOptions(await screen.findByLabelText('Оформлення'), '-');

        expect(await tableNames()).toEqual(['Шпак Ж.']);
    });

    it('says nobody matches and offers the way back', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.type(await screen.findByLabelText('Пошук за прізвищем'), 'Яременко');

        expect(screen.getByText('Нікого не знайдено')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Скинути фільтри' }));
        expect(await tableNames()).toHaveLength(3);
    });

    it('names the month on the first column and the day alone after it', async () => {
        renderTab();

        const grid = within(await screen.findByRole('table'));
        const headings = grid.getAllByRole('columnheader').map((th) => th.textContent);
        expect(headings.slice(1, 4)).toEqual(['01.08', '2', '3']);
    });
});

describe('a period that is not a month', () => {
    it('asks the server for this month so far when switched to a period', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(await screen.findByRole('button', { name: 'Період' }));

        const today = todayLocalISO();
        await waitFor(() =>
            expect(directorApi.getPaymentsPeriod).toHaveBeenCalledWith(monthStart(today), today),
        );
        expect(screen.getByText('Нараховано за період')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Попередній місяць' })).not.toBeInTheDocument();
    });

    it('refuses a period longer than 92 days before asking the server', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(await screen.findByRole('button', { name: 'Період' }));
        await waitFor(() => expect(directorApi.getPaymentsPeriod).toHaveBeenCalledTimes(1));
        const from = screen.getByLabelText('Від');
        await user.clear(from);
        await user.type(from, '01.01.2020');

        expect(await screen.findByText(/Період — не більше 92 днів/)).toBeInTheDocument();
        expect(directorApi.getPaymentsPeriod).toHaveBeenCalledTimes(1);
    });

    it('says an end before the start is the wrong way round', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.click(await screen.findByRole('button', { name: 'Період' }));
        const from = screen.getByLabelText('Від');
        await user.clear(from);
        await user.type(from, '01.01.2099');

        expect(
            await screen.findByText(
                'Кінець періоду раніше за його початок. Поміняйте дати місцями.',
            ),
        ).toBeInTheDocument();
    });
});

/**
 * «БХ-5»: the plant pays cash outside the system, so the debt is counted from
 * the date somebody names on this screen — and with none, nothing on it
 * claims a debt.
 */
describe('the date payouts are recorded from', () => {
    const someone = (cells: PaymentsRow['cells'], debtDays = 0, debtAmount = 0) => ({
        worker_id: 31,
        full_name: 'Бражник Станіслав',
        specialization: 'welder',
        is_archived: false,
        archive_reason: null,
        cells,
        period_hours: 16,
        period_amount: 2880,
        debt_days: debtDays,
        debt_amount: debtAmount,
    });
    const NO_DATE_SENTENCE =
        'Борг не рахується: виплати в системі не ведуться. Вкажіть дату, з якої вносите кожну виплату, - борг рахуватиметься з неї.';

    it('puts the sentence and the field in place of the tile, and claims no debt', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            payouts_from: null,
            people: [
                someone({
                    '2026-08-04': { hours: 8, amount: 1440, paid: true, pay_state: 'paid' },
                    '2026-08-05': { hours: 8, amount: 1440, paid: false, pay_state: 'untracked' },
                }),
            ],
        });
        const { container } = renderTab();

        expect(await screen.findByText(NO_DATE_SENTENCE)).toBeInTheDocument();
        expect(screen.getByLabelText('Виплати ведуться з')).toHaveValue('');
        expect(screen.getByText('Порожньо - борг не рахується')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти дату' })).toBeDisabled();
        expect(screen.queryByText('Борг заводу')).toBeNull();
        expect(screen.queryByRole('columnheader', { name: 'Борг' })).toBeNull();
        expect(screen.queryByText(/Усього до виплати/)).toBeNull();
        expect(
            screen.getByText('Зелений - оплачено. Решта днів - до обліку виплат.'),
        ).toBeInTheDocument();
        expect(container).not.toHaveTextContent(/не оплачено/i);
        const grid = await screen.findByRole('table');
        const cell = within(grid).getByRole('img', { name: /^05\.08: / });
        expect(cell).toHaveAccessibleName(expect.stringContaining('- до обліку виплат'));
        expect(cell).toHaveAttribute('title', expect.stringContaining('- до обліку виплат'));
    });

    it('counts from the date and names three states in the legend', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            payouts_from: '2026-08-05',
            totals: { debt_amount: 1440, debt_days: 1, period_amount: 2880 },
            people: [
                someone(
                    {
                        '2026-08-04': {
                            hours: 8,
                            amount: 1440,
                            paid: false,
                            pay_state: 'untracked',
                        },
                        '2026-08-05': { hours: 8, amount: 1440, paid: false, pay_state: 'owed' },
                    },
                    1,
                    1440,
                ),
            ],
        });
        renderTab();

        expect(await screen.findByText('1 неоплачених днів')).toBeInTheDocument();
        expect(screen.getByText('Борг заводу')).toBeInTheDocument();
        expect(screen.queryByText(NO_DATE_SENTENCE)).toBeNull();
        expect(screen.getByText('Дні до цієї дати боргом не вважаються')).toBeInTheDocument();
        expect(
            screen.getByText(
                'Зелений - оплачено, жовтий - відпрацьовано й не оплачено, сірий - до обліку виплат (до 05.08.2026).',
            ),
        ).toBeInTheDocument();
        expect(screen.getByRole('columnheader', { name: 'Борг' })).toBeInTheDocument();
        const grid = screen.getByRole('table');
        expect(within(grid).getByRole('img', { name: /^05\.08: / })).toHaveAccessibleName(
            expect.stringContaining('- не оплачено'),
        );
    });

    it('saves the date and says from when the debt counts, then clears it', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({ ...MONTH, payouts_from: null });
        vi.mocked(directorApi.savePayoutsFrom).mockResolvedValueOnce({
            payouts_from: '2026-12-01',
        });
        renderTab();

        enterDay(await screen.findByLabelText('Виплати ведуться з'), '2026-12-01');
        await user.click(screen.getByRole('button', { name: 'Зберегти дату' }));

        expect(directorApi.savePayoutsFrom).toHaveBeenCalledWith('2026-12-01');
        expect(await screen.findByText('Борг рахується з 01.12.2026')).toBeInTheDocument();
        // The grid is asked again: every figure on it counts from the date.
        await waitFor(() => expect(directorApi.getPaymentsMonth).toHaveBeenCalledTimes(2));
    });

    it('says the date was removed', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            payouts_from: '2026-12-01',
        });
        vi.mocked(directorApi.savePayoutsFrom).mockResolvedValueOnce({ payouts_from: null });
        renderTab();

        clearDay(await screen.findByLabelText('Виплати ведуться з'));
        await user.click(screen.getByRole('button', { name: 'Зберегти дату' }));

        expect(directorApi.savePayoutsFrom).toHaveBeenCalledWith(null);
        expect(await screen.findByText('Дату прибрано - борг не рахується')).toBeInTheDocument();
    });

    it('says the server’s refusal under the field and keeps what was typed', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({ ...MONTH, payouts_from: null });
        vi.mocked(directorApi.savePayoutsFrom).mockRejectedValueOnce(
            new ApiError(403, { detail: 'Недостатньо прав для цієї дії' }),
        );
        renderTab();

        const field = await screen.findByLabelText('Виплати ведуться з');
        enterDay(field, '2026-12-01');
        await user.click(screen.getByRole('button', { name: 'Зберегти дату' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Недостатньо прав для цієї дії');
        expect(field).toHaveValue('01.12.2026');
        expect(screen.queryByText(/Борг рахується з/)).toBeNull();
    });

    it('draws the date disabled for the accountant, the reason beside it', async () => {
        // export_salary without manage_pay_rates: she pays from the date and
        // cannot move it. Never hidden, never a silent press.
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            payouts_from: '2026-12-01',
        });
        renderTab(true, false);

        const field = await screen.findByLabelText('Виплати ведуться з');
        expect(field).toBeDisabled();
        expect(field).toHaveValue('01.12.2026');
        expect(screen.getByRole('button', { name: 'Зберегти дату' })).toBeDisabled();
        expect(
            screen.getByText('Змінювати ставки може той, хто має право «Ставки та правила оплати»'),
        ).toBeInTheDocument();
        expect(directorApi.savePayoutsFrom).not.toHaveBeenCalled();
    });

    it('draws the date live, with no reason, for whoever holds the right', async () => {
        vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue({
            ...MONTH,
            payouts_from: '2026-12-01',
        });
        renderTab();

        expect(await screen.findByLabelText('Виплати ведуться з')).toBeEnabled();
        expect(
            screen.queryByText(
                'Змінювати ставки може той, хто має право «Ставки та правила оплати»',
            ),
        ).toBeNull();
    });

    it('draws an older server’s answer as before — the tile, no field', async () => {
        renderTab();

        expect(await screen.findByText('Борг заводу')).toBeInTheDocument();
        expect(screen.queryByLabelText('Виплати ведуться з')).toBeNull();
        expect(
            screen.getByText('Зелений - оплачено, жовтий - відпрацьовано й не оплачено'),
        ).toBeInTheDocument();
    });
});
