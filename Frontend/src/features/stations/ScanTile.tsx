import type { BatteryColor } from '@/api/production.api';

import { articleTitle, serialGroups } from './scanTileParts';
import { FEEDBACK_SERIAL } from './stationStyles';

interface ScanTileProps {
    /** The article the pack is; null when the answer named none. */
    article: string | null;
    /** The article's colour («Ж-8»); absent on a server from before it, and on history. */
    color?: BatteryColor | null | undefined;
    serial: string;
    /** The serial's tone class — green or amber for the first second, ink after. */
    serialTone: string;
    verdict: string | null;
    time: string;
    dateTime: string | null;
    message: string | null;
    messageTone: string;
    /** The scan before a refusal: still on screen, under the red strip, and plainly not the answer. */
    dimmed?: boolean;
    /** «Р-27s»: the column is short — the article takes one line, cut with «…». */
    tight?: boolean;
}

/**
 * The scan tile («СК-17»): the one thing a worker looks up for after a scan.
 *
 * The article sits on the article's own colour, so the pack that just went
 * through is recognised from the next table before a letter is read; a run of
 * one article is one colour, and the pack of another article is a different
 * colour in the same place. The serial under it is the figure compared with
 * the label in hand, the largest on the screen, in the label's own grouping.
 *
 * The colour is drawn with an inline style, the one place a station paints a
 * colour that is not a token: it is data, chosen per article on the server,
 * like a photograph — no class could name it in advance. Without one the band
 * is the neutral raised surface, and nothing pretends the article has a colour.
 */
export default function ScanTile({
    article,
    color,
    serial,
    serialTone,
    verdict,
    time,
    dateTime,
    message,
    messageTone,
    dimmed = false,
    tight = false,
}: ScanTileProps) {
    const title = article ? articleTitle(article) : null;

    return (
        <div
            data-testid="scan-tile"
            data-dimmed={dimmed || undefined}
            className={`flex shrink-0 flex-col overflow-hidden rounded-lg border border-line transition-opacity ${dimmed ? 'opacity-40' : ''}`}
        >
            {title && (
                <div
                    data-testid="scan-tile-article"
                    className={`flex min-w-0 items-baseline gap-[2vmin] px-[2.5vmin] py-[1.2vmin] ${color ? '' : 'bg-surface-raised text-ink'}`}
                    style={color ? { backgroundColor: color.bg, color: color.fg } : undefined}
                >
                    {/* Two lines: the article's tail is the cell, the part that
                        tells two packs apart, and on a 1024×768 panel one line
                        cut it off. It breaks at a hyphen. «Р-27s»: in a short
                        column it is the first thing after the name to give
                        way — one line, cut with «…», never faded. */}
                    <span
                        data-testid="scan-tile-article-text"
                        className={`${tight ? 'line-clamp-1' : 'line-clamp-2'} min-w-0 break-words text-st-battery font-bold tracking-tight`}
                    >
                        {title.base}
                    </span>
                    {title.revision && (
                        <span className="shrink-0 text-st-body font-semibold">
                            {`рев. ${title.revision}`}
                        </span>
                    )}
                </div>
            )}
            <div className="flex min-w-0 flex-col gap-[0.8vmin] bg-surface px-[2.5vmin] py-[1.2vmin]">
                <span className={`${FEEDBACK_SERIAL} ${serialTone} flex flex-wrap gap-x-[0.4em]`}>
                    {serialGroups(serial).map((group, index) => (
                        <span key={`${index}:${group}`}>{group}</span>
                    ))}
                </span>
                {(verdict || time) && (
                    <p className="flex flex-wrap items-baseline gap-x-[2vmin] text-st-body text-ink-muted">
                        {verdict && <span>{verdict}</span>}
                        {time &&
                            (dateTime ? (
                                <time dateTime={dateTime} className="tnum text-ink-subtle">
                                    {time}
                                </time>
                            ) : (
                                <span className="tnum text-ink-subtle">{time}</span>
                            ))}
                    </p>
                )}
                {message && (
                    <p className={`text-st-body font-semibold ${messageTone}`}>{message}</p>
                )}
            </div>
        </div>
    );
}
