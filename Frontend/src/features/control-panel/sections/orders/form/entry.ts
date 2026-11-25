import type { OrderArticle } from '@/api/orders.api';
import type { ComboboxGroup } from '@/components/ui';
import type { BatteryColor } from '@/lib/batteryColor';
import { naturalCompare, rankMatches } from '@/lib/searchKey';

/**
 * The entry of an order's lines («У-9a», P-167 D2) — what the search finds and
 * where the focus goes, kept apart from the components so that they stay
 * component-only modules.
 */

export interface Line {
    battery_id: number;
    article: string;
    display_name: string | null;
    color: BatteryColor | null;
    media: OrderArticle['media'] | null;
    /** As typed and grouped: «1 500»; empty while not filled. */
    quantity: string;
    /** Packs already made on this order — what the quantity cannot go below («Виправити»). */
    made: number;
}

/**
 * The form's 56 x 40 tile at the 12/13 px floor: «Без фото» as two centred
 * lines with air on every side (picture A2, `.thumb` in the approved CSS).
 * The shared tile draws the word at 10 px, where one line fits; only this
 * form raises the size, so only this form needs the break.
 */
export const THUMB =
    'p-0.5 text-center text-[13px]! leading-[1.15] [word-spacing:100vw] sm:text-xs!';

export const SEARCH_ID = 'order-form-items';
/** The first line of «Завод відповідає», which the stuck press card never covers. */
export const PLANT_FIRST_LINE = 'order-form-plant-first';
export const qtyId = (batteryId: number): string => `order-form-qty-${String(batteryId)}`;

/** Focus an element once the next render has drawn it. */
export function focusSoon(id: string): void {
    window.setTimeout(() => document.getElementById(id)?.focus(), 0);
}

const NO_MAKER = 'Інші';

/**
 * The cards by cell maker — the grouping of «Батареї» («Р-3»), what an empty
 * search lists, as the picker before it did: the biggest maker first, «Інші»
 * (a card with no cell) last; inside a maker the modifications of one cell
 * stand together.
 */
export function byMaker(articles: readonly OrderArticle[]): ComboboxGroup<OrderArticle>[] {
    const groups = new Map<string, OrderArticle[]>();
    for (const article of articles) {
        const maker = article.manufacturer ?? NO_MAKER;
        groups.set(maker, [...(groups.get(maker) ?? []), article]);
    }
    return [...groups.entries()]
        .map(([maker, list]) => ({
            heading: maker,
            items: [...list].sort(
                (a, b) =>
                    (a.cell_code ?? '').localeCompare(b.cell_code ?? '') ||
                    naturalCompare(a.name, b.name),
            ),
        }))
        .sort((a, b) => {
            if (a.heading === NO_MAKER) return 1;
            if (b.heading === NO_MAKER) return -1;
            return b.items.length - a.items.length || a.heading.localeCompare(b.heading);
        });
}

/** What a typed text finds: amendment B's two ranks, one flat list. */
export function articleMatches(
    articles: readonly OrderArticle[],
    text: string,
): ComboboxGroup<OrderArticle>[] {
    if (!text.trim()) return byMaker(articles);
    const found = rankMatches(
        articles,
        text,
        (article) => article.name,
        (article) => [article.display_name, article.cell_code],
    );
    return found.length ? [{ heading: null, items: found }] : [];
}
