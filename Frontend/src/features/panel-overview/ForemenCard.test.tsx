import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import ForemenCard from './ForemenCard';
import * as fx from './overviewFixtures';
import { foremanRows } from './overviewMath';

const DAY = '2026-11-06';

describe('ForemenCard', () => {
    it('lists each foreman with the statement’s status and the export hour', () => {
        const rows = foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), fx.staff());
        render(<ForemenCard rows={rows} />);
        expect(screen.getByText('вивантаження о 17:40')).toBeInTheDocument();
        expect(screen.getByText('Бондар Василь Іванович')).toBeInTheDocument();
        expect(screen.getByText('Чернетка')).toBeInTheDocument();
        expect(screen.getByText('Закрита')).toBeInTheDocument();
        expect(screen.getByText('Вивантажена')).toBeInTheDocument();
        expect(screen.getByText('збережено 12:31')).toBeInTheDocument();
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('lets the second lines give way when the rows do not fit the card', () => {
        vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(164);
        vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(144);
        const rows = foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), fx.staff());
        render(<ForemenCard rows={rows} />);
        expect(screen.getByRole('list')).toHaveAttribute('data-tight');
    });

    it('keeps the second lines when the rows fit', () => {
        vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(140);
        vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(144);
        const rows = foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), fx.staff());
        render(<ForemenCard rows={rows} />);
        expect(screen.getByRole('list')).not.toHaveAttribute('data-tight');
    });

    it('is never shorter than every foreman on one line', () => {
        vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(40);
        const rows = foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), fx.staff());
        render(<ForemenCard rows={rows} />);
        const card = screen.getByRole('region', { name: 'Зміни бригадирів' });
        // The heading row and each foreman's row, 40 px apiece, inside the
        // card's own borders (jsdom reports its default width for them).
        const style = getComputedStyle(card);
        const borders = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth);
        expect(card.style.minHeight).toBe(`${String(40 * (rows.length + 1) + borders)}px`);
    });

    it('a foreman who appears while the card is open enters with the flash; one already there does not', () => {
        const rows = foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), fx.staff());
        const [first, ...rest] = rows;
        const { rerender } = render(<ForemenCard rows={rest} />);
        expect(document.querySelector('.row-enter')).toBeNull();

        rerender(<ForemenCard rows={rows} />);
        const entered = document.querySelectorAll('.row-enter');
        expect(entered).toHaveLength(1);
        expect(entered[0]).toHaveTextContent(first!.name);
    });

    it('a status that changes on screen cross-fades its chip', () => {
        const rows = foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), fx.staff());
        const { rerender } = render(<ForemenCard rows={rows} />);
        expect(document.querySelector('.chip-in')).toBeNull();

        const changed = rows.map((row, index) =>
            index === 0 ? { ...row, chip: 'Закрита', tone: 'ok' as const } : row,
        );
        rerender(<ForemenCard rows={changed} />);
        expect(document.querySelectorAll('.chip-in')).toHaveLength(1);
        expect(document.querySelectorAll('.chip-out')).toHaveLength(1);
        expect(document.querySelector('.row-enter')).toBeNull();
    });

    it('says nobody has opened a statement on an empty board', () => {
        render(<ForemenCard rows={[]} />);
        expect(
            screen.getByText('Сьогодні жоден бригадир ще не відкривав відомість.'),
        ).toBeInTheDocument();
    });
});
