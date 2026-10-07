import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { LiveAttendanceMark } from '@/api/director.api';
import DayMarksModal from './DayMarksModal';

function mark(fields: Partial<LiveAttendanceMark>): LiveAttendanceMark {
    return {
        att_id: 1,
        foreman: 'Шпак Жанна Іванівна',
        is_present: false,
        hours: 0,
        minutes: 0,
        live_hours: 0,
        live_minutes: 0,
        absence_reason: 'sick',
        comment: null,
        ...fields,
    };
}

function renderModal(marks: LiveAttendanceMark[]) {
    return render(
        <DayMarksModal
            name="Спірна Працівниця"
            isoDate="2026-10-06"
            marks={marks}
            onClose={vi.fn()}
        />,
    );
}

describe('DayMarksModal («Х-8»)', () => {
    it('names who overwrote a locked mark', () => {
        renderModal([
            mark({ locked_at: '06.10 10:15', locked_by_name: 'Директор Перезапису Петрович' }),
        ]);

        expect(screen.getByText(/· перезаписав Директор П\. П\./)).toBeInTheDocument();
    });

    it('falls back to «керівник» when the name did not come', () => {
        renderModal([mark({ locked_at: '06.10 10:15', locked_by_name: null })]);

        expect(screen.getByText(/· перезаписав керівник/)).toBeInTheDocument();
    });

    it('says nothing about an overwrite on an ordinary mark', () => {
        renderModal([mark({})]);

        expect(screen.queryByText(/перезаписав/)).not.toBeInTheDocument();
    });
});
