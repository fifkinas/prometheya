import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { instructionsApi, type InstructionSummary } from '@/api/instructions.api';

import { makeQueryClient, makeStationView } from './stationFixtures';
import StationInstructions from './StationInstructions';

function row(
    id: number,
    title: string,
    spec_code: string | null,
    battery_id: number | null,
): InstructionSummary {
    return {
        id,
        title,
        kind: 'process',
        spec_code,
        battery_id,
        display_order: id,
        is_published: true,
        created_at: '2026-09-11T08:00:00+00:00',
        updated_at: '2026-09-11T08:00:00+00:00',
        media: [],
    };
}

const VIEW = makeStationView(
    { station_kind: 'welding' },
    { current_battery: { id: 12, name: '4S2P', display_name: null, norm: 10, norm_weld: null } },
);

function renderOpen(view: typeof VIEW) {
    const user = userEvent.setup();
    render(
        <QueryClientProvider client={makeQueryClient()}>
            <StationInstructions view={view} />
        </QueryClientProvider>,
    );
    return user.click(screen.getByRole('button', { name: 'Інструкції' }));
}

const titles = async () =>
    (await screen.findAllByRole('listitem')).map(
        (item) => within(item).getByRole('button').textContent,
    );

beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
});

describe('StationInstructions', () => {
    it("shows the article's and the trade's instructions in a sheet, and folds away", async () => {
        const list = vi
            .spyOn(instructionsApi, 'list')
            .mockResolvedValue([
                row(1, 'Налаштування зварювального апарата', 'welder', null),
                row(2, 'Пакування 4S2P', null, 12),
                row(3, 'Паяння балансира', 'solderer', null),
                row(4, 'Пакування 8S4P', null, 13),
            ]);
        const user = userEvent.setup();
        render(
            <QueryClientProvider client={makeQueryClient()}>
                <StationInstructions view={VIEW} />
            </QueryClientProvider>,
        );

        const toggle = screen.getByRole('button', { name: 'Інструкції' });
        expect(toggle).toHaveAttribute('aria-expanded', 'false');
        // Folded, it asks the server nothing.
        expect(list).not.toHaveBeenCalled();

        await user.click(toggle);

        expect(toggle).toHaveAttribute('aria-expanded', 'true');
        expect(screen.getByRole('complementary', { name: 'Інструкції' })).toBeInTheDocument();
        const items = await screen.findAllByRole('listitem');
        // The current article first, then the welders' own.
        expect(items.map((item) => within(item).getByRole('button').textContent)).toEqual([
            expect.stringContaining('Пакування 4S2P'),
            expect.stringContaining('Налаштування зварювального апарата'),
        ]);
        expect(screen.queryByText('Паяння балансира')).toBeNull();
        expect(screen.queryByText('Пакування 8S4P')).toBeNull();

        await user.click(toggle);

        expect(toggle).toHaveAttribute('aria-expanded', 'false');
        expect(screen.queryByText('Пакування 4S2P')).toBeNull();
    });

    it('closes the sheet by «Закрити»', async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([
            row(1, 'Налаштування зварювального апарата', 'welder', null),
        ]);
        const user = userEvent.setup();
        await renderOpen(VIEW);
        const sheet = screen.getByRole('complementary', { name: 'Інструкції' });

        await user.click(within(sheet).getByRole('button', { name: 'Закрити' }));

        expect(screen.queryByRole('complementary', { name: 'Інструкції' })).toBeNull();
        expect(screen.getByRole('button', { name: 'Інструкції' })).toHaveAttribute(
            'aria-expanded',
            'false',
        );
    });

    it('closes the sheet on a tap outside it and stays open on a tap inside', async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([
            row(1, 'Налаштування зварювального апарата', 'welder', null),
        ]);
        await renderOpen(VIEW);
        const sheet = screen.getByRole('complementary', { name: 'Інструкції' });

        fireEvent.pointerDown(within(sheet).getByRole('heading', { name: 'Інструкції' }));
        expect(screen.getByRole('complementary', { name: 'Інструкції' })).toBeInTheDocument();

        fireEvent.pointerDown(document.body);
        expect(screen.queryByRole('complementary', { name: 'Інструкції' })).toBeNull();
    });

    it("still shows the trade's general instructions when no article is current", async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([
            row(1, 'Налаштування зварювального апарата', 'welder', null),
            row(2, 'Пакування 4S2P', null, 12),
        ]);
        await renderOpen(makeStationView({ station_kind: 'welding' }, { current_battery: null }));

        expect(await titles()).toEqual([
            expect.stringContaining('Налаштування зварювального апарата'),
        ]);
        expect(screen.queryByText('Для цього столу інструкцій ще немає')).toBeNull();
    });

    it("leaves out the trade's instructions for another article", async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([
            row(1, 'Налаштування зварювального апарата', 'welder', null),
            row(5, 'Зварювання стрічки 8S4P', 'welder', 13),
            row(6, 'Зварювання стрічки 4S2P', 'welder', 12),
        ]);
        await renderOpen(VIEW);

        // The current article's welders' note once, in the article half; the
        // note for 8S4P nowhere.
        expect(await titles()).toEqual([
            expect.stringContaining('Зварювання стрічки 4S2P'),
            expect.stringContaining('Налаштування зварювального апарата'),
        ]);
        expect(screen.queryByText('Зварювання стрічки 8S4P')).toBeNull();
    });
});
