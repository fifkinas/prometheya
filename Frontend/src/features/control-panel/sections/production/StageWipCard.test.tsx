import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { ProductionDashboard } from '@/api/production.api';

import StageWipCard from './StageWipCard';

type WipRow = ProductionDashboard['wip'][number];

const row = (over: Partial<WipRow> = {}): WipRow => ({
    battery_id: 3,
    battery_name: 'ПА-48',
    assembled: 0,
    welded: 0,
    soldered: 0,
    ready: 0,
    defect: 0,
    ...over,
});

/** One article’s figures, in the order the head names them. */
function figures(article: string): string[] {
    const line = screen.getByRole('rowheader', { name: article }).closest('tr')!;
    const cells = within(line).getAllByRole('cell');
    return cells.map((cell) => cell.textContent ?? '');
}

describe('StageWipCard', () => {
    it('names five stages of work and no state of paper', () => {
        // «Зібрано» came off this card on 19.09.2026, when it counted labels
        // off the roll, and came back with «П-1», when it came to mean a
        // holder the assembly bench scanned. Paper is counted on «Столи»:
        // neither «Надруковано» nor «Викинуто» belongs on a board of racks.
        render(<StageWipCard rows={[row({ assembled: 1 })]} />);

        expect(screen.getAllByRole('columnheader').map((head) => head.textContent)).toEqual([
            'Виріб',
            'Зібрано',
            'Зварено',
            'Спаяно',
            'Готово',
            'Брак',
        ]);
    });

    it('reads one article’s figures in the order of the line', () => {
        render(
            <StageWipCard
                rows={[row({ assembled: 4, welded: 2, soldered: 1, ready: 5, defect: 3 })]}
            />,
        );

        expect(figures('ПА-48')).toEqual(['4', '2', '1', '5', '3']);
    });

    it('draws a dash where nothing stands, so the racks that hold packs are the ones the eye finds', () => {
        // The dash rule holds for «Брак» too: a red nought on every row of a
        // clean day would be the loudest thing on the board.
        render(<StageWipCard rows={[row({ ready: 5 })]} />);

        expect(figures('ПА-48')).toEqual(['—', '—', '—', '5', '—']);
    });

    it('adds every article into the line «Разом»', () => {
        render(
            <StageWipCard
                rows={[
                    row({ assembled: 4, welded: 2, ready: 1 }),
                    row({ battery_id: 9, battery_name: 'ПА-96', assembled: 3, defect: 2 }),
                ]}
            />,
        );

        // The foot is arithmetic, so a stage empty on every article reads «0»
        // there while its cells read «—».
        expect(figures('Разом')).toEqual(['7', '2', '0', '1', '2']);
    });

    it('says the sections are empty instead of printing five noughts', () => {
        render(<StageWipCard rows={[]} />);

        expect(screen.getByText('На ділянках зараз нічого немає.')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
    });

    it('says these figures are not the day on screen', () => {
        // A pack assembled yesterday and welded today sits on the soldering
        // queue either way; without this line a director who picked last
        // Tuesday would read the racks as Tuesday’s.
        render(<StageWipCard rows={[row({ welded: 1 })]} />);

        expect(
            screen.getByText('Де вироби стоять зараз, незалежно від обраного дня.'),
        ).toBeInTheDocument();
    });
});
