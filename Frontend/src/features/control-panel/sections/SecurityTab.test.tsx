import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import SecurityTab, { ACCESSES_DOOR_LINE } from './SecurityTab';

// The cards have their own tests; here they are stand-ins, so what is pinned is
// which of them «Доступи й ключі» draws for whom («Р-27» pass 3: moved out of
// «Система» with their gates unchanged).
vi.mock('@/features/control-panel/sections/system/HikConnectPanel', () => ({
    default: () => <p>картка Hik-Connect</p>,
}));
vi.mock('@/features/control-panel/sections/system/AccessesCard', () => ({
    default: () => <p>картка доступів</p>,
}));

describe('SecurityTab', () => {
    it('draws «Доступи та офбординг» for manage_accesses only («И-5b»)', () => {
        render(
            <SecurityTab
                canManageAccesses
                canManageSystem
                viewerRole="super_admin"
                viewerRank={6}
            />,
        );

        expect(screen.getByText('картка доступів')).toBeInTheDocument();
        expect(screen.queryByText(ACCESSES_DOOR_LINE)).not.toBeInTheDocument();
    });

    it('gives the shift lead, whose manage_system opens it, the line and not the card', () => {
        render(
            <SecurityTab
                canManageAccesses={false}
                canManageSystem
                viewerRole="shift_lead"
                viewerRank={5}
            />,
        );

        expect(screen.queryByText('картка доступів')).not.toBeInTheDocument();
        expect(screen.getByText(ACCESSES_DOOR_LINE)).toBeInTheDocument();
        // «ХК-3»: manage_system is the Hik card's door.
        expect(screen.getByText('картка Hik-Connect')).toBeInTheDocument();
    });

    it('draws no Hik card for a personal grant of manage_system below the shift lead («Ж-15c»)', () => {
        render(<SecurityTab canManageAccesses canManageSystem viewerRole="hr" viewerRank={4} />);

        expect(screen.queryByText('картка Hik-Connect')).not.toBeInTheDocument();
        expect(screen.getByText('картка доступів')).toBeInTheDocument();
    });

    it('draws no Hik card without manage_system', () => {
        render(
            <SecurityTab
                canManageAccesses
                canManageSystem={false}
                viewerRole="super_admin"
                viewerRank={6}
            />,
        );

        expect(screen.queryByText('картка Hik-Connect')).not.toBeInTheDocument();
        expect(screen.getByText('картка доступів')).toBeInTheDocument();
    });
});
