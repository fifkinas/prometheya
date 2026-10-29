import { useId, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { catalogThumbUrl } from '@/api/catalog.api';
import { ordersApi, type OrderArticle } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { Button, Input, Skeleton } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';
import BatteryName from '@/components/BatteryName';
import { stationErrorText } from '@/features/stations/stationErrors';

const NO_MAKER = 'Інші';

interface Group {
    maker: string;
    articles: OrderArticle[];
}

/**
 * The cards by cell maker — the grouping of «Батареї» («Р-3»), so the partner
 * finds an article where the plant files it. The biggest maker first, «Інші»
 * (a card with no cell) last; inside a maker the modifications of one cell
 * stand together.
 */
function grouped(articles: OrderArticle[]): Group[] {
    const byMaker = new Map<string, OrderArticle[]>();
    for (const article of articles) {
        const maker = article.manufacturer ?? NO_MAKER;
        byMaker.set(maker, [...(byMaker.get(maker) ?? []), article]);
    }
    return [...byMaker.entries()]
        .map(([maker, list]) => ({
            maker,
            articles: [...list].sort(
                (a, b) =>
                    (a.cell_code ?? '').localeCompare(b.cell_code ?? '') ||
                    a.name.localeCompare(b.name),
            ),
        }))
        .sort((a, b) => {
            if (a.maker === NO_MAKER) return 1;
            if (b.maker === NO_MAKER) return -1;
            return b.articles.length - a.articles.length || a.maker.localeCompare(b.maker);
        });
}

function matches(article: OrderArticle, needle: string): boolean {
    if (!needle) return true;
    return [article.name, article.display_name, article.cell_code].some((field) =>
        (field ?? '').toLowerCase().includes(needle),
    );
}

/**
 * «Додати виріб» — the article picker of an order.
 *
 * Reads `GET /orders/articles`, not the catalogue: the partner holds the order
 * right and not the catalogue's. A card already in the order is shown and
 * greyed, so a search for it answers «уже в замовленні» instead of nothing.
 */
export default function ArticlePicker({
    taken,
    onPick,
}: {
    taken: ReadonlySet<number>;
    onPick: (article: OrderArticle) => void;
}) {
    const searchId = useId();
    const [search, setSearch] = useState('');
    const articles = useQuery({
        queryKey: orderKeys.articles(),
        queryFn: ordersApi.articles,
        staleTime: 5 * 60_000,
    });

    const needle = search.trim().toLowerCase();
    const groups = useMemo(
        () => grouped((articles.data ?? []).filter((article) => matches(article, needle))),
        [articles.data, needle],
    );

    if (articles.isPending) return <Skeleton lines={3} className="h-[120px]" />;
    if (articles.isError) {
        return (
            <p role="alert" className="text-sm font-semibold text-danger">
                {stationErrorText(articles.error)}
            </p>
        );
    }
    if ((articles.data ?? []).length === 0) {
        return (
            <p className="m-0 text-sm text-ink-muted">
                У довіднику ще немає жодної батареї — картки створює завод у «Батареї».
            </p>
        );
    }

    return (
        <div className="flex flex-col gap-3">
            <Input
                id={searchId}
                label="Пошук виробу"
                inputSize="sm"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Артикул, назва або код комірки"
            />
            {groups.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    Нічого не знайдено за «{search.trim()}».
                </p>
            ) : (
                <div className="max-h-96 overflow-y-auto rounded-lg border border-line">
                    {groups.map((group) => (
                        <section key={group.maker} aria-label={group.maker}>
                            <h4 className="sticky top-0 m-0 border-b border-line bg-surface-raised px-3 py-1.5 text-sm font-semibold text-ink">
                                {group.maker}{' '}
                                <span className="font-normal text-ink-muted">
                                    ({group.articles.length})
                                </span>
                            </h4>
                            <ul className="m-0 list-none divide-y divide-line p-0">
                                {group.articles.map((article) => {
                                    const isTaken = taken.has(article.id);
                                    return (
                                        <li
                                            key={article.id}
                                            className="flex items-center gap-3 px-3 py-2"
                                        >
                                            <CatalogThumb
                                                size="sm"
                                                label={article.name}
                                                src={catalogThumbUrl(
                                                    'battery',
                                                    article.id,
                                                    article.media,
                                                )}
                                            />
                                            <span className="flex min-w-0 flex-1 flex-col">
                                                <BatteryName
                                                    name={article.name}
                                                    color={article.color}
                                                    className="text-sm font-semibold text-ink"
                                                />
                                                <span className="truncate text-xs text-ink-muted">
                                                    {[
                                                        article.display_name,
                                                        article.cell_code &&
                                                            `комірка ${article.cell_code}`,
                                                    ]
                                                        .filter(Boolean)
                                                        .join(' · ')}
                                                </span>
                                            </span>
                                            {isTaken ? (
                                                <span className="text-xs text-ink-subtle">
                                                    уже в замовленні
                                                </span>
                                            ) : (
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="outline"
                                                    onClick={() => onPick(article)}
                                                    aria-label={`Додати ${article.name}`}
                                                >
                                                    Додати
                                                </Button>
                                            )}
                                        </li>
                                    );
                                })}
                            </ul>
                        </section>
                    ))}
                </div>
            )}
        </div>
    );
}
