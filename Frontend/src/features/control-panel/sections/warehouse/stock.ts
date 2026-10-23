import type { Material, Warehouse } from '@/api/director.api';

/**
 * What a storekeeper typed into «Кількість», as a number — or null when it is
 * not one more than zero.
 *
 * A comma is the decimal point on a Ukrainian keypad («44,4»), so it is read
 * as one; `type="number"` would have refused it in some browsers and silently
 * turned it into an empty string in others.
 */
export function parseQuantity(text: string): number | null {
    const value = Number(text.trim().replace(',', '.'));
    return text.trim() !== '' && Number.isFinite(value) && value > 0 ? value : null;
}

/** What one warehouse holds of a material; a warehouse it never lay in holds 0. */
export function shelfOf(material: Material, warehouseId: number): number {
    return material.stocks?.find((s) => s.warehouse_id === warehouseId)?.quantity ?? 0;
}

/**
 * The warehouses a movement may name: the switched-on ones, the default first
 * — the order the pickers offer them in, so the first option is the usual one.
 */
export function usableWarehouses(warehouses: Warehouse[]): Warehouse[] {
    return warehouses
        .filter((w) => w.is_active)
        .sort((a, b) => Number(b.is_default) - Number(a.is_default) || a.id - b.id);
}
