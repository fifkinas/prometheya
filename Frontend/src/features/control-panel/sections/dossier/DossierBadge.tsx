import { QrCode } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { adminApi, type WorkerBadge } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

interface DossierBadgeProps {
    workerId: number;
    fullName: string;
}

// The day a badge was printed is a plant fact, told in the plant's time — the
// table PIN's card says its date the same way.
const KYIV_DATE = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
});

function stateLine(badge: WorkerBadge): string {
    if (!badge.issued) return 'Бейджа немає.';
    const at = badge.issued_at ? new Date(badge.issued_at) : null;
    const when = at && !Number.isNaN(at.getTime()) ? ` ${KYIV_DATE.format(at)}` : '';
    const who = badge.issued_by_name ? ` · ${badge.issued_by_name}` : '';
    return `Бейдж видано${when}${who}.`;
}

/**
 * «Бейдж» in the dossier («Т-1»): the sticker with a QR a person scans at a
 * table to sit down and open their cabinet there, without a phone or a PIN.
 *
 * The caller renders this only for `register_workers`, the right all three
 * routes are gated on; whether the reader may change THIS person is the rank
 * ladder, answered by the server as `editable`. The code is never shown — it
 * exists on the printed sticker and as a hash. Printing a new badge switches
 * the old one off in the same step, so «Видати новий бейдж» is also the repair
 * for a lost one; «Бейдж загублено» only switches it off, for when there is no
 * printer at hand, and asks first because the person cannot sit down by badge
 * until somebody prints another.
 */
export default function DossierBadge({ workerId, fullName }: DossierBadgeProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const queryKey = staffKeys.workerBadge(workerId);

    const state = useQuery({
        queryKey,
        queryFn: () => adminApi.getWorkerBadge(workerId),
        retry: false,
    });

    const issue = useMutation({
        networkMode: 'always',
        mutationFn: () => adminApi.issueWorkerBadge(workerId),
        onSuccess: (saved) => {
            queryClient.setQueryData(queryKey, saved);
            toast.success(
                saved.printer
                    ? `Бейдж надруковано на «${saved.printer}». Попередній більше не діє.`
                    : 'Бейдж надруковано. Попередній більше не діє.',
            );
        },
        onError: (error) => toast.error(stationErrorText(error), 6000),
    });

    const revoke = useMutation({
        mutationFn: () => adminApi.revokeWorkerBadge(workerId),
        onSuccess: (saved) => {
            queryClient.setQueryData(queryKey, saved);
            toast.success('Бейдж більше не діє');
        },
        onError: (error) => toast.error(stationErrorText(error), 6000),
    });

    const askRevoke = async () => {
        const ok = await confirm({
            title: 'Бейдж загублено?',
            message: `Бейдж ${fullName} перестане діяти зараз. Сісти за стіл бейджем можна буде лише з новим - «Видати новий бейдж».`,
            confirmLabel: 'Вимкнути бейдж',
            danger: true,
        });
        if (ok) revoke.mutate();
    };

    const badge = state.data;
    const busy = issue.isPending || revoke.isPending;

    let body;
    if (state.isPending) {
        body = <p className="text-sm text-ink-muted">Завантаження стану бейджа…</p>;
    } else if (state.isError || !badge) {
        body = (
            <p role="alert" className="text-sm font-semibold text-danger">
                {`Не вдалося прочитати стан бейджа: ${stationErrorText(state.error)}`}
            </p>
        );
    } else {
        body = (
            <div className="flex flex-col gap-3">
                <p className="text-sm text-ink">{stateLine(badge)}</p>
                {badge.editable ? (
                    <div className="flex flex-wrap gap-2">
                        <Button
                            size="sm"
                            onClick={() => issue.mutate()}
                            isLoading={issue.isPending}
                            disabled={busy}
                        >
                            {badge.issued ? 'Видати новий бейдж' : 'Видати бейдж'}
                        </Button>
                        {badge.issued && (
                            <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => void askRevoke()}
                                isLoading={revoke.isPending}
                                disabled={busy}
                            >
                                Бейдж загублено
                            </Button>
                        )}
                    </div>
                ) : (
                    <p className="text-sm text-ink-muted">
                        Видати чи вимкнути бейдж цій людині може лише той, хто вищий за неї рангом.
                    </p>
                )}
            </div>
        );
    }

    return (
        <div className="rounded-lg border border-surface-hover bg-canvas p-4">
            <span className="overline inline-flex items-center gap-2">
                <QrCode size={16} aria-hidden="true" className="shrink-0" />
                Бейдж для входу за столом
            </span>
            <div className="mt-4 border-t border-surface-hover pt-4">{body}</div>
        </div>
    );
}
