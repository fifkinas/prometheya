import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import StationPrintersCard from './StationPrintersCard';
import { productionApi, type WorkplaceWithBinding } from '@/api/production.api';
import { staffApi, type StationPrinter } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * «Принтери столів»: the card for machines the server cannot see («М-6»).
 *
 * Every other printer is described by a serial on the server's own USB. These
 * are described by a PC that calls in, so the card's whole job is to turn five
 * silences into five different errands — walk over with a code, check a cable,
 * switch a PC on, or do nothing. A row that said «не на зв'язку» about a
 * printer the panel itself revoked would send somebody to look at a cable for
 * an hour, which is why the five states are each pinned here.
 *
 * The enrolment code is the second thing: the server keeps only its hash, so
 * the one moment it exists in readable form is on this screen, and a card that
 * forgot to show it costs a walk to another room.
 */

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getStationPrinters: vi.fn(),
        addStationPrinter: vi.fn(),
        newEnrollmentCode: vi.fn(),
        revokePrintAgent: vi.fn(),
        testPrint: vi.fn(),
    },
}));

vi.mock('@/api/production.api', () => ({
    productionApi: { getWorkplaces: vi.fn() },
}));

function agent(over: Partial<StationPrinter> = {}): StationPrinter {
    return {
        agent_id: 1,
        printer_code: 'st_1_2',
        printer_label: 'Принтер столу «Складання 1»',
        hostname: 'assembly-1',
        agent_version: '1.0',
        state: 'serial',
        device: '/dev/godex_assembly',
        last_seen_at: '2026-09-17T10:00:00+03:00',
        enrolled_at: '2026-09-16T08:30:00+03:00',
        registered_by_name: 'Тест Директор',
        revoked_at: null,
        revoked_by_name: null,
        workplaces: [{ code: '1_2', label_uk: 'Складання 1' }],
        ...over,
    };
}

function workplace(over: Partial<WorkplaceWithBinding> = {}): WorkplaceWithBinding {
    return {
        id: 1,
        code: '1_2',
        station_kind: 'assembly',
        label_uk: 'Складання 1',
        is_active: true,
        display_order: 10,
        allowed_posts: null,
        binding: null,
        printer_id: null,
        printer_label: null,
        ...over,
    };
}

function renderCard() {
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
    return render(<StationPrintersCard />, { wrapper });
}

/** The row's own box, so a state line is read off the printer it belongs to. */
async function rowOf(label: string) {
    const name = await screen.findByText(label);
    return name.closest('div.min-w-0')!.parentElement!.parentElement!;
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getStationPrinters).mockResolvedValue([agent()]);
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([workplace()]);
    vi.mocked(staffApi.testPrint).mockResolvedValue({
        status: 'success',
        state: 'serial',
        device: '/dev/godex_assembly',
    });
});

describe('StationPrintersCard', () => {
    it('says which of the five things is true, and what to do about it', async () => {
        vi.mocked(staffApi.getStationPrinters).mockResolvedValue([
            agent(),
            agent({
                agent_id: 2,
                printer_label: 'Принтер столу «Складання 2»',
                state: 'agent_pending',
                hostname: '',
                agent_version: null,
                enrolled_at: null,
                last_seen_at: null,
            }),
            agent({
                agent_id: 3,
                printer_label: 'Принтер столу «Складання 3»',
                state: 'agent_no_device',
            }),
            agent({
                agent_id: 4,
                printer_label: 'Принтер столу «Складання 4»',
                state: 'agent_offline',
                last_seen_at: '2026-09-17T09:12:00+03:00',
            }),
            agent({
                agent_id: 5,
                printer_label: 'Принтер столу «Складання 5»',
                state: 'agent_offline',
                revoked_at: '2026-09-17T09:40:00+03:00',
                revoked_by_name: 'Тест Директор',
            }),
        ]);
        renderCard();

        expect(await rowOf('Принтер столу «Складання 1»')).toHaveTextContent(
            "на зв'язку · принтер видно",
        );
        expect(await rowOf('Принтер столу «Складання 2»')).toHaveTextContent(
            'Введіть код реєстрації на ПК столу',
        );
        expect(await rowOf('Принтер столу «Складання 3»')).toHaveTextContent(
            'Перевірте кабель USB і живлення принтера',
        );
        expect(await rowOf('Принтер столу «Складання 4»')).toHaveTextContent(
            "не на зв'язку з 17.09 о 09:12",
        );
        // The revoked row is read before the probe: the server answers
        // `agent_offline` for it too — truthfully, it stopped polling — and
        // «не на зв'язку» would send somebody to look for a cable fault the
        // panel itself created.
        const revoked = await rowOf('Принтер столу «Складання 5»');
        expect(revoked).toHaveTextContent('відкликано 17.09 о 09:40 · Тест Директор');
        expect(revoked).not.toHaveTextContent("не на зв'язку з");
    });

    it('shows the code once, with the two lines that are typed on the station PC', async () => {
        vi.mocked(staffApi.newEnrollmentCode).mockResolvedValue({
            agent_id: 1,
            enrollment_code: 'AB3K-7XQ2',
            expires_in_minutes: 15,
        });
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Новий код' }));

        expect(await screen.findByText('AB3K-7XQ2')).toBeInTheDocument();
        expect(
            screen.getByText('sudo -u printagent prometheya-agent enroll AB3K-7XQ2'),
        ).toBeInTheDocument();
        expect(
            screen.getByText('sudo systemctl enable --now prometheya-print-agent'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(/Код реєстрації дійсний 15 хвилин, показується один раз/),
        ).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Сховати код' }));
        expect(screen.queryByText('AB3K-7XQ2')).toBeNull();
    });

    it('asks before revoking, and says what the table loses until somebody walks over', async () => {
        vi.mocked(staffApi.revokePrintAgent).mockResolvedValue({ status: 'success' });
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Відкликати' }));

        const dialog = await screen.findByRole('dialog', { name: /Відкликати агент принтера/ });
        expect(dialog).toHaveTextContent('Стіл перестане друкувати етикетки одразу');
        expect(staffApi.revokePrintAgent).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Відкликати' }));
        await waitFor(() => expect(staffApi.revokePrintAgent).toHaveBeenCalledWith(1));
    });

    it('offers no test print for a machine no agent has enrolled on yet', async () => {
        vi.mocked(staffApi.getStationPrinters).mockResolvedValue([
            agent({ state: 'agent_pending', enrolled_at: null, last_seen_at: null }),
        ]);
        renderCard();

        // Nothing to test: the state line already answers what a press would.
        expect(await screen.findByText('очікує реєстрації')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Тестовий друк' })).toBeNull();
    });

    it('a revoked row offers registration again instead of another revoke', async () => {
        vi.mocked(staffApi.getStationPrinters).mockResolvedValue([
            agent({ revoked_at: '2026-09-17T09:40:00+03:00', revoked_by_name: 'Тест Директор' }),
        ]);
        renderCard();

        expect(
            await screen.findByRole('button', { name: 'Зареєструвати знову' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Відкликати' })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Тестовий друк' })).toBeNull();
    });

    it('offers only assembly tables that have no printer of their own', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            workplace(),
            workplace({ id: 2, code: '1_3', label_uk: 'Складання 2', printer_id: 9 }),
            workplace({ id: 3, code: '2_1', label_uk: 'Зварювання 1', station_kind: 'welding' }),
        ]);
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Додати принтер столу/ }));

        const picker = await screen.findByLabelText('Стіл');
        expect(
            within(picker).getByRole('option', { name: 'Складання 1 (1_2)' }),
        ).toBeInTheDocument();
        // A table that already prints somewhere, and a bench that never mints —
        // pointing either at a new machine is a mistake with paper behind it.
        expect(within(picker).queryByRole('option', { name: /Складання 2/ })).toBeNull();
        expect(within(picker).queryByRole('option', { name: /Зварювання 1/ })).toBeNull();
    });

    it('creates the printer and hands back the code in the same motion', async () => {
        vi.mocked(staffApi.addStationPrinter).mockResolvedValue({
            agent_id: 7,
            enrollment_code: 'QW9T-4RM2',
            expires_in_minutes: 15,
            printer_code: 'st_1_2',
            printer_label: 'Принтер столу «Складання 1»',
        });
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Додати принтер столу/ }));
        await user.selectOptions(await screen.findByLabelText('Стіл'), '1');
        await user.click(screen.getByRole('button', { name: 'Створити і видати код' }));

        // 30x20 without touching the roll picker: the badge roll is the default
        // because it is the roll the owner chose for the unit label («М-14»).
        await waitFor(() => expect(staffApi.addStationPrinter).toHaveBeenCalledWith(1, '30x20'));
        // The row it belongs to is one refetch away, so the code is drawn under
        // the card rather than waiting for a list that has not arrived.
        expect(await screen.findByText('QW9T-4RM2')).toBeInTheDocument();
    });

    it('offers the three rolls the plant has, badge paper first', async () => {
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Додати принтер столу/ }));
        const rolls = await screen.findByLabelText('Рулон');

        expect(
            within(rolls)
                .getAllByRole('option')
                .map((option) => (option as HTMLOptionElement).value),
        ).toEqual(['30x20', '58x40', '65x20']);
        expect((rolls as HTMLSelectElement).value).toBe('30x20');
    });

    it('creates on another roll once somebody picks one', async () => {
        vi.mocked(staffApi.addStationPrinter).mockResolvedValue({
            agent_id: 8,
            enrollment_code: 'ZX1P-8KM3',
            expires_in_minutes: 15,
            printer_code: 'st_1_2',
            printer_label: 'Принтер столу «Складання 1»',
        });
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Додати принтер столу/ }));
        await user.selectOptions(await screen.findByLabelText('Стіл'), '1');
        await user.selectOptions(await screen.findByLabelText('Рулон'), '58x40');
        await user.click(screen.getByRole('button', { name: 'Створити і видати код' }));

        await waitFor(() => expect(staffApi.addStationPrinter).toHaveBeenCalledWith(1, '58x40'));
    });

    it('says plainly when no table has a printer of its own yet', async () => {
        vi.mocked(staffApi.getStationPrinters).mockResolvedValue([]);
        renderCard();

        expect(
            await screen.findByText(/Жоден стіл ще не має власного принтера/),
        ).toBeInTheDocument();
    });
});
