import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Meter, type MeterTone } from './index';
import { expectNoA11yViolations } from '@/test/a11y';

describe('Meter', () => {
    it('is a meter named by its label, with its range and value for a screen reader', () => {
        render(<Meter label="Процесор" value={37} valueText="37%" tone="success" />);

        const meter = screen.getByRole('meter', { name: 'Процесор' });
        expect(meter).toHaveAttribute('aria-valuenow', '37');
        expect(meter).toHaveAttribute('aria-valuemin', '0');
        expect(meter).toHaveAttribute('aria-valuemax', '100');
        expect(meter).toHaveAttribute('aria-valuetext', '37%');
        // Printed as well as announced: the colour is never the only carrier.
        expect(screen.getByText('37%')).toBeInTheDocument();
    });

    it.each<[MeterTone, string]>([
        ['success', 'bg-success'],
        ['warning', 'bg-warning'],
        ['danger', 'bg-danger'],
    ])('paints the %s state with its own token', (tone, fill) => {
        render(<Meter label="Диск" value={50} valueText="50%" tone={tone} />);

        const meter = screen.getByRole('meter', { name: 'Диск' });
        expect(meter).toHaveAttribute('data-tone', tone);
        expect(meter.firstElementChild).toHaveClass(fill);
        expect(meter.firstElementChild).toHaveStyle({ transform: 'scaleX(0.5)' });
    });

    it('clamps a value outside the range instead of drawing past the end', () => {
        render(<Meter label="Пам'ять" value={130} valueText="130%" tone="danger" />);

        const meter = screen.getByRole('meter', { name: "Пам'ять" });
        expect(meter).toHaveAttribute('aria-valuenow', '100');
        expect(meter.firstElementChild).toHaveStyle({ transform: 'scaleX(1)' });
    });

    it('measures against a range other than 0..100', () => {
        render(
            <Meter label="Символи" value={250} min={0} max={1000} valueText="25%" tone="success" />,
        );

        const meter = screen.getByRole('meter', { name: 'Символи' });
        expect(meter).toHaveAttribute('aria-valuemax', '1000');
        expect(meter.firstElementChild).toHaveStyle({ transform: 'scaleX(0.25)' });
    });

    it('says what the figure is a figure of, under the bar', () => {
        render(
            <Meter
                label="Диск контейнера"
                value={52}
                valueText="52%"
                tone="success"
                hint="120 з 234 ГБ"
            />,
        );
        expect(screen.getByText('120 з 234 ГБ')).toBeInTheDocument();
    });

    it('passes the accessibility check', async () => {
        const { container } = render(
            <Meter label="Оперативна пам'ять" value={91} valueText="91%" tone="danger" />,
        );
        await expectNoA11yViolations(container);
    });
});
