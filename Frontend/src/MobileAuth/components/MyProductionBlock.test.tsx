import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyProduction } from '@/api/authService';
import { ApiError } from '@/api/client';

import { MyProductionBlock } from './MyProductionBlock';

vi.mock('@/api/authService', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/authService')>();
    return {
        ...actual,
        authApi: { ...actual.authApi, getMyProduction: vi.fn() },
    };
});

const read = vi.mocked(authApi.getMyProduction);

/** The day «Дані за день» is showing, and the day every sentence below names. */
const DAY = '2026-09-18';

type Scan = MyProduction['events'][number];

/** One day as the profile read answers it; only the scanned half varies. */
const dayOf = (
    counts: Partial<MyProduction['counts']> = {},
    over: Partial<MyProduction> = {},
): MyProduction => ({
    date: DAY,
    counts: {
        printed: 0,
        assembled: 0,
        welded: 0,
        soldered: 0,
        tested_ok: 0,
        tested_defect: 0,
        ...counts,
    },
    printed_by_battery: [],
    labels: { printed: 0, scanned: 0, discarded: 0, erased: 0, unused: 0, unused_serials: [] },
    events: [],
    norm: { percent: null, without_norm: 0, source: 'scans', tasks: [] },
    ...over,
});

/** A defect of the person's own weld, found by the tester at 10:40 Kyiv. */
const madeDefect = (
    over: Partial<NonNullable<MyProduction['defects_made']>[number]> = {},
): NonNullable<MyProduction['defects_made']>[number] => ({
    serial: '0000000017',
    battery_name: 'ПА-48',
    defect_reason: 'Непровар',
    defect_stage: 'Зварювання',
    pass_no: 1,
    found_at: '2026-09-18T07:40:00+00:00',
    found_by_name: 'Коваль Олена',
    ...over,
});

/** One scan of the pinned day, at 08:12 by the plant's own clock. */
const scan = (over: Partial<Scan> = {}): Scan => ({
    serial: '0000000017',
    battery_name: 'ПА-48',
    stage: 'assembled',
    workplace_code: 'a1_1',
    scanned_at: '2026-09-18T05:12:00+00:00',
    defect_reason: null,
    defect_stage: null,
    ...over,
});

function renderBlock() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<MyProductionBlock day={DAY} />, { wrapper });
}

/**
 * The card a caption stands on: the caption has a row of its own, so the
 * figure beside it is one level up.
 */
const stat = (label: string): HTMLElement => screen.getByText(label).closest('div')!.parentElement!;

/** Opens «Сканування за день», which a browser that never opened it draws folded. */
async function openScans(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole('button', { name: /Сканування за день/ }));
}

beforeEach(() => {
    vi.clearAllMocks();
    // The fold remembers itself per browser under «cabinet_scans», and nothing
    // between cases clears it — a case that opened it would hand the next one
    // a list already open.
    window.localStorage.clear();
    // «08:12» or «17.09, 17:30» is decided against the plant's own day, so the
    // clock is pinned and the rows read the same on every machine.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-18T09:00:00Z'));
    read.mockResolvedValue(dayOf());
});

afterEach(() => {
    vi.useRealTimers();
});

describe('MyProductionBlock', () => {
    it('draws nothing while the day is still on its way', () => {
        read.mockReturnValue(new Promise<MyProduction>(() => undefined));
        const { container } = renderBlock();

        // A skeleton of five figures would be five more than the shop floor
        // ever shows: the block appears when it has something to say.
        expect(container).toBeEmptyDOMElement();
    });

    it('names the cause in the server’s own words when the day does not arrive', async () => {
        const sentence = 'Сервер тимчасово не відповідає. Спробуйте ще раз.';
        read.mockRejectedValue(new ApiError(503, null));
        renderBlock();

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        // «Етикетки виробів» above goes quiet on the same failed request, and
        // this block owns the red card — one fault reads as one fault.
        expect(screen.getByText('Виробництво за сканами')).toBeInTheDocument();
        expect(screen.queryByText('Сканувань за цей день ще немає.')).toBeNull();
    });

    it('says the day has no scans instead of drawing five noughts', async () => {
        renderBlock();

        expect(await screen.findByText('Сканувань за цей день ще немає.')).toBeInTheDocument();
        expect(screen.queryByText('Зібрано')).toBeNull();
        expect(screen.queryByText('Норма')).toBeNull();
    });

    it('draws only the stages the person worked, in the order of the line', async () => {
        read.mockResolvedValue(
            dayOf({ assembled: 5, soldered: 3, tested_ok: 4, tested_defect: 2 }),
        );
        renderBlock();

        await screen.findByText('Зібрано');
        const grid = stat('Зібрано').parentElement!;

        expect([...grid.children].map((card) => card.querySelector('span')?.textContent)).toEqual([
            'Зібрано',
            'Спаяно',
            'Перевірено',
        ]);
        expect(within(stat('Спаяно')).getByText('3')).toBeInTheDocument();
        // A tester's hands: both verdicts are one figure («П-5»).
        expect(within(stat('Перевірено')).getByText('6')).toBeInTheDocument();
        // A welder shown «Зварено 0» reads a nought about work that is not his.
        expect(screen.queryByText('Зварено')).toBeNull();
        // The two defects this tester FOUND are not theirs to answer for.
        expect(screen.queryByText('Брак')).toBeNull();
        // Nothing was scanned into the list, so the fold is not offered either.
        expect(screen.queryByRole('button', { name: /Сканування за день/ })).toBeNull();
    });

    it('colours the figure for «Брак» and no other', async () => {
        read.mockResolvedValue(
            dayOf(
                { welded: 5 },
                { defects_made: [madeDefect(), madeDefect({ serial: '0000000018' })] },
            ),
        );
        renderBlock();

        await screen.findByText('Зварено');

        // The colour is on the figure, not a filled red tile beside four white
        // ones — a defect is a number, not an alarm.
        expect(within(stat('Брак')).getByText('2')).toHaveClass('text-danger');
        expect(within(stat('Зварено')).getByText('5')).toHaveClass('text-ink');
    });

    it('says the median between the person’s own scans in one line', async () => {
        read.mockResolvedValue(
            dayOf(
                { welded: 15 },
                {
                    tempo: {
                        stage: 'welded',
                        n: 14,
                        median_seconds: 252,
                        threshold_seconds: 756,
                        active_seconds: 3528,
                        break_seconds: 0,
                        breaks: 0,
                    },
                },
            ),
        );
        renderBlock();

        expect(await screen.findByText('Між сканами: 4,2 хв (медіана з 14)')).toBeInTheDocument();
    });

    it('draws no tempo line under two intervals', async () => {
        read.mockResolvedValue(dayOf({ welded: 2 }, { tempo: null }));
        renderBlock();

        await screen.findByText('Зварено');
        expect(screen.queryByText(/Між сканами/)).toBeNull();
    });

    it('lists the defects found in the person’s own work, with who found them', async () => {
        read.mockResolvedValue(dayOf({}, { defects_made: [madeDefect()] }));
        renderBlock();

        // A welder with no scan today still sees yesterday's weld that failed.
        expect(await screen.findByText('Ваш брак за день')).toBeInTheDocument();
        expect(screen.queryByText('Сканувань за цей день ще немає.')).toBeNull();
        expect(within(stat('Брак')).getByText('1')).toBeInTheDocument();
        expect(screen.getByText('№ 17')).toBeInTheDocument();
        expect(screen.getByText('Непровар, етап: Зварювання')).toBeInTheDocument();
        expect(screen.getByText('виявив Коваль Олена · 10:40')).toBeInTheDocument();
    });

    it('says the norm is unset instead of reading 0 %', async () => {
        read.mockResolvedValue(dayOf({ welded: 4 }));
        renderBlock();

        expect(await screen.findByText('Норму не задано')).toBeInTheDocument();
        // «Без норми: 0 шт.» is a fact nobody asked for.
        expect(screen.queryByText(/Без норми/)).toBeNull();
    });

    it('rounds the percentage and counts what no norm covers', async () => {
        read.mockResolvedValue(
            dayOf(
                { welded: 12 },
                { norm: { percent: 96.4, without_norm: 3, source: 'scans', tasks: [] } },
            ),
        );
        renderBlock();

        expect(await screen.findByText('96%')).toBeInTheDocument();
        expect(screen.getByText('Без норми: 3 шт.')).toBeInTheDocument();
    });

    it('counts the norm down at the person’s own tempo and draws the day in segments («У-5»)', async () => {
        read.mockResolvedValue(
            dayOf(
                { welded: 87 },
                {
                    norm: {
                        percent: 70,
                        without_norm: 0,
                        source: 'scans',
                        tasks: [],
                        clock: {
                            task: 'welding' as const,
                            battery_id: 7,
                            battery_name: '8S4P',
                            norm: 90,
                            packs_left: 28,
                            seconds_left: 3900,
                            tempo_seconds: 138,
                            packs_to_premium: null,
                            finish_at: '2026-10-02T13:40:00+00:00',
                            segments: [
                                {
                                    task: 'welding',
                                    battery_id: 3,
                                    battery_name: '3S4P',
                                    start: '2026-10-02T05:05:00+00:00',
                                    end: '2026-10-02T11:30:00+00:00',
                                    packs: 60,
                                    fraction: 0.4,
                                },
                                {
                                    task: 'welding',
                                    battery_id: 7,
                                    battery_name: '8S4P',
                                    start: '2026-10-02T11:32:00+00:00',
                                    end: '2026-10-02T12:35:00+00:00',
                                    packs: 27,
                                    fraction: 0.3,
                                },
                            ],
                        },
                    },
                },
            ),
        );
        renderBlock();

        expect(await screen.findByText('До норми ≈ 1 год 5 хв - о 16:40')).toBeInTheDocument();
        expect(screen.getByText('ще 28 шт 8S4P · ваш темп 2,3 хв/шт')).toBeInTheDocument();
        expect(screen.getByText('08:05-14:30 · 3S4P × 60 · 0,40 норми')).toBeInTheDocument();
        expect(screen.getByText('14:32-15:35 · 8S4P × 27 · 0,30 норми')).toBeInTheDocument();
    });

    it('says which of the two books it is reading', async () => {
        read.mockResolvedValue(dayOf({ welded: 4 }));
        renderBlock();

        expect(
            await screen.findByRole('heading', { name: 'Виробництво за сканами' }),
        ).toBeInTheDocument();
        // The counters above come from the foreman's table, these from the
        // scanner, and the two are allowed to differ.
        expect(
            screen.getByText('Вище - за табелем бригадира, тут - за сканами.'),
        ).toBeInTheDocument();
    });

    it('keeps the day’s scans folded until they are asked for', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(
            dayOf({ assembled: 2 }, { events: [scan(), scan({ serial: '0000000025' })] }),
        );
        renderBlock();

        const toggle = await screen.findByRole('button', { name: /Сканування за день/ });

        // The count stands on the fold, so a person knows whether opening it is
        // worth the tap; the list itself is unmounted until it is.
        expect(toggle).toHaveTextContent('2');
        expect(screen.queryByText('№ 17')).toBeNull();

        await openScans(user);

        expect(screen.getByText('№ 17')).toBeInTheDocument();
        expect(screen.getByText('№ 25')).toBeInTheDocument();
    });

    it('reads a scan as the pack, the stage and the plant’s own time', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(dayOf({ assembled: 1 }, { events: [scan()] }));
        renderBlock();

        await openScans(user);

        expect(screen.getByText('№ 17')).toBeInTheDocument();
        // 05:12 UTC is 08:12 in Kyiv, and a scan made today carries no date.
        expect(screen.getByText('Зібрано · 08:12')).toBeInTheDocument();
        expect(screen.getByText('ПА-48')).toBeInTheDocument();
    });

    it('adds the date to a scan made on another day', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(
            dayOf(
                { welded: 1 },
                { events: [scan({ stage: 'welded', scanned_at: '2026-09-17T14:30:00+00:00' })] },
            ),
        );
        renderBlock();

        await openScans(user);

        // Without the day this row would read as this morning's work.
        expect(screen.getByText('Зварювання · 17.09, 17:30')).toBeInTheDocument();
    });

    it('names a defect’s cause, and an unknown stage as its own code', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(
            dayOf(
                { tested_defect: 1 },
                {
                    events: [
                        scan({
                            stage: 'tested_defect',
                            defect_reason: 'Холодна пайка',
                            defect_stage: 'ВТК',
                        }),
                        scan({ serial: '0000000025', stage: 'packed' }),
                    ],
                },
            ),
        );
        renderBlock();

        await openScans(user);

        expect(screen.getByText('ПА-48 · Холодна пайка')).toBeInTheDocument();
        expect(screen.getByText('Брак · 08:12')).toBeInTheDocument();
        // A stage the server added before this build knows its Ukrainian word
        // still reads as a scan, not as a blank.
        expect(screen.getByText('packed · 08:12')).toBeInTheDocument();
    });

    it('says the norm balance over the unpaid days in one line, on an empty day too («КЯ-5»)', async () => {
        read.mockResolvedValue(
            dayOf(
                {},
                {
                    norm_balance: {
                        worker_id: 4,
                        window_start: '2026-08-19',
                        balance_percent: -40,
                        balance_days: -0.4,
                        balance_units: -9,
                        unit_article: 'PRO-6S3P',
                        unit_task: 'welding',
                        since: '2026-09-15',
                        unpaid_days: 3,
                        paid_days: 0,
                        text: '−0,4 дня ≈ −9 шт PRO-6S3P',
                    },
                },
            ),
        );
        renderBlock();

        expect(
            await screen.findByText('Норма за період: −0,4 дня ≈ −9 шт PRO-6S3P'),
        ).toBeInTheDocument();
        expect(screen.getByText('(з 15.09)')).toBeInTheDocument();
        expect(screen.getByText('Сканувань за цей день ще немає.')).toBeInTheDocument();
    });

    it('says the premium lines under the balance only when the server sends them («ПР-3»)', async () => {
        read.mockResolvedValue(
            dayOf(
                { welded: 3 },
                {
                    premium: {
                        lines: [
                            'Премія: 390\u00A0₴ за 25-31.10 · виплачено 01.11',
                            'Премії за період немає: 97,0 %',
                        ],
                    },
                },
            ),
        );
        renderBlock();

        const lines = await screen.findByTestId('premium-lines');
        expect(lines).toHaveTextContent('Премія: 390 ₴ за 25-31.10 · виплачено 01.11');
        expect(lines).toHaveTextContent('Премії за період немає: 97,0 %');
    });

    it('says nothing about a premium while it is off', async () => {
        read.mockResolvedValue(dayOf({ welded: 3 }, { premium: null }));
        renderBlock();

        await screen.findByText('Зварено');
        expect(screen.queryByTestId('premium-lines')).not.toBeInTheDocument();
        expect(screen.queryByText(/Премі/)).not.toBeInTheDocument();
    });

    it('stays silent about the balance with no day that had a norm', async () => {
        read.mockResolvedValue(dayOf({ welded: 3 }, { norm_balance: null }));
        renderBlock();

        await screen.findByText('Зварено');
        expect(screen.queryByText(/Норма за період/)).not.toBeInTheDocument();
    });
});
