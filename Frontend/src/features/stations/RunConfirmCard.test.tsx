import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import RunConfirmCard from './RunConfirmCard';
import {
    checkRows,
    defaultQuantity,
    labelsAfterVerb,
    pointsWord,
    type RunSubject,
} from './runSubject';
import { useWedgeScanner } from './useWedgeScanner';

vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: ({ url, stage }: { url: string; stage?: string | null }) => (
        <div data-testid="model-viewer" data-stage={stage ?? ''}>
            {url}
        </div>
    ),
}));

const SUBJECT: RunSubject = {
    key: 'battery:12',
    batteryId: 12,
    name: 'PRO-13S4P-21700-EVE50E-01',
    displayName: 'Велобатарея 13S4P',
    cellCode: 'EVE50E',
    series: 13,
    parallel: 4,
    media: null,
    order: null,
};

function renderCard(subject: RunSubject = SUBJECT, defaultRun?: number) {
    const onPrint = vi.fn();
    const onDismiss = vi.fn();
    render(
        <RunConfirmCard
            subject={subject}
            printing={false}
            error={null}
            onPrint={onPrint}
            onDismiss={onDismiss}
            defaultRun={defaultRun}
        />,
    );
    return { onPrint, onDismiss };
}

describe('checkRows — what the bench ticks («У-4a»)', () => {
    it('asks about the cells, the holder and the look when the card has them', () => {
        expect(
            checkRows({ ...SUBJECT, media: { photo: 'p', model3d: 'm', model3d_thumb: null } }),
        ).toEqual([
            'Комірки на столі - EVE50E',
            'Холдер - 13S4P, 52 комірки',
            'Виріб на вигляд як модель',
        ]);
    });

    it('asks about the photo when there is no model', () => {
        expect(
            checkRows({ ...SUBJECT, media: { photo: 'p', model3d: null, model3d_thumb: null } }),
        ).toContain('Виріб на вигляд як на фото');
    });

    it('asks about the article itself when the card names no cell and no scheme', () => {
        expect(checkRows({ ...SUBJECT, cellCode: null, series: null, parallel: null })).toEqual([
            'Виріб - PRO-13S4P-21700-EVE50E-01',
        ]);
    });

    it('counts the holder in the right plural', () => {
        expect(checkRows({ ...SUBJECT, cellCode: null, series: 1, parallel: 1 })).toEqual([
            'Холдер - 1S1P, 1 комірка',
        ]);
        expect(checkRows({ ...SUBJECT, cellCode: null, series: 3, parallel: 4 })).toEqual([
            'Холдер - 3S4P, 12 комірок',
        ]);
    });

    it('opens the model in the table stage («Р-25g-c»)', async () => {
        render(
            <RunConfirmCard
                subject={{ ...SUBJECT, media: { photo: null, model3d: 'm', model3d_thumb: null } }}
                printing={false}
                error={null}
                onPrint={vi.fn()}
                onDismiss={vi.fn()}
                stage="assembly"
            />,
        );
        expect(await screen.findByTestId('model-viewer')).toHaveAttribute('data-stage', 'assembly');
    });

    it('declines the labels and the points', () => {
        expect([1, 2, 5, 11, 21, 22, 112].map(labelsAfterVerb)).toEqual([
            'етикетку',
            'етикетки',
            'етикеток',
            'етикеток',
            'етикетку',
            'етикетки',
            'етикеток',
        ]);
        expect([1, 3, 7].map(pointsWord)).toEqual(['пункт', 'пункти', 'пунктів']);
    });
});

describe('defaultQuantity — the first offer of a run («ДР-7», P-176 D5)', () => {
    const byOrder = (remaining: number): RunSubject => ({
        ...SUBJECT,
        order: { id: 7, remaining },
    });

    it('offers the plant setting when the order needs more', () => {
        expect(defaultQuantity(byOrder(11774), 10)).toBe(10);
        expect(defaultQuantity(byOrder(11774), 50)).toBe(50);
    });

    it('offers what the order still needs when that is less', () => {
        expect(defaultQuantity(byOrder(4), 10)).toBe(4);
    });

    it('offers 10 until the setting arrives, never 200', () => {
        expect(defaultQuantity(byOrder(11774))).toBe(10);
        expect(defaultQuantity(byOrder(11774), null)).toBe(10);
    });

    it('offers at least one, and one without an order', () => {
        expect(defaultQuantity(byOrder(0), 10)).toBe(1);
        expect(defaultQuantity(SUBJECT, 50)).toBe(1);
    });

    it('never offers past the 200 ceiling', () => {
        expect(defaultQuantity(byOrder(11774), 500)).toBe(200);
    });
});

describe('RunConfirmCard', () => {
    it('warns above the print when the name may not fit, and still prints («НЛ-3a»)', async () => {
        const user = userEvent.setup();
        const warning =
            'Назва може не влізти на наклейку 58×40: у режимі «Шрифт принтера» літери різної ширини.';
        const { onPrint } = renderCard({ ...SUBJECT, fitWarning: warning });

        const note = screen.getByTestId('fit-warning');
        expect(note).toHaveTextContent('Увага: назва може не влізти на наклейку 58×40.');
        for (const row of checkRows(SUBJECT)) {
            await user.click(screen.getByRole('checkbox', { name: row }));
        }
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));
        expect(onPrint).toHaveBeenCalledWith(1);
    });

    it('says the short line on the floor, without the repair a worker cannot make', () => {
        renderCard({
            ...SUBJECT,
            fitWarning:
                'Назва може не влізти на наклейку 58×40: у режимі «Шрифт принтера» літери різної ширини. Щоб наклейка завжди влазила, увімкніть «Малюнок (рівні поля)» у «Принтери та формати».',
        });

        const note = screen.getByTestId('fit-warning');
        expect(note.textContent).toBe('Увага: назва може не влізти на наклейку 58×40.');
        expect(note).not.toHaveTextContent('Малюнок');
        expect(note).not.toHaveTextContent('Принтери та формати');
    });

    it('never scrolls or clips the check rows by themselves («Р-27t»)', () => {
        renderCard();

        const checks = screen.getByTestId('run-checks');
        const rows = screen.getAllByRole('checkbox');
        expect(rows).toHaveLength(checkRows(SUBJECT).length);
        for (const row of rows) expect(checks).toContainElement(row);
        // The whole body may scroll, as one box; nothing between it and a row may.
        for (const element of [checks, ...checks.querySelectorAll('*')]) {
            if (element.getAttribute('data-testid') === 'fit-warning') continue;
            expect(element.getAttribute('class') ?? '').not.toMatch(
                /overflow-(y-)?(auto|scroll|hidden)|max-h-|(^|\s)min-h-0/,
            );
        }
        expect(checks.parentElement?.className).toContain('overflow-y-auto');
        expect(checks.parentElement?.className).toContain('station-scrollbar');
    });

    it('says nothing when the name fits', () => {
        renderCard({ ...SUBJECT, fitWarning: null });
        expect(screen.queryByTestId('fit-warning')).not.toBeInTheDocument();
    });

    it('prints only after every row is ticked, and says how many are left', async () => {
        const user = userEvent.setup();
        const { onPrint } = renderCard();

        const print = screen.getByRole('button', { name: 'Друкувати 1 етикетку' });
        expect(print).toBeDisabled();
        expect(screen.getByText('Підтвердіть 2 пункти вище')).toBeInTheDocument();

        const cells = screen.getByRole('checkbox', { name: 'Комірки на столі - EVE50E' });
        await user.click(cells);
        await user.click(cells);
        expect(cells).toHaveAttribute('aria-checked', 'false');
        expect(screen.getByText('Підтвердіть 2 пункти вище')).toBeInTheDocument();

        await user.click(cells);
        await user.click(screen.getByRole('checkbox', { name: 'Холдер - 13S4P, 52 комірки' }));
        expect(screen.queryByText(/Підтвердіть/)).not.toBeInTheDocument();
        await user.click(print);

        expect(onPrint).toHaveBeenCalledWith(1);
    });

    it('says when a run asks for more than one roll allows', () => {
        renderCard();

        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '250' } });

        expect(screen.getByRole('alert')).toHaveTextContent('Не більше 200 етикеток за раз.');
        expect(screen.getByRole('button', { name: 'Друкувати етикетки' })).toBeDisabled();
    });

    it('steps the quantity inside 1..200', async () => {
        const user = userEvent.setup();
        renderCard();

        expect(screen.getByRole('button', { name: 'Менше на одну' })).toBeDisabled();
        await user.click(screen.getByRole('button', { name: 'Більше на одну' }));
        expect(screen.getByLabelText('Кількість етикеток')).toHaveValue('2');

        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '200' } });
        expect(screen.getByRole('button', { name: 'Більше на одну' })).toBeDisabled();
    });

    it('draws the article band on the card colour, and fills the print button once ticked', async () => {
        const user = userEvent.setup();
        renderCard({ ...SUBJECT, color: { bg: '#1f5fa8', fg: '#ffffff' } });

        // «Р-27»: S2's band — the article large, the revision beside it.
        const band = screen.getByTestId('run-article-band');
        expect(band).toHaveStyle({ backgroundColor: '#1f5fa8' });
        expect(band).toHaveTextContent('PRO-13S4P-21700-EVE50Eрев. 01');
        const print = screen.getByRole('button', { name: 'Друкувати 1 етикетку' });
        expect(print).toBeDisabled();
        expect(print).not.toHaveClass('bg-st-accent');
        for (const row of checkRows(SUBJECT)) {
            await user.click(screen.getByRole('checkbox', { name: row }));
        }
        expect(print).toBeEnabled();
        expect(print).toHaveClass('bg-st-accent');
    });

    it('opens a big order on the plant setting, not on the 200 ceiling («ДР-7»)', () => {
        renderCard({ ...SUBJECT, order: { id: 41, remaining: 1500 } });

        expect(screen.getByText('Замовлення № 41 · залишилось 1 500')).toBeInTheDocument();
        // The setting has not come with the orders: 10, never 200.
        expect(screen.getByLabelText('Кількість етикеток')).toHaveValue('10');
        expect(screen.queryByText(/понад замовлення/)).not.toBeInTheDocument();
    });

    it('opens on the setting the orders read carried («ДР-7»)', () => {
        renderCard({ ...SUBJECT, order: { id: 41, remaining: 1500 } }, 50);
        expect(screen.getByLabelText('Кількість етикеток')).toHaveValue('50');
        // More can still be typed, up to the ceiling.
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), {
            target: { value: '200' },
        });
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('caps the run at what the order needs and says why', async () => {
        const user = userEvent.setup();
        const { onPrint } = renderCard({ ...SUBJECT, order: { id: 41, remaining: 3 } });
        for (const row of checkRows(SUBJECT)) {
            await user.click(screen.getByRole('checkbox', { name: row }));
        }

        // «У-8»: the plus stops at what is left.
        expect(screen.getByLabelText('Кількість етикеток')).toHaveValue('3');
        expect(screen.getByRole('button', { name: 'Більше на одну' })).toBeDisabled();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();

        // A larger number typed in holds the button and says why, in words.
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '5' } });
        expect(screen.getByRole('alert')).toHaveTextContent(
            'Замовленню потрібно ще 3 - більше за ним не друкуємо.',
        );
        expect(screen.getByLabelText('Кількість етикеток')).toHaveAttribute('aria-invalid', 'true');
        const print = screen.getByRole('button', { name: 'Друкувати етикетки' });
        expect(print).toBeDisabled();
        expect(screen.queryByText(/понад замовлення/)).not.toBeInTheDocument();

        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '3' } });
        await user.click(screen.getByRole('button', { name: 'Друкувати 3 етикетки' }));
        expect(onPrint).toHaveBeenCalledWith(3);
    });

    it('shows the display name under the article and the refusal in place', () => {
        render(
            <RunConfirmCard
                subject={SUBJECT}
                printing={false}
                error="Принтер не відповідає"
                onPrint={vi.fn()}
                onDismiss={vi.fn()}
            />,
        );

        expect(screen.getByText('Велобатарея 13S4P')).toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent('Принтер не відповідає');
    });

    it('lets the assembler say it is the wrong article', async () => {
        const user = userEvent.setup();
        const { onDismiss } = renderCard();

        await user.click(screen.getByRole('button', { name: 'Ні, інший виріб' }));

        expect(onDismiss).toHaveBeenCalledOnce();
    });

    it('reads a pack scanned into the quantity as a scan and puts the number back («СК-6»)', () => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date('2026-10-05T08:00:00Z'));
        const onScan = vi.fn();
        function Bench() {
            const { fieldKeyDown } = useWedgeScanner({ enabled: true, onScan });
            return (
                <RunConfirmCard
                    subject={SUBJECT}
                    printing={false}
                    error={null}
                    onPrint={vi.fn()}
                    onDismiss={vi.fn()}
                    fieldKeyDown={fieldKeyDown}
                />
            );
        }
        render(<Bench />);
        const quantity = screen.getByLabelText('Кількість етикеток');
        fireEvent.change(quantity, { target: { value: '12' } });
        quantity.focus();

        // What a browser does with a wedge in a focused field: every key lands.
        for (const key of '0000000017') {
            fireEvent.keyDown(quantity, { key });
            fireEvent.change(quantity, {
                target: { value: `${(quantity as HTMLInputElement).value}${key}` },
            });
        }
        fireEvent.keyDown(quantity, { key: 'Enter' });

        expect(onScan).toHaveBeenCalledWith('0000000017', { slow: false });
        expect(quantity).toHaveValue('12');
        expect(quantity).not.toHaveFocus();
        vi.useRealTimers();
    });
});
