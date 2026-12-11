import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { instructionsApi } from '@/api/instructions.api';
import { makeQueryClient, makeStationView } from '@/features/stations/stationFixtures';
import StationInstructions from '@/features/stations/StationInstructions';

import { guideCard } from './guide';
import { StationHelpProvider } from './stationHelp';
import { WhatToDo } from './WhatToDo';

const WELDING = makeStationView({ station_kind: 'welding' });
const ASSEMBLY_ON_PC = makeStationView(
    { station_kind: 'assembly' },
    {
        printer: {
            label_uk: 'Принтер столу',
            own: true,
            state: 'agent_offline',
            detail: null,
            last_seen_at: null,
        },
    },
);

function renderScreen(view: typeof WELDING, press = true) {
    const user = userEvent.setup();
    render(
        <QueryClientProvider client={makeQueryClient()}>
            <StationHelpProvider>
                {press && <WhatToDo card={guideCard('screen-no-link')} />}
                <StationInstructions view={view} />
            </StationHelpProvider>
        </QueryClientProvider>,
    );
    return user;
}

beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(instructionsApi, 'list').mockResolvedValue([]);
});

describe('the station sheet with the guide', () => {
    it('opens on the guide: the start of a shift first, then the groups with their counts', async () => {
        const user = renderScreen(WELDING, false);
        await user.click(screen.getByRole('button', { name: 'Інструкції' }));
        const start = screen.getByRole('button', { name: /Початок зміни/ });
        expect(start).toHaveTextContent('5 кроків');
        expect(screen.getByRole('button', { name: /Сканер/ })).toBeInTheDocument();
        // A welding table prints nothing: its printer group is hidden, and said so.
        expect(
            screen.queryByRole('button', { name: /ПК столу і принтер/ }),
        ).not.toBeInTheDocument();
        expect(screen.getByText(/Цей стіл без принтера/)).toBeInTheDocument();
        expect(screen.getByText('Інструкції цього столу')).toBeInTheDocument();
    });

    it('walks into a group and a card, and «Назад» walks back the same way', async () => {
        const user = renderScreen(ASSEMBLY_ON_PC, false);
        await user.click(screen.getByRole('button', { name: 'Інструкції' }));
        expect(screen.getByRole('button', { name: /Початок зміни/ })).toHaveTextContent('6 кроків');
        await user.click(screen.getByRole('button', { name: /ПК столу і принтер/ }));
        await user.click(screen.getByRole('button', { name: /Принтер не готовий/ }));
        expect(screen.getByRole('heading', { name: 'Принтер не готовий' })).toBeInTheDocument();
        expect(screen.getByText('Не допомогло - покличте бригадира.')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Назад' }));
        expect(screen.getByRole('button', { name: /Принтер не готовий/ })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Назад' }));
        expect(screen.getByRole('button', { name: /Початок зміни/ })).toBeInTheDocument();
    });

    it('«Що робити?» opens the sheet at its own card, and «Назад» goes to the guide', async () => {
        const user = renderScreen(WELDING);
        await user.click(screen.getByRole('button', { name: 'Що робити?' }));
        expect(screen.getByRole('heading', { name: "Немає зв'язку" })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Назад' }));
        expect(screen.getByRole('button', { name: /Початок зміни/ })).toBeInTheDocument();
    });

    it('forgets the way when it closes: the next person opens it at its top', async () => {
        const user = renderScreen(WELDING);
        await user.click(screen.getByRole('button', { name: 'Що робити?' }));
        await user.click(screen.getByRole('button', { name: 'Закрити' }));
        await user.click(screen.getByRole('button', { name: 'Інструкції' }));
        expect(screen.getByRole('button', { name: /Початок зміни/ })).toBeInTheDocument();
    });
});

describe('WhatToDo', () => {
    it('draws nothing outside a station screen, where there is no sheet to open', () => {
        const { container } = render(<WhatToDo card={guideCard('screen-no-link')} />);
        expect(container).toBeEmptyDOMElement();
    });
});
