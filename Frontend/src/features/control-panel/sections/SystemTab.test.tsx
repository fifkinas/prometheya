import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SystemTab from './SystemTab';

// The cards themselves have their own tests; here they are stand-ins, so what
// is pinned is the tab: which cards it draws for whom, and that one card's
// crash stays inside that card.
const hostLoad = vi.hoisted(() => ({ broken: false }));

vi.mock('@/features/control-panel/sections/system/HostLoadPanel', () => ({
    default: () => {
        if (hostLoad.broken)
            throw new TypeError("Cannot read properties of undefined (reading 'min')");
        return <p>картка навантаження</p>;
    },
}));
vi.mock('@/features/control-panel/sections/system/RetentionPanel', () => ({
    default: () => <p>картка зберігання</p>,
}));
vi.mock('@/features/control-panel/sections/system/MergeRulesPanel', () => ({
    default: () => <p>картка злиття</p>,
}));
vi.mock('@/features/control-panel/sections/system/HikConnectPanel', () => ({
    default: () => <p>картка Hik-Connect</p>,
}));
vi.mock('@/features/control-panel/sections/system/WorkBreaksCard', () => ({
    default: () => <p>картка перерв</p>,
}));

const DOOR_LINE = 'Вікна зберігання даних змінюють керівник зміни, директор і програміст';

beforeEach(() => {
    hostLoad.broken = false;
});

describe('SystemTab («Ш-5»: the retention card behind rank 5, every card in a boundary)', () => {
    it('below rank 5 the retention card is not drawn, and one line says who changes it', () => {
        render(<SystemTab viewerRole="hr" viewerRank={4} />);

        expect(screen.queryByText('картка зберігання')).not.toBeInTheDocument();
        expect(screen.getByText(DOOR_LINE)).toBeInTheDocument();
        expect(screen.getByText('картка навантаження')).toBeInTheDocument();
        expect(screen.getByText('картка злиття')).toBeInTheDocument();
        // «ХК-3»: the section's own MANAGE_SYSTEM is the card's door.
        expect(screen.getByText('картка Hik-Connect')).toBeInTheDocument();
        expect(screen.getByText('картка перерв')).toBeInTheDocument();
    });

    it.each([
        ['shift_lead', 5],
        ['super_admin', 6],
        ['programmer', 6],
    ])('%s (rank %i) sees the card', (role, rank) => {
        render(<SystemTab viewerRole={role} viewerRank={rank} />);

        expect(screen.getByText('картка зберігання')).toBeInTheDocument();
        expect(screen.queryByText(DOOR_LINE)).not.toBeInTheDocument();
    });

    it('a rank the server did not send falls back to the role', () => {
        render(<SystemTab viewerRole="sub_admin" viewerRank={null} />);

        expect(screen.getByText(DOOR_LINE)).toBeInTheDocument();
    });

    it('a card that throws says so, and the others stay', () => {
        hostLoad.broken = true;
        // React reports a caught render error to the console; it is the point here.
        const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});

        render(<SystemTab viewerRole="super_admin" viewerRank={6} />);

        expect(
            screen.getByText(
                'Картка «Навантаження сервера» не відкрилася — перезавантажте сторінку',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Перезавантажити сторінку' }),
        ).toBeInTheDocument();
        expect(screen.getByText('картка зберігання')).toBeInTheDocument();
        expect(screen.getByText('картка злиття')).toBeInTheDocument();
        expect(screen.getByText('картка перерв')).toBeInTheDocument();
        quiet.mockRestore();
    });
});
