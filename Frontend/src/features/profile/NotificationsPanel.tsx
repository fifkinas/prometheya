import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import type { NotificationKind, NotificationMode } from '@/api/notificationPrefs.schema';
import { authKeys } from '@/api/queryKeys';
import { Skeleton, Switch, useToast } from '@/components/ui';

const MODE_OPTIONS: { value: NotificationMode; label: string }[] = [
    { value: 'all', label: 'Усі' },
    { value: 'important', label: 'Лише важливі' },
    { value: 'off', label: 'Вимкнено' },
];

// What the chosen mode actually does, said on the screen rather than left to be
// guessed from three words. «Вимкнено» is the one that has to be honest: the
// security messages and the answers addressed to this person keep arriving,
// and the list below marks each of them «завжди надходить».
const MODE_MEANING: Record<NotificationMode, string> = {
    all: 'Надходять усі сповіщення, крім вимкнених нижче.',
    important: 'Звичайні сповіщення не надходять. Важливі надходять, крім вимкнених нижче.',
    off: 'Не надходить нічого, крім позначеного «завжди надходить».',
};

const MODE_SAVED: Record<NotificationMode, string> = {
    all: 'Режим сповіщень: усі',
    important: 'Режим сповіщень: лише важливі',
    off: 'Режим сповіщень: вимкнено',
};

/**
 * «Сповіщення» — what this account has asked to be told about over Telegram.
 *
 * The owner, 11.09.2026 («К-N17»): the phone buzzes on every report any foreman
 * saves, so people mute the bot — and the message that matters goes quiet along
 * with the rest. The answer is not a quieter plant but a switch per person: the
 * coarse mode first, then the individual kinds under it.
 *
 * Two things this screen refuses to pretend:
 *
 *   * it draws only the kinds this person's RIGHTS make theirs. The catalogue
 *     comes down already cut — a foreman is never shown the backup notice —
 *     because a switch that changes nothing is worse than no switch;
 *   * the kinds this person may not switch off are drawn, on, and disabled,
 *     with the reason in words — «завжди надходить» where nobody may decline
 *     it, and the server's own sentence where the reason is this person's rank
 *     («вимикає лише бригадир і вище» on an announcement from management,
 *     owner 12.09.2026). Hiding them would leave «Вимкнено» reading as
 *     «nothing will ever reach me», which is not what it does and must not be
 *     what it says.
 */
export default function NotificationsPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const answer = useQuery({
        queryKey: authKeys.myNotificationPrefs(),
        queryFn: () => authApi.getNotificationPrefs(),
        retry: false,
    });

    const save = useMutation({
        mutationFn: (change: {
            patch: { mode?: NotificationMode; muted_kinds?: string[] };
            done: string;
        }) => authApi.updateNotificationPrefs(change.patch),
        // Invariant 29: the screen follows the server's answer, not the click —
        // the PUT refuses a mute it cannot honour, and the refusal has to be
        // able to leave the switch where it was.
        onSuccess: (saved, change) => {
            queryClient.setQueryData(authKeys.myNotificationPrefs(), saved);
            toast.success(change.done);
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Сервер не відповів - спробуйте ще раз', 6000),
    });

    const prefs = answer.data?.prefs;
    const kinds = answer.data?.kinds ?? [];
    const mode: NotificationMode = prefs?.mode ?? 'all';
    const muted = new Set(prefs?.muted_kinds ?? []);

    const offered = kinds.filter((entry) => entry.eligible);
    const important = offered.filter((entry) => entry.importance === 'important');
    const routine = offered.filter((entry) => entry.importance === 'routine');

    /**
     * The list as it will be after this switch moves — built from the kinds
     * this person may actually change, so a code left over from a bundle they
     * no longer wear is dropped on the way out rather than refused by the PUT.
     */
    function toggle(entry: NotificationKind, wanted: boolean) {
        const mine = new Set(offered.filter((k) => k.mutable).map((k) => k.code));
        const kept = [...muted].filter((code) => mine.has(code));
        const next = wanted
            ? kept.filter((code) => code !== entry.code)
            : [...new Set([...kept, entry.code])];
        save.mutate({
            patch: { muted_kinds: next },
            done: wanted
                ? `Сповіщення «${entry.label_uk}» увімкнено`
                : `Сповіщення «${entry.label_uk}» вимкнено`,
        });
    }

    function row(entry: NotificationKind) {
        // Why a fixed switch is fixed. A kind nobody may decline says so; the
        // one kind fixed by rank carries the server's own words instead, so a
        // senior is not told «завжди надходить» about a message his foreman
        // can switch off.
        const whyFixed = entry.mutable_note || 'завжди надходить';
        return (
            <Switch
                key={entry.code}
                checked={entry.mutable ? !muted.has(entry.code) : true}
                disabled={!entry.mutable || save.isPending}
                onChange={(next) => toggle(entry, next)}
                label={entry.label_uk}
                {...(entry.mutable ? {} : { description: whyFixed })}
            />
        );
    }

    if (answer.isLoading) {
        return <Skeleton lines={6} className="h-10 w-full" />;
    }

    if (answer.isError) {
        return (
            <div
                role="alert"
                className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
            >
                Не вдалося прочитати налаштування сповіщень - оновіть сторінку.
            </div>
        );
    }

    return (
        <div className="flex flex-col gap-5">
            <section className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-4">
                <div>
                    <h3 className="m-0 text-sm font-semibold text-ink">Режим сповіщень</h3>
                    <p className="m-0 mt-0.5 text-xs text-ink-muted">{MODE_MEANING[mode]}</p>
                </div>
                <div
                    role="radiogroup"
                    aria-label="Режим сповіщень"
                    className="inline-flex flex-wrap gap-1 self-start rounded-md border border-line bg-surface p-1"
                >
                    {MODE_OPTIONS.map((option) => {
                        const selected = mode === option.value;
                        return (
                            <button
                                key={option.value}
                                type="button"
                                role="radio"
                                aria-checked={selected}
                                disabled={save.isPending}
                                onClick={() =>
                                    save.mutate({
                                        patch: { mode: option.value },
                                        done: MODE_SAVED[option.value],
                                    })
                                }
                                className={[
                                    'rounded-sm px-4 py-2 text-sm font-semibold transition-colors',
                                    selected
                                        ? 'bg-accent/10 text-accent-text ring-1 ring-accent ring-inset'
                                        : 'text-ink-muted hover:bg-surface-hover hover:text-ink',
                                ].join(' ')}
                            >
                                {option.label}
                            </button>
                        );
                    })}
                </div>
            </section>

            {important.length > 0 && (
                <section className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-4">
                    <div>
                        <h3 className="m-0 text-sm font-semibold text-ink">Важливі</h3>
                        <p className="m-0 mt-0.5 text-xs text-ink-muted">
                            {mode === 'off'
                                ? 'Зараз надходять лише ті, які ви не можете вимкнути.'
                                : 'Надходять і в режимі «Лише важливі».'}
                        </p>
                    </div>
                    <div className="flex flex-col gap-3">{important.map(row)}</div>
                </section>
            )}

            {routine.length > 0 && (
                <section className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-4">
                    <div>
                        <h3 className="m-0 text-sm font-semibold text-ink">Звичайні</h3>
                        <p className="m-0 mt-0.5 text-xs text-ink-muted">
                            {mode === 'all'
                                ? 'Надходять, поки ви не вимкнете їх тут.'
                                : 'Зараз не надходять - через режим вище.'}
                        </p>
                    </div>
                    <div className="flex flex-col gap-3">{routine.map(row)}</div>
                </section>
            )}
        </div>
    );
}
