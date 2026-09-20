import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyProduction } from '@/api/authService';
import { ApiError } from '@/api/client';
import type { LabelSweepResult } from '@/api/production.api';
import { ConfirmProvider } from '@/components/ui';

import { MyLabelsBlock } from './MyLabelsBlock';

vi.mock('@/api/authService', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/authService')>();
    return {
        ...actual,
        authApi: {
            ...actual.authApi,
            getMyProduction: vi.fn(),
            discardMyLabels: vi.fn(),
        },
    };
});

const read = vi.mocked(authApi.getMyProduction);
const bin = vi.mocked(authApi.discardMyLabels);

/** The day «Дані за день» is showing, and the day every sentence below names. */
const DAY = '2026-09-18';

/** Three numbers off the roll that no bench has read. */
const THREE = ['0000000017', '0000000025', '0000000033'];

/** One day as the profile read answers it; only the paper half varies. */
const dayOf = (
    labels: Partial<MyProduction['labels']> = {},
    over: Partial<MyProduction> = {},
): MyProduction => ({
    date: DAY,
    counts: { printed: 0, assembled: 0, welded: 0, soldered: 0, tested_ok: 0, tested_defect: 0 },
    printed_by_battery: [],
    labels: {
        printed: 0,
        scanned: 0,
        discarded: 0,
        erased: 0,
        unused: 0,
        unused_serials: [],
        ...labels,
    },
    events: [],
    norm: { percent: null, without_norm: 0, source: 'scans', tasks: [] },
    ...over,
});

const sweep = (over: Partial<LabelSweepResult> = {}): LabelSweepResult => ({
    serials: [],
    by_battery: [],
    blocked_scanned: 0,
    blocked_owed: 0,
    ...over,
});

function renderBlock() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ConfirmProvider>{children}</ConfirmProvider>
        </QueryClientProvider>
    );
    return render(<MyLabelsBlock day={DAY} />, { wrapper });
}

/** The line a name stands on, so the name and the figure beside it are read together. */
const lineOf = (name: string): HTMLElement => screen.getByText(name).closest('li') as HTMLElement;

/** Opens the picker on a day that has three unread numbers on it. */
async function openPicker(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole('button', { name: 'Вибрати, що викинути' }));
}

beforeEach(() => {
    vi.clearAllMocks();
    read.mockResolvedValue(dayOf());
    bin.mockResolvedValue(sweep());
});

describe('MyLabelsBlock', () => {
    it('stays silent when the day’s answer never arrives', async () => {
        read.mockRejectedValue(new Error('мережа'));
        renderBlock();

        await waitFor(() => expect(read).toHaveBeenCalledWith(DAY));

        // One request feeds this block and «Виробництво за сканами» below it,
        // and the error card belongs to that one: two red cards on one failure
        // would read as two faults.
        expect(screen.queryByRole('heading', { name: 'Етикетки виробів' })).toBeNull();
    });

    it('says nothing about a day on which nothing was printed', async () => {
        read.mockResolvedValue(dayOf({ printed: 0 }));
        const { unmount } = renderBlock();
        await waitFor(() => expect(read).toHaveBeenCalledWith(DAY));

        expect(screen.queryByRole('heading', { name: 'Етикетки виробів' })).toBeNull();
        unmount();

        // The same wiring with paper on it draws the block, so the silence above
        // is the rule and not a render that failed quietly.
        read.mockResolvedValue(dayOf({ printed: 4, scanned: 4 }));
        renderBlock();

        expect(
            await screen.findByRole('heading', { name: 'Етикетки виробів' }),
        ).toBeInTheDocument();
    });

    it('names the paper of the day and only the fates that happened', async () => {
        read.mockResolvedValue(
            dayOf({ printed: 12, scanned: 7, unused: 3, discarded: 2, unused_serials: THREE }),
        );
        renderBlock();

        // «Надруковано» is the whole roll: a binned or erased label keeps its
        // place in it, so the slices add up to it and never past it.
        expect(await screen.findByText('12')).toBeInTheDocument();
        expect(within(lineOf('Відскановано на збиранні')).getByText('7')).toBeInTheDocument();
        expect(within(lineOf('Не відскановано')).getByText('3')).toBeInTheDocument();
        expect(within(lineOf('Викинуто')).getByText('2')).toBeInTheDocument();
        // Nothing was erased, and «Стерто назавжди 0» is a fact nobody asked for.
        expect(screen.queryByText('Стерто назавжди')).toBeNull();
    });

    it('ticks the whole handful when the picker opens, because that is why it opened', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 2, unused: 3, unused_serials: THREE }));
        renderBlock();

        await openPicker(user);

        expect(screen.getByText('Обрано 3 з 3')).toBeInTheDocument();
        const boxes = screen.getAllByRole<HTMLInputElement>('checkbox');
        expect(boxes).toHaveLength(3);
        expect(boxes.every((box) => box.checked)).toBe(true);
    });

    it('takes the whole handful off and puts it back with one button', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 2, unused: 3, unused_serials: THREE }));
        renderBlock();

        await openPicker(user);
        await user.click(screen.getByRole('button', { name: 'Зняти всі' }));

        expect(screen.getByText('Обрано 0 з 3')).toBeInTheDocument();
        // Nothing chosen is nothing to bin, and the red button says so by being
        // unpressable rather than by refusing after the press.
        expect(screen.getByRole('button', { name: 'Викинути 0 етикеток' })).toBeDisabled();

        await user.click(screen.getByRole('button', { name: 'Позначити всі' }));

        expect(screen.getByText('Обрано 3 з 3')).toBeInTheDocument();
    });

    it('sends the numbers still ticked, not the day’s whole handful', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 2, unused: 3, unused_serials: THREE }));
        bin.mockResolvedValue(sweep({ discarded: 2, serials: ['0000000017', '0000000033'] }));
        renderBlock();

        await openPicker(user);
        // The middle sticker went onto a holder after the list was drawn.
        await user.click(screen.getByLabelText('0000000025'));

        expect(screen.getByText('Обрано 2 з 3')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Викинути 2 етикетки' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Викинути 2 етикетки' }));

        expect(bin).toHaveBeenCalledWith(DAY, ['0000000017', '0000000033']);
    });

    it('says what will stop working, and names the day, before anything is binned', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 2, unused: 3, unused_serials: THREE }));
        renderBlock();

        await openPicker(user);
        await user.click(screen.getByRole('button', { name: 'Викинути 3 етикетки' }));

        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText(/Це ваші етикетки за 18\.09\.2026/)).toBeInTheDocument();
        expect(
            within(dialog).getByText(/Після цього їхні номери не прийме жоден стіл/),
        ).toBeInTheDocument();
        expect(
            within(dialog).getByText(/Повернути номер може бригадир у панелі/),
        ).toBeInTheDocument();
        // No typed word: the bin is not a delete, and a box asked for on an act
        // a foreman can undo teaches people to type past it.
        expect(within(dialog).queryByRole('textbox')).toBeNull();

        await user.click(within(dialog).getByRole('button', { name: 'Скасувати' }));

        expect(bin).not.toHaveBeenCalled();
    });

    it('says how many went into the bin, in the server’s own count', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 2, unused: 3, unused_serials: THREE }));
        bin.mockResolvedValue(sweep({ discarded: 3, serials: THREE }));
        renderBlock();

        await openPicker(user);
        await user.click(screen.getByRole('button', { name: 'Викинути 3 етикетки' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Викинути 3 етикетки' }));

        expect(await screen.findByRole('status')).toHaveTextContent('Викинуто 3 етикетки.');
        // The answer closes the picker: the numbers it held are no longer the
        // person's to choose from.
        expect(screen.queryByText('Обрано 3 з 3')).toBeNull();
    });

    it('counts the numbers it sent when the server names none', async () => {
        const user = userEvent.setup();
        const two = THREE.slice(0, 2);
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 3, unused: 2, unused_serials: two }));
        bin.mockResolvedValue(sweep({ serials: two }));
        renderBlock();

        await openPicker(user);
        await user.click(screen.getByRole('button', { name: 'Викинути 2 етикетки' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Викинути 2 етикетки' }));

        expect(await screen.findByRole('status')).toHaveTextContent('Викинуто 2 етикетки.');
    });

    it('names the cause in the server’s own words when the bin refuses', async () => {
        const user = userEvent.setup();
        const sentence = 'Етикетку 0000000017 вже відсканували на столі збирання.';
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 2, unused: 3, unused_serials: THREE }));
        bin.mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderBlock();

        await openPicker(user);
        await user.click(screen.getByRole('button', { name: 'Викинути 3 етикетки' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Викинути 3 етикетки' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
    });

    it('lists what the day’s paper was printed for, model by model', async () => {
        read.mockResolvedValue(
            dayOf(
                { printed: 9, scanned: 9 },
                {
                    printed_by_battery: [
                        { battery_id: 3, battery_name: 'ПА-48', count: 5 },
                        { battery_id: 9, battery_name: 'ПА-96', count: 4 },
                    ],
                },
            ),
        );
        renderBlock();

        expect(await screen.findByText('Надруковано за моделями')).toBeInTheDocument();
        expect(within(lineOf('ПА-48')).getByText('5 шт.')).toBeInTheDocument();
        expect(within(lineOf('ПА-96')).getByText('4 шт.')).toBeInTheDocument();
    });

    it('closes the picker without binning anything', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(dayOf({ printed: 5, scanned: 2, unused: 3, unused_serials: THREE }));
        renderBlock();

        await openPicker(user);
        await user.click(screen.getByRole('button', { name: 'Скасувати' }));

        expect(screen.queryByRole('checkbox')).toBeNull();
        expect(screen.getByRole('button', { name: 'Вибрати, що викинути' })).toBeInTheDocument();
        expect(bin).not.toHaveBeenCalled();
    });
});
