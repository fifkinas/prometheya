import { useCallback, useEffect, useRef } from 'react';

import type { ScanEvent, ScanResult } from '@/api/production.api';

const KYIV_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Kyiv' });
const kyivDay = (value: string | number): string => KYIV_DAY.format(new Date(value));

/** The table's last recorded article, when it was recorded today. */
function todaysArticle(lastScan: ScanEvent | null): string | null {
    if (!lastScan) return null;
    return kyivDay(lastScan.scanned_at) === kyivDay(Date.now()) ? lastScan.battery_name : null;
}

/**
 * Whether an accepted scan is of another article than the one before it
 * («У-4», 02.10.2026).
 *
 * Returns a function the station calls in its scan's `onSuccess` — never in
 * render — with the answer just received; it gives back the previous
 * article's name when the two differ, else null. «The one before» is the
 * previous accepted scan on this screen, or, before the screen has heard any,
 * the table's last recorded scan of today. A refusal records nothing, so it
 * never moves the article.
 *
 * A line, never a refusal: a rack may legitimately carry two articles, and
 * the person at the bench reads the band and decides.
 */
export function useArticleWatch(lastScan: ScanEvent | null): (result: ScanResult) => string | null {
    const previous = useRef<string | null>(null);
    const history = useRef<string | null>(null);

    useEffect(() => {
        history.current = todaysArticle(lastScan);
    }, [lastScan]);

    return useCallback((result: ScanResult) => {
        const before = previous.current ?? history.current;
        const now = result.unit.battery_name;
        previous.current = now;
        return before !== null && before !== now ? before : null;
    }, []);
}
