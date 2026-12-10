import { useQuery } from '@tanstack/react-query';

import { accessesApi } from '@/api/accesses.api';
import { adminApi } from '@/api/admin.api';
import { accessKeys, directorKeys } from '@/api/queryKeys';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Badge, EmptyState, Modal, Skeleton } from '@/components/ui';
import { employmentLabel } from '@/lib/employment';
import { systemRoleLabel } from '@/lib/roles';
import OffboardingSteps from '@/features/staff/OffboardingSteps';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { statusOf, WORKER_STATUS_LABELS, WORKER_STATUS_TONE } from '@/lib/workerStatus';

interface ArchivedWorkerCardProps {
    workerId: number;
    /** Known from the row, so the modal has a title before the fetch lands. */
    name: string;
    onClose: () => void;
}

/** «14.03.2026», or '' for a date the server did not send. */
function formatDay(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

function formatStamp(iso: string): string {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    });
}

/** One labelled fact. An empty value says so rather than leaving a gap. */
function Field({ label, value }: { label: string; value: string }) {
    return (
        <div className="min-w-0">
            <dt className="text-xs text-ink-subtle">{label}</dt>
            <dd className="m-0 truncate text-sm font-semibold text-ink">
                {value || <span className="font-normal text-ink-muted">не вказано</span>}
            </dd>
        </div>
    );
}

/**
 * Everything the plant still holds on somebody it has parted with.
 *
 * The owner, 28.08.2026: an archived person could be listed but not opened, so
 * the archive was the one screen where a name led nowhere. This is the card it
 * leads to — and it is read-only on purpose, not merely for want of time.
 * Every edit on a live person's dossier is refused for an archived one
 * (`assert_can_manage` passes, but the routes behind those controls all filter
 * `archived_at`), so drawing the controls would be offering buttons that
 * cannot work. «Повернути у штат» stays on the row behind this modal, which is
 * the one action an archived person does have.
 */
export default function ArchivedWorkerCard({ workerId, name, onClose }: ArchivedWorkerCardProps) {
    const { data, isLoading, isError, error } = useQuery({
        queryKey: directorKeys.archivedCard(workerId),
        queryFn: () => adminApi.getArchivedCard(workerId),
    });
    // The card carries the stored code, so a post the director typed reads as
    // its Ukrainian name rather than as `motalnyk`. One gap stays, knowingly:
    // /admin/specializations lists the ASSIGNABLE posts, so somebody archived
    // while holding a post that has since been retired falls back to the
    // shipped map. The retired rows are behind MANAGE_POSTS — a rarer right
    // than this screen's — and a second query for that case would 403 for most
    // of the people who open this card.
    const specLabel = useSpecLabels();
    // Read before the fetch lands too, and safely: `statusOf` answers «Працює»
    // for an absent stamp, and the badge below is drawn only inside the `data`
    // branch, where the stamp is always there. The rule is the server's own
    // («К-N16») — this card must not invent a word the list behind it lacks.
    const status = statusOf(data?.archived_at, data?.archive_reason);
    // «И-5b»: the person's checklist — whole for `manage_accesses`, only the
    // reader's own steps for anybody else, an empty list (nothing drawn) when
    // the reader has no part in it. Never a 403, so it is asked for everyone.
    const offboarding = useQuery({
        queryKey: accessKeys.worker(workerId),
        queryFn: () => accessesApi.getWorkerChecklists(workerId),
    });

    return (
        <Modal isOpen onClose={onClose} title={data?.full_name ?? name} size="md">
            {isLoading && <Skeleton lines={6} />}

            {isError && (
                <EmptyState
                    title="Картку не вдалося відкрити"
                    description={error.message || 'Немає зв’язку із сервером.'}
                />
            )}

            {data && (
                <div className="flex flex-col gap-5">
                    <div className="flex items-center gap-4">
                        <Avatar
                            name={data.full_name}
                            size="lg"
                            src={workerPhotoUrl(data.id, 'full', data.photo_version)}
                            fullSrc={workerPhotoUrl(data.id, 'full', data.photo_version)}
                        />
                        <div className="min-w-0">
                            <p className="m-0 truncate text-sm text-ink-muted">
                                № {data.unique_code} · {specLabel(data.specialization)}
                            </p>
                            {/* The named bundle, when there is one to name.
                                A post-bundle wearer gets nothing here: the
                                line above already says «Паяльщик», and this
                                one would have repeated it — or, before the
                                label repair, printed `post_1`. */}
                            {systemRoleLabel(data.system_role) && (
                                <p className="m-0 mt-1 truncate text-sm text-ink-muted">
                                    {systemRoleLabel(data.system_role)}
                                </p>
                            )}
                            {/* WHY they are in the archive, not merely that
                                they are: the row this card was opened from
                                already said «в архіві», and repeating it here
                                used the one line on the card that could answer
                                the next question instead. */}
                            <Badge tone={WORKER_STATUS_TONE[status]} size="sm" className="mt-2">
                                {WORKER_STATUS_LABELS[status]}
                            </Badge>
                        </div>
                    </div>

                    <dl className="m-0 grid grid-cols-1 gap-4 sm:grid-cols-2">
                        <Field label="Телефон" value={data.phone ?? ''} />
                        <Field label="Пошта" value={data.email ?? ''} />
                        {/* Absent, not empty, below `export_salary`: «не вказано»
                            would tell that viewer something untrue. */}
                        {data.employment_kind !== undefined && (
                            <Field
                                label="Працевлаштування"
                                value={
                                    data.employment_kind
                                        ? employmentLabel(data.employment_kind)
                                        : ''
                                }
                            />
                        )}
                        {data.employed_since !== undefined && (
                            <Field
                                label="Перший робочий день"
                                value={formatDay(data.employed_since)}
                            />
                        )}
                    </dl>

                    {/* The number is the reason this list exists at all: the
                        refusal a director meets when reusing it names this
                        person, and this is where they come to read why.

                        Two endings, two sentences («К-N16b»): the card of
                        somebody who did not pass a trial says so and never
                        says «в архіві» — the owner, 12.09.2026, asked that the
                        word not be written about them anywhere. The badge
                        above is the one place the wording still stands, and it
                        stands because it names the ending rather than a list. */}
                    <p className="m-0 rounded-lg border border-line bg-surface-raised px-4 py-3 text-sm text-ink-muted">
                        {status === 'internship_failed' ? (
                            <>
                                Стажування не пройдено {formatStamp(data.archived_at)}
                                {data.archived_by ? ` · ${data.archived_by}` : ''}. Табельний номер{' '}
                                {data.unique_code} закріплений за цією людиною назавжди — новачку
                                його видати не можна.
                            </>
                        ) : (
                            <>
                                В архіві з {formatStamp(data.archived_at)}
                                {data.archived_by ? ` · ${data.archived_by}` : ''}. Табельний номер{' '}
                                {data.unique_code} закріплений за цією людиною назавжди — новачку
                                його видати не можна.
                            </>
                        )}
                    </p>

                    {offboarding.data && offboarding.data.length > 0 && (
                        <section
                            aria-labelledby="archived-offboarding"
                            className="flex flex-col gap-2"
                        >
                            <h4
                                id="archived-offboarding"
                                className="m-0 text-sm font-semibold text-ink"
                            >
                                Офбординг: що закрити після людини
                            </h4>
                            <OffboardingSteps checklists={offboarding.data} showPerson={false} />
                        </section>
                    )}
                </div>
            )}
        </Modal>
    );
}
