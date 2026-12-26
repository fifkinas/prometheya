import { QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
    productionApi,
    type BoundWorker,
    type StationDayFeed,
    type StationView,
} from '@/api/production.api';

import { makeQueryClient, makeStationView } from '../stationFixtures';
import DeskDay from './DeskDay';

const A: BoundWorker = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Тестовенко Андрій',
    post_label: 'Збиральник',
    photo_version: null,
    bound_at: '2026-12-17T06:02:00+00:00',
};
const B: BoundWorker = { ...A, seat_id: 1052, worker_id: 52, full_name: 'Пробна Ганна' };

function view(binding: BoundWorker): StationView {
    return makeStationView(
        { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збирання 1' },
        { binding },
    );
}

function feedOf(person: BoundWorker, first: string, last: string): StationDayFeed {
    return {
        seat_id: person.seat_id,
        person_id: person.worker_id,
        has_more: false,
        rows: [
            {
                at: '2026-12-17T09:52:00+00:00',
                until: null,
                kind: 'run',
                table_code: 'asm_1',
                other_table: false,
                count: 20,
                article: 'PRO-8S4P-21700-EVE50E-01',
                battery_name: null,
                first_number: first,
                last_number: last,
                reason: null,
            },
        ],
    };
}

/** A promise the test settles by hand: B's answer has not come yet. */
function deferred<T>() {
    let resolve: (value: T) => void = () => undefined;
    const promise = new Promise<T>((settle) => {
        resolve = settle;
    });
    return { promise, resolve };
}

describe('«Мій день» is the seated person’s alone (P-217 W8, shared table)', () => {
    afterEach(() => vi.restoreAllMocks());

    it('A’s rows are gone the moment B sits, before B’s rows arrive', async () => {
        const bAnswer = deferred<StationDayFeed>();
        let seated = A;
        vi.spyOn(productionApi, 'getStationDay').mockImplementation(() =>
            seated === A ? Promise.resolve(feedOf(A, '0000002873', '0000002892')) : bAnswer.promise,
        );
        const client = makeQueryClient();
        const { rerender } = render(
            <QueryClientProvider client={client}>
                <DeskDay code="asm_1" view={view(A)} onClose={() => undefined} />
            </QueryClientProvider>,
        );
        expect(await screen.findByText('Друк № 2873-2892')).toBeInTheDocument();

        seated = B;
        rerender(
            <QueryClientProvider client={client}>
                <DeskDay code="asm_1" view={view(B)} onClose={() => undefined} />
            </QueryClientProvider>,
        );
        expect(screen.queryByText('Друк № 2873-2892')).toBeNull();
        expect(screen.getByText('Завантажуємо день…')).toBeInTheDocument();

        await act(async () => {
            bAnswer.resolve(feedOf(B, '0000003001', '0000003020'));
            await bAnswer.promise;
        });
        expect(await screen.findByText('Друк № 3001-3020')).toBeInTheDocument();
        expect(screen.queryByText('Друк № 2873-2892')).toBeNull();
    });

    it('draws a masked person’s own day, and never the masked person’s before him («Ж-15c»)', async () => {
        const masked = { ...A, worker_id: null, full_name: 'приховано' };
        const first = { ...masked, seat_id: 1061 };
        const second = { ...masked, seat_id: 1062 };
        const secondAnswer = deferred<StationDayFeed>();
        let seated = first;
        vi.spyOn(productionApi, 'getStationDay').mockImplementation(() =>
            seated === first
                ? Promise.resolve(feedOf(first, '0000002873', '0000002892'))
                : secondAnswer.promise,
        );
        const client = makeQueryClient();
        const { rerender } = render(
            <QueryClientProvider client={client}>
                <DeskDay code="asm_1" view={view(first)} onClose={() => undefined} />
            </QueryClientProvider>,
        );
        expect(await screen.findByText('Друк № 2873-2892')).toBeInTheDocument();

        seated = second;
        rerender(
            <QueryClientProvider client={client}>
                <DeskDay code="asm_1" view={view(second)} onClose={() => undefined} />
            </QueryClientProvider>,
        );
        expect(screen.queryByText('Друк № 2873-2892')).toBeNull();
        expect(screen.getByText('Завантажуємо день…')).toBeInTheDocument();
    });

    it('an answer about anybody else is never drawn', async () => {
        vi.spyOn(productionApi, 'getStationDay').mockResolvedValue(
            feedOf(A, '0000002873', '0000002892'),
        );
        render(
            <QueryClientProvider client={makeQueryClient()}>
                <DeskDay code="asm_1" view={view(B)} onClose={() => undefined} />
            </QueryClientProvider>,
        );
        await act(async () => {
            await Promise.resolve();
        });
        expect(screen.queryByText('Друк № 2873-2892')).toBeNull();
    });
});
