import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import OutputCards from './OutputCards';
import * as fx from './overviewFixtures';
import { answered, failed, pending } from './testQuery';

const strip = (ui: React.ReactElement) =>
    render(<div data-testid="strip">{ui}</div>).getByTestId('strip');

describe('OutputCards', () => {
    it('draws the four stages with today’s scans and the seated tables', () => {
        const box = strip(
            <OutputCards
                floor={answered(fx.productionToday())}
                seatedByKind={{ assembly: 2, welding: 4, soldering: 5 }}
            />,
        );
        for (const [word, n] of [
            ['Зібрано', '214'],
            ['Зварено', '198'],
            ['Спаяно', '176'],
            ['Готово', '152'],
        ] as const) {
            expect(within(box).getByText(word)).toBeInTheDocument();
            expect(within(box).getByText(n)).toBeInTheDocument();
        }
        expect(box).toHaveTextContent('за столами 2');
        expect(box).toHaveTextContent('за столами 5');
        expect(box).toHaveTextContent('на склад з ранку +152');
        // No source gives the day's scrap per stage, so no stage says «брак».
        expect(box).not.toHaveTextContent('брак');
    });

    it('leaves «за столами» out when the hall is not read', () => {
        const box = strip(
            <OutputCards floor={answered(fx.productionToday())} seatedByKind={null} />,
        );
        expect(box).not.toHaveTextContent('за столами');
    });

    it('says the floor has not started instead of four zeros', () => {
        const box = strip(
            <OutputCards
                floor={answered({ assembled: 0, welded: 0, soldered: 0, ready: 0 })}
                seatedByKind={{}}
            />,
        );
        expect(screen.getByText('Цех ще не починав')).toBeInTheDocument();
        expect(box).not.toHaveTextContent('0');
    });

    it('names a failed read and offers to ask again', () => {
        strip(<OutputCards floor={failed()} seatedByKind={null} />);
        expect(screen.getByRole('alert')).toHaveTextContent(
            'Сервер не відповів: лічильники цеху не прочитано.',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('keeps an earlier answer and names its hour when a later read fails', () => {
        strip(<OutputCards floor={failed(fx.productionToday())} seatedByKind={null} />);
        expect(screen.getByText('214')).toBeInTheDocument();
        expect(screen.getByRole('status')).toHaveTextContent(
            'Сервер не відповів - показано дані на 12:31',
        );
    });

    it('holds the stage words while the first read is in flight', () => {
        const box = strip(<OutputCards floor={pending()} seatedByKind={null} />);
        expect(within(box).getByText('Зібрано')).toBeInTheDocument();
        expect(box).not.toHaveTextContent('214');
    });
    it('rolls a stage’s changed digits when a scan lands on screen, and nothing on load or on a same refetch', () => {
        const { container, rerender } = render(
            <OutputCards floor={answered(fx.productionToday())} seatedByKind={null} />,
        );
        expect(container.querySelector('.figure-roll-cell')).toBeNull();

        rerender(<OutputCards floor={answered(fx.productionToday())} seatedByKind={null} />);
        expect(container.querySelector('.figure-roll-cell')).toBeNull();

        rerender(
            <OutputCards
                floor={answered({ ...fx.productionToday(), assembled: 215 })}
                seatedByKind={null}
            />,
        );
        const rolling = container.querySelectorAll('.figure-roll-cell');
        expect(rolling).toHaveLength(1);
        expect(rolling[0]).toHaveTextContent('5');
    });
});
