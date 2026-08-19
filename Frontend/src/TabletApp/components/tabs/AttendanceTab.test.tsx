import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ConfirmProvider } from '@/components/ui';
import type { WorkerInfo } from '@/types';
import AttendanceTab, { type AttendanceRecord } from './AttendanceTab';

const worker: WorkerInfo = {
    id: 5,
    unique_code: 'W-5',
    full_name: 'Іван Коментований',
    system_role: 'worker',
    specialization: 'solderer',
};

const markedRecord: AttendanceRecord = {
    isPresent: true,
    hours: 9,
    minutes: 0,
    absence_reason: null,
    comment: 'запізнився',
};

function renderTab(overrides: {
    attendance?: Record<number, AttendanceRecord>;
    othersComments?: { worker_id: number; foreman_name: string; comment: string }[];
    onSaveComment?: (workerId: number, text: string) => void;
}) {
    return render(
        // WorkerInfoModal inside the tab pulls useConfirm, so the provider wraps it.
        <ConfirmProvider>
            <AttendanceTab
                attendance={overrides.attendance ?? {}}
                filteredWorkers={[worker]}
                availableSpecs={['solderer']}
                othersComments={overrides.othersComments ?? []}
                toggleAttendance={vi.fn()}
                handleHoursChange={vi.fn()}
                handleHoursBlur={vi.fn()}
                handleMinutesChange={vi.fn()}
                deleteWorker={vi.fn()}
                onSaveComment={overrides.onSaveComment ?? vi.fn()}
            />
        </ConfirmProvider>,
    );
}

describe('AttendanceTab comments', () => {
    it('saves the edited note through onSaveComment', async () => {
        const onSaveComment = vi.fn();
        renderTab({ attendance: { 5: markedRecord }, onSaveComment });

        await userEvent.click(screen.getByRole('button', { name: 'Коментар: Іван Коментований' }));
        const box = screen.getByLabelText('Текст коментаря');
        expect(box).toHaveValue('запізнився');

        await userEvent.clear(box);
        await userEvent.type(box, 'пішов о 15:00');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти коментар' }));

        expect(onSaveComment).toHaveBeenCalledWith(5, 'пішов о 15:00');
    });

    it('refuses a note on an unmarked worker but still shows the others', async () => {
        const onSaveComment = vi.fn();
        renderTab({
            attendance: {},
            othersComments: [{ worker_id: 5, foreman_name: 'Бригадир Два', comment: 'хворіє' }],
            onSaveComment,
        });

        await userEvent.click(screen.getByRole('button', { name: 'Коментар: Іван Коментований' }));

        // No mark, no textarea — a note attaches to a mark, never creates one.
        expect(screen.queryByLabelText('Текст коментаря')).not.toBeInTheDocument();
        expect(
            screen.getByText('Спочатку відмітьте працівника — коментар додається до відмітки.'),
        ).toBeInTheDocument();
        expect(screen.getByText('Бригадир Два:')).toBeInTheDocument();
        expect(screen.getByText('хворіє')).toBeInTheDocument();
    });
});

describe('AttendanceTab locked marks', () => {
    it('shows the lock and refuses every control on a mark the director settled', () => {
        renderTab({
            attendance: {
                5: { ...markedRecord, lockedAt: '2026-08-19T10:15:00+03:00' },
            },
        });

        expect(screen.getByText('🔒 Закріплено керівництвом')).toBeInTheDocument();
        expect(screen.getByLabelText('Годин: Іван Коментований')).toBeDisabled();
        expect(screen.getByLabelText('Хвилин: Іван Коментований')).toBeDisabled();
        expect(
            screen.getByRole('switch', { name: 'Присутність: Іван Коментований' }),
        ).toBeDisabled();
    });

    it('leaves an ordinary mark editable', () => {
        renderTab({ attendance: { 5: markedRecord } });

        expect(screen.queryByText('🔒 Закріплено керівництвом')).not.toBeInTheDocument();
        expect(screen.getByLabelText('Годин: Іван Коментований')).toBeEnabled();
        expect(
            screen.getByRole('switch', { name: 'Присутність: Іван Коментований' }),
        ).toBeEnabled();
    });
});
