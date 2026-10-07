import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type DiscardedLabels,
    type ErasedLabels,
    type LabelSweepResult,
} from '@/api/production.api';
import { ConfirmProvider } from '@/components/ui';

import LabelBinCard from './LabelBinCard';
import { emptyDiscarded, emptyErasable, emptyErased } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getDiscarded: vi.fn(),
            getErased: vi.fn(),
            getErasable: vi.fn(),
            restorePrinted: vi.fn(),
            erasePrinted: vi.fn(),
        },
    };
});

const bin = vi.mocked(productionApi.getDiscarded);
const tombstone = vi.mocked(productionApi.getErased);
const dry = vi.mocked(productionApi.getErasable);
const restore = vi.mocked(productionApi.restorePrinted);
const erase = vi.mocked(productionApi.erasePrinted);

type BinGroup = DiscardedLabels['groups'][number];
type BinnedRow = BinGroup['labels'][number];
type ErasedRow = ErasedLabels['labels'][number];

/** One number off the roll, as both lists carry it. */
const label = (serial: string, over: Partial<BinnedRow> = {}): BinnedRow => ({
    serial,
    battery_id: 3,
    battery_name: 'ПА-48',
    printed_at: '2026-09-01T07:30:00+00:00',
    worker_id: 51,
    worker_name: 'Коваленко Олег',
    ...over,
});

/** One press of «Викинути»: everything somebody binned at one moment. */
const sweep = (over: Partial<BinGroup> = {}): BinGroup => ({
    discarded_at: '2026-09-12T11:05:00+00:00',
    discarded_by_name: 'Мельник Ігор',
    count: 2,
    labels: [label('0000000017'), label('0000000025')],
    ...over,
});

const erasedRow = (over: Partial<ErasedRow> = {}): ErasedRow => ({
    ...label('0000000033'),
    discarded_at: '2026-09-05T06:12:00+00:00',
    discarded_by_name: 'Мельник Ігор',
    erased_at: '2026-09-12T11:05:00+00:00',
    erased_by_name: 'Шевченко Ірина',
    reprints: 0,
    ...over,
});

const sweepResult = (over: Partial<LabelSweepResult> = {}): LabelSweepResult => ({
    serials: [],
    by_battery: [],
    blocked_scanned: 0,
    blocked_owed: 0,
    ...over,
});

function renderCard(canErase = true) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ConfirmProvider>{children}</ConfirmProvider>
        </QueryClientProvider>
    );
    return render(<LabelBinCard canErase={canErase} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    // The card opens on «Тиждень», so the range it asks for is arithmetic on
    // the plant's own day — pin the day and the arithmetic is readable.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-20T09:00:00Z'));
    bin.mockResolvedValue(emptyDiscarded());
    tombstone.mockResolvedValue(emptyErased());
    dry.mockResolvedValue(emptyErasable());
});

afterEach(() => {
    vi.useRealTimers();
});

describe('LabelBinCard', () => {
    it('opens on the seven days ending today and counts them on the discard clock', async () => {
        renderCard();

        expect(
            await screen.findByText(
                'Період рахується за днем, коли етикетку викинули або стерли, а не за днем друку.',
            ),
        ).toBeInTheDocument();
        expect(bin).toHaveBeenCalledWith('2026-09-14', '2026-09-20');
        expect(tombstone).toHaveBeenCalledWith('2026-09-14', '2026-09-20');
        // Two dry runs: one over the range on screen, one over whatever the
        // server itself considers old enough.
        expect(dry).toHaveBeenCalledWith('2026-09-14', '2026-09-20');
        expect(dry).toHaveBeenCalledWith();
    });

    it('says what each of the two acts does before offering either', async () => {
        renderCard();

        expect(
            await screen.findByText(
                /Повернути номер у роботу можна будь-коли кнопкою «Повернути» — доки його не стерли назавжди\./,
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                /Стерти можна лише те, що викинули понад 7 днів тому і жодного разу не сканували; решта лишається у «Викинутих»\./,
            ),
        ).toBeInTheDocument();
    });

    it('names who may erase, and asks the server nothing about it, for a viewer without the right', async () => {
        renderCard(false);

        expect(
            await screen.findByText(
                'Стирати назавжди можуть керівник зміни, директор і програміст. Попросіть їх, або залиште етикетки у «Викинутих» — вони нікому не заважають.',
            ),
        ).toBeInTheDocument();
        expect(dry).not.toHaveBeenCalled();
    });

    it('puts back a whole sweep with one press, because a press is what is being undone', async () => {
        const user = userEvent.setup();
        bin.mockResolvedValue(emptyDiscarded({ total: 4, shown: 2, groups: [sweep()] }));
        restore.mockResolvedValue(
            sweepResult({ restored: 2, serials: ['0000000017', '0000000025'] }),
        );
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Повернути всі (2)' }));

        expect(restore).toHaveBeenCalledWith(['0000000017', '0000000025']);
        // The header says the list is a slice, so nobody reads two rows as the
        // whole bin of the period.
        expect(screen.getByText('показано 2 з 4')).toBeInTheDocument();
        expect(await screen.findByRole('status')).toHaveTextContent(
            'Повернуто в роботу 2 етикетки.',
        );
    });

    it('puts back one row alone, and names when and by whom the sweep was made', async () => {
        const user = userEvent.setup();
        bin.mockResolvedValue(emptyDiscarded({ total: 2, shown: 2, groups: [sweep()] }));
        restore.mockResolvedValue(sweepResult({ restored: 1, serials: ['0000000017'] }));
        renderCard();

        expect(await screen.findByText('12.09 о 14:05')).toBeInTheDocument();
        expect(screen.getByText('· Мельник Ігор')).toBeInTheDocument();
        // Both rows of the sweep were printed in the same run, so the stamp
        // stands on each of them.
        expect(screen.getAllByText('надруковано 01.09 о 10:30, Коваленко Олег')).toHaveLength(2);

        await user.click(screen.getAllByRole('button', { name: 'Повернути' })[0]!);

        expect(restore).toHaveBeenCalledWith(['0000000017']);
    });

    it('names the cause in the server’s own words when a restore fails', async () => {
        const user = userEvent.setup();
        const sentence = 'Етикетку 0000000017 вже стерто назавжди — повернути її неможливо.';
        bin.mockResolvedValue(emptyDiscarded({ total: 2, shown: 2, groups: [sweep()] }));
        restore.mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Повернути всі (2)' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
    });

    it('erases the days the dry run named, not the days the picker shows', async () => {
        // The server clamps a range whose newest day is still too young, so the
        // write has to take exactly what the confirm above it described.
        const user = userEvent.setup();
        dry.mockImplementation((from?: string) =>
            Promise.resolve(
                from
                    ? emptyErasable({ start: '2026-09-01', end: '2026-09-13', erasable: 3 })
                    : emptyErasable(),
            ),
        );
        erase.mockResolvedValue(sweepResult({ erased: 3 }));
        renderCard();

        await user.click(
            await screen.findByRole('button', { name: 'Стерти назавжди з цього списку (3)' }),
        );

        const dialog = await screen.findByRole('dialog');
        await user.type(within(dialog).getByRole('textbox'), 'СТЕРТИ');
        await user.click(within(dialog).getByRole('button', { name: 'Стерти 3 етикетки' }));

        expect(erase).toHaveBeenCalledWith({
            discarded_from: '2026-09-01',
            discarded_to: '2026-09-13',
            expected: 3,
        });
        expect(await screen.findByRole('status')).toHaveTextContent('Стерто назавжди 3 етикетки.');
    });

    it('draws the server’s refusal instead of a button it cannot act on', async () => {
        const refusal =
            'Стерти можна буде з 25.09.2026 — раніше цієї дати нічого не пролежало у «Викинутих» 7 днів.';
        dry.mockImplementation((from?: string) =>
            Promise.resolve(from ? emptyErasable({ refusal }) : emptyErasable()),
        );
        renderCard();

        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /Стерти назавжди з цього списку/ }),
        ).not.toBeInTheDocument();
    });

    it('offers no erase at all when nothing in the period is old enough', async () => {
        renderCard();

        await screen.findByText('За цей період нічого не стирали.');

        expect(screen.queryByRole('button', { name: /Стерти/ })).not.toBeInTheDocument();
    });

    it('says what an erase would deliberately leave in the bin, and why', async () => {
        dry.mockImplementation((from?: string) =>
            Promise.resolve(
                from
                    ? emptyErasable({ erasable: 2, blocked_scanned: 1, blocked_owed: 2 })
                    : emptyErasable(),
            ),
        );
        renderCard();

        expect(
            await screen.findByText(
                '1 етикетку у цьому проміжку сканували — вона залишиться у «Викинутих».',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                '2 етикетки чекають на недодрукований запуск — спершу додрукуйте його кнопкою «Надрукувати решту».',
            ),
        ).toBeInTheDocument();
    });

    it('keeps the whole trail of an erased label, because the row itself is gone', async () => {
        tombstone.mockResolvedValue(
            emptyErased({ total: 1, shown: 1, labels: [erasedRow({ reprints: 1 })] }),
        );
        renderCard();

        expect(
            await screen.findByText(
                'стерто 12.09 о 14:05, Шевченко Ірина · викинуто 05.09 о 09:12, Мельник Ігор · надруковано 01.09 о 10:30, Коваленко Олег · передруків: 1',
            ),
        ).toBeInTheDocument();
    });

    it('refuses a period that ends before it starts, and does not make the server say it', async () => {
        renderCard();
        await screen.findByText('За цей період нічого не викидали.');
        bin.mockClear();
        tombstone.mockClear();

        fireEvent.change(screen.getByLabelText('Кінець періоду'), {
            target: { value: '2026-09-13' },
        });

        expect(screen.getByRole('alert')).toHaveTextContent(
            'Кінець періоду раніший за початок. Поміняйте дати місцями.',
        );
        expect(bin).not.toHaveBeenCalled();
        expect(tombstone).not.toHaveBeenCalled();
    });

    it('refuses a period past the server’s ceiling and says how long it is', async () => {
        renderCard();
        await screen.findByText('За цей період нічого не викидали.');
        bin.mockClear();
        tombstone.mockClear();

        fireEvent.change(screen.getByLabelText('Початок періоду'), {
            target: { value: '2026-01-01' },
        });

        expect(screen.getByRole('alert').textContent).toContain(
            'Проміжок довший за 92 днів (263).',
        );
        expect(bin).not.toHaveBeenCalled();
        expect(tombstone).not.toHaveBeenCalled();
    });

    it('says each list is empty in its own words, instead of drawing two blank frames', async () => {
        renderCard();

        expect(await screen.findByText('За цей період нічого не викидали.')).toBeInTheDocument();
        expect(screen.getByText('За цей період нічого не стирали.')).toBeInTheDocument();
    });
});
