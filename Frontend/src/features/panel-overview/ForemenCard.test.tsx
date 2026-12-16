import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

    describe('faces and a press (P-222)', () => {
        // Foreman 2 has a photograph, foreman 3 has none, and foreman 4
        // is not on this viewer's roster at all.
        const staff = () =>
            fx
                .staff()
                .filter((member) => member.id !== 4)
                .map((member) => (member.id === 2 ? { ...member, photo_version: 7 } : member));
        const rowsWithFaces = () => foremanRows(fx.liveShifts(), fx.liveAttendance(DAY), staff());

        it('draws the roster photograph and opens it full screen from the face', async () => {
            const user = userEvent.setup();
            const onOpen = vi.fn();
            render(<ForemenCard rows={rowsWithFaces()} onOpen={onOpen} />);
            const face = screen.getByRole('button', { name: 'Фото: Бондар Василь Іванович' });
            expect(face.querySelector('img')).toHaveAttribute(
                'src',
                '/api/v1/workers/2/photo?size=thumb&v=7',
            );
            await user.click(face);
            const dialog = await screen.findByRole('dialog');
            expect(within(dialog).getByRole('img')).toHaveAttribute(
                'src',
                '/api/v1/workers/2/photo?size=full&v=7',
            );
            expect(onOpen).not.toHaveBeenCalled();
        });

        it('opens the person from the rest of the row', async () => {
            const user = userEvent.setup();
            const onOpen = vi.fn();
            render(<ForemenCard rows={rowsWithFaces()} onOpen={onOpen} />);
            await user.click(screen.getByRole('button', { name: /^Бондар Василь Іванович/ }));
            expect(onOpen).toHaveBeenCalledWith(2);
            // Without a photograph the initials are part of the row's button.
            await user.click(screen.getByRole('button', { name: /^Мельник/ }));
            expect(onOpen).toHaveBeenLastCalledWith(3);
        });

        it('never puts a button inside a button', () => {
            render(<ForemenCard rows={rowsWithFaces()} onOpen={vi.fn()} />);
            expect(document.querySelector('button button')).toBeNull();
        });

        it('a foreman the viewer’s roster does not carry keeps the initials and opens nothing', () => {
            render(<ForemenCard rows={rowsWithFaces()} onOpen={vi.fn()} />);
            const row = screen.getByText(fx.liveShifts()[2]!.foreman_name).closest('li')!;
            expect(within(row).queryByRole('button')).toBeNull();
            expect(row.querySelector('img')).toBeNull();
        });

        it('without an opener the rows stay text', () => {
            render(<ForemenCard rows={rowsWithFaces()} />);
            expect(screen.queryByRole('button', { name: /^Мельник/ })).toBeNull();
            expect(
                screen.getByRole('button', { name: 'Фото: Бондар Василь Іванович' }),
            ).toBeInTheDocument();
        });
    });
});
