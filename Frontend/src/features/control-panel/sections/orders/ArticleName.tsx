import { useContext } from 'react';

import type { BatteryColor } from '@/lib/batteryColor';

import { OpenBatteryContext } from './openBattery';

/**
 * An article as the lists write it: whole, in mono, on a line of its own, and
 * cut only with «…» where the column is narrower (its full text in `title`).
 * A press opens the battery's page where the tab offers one.
 */
export function ArticleName({
    batteryId,
    article,
    color,
    suffix,
}: {
    batteryId: number;
    article: string;
    color?: BatteryColor | null | undefined;
    suffix?: string | undefined;
}) {
    const open = useContext(OpenBatteryContext);
    const text = suffix ? `${article} ${suffix}` : article;
    const body = (
        <>
            {color && (
                <span
                    aria-hidden="true"
                    className="inline-block h-4 w-2 shrink-0 rounded-xs border border-line-strong"
                    style={{ background: color.bg }}
                />
            )}
            <span className="min-w-0 truncate font-mono text-sm text-ink">{text}</span>
        </>
    );
    if (open === null) {
        return (
            <span className="flex min-w-0 items-center gap-2" title={text}>
                {body}
            </span>
        );
    }
    return (
        <button
            type="button"
            title={text}
            onClick={(event) => {
                event.stopPropagation();
                open(batteryId);
            }}
            className="flex min-h-8 max-w-full min-w-0 items-center gap-2 text-left underline decoration-line-strong underline-offset-4 hover:decoration-ink"
        >
            {body}
        </button>
    );
}
