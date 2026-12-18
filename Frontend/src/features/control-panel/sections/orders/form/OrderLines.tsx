import { useState } from 'react';

import { catalogThumbUrl } from '@/api/catalog.api';
import type { OrderArticle } from '@/api/orders.api';
import BatteryName from '@/components/BatteryName';
import { Button, Skeleton } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';

import { pieces } from '../words';
import ArticleSearch from './ArticleSearch';
import { focusSoon, qtyId, SEARCH_ID, THUMB, type Line } from './entry';
import { caretAfterDigits, groupQuantity, quantityOf, totalWords } from './quantity';
import { refusalAnchor } from './refusal';

function QuantityField({
    line,
    phone,
    error,
    onChange,
    onEnter,
    onLeave,
}: {
    line: Line;
    phone: boolean;
    error: string | undefined;
    onChange: (text: string) => void;
    onEnter: () => void;
    onLeave: () => void;
}) {
    const errorId = `${qtyId(line.battery_id)}-error`;
    return (
        <div className="flex flex-col items-end gap-1">
            <span
                className={[
                    'flex w-full max-w-[160px] items-center rounded-md border bg-surface-raised px-3 sm:w-36',
                    error ? 'border-danger' : 'border-line focus-within:border-accent',
                ].join(' ')}
            >
                <input
                    id={qtyId(line.battery_id)}
                    type="text"
                    inputMode="numeric"
                    autoComplete="off"
                    aria-label={`Кількість, шт - ${line.article}`}
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error ? errorId : undefined}
                    value={line.quantity}
                    onChange={(event) => {
                        const el = event.target;
                        const caret = el.selectionStart ?? el.value.length;
                        const before = el.value.slice(0, caret).replace(/\D/g, '').length;
                        const grouped = groupQuantity(el.value);
                        onChange(grouped);
                        window.requestAnimationFrame(() => {
                            if (document.activeElement !== el) return;
                            const at = caretAfterDigits(grouped, before);
                            el.setSelectionRange(at, at);
                        });
                    }}
                    onKeyDown={(event) => {
                        if (event.key === 'Enter') {
                            event.preventDefault();
                            onEnter();
                        }
                    }}
                    onBlur={onLeave}
                    className="min-h-11 w-full min-w-0 bg-transparent py-2 text-right text-base text-ink tabular-nums outline-none sm:min-h-10"
                />
                {phone && <span className="pl-2 text-sm text-ink-subtle">шт</span>}
            </span>
            {error && (
                <p
                    id={errorId}
                    role="alert"
                    className="m-0 text-right text-[13px] font-semibold text-danger sm:text-xs"
                >
                    {error}
                </p>
            )}
        </div>
    );
}

/**
 * «Вироби» («У-9a», P-167 D2): one search on top, the lines under it, the
 * total last. A line is «type, Enter, type, Enter» — Enter on a match adds it
 * and lands in its quantity, Enter in a quantity returns to the search,
 * cleared. A desktop line is a row of a table; a phone line is a card (D12).
 */
export default function OrderLines({
    articles,
    lines,
    phone,
    onAdd,
    onQuantity,
    onRemove,
    onLeave,
    lineErrors,
    itemsError,
}: {
    articles: { data: OrderArticle[] | undefined; isPending: boolean; error: string | null };
    lines: Line[];
    phone: boolean;
    onAdd: (article: OrderArticle) => void;
    onQuantity: (batteryId: number, text: string) => void;
    onRemove: (batteryId: number) => void;
    /** Leaving a field asks the plant at once (D3). */
    onLeave: () => void;
    lineErrors: Record<number, string>;
    itemsError: string | undefined;
}) {
    const [search, setSearch] = useState('');
    const taken = new Set(lines.map((line) => line.battery_id));
    const total = lines.reduce((sum, line) => sum + (quantityOf(line.quantity) ?? 0), 0);

    const pick = (article: OrderArticle) => {
        setSearch('');
        if (!taken.has(article.id)) onAdd(article);
        focusSoon(qtyId(article.id));
    };

    const back = () => {
        setSearch('');
        focusSoon(SEARCH_ID);
    };

    let entry;
    if (articles.isPending) entry = <Skeleton lines={2} className="h-[64px]" />;
    else if (articles.error)
        entry = (
            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                {articles.error}
            </p>
        );
    else if ((articles.data ?? []).length === 0)
        entry = (
            <p className="m-0 text-sm text-ink-muted">
                У довіднику ще немає жодної батареї - картки створює завод у «Батареї».
            </p>
        );
    else
        entry = (
            <ArticleSearch
                articles={articles.data ?? []}
                taken={taken}
                value={search}
                onValueChange={setSearch}
                onPick={pick}
                inline={phone}
                error={itemsError}
            />
        );

    return (
        <section aria-labelledby="order-form-lines" className="flex flex-col gap-3">
            <h3 id="order-form-lines" className="m-0 text-base font-semibold text-ink">
                Вироби
            </h3>
            {entry}
            {lines.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">Ще жодного виробу.</p>
            ) : phone ? (
                <ul
                    aria-label="Вироби в замовленні"
                    className="m-0 flex list-none flex-col gap-3 p-0"
                >
                    {lines.map((line) => (
                        <li
                            key={line.battery_id}
                            id={refusalAnchor('items', line.battery_id)}
                            className="flex flex-col gap-2 rounded-md border border-line bg-surface-raised/40 p-3"
                        >
                            {/* The article whole on its own line, as picture AP3 draws it; a long code wraps anywhere rather than being cut. */}
                            <BatteryName
                                name={line.article}
                                color={line.color}
                                className="min-w-0 text-sm font-semibold text-ink [&_.truncate]:overflow-visible [&_.truncate]:whitespace-normal [&_.truncate]:[overflow-wrap:anywhere]"
                            />
                            <span className="flex items-start justify-between gap-3">
                                <span className="flex min-w-0 flex-col items-start gap-1">
                                    {line.display_name && (
                                        <span className="text-sm text-ink-muted">
                                            {line.display_name}
                                        </span>
                                    )}
                                    {line.made > 0 && (
                                        <span className="text-[13px] text-ink-muted">
                                            уже виготовлено {pieces(line.made)} - менше вказати не
                                            можна
                                        </span>
                                    )}
                                </span>
                                <QuantityField
                                    line={line}
                                    phone
                                    error={lineErrors[line.battery_id]}
                                    onChange={(text) => onQuantity(line.battery_id, text)}
                                    onEnter={back}
                                    onLeave={onLeave}
                                />
                            </span>
                            {/* Not in the picture: a line has to be removable on a phone
                                too. A real 44 px button on its own row with its edge drawn,
                                so it reads as a button and its hit area never meets the
                                quantity field's. */}
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                className="min-w-11 self-start border border-line md:min-h-11"
                                onClick={() => onRemove(line.battery_id)}
                                aria-label={`Прибрати ${line.article}`}
                            >
                                Прибрати
                            </Button>
                        </li>
                    ))}
                </ul>
            ) : (
                <div className="flex flex-col">
                    <div
                        aria-hidden="true"
                        className="grid grid-cols-[minmax(0,1fr)_9rem_6.5rem] gap-x-4 border-b border-line px-3 pb-2 overline text-xs!"
                    >
                        <span>Виріб</span>
                        <span className="text-right">Кількість, шт</span>
                        <span />
                    </div>
                    <ul aria-label="Вироби в замовленні" className="m-0 list-none p-0">
                        {lines.map((line) => (
                            <li
                                key={line.battery_id}
                                id={refusalAnchor('items', line.battery_id)}
                                className="grid grid-cols-[minmax(0,1fr)_9rem_6.5rem] items-center gap-x-4 border-b border-line px-3 py-2.5"
                            >
                                <span className="flex min-w-0 items-center gap-3">
                                    <CatalogThumb
                                        size="sm"
                                        className={THUMB}
                                        label={line.article}
                                        src={
                                            line.media
                                                ? catalogThumbUrl(
                                                      'battery',
                                                      line.battery_id,
                                                      line.media,
                                                  )
                                                : undefined
                                        }
                                    />
                                    <span className="flex min-w-0 flex-col">
                                        <BatteryName
                                            name={line.article}
                                            color={line.color}
                                            className="text-sm font-semibold text-ink"
                                        />
                                        {line.display_name && (
                                            <span className="text-xs text-ink-muted">
                                                {line.display_name}
                                            </span>
                                        )}
                                        {line.made > 0 && (
                                            <span className="text-sm text-ink-muted">
                                                уже виготовлено {pieces(line.made)} - менше вказати
                                                не можна
                                            </span>
                                        )}
                                    </span>
                                </span>
                                <QuantityField
                                    line={line}
                                    phone={false}
                                    error={lineErrors[line.battery_id]}
                                    onChange={(text) => onQuantity(line.battery_id, text)}
                                    onEnter={back}
                                    onLeave={onLeave}
                                />
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    onClick={() => onRemove(line.battery_id)}
                                    aria-label={`Прибрати ${line.article}`}
                                >
                                    Прибрати
                                </Button>
                            </li>
                        ))}
                    </ul>
                </div>
            )}
            {lines.length > 0 && (
                <p className="m-0 px-3 text-sm font-semibold text-ink tabular-nums">
                    {totalWords(lines.length, total)}
                </p>
            )}
        </section>
    );
}
