import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import BatteriesTab from './BatteriesTab';
import { directorApi, type BatteryCell, type BatteryConfig } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';
import { enterDay } from '@/test/dateField';
import { NORMS_LOCKED_REASON } from '@/features/control-panel/sections/batteries/cardDraft';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getBatteries: vi.fn(),
        createBattery: vi.fn(),
        updateBattery: vi.fn(),
        deleteBattery: vi.fn(),
        getCells: vi.fn(),
        getBatteryDetails: vi.fn(),
        getBatteryNorms: vi.fn(),
        getWeightUnits: vi.fn(),
        getMaterials: vi.fn(),
        getMaterialKinds: vi.fn(),
        replaceBatteryComponents: vi.fn(),
        getBatteryTitleFit: vi.fn(),
    },
}));

vi.mock('@/api/staff.api', () => ({
    staffApi: { previewLabel: vi.fn(), getSpecializations: vi.fn() },
}));

/**
 * Two complaints from 20.08.2026, both about this one screen:
 *
 * - «Редагувати батарею → як це виглядатиме — тут ничего не рисуется».
 * - «Почему я могу сейчас добавить батарею, а удалить ее не могу? А?»
 *
 * The second was answered with a choice rather than a delete button, because
 * the owner asked for one: «или удалить полностью, или поместить в архив».
 */

// «PRO-6S3P» is not an article by the scheme — it is the short name the older
// label fixtures use — so all five identity columns are null, which is the
// state a card named before the constructor existed is really in.
const BATTERY: BatteryConfig = {
    id: 7,
    name: 'PRO-6S3P',
    norm: 10,
    norm_weld: null,
    weight: '1,32',
    weight_gross: null,
    weight_box: null,
    weight_unit: 'кг',
    is_active: true,
    units_per_box: 9,
    cells_series: null,
    cells_parallel: null,
    form_factor: null,
    cell_code: null,
    revision: null,
    display_name: null,
    modification: null,
    options: null,
    geometry: null,
    cell_layout: null,
    video_url: null,
    wire_length_mm: null,
    balancer_length_mm: null,
    weld_strip: null,
    // «Р-19»: set, so the save below proves it travels back unchanged.
    preferred_label_kind: 'battery_spec',
    label_lines: [{ label: 'Ємність', value: '15 Ah' }],
};

// «КЯ-18»: the card's soldering norm runs from 15.10.2026 and had one before it,
// the seed at the floor of the record, which the server sends without a date
// («КЯ-18b»).
const NORMS = {
    in_force: [{ task: 'soldering' as const, norm: 10, valid_from: '2026-10-15' }],
    history: [
        {
            id: 2,
            task: 'soldering' as const,
            norm: 10,
            valid_from: '2026-10-15',
            set_at: '2026-10-15T09:30:00+03:00',
            set_by_name: 'Директор Тестовий',
            note: null,
        },
        {
            id: 1,
            task: 'soldering' as const,
            norm: 8,
            valid_from: null,
            set_at: '2026-09-01T08:00:00+03:00',
            set_by_name: 'картка батареї',
            note: 'перенесено з картки',
        },
    ],
};

// «Ж-1f»: the card the owner pointed at — «(стрлк)» alone on line 2 of every
// sticker, which is what the automatic split of «Ж-1e» does to it.
const STARLINK = 'PRO-6S3P-21700-EVE50E-01 (стрлк)';

/** What the server says of that name with no setting: two lines, nothing measured. */
const AUTO_SPLIT_FIT = {
    chars: 32,
    by_scheme: false,
    problem: null,
    labels: [
        {
            kind: 'battery_spec',
            caption: 'Характеристики',
            lines: 2,
            note: 'Характеристики 58×40: 2 рядки (після «PRO-6S3P-21700-EVE50E-01»)',
        },
    ],
    setting: { break: null, font: null },
    auto_split: true,
    measured_fonts: [],
};

/** One row of the directory the second section maintains. */
const CELL: BatteryCell = {
    id: 3,
    code: 'EVE50E',
    manufacturer_code: 'eve',
    manufacturer: 'EVE',
    model: null,
    form_factor: '21700',
    chemistry: null,
    capacity_mah: null,
    nominal_voltage_mv: null,
    max_discharge_ma: null,
    datasheet_url: null,
    is_active: true,
};

beforeAll(() => {
    URL.createObjectURL = vi.fn(() => 'blob:label');
    URL.revokeObjectURL = vi.fn();
});

beforeEach(() => {
    vi.clearAllMocks();
    // The section the host opens on is remembered per browser, and this store
    // outlives one test: without the reset a test that opened «Елементи» would
    // decide where the next one starts.
    window.localStorage.clear();
    vi.mocked(directorApi.getBatteries).mockResolvedValue([BATTERY]);
    vi.mocked(directorApi.getCells).mockResolvedValue([CELL]);
    vi.mocked(directorApi.createBattery).mockResolvedValue({ status: 'success', data: { id: 9 } });
    vi.mocked(directorApi.updateBattery).mockResolvedValue({ status: 'success' });
    vi.mocked(directorApi.deleteBattery).mockResolvedValue({
        status: 'success',
        data: { name: 'PRO-6S3P', label_lines: 1, specs: 3 },
    });
    vi.mocked(staffApi.previewLabel).mockResolvedValue({
        blob: new Blob(['png'], { type: 'image/png' }),
        exact: false,
    });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
    vi.mocked(directorApi.getBatteryDetails).mockResolvedValue({
        components: [],
        bonuses: [],
        renames: [],
        usage: { work_log_shifts: 0, work_log_units: 0, specs: 3, label_lines: 1 },
    });
    vi.mocked(directorApi.getBatteryNorms).mockResolvedValue(NORMS);
    vi.mocked(directorApi.getWeightUnits).mockResolvedValue([{ id: 1, code: 'кг' }]);
    vi.mocked(directorApi.getMaterials).mockResolvedValue([]);
    vi.mocked(directorApi.getMaterialKinds).mockResolvedValue([]);
    vi.mocked(directorApi.getBatteryTitleFit).mockResolvedValue(AUTO_SPLIT_FIT);
});

function renderTab({ canManageRates = true }: { canManageRates?: boolean } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>{children}</MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <BatteriesTab
            canManage
            canManageRates={canManageRates}
            canViewWarehouse
            canManageWarehouse
        />,
        { wrapper },
    );
}

/** The same screen as seen by a holder of `view_all_logs` and nothing else. */
function renderTabReadOnly() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>{children}</MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <BatteriesTab
            canManage={false}
            canManageRates={false}
            canViewWarehouse={false}
            canManageWarehouse={false}
        />,
        { wrapper },
    );
}

/** Renders the screen and opens the card of the one battery on the list. */
async function openCard() {
    renderTab();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /PRO-6S3P/ }));
    return user;
}

/**
 * The tab became a host of two sections when the cell directory landed: the
 * catalogue is «Моделі», and «Елементи» is the dictionary the fourth field of
 * every article is picked out of.
 */
describe('the two sections of «Батареї»', () => {
    it('counts the catalogue and the cells the constructor may still build on', async () => {
        renderTab();

        await waitFor(() =>
            expect(screen.getByRole('tab', { name: /Моделі/ })).toHaveTextContent(/Моделі\s*1/),
        );
        expect(screen.getByRole('tab', { name: /Елементи/ })).toHaveTextContent(/Елементи\s*1/);
    });

    it('draws the cell directory instead of the grid once it is chosen', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('tab', { name: /Елементи/ }));

        expect(await screen.findByText('Довідник елементів')).toBeInTheDocument();
        expect(screen.getByText('EVE50E')).toBeInTheDocument();
        // A section, not a longer page: the catalogue is not below it.
        expect(screen.queryByRole('button', { name: /Нова батарея/ })).not.toBeInTheDocument();
    });
});

describe('BatteriesTab', () => {
    it('draws the preview from the article alone, as the constructor spells it', async () => {
        // Two conditions in one. The preview asks for nothing but a title — it
        // demanded a filled-in line as well until 04.09.2026, so a card with
        // its name in showed «Заповніть назву і хоча б один рядок» in the one
        // box on the screen whose whole job is showing what prints. And the
        // title it draws is now composed rather than typed: S, P and the cell
        // spell the article, and this is the assertion that the box is reading
        // the same string the save would send.
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Нова батарея/ }));
        await user.type(screen.getByLabelText(/Послідовних груп/), '6');
        await user.type(screen.getByLabelText(/Паралельних елементів/), '3');
        await user.selectOptions(screen.getByLabelText(/^Елемент$/), 'EVE50E');

        await waitFor(
            () =>
                expect(staffApi.previewLabel).toHaveBeenLastCalledWith({
                    kind: 'battery_spec',
                    title: 'PRO-6S3P-21700-EVE50E-01',
                    lines: [],
                    titleBreak: null,
                    titleFont: null,
                }),
            // The preview is debounced by 350 ms on purpose: every keystroke
            // is a different label and the answer to the one before it is
            // worthless.
            { timeout: 3000 },
        );
    });

    it('offers neither archiving nor deletion for a card that does not exist yet', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Нова батарея/ }));

        expect(screen.queryByRole('button', { name: /В архів/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Видалити/ })).not.toBeInTheDocument();
    });

    it('hides a model from foremen without asking, because nothing is lost', async () => {
        const user = await openCard();

        await user.click(screen.getByRole('button', { name: /В архів/ }));

        await waitFor(() =>
            expect(directorApi.updateBattery).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ name: 'PRO-6S3P', is_active: false }),
            ),
        );
    });

    it('asks before deleting a card with no output, and names what goes', async () => {
        const user = await openCard();

        await user.click(screen.getByRole('button', { name: /^Видалити$/ }));

        expect(await screen.findByText(/Видалити батарею «PRO-6S3P»/)).toBeInTheDocument();
        expect(
            screen.getByText(/Видалити можна лише картку, за якою не записано виробітку/),
        ).toBeInTheDocument();
        expect(screen.getByText(/«В архів»/)).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Видалити назавжди' }));

        await waitFor(() => expect(directorApi.deleteBattery).toHaveBeenCalledWith(7));
    });

    it('refuses to delete a card with recorded output and points at «В архів»', async () => {
        // «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»).
        vi.mocked(directorApi.getBatteryDetails).mockResolvedValue({
            components: [],
            bonuses: [],
            renames: [],
            usage: { work_log_shifts: 4, work_log_units: 40, specs: 3, label_lines: 1 },
        });
        const user = await openCard();
        await waitFor(() => expect(directorApi.getBatteryDetails).toHaveBeenCalled());

        await user.click(screen.getByRole('button', { name: /^Видалити$/ }));

        expect(
            await screen.findByText(
                /Є записи історії з батареєю «PRO-6S3P» \(змін із виробітком: 4\)/,
            ),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Видалити батарею «PRO-6S3P»\?/)).not.toBeInTheDocument();
        expect(directorApi.deleteBattery).not.toHaveBeenCalled();
    });

    /**
     * Every column the card owns travels on every save.
     *
     * The payload type carried five fields until 07.09.2026, so saving any card
     * — an archive shortcut included — wrote NULL over the welding norm, both
     * extra weights and all six description columns. The card in this fixture
     * has all nine unset, which is what the twelve live cards look like, and
     * the assertion is that they are SENT rather than omitted: an absent key is
     * what the server writes as NULL.
     */
    it('sends every column of the card, not the five the old form had', async () => {
        const user = await openCard();

        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        await waitFor(() =>
            expect(directorApi.updateBattery).toHaveBeenCalledWith(7, {
                name: 'PRO-6S3P',
                norm: 10,
                norm_weld: null,
                norm_valid_from: null,
                norm_weld_valid_from: null,
                weight: '1,32',
                weight_gross: null,
                weight_box: null,
                weight_unit: 'кг',
                is_active: true,
                units_per_box: 9,
                display_name: null,
                modification: null,
                options: null,
                geometry: null,
                cell_layout: null,
                video_url: null,
                wire_length_mm: null,
                balancer_length_mm: null,
                weld_strip: null,
                preferred_label_kind: 'battery_spec',
                label_title_break: null,
                label_title_font: null,
                label_lines: [{ label: 'Ємність', value: '15 Ah' }],
            }),
        );
    });

    it('says from when a norm runs, and asks for a date only once it is changed', async () => {
        // «КЯ-18»: a changed norm runs from a day; the days before keep the old one.
        const user = await openCard();

        expect(await screen.findByText('діє з 15.10.2026')).toBeInTheDocument();
        expect(screen.queryByLabelText(/Нова норма паяння діє з/)).not.toBeInTheDocument();

        const norm = screen.getByLabelText('Норма паяння (шт/зміну)');
        await user.clear(norm);
        await user.type(norm, '12');
        const since = screen.getByLabelText(/Нова норма паяння діє з/);
        // A date field takes a whole date or nothing: typed key by key it is
        // empty in between, so the value is set the way a picker sets it.
        enterDay(since, '2026-10-20');
        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        await waitFor(() =>
            expect(directorApi.updateBattery).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ norm: 12, norm_valid_from: '2026-10-20' }),
            ),
        );
    });

    it('lists the norm history, the latest «діє з» first, the seed from the start', async () => {
        const user = await openCard();

        await user.click(await screen.findByText('Історія норм (2)'));
        const rows = screen.getAllByText(
            /^(з \d\d\.\d\d\.\d{4}|від початку обліку) - норма паяння/,
        );
        expect(rows.map((row) => row.textContent)).toEqual([
            expect.stringContaining('з 15.10.2026 - норма паяння 10 шт. · Директор Тестовий'),
            expect.stringContaining('від початку обліку - норма паяння 8 шт. · картка батареї'),
        ]);
    });

    it('says «від початку обліку» under a norm whose row is the seed', async () => {
        // «КЯ-18b»: the seed runs from the floor of the record, not from a real day.
        vi.mocked(directorApi.getBatteryNorms).mockResolvedValue({
            in_force: [{ task: 'soldering' as const, norm: 8, valid_from: null }],
            history: NORMS.history.filter((row) => row.valid_from === null),
        });
        await openCard();

        expect(await screen.findByText('від початку обліку')).toBeInTheDocument();
        expect(screen.queryByText(/^діє з /)).not.toBeInTheDocument();
    });

    it('names a correction a newer dated row ends before today', async () => {
        // «КЯ-18c»: today's 10 stays; the past days' 20 is said under it.
        vi.mocked(directorApi.getBatteryNorms).mockResolvedValue({
            ...NORMS,
            in_force: [
                {
                    ...NORMS.in_force[0]!,
                    correction: { norm: 20, from: '2026-10-12', to: '2026-10-14' },
                },
            ],
        });
        await openCard();

        expect(await screen.findByText('діє з 15.10.2026')).toBeInTheDocument();
        expect(screen.getByText('виправлено: 20 з 12.10 по 14.10')).toBeInTheDocument();
    });

    it('says «від початку обліку» for a correction that runs from the floor', async () => {
        vi.mocked(directorApi.getBatteryNorms).mockResolvedValue({
            ...NORMS,
            in_force: [
                {
                    ...NORMS.in_force[0]!,
                    correction: { norm: 9, from: null, to: '2026-10-14' },
                },
            ],
        });
        await openCard();

        expect(
            await screen.findByText('виправлено: 9 від початку обліку по 14.10'),
        ).toBeInTheDocument();
    });

    it('prints no «виправлено» line when the task has no shadowed correction', async () => {
        vi.mocked(directorApi.getBatteryNorms).mockResolvedValue({
            ...NORMS,
            in_force: [{ ...NORMS.in_force[0]!, correction: null }],
        });
        await openCard();

        expect(await screen.findByText('діє з 15.10.2026')).toBeInTheDocument();
        expect(screen.queryByText(/^виправлено:/)).not.toBeInTheDocument();
    });

    it('saves the sticker size chosen on the card', async () => {
        // «Р-19»: the print tab preselects this size for the card.
        const user = await openCard();
        const select = screen.getByLabelText('Наклейка');
        expect(select).toHaveValue('battery_spec');

        await user.selectOptions(select, 'battery_small');
        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        await waitFor(() =>
            expect(directorApi.updateBattery).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ preferred_label_kind: 'battery_small' }),
            ),
        );
    });

    it('saves «не задано» as null, which the print tab reads as «ask»', async () => {
        const user = await openCard();

        await user.selectOptions(screen.getByLabelText('Наклейка'), '');
        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        await waitFor(() =>
            expect(directorApi.updateBattery).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ preferred_label_kind: null }),
            ),
        );
    });

    it('deletes nothing when the confirmation is declined', async () => {
        const user = await openCard();

        await user.click(screen.getByRole('button', { name: /^Видалити$/ }));
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(directorApi.deleteBattery).not.toHaveBeenCalled());
    });
});

/**
 * «Батареї» opens on `view_all_logs` and every route behind a card asks for
 * `manage_system`, so the two rights are not the same door.
 *
 * A screen that offers a button the server answers 403 to teaches the person
 * who pressed it that the system is broken — and it does so after they have
 * filled the card in.
 */
describe('what the catalogue offers without the right to write it', () => {
    it('does not offer to create a battery', async () => {
        renderTabReadOnly();

        expect(await screen.findByText('База батарей')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Нова батарея/ })).not.toBeInTheDocument();
    });

    it('opens a card to be read, with nothing on it that writes', async () => {
        renderTabReadOnly();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /PRO-6S3P/ }));

        // Read, and said so in the words of the right that would change it.
        expect(await screen.findByText(/Перегляд без змін/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Зберегти/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /В архів/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Видалити$/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Перейменувати/ })).not.toBeInTheDocument();
    });
});

/**
 * «БХ-2c»: a norm is a pay rule. A keeper of the cards without
 * `manage_pay_rates` edits everything but the norms, which are drawn
 * disabled with the reason, and a new card (born with its norm) is not saved.
 */
describe('the norms without the rules’ right', () => {
    it('draws both norms disabled with the reason and still saves the card', async () => {
        renderTab({ canManageRates: false });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: /PRO-6S3P/ }));

        expect(await screen.findByLabelText('Норма паяння (шт/зміну)')).toBeDisabled();
        expect(screen.getByLabelText('Норма зварювання (шт/зміну)')).toBeDisabled();
        expect(screen.getByText(NORMS_LOCKED_REASON)).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: /Зберегти/ }));
        await waitFor(() =>
            expect(directorApi.updateBattery).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ norm: 10, norm_weld: null, norm_valid_from: null }),
            ),
        );
    });

    it('does not save a new card, and says why beside the norms and the button', async () => {
        renderTab({ canManageRates: false });
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Нова батарея/ }));

        expect(screen.getByLabelText('Норма паяння (шт/зміну)')).toBeDisabled();
        expect(screen.getAllByText(NORMS_LOCKED_REASON)).toHaveLength(2);
        expect(screen.getByRole('button', { name: /Зберегти/ })).toBeDisabled();
    });

    it('keeps the norms live for a holder of both rights', async () => {
        renderTab({ canManageRates: true });
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: /PRO-6S3P/ }));

        expect(await screen.findByLabelText('Норма паяння (шт/зміну)')).toBeEnabled();
        expect(screen.getByLabelText('Норма зварювання (шт/зміну)')).toBeEnabled();
        expect(screen.queryByText(NORMS_LOCKED_REASON)).not.toBeInTheDocument();
    });
});

/**
 * «Ж-1f» (owner, 30.10.2026): the article on one line, with a custom setting
 * right on the card to shrink it or carry a few words over to the next line.
 * The break is a word clicked on the card, drawn by the
 * preview before a save. Since «Ж-1g» the narrower face is offered whenever
 * the server lists one: one line, in the widest face that holds it.
 */
describe('«Артикул на наклейці»', () => {
    async function openStarlink() {
        vi.mocked(directorApi.getBatteries).mockResolvedValue([{ ...BATTERY, name: STARLINK }]);
        renderTab();
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: /PRO-6S3P-21700/ }));
        return user;
    }

    it('puts the clicked word into the preview request as the break', async () => {
        const user = await openStarlink();

        expect(
            await screen.findByText(/Артикул друкується у два рядки - оберіть/),
        ).toBeInTheDocument();
        await user.click(screen.getByLabelText(/Перенести на другий рядок після слова/));
        await user.click(screen.getByRole('button', { name: 'PRO-6S3P-21700-EVE50E-01' }));

        expect(screen.getByRole('button', { name: 'PRO-6S3P-21700-EVE50E-01' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        await waitFor(
            () =>
                expect(staffApi.previewLabel).toHaveBeenLastCalledWith(
                    expect.objectContaining({ title: STARLINK, titleBreak: 1, titleFont: null }),
                ),
            { timeout: 3000 },
        );
        await waitFor(() =>
            expect(directorApi.getBatteryTitleFit).toHaveBeenLastCalledWith(
                STARLINK,
                { break: 1, font: null },
                // «НЛ-3b»: the saved card is asked with its id.
                BATTERY.id,
            ),
        );

        await user.click(screen.getByRole('button', { name: /Зберегти/ }));
        await waitFor(() =>
            expect(directorApi.updateBattery).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ label_title_break: 1, label_title_font: null }),
            ),
        );
    });

    it('offers the narrower face whenever the server lists one, and says the bound when chosen', async () => {
        vi.mocked(directorApi.getBatteryTitleFit).mockResolvedValue({
            ...AUTO_SPLIT_FIT,
            measured_fonts: ['C', 'B'],
        });
        const user = await openStarlink();

        const font = await screen.findByLabelText('Дрібніший шрифт, в один рядок');
        await waitFor(() => expect(font).toBeEnabled());
        expect(screen.queryByText(/ще не виміряно/)).not.toBeInTheDocument();
        expect(screen.queryByText(/з запасом ширини/)).not.toBeInTheDocument();

        await user.click(font);

        expect(
            await screen.findByText(
                'На екрані дрібніший шрифт показано з запасом ширини: на папері рядок вийде не довшим.',
            ),
        ).toBeInTheDocument();
        await waitFor(() =>
            expect(directorApi.getBatteryTitleFit).toHaveBeenLastCalledWith(
                STARLINK,
                { break: null, font: 'C' },
                BATTERY.id,
            ),
        );
    });

    it('keeps the narrower face disabled while the server lists none', async () => {
        await openStarlink();

        expect(await screen.findByLabelText('Дрібніший шрифт, в один рядок')).toBeDisabled();
    });

    it('says a refused save in the server words and keeps the card open', async () => {
        vi.mocked(directorApi.updateBattery).mockRejectedValue(
            new Error('Перший рядок 28 символів, на наклейці 58×40 входить 27'),
        );
        const user = await openStarlink();

        await user.click(screen.getByRole('button', { name: /Зберегти/ }));

        expect(
            await screen.findByText(/Перший рядок 28 символів, на наклейці 58×40 входить 27/),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Зберегти/ })).toBeInTheDocument();
    });
});
