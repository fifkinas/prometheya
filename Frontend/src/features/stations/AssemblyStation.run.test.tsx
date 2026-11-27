import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type CreateUnitsResult,
    type LabelRunView,
    type StationBattery,
    type StationView,
} from '@/api/production.api';
import { makeLabelRun, runSerial } from '@/features/production/labelRunFixtures';
import AssemblyStation from './AssemblyStation';
import { resetOutboxForTests } from './scanOutbox';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';

/**
 * «ДР-2»: the assembly table's run card (P-166 D3/D6).
 *
 * The card follows the server's record of the run, not the page's memory:
 * it opens on the table's unfinished run, asks again every second while the
 * run prints, and a stop is decided on the SAME run — one question about
 * the label that may have paper, then «Продовжити» or «Не друкувати решту».
 */

vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: () => <div data-testid="model-viewer" />,
}));

afterEach(async () => {
    vi.useRealTimers();
    await resetOutboxForTests();
});

const BATTERIES: StationBattery[] = [
    {
        id: '9',
        name: '16S2P Scooter',
        norm: 10,
        weight: null,
        manufacturer: null,
        cell_code: null,
        display_name: null,
        norm_weld: null,
    },
];

/** The «Друкується» card's own words, for finding it whole. */
const PRINTING = 'Друкується';

function assemblyView(): StationView {
    return makeStationView(
        { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збірка 1' },
        {
            current_battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
        },
    );
}

function renderStation() {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <AssemblyStation code="asm_1" view={assemblyView()} />
        </QueryClientProvider>,
    );
}

function followed(run: LabelRunView): CreateUnitsResult {
    return {
        units: run.labels.map(({ serial }) => ({ serial })),
        battery: { id: 9, name: '16S2P Scooter', display_name: null, norm: 10, norm_weld: null },
        printer_label: run.printer_label,
        run_id: run.run_id,
        printed: null,
        unprinted: [],
        detail: null,
        run,
    };
}

async function printOne(user: ReturnType<typeof userEvent.setup>) {
    await user.click(
        await screen.findByRole('button', { name: 'Поточний на заводі: 16S2P Scooter' }),
    );
    for (const box of await screen.findAllByRole('checkbox')) {
        if (box.getAttribute('aria-checked') !== 'true') await user.click(box);
    }
    await user.click(screen.getByRole('button', { name: /^Друкувати \d+ етикет/ }));
}

function scanBurst(serial: string) {
    for (const key of serial) fireEvent.keyDown(document.body, { key });
    fireEvent.keyDown(document.body, { key: 'Enter' });
}

/** A run stopped by the printer with its second label maybe on paper. */
const STOPPED = makeLabelRun(['printed', 'unconfirmed', 'queued'], {
    state: 'stopped',
    stop_detail: 'Принтер столу asm_1 повідомляє про папір або кришку.',
});

describe('the run card at the assembly table («ДР-2»)', () => {
    beforeEach(() => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue({ mode: 'both', orders: [] });
        vi.spyOn(productionApi, 'getUnitStates').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
        window.localStorage.clear();
    });

    it('prints with follow and draws the run label by label; the pick waits', async () => {
        const run = makeLabelRun(['printed', 'printed', 'sent', 'queued', 'queued']);
        const createUnits = vi.spyOn(productionApi, 'createUnits').mockResolvedValue(followed(run));
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(run);
        const user = userEvent.setup();
        renderStation();

        await printOne(user);

        expect(createUnits).toHaveBeenCalledWith(
            expect.objectContaining({ workplace_code: 'asm_1', follow: true }),
        );
        const card = await screen.findByRole('region', { name: 'Друк наклейок' });
        expect(within(card).getByRole('heading', { name: PRINTING })).toBeInTheDocument();
        expect(within(card).getByText('залишилось 3')).toBeInTheDocument();
        expect(within(card).getByText('Зараз друкується № 6233')).toBeInTheDocument();
        expect(within(card).getAllByText('надруковано')).toHaveLength(2);
        expect(within(card).getByText('друкується')).toBeInTheDocument();
        expect(within(card).getByRole('button', { name: 'Зупинити друк' })).toBeEnabled();
        // A table with an open run decides it before it starts another.
        expect(screen.getByRole('button', { name: 'За замовленням' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'За виробом' })).toBeDisabled();
    });

    it('opens on the table’s unfinished run and follows it every second to done', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        const printing = makeLabelRun(['printed', 'sent', 'queued']);
        const done = makeLabelRun(['printed', 'printed', 'printed'], { state: 'done' });
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(printing);
        const getLabelRun = vi
            .spyOn(productionApi, 'getLabelRun')
            .mockResolvedValueOnce(printing)
            .mockResolvedValue(done);
        renderStation();

        expect(await screen.findByRole('heading', { name: PRINTING })).toBeInTheDocument();
        await act(async () => {
            await vi.advanceTimersByTimeAsync(2_100);
        });

        expect(
            await screen.findByRole('heading', { name: 'Надруковано 3 із 3' }),
        ).toBeInTheDocument();
        expect(getLabelRun).toHaveBeenCalledWith(501, 'asm_1');
        // An agent's ack says the bytes went, not that paper came out.
        expect(
            screen.getByText('Цей принтер не повідомляє про папір — перелічіть наклейки на столі.'),
        ).toBeInTheDocument();
        // Done, the card asks no more and the pick is the assembler's again.
        const calls = getLabelRun.mock.calls.length;
        await act(async () => {
            await vi.advanceTimersByTimeAsync(3_000);
        });
        expect(getLabelRun.mock.calls.length).toBe(calls);
        expect(screen.getByRole('button', { name: 'За замовленням' })).toBeEnabled();
    });

    it('says nothing about paper for a printer that reports every label', async () => {
        const done = makeLabelRun(['printed', 'printed'], {
            state: 'done',
            confirm_mode: 'printer',
        });
        vi.spyOn(productionApi, 'createUnits').mockResolvedValue(followed(done));
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(done);
        const user = userEvent.setup();
        renderStation();

        await printOne(user);

        expect(
            await screen.findByRole('heading', { name: 'Надруковано 2 із 2' }),
        ).toBeInTheDocument();
        expect(screen.queryByText(/не повідомляє про папір/)).not.toBeInTheDocument();
    });

    it('«Зупинити друк» sends the stop and the card turns to the question with the number', async () => {
        const printing = makeLabelRun(['printed', 'sent', 'queued']);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(printing);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(printing);
        const stop = vi.spyOn(productionApi, 'stopLabelRun').mockResolvedValue(STOPPED);
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: 'Зупинити друк' }));

        expect(stop).toHaveBeenCalledWith(501, 'asm_1');
        expect(
            await screen.findByRole('heading', { name: /^Друк зупинився на №\s6232$/ }),
        ).toBeInTheDocument();
        expect(screen.getByText('Наклейка № 6232 вийшла цілою?')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Продовжити друк: ще 2' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Не друкувати решту (2)' })).toBeEnabled();
    });

    it('a refused stop is not shown as a stop: the card still prints and says why', async () => {
        const printing = makeLabelRun(['printed', 'sent', 'queued']);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(printing);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(printing);
        vi.spyOn(productionApi, 'stopLabelRun').mockRejectedValue(
            new ApiError(409, { detail: 'Цей запуск уже не друкує.' }),
        );
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: 'Зупинити друк' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Цей запуск уже не друкує.');
        expect(screen.getByRole('heading', { name: PRINTING })).toBeInTheDocument();
    });

    it('«Так, ціла» continues the SAME run and counts the label; no second run is made', async () => {
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(STOPPED);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(STOPPED);
        const createUnits = vi.spyOn(productionApi, 'createUnits');
        const resume = vi
            .spyOn(productionApi, 'continueLabelRun')
            .mockResolvedValue(makeLabelRun(['printed', 'printed', 'sent'], { state: 'printing' }));
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: 'Так, ціла' }));
        expect(screen.getByText('Наклейка № 6232 ціла — її буде зараховано.')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Продовжити друк: ще 1' }));

        expect(resume).toHaveBeenCalledWith(501, 'asm_1', true);
        expect(createUnits).not.toHaveBeenCalled();
        expect(await screen.findByRole('heading', { name: PRINTING })).toBeInTheDocument();
    });

    it('«Ні» travels with «Не друкувати решту» and the run closes', async () => {
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(STOPPED);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(STOPPED);
        const close = vi
            .spyOn(productionApi, 'closeLabelRun')
            .mockResolvedValue(
                makeLabelRun(['printed', 'dropped', 'dropped'], { state: 'closed' }),
            );
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: 'Ні' }));
        await user.click(screen.getByRole('button', { name: 'Не друкувати решту (2)' }));

        expect(close).toHaveBeenCalledWith(501, 'asm_1', false);
        expect(
            await screen.findByRole('heading', { name: 'Друк закрито: надруковано 1 із 3' }),
        ).toBeInTheDocument();
        expect(screen.getByText('Не надруковано 2 — ці номери видалено.')).toBeInTheDocument();
    });

    it('a scan of the uncertain label answers «так» and is not recorded as a stage', async () => {
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(STOPPED);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(STOPPED);
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult(runSerial(2)));
        const resume = vi.spyOn(productionApi, 'continueLabelRun').mockResolvedValue(STOPPED);
        const user = userEvent.setup();
        renderStation();
        await screen.findByText('Наклейка № 6232 вийшла цілою?');

        scanBurst(runSerial(2));

        expect(
            await screen.findByText('Наклейка № 6232 ціла — її буде зараховано.'),
        ).toBeInTheDocument();
        expect(scan).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Продовжити друк: ще 1' }));
        expect(resume).toHaveBeenCalledWith(501, 'asm_1', true);
    });

    it('a continue the server refuses keeps the question and says the server’s sentence', async () => {
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(STOPPED);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(STOPPED);
        const sentence = 'Спершу скажіть, чи вийшла цілою наклейка № 6232.';
        vi.spyOn(productionApi, 'continueLabelRun').mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'run_answer_first' }),
        );
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: 'Продовжити друк: ще 2' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(screen.getByText('Наклейка № 6232 вийшла цілою?')).toBeInTheDocument();
    });

    it('a table with a stopped run cannot start another', async () => {
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(STOPPED);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(STOPPED);
        renderStation();

        await screen.findByRole('heading', { name: /^Друк зупинився на №\s6232$/ });

        expect(screen.getByRole('button', { name: 'За замовленням' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'За виробом' })).toBeDisabled();
        expect(screen.queryByRole('button', { name: /^Друкувати/ })).not.toBeInTheDocument();
    });

    it('B2: a printer that cannot be asked gets the pick, and nothing goes until a label is picked', async () => {
        const restarted = makeLabelRun(['sent', 'sent', 'unconfirmed', 'queued'], {
            state: 'stopped',
            confirm_mode: null,
            stop_detail: 'Сервер перезапустився під час друку',
        });
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(restarted);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(restarted);
        const resume = vi.spyOn(productionApi, 'continueLabelRun').mockResolvedValue(restarted);
        const user = userEvent.setup();
        renderStation();

        expect(
            await screen.findByText(
                'Яка наклейка вийшла останньою цілою? Відскануйте її або виберіть у списку.',
            ),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Продовжити друк' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Не друкувати решту' })).toBeDisabled();

        // The label before the uncertain one: the uncertain one did not come out.
        await user.click(screen.getByRole('button', { name: /№\s6232/ }));
        await user.click(screen.getByRole('button', { name: 'Продовжити друк: ще 2' }));

        expect(resume).toHaveBeenCalledWith(501, 'asm_1', false);
    });

    it('a busy printer’s refusal is shown in the server’s own words', async () => {
        const sentence = 'На цьому принтері зараз друкує стіл «Збирання 2»: 37 із 100';
        vi.spyOn(productionApi, 'createUnits').mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'printer_busy' }),
        );
        const user = userEvent.setup();
        renderStation();

        await printOne(user);

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(screen.queryByRole('region', { name: 'Друк наклейок' })).not.toBeInTheDocument();
    });
});
