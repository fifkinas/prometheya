import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi, type ScanResult, type StationOrders } from '@/api/production.api';
import { BoundCard } from '@/features/workplace/BoundCard';
import AssemblyStation from './AssemblyStation';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import WeldSolderStation from './WeldSolderStation';

// three.js has no WebGL in jsdom; the viewer's own tests are its business.
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: ({ url }: { url: string }) => <div data-testid="model-viewer">{url}</div>,
}));

const REASONS = { reasons: [{ id: 1, code: 'Пробій' }], stages: ['Збірка', 'ВТК'] };

function scanBurst(serial: string) {
    for (const key of serial) fireEvent.keyDown(document.body, { key });
    fireEvent.keyDown(document.body, { key: 'Enter' });
}

function defectResult(
    serial: string,
    reason: string | null,
    stage: string,
    credited = true,
): ScanResult {
    const base = makeScanResult(serial, 'tested_defect');
    const done = `Брак записано: ${serial}, ${reason ?? 'без причини'}, етап ${stage}. Пакет — на полицю браку.`;
    return {
        ...base,
        unit: { ...base.unit, defect_reason: reason, defect_stage: stage },
        event: { ...base.event, source: 'found', defect_reason: reason, defect_stage: stage },
        credited: credited ? base.credited : null,
        message: credited
            ? done
            : `${done} Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.`,
    };
}

// «Р-27n» D6: «Брак» shows only while someone is seated, so these tables seat a made-up person.
const SEATED = {
    binding: {
        seat_id: 1007,
        worker_id: 7,
        full_name: 'Коваленко Олег',
        post_label: 'Зварник',
        photo_version: null,
        bound_at: '2026-09-19T07:02:00+03:00',
    },
};

function renderWeld(kind: 'welding' | 'soldering' = 'welding') {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <WeldSolderStation
                code="weld_1"
                view={makeStationView({ station_kind: kind }, SEATED)}
                kind={kind}
            />
        </QueryClientProvider>,
    );
}

const NO_ORDERS: StationOrders = { mode: 'both', orders: [] };

function renderAssembly() {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <AssemblyStation
                code="asm_1"
                view={makeStationView(
                    {
                        code: 'asm_1',
                        station_kind: 'assembly',
                        label_uk: 'Збірка 1',
                    },
                    SEATED,
                )}
            />
        </QueryClientProvider>,
    );
}

function dialog() {
    return screen.getByRole('dialog');
}

describe('«Брак» at a work table («КЯ-1»)', () => {
    beforeEach(() => {
        vi.spyOn(productionApi, 'getDefectReasons').mockResolvedValue(REASONS);
        // «ДР-2»: the assembly table asks for its unfinished run — none here.
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
    });

    it('opens on the last scan with the stage before the table chosen', async () => {
        vi.spyOn(productionApi, 'scan').mockResolvedValue(makeScanResult('0000000017'));
        const user = userEvent.setup();
        renderWeld();

        scanBurst('0000000017');
        await screen.findByText('Зараховано: Коваленко Олег.');
        await user.click(screen.getByRole('button', { name: 'Брак' }));

        expect(within(dialog()).getByLabelText('Серійний номер')).toHaveValue('17');
        expect(await within(dialog()).findByRole('button', { name: 'Пробій' })).toHaveAttribute(
            'aria-pressed',
            'false',
        );
        expect(within(dialog()).getByRole('button', { name: 'Зварювання' })).toBeInTheDocument();
        expect(within(dialog()).getByRole('button', { name: 'Збірка' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        // A stage after this table is not offered at all.
        expect(within(dialog()).queryByRole('button', { name: 'Паяння' })).toBeNull();
        expect(within(dialog()).queryByRole('button', { name: 'ВТК' })).toBeNull();
    });

    it('a soldering table defaults to welding and offers three stages', async () => {
        const user = userEvent.setup();
        renderWeld('soldering');

        await user.click(screen.getByRole('button', { name: 'Брак' }));

        expect(within(dialog()).getByRole('button', { name: 'Зварювання' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(within(dialog()).getByRole('button', { name: 'Паяння' })).toBeInTheDocument();
    });

    it('a scan while the form is open fills the serial and records nothing', async () => {
        const scan = vi.spyOn(productionApi, 'scan');
        const user = userEvent.setup();
        renderWeld();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        scanBurst('0000000025');

        await waitFor(() =>
            expect(within(dialog()).getByLabelText('Серійний номер')).toHaveValue('25'),
        );
        expect(scan).not.toHaveBeenCalled();
    });

    it('takes the short number off the label and sends the ten digits («З-12»)', async () => {
        const record = vi
            .spyOn(productionApi, 'floorDefect')
            .mockResolvedValue(defectResult('0000002808', 'Пробій', 'Зварювання'));
        const user = userEvent.setup();
        renderWeld();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        await user.type(within(dialog()).getByLabelText('Серійний номер'), '№ 2808');
        await user.click(
            within(dialog()).getByRole('button', { name: 'Записати брак без причини' }),
        );

        expect(record).toHaveBeenCalledWith(
            expect.objectContaining({ serial: '0000002808', workplace_code: 'weld_1' }),
        );
    });

    it('never pads a read that lost its digits into another pack («З-12»)', async () => {
        const record = vi
            .spyOn(productionApi, 'floorDefect')
            .mockResolvedValue(defectResult('0000002808', null, 'Зварювання'));
        const user = userEvent.setup();
        renderWeld();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        await user.type(within(dialog()).getByLabelText('Серійний номер'), '000000280');
        await user.click(
            within(dialog()).getByRole('button', { name: 'Записати брак без причини' }),
        );

        expect(record).toHaveBeenCalledWith(expect.objectContaining({ serial: '000000280' }));
    });

    it('records the defect and leaves the notice on the screen', async () => {
        const record = vi
            .spyOn(productionApi, 'floorDefect')
            .mockResolvedValue(defectResult('0000000033', 'Пробій', 'Зварювання'));
        const user = userEvent.setup();
        renderWeld();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        await user.type(within(dialog()).getByLabelText('Серійний номер'), '0000000033');
        await user.click(await within(dialog()).findByRole('button', { name: 'Пробій' }));
        await user.click(within(dialog()).getByRole('button', { name: 'Зварювання' }));
        await user.click(within(dialog()).getByRole('button', { name: 'Записати брак' }));

        expect(record).toHaveBeenCalledWith({
            serial: '0000000033',
            workplace_code: 'weld_1',
            defect_reason: 'Пробій',
            defect_stage: 'Зварювання',
        });
        expect(
            await screen.findByText(
                'Брак записано: 0000000033, Пробій, етап Зварювання. Пакет — на полицю браку.',
            ),
        ).toBeInTheDocument();
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
        // «КЯ-10»: the tile names the table that found it, never «ВТК: брак».
        expect(screen.getByText('Зварювання: брак')).toBeInTheDocument();
        expect(screen.queryByText('ВТК: брак')).toBeNull();
    });

    it('records without a reason when the dictionary is empty', async () => {
        vi.mocked(productionApi.getDefectReasons).mockResolvedValue({ reasons: [], stages: [] });
        const record = vi
            .spyOn(productionApi, 'floorDefect')
            .mockResolvedValue(defectResult('0000000041', null, 'Збірка', false));
        const user = userEvent.setup();
        renderWeld();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        expect(
            await within(dialog()).findByText(
                'Довідник причин браку порожній. Брак запишеться без причини.',
            ),
        ).toBeInTheDocument();
        await user.type(within(dialog()).getByLabelText('Серійний номер'), '0000000041');
        await user.click(
            within(dialog()).getByRole('button', { name: 'Записати брак без причини' }),
        );

        expect(record).toHaveBeenCalledWith({
            serial: '0000000041',
            workplace_code: 'weld_1',
            defect_stage: 'Збірка',
        });
        expect(await screen.findByText(/Брак записано: 0000000041, без причини/)).toHaveTextContent(
            'Стіл не закріплений — виробіток нікому не зараховано.',
        );
    });

    it('shows a refusal in the server’s words and closes the form', async () => {
        const sentence = 'Виріб у браку. Бригадир відкриває його на повторний прохід.';
        vi.spyOn(productionApi, 'floorDefect').mockRejectedValue(
            new ApiError(409, { detail: sentence }),
        );
        const user = userEvent.setup();
        renderWeld();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        await user.type(within(dialog()).getByLabelText('Серійний номер'), '0000000058');
        await user.click(
            within(dialog()).getByRole('button', { name: 'Записати брак без причини' }),
        );

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    });

    it('«Скасувати» closes the form and writes nothing', async () => {
        const record = vi.spyOn(productionApi, 'floorDefect');
        const user = userEvent.setup();
        renderWeld();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        await user.click(within(dialog()).getByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
        expect(record).not.toHaveBeenCalled();
    });

    it('«Погана пайка» is offered at soldering and not before it («КЯ-10»)', async () => {
        vi.spyOn(productionApi, 'getDefectReasons').mockResolvedValue({
            reasons: [
                { id: 1, code: 'Пробій' },
                { id: 2, code: 'Погана пайка' },
            ],
            stages: [],
        });
        const user = userEvent.setup();
        const welding = renderWeld('welding');

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        expect(await within(dialog()).findByRole('button', { name: 'Пробій' })).toBeVisible();
        expect(within(dialog()).queryByRole('button', { name: 'Погана пайка' })).toBeNull();
        welding.unmount();

        renderWeld('soldering');
        await user.click(screen.getByRole('button', { name: 'Брак' }));
        expect(await within(dialog()).findByRole('button', { name: 'Погана пайка' })).toBeVisible();
    });

    it('the assembly table offers its own stage only', async () => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(NO_ORDERS);
        const record = vi
            .spyOn(productionApi, 'floorDefect')
            .mockResolvedValue(defectResult('0000000066', null, 'Збірка'));
        const user = userEvent.setup();
        renderAssembly();

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        expect(within(dialog()).getByRole('button', { name: 'Збірка' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(within(dialog()).queryByRole('button', { name: 'Зварювання' })).toBeNull();
        await user.type(within(dialog()).getByLabelText('Серійний номер'), '0000000066');
        await user.click(
            within(dialog()).getByRole('button', { name: 'Записати брак без причини' }),
        );

        expect(record).toHaveBeenCalledWith({
            serial: '0000000066',
            workplace_code: 'asm_1',
            defect_stage: 'Збірка',
        });
    });
});

describe('«Брак» on the holder’s phone («КЯ-1»)', () => {
    const view = makeStationView();

    function renderCard(kind: 'welding' | 'testing') {
        return render(
            <QueryClientProvider client={makeQueryClient()}>
                <BoundCard
                    workplace={{ ...view.workplace, station_kind: kind }}
                    binding={{
                        seat_id: 1051,
                        worker_id: 51,
                        full_name: 'Коваленко Олег',
                        post_label: 'Зварник',
                        photo_version: null,
                        bound_at: '2026-10-25T05:12:00Z',
                    }}
                    movedFrom={null}
                    isReleasing={false}
                    error={null}
                    onRelease={() => {}}
                    onOpenCabinet={() => {}}
                />
            </QueryClientProvider>,
        );
    }

    beforeEach(() => {
        vi.spyOn(productionApi, 'getMyTableDefectReasons').mockResolvedValue(REASONS);
    });

    it('reads the reasons through the phone’s own door, never the station’s («КЯ-10»)', async () => {
        const station = vi.spyOn(productionApi, 'getDefectReasons');
        const user = userEvent.setup();
        renderCard('welding');

        await user.click(screen.getByRole('button', { name: 'Брак' }));

        expect(await within(dialog()).findByRole('button', { name: 'Пробій' })).toBeVisible();
        expect(productionApi.getMyTableDefectReasons).toHaveBeenCalled();
        expect(station).not.toHaveBeenCalled();
    });

    it('records through the phone’s own door and shows the server’s sentence', async () => {
        const sentence =
            'Брак записано: 0000000074, без причини, етап Збірка. Пакет — на полицю браку.';
        const record = vi.spyOn(productionApi, 'myTableDefect').mockResolvedValue({
            ...defectResult('0000000074', null, 'Збірка'),
            message: sentence,
        });
        const user = userEvent.setup();
        renderCard('welding');

        await user.click(screen.getByRole('button', { name: 'Брак' }));
        await user.type(within(dialog()).getByLabelText('Серійний номер'), '0000000074');
        await user.click(
            within(dialog()).getByRole('button', { name: 'Записати брак без причини' }),
        );

        expect(record).toHaveBeenCalledWith({ serial: '0000000074', defect_stage: 'Збірка' });
        expect(await screen.findByText(sentence)).toBeInTheDocument();
    });

    it('is not offered at the testing bench', () => {
        renderCard('testing');

        expect(screen.queryByRole('button', { name: 'Брак' })).toBeNull();
    });
});
