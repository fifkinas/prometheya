import { useEffect, useState } from 'react';

import type { ScanEvent, StationView } from '@/api/production.api';
import { AvatarInitials } from '@/components/ui/Avatar';

import { segmentFill } from '../stationDayText';
import { stationBeatKind } from '../useStationBeat';
import { readTablet } from '../useTabletBeat';
import { DeskButton } from './DeskButton';
import { dayFigure, lastAction, normLines } from './deskText';

/** The tablet's charge, read through its carrier every minute; null on a PC or unread. */
function useBatteryReading(): { level: number; plugged: boolean | null } | null {
    const [reading, setReading] = useState<{ level: number; plugged: boolean | null } | null>(null);
    useEffect(() => {
        if (stationBeatKind() !== 'tablet') return undefined;
        let alive = true;
        const read = () => {
            readTablet()
                .then((tablet) => {
                    if (!alive) return;
                    setReading(
                        tablet.battery === null
                            ? null
                            : { level: tablet.battery, plugged: tablet.plugged },
                    );
                })
                .catch(() => {
                    // A carrier that cannot read leaves the corner empty, never a guess.
                });
        };
        read();
        const timer = setInterval(read, 60_000);
        return () => {
            alive = false;
            clearInterval(timer);
        };
    }, []);
    return reading;
}

/** Letters of the longest word that still sit beside the initials. */
const NAME_BESIDE_INITIALS = 9;
/** Letters of the longest word drawn at the column's head size. */
const NAME_AT_HEAD = 14;
interface DeskPersonProps {
    view: StationView;
    lastScan: ScanEvent | null;
    clock: string;
    pane: 'defect' | 'day' | 'person' | null;
    onDefect: () => void;
    onDay: () => void;
    onCabinet: () => void;
    onPerson: () => void;
}

/**
 * «Р-27w-1» (P-217 W7): the person column of the assembly desk, top to
 * bottom - the clock and the tablet's charge, the whole name on two lines,
 * the post, the day block (one press, it opens «Мій день»), «Брак»,
 * «Мій кабінет», «Змінити людину».
 *
 * Initials only, never the photograph: the photo route answers a signed-in
 * worker, and a station holds nothing but the kiosk cookie.
 */
export default function DeskPerson({
    view,
    lastScan,
    clock,
    pane,
    onDefect,
    onDay,
    onCabinet,
    onPerson,
}: DeskPersonProps) {
    const battery = useBatteryReading();
    const person = view.binding;
    if (!person) return null;
    const [surname, ...given] = person.full_name.trim().split(/\s+/);
    // W7: the name on two lines beside the initials. A long word drops the
    // initials and takes the column's whole width, a very long one a step
    // smaller; a double name breaks after its hyphen. Where a shorter word
    // still does not fit beside them (a narrow column), the name goes under
    // the initials whole: a word is never broken while it fits the column.
    const longest = Math.max(...person.full_name.split(/[\s-]+/).map((word) => word.length));
    const besideInitials = longest <= NAME_BESIDE_INITIALS;
    const nameSize = longest <= NAME_AT_HEAD ? 'text-dk-head' : 'text-dk-body';
    const figure = dayFigure(view.day);
    const norm = normLines(view.day);
    const last = lastAction(view, lastScan);

    return (
        <aside
            aria-label="Людина за столом"
            data-testid="station-person"
            className="flex min-h-0 min-w-0 flex-col"
        >
            {/* «Р-27z-2»: one line in every column. Only the words after the
                comma give way, ending in «…»; the clock and the percent are
                never cut and nothing takes a second line. */}
            <div className="flex h-dk-target shrink-0 items-center justify-between gap-[1.5vmin] whitespace-nowrap">
                <span className="shrink-0 text-dk-head font-semibold tnum text-ink">{clock}</span>
                {battery && (
                    <span
                        data-testid="desk-battery"
                        className={`flex min-w-0 text-dk-body font-semibold tnum ${
                            battery.plugged === false ? 'text-warning' : 'text-ink-muted'
                        }`}
                    >
                        <span className="shrink-0">
                            {battery.plugged === false
                                ? `${battery.level} %,\u00a0`
                                : `${battery.level} %`}
                        </span>
                        {battery.plugged === false && (
                            <span className="min-w-0 truncate">не заряджається</span>
                        )}
                    </span>
                )}
            </div>

            <div className="mt-[1.5vmin] flex shrink-0 flex-wrap items-start gap-[2vmin]">
                {besideInitials && (
                    <AvatarInitials
                        name={person.full_name}
                        className="size-[clamp(40px,6.66vmin,64px)] shrink-0 rounded-full text-dk-body"
                    />
                )}
                <div className="max-w-full flex-1">
                    <p className={`${nameSize} font-semibold text-ink [overflow-wrap:break-word]`}>
                        <span className="block">{surname}</span>
                        {given.length > 0 && <span className="block">{given.join(' ')}</span>}
                    </p>
                    {person.post_label && (
                        <p className="text-dk-body text-ink-muted [overflow-wrap:break-word]">
                            {person.post_label}
                        </p>
                    )}
                </div>
            </div>

            <button
                type="button"
                aria-label="Мій день"
                aria-pressed={pane === 'day'}
                onClick={onDay}
                className={`relative mt-[2.33vmin] flex shrink-0 flex-col items-start rounded-xl px-[2vmin] pt-[1.33vmin] pb-[1.66vmin] text-left transition-colors ${
                    pane === 'day' ? 'bg-line' : 'bg-surface-raised hover:bg-surface-hover'
                }`}
            >
                <span
                    aria-hidden="true"
                    className="absolute top-[0.5vmin] right-[2vmin] text-dk-title text-ink-muted"
                >
                    ›
                </span>
                {figure && 'zero' in figure && (
                    <span className="pr-[4vmin] text-dk-label font-semibold text-ink">
                        {figure.zero}
                    </span>
                )}
                {figure && 'value' in figure && (
                    <>
                        <span className="text-dk-figure font-bold tnum text-ink">
                            {figure.value}
                        </span>
                        <span className="text-dk-body text-ink-muted">{figure.words}</span>
                    </>
                )}
                {norm && (
                    <>
                        <span className="mt-[1vmin] text-dk-body font-semibold tnum text-ink">
                            {norm.text}
                        </span>
                        <span aria-hidden="true" className="mt-[0.5vmin] flex w-full gap-[3px]">
                            {Array.from({ length: 10 }, (_, index) => (
                                <span
                                    key={index}
                                    className="relative h-2 flex-1 overflow-hidden rounded-[2px] bg-line"
                                >
                                    <span
                                        className="absolute inset-y-0 left-0 bg-success"
                                        style={{
                                            width: `${segmentFill(norm.percent, index) * 100}%`,
                                        }}
                                    />
                                </span>
                            ))}
                        </span>
                        {norm.left && (
                            <span className="mt-[0.5vmin] text-dk-body tnum text-ink-muted">
                                {norm.left}
                            </span>
                        )}
                    </>
                )}
                {last && (
                    <>
                        <span className="mt-[1vmin] text-dk-body font-semibold tnum text-ink">
                            {`Останнє ${last.time}`}
                        </span>
                        <span className="text-dk-body text-ink-muted [overflow-wrap:anywhere]">
                            {last.text}
                        </span>
                    </>
                )}
                {!figure && !norm && !last && (
                    <span className="pr-[4vmin] text-dk-label font-semibold text-ink">
                        Мій день
                    </span>
                )}
            </button>

            <div className="min-h-[1vmin] flex-1" />

            {pane !== 'defect' && (
                <DeskButton className="w-full" onClick={onDefect}>
                    Брак
                </DeskButton>
            )}
            <button
                type="button"
                onClick={onCabinet}
                className="mt-[1vmin] flex min-h-dk-row shrink-0 items-center border-t border-line text-left text-dk-label font-semibold text-ink"
            >
                Мій кабінет
            </button>
            <button
                type="button"
                aria-pressed={pane === 'person'}
                onClick={onPerson}
                className="flex min-h-dk-row shrink-0 items-center border-t border-line text-left text-dk-label font-semibold text-ink"
            >
                Змінити людину
            </button>
        </aside>
    );
}
