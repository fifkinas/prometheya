import { useEffect, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';

/** How long the field has to be still before the server is asked again. */
const ASK_AFTER_MS = 300;

/**
 * «Ж-1e»: how this name prints, one line per sticker, in the server's words.
 *
 * Nothing here counts characters. The server lays the name out with the label
 * builders themselves (`printer_service.title_fit_report`) on the roll each
 * kind goes to today, so «2 рядки» under the field is what the printer will
 * do — a roll change in «Принтери та формати» moves this note without a
 * deploy. A note, not a gate: the save is refused only by the name rule, and
 * a sticker two lines cannot hold is refused when it is printed, in a
 * sentence naming the name.
 */
export default function TitleFitNotes({ name }: { name: string }) {
    const [asked, setAsked] = useState(name);

    useEffect(() => {
        const timer = window.setTimeout(() => setAsked(name), ASK_AFTER_MS);
        return () => window.clearTimeout(timer);
    }, [name]);

    const { data, isError } = useQuery({
        queryKey: directorKeys.batteryTitleFit(asked),
        queryFn: () => directorApi.getBatteryTitleFit(asked),
        enabled: asked !== '',
        placeholderData: keepPreviousData,
        staleTime: 60_000,
    });

    if (name === '') return null;
    if (isError) {
        return (
            <span className="text-sm text-ink-muted">
                Не вдалося дізнатися, як назва ляже на наклейки, — сервер не відповів
            </span>
        );
    }
    if (!data || data.labels.length === 0) return null;

    return (
        <ul className="flex flex-col gap-0.5" aria-label="Як назва ляже на наклейки">
            {data.labels.map((label) => (
                <li
                    key={label.kind}
                    className={
                        label.lines === null
                            ? 'text-sm font-semibold text-danger'
                            : 'text-sm text-ink-muted'
                    }
                >
                    {label.note}
                </li>
            ))}
        </ul>
    );
}
