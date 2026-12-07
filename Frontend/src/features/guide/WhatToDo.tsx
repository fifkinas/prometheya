import { Link } from 'react-router-dom';

import type { GuideCardRef } from './guide';
import { useStationHelp } from './stationHelp';

/**
 * «Що робити?» beside a lasting problem sentence («ПГ-5b», P-174 D5 b).
 *
 * On a station it opens the «Інструкції» sheet at that problem's card; on a
 * phone it is a link to `/help/<card>`, a page that needs no sign-in. The
 * card is named at the call site with `guideCard('…')`, which the CI check
 * resolves against the guide. Only beside a problem — never beside good news,
 * or people learn to look past it (amendment 1).
 */
export function WhatToDo({
    card,
    on = 'station',
}: {
    card: GuideCardRef;
    on?: 'station' | 'phone';
}) {
    const help = useStationHelp();
    if (on === 'phone') {
        return (
            <Link
                to={`/help/${card.cardId}`}
                className="inline-flex min-h-12 items-center justify-center self-start rounded-md border-2 border-warning bg-surface px-5 text-base font-semibold text-ink hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
                Що робити?
            </Link>
        );
    }
    // A sentence drawn outside a station screen has no sheet to open.
    if (!help) return null;
    return (
        <button
            type="button"
            onClick={() => help.openCard(card.cardId)}
            className="inline-flex min-h-11 shrink-0 items-center justify-center rounded-md border-2 border-warning bg-surface px-3 text-st-body font-semibold whitespace-nowrap text-ink hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
            Що робити?
        </button>
    );
}
