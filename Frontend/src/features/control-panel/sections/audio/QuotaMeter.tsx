import { useQuery } from '@tanstack/react-query';

import { audioApi } from '@/api/audio.api';
import { audioKeys } from '@/api/queryKeys';
import { Meter, Skeleton } from '@/components/ui';
import { LEVEL_TONE } from '@/lib/levelTone';

/**
 * How much of the ElevenLabs character allowance is used («К-N14», 11.09.2026).
 *
 * Lives in «Налаштування звуку» because that is where the voice is chosen, and
 * the voice is what spends the characters. Characters, not money: the repo
 * knows no price per character, so this never shows one.
 *
 * Three states and no fourth. No key — nothing at all, the card above already
 * says synthesis is not set up. A key but no figure — one sentence saying the
 * figure is unknown; never the last figure we happened to get, which after an
 * outage could be weeks old. The figure — a meter, amber from 80 % used and red
 * from 95 % (the owner's question 17, judged on the server), and at red the
 * sentence that says what happens when it runs out.
 */

// A minute, against the server's own five-minute cache. The two windows add up
// rather than overlap: a figure the server cached at t=0 and the browser
// fetched at t=299 s would, at five minutes here, still be on screen ten
// minutes after ElevenLabs gave it — under a card that promises five. A
// refetch inside the server's window costs one Redis read.
const STALE_MS = 60_000;

const whole = (n: number): string => n.toLocaleString('uk-UA');

const resetDate = (unix: number): string =>
    new Date(unix * 1000).toLocaleDateString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        timeZone: 'Europe/Kyiv',
    });

export default function QuotaMeter() {
    const { data, isLoading, isError, error } = useQuery({
        queryKey: audioKeys.quota(),
        queryFn: audioApi.getQuota,
        staleTime: STALE_MS,
    });

    if (isLoading) return <Skeleton lines={2} />;

    if (isError) {
        // Our own server did not answer — not the same thing as ElevenLabs
        // not answering, so not the same sentence.
        return (
            <p className="text-sm text-ink-muted">
                Залишок символів невідомий: {error.message || 'сервер не відповів'}
            </p>
        );
    }

    if (!data || !data.configured) return null;

    if (!data.known) {
        return (
            <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                Немає зв&apos;язку з ElevenLabs — залишок невідомий
            </p>
        );
    }

    const reset =
        data.next_character_count_reset_unix !== null
            ? ` · ліміт оновиться ${resetDate(data.next_character_count_reset_unix)}`
            : '';

    return (
        <div className="flex flex-col gap-3">
            <Meter
                label="Символи ElevenLabs"
                value={data.used_percent}
                valueText={`${data.used_percent.toLocaleString('uk-UA', { maximumFractionDigits: 0 })}%`}
                tone={LEVEL_TONE[data.level]}
                hint={`${whole(data.character_count)} з ${whole(data.character_limit)} символів${reset}`}
            />
            {data.level === 'critical' && (
                <p className="rounded-lg border border-danger/30 bg-danger/10 px-4 py-3 text-sm font-medium text-ink">
                    Символи ElevenLabs майже вичерпані. Синтез нових оголошень зупиниться після
                    вичерпання.
                </p>
            )}
        </div>
    );
}
