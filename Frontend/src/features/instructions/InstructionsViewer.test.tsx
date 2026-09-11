import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyProfile } from '@/api/authService';
import { instructionsApi, type InstructionSummary } from '@/api/instructions.api';

import { EmbeddedInstructions } from './InstructionsViewer';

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

const ITEMS = [
    row(1, 'Зварювання стрічки', 'welder', 12),
    row(2, 'Паяння балансира', 'solderer', 13),
    row(3, 'Пакування 4S2P', null, 12),
];

function renderViewer() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <EmbeddedInstructions />
        </QueryClientProvider>,
    );
}

const rowButton = (title: string) => screen.queryByRole('button', { name: new RegExp(title) });

beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(instructionsApi, 'list').mockResolvedValue(ITEMS);
    // The worker is a solderer: the post tab must open on that, not on the
    // first post in the list.
    vi.spyOn(authApi, 'getProfile').mockResolvedValue({
        specialization: 'solderer',
    } as MyProfile);
});

describe('InstructionsViewer', () => {
    it("opens on the worker's post and filters by the post chosen", async () => {
        const user = userEvent.setup();
        renderViewer();

        expect(await screen.findByRole('button', { name: /Паяння балансира/ })).toBeInTheDocument();
        expect(rowButton('Зварювання стрічки')).toBeNull();

        await user.selectOptions(screen.getByLabelText('Посада'), 'welder');

        expect(rowButton('Зварювання стрічки')).toBeInTheDocument();
        expect(rowButton('Паяння балансира')).toBeNull();
        expect(rowButton('Пакування 4S2P')).toBeNull();
    });

    it('filters by the article on the other tab', async () => {
        const user = userEvent.setup();
        renderViewer();

        await screen.findByRole('button', { name: /Паяння балансира/ });
        await user.click(screen.getByRole('tab', { name: 'За виробом' }));

        // The first article in the list, and everything filed under it.
        expect(rowButton('Зварювання стрічки')).toBeInTheDocument();
        expect(rowButton('Пакування 4S2P')).toBeInTheDocument();
        expect(rowButton('Паяння балансира')).toBeNull();

        // No battery list reaches a worker: the card is named by its number.
        await user.selectOptions(screen.getByLabelText('Виріб'), 'Виріб №13');

        expect(rowButton('Паяння балансира')).toBeInTheDocument();
        expect(rowButton('Зварювання стрічки')).toBeNull();
        expect(rowButton('Пакування 4S2P')).toBeNull();
    });

    it('names an article by the name the server sends, not by its card number', async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([
            { ...row(1, 'Зварювання стрічки', 'welder', 12), battery_name: '8S4P Альфа' },
            { ...row(2, 'Паяння балансира', 'solderer', 13), battery_name: null },
        ]);
        const user = userEvent.setup();
        renderViewer();

        await screen.findByRole('button', { name: /Паяння балансира/ });
        await user.click(screen.getByRole('tab', { name: 'За виробом' }));

        expect(screen.getByRole('option', { name: '8S4P Альфа' })).toBeInTheDocument();
        expect(screen.queryByRole('option', { name: 'Виріб №12' })).toBeNull();
        // A null name is a card that is gone: the number is all there is.
        expect(screen.getByRole('option', { name: 'Виріб №13' })).toBeInTheDocument();
    });

    it('marks a draft, which only a MANAGE_SYSTEM reader is sent', async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([
            { ...row(4, 'Чернетка паяння', 'solderer', null), is_published: false },
            ...ITEMS,
        ]);
        renderViewer();

        const draft = await screen.findByRole('button', { name: /Чернетка паяння/ });
        expect(draft).toHaveTextContent('Не опубліковано');
        expect(rowButton('Паяння балансира')).not.toHaveTextContent('Не опубліковано');
    });
});
