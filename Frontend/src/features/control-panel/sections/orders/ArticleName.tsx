import { Fragment, useContext } from 'react';
import { useQuery } from '@tanstack/react-query';

import { ordersApi } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';

import { OpenBatteryContext } from './openBattery';

/**
 * An article as the lists write it: in mono, with the card's colour mark, and
 * always whole. Its end is what tells two batteries apart, so a column too
 * narrow for it goes on to a second line after a hyphen and cuts nothing. A press opens the battery's page where the tab
 * offers one. The mark is the catalogue's, read once for every list; an
 * article no longer in it has an empty one.
 */
export function ArticleName({
    batteryId,
    article,
    quantity,
}: {
    /** Null where the list carries only the words (a draft's row). */
    batteryId: number | null;
    article: string;
    /** «× 1 500», beside the article and never cut. */
    quantity?: string | undefined;
}) {
    const open = useContext(OpenBatteryContext);
    const articles = useQuery({
        queryKey: orderKeys.articles(),
        queryFn: ordersApi.articles,
        staleTime: 5 * 60_000,
    });
    const card = articles.data?.find((one) =>
        batteryId === null ? one.name === article : one.id === batteryId,
    );
    const id = batteryId ?? card?.id ?? null;
    const name = (
        <span className="min-w-0 font-mono text-sm font-medium wrap-anywhere text-ink">
            {article.split(/(?<=-)/).map((part, at) => (
                <Fragment key={at}>
                    {part}
                    <wbr />
                </Fragment>
            ))}
        </span>
    );
    return (
        <span className="flex min-w-0 items-center gap-2 text-sm">
            <span
                aria-hidden="true"
                className="inline-block h-4 w-2 shrink-0 rounded-xs border border-line-strong"
                style={card?.color ? { background: card.color.bg } : undefined}
            />
            {open === null || id === null ? (
                name
            ) : (
                <button
                    type="button"
                    onClick={(event) => {
                        event.stopPropagation();
                        open(id);
                    }}
                    className="inline-flex min-h-8 min-w-0 items-center text-left underline decoration-line-strong underline-offset-4 hover:decoration-ink"
                >
                    {name}
                </button>
            )}
            {quantity && <span className="shrink-0 whitespace-nowrap text-ink">× {quantity}</span>}
        </span>
    );
}
