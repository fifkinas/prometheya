import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { DateField } from './DateField';
import { readDay, typeDay, UNREADABLE_DAY } from '@/lib/dayText';

/**
 * «Термін» in one format whatever the browser's language (P-167 D14): the
 * dots as the digits come, three shapes read, an unreadable day named at the
 * field, the browser's picker behind a button where it exists.
 */

interface PickerProto {
    showPicker?: () => void;
}
const proto = HTMLInputElement.prototype as unknown as PickerProto;

function Harness({
    initial = null,
    min,
    onChange,
    onValidity,
}: {
    initial?: string | null;
    min?: string;
    onChange?: (iso: string | null) => void;
    onValidity?: (valid: boolean) => void;
}) {
    const [value, setValue] = useState<string | null>(initial);
    return (
        <>
            <DateField
                label="Термін"
                hint="Раніший термін — раніше в чергу."
                value={value}
                min={min}
                onChange={(iso) => {
                    setValue(iso);
                    onChange?.(iso);
                }}
                onValidityChange={onValidity}
            />
            <button type="button" onClick={() => setValue('2026-12-10')}>
                Поставити термін
            </button>
            <output data-testid="iso">{value ?? 'null'}</output>
        </>
    );
}

const field = () => screen.getByLabelText('Термін');

describe('DateField', () => {
    let saved: PickerProto['showPicker'];
    beforeEach(() => {
        saved = proto.showPicker;
    });
    afterEach(() => {
        if (saved) proto.showPicker = saved;
        else delete proto.showPicker;
        vi.useRealTimers();
    });

    it('places the dots as the digits come', async () => {
        const user = userEvent.setup();
        render(<Harness />);
        await user.type(field(), '1212');
        expect(field()).toHaveValue('12.12');
        await user.type(field(), '2026');
        expect(field()).toHaveValue('12.12.2026');
        await user.type(field(), '9');
        expect(field()).toHaveValue('12.12.2026');
    });

    it('refuses a letter typed, and Backspace over a dot takes the digit before it', () => {
        expect(typeDay('12', '12a', true)).toBe('12');
        expect(typeDay('12.', '12', true)).toBe('1');
        expect(typeDay('12.', '12..', true)).toBe('12.');
        // A caret in the middle is never helped.
        expect(typeDay('12.12', '132.12', false)).toBe('132.12');
    });

    it('reads the three shapes and rewrites the text whole', async () => {
        const user = userEvent.setup();
        const onChange = vi.fn();
        render(<Harness onChange={onChange} />);
        await user.type(field(), '12.12.2026{Enter}');
        expect(onChange).toHaveBeenLastCalledWith('2026-12-12');
        await user.clear(field());
        await user.type(field(), '1.5.27');
        await user.tab();
        expect(field()).toHaveValue('01.05.2027');
        expect(onChange).toHaveBeenLastCalledWith('2027-05-01');
        expect(readDay('05.01', '2026-11-25')).toEqual({ kind: 'day', iso: '2026-01-05' });
    });

    it('the year of «дд.мм» is this one, the next one when `min` is past it — on the last day of a year too', () => {
        expect(readDay('05.01', '2026-12-31')).toEqual({ kind: 'day', iso: '2026-01-05' });
        expect(readDay('05.01', '2026-12-31', '2026-12-31')).toEqual({
            kind: 'day',
            iso: '2027-01-05',
        });
        expect(readDay('31.12', '2026-12-31', '2026-12-31')).toEqual({
            kind: 'day',
            iso: '2026-12-31',
        });
    });

    it('takes the year from the Kyiv day', () => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date('2026-12-31T22:30:00Z')); // 00:30 on 01.01.2027 in Kyiv
        const onChange = vi.fn();
        render(<Harness onChange={onChange} />);
        fireEvent.change(field(), { target: { value: '10.03' } });
        fireEvent.blur(field());
        expect(onChange).toHaveBeenLastCalledWith('2027-03-10');
    });

    it('31.02 and letters name the error at the field; a good day clears it', async () => {
        const user = userEvent.setup();
        const onValidity = vi.fn();
        render(<Harness onValidity={onValidity} />);
        await user.type(field(), '31022026');
        await user.tab();
        expect(field()).toHaveValue('31.02.2026');
        expect(screen.getByRole('alert')).toHaveTextContent(UNREADABLE_DAY);
        expect(field()).toHaveAttribute('aria-invalid', 'true');
        expect(onValidity).toHaveBeenLastCalledWith(false);
        expect(screen.getByTestId('iso')).toHaveTextContent('null');

        await user.clear(field());
        await user.click(field());
        await user.paste('завтра');
        await user.tab();
        expect(field()).toHaveValue('завтра');
        expect(screen.getByRole('alert')).toHaveTextContent(UNREADABLE_DAY);

        await user.clear(field());
        await user.type(field(), '28.02.2026');
        await user.tab();
        expect(screen.queryByRole('alert')).toBeNull();
        expect(onValidity).toHaveBeenLastCalledWith(true);
        expect(screen.getByTestId('iso')).toHaveTextContent('2026-02-28');
    });

    it('an emptied field is null', async () => {
        const user = userEvent.setup();
        const onChange = vi.fn();
        render(<Harness initial="2026-12-12" onChange={onChange} />);
        expect(field()).toHaveValue('12.12.2026');
        await user.clear(field());
        await user.tab();
        expect(onChange).toHaveBeenLastCalledWith(null);
    });

    it('a value from outside redraws the text and clears the field’s own error', async () => {
        const user = userEvent.setup();
        render(<Harness />);
        await user.type(field(), '99.99');
        await user.tab();
        expect(screen.getByRole('alert')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Поставити термін' }));
        expect(field()).toHaveValue('10.12.2026');
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('the calendar button opens the browser’s picker, and a picked day lands in the field', async () => {
        const user = userEvent.setup();
        const showPicker = vi.fn();
        proto.showPicker = showPicker;
        const onChange = vi.fn();
        const { container } = render(<Harness min="2026-11-25" onChange={onChange} />);
        await user.click(screen.getByRole('button', { name: 'Обрати дату в календарі' }));
        expect(showPicker).toHaveBeenCalledTimes(1);
        const hidden = container.querySelector('input[type="date"]');
        expect(hidden).toHaveAttribute('min', '2026-11-25');
        expect(hidden).toHaveAttribute('tabindex', '-1');
        fireEvent.change(hidden as HTMLInputElement, { target: { value: '2026-12-14' } });
        expect(field()).toHaveValue('14.12.2026');
        expect(onChange).toHaveBeenLastCalledWith('2026-12-14');
    });

    it('draws no calendar button where the browser has no `showPicker`', () => {
        delete proto.showPicker;
        render(<Harness />);
        expect(screen.queryByRole('button', { name: 'Обрати дату в календарі' })).toBeNull();
    });

    it('wires the label, the hint and the error through `aria-describedby`', async () => {
        const user = userEvent.setup();
        render(<Harness />);
        expect(field()).toHaveAttribute('placeholder', 'дд.мм.рррр');
        expect(field()).toHaveAttribute('inputmode', 'numeric');
        expect(field()).toHaveAccessibleDescription('Раніший термін — раніше в чергу.');
        await user.type(field(), '45');
        await user.tab();
        expect(field()).toHaveAccessibleDescription(UNREADABLE_DAY);
    });
});
