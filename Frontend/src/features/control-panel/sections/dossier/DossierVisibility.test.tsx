import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import type { StaffMember } from '@/api/admin.api';
import DossierVisibility from './DossierVisibility';

/**
 * «Ч-1»: the switch «Може відмічати себе» follows the post, and the card says
 * where it starts on this person's post, so a hand-set deviation is visible.
 * The value is the server's (`self_mark_default` on the staff row).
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
    ...over,
});

const renderCard = (form: StaffMember) =>
    render(<DossierVisibility form={form} onChange={() => undefined} />);

describe('DossierVisibility — the post default beside «Може відмічати себе»', () => {
    it('says «увімкнено» for a senior, whose post starts with it on', () => {
        renderCard(senior({ can_mark_self: true, self_mark_default: true }));

        expect(screen.getByRole('switch', { name: /Може відмічати себе/ })).toBeChecked();
        expect(screen.getByText('За посадою: увімкнено')).toBeInTheDocument();
    });

    it('says «вимкнено» for a shift lead, and shows the hand-set deviation as it stands', () => {
        renderCard(
            senior({
                specialization: 'shift_supervisor',
                can_mark_self: true,
                self_mark_default: false,
            }),
        );

        expect(screen.getByRole('switch', { name: /Може відмічати себе/ })).toBeChecked();
        expect(screen.getByText('За посадою: вимкнено')).toBeInTheDocument();
    });

    it('says nothing when an older backend sends no default', () => {
        renderCard(senior({ can_mark_self: false }));

        expect(screen.getByRole('switch', { name: /Може відмічати себе/ })).toBeInTheDocument();
        expect(screen.queryByTestId('self-mark-default')).not.toBeInTheDocument();
    });

    it('is not drawn where the switch is not drawn', () => {
        renderCard(senior({ marks_own_hours: false, self_mark_default: false }));

        expect(screen.queryByRole('switch', { name: /Може відмічати себе/ })).toBeNull();
        expect(screen.queryByText(/За посадою/)).toBeNull();
    });
});
