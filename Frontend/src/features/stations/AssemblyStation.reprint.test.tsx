import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type LabelRunView,
    type StationBattery,
    type StationView,
} from '@/api/production.api';
import { makeLabelRun, runSerial } from '@/features/production/labelRunFixtures';
import AssemblyStation from './AssemblyStation';
import { resetOutboxForTests } from './scanOutbox';
import { makeQueryClient, makeStationView } from './stationFixtures';

/**
 * «ДР-4»: «Вийшли не всі» at the assembly table (P-166 D7, pictures R-C-ack
 * and R-D). The finished run's card offers it; the picker lists what became
 * of each label, a tap picks, the scan of the last whole label picks the
 * rest, and the print is a run of its own that the card follows.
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

function scanBurst(serial: string) {
    for (const key of serial) fireEvent.keyDown(document.body, { key });
    fireEvent.keyDown(document.body, { key: 'Enter' });
}

/** Five labels acked; the first two packs are already scanned. */
function doneRun() {
    const run = makeLabelRun(['printed', 'printed', 'printed', 'printed', 'printed'], {
        state: 'done',
    });
    run.labels.forEach((label, i) => {
        label.scanned = i < 2;
        label.scanned_at = i < 2 ? '2026-11-27T10:51:00+02:00' : null;
        label.pickable = i >= 2;
        label.reprinted = false;
    });
    return run;
}

describe('«Вийшли не всі» at the assembly table («ДР-4»)', () => {
    beforeEach(() => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue({ mode: 'both', orders: [] });
        vi.spyOn(productionApi, 'getUnitStates').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
        window.localStorage.clear();
    });

    async function openPicker(
        user: ReturnType<typeof userEvent.setup>,
        child: LabelRunView | null = null,
    ) {
        const run = doneRun();
        vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: run.labels.map(({ serial }) => ({ serial })),
            battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            printer_label: run.printer_label,
            run_id: run.run_id,
            printed: null,
            unprinted: [],
            detail: null,
            run,
        });
        vi.spyOn(productionApi, 'getLabelRun').mockImplementation((id) =>
            Promise.resolve(child !== null && id === child.run_id ? child : run),
        );
        renderStation();
        await user.click(
            await screen.findByRole('button', { name: 'Поточний на заводі: 16S2P Scooter' }),
        );
        for (const box of await screen.findAllByRole('checkbox')) {
            if (box.getAttribute('aria-checked') !== 'true') await user.click(box);
        }
        await user.click(screen.getByRole('button', { name: /^Друкувати \d+ етикет/ }));
        await user.click(await screen.findByRole('button', { name: 'Вийшли не всі' }));
        return screen.getByRole('region', { name: 'Друк наклейок' });
    }

    it('a tap and a second tap pick a range; a scanned label is shown, never offered', async () => {
        const child = makeLabelRun(['sent', 'queued'], { run_id: 777, parent_run_id: 501 });
        const reprint = vi.spyOn(productionApi, 'reprintLabelRun').mockResolvedValue(child);
        const user = userEvent.setup();
        const card = await openPicker(user, child);

        expect(
            within(card).getByText(
                'Торкніться наклейки - вибрано одну; торкніться другої - вибрано всі між ними.',
            ),
        ).toBeInTheDocument();
        expect(within(card).getAllByText('відскановано о 10:51 - наклейка є')).toHaveLength(2);
        expect(within(card).queryByRole('button', { name: /№\s6231/ })).toBeNull();
        const print = within(card).getByRole('button', { name: 'Надрукувати вибрані ще раз' });
        expect(print).toBeDisabled();

        await user.click(within(card).getByRole('button', { name: /№\s6235/ }));
        await user.click(within(card).getByRole('button', { name: /№\s6233/ }));
        expect(within(card).getByText(/^З №\s6233 по №\s6235 - 3 наклейки$/)).toBeInTheDocument();
        await user.click(print);

        expect(reprint).toHaveBeenCalledWith(501, 'asm_1', runSerial(5), runSerial(3));
        // The card follows the reprint run the server answered.
        expect(await screen.findByRole('heading', { name: 'Друкується' })).toBeInTheDocument();
    });

    it('the scan of the last whole label picks every label after it and records no stage', async () => {
        const scan = vi.spyOn(productionApi, 'scan');
        const user = userEvent.setup();
        const card = await openPicker(user);

        await user.click(within(card).getByRole('button', { name: 'Відсканувати останню цілу' }));
        scanBurst(runSerial(3));

        expect(
            await within(card).findByText(/^З №\s6234 по №\s6235 - 2 наклейки$/),
        ).toBeInTheDocument();
        expect(scan).not.toHaveBeenCalled();
    });

    it('a refused reprint keeps the choice and says the server’s sentence', async () => {
        const sentence =
            'На цьому столі зараз друкується запуск - дочекайтеся, поки він закінчиться.';
        vi.spyOn(productionApi, 'reprintLabelRun').mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'table_printing' }),
        );
        const user = userEvent.setup();
        const card = await openPicker(user);

        await user.click(within(card).getByRole('button', { name: /№\s6234/ }));
        await user.click(within(card).getByRole('button', { name: 'Надрукувати вибрані ще раз' }));

        expect(await within(card).findByText(sentence)).toBeInTheDocument();
        expect(within(card).getByText(/^№\s6234 - 1 наклейка$/)).toBeInTheDocument();
    });
});
