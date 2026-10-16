import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import type { StaffMember } from '@/api/admin.api';
import DossierVisibility from './DossierVisibility';

/**
 * «Ч-2» (16.10.2026): the card's «Видимість» keeps the stealth level and its
 * paperwork, and nothing else. «Поза рейтингом» and «Може відмічати себе»
 * moved to «Права», where the owner asked for every switch of a person —
 * their «За посадою» line went with them (`DossierRights.test.tsx`).
 */
const senior = (over: Partial<StaffMember> = {}): StaffMember => ({
    id: 5,
    unique_code: '105',
    full_name: 'Старший Сергій',
    specialization: 'senior_solderer',
    system_role: 'post_5',
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    marks_own_hours: true,
    can_mark_self: true,
    self_mark_default: true,
    ...over,
});

const renderCard = (form: StaffMember) =>
    render(<DossierVisibility form={form} onChange={() => undefined} />);

describe('DossierVisibility — the stealth level alone', () => {
    it('is headed «Видимість» and offers the stealth level', () => {
        renderCard(senior());

        expect(screen.getByText('Видимість')).toBeInTheDocument();
        expect(screen.getByDisplayValue('Видимий усім')).toBeInTheDocument();
    });

    it('draws neither card switch, whatever the card holds', () => {
        renderCard(senior({ is_hidden_from_rating: true }));

        expect(screen.queryByRole('switch')).toBeNull();
        expect(screen.queryByText(/Може відмічати себе/)).toBeNull();
        expect(screen.queryByText(/Поза рейтингом/)).toBeNull();
        expect(screen.queryByText(/За посадою/)).toBeNull();
    });
});
