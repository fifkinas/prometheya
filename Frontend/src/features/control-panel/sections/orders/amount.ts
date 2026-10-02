/** «44,4 м», «500 шт» — a component's amount in its own unit, the way the warehouse writes it. */
export function amount(value: number, unit: string): string {
    const number = value.toLocaleString('uk-UA', { maximumFractionDigits: 4 });
    return unit ? `${number} ${unit}` : number;
}
