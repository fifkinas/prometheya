import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type CreditablePerson,
    type UnitTimeline as Timeline,
} from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import FindUnitCard from './FindUnitCard';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getUnitTimeline: vi.fn(),
            getCreditable: vi.fn(),
            recredit: vi.fn(),
            rework: vi.fn(),
            scrap: vi.fn(),
            getDeskDefectOptions: vi.fn(),
            markDefect: vi.fn(),
            getChangeBatteryOptions: vi.fn(),
        },
    };
});

const SERIAL = '0000012345';

function timeline(stage: string, corrections: Timeline['events'][number]['corrections'] = []) {
    return {
        unit: {
            serial: SERIAL,
            battery_id: 3,
            battery_name: 'ПА-48',
            current_stage: stage,
            rework_pass: 1,
            defect_reason: null,
            defect_stage: null,
            printed_at: '2026-09-26T05:00:00Z',
            printed_by_name: 'Коваль Ірина',
            discarded_at: null,
            discarded_by_name: null,
        },
        erased: null,
        events: [
            {
                id: 71,
                stage: 'welded',
                pass_no: 1,
                worker_name: 'Іваненко Петро',
                workplace_code: 'w1_1',
                scanned_at: '2026-09-26T06:00:00Z',
                source: 'station',
                defect_reason: null,
                defect_stage: null,
                delta_seconds: 3600,
                corrections,
            },
            {
                id: 72,
                stage: 'reprint',
                pass_no: 1,
                worker_name: 'Іваненко Петро',
                workplace_code: 'w1_1',
                scanned_at: '2026-09-26T06:10:00Z',
                source: 'station',
                defect_reason: null,
                defect_stage: null,
                delta_seconds: 600,
                corrections: [],
            },
        ],
    } satisfies Timeline;
}

const PEOPLE: CreditablePerson[] = [
    {
        worker_id: 5,
        full_name: 'Петренко Олег',
        post_label: 'Зварник',
        production_role: 'welding',
    },
    {
        worker_id: 6,
        full_name: 'Бойко Ганна',
        post_label: 'Паяльник',
        production_role: 'soldering',
    },
    { worker_id: 7, full_name: 'Мельник Іван', post_label: 'Збирач', production_role: null },
];

function renderCard(canCorrect: boolean) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<FindUnitCard canCorrect={canCorrect} />, { wrapper });
}

async function find() {
    await userEvent.type(screen.getByLabelText('Серійний номер'), `${SERIAL}{Enter}`);
    await screen.findAllByText('Іваненко Петро');
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getCreditable).mockResolvedValue(PEOPLE);
    vi.mocked(productionApi.getDeskDefectOptions).mockResolvedValue({
        reasons: [{ id: 1, code: 'Обрив' }],
        stages: ['Паяння', 'Зварювання', 'Збірка', 'ВТК'],
    });
});

describe('«Знайти виріб»: the corrections by right («КЯ-4»)', () => {
    it('draws none of the four for a viewer without correct_production', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(timeline('defect'));
        renderCard(false);
        await find();

        expect(screen.queryByRole('button', { name: /Зарахувати іншому/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /На переробку/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Списати/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Позначити брак/ })).not.toBeInTheDocument();
    });

    it('offers rework and scrap on a defect, and a re-credit on the work scan only', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(timeline('defect'));
        renderCard(true);
        await find();

        expect(await screen.findByRole('button', { name: /На переробку/ })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Списати/ })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Позначити брак/ })).not.toBeInTheDocument();
        // The weld is work; the reprint is a label and is credited to nobody.
        expect(screen.getAllByRole('button', { name: /Зарахувати іншому/ })).toHaveLength(1);
    });

    it('offers «Позначити брак» on a pack still on the floor', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(timeline('welded'));
        renderCard(true);
        await find();

        expect(await screen.findByRole('button', { name: /Позначити брак/ })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /На переробку/ })).not.toBeInTheDocument();
    });

    it('lists a scan’s corrections under it for anybody who reads the pack', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(
            timeline('welded', [
                {
                    from_worker_name: 'Сидоренко Ігор',
                    to_worker_name: 'Іваненко Петро',
                    reason: 'стіл не перезакріпили',
                    corrected_at: '2026-09-26T09:00:00Z',
                    corrected_by_name: 'Старший Зварник',
                },
            ]),
        );
        renderCard(false);
        await find();

        expect(
            await screen.findByText(/з Сидоренко Ігор на Іваненко Петро \(Старший Зварник\)/),
        ).toHaveTextContent('стіл не перезакріпили');
    });
});

describe('«Зарахувати іншому»', () => {
    async function openDialog() {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(timeline('welded'));
        renderCard(true);
        await find();
        await userEvent.click(await screen.findByRole('button', { name: /Зарахувати іншому/ }));
        return screen.findByRole('dialog');
    }

    it('opens a weld on the welders and lets the filter widen to everybody', async () => {
        const dialog = await openDialog();

        expect(await within(dialog).findByText('Петренко Олег')).toBeInTheDocument();
        expect(within(dialog).queryByText('Бойко Ганна')).not.toBeInTheDocument();

        await userEvent.selectOptions(within(dialog).getByLabelText('Ремесло'), 'all');

        expect(within(dialog).getByText('Бойко Ганна')).toBeInTheDocument();
        expect(within(dialog).getByText('Мельник Іван')).toBeInTheDocument();
    });

    it('never offers the person the scan already counts for («КЯ-10»)', async () => {
        vi.mocked(productionApi.getCreditable).mockResolvedValue([
            ...PEOPLE,
            {
                worker_id: 9,
                full_name: 'Іваненко Петро',
                post_label: 'Зварник',
                production_role: 'welding',
            },
        ]);
        const base = timeline('welded');
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue({
            ...base,
            events: base.events.map((event) => ({ ...event, worker_id: 9 })),
        });
        renderCard(true);
        await find();
        await userEvent.click(await screen.findByRole('button', { name: /Зарахувати іншому/ }));
        const dialog = await screen.findByRole('dialog');
        const list = await within(dialog).findByRole('list', { name: 'Кому зарахувати' });

        expect(within(list).getByText('Петренко Олег')).toBeInTheDocument();
        expect(within(list).queryByText('Іваненко Петро')).not.toBeInTheDocument();
    });

    it('waits for a person and a five-character reason, counting as it goes', async () => {
        const dialog = await openDialog();
        const submit = within(dialog).getByRole('button', { name: 'Зарахувати' });

        expect(submit).toBeDisabled();
        await userEvent.click(await within(dialog).findByText('Петренко Олег'));
        expect(submit).toBeDisabled();

        await userEvent.type(within(dialog).getByLabelText('Причина'), 'ok');
        expect(within(dialog).getByText('2 / 300 · щонайменше 5 символів')).toBeInTheDocument();
        expect(submit).toBeDisabled();

        await userEvent.type(within(dialog).getByLabelText('Причина'), ' не той стіл');
        expect(submit).toBeEnabled();
    });

    it('sends the person and the reason and closes only on the server’s yes', async () => {
        vi.mocked(productionApi.recredit).mockResolvedValue({
            event_id: 71,
            serial: SERIAL,
            stage: 'welded',
            from_worker_name: 'Іваненко Петро',
            to_worker_name: 'Петренко Олег',
        });
        const dialog = await openDialog();

        await userEvent.click(await within(dialog).findByText('Петренко Олег'));
        await userEvent.type(within(dialog).getByLabelText('Причина'), '  зварював   Петренко ');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зарахувати' }));

        expect(productionApi.recredit).toHaveBeenCalledWith(71, {
            worker_id: 5,
            reason: 'зварював Петренко',
        });
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(
            await screen.findByText('«Зварено» виробу № 12345 тепер зараховано: Петренко Олег.'),
        ).toBeInTheDocument();
    });

    it('keeps the dialog and says the server’s sentence on a refusal', async () => {
        vi.mocked(productionApi.recredit).mockRejectedValue(
            new ApiError(409, { detail: 'Це сканування вже зараховано цій людині.' }),
        );
        const dialog = await openDialog();

        await userEvent.click(await within(dialog).findByText('Петренко Олег'));
        await userEvent.type(within(dialog).getByLabelText('Причина'), 'не той стіл');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зарахувати' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Це сканування вже зараховано цій людині.',
        );
        expect(screen.getByRole('dialog')).toBeInTheDocument();
    });
});

describe('«Змінити виріб» on one pack («КЯ-14»)', () => {
    it('lists the change among the steps for anybody who reads the pack', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue({
            ...timeline('welded'),
            article_changes: [
                {
                    from_battery_name: 'ПА-36',
                    to_battery_name: 'ПА-48',
                    reason: 'Працівник обрав не той виріб',
                    corrected_at: '2026-09-26T06:05:00Z',
                    corrected_by_name: 'Директор Петро',
                },
            ],
        });
        renderCard(false);
        await find();

        const row = screen.getByText('Виріб змінено: ПА-36 → ПА-48').closest('li');
        expect(row).toHaveTextContent('Директор Петро, причина: Працівник обрав не той виріб');
        // Between the weld at 09:00 and the reprint at 09:10, by time.
        const rows = within(row!.parentElement!).getAllByRole('listitem');
        expect(rows.indexOf(row!)).toBe(2);
        expect(screen.queryByRole('button', { name: /Змінити виріб/ })).not.toBeInTheDocument();
    });

    it('opens the dialog for this pack with its latest step', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(timeline('welded'));
        vi.mocked(productionApi.getChangeBatteryOptions).mockResolvedValue({
            batteries: [],
            current_battery_id: null,
            reasons: ['Інше…'],
            printers: [],
            fallback_label: null,
        });
        renderCard(true);
        await find();

        await userEvent.click(screen.getByRole('button', { name: /Змінити виріб/ }));

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Змінити виріб: 1 шт');
        expect(within(dialog).getByRole('list', { name: 'Обрані вироби' })).toHaveTextContent(
            `№ ${SERIAL.replace(/^0+/, '')}ПА-48ЗвареноІваненко Петро26.09 о 09:00`,
        );
    });

    it('offers no change on a binned label', async () => {
        const binned = timeline('welded');
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue({
            ...binned,
            unit: {
                ...binned.unit,
                discarded_at: '2026-09-26T07:00:00Z',
                discarded_by_name: 'Коваль Ірина',
            },
        });
        renderCard(true);
        await find();

        expect(screen.queryByRole('button', { name: /Змінити виріб/ })).not.toBeInTheDocument();
    });
});

describe('«Позначити брак» at the desk', () => {
    it('sends the reason and the stage picked, or nulls for none', async () => {
        vi.mocked(productionApi.getUnitTimeline).mockResolvedValue(timeline('welded'));
        vi.mocked(productionApi.markDefect).mockResolvedValue({
            ...timeline('defect').unit,
            id: 9,
            current_stage: 'defect',
        } as never);
        renderCard(true);
        await find();

        await userEvent.click(await screen.findByRole('button', { name: /Позначити брак/ }));
        const dialog = await screen.findByRole('dialog');
        await userEvent.selectOptions(
            await within(dialog).findByLabelText('Етап, на якому зроблено брак'),
            'Зварювання',
        );
        await userEvent.click(within(dialog).getByRole('button', { name: 'Позначити брак' }));

        expect(productionApi.markDefect).toHaveBeenCalledWith(SERIAL, {
            defect_reason: null,
            defect_stage: 'Зварювання',
        });
    });
});
