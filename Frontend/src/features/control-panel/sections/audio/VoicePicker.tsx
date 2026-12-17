import { useEffect, useRef, useState } from 'react';
import { Check, Loader2, Play } from 'lucide-react';

import { audioApi, voicePreviewUrl, type Voice } from '@/api/audio.api';
import { Badge, Input } from '@/components/ui';

interface VoicePickerProps {
    voices: Voice[];
    /** The voice currently chosen, or null when none has been. */
    value: string | null;
    onChange: (voiceId: string) => void;
    /** No key on the server: the list is empty and nothing can be auditioned. */
    disabled?: boolean;
}

/**
 * The house voice, chosen by listening rather than by reading names.
 *
 * It was a Select. The account carries dozens of voices whose names say
 * nothing about how they sound, and the only way to hear one was to make it
 * the house voice, re-record a slot and play that — a paid call and a change
 * to what the workshop hears, per candidate. So the list moved out of the
 * dropdown and grew a play button beside every row.
 *
 * Two things about it are deliberate:
 *
 * - **The clip plays here, at this desk.** `new Audio(url)` and nothing else:
 *   the workshop speakers are for announcements, and auditioning six voices
 *   through them would empty the floor. The slot test button is the one that
 *   plays out loud, and it says so.
 * - **A refusal is words, next to the row it belongs to.** The `<audio>`
 *   element cannot read a 503 body, so a failure asks the API for the same URL
 *   to find out what the server said — «Не налаштовано ключ ElevenLabs» is a
 *   setting somebody can go and fix, and a silent button is not.
 */
export default function VoicePicker({ voices, value, onChange, disabled }: VoicePickerProps) {
    const [search, setSearch] = useState('');
    const [loadingId, setLoadingId] = useState<string | null>(null);
    const [failure, setFailure] = useState<{ voiceId: string; message: string } | null>(null);
    const playerRef = useRef<HTMLAudioElement | null>(null);

    // A voice left playing after the tab closes is a voice still talking into
    // an empty room — the element outlives the component otherwise.
    useEffect(() => {
        return () => {
            playerRef.current?.pause();
            playerRef.current = null;
        };
    }, []);

    const needle = search.trim().toLowerCase();
    const shown = needle
        ? voices.filter(
              (voice) =>
                  voice.name.toLowerCase().includes(needle) ||
                  (voice.gender ?? '').toLowerCase().includes(needle),
          )
        : voices;

    const audition = (voice: Voice) => {
        playerRef.current?.pause();
        setFailure(null);
        setLoadingId(voice.voice_id);

        // The first audition of a voice is a synthesis call and takes seconds;
        // every later one is a cache read. Same spinner either way, because
        // the person pressing has no way to know which they are getting.
        const player = new Audio(voicePreviewUrl(voice.voice_id));
        playerRef.current = player;

        const settle = () =>
            setLoadingId((current) => (current === voice.voice_id ? null : current));

        player.addEventListener('canplaythrough', () => {
            settle();
            void player.play().catch(() => {
                setFailure({
                    voiceId: voice.voice_id,
                    message: 'Браузер не зміг відтворити запис',
                });
            });
        });
        player.addEventListener('ended', settle);
        player.addEventListener('error', () => {
            void audioApi.previewFailure(voice.voice_id).then((message) => {
                settle();
                setFailure({ voiceId: voice.voice_id, message });
            });
        });
    };

    return (
        <div>
            <div className="mb-2 flex items-baseline justify-between gap-3">
                <span className="text-sm font-medium text-ink">Голос оголошень</span>
                <span className="text-xs text-ink-subtle">{voices.length} доступно</span>
            </div>

            <Input
                inputSize="sm"
                value={search}
                placeholder="Пошук за назвою або статтю"
                aria-label="Пошук голосу"
                disabled={disabled}
                onChange={(e) => setSearch(e.target.value)}
            />

            <div className="mt-2 max-h-64 overflow-y-auto rounded-lg border border-line">
                {shown.length === 0 && (
                    <p className="px-3 py-4 text-sm text-ink-subtle">
                        {disabled
                            ? 'Голоси недоступні: синтез мовлення не налаштовано.'
                            : 'Жоден голос не підходить під пошук.'}
                    </p>
                )}

                {shown.map((voice) => {
                    const chosen = voice.voice_id === value;
                    return (
                        <div
                            key={voice.voice_id}
                            className={`flex items-center gap-2 border-b border-line px-2 py-2 last:border-b-0 ${
                                chosen ? 'bg-accent/10' : ''
                            }`}
                        >
                            <button
                                type="button"
                                aria-label={`Прослухати ${voice.name}`}
                                disabled={disabled || loadingId === voice.voice_id}
                                onClick={() => audition(voice)}
                                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-line text-ink hover:bg-surface-raised disabled:opacity-50"
                            >
                                {loadingId === voice.voice_id ? (
                                    <Loader2
                                        size={16}
                                        aria-hidden="true"
                                        className="animate-spin"
                                    />
                                ) : (
                                    <Play size={16} aria-hidden="true" />
                                )}
                            </button>

                            <button
                                type="button"
                                disabled={disabled}
                                onClick={() => onChange(voice.voice_id)}
                                className="flex min-h-[44px] flex-1 items-center gap-2 text-left text-sm text-ink disabled:opacity-50"
                            >
                                <span className={chosen ? 'font-semibold' : ''}>{voice.name}</span>
                                {voice.gender && <Badge tone="neutral">{voice.gender}</Badge>}
                                {chosen && (
                                    <Check
                                        size={16}
                                        aria-hidden="true"
                                        className="ml-auto text-accent-text"
                                    />
                                )}
                            </button>
                        </div>
                    );
                })}
            </div>

            {failure && (
                <p role="alert" className="mt-2 text-sm text-danger">
                    {voices.find((v) => v.voice_id === failure.voiceId)?.name}: {failure.message}
                </p>
            )}

            <p className="mt-2 text-sm text-ink-subtle">
                Прослуховування звучить тут, у браузері, а не в цеху. Зміна голосу не перезаписує
                наявні оголошення - вони позначаться як застарілі.
            </p>
        </div>
    );
}
