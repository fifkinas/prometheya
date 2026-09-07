import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import BatteriesTab from './BatteriesTab';
import { directorApi, type BatteryCell, type BatteryConfig } from '@/api/director.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getBatteries: vi.fn(),
        createBattery: vi.fn(),
        updateBattery: vi.fn(),
        deleteBattery: vi.fn(),
        getCells: vi.fn(),
    },
}));

vi.mock('@/api/staff.api', () => ({ staffApi: { previewLabel: vi.fn() } }));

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
    label_lines: [{ label: 'Ємність', value: '15 Ah' }],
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
    vi.mocked(directorApi.createBattery).mockResolvedValue({ status: 'success' });
    vi.mocked(directorApi.updateBattery).mockResolvedValue({ status: 'success' });
    vi.mocked(directorApi.deleteBattery).mockResolvedValue({
        status: 'success',
        data: { name: 'PRO-6S3P', label_lines: 1, specs: 3 },
    });
    vi.mocked(staffApi.previewLabel).mockResolvedValue(new Blob(['png'], { type: 'image/png' }));
});

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<BatteriesTab canManage />, { wrapper });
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
    it('draws the preview from a name alone, while the card is still being typed', async () => {
        // The old condition also demanded a filled-in value on some line, so a
        // card with its name in showed «Заповніть назву і хоча б один рядок»
        // — the one box on the screen whose whole job is showing what prints.
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Нова батарея/ }));
        await user.clear(screen.getByLabelText(/Назва/));
        await user.type(screen.getByLabelText(/Назва/), 'PRO-НОВА');

        await waitFor(
            () =>
                expect(staffApi.previewLabel).toHaveBeenLastCalledWith({
                    kind: 'battery_spec',
                    title: 'PRO-НОВА',
                    lines: [],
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

    it('asks before deleting, names what goes, and says past output stays', async () => {
        const user = await openCard();

        await user.click(screen.getByRole('button', { name: /^Видалити$/ }));

        expect(await screen.findByText(/Видалити батарею «PRO-6S3P»/)).toBeInTheDocument();
        expect(screen.getByText(/Виробіток за минулі зміни залишиться/)).toBeInTheDocument();
        expect(screen.getByText(/«В архів»/)).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Видалити назавжди' }));

        await waitFor(() => expect(directorApi.deleteBattery).toHaveBeenCalledWith(7));
    });

    it('deletes nothing when the confirmation is declined', async () => {
        const user = await openCard();

        await user.click(screen.getByRole('button', { name: /^Видалити$/ }));
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(directorApi.deleteBattery).not.toHaveBeenCalled());
    });
});
