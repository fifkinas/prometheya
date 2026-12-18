import { useCallback, type Ref } from 'react';

import { catalogThumbUrl } from '@/api/catalog.api';
import type { OrderArticle } from '@/api/orders.api';
import BatteryName from '@/components/BatteryName';
import { Combobox } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';

import { articleMatches, THUMB } from './entry';

/**
 * «Пошук виробу» — the one entry field of the order («У-9a», P-167 D2).
 *
 * Reads `GET /orders/articles`, not the catalogue: the partner holds the order
 * right and not the catalogue's. An article already in the order is not a dead
 * end: it says so and Enter or a tap takes the focus to its line.
 */
export default function ArticleSearch({
    articles,
    taken,
    value,
    onValueChange,
    onPick,
    inline,
    inputRef,
    error,
    onBlur,
}: {
    articles: readonly OrderArticle[];
    taken: ReadonlySet<number>;
    value: string;
    onValueChange: (text: string) => void;
    onPick: (article: OrderArticle) => void;
    inline: boolean;
    inputRef?: Ref<HTMLInputElement>;
    error?: string | undefined;
    onBlur?: () => void;
}) {
    const match = useCallback((text: string) => articleMatches(articles, text), [articles]);
    return (
        <Combobox<OrderArticle>
            id="order-form-items"
            label="Пошук виробу"
            placeholder="Артикул, назва або код комірки"
            value={value}
            onValueChange={onValueChange}
            match={match}
            optionKey={(article) => article.id}
            onPick={onPick}
            inline={inline}
            inputRef={inputRef}
            error={error}
            onBlur={onBlur}
            empty={`Нічого не знайдено за «${value.trim()}». Картки виробів створює завод у «Батареї».`}
            footer={inline ? undefined : '↑ ↓ - вибір · Enter - додати · Esc - закрити'}
            renderOption={(article) => (
                <span className="flex items-center gap-3">
                    <CatalogThumb
                        size="sm"
                        className={THUMB}
                        label={article.name}
                        src={catalogThumbUrl('battery', article.id, article.media)}
                    />
                    {/* Under 480 px a long code wraps (anywhere) instead of the «…»
                        cut: on a phone the row grows and the code is read whole. */}
                    <span className="flex min-w-0 flex-1 flex-col max-[479px]:[&_.truncate]:overflow-visible max-[479px]:[&_.truncate]:whitespace-normal max-[479px]:[&_.truncate]:[overflow-wrap:anywhere]">
                        <BatteryName
                            name={article.name}
                            color={article.color}
                            className="text-sm font-semibold text-ink"
                        />
                        <span className="text-[13px] text-ink-muted sm:text-xs">
                            {[
                                article.display_name,
                                article.cell_code && `комірка ${article.cell_code}`,
                            ]
                                .filter(Boolean)
                                .join(' · ')}
                        </span>
                        {inline && taken.has(article.id) && (
                            <span className="text-[13px] text-ink-muted sm:text-xs">
                                уже в замовленні · Enter - до кількості
                            </span>
                        )}
                    </span>
                    {!inline && taken.has(article.id) && (
                        <span className="shrink-0 text-xs text-ink-muted">
                            уже в замовленні · Enter - до кількості
                        </span>
                    )}
                </span>
            )}
        />
    );
}
