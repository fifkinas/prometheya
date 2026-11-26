import { fireEvent } from '@testing-library/react';

import { dayText } from '@/lib/dayText';

/**
 * Driving a `DateField` («Р-27q») the way a person does: the text is
 * «дд.мм.рррр», never the ISO a native date input took.
 */

/** «2026-11-26» → «26.11.2026», the text a `DateField` shows for a day. */
export const typedDay = (iso: string): string => dayText(iso);

/**
 * Types a whole day into a `DateField` at once (a paste, or the last digit of
 * «дд.мм.рррр»): the field reports it on the spot, as the native field did.
 */
export function enterDay(field: HTMLElement, iso: string): void {
    fireEvent.change(field, { target: { value: dayText(iso) } });
}

/** Empties a `DateField` and leaves it, which is how it reports «no day». */
export function clearDay(field: HTMLElement): void {
    fireEvent.change(field, { target: { value: '' } });
    fireEvent.blur(field);
}

interface PickerProto {
    showPicker?: () => void;
}

/**
 * Lends jsdom the `showPicker` a browser has, so a `DateField` draws its
 * calendar and the hidden input that carries `min` and `max`. Call before the
 * render; the returned function puts the prototype back.
 */
export function lendShowPicker(): () => void {
    const proto = HTMLInputElement.prototype as unknown as PickerProto;
    const saved = proto.showPicker;
    proto.showPicker = () => undefined;
    return () => {
        if (saved) proto.showPicker = saved;
        else delete proto.showPicker;
    };
}

/** The hidden date input a `DateField` opens its picker from; needs `lendShowPicker`. */
export function pickerOf(field: HTMLElement): HTMLInputElement {
    const box = field.parentElement?.querySelector<HTMLInputElement>('input[type="date"]');
    if (!box) throw new Error('No picker next to this field: call lendShowPicker() before render');
    return box;
}
