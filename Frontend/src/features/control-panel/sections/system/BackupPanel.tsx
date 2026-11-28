import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { DatabaseBackup } from 'lucide-react';

import {
    directorApi,
    type BackupRun,
    type DriveIdentity,
    type KeptBackup,
    type VaultCopyState,
} from '@/api/director.api';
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
 * Four states and no spinner: nothing remembered (Redis holds no record — the
 * card says so instead of guessing), the last copy good, the last copy failed
 * in the job's own words, and a copy being made, polled every 5 s while it
 * lasts. What the job remembers is `backup:last` in Redis
 * (`services/backup_job.py`).
 *
 * Without BACKUP_ENCRYPTION_KEY (`key_set` false) both buttons are off and the
 * job's own refusal stands under them, before anyone presses. The download is
 * two steps (the review of 19.10.2026): a POST that seals and answers JSON, so
 * any refusal — the door, the bucket, a failed pg_dump — is a sentence on the
 * card; then the browser's own download of the sealed file by its token.
 *
 * Drawn for the «Програміст» card only (`SystemTab`): the three routes are
 * behind `RequireProgrammer`, and a card that answers 403 is worse than none.
 *
 * One line names the Google identity the uploads go out under («И-7a»): the
 * service account with its address and key, the legacy personal token, or
 * nothing. It is how the owner sees the switch to the service account take,
 * without waiting for the next copy.
 */

const POLL_RUNNING_MS = 5_000;

/** The job's refusal without a key, word for word (`backup_job.NO_KEY_REFUSAL`; a backend test pins it). */
const NO_KEY_REFUSAL =
    'BACKUP_ENCRYPTION_KEY не задано. Бекап скасовано: без ключа дамп з ПІБ, телефонами, хешами PIN і ставками поїхав би на Google Drive у відкритому вигляді.';

/**
 * Hands the sealed file to the browser's own download — no blob in this page.
 *
 * The GET's own refusals (404 «вже завантажено», 403 under view-as) would land
 * in the browser's download bar, not on this card; right after a successful
 * POST neither can happen: the token is fresh, unused, and the POST itself
 * is refused under view-as, so no token exists there to fetch.
 */
function startBrowserDownload(url: string, fileName: string): void {
    const link = document.createElement('a');
    link.href = url;
    link.download = fileName;
    link.rel = 'noopener';
    document.body.appendChild(link);
    link.click();
    link.remove();
}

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

const WARNING_BOX = 'rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink';

/** «27.11 18:10» in Kyiv time. */
const dayTime = (iso: string): string => stamp(iso).replace(/\.\d{4} /, ' ');

/** «42,6 МБ», «812 КБ». */
const fileSize = (bytes: number): string =>
    bytes >= 1024 ** 2 ? `${megabytes(bytes)} МБ` : `${Math.max(1, Math.round(bytes / 1024))} КБ`;

/** The reason without a full stop of its own: the sentence adds one. */
const bare = (text: string): string => text.trim().replace(/\.+$/, '');

/**
 * «На сервері чекає завантаження: …» — one line per sealed copy Drive did not
 * take («И-13», P-170 D10). It waits in the server's spool and the minute job
 * sends it at its next step; the warning tone because nothing is lost yet.
 */
function KeptLine({ copy }: { copy: KeptBackup }) {
    const made = copy.made_at ? dayTime(copy.made_at) : '?';
    const reason = copy.reason ? ` Причина: ${bare(copy.reason)}.` : '';
    const next = copy.next_try_at ? ` Наступна спроба о ${time(copy.next_try_at)}.` : '';
    return (
        <p className={WARNING_BOX}>
            На сервері чекає завантаження: копія від {made} ({fileSize(copy.size_bytes)}).
            {reason}
            {next}
        </p>
    );
}

/**
 * «Google Диск: …» — whose credential the next upload uses (`gdrive_service.identity`).
 *
 * The two states in which no upload can succeed — no file at all, or the
 * account's file that does not parse — are drawn in the warning tone with
 * their repair; the two working ones are a plain muted line.
 */
function DriveLine({ drive }: { drive: DriveIdentity }) {
    if (drive.kind === 'oauth_token') {
        return (
            <p className="text-sm text-ink-muted">
                Google Диск: особистий токен (застарілий спосіб — див. И-7)
            </p>
        );
    }
    if (drive.kind === 'none') {
        return (
            <p className={WARNING_BOX}>
                Google Диск: облікових даних немає — копії на Диск не завантажаться, доки ключ не
                вставлено в секрет GDRIVE_SERVICE_ACCOUNT_JSON і не зроблено деплой.
            </p>
        );
    }
    if (!drive.email) {
        return (
            <p className={WARNING_BOX}>
                Google Диск: файл ключа сервісного акаунта не читається — вставте ключ у секрет
                GDRIVE_SERVICE_ACCOUNT_JSON заново і зробіть деплой.
            </p>
        );
    }
    const key = drive.key_id ? `, ключ …${drive.key_id}` : '';
    return (
        <p className="text-sm text-ink-muted">
            Google Диск: сервісний акаунт {drive.email}
            {key}
        </p>
    );
}

/**
 * The password vault's sealed copy («И-5a-fix-2»): the backend's own words in
 * the tone of its state. Before «Ш-15» there is no key and so no copy — the
 * warning tone with the step, not the danger tone of an outage; a missed night
 * is danger; a fresh copy is a plain muted line.
 */
function VaultCopyLine({ vaultCopy }: { vaultCopy: VaultCopyState }) {
    if (vaultCopy.state === 'not_configured') {
        return <p className={WARNING_BOX}>{vaultCopy.words}</p>;
    }
    if (vaultCopy.state === 'down') {
        return (
            <p className="rounded-lg border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-ink">
                Сховище паролів: {vaultCopy.words}
            </p>
        );
    }
    return <p className="text-sm text-ink-muted">Сховище паролів: {vaultCopy.words}</p>;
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

    // The download's refusal stays on the card until the next press: a toast
    // that fades would leave the button looking as if nothing happened.
    const [downloadError, setDownloadError] = useState<string | null>(null);

    const downloadMutation = useMutation({
        mutationFn: directorApi.sealBackupCopy,
        onMutate: () => setDownloadError(null),
        onSuccess: ({ token, file_name }) => {
            startBrowserDownload(directorApi.sealedBackupUrl(token), file_name);
        },
        onError: (err: Error) => setDownloadError(err.message || 'Копію не створено'),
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
    const keySet = data?.key_set ?? true;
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
                            Остання копія невідома: у Redis немає запису про жодну копію — так буває
                            після перезапуску сервера і до першої копії. Звіт про кожну копію за
                            розкладом ({timesText(data.schedule)}) приходить у Telegram.
                        </p>
                    )}

                    {(data.kept ?? []).map((copy) => (
                        <KeptLine key={copy.name} copy={copy} />
                    ))}

                    <DriveLine drive={data.drive} />
                    {data.vault_copy && <VaultCopyLine vaultCopy={data.vault_copy} />}

                    <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-start">
                        <div className="flex flex-col gap-1">
                            <Button
                                onClick={() => runMutation.mutate()}
                                isLoading={runMutation.isPending}
                                disabled={!keySet || running !== null}
                            >
                                Зробити копію зараз
                            </Button>
                            {keySet && (
                                <span className="text-xs text-ink-muted">
                                    {running
                                        ? 'Недоступно, поки створюється попередня копія'
                                        : 'Як уночі: Диск, перевірка відновлення, звіт у Telegram'}
                                </span>
                            )}
                        </div>
                        <div className="flex flex-col gap-1">
                            <Button
                                variant="outline"
                                onClick={() => downloadMutation.mutate()}
                                isLoading={downloadMutation.isPending}
                                disabled={!keySet}
                            >
                                Завантажити копію (.sql.enc)
                            </Button>
                            {keySet && (
                                <span className="text-xs text-ink-muted">
                                    {downloadMutation.isPending
                                        ? 'Створюється дамп і шифрується — файл почне завантажуватися сам'
                                        : 'Зашифрований файл на цей комп’ютер, Диск не потрібен'}
                                </span>
                            )}
                            {downloadError && (
                                <p role="alert" className="text-sm text-danger">
                                    {downloadError}
                                </p>
                            )}
                        </div>
                    </div>

                    {!keySet && (
                        <p className="rounded-lg border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-ink">
                            {NO_KEY_REFUSAL}
                        </p>
                    )}

                    <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-ink-muted">
                        <li>За розкладом — щодня о {timesText(data.schedule)}.</li>
                        <li>
                            На Диску зберігається {data.keep_days}{' '}
                            {plural(data.keep_days, 'день', 'дні', 'днів')}, не менше{' '}
                            {data.keep_minimum}{' '}
                            {plural(data.keep_minimum, 'копії', 'копій', 'копій')}.
                        </li>
                        <li>
                            Старіші копії переносяться в кошик Диску — Google видаляє їх звідти
                            через 30 днів.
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
