import type { BatteryLabelKind } from '@/api/staff.api';

/**
 * The two battery stickers, named the way the plant names the rolls («Р-19»).
 *
 * One list for the print tab and the battery card, so the size a director
 * sets on a card and the size a foreman sees preselected are spelled the
 * same. The sizes are the rolls', which is how a person at the printer tells
 * the two apart.
 */
export const BATTERY_LABEL_SIZES: { kind: BatteryLabelKind; label: string; carries: string }[] = [
    { kind: 'battery_small', label: 'Мала 65 × 20', carries: 'назва, вага і дата' },
    { kind: 'battery_spec', label: 'Велика 58 × 40', carries: 'заповнені рядки картки' },
];

/**
 * What the print tab says under the size buttons.
 *
 * A card with a size says where the preselection came from and that changing
 * it here is for this run only; a card without one says why nothing is
 * preselected and where the choice is made for good.
 */
export const batterySizeHint = (fromCard: BatteryLabelKind | null): string =>
    fromCard
        ? 'Розмір — з картки батареї. Змінити його тут можна для цього друку, картка не зміниться.'
        : 'У картці цієї батареї розмір наклейки не задано — оберіть його тут. ' +
          'Щоб не обирати щоразу, його задають у картці батареї: розділ «Батареї» → «Наклейка».';

/** A select's value back to a size; anything but the two kinds is «не задано». */
export const labelKindOf = (raw: string): BatteryLabelKind | null =>
    BATTERY_LABEL_SIZES.find((size) => size.kind === raw)?.kind ?? null;
