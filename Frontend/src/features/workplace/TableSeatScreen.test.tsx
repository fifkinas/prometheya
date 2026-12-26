/**
 * The phone after a table's one code («СК-23»): what each answer of the
 * server says, and what «Пересісти сюди» sends.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi } from '@/api/production.api';
import type { BoundWorker, Seat, Workplace } from '@/api/production.api';
import { NUMBER_NOT_FOUND } from '@/features/auth/signInWords';
import { forgetPositions } from '@/lib/position';

import { SEATED_HANDOVER_MS, TableSeatScreen } from './TableSeatScreen';

vi.mock('@/api/production.api', () => ({
    productionApi: { bindWithCode: vi.fn() },
}));

const TABLE: Workplace = {
    id: 3,
    code: 'w1_3',
    station_kind: 'welding',
    label_uk: 'Зварювання 3',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
};

const ME: BoundWorker = {
    seat_id: 1042,
    worker_id: 42,
    full_name: 'Тест Людина',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-11-01T05:12:00Z',
};

const COLLEAGUE: BoundWorker = { ...ME, seat_id: 1077, worker_id: 77, full_name: 'Петренко Олена' };

function seat(over: Partial<Seat>): Seat {
    return {
        result: 'bound',
        detail: null,
        presence: 'door',
        workplace: TABLE,
        binding: null,
        occupant: null,
        moved_from: null,
        ...over,
    };
}

function renderSeat(value: Seat, onOpenCabinet = vi.fn()) {
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <MemoryRouter>
                <TableSeatScreen
                    seat={value}
                    sessionId="code-abc12345"
                    onOpenCabinet={onOpenCabinet}
                />
            </MemoryRouter>
        </QueryClientProvider>,
    );
    return onOpenCabinet;
}

beforeEach(() => {
    forgetPositions();
    // No geolocation in this browser: the reading is «unavailable» at once.
    vi.stubGlobal('navigator', {});
});

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.mocked(productionApi.bindWithCode).mockReset();
});

describe('TableSeatScreen', () => {
    it('names the table and opens the cabinet on «Стіл» by itself', () => {
        vi.useFakeTimers();
        const open = renderSeat(seat({ binding: ME }));

        expect(
            screen.getByRole('heading', { name: 'Ви за столом «Зварювання 3»' }),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Сканування на цьому столі зараховуються вам.'),
        ).toBeInTheDocument();
        expect(open).not.toHaveBeenCalled();

        act(() => {
            vi.advanceTimersByTime(SEATED_HANDOVER_MS);
        });
        expect(open).toHaveBeenCalledWith(true);
    });

    it('says which table the person was moved from', () => {
        renderSeat(seat({ binding: ME, moved_from: { code: 'w1_1', label_uk: 'Зварювання 1' } }));
        expect(screen.getByText('Вас переміщено зі столу Зварювання 1')).toBeInTheDocument();
    });

    it("shows the server's sentence for a used code, as it came", () => {
        const sentence = 'Цей код уже використано - відскануйте новий код з екрана столу';
        const open = renderSeat(seat({ result: 'used', detail: sentence, workplace: null }));

        expect(screen.getByRole('alert')).toHaveTextContent(sentence);
        expect(screen.getByText('Ви увійшли в систему, але стіл не зайняли.')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Відкрити кабінет' }));
        expect(open).toHaveBeenCalledWith(false);
    });

    it('offers «Що робити?» at the guide card that quotes the refusal («ПГ-5b»)', () => {
        renderSeat(
            seat({
                result: 'used',
                detail: 'Цей код уже використано - відскануйте новий код з екрана столу',
                workplace: null,
            }),
        );
        expect(screen.getByRole('link', { name: 'Що робити?' })).toHaveAttribute(
            'href',
            '/help/login-code-failed',
        );
    });

    it('names the card by the sentence, not by the kind of refusal', () => {
        renderSeat(seat({ result: 'refused', detail: NUMBER_NOT_FOUND, workplace: null }));
        expect(screen.getByRole('link', { name: 'Що робити?' })).toHaveAttribute(
            'href',
            '/help/login-unknown',
        );
    });

    it('offers the sign-in card when no card quotes the refusal', () => {
        renderSeat(seat({ result: 'refused', detail: 'Щось зовсім інше', workplace: null }));
        expect(screen.getByRole('link', { name: 'Що робити?' })).toHaveAttribute(
            'href',
            '/help/login-code-failed',
        );
    });

    it('heads a refusal with no table as a code that did not work, not as a free table', () => {
        // «СК-44», 11.11.2026: «Стіл не зайнято» over a used code read as
        // «the table is free».
        renderSeat(seat({ result: 'used', detail: 'Код застарів', workplace: null }));

        expect(screen.getByRole('heading', { name: 'Код не спрацював' })).toBeInTheDocument();
        expect(screen.queryByText('Стіл не зайнято')).not.toBeInTheDocument();
    });

    it('heads a refusal that names its table with the table', () => {
        renderSeat(seat({ result: 'refused', detail: 'Стіл вимкнено', workplace: TABLE }));
        expect(screen.getByRole('heading', { name: 'Зварювання 3' })).toBeInTheDocument();
    });

    it('names the occupant before offering to displace, and sends their sitting', async () => {
        vi.mocked(productionApi.bindWithCode).mockResolvedValue(seat({ binding: ME }));
        renderSeat(seat({ result: 'occupied', occupant: COLLEAGUE }));

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Петренко Олена');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));

        await waitFor(() =>
            expect(productionApi.bindWithCode).toHaveBeenCalledWith({
                workplace_code: 'w1_3',
                session_id: 'code-abc12345',
                displace: true,
                expected_seat_id: 1077,
                geo: { state: 'unavailable' },
            }),
        );
        expect(
            await screen.findByRole('heading', { name: 'Ви за столом «Зварювання 3»' }),
        ).toBeInTheDocument();
    });

    it('draws a masked occupant as somebody, with no photo, and names the sitting («Ж-15c»)', async () => {
        const masked = (seatId: number): BoundWorker => ({
            ...COLLEAGUE,
            seat_id: seatId,
            worker_id: null,
            full_name: 'приховано',
            photo_version: 3,
        });
        vi.mocked(productionApi.bindWithCode).mockResolvedValue(
            seat({ result: 'occupied', occupant: masked(2002) }),
        );
        renderSeat(seat({ result: 'occupied', occupant: masked(2001) }));

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('приховано');
        expect(within(dialog).queryByRole('alert')).toBeNull();
        expect(document.querySelector('img')).toBeNull();
        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));

        await waitFor(() =>
            expect(productionApi.bindWithCode).toHaveBeenCalledWith(
                expect.objectContaining({ displace: true, expected_seat_id: 2001 }),
            ),
        );
        // Another masked person sits there by now: the same word, another sitting.
        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'За столом тепер інша людина.',
        );
    });

    it('leaves the table to its occupant on cancel and still offers the move', async () => {
        renderSeat(seat({ result: 'occupied', occupant: COLLEAGUE }));

        const dialog = await screen.findByRole('dialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
        // The dialog is closed at once but drawn for its 140 ms exit, holding
        // the same name («Р-27i» i-2); the screen's own line is what stays.
        await waitFor(() => expect(document.querySelector('[data-closing]')).toBeNull());
        expect(screen.getByText('Петренко Олена')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Пересісти сюди' })).toBeInTheDocument();
        expect(productionApi.bindWithCode).not.toHaveBeenCalled();
    });
});
