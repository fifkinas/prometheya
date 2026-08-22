import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import BatterySpecPrintForm from './BatterySpecPrintForm';
import BoxPrintForm from './BoxPrintForm';
import PrintPanel from './PrintPanel';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getPrintableBatteries: vi.fn(),
        printWorkerLabels: vi.fn(),
        printTraineeLabels: vi.fn(),
        printBatteryLabels: vi.fn(),
        printBatterySpecLabels: vi.fn(),
        printBoxLabels: vi.fn(),
        previewLabel: vi.fn(),
    },
}));

vi.mock('@/features/foreman/api/foremanQueries', () => ({
    useWorkersQuery: () => ({ data: [] }),
}));

const SIX_S_THREE_P = {
    id: 7,
    name: 'PRO-6S3P-21700-EVE50E-01',
    weight: '1,32',
    units_per_box: 9,
    label_lines: [
        { position: 1, label: 'Конфігурація', value: '6S3P' },
        { position: 2, label: 'Ємність', value: '15 Ah' },
        // Nothing typed: not printed, and so not offered as a switch either.
        { position: 3, label: 'Елементи', value: '' },
    ],
};

const THREE_S_NINE_P = {
    id: 8,
    name: 'PRO-3S9P-21700-EVE50E-01',
    weight: '1,95',
    units_per_box: 6,
    label_lines: [],
};

function renderWithProviders(node: ReactNode) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<>{node}</>, { wrapper });
}

// jsdom has no object URLs, and every one of these forms carries a live
// preview. Counting the calls also proves the preview never reaches a printer.
let objectUrls = 0;
beforeAll(() => {
    URL.createObjectURL = vi.fn(() => `blob:label-${++objectUrls}`);
    URL.revokeObjectURL = vi.fn();
});

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.previewLabel).mockResolvedValue(new Blob(['png'], { type: 'image/png' }));
    vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([SIX_S_THREE_P, THREE_S_NINE_P]);
    vi.mocked(staffApi.printBatteryLabels).mockResolvedValue({ status: 'success', message: 'ok' });
    vi.mocked(staffApi.printBatterySpecLabels).mockResolvedValue({
        status: 'success',
        message: 'ok',
    });
    vi.mocked(staffApi.printBoxLabels).mockResolvedValue({
        status: 'success',
        message: 'ok',
        labels: 12,
        date_str: '08.2026',
        runs: [],
    });
});

/**
 * The five stickers are five tabs since 21.08.2026, and TabPanel unmounts the
 * ones nobody is looking at -- so a form has to be opened before it exists.
 */
async function openTab(name: string) {
    await userEvent.click(await screen.findByRole('tab', { name }));
}

/** The three battery forms all label their dropdown «Батарея». */
async function smallLabelCard() {
    await openTab('Батареї');
    const heading = await screen.findByRole('heading', { name: 'Маленькі етикетки батарей' });
    return within(heading.parentElement!);
}

describe('the battery list the print forms offer', () => {
    it('comes from the plant catalogue, not from a literal in the code', async () => {
        // It used to be BATTERY_TYPES = ['6s3p', '3s9p'], so every battery the
        // plant added afterwards could not be printed at all.
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await smallLabelCard();
        await waitFor(() =>
            expect(card.getByRole('option', { name: SIX_S_THREE_P.name })).toBeInTheDocument(),
        );
        expect(card.getByRole('option', { name: THREE_S_NINE_P.name })).toBeInTheDocument();
    });

    it('sends the card id, so the name and the weight are read from the row', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await smallLabelCard();
        await waitFor(() =>
            expect(card.getByRole('option', { name: SIX_S_THREE_P.name })).toBeInTheDocument(),
        );
        await user.selectOptions(card.getByLabelText('Батарея'), '7');
        await user.click(card.getByRole('button', { name: /Друкувати батареї/ }));

        await waitFor(() => expect(staffApi.printBatteryLabels).toHaveBeenCalledTimes(1));
        const [batteryId] = vi.mocked(staffApi.printBatteryLabels).mock.calls[0]!;
        expect(batteryId).toBe(7);
    });

    it('says where cards are made rather than showing an empty dropdown', async () => {
        vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([]);
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        // In every battery tab, not once in the middle of the column: all
        // three forms are equally unusable without a card to print from.
        for (const name of ['Батареї', 'Великі наклейки', 'Коробки']) {
            await openTab(name);
            expect(await screen.findByText(/Жодної батареї не заведено/)).toBeInTheDocument();
        }
    });
});

describe('the big battery label', () => {
    it('offers only the lines that carry a value', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BatterySpecPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');

        expect(screen.getByText('Конфігурація')).toBeInTheDocument();
        expect(screen.getByText('Ємність')).toBeInTheDocument();
        // An empty value never prints, so a switch for it would do nothing.
        expect(screen.queryByText('Елементи')).not.toBeInTheDocument();
    });

    it('prints every line when nothing was switched off', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BatterySpecPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.click(screen.getByRole('button', { name: /Друкувати великі наклейки/ }));

        await waitFor(() => expect(staffApi.printBatterySpecLabels).toHaveBeenCalledTimes(1));
        // null, not [1, 2]: «everything the card has» is not the same list as
        // «what happened to be filled in when this screen loaded».
        expect(staffApi.printBatterySpecLabels).toHaveBeenCalledWith(7, 1, null);
    });

    it('leaves a line off one run by sending the positions it kept', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BatterySpecPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.click(screen.getByRole('switch', { name: /Ємність/ }));
        await user.click(screen.getByRole('button', { name: /Друкувати великі наклейки/ }));

        await waitFor(() => expect(staffApi.printBatterySpecLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printBatterySpecLabels).toHaveBeenCalledWith(7, 1, [1]);
    });
});

describe('the box labels', () => {
    it('takes the number in a box from the card and lets it be changed', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[SIX_S_THREE_P, THREE_S_NINE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        expect(screen.getByLabelText(/У коробці/)).toHaveValue('9');

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '8');
        expect(screen.getByLabelText(/У коробці/)).toHaveValue('6');
    });

    it("shows the owner's own example before anything is printed", async () => {
        // 100 batteries at 9 to a box is eleven boxes of nine and one of one.
        // Counting that off the stack coming out of the printer is too late.
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.type(screen.getByLabelText(/Всього батарей/), '100');

        expect(screen.getByText(/100 батарей по 9 у коробці — 12 наклейок/)).toBeInTheDocument();
        expect(screen.getByText('11 × «У коробці: 9 шт»')).toBeInTheDocument();
        expect(screen.getByText('1 × «У коробці: 1 шт»')).toBeInTheDocument();
    });

    it('has no remainder label when the order divides evenly', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.type(screen.getByLabelText(/Всього батарей/), '99');

        expect(screen.getByText(/99 батарей по 9 у коробці — 11 наклейок/)).toBeInTheDocument();
        expect(screen.queryByText(/× «У коробці: 1 шт»/)).not.toBeInTheDocument();
    });

    it('draws the box that is actually going to be printed, not the field', async () => {
        // «5 по 6» is one box holding five. The split under the fields said
        // «1 × У коробці: 5 шт» while the picture said «У коробці: 6 шт» —
        // the number from the field, which no label in that run will carry.
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[THREE_S_NINE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '8');
        await user.type(screen.getByLabelText(/Всього батарей/), '5');

        expect(screen.getByText('1 × «У коробці: 5 шт»')).toBeInTheDocument();
        await waitFor(
            () =>
                expect(staffApi.previewLabel).toHaveBeenLastCalledWith(
                    expect.objectContaining({ kind: 'box', batteryId: 8, unitsPerBox: 5 }),
                ),
            { timeout: 3000 },
        );
    });

    it('draws the full box, and says in words what the last one will say', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.type(screen.getByLabelText(/Всього батарей/), '100');

        expect(
            screen.getByText(/Остання, неповна, буде з написом «У коробці: 1 шт»/),
        ).toBeVisible();
        await waitFor(
            () =>
                expect(staffApi.previewLabel).toHaveBeenLastCalledWith(
                    expect.objectContaining({ unitsPerBox: 9 }),
                ),
            { timeout: 3000 },
        );
    });

    it('counts one label as one label', async () => {
        // «1 наклейок» is what a single box used to be called.
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[THREE_S_NINE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '8');
        await user.type(screen.getByLabelText(/Всього батарей/), '3');

        expect(screen.getByText(/3 батареї по 6 у коробці — 1 наклейка/)).toBeInTheDocument();
    });

    it('sends the total, not the boxes, in the mode that does the arithmetic', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.type(screen.getByLabelText(/Всього батарей/), '100');
        await user.click(screen.getByRole('button', { name: /Друкувати наклейки на коробки/ }));

        await waitFor(() => expect(staffApi.printBoxLabels).toHaveBeenCalledTimes(1));
        const payload = vi.mocked(staffApi.printBoxLabels).mock.calls[0]![0];
        expect(payload.totalUnits).toBe(100);
        expect(payload.unitsPerBox).toBe(9);
        expect(payload.boxes).toBeUndefined();
    });

    it('sends a plain box count in the other mode', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.click(screen.getByRole('button', { name: 'Однакові коробки' }));
        await user.clear(screen.getByLabelText(/Коробок/));
        await user.type(screen.getByLabelText(/Коробок/), '4');
        await user.click(screen.getByRole('button', { name: /Друкувати наклейки на коробки/ }));

        await waitFor(() => expect(staffApi.printBoxLabels).toHaveBeenCalledTimes(1));
        const payload = vi.mocked(staffApi.printBoxLabels).mock.calls[0]![0];
        expect(payload.boxes).toBe(4);
        expect(payload.totalUnits).toBeUndefined();
    });
});
