/**
 * The words of «Назви деталей» («Р-25g-d»), outside the component file so a
 * test can read them and fast refresh keeps working.
 */

import { plural } from '@/lib/plural';

/** «3 моделі показують на столах старі назви, підписи або вигляди». */
export function laggingLine(count: number): string {
    const models = plural(count, 'модель', 'моделі', 'моделей');
    const show = plural(count, 'показує', 'показують', 'показують');
    return `${count} ${models} ${show} на столах старі назви, підписи або вигляди`;
}

/** «Оновлено 2 із 3» — said while «Оновити всі» runs and after it. */
export const refreshedLine = (done: number, total: number): string =>
    `Оновлено ${done} із ${total}`;

export const NO_RULES =
    "Правил заводу ще немає. Вони з'являються, коли на екрані «Налаштування моделі» дають назву деталі, яка має ім'я з CAD.";

/** «12.11.2026, 14:05» in the plant's time, whatever the desktop believes. */
export function whenWords(iso: string | null): string {
    if (!iso) return '';
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return '';
    return new Intl.DateTimeFormat('uk-UA', {
        timeZone: 'Europe/Kyiv',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    }).format(at);
}

/** «Тест Директор, 12.11.2026, 14:05», or the name alone when the time is unknown. */
export function byWhom(name: string | null, iso: string | null): string {
    const when = whenWords(iso);
    if (!name) return when;
    return when ? `${name}, ${when}` : name;
}
