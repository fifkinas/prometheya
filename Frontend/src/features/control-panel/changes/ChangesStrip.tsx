import { useState } from 'react';

import type { ChangeEntry } from '@/api/changes.api';
import { Button } from '@/components/ui';

import { shortStamp } from './changesCodes';
import { useMarkChangesSeen } from './useChanges';

interface ChangesStripProps {
    /** This section's entries still new to this person, newest first. */
    entries: ChangeEntry[];
    /** The newest entry of the whole list: «Прочитано» reads everything, as before «Ю». */
    upTo: string;
}

/**
 * «Нове у цьому розділі» — one line above a section's content («Ю»).
 *
 * The card «Нововведення» that stood above every section («Р-24») became this:
 * only the section the change is about says it, in one line, and «ще N» opens
 * the rest. «Прочитано» sends the newest entry of the list, never the clock —
 * an entry arrives with the build that carries it, and a read stamped with the
 * clock could land before an entry reached the plant and hide it for good.
 */
export default function ChangesStrip({ entries, upTo }: ChangesStripProps) {
    const [open, setOpen] = useState(false);
    const markRead = useMarkChangesSeen();
    const [newest, ...rest] = entries;
    if (!newest) return null;

    return (
        <section
            aria-label="Нове у цьому розділі"
            className="mb-4 rounded-md border border-info/30 bg-info/5 px-4 py-3 text-sm"
        >
            <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
                <p className="m-0 min-w-0 basis-full text-ink sm:flex-1 sm:basis-0">
                    <span className="font-semibold">Нове у цьому розділі: </span>
                    {newest.text}
                </p>
                <div className="flex shrink-0 items-center gap-2">
                    {rest.length > 0 && (
                        <Button
                            variant="ghost"
                            size="sm"
                            aria-expanded={open}
                            onClick={() => setOpen((value) => !value)}
                        >
                            {open ? 'Згорнути' : `ще ${rest.length}`}
                        </Button>
                    )}
                    <Button
                        variant="secondary"
                        size="sm"
                        isLoading={markRead.isPending}
                        onClick={() => markRead.mutate(upTo)}
                    >
                        Прочитано
                    </Button>
                </div>
            </div>
            {open && rest.length > 0 && (
                <ul className="m-0 mt-2 flex list-none flex-col gap-1.5 p-0">
                    {rest.map((entry) => (
                        <li key={`${entry.at} ${entry.text}`} className="flex gap-3">
                            <span className="tnum shrink-0 text-ink-muted">
                                {shortStamp(entry.at)}
                            </span>
                            <span className="min-w-0 text-ink">{entry.text}</span>
                        </li>
                    ))}
                </ul>
            )}
        </section>
    );
}
