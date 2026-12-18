import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import type { BoundFunctions, queries } from '@testing-library/react';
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
    preferred_label_kind: 'battery_spec' as const,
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
    preferred_label_kind: 'battery_small' as const,
    label_lines: [],
};

// A card nobody has chosen a sticker for: the tab asks instead of guessing.
const EIGHT_S_FOUR_P = {
    id: 9,
    name: 'PRO-8S4P-21700-EVE50E-01',
    weight: '2,40',
    units_per_box: 4,
    preferred_label_kind: null,
    label_lines: [{ position: 1, label: 'Конфігурація', value: '8S4P' }],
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
    vi.mocked(staffApi.previewLabel).mockResolvedValue({
        blob: new Blob(['png'], { type: 'image/png' }),
        exact: false,
    });
    vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([
        SIX_S_THREE_P,
        THREE_S_NINE_P,
        EIGHT_S_FOUR_P,
    ]);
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
 * The stickers are tabs since 21.08.2026, and TabPanel unmounts the ones
 * nobody is looking at -- so a form has to be opened before it exists.
 */
async function openTab(name: string) {
    await userEvent.click(await screen.findByRole('tab', { name }));
}

/** The «Наклейки на батарею» card, queried inside itself. */
type Card = BoundFunctions<typeof queries>;

/** The one battery tab since «Р-19»: both sizes, one dropdown. */
async function batteryTab(): Promise<Card> {
    await openTab('Батареї');
    const heading = await screen.findByRole('heading', { name: 'Наклейки на батарею' });
    const card = within(heading.parentElement!);
    await waitFor(() =>
        expect(card.getByRole('option', { name: SIX_S_THREE_P.name })).toBeInTheDocument(),
    );
    return card;
}

const sizeButton = (card: Card, name: RegExp) => card.getByRole('button', { name });

describe('the battery list the print forms offer', () => {
    it('comes from the plant catalogue, not from a literal in the code', async () => {
        // It used to be BATTERY_TYPES = ['6s3p', '3s9p'], so every battery the
        // plant added afterwards could not be printed at all.
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();
        expect(card.getByRole('option', { name: THREE_S_NINE_P.name })).toBeInTheDocument();
        expect(card.getByRole('option', { name: EIGHT_S_FOUR_P.name })).toBeInTheDocument();
    });

    it('says where cards are made rather than showing an empty dropdown', async () => {
        vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([]);
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        // In both battery tabs, not once in the middle of the column: both
        // are equally unusable without a card to print from.
        for (const name of ['Батареї', 'Коробки']) {
            await openTab(name);
            expect(await screen.findByText(/Жодної батареї не заведено/)).toBeInTheDocument();
        }
    });
});

describe('one «Батареї» tab, the size from the card («Р-19»)', () => {
    it('no longer offers a tab of its own for the big sticker', async () => {
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        await screen.findByRole('tab', { name: 'Батареї' });
        expect(screen.queryByRole('tab', { name: 'Великі наклейки' })).not.toBeInTheDocument();
    });

    it('preselects the small sticker a card asks for and prints it by the card id', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();
        await user.selectOptions(card.getByLabelText('Батарея'), '8');

        expect(sizeButton(card, /Мала 65 × 20/)).toHaveAttribute('aria-pressed', 'true');
        expect(sizeButton(card, /Велика 58 × 40/)).toHaveAttribute('aria-pressed', 'false');
        expect(card.getByText(/Розмір - з картки батареї/)).toBeInTheDocument();

        await user.click(card.getByRole('button', { name: /Друкувати малі наклейки/ }));

        await waitFor(() => expect(staffApi.printBatteryLabels).toHaveBeenCalledTimes(1));
        const [batteryId] = vi.mocked(staffApi.printBatteryLabels).mock.calls[0]!;
        expect(batteryId).toBe(8);
        expect(staffApi.printBatterySpecLabels).not.toHaveBeenCalled();
    });

    it('preselects the big sticker a card asks for', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();
        await user.selectOptions(card.getByLabelText('Батарея'), '7');

        expect(sizeButton(card, /Велика 58 × 40/)).toHaveAttribute('aria-pressed', 'true');
        expect(card.getByRole('button', { name: /Друкувати великі наклейки/ })).toBeInTheDocument();
        expect(card.queryByRole('button', { name: /Друкувати малі/ })).not.toBeInTheDocument();
    });

    it('asks, and says where to set it for good, when the card does not say', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();
        await user.selectOptions(card.getByLabelText('Батарея'), '9');

        expect(sizeButton(card, /Мала 65 × 20/)).toHaveAttribute('aria-pressed', 'false');
        expect(sizeButton(card, /Велика 58 × 40/)).toHaveAttribute('aria-pressed', 'false');
        expect(card.getByText(/розмір наклейки не задано/)).toBeInTheDocument();
        expect(card.getByText(/розділ «Батареї» → «Наклейка»/)).toBeInTheDocument();
        // Nothing to print until a size is chosen: a guessed size is a roll
        // of the wrong sticker.
        expect(card.queryByRole('button', { name: /Друкувати/ })).not.toBeInTheDocument();

        await user.click(sizeButton(card, /Велика 58 × 40/));
        await user.click(card.getByRole('button', { name: /Друкувати великі наклейки/ }));

        await waitFor(() => expect(staffApi.printBatterySpecLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printBatterySpecLabels).toHaveBeenCalledWith(9, 1, null);
    });

    it('re-reads the size on every pick, so a hand-changed size does not ride along', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();
        await user.selectOptions(card.getByLabelText('Батарея'), '8');
        await user.click(sizeButton(card, /Велика 58 × 40/));
        expect(sizeButton(card, /Велика 58 × 40/)).toHaveAttribute('aria-pressed', 'true');

        await user.selectOptions(card.getByLabelText('Батарея'), '9');

        expect(sizeButton(card, /Велика 58 × 40/)).toHaveAttribute('aria-pressed', 'false');
        expect(sizeButton(card, /Мала 65 × 20/)).toHaveAttribute('aria-pressed', 'false');
    });

    it('draws no size choice before a battery is picked', async () => {
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();

        expect(card.queryByRole('button', { name: /Мала 65 × 20/ })).not.toBeInTheDocument();
    });
});

describe('the battery dropdown: search and the makers («Р-19» with «Р-3»)', () => {
    // Two cards on EVE cells, one named by hand with no cell at all.
    const onMakers = () =>
        vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([
            { ...SIX_S_THREE_P, cell_code: 'EVE50E', manufacturer: 'Eve Energy' },
            { ...THREE_S_NINE_P, cell_code: 'EVE50E', manufacturer: 'Eve Energy' },
            { ...EIGHT_S_FOUR_P, cell_code: null, manufacturer: null },
        ]);

    const headings = (card: Card) =>
        [...card.getByLabelText('Батарея').querySelectorAll('optgroup')].map((group) =>
            group.getAttribute('label'),
        );

    it('files the batteries under their makers, the cell-less ones last', async () => {
        onMakers();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();

        expect(headings(card)).toEqual(['Eve Energy', 'Інші']);
    });

    it('draws no heading when every battery sits under one', async () => {
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);

        const card = await batteryTab();

        expect(headings(card)).toEqual([]);
    });

    it('narrows the list by a piece of the article', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);
        const card = await batteryTab();

        await user.type(card.getByLabelText('Пошук батареї'), '3s9p');

        expect(card.getByRole('option', { name: THREE_S_NINE_P.name })).toBeInTheDocument();
        expect(card.queryByRole('option', { name: SIX_S_THREE_P.name })).not.toBeInTheDocument();
    });

    it('finds a battery by its maker', async () => {
        const user = userEvent.setup();
        onMakers();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);
        const card = await batteryTab();

        await user.type(card.getByLabelText('Пошук батареї'), 'energy');

        expect(card.getByRole('option', { name: SIX_S_THREE_P.name })).toBeInTheDocument();
        expect(card.queryByRole('option', { name: EIGHT_S_FOUR_P.name })).not.toBeInTheDocument();
    });

    it('keeps the picked battery in the list whatever is typed after the pick', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);
        const card = await batteryTab();
        await user.selectOptions(card.getByLabelText('Батарея'), '8');

        await user.type(card.getByLabelText('Пошук батареї'), '6s3p');

        expect(card.getByLabelText('Батарея')).toHaveValue('8');
        expect(card.getByRole('option', { name: SIX_S_THREE_P.name })).toBeInTheDocument();
        expect(sizeButton(card, /Мала 65 × 20/)).toHaveAttribute('aria-pressed', 'true');
    });

    it('says so when nothing matches, rather than showing an empty dropdown', async () => {
        const user = userEvent.setup();
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);
        const card = await batteryTab();

        await user.type(card.getByLabelText('Пошук батареї'), 'samsung');

        expect(card.getByText(/За запитом «samsung» батарей немає/)).toBeInTheDocument();
    });
});

describe('the big battery label', () => {
    it('warns above the button when the name may not fit, and the button still prints («НЛ-3a»)', async () => {
        const user = userEvent.setup();
        const warning =
            'Назва може не влізти на наклейку 58×40: у режимі «Шрифт принтера» літери різної ширини.';
        renderWithProviders(
            <BatterySpecPrintForm
                battery={{
                    ...SIX_S_THREE_P,
                    fit_warnings: { battery_spec: warning, battery_small: null, box: null },
                }}
            />,
        );

        expect(screen.getByTestId('fit-warning')).toHaveTextContent(`Увага. ${warning}`);
        await user.click(screen.getByRole('button', { name: /Друкувати великі наклейки/ }));
        await waitFor(() => expect(staffApi.printBatterySpecLabels).toHaveBeenCalledTimes(1));
    });

    it('says nothing over a name that fits', () => {
        renderWithProviders(
            <BatterySpecPrintForm
                battery={{
                    ...SIX_S_THREE_P,
                    fit_warnings: { battery_spec: null, battery_small: null, box: null },
                }}
            />,
        );
        expect(screen.queryByTestId('fit-warning')).toBeNull();
    });

    it('offers only the lines that carry a value', () => {
        renderWithProviders(<BatterySpecPrintForm battery={SIX_S_THREE_P} />);

        expect(screen.getByText('Конфігурація')).toBeInTheDocument();
        expect(screen.getByText('Ємність')).toBeInTheDocument();
        // An empty value never prints, so a switch for it would do nothing.
        expect(screen.queryByText('Елементи')).not.toBeInTheDocument();
    });

    it('prints every line when nothing was switched off', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BatterySpecPrintForm battery={SIX_S_THREE_P} />);

        await user.click(screen.getByRole('button', { name: /Друкувати великі наклейки/ }));

        await waitFor(() => expect(staffApi.printBatterySpecLabels).toHaveBeenCalledTimes(1));
        // null, not [1, 2]: «everything the card has» is not the same list as
        // «what happened to be filled in when this screen loaded».
        expect(staffApi.printBatterySpecLabels).toHaveBeenCalledWith(7, 1, null);
    });

    it('leaves a line off one run by sending the positions it kept', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BatterySpecPrintForm battery={SIX_S_THREE_P} />);

        await user.click(screen.getByRole('switch', { name: /Ємність/ }));
        await user.click(screen.getByRole('button', { name: /Друкувати великі наклейки/ }));

        await waitFor(() => expect(staffApi.printBatterySpecLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printBatterySpecLabels).toHaveBeenCalledWith(7, 1, [1]);
    });

    it('says so when the card has no line filled in', () => {
        renderWithProviders(
            <BatterySpecPrintForm battery={{ ...SIX_S_THREE_P, label_lines: [] }} />,
        );

        expect(screen.getByText(/не заповнено жодного рядка/)).toBeInTheDocument();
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

        expect(screen.getByText(/100 батарей по 9 у коробці - 12 наклейок/)).toBeInTheDocument();
        expect(screen.getByText('11 × «Кількість: 9»')).toBeInTheDocument();
        expect(screen.getByText('1 × «Кількість: 1»')).toBeInTheDocument();
    });

    it('has no remainder label when the order divides evenly', async () => {
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[SIX_S_THREE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '7');
        await user.type(screen.getByLabelText(/Всього батарей/), '99');

        expect(screen.getByText(/99 батарей по 9 у коробці - 11 наклейок/)).toBeInTheDocument();
        expect(screen.queryByText(/× «Кількість: 1»/)).not.toBeInTheDocument();
    });

    it('draws the box that is actually going to be printed, not the field', async () => {
        // «5 по 6» is one box holding five. The split under the fields said
        // «1 × Кількість: 5» while the picture said «Кількість: 6» — the number
        // from the field, which no label in that run will carry.
        const user = userEvent.setup();
        renderWithProviders(<BoxPrintForm batteries={[THREE_S_NINE_P]} />);

        await user.selectOptions(screen.getByLabelText('Батарея', { selector: 'select' }), '8');
        await user.type(screen.getByLabelText(/Всього батарей/), '5');

        expect(screen.getByText('1 × «Кількість: 5»')).toBeInTheDocument();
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

        expect(screen.getByText(/Остання, неповна, буде з написом «Кількість: 1»/)).toBeVisible();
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

        expect(screen.getByText(/3 батареї по 6 у коробці - 1 наклейка/)).toBeInTheDocument();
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
