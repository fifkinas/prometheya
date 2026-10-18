import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { DatabaseBackup } from 'lucide-react';

import { directorApi, type BackupRun } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Skeleton, useToast } from '@/components/ui';
import { plural } from '@/lib/plural';

/**
 * «Резервна копія» — the programmer's card in «Система» («И-1», 18.10.2026).
 *
 * Until it existed the only record of a night's copy was its Telegram
 * message, and a copy before a risky step was `ssh` and `pg_dump` by hand.
 * The card answers «when was the last good copy» on screen and offers the two
 * things somebody does about it: the night's whole chain now, or the sealed
 * file to this computer without Google in the chain.
 *
 * Four states and no spinner: nothing remembered (Redis restarted — the card
 * says so instead of guessing), the last copy good, the last copy failed in
 * the job's own words, and a copy being made, polled every 5 s while it lasts.
 * What the job remembers is `backup:last` in Redis (`services/backup_job.py`).
 *
 * Drawn for the «Програміст» card only (`SystemTab`): the three routes are
 * behind `RequireProgrammer`, and a card that answers 403 is worse than none.
 */

const POLL_RUNNING_MS = 5_000;

const KYIV_STAMP = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
});

const KYIV_TIME = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

/** «09.10.2026 04:00» in Kyiv time, whatever the device's own zone. */
const stamp = (iso: string): string => {
    const parts = Object.fromEntries(
        KYIV_STAMP.formatToParts(new Date(iso)).map((part) => [part.type, part.value]),
    );
    return `${parts.day}.${parts.month}.${parts.year} ${parts.hour}:${parts.minute}`;
};

const time = (iso: string): string => KYIV_TIME.format(new Date(iso));

const megabytes = (bytes: number): string =>
    (bytes / 1024 ** 2).toLocaleString('uk-UA', { maximumFractionDigits: 1 });

/** «04:00 і 18:10», «04:00, 12:00 і 18:10». */
const timesText = (times: string[]): string =>
    times.length > 1
        ? `${times.slice(0, -1).join(', ')} і ${times[times.length - 1]}`
        : times.join('');

function LastRun({ last }: { last: BackupRun }) {
    const who = last.started_by ? ` Почав ${last.started_by}.` : '';
    if (!last.ok) {
        return (
            <div className="rounded-lg border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-ink">
                <p className="font-medium text-danger">
                    Остання копія {stamp(last.at)} не вдалася.{who}
                </p>
                <p className="mt-1">{last.error ?? 'Причину не збережено.'}</p>
            </div>
        );
    }
    const size = last.size_bytes === null ? '' : `, ${megabytes(last.size_bytes)} МБ`;
    return (
        <div className="flex flex-col gap-1 text-sm text-ink">
            <p className="font-medium">
                Остання копія: {stamp(last.at)}
                {size}.{who}
            </p>
            {last.verify_note && <p className="text-ink-muted">{last.verify_note}</p>}
            {last.link && (
                <a
                    href={last.link}
                    target="_blank"
                    rel="noreferrer"
                    className="w-fit text-accent-text underline"
                >
                    Відкрити на Диску
                </a>
            )}
        </div>
    );
}

export default function BackupPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const { data, isLoading, isError, error } = useQuery({
        queryKey: directorKeys.backup(),
        queryFn: directorApi.getBackupState,
        // Polled only while a copy is being made: between runs nothing on
        // this card can change without somebody pressing its button.
        refetchInterval: (query) => (query.state.data?.running ? POLL_RUNNING_MS : false),
    });

    const runMutation = useMutation({
        mutationFn: directorApi.runBackupNow,
        // Invariant 29: the card changes because the server said yes — the
        // lock is taken before the 202, so the refetch already shows the run.
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.backup() });
            toast.success(
                'Копію запущено: дамп, Диск, перевірка відновлення, звіт у Telegram',
                8000,
            );
        },
        onError: (err: Error) => toast.error(err.message || 'Копію не запущено', 8000),
    });

    const running = data?.running ?? null;
    const runningLine = running
        ? running.by
            ? `Створюється… почав ${running.by} о ${time(running.since)}`
            : `Створюється… за розкладом, почалося о ${time(running.since)}`
        : null;

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <DatabaseBackup size={16} aria-hidden="true" />
                        Резервна копія
                    </span>
                }
                subtitle="Уся база заводу, зашифрована ключем резервних копій. Бачить лише програміст."
            />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати стан копій: {error.message}
                </p>
            )}

            {data && (
                <div className="flex flex-col gap-4">
                    {runningLine && (
                        <p role="status" className="text-sm font-medium text-ink">
                            {runningLine}
                        </p>
                    )}

                    {data.last ? (
                        <LastRun last={data.last} />
                    ) : (
                        <p className="text-sm text-ink-muted">
                            Остання копія невідома: сервер перезапускався. Звіт про кожну копію за
                            розкладом ({timesText(data.schedule)}) приходить у Telegram.
                        </p>
                    )}

                    <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-start">
                        <div className="flex flex-col gap-1">
                            <Button
                                onClick={() => runMutation.mutate()}
                                isLoading={runMutation.isPending}
                                disabled={running !== null}
                            >
                                Зробити копію зараз
                            </Button>
                            <span className="text-xs text-ink-muted">
                                {running
                                    ? 'Недоступно, поки створюється попередня копія'
                                    : 'Як уночі: Диск, перевірка відновлення, звіт у Telegram'}
                            </span>
                        </div>
                        <div className="flex flex-col gap-1">
                            <Button
                                variant="outline"
                                onClick={() =>
                                    window.open(
                                        directorApi.backupDownloadUrl(),
                                        '_blank',
                                        'noopener',
                                    )
                                }
                            >
                                Завантажити копію (.sql.enc)
                            </Button>
                            <span className="text-xs text-ink-muted">
                                Зашифрований файл на цей комп&apos;ютер, Диск не потрібен
                            </span>
                        </div>
                    </div>

                    <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-ink-muted">
                        <li>За розкладом — щодня о {timesText(data.schedule)}.</li>
                        <li>
                            На Диску зберігається {data.keep_days}{' '}
                            {plural(data.keep_days, 'день', 'дні', 'днів')}, не менше{' '}
                            {data.keep_minimum}{' '}
                            {plural(data.keep_minimum, 'копії', 'копій', 'копій')}.
                        </li>
                        <li>
                            Файл відкриває лише ключ резервних копій — він зберігається окремо від
                            Диска.
                        </li>
                        <li>
                            Відновлення — руками програміста за docs/backups.md, «Restore»; друга
                            машина відновлює найновішу копію сама щоночі (И-2).
                        </li>
                    </ul>
                </div>
            )}
        </Card>
    );
}
