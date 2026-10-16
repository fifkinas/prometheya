import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { foremanApi, type SessionCheck } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import { Button, Card, useToast } from '@/components/ui';
import { unseenChanges } from '@/data/changes';
import { plural } from '@/lib/plural';

const dayOf = (iso: string) =>
    new Date(iso).toLocaleDateString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        timeZone: 'Europe/Kyiv',
    });

/**
 * «Нововведення» above every section of the panel («Р-24»).
 *
 * Drawn only while there is something this person has not read, and gone
 * the moment «Прочитано» is pressed — nothing modal, nothing that comes back.
 * What was read is kept on the account (`seen_changes_at`, from the session
 * answer every panel already reads), so a second computer does not show the
 * same list again.
 *
 * «Прочитано» sends the newest entry shown, not the time of the press: an
 * entry arrives with the build that carries it, and a read stamped with the
 * clock could land after an entry was written but before it reached the
 * plant — that entry would then never be shown to this person.
 *
 * Not drawn at all when the session answer carries no such field (an older
 * server): a card whose «Прочитано» cannot be saved would come back on every
 * page load.
 *
 * `collapsed` («Розподіл», 16.10.2026): one line — how many are unread and
 * «Показати» — so a long list does not push the board off the first screen.
 */
export default function ChangesCard({ collapsed = false }: { collapsed?: boolean } = {}) {
    const [shown, setShown] = useState(false);
    const queryClient = useQueryClient();
    const toast = useToast();

    // The same key and options as `useUiSettingsAnswer`, so the answer comes
    // out of the cache the panel filled on mount.
    const { data } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        staleTime: 0,
        gcTime: 0,
    });

    const markRead = useMutation({
        mutationFn: (upTo: string) => authApi.markChangesSeen(upTo),
        onSuccess: (stamp) => {
            queryClient.setQueryData<SessionCheck>(foremanKeys.session(), (old) =>
                old ? { ...old, seen_changes_at: stamp } : old,
            );
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося позначити нововведення прочитаними', 6000),
    });

    if (data?.seen_changes_at === undefined) return null;
    const entries = unseenChanges(data.seen_changes_at);
    const newest = entries[0];
    if (!newest) return null;

    if (collapsed && !shown) {
        const n = entries.length;
        return (
            <Card padding="sm" className="w-full">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <h2 className="m-0 text-sm font-semibold text-ink">
                        {`Нововведення: ${n} ${plural(n, 'непрочитане', 'непрочитані', 'непрочитаних')}`}
                    </h2>
                    <Button variant="secondary" size="sm" onClick={() => setShown(true)}>
                        Показати
                    </Button>
                </div>
            </Card>
        );
    }

    return (
        <Card padding="md" className="w-full">
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                    <h2 className="m-0 text-base font-semibold text-ink">Нововведення</h2>
                    <p className="m-0 mt-1 text-sm text-ink-muted">
                        Що змінилося на сайті відтоді, як ви востаннє натиснули «Прочитано».
                    </p>
                </div>
                <Button
                    variant="secondary"
                    size="sm"
                    disabled={markRead.isPending}
                    onClick={() => markRead.mutate(newest.published_at)}
                >
                    Прочитано
                </Button>
            </div>
            <ul className="m-0 mt-3 flex list-none flex-col gap-2 p-0">
                {entries.map((entry) => (
                    <li key={`${entry.published_at} ${entry.text}`} className="flex gap-3 text-sm">
                        <span className="tnum shrink-0 text-ink-muted">
                            {dayOf(entry.published_at)}
                        </span>
                        <span className="min-w-0 text-ink">{entry.text}</span>
                    </li>
                ))}
            </ul>
        </Card>
    );
}
