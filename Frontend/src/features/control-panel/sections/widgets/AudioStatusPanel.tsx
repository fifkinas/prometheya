import { CheckCircle2, Volume2, XCircle } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type AudioCheck } from '@/api/director.api';
import { audioKeys, directorKeys } from '@/api/queryKeys';
import { Button, Card, Skeleton, useToast } from '@/components/ui';

/**
 * Why the shop-floor announcement is silent.
 *
 * The code path for a spoken announcement is fine and has been for a while:
 * a `pactl info` pre-flight, ffmpeg and pulseaudio-utils baked into the image,
 * and actionable Ukrainian on every failure. What breaks is the server around
 * it — the host PulseAudio socket is not mounted into the container, or the
 * plant has no outbound internet for the synthesiser (docs/audio-runbook.md).
 *
 * None of that reached anybody. `/director/broadcast` hides the failure text
 * on purpose — it carries paths and socket details, and it answers while
 * somebody is mid-announcement — so the whole diagnosis available to the
 * owner was one red toast and «не работает» (21.08.2026).
 *
 * This panel is the diagnosis: four rows, each naming its own repair.
 */

/** Ukrainian for each check code. The server sends codes; the wording is ours. */
const CHECK_LABELS: Record<AudioCheck['name'], string> = {
    sink: 'Звук сервера',
    decoder: 'Декодер ffmpeg',
    player: 'Програвач paplay',
    speech: 'Синтез мовлення',
};

export default function AudioStatusPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const {
        data: checks = [],
        isLoading,
        refetch,
    } = useQuery({
        queryKey: directorKeys.audioStatus(),
        queryFn: directorApi.getAudioStatus,
        // A subprocess plus an outbound request: worth caching, not worth
        // polling. The button below is the refresh.
        staleTime: 1000 * 60 * 5,
    });

    const testMutation = useMutation({
        mutationFn: directorApi.testAudio,
        onSuccess: (res) => {
            void refetch();
            if (res.status === 'success') toast.success(res.message, 6000);
            // The server answers 200 with the real reason rather than throwing,
            // because on this screen the reason IS the result.
            else toast.error(res.message, 12000);
        },
        onError: (error: Error) => toast.error(error.message || 'Перевірка не вдалася', 8000),
        // The test phrase is a play like any other, so the journal has its row.
        onSettled: () => queryClient.invalidateQueries({ queryKey: audioKeys.plays() }),
    });

    const allGood = checks.length > 0 && checks.every((c) => c.ok);

    return (
        <Card padding="lg">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <h3 className="m-0 flex min-w-0 items-center gap-2 text-lg font-semibold tracking-tight text-ink">
                    <Volume2 size={18} aria-hidden="true" className="shrink-0" />
                    Гучномовець у цеху
                </h3>
                <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => testMutation.mutate()}
                    isLoading={testMutation.isPending}
                >
                    Перевірити звук
                </Button>
            </div>

            <p className="mb-4 text-sm text-ink-muted">
                Голосове оголошення проходить чотири етапи. Якщо якийсь із них червоний - саме він і
                є причиною тиші в цеху.
            </p>

            {isLoading && <Skeleton lines={4} />}

            {!isLoading && (
                <div className="flex flex-col gap-2">
                    {checks.map((check) => (
                        <div
                            key={check.name}
                            className="flex min-w-0 items-start gap-3 rounded-lg border border-line bg-surface-raised px-4 py-3"
                        >
                            {check.ok ? (
                                <CheckCircle2
                                    size={18}
                                    aria-hidden="true"
                                    className="mt-0.5 shrink-0 text-success"
                                />
                            ) : (
                                <XCircle
                                    size={18}
                                    aria-hidden="true"
                                    className="mt-0.5 shrink-0 text-danger"
                                />
                            )}
                            <div className="min-w-0">
                                <div className="text-sm font-semibold text-ink">
                                    {CHECK_LABELS[check.name]}
                                    <span className="sr-only">
                                        {check.ok ? ': працює' : ': не працює'}
                                    </span>
                                </div>
                                <div className="text-sm text-ink-muted">{check.detail}</div>
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {allGood && (
                <p className="mt-3 text-sm text-ink-subtle">
                    Усі чотири етапи готові - оголошення має звучати.
                </p>
            )}
        </Card>
    );
}
