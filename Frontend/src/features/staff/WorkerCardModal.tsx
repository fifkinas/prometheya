import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive } from 'lucide-react';

import { AvatarPicker, Button, Input, Modal, Select, useConfirm, useToast } from '@/components/ui';
import {
    adminApi,
    type PhotoCrop,
    type StaffMember,
    type WorkerProfileUpdate,
} from '@/api/admin.api';
import { foremanApi } from '@/api/foreman.api';
import { postOptions, staffApi } from '@/api/staff.api';
import { workerPhotoSourceUrl, workerPhotoUrl } from '@/api/workerPhotos.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { getRoleLabel, normalizeRoleKey } from '@/lib/roles';
import {
    digitsOnly,
    emailError,
    firstError,
    fullNameError,
    normalizePhone,
    phoneError,
    uniqueCodeError,
} from '@/lib/validators';
import { hasStarted, todayLocalISO } from '@/lib/date';
import { employmentAfterPost, isTraineePost, traineePostHint } from '@/lib/employment';
import type { ArchiveChoice } from '@/lib/workerStatus';

import ArchiveWorkerDialog from './ArchiveWorkerDialog';
import { doorLine } from './doorLine';
import PostChangeRightsDialog from './PostChangeRightsDialog';
import { fetchRightsExceptions, rightsResetLine, type RightsException } from './rightsExceptions';

/**
 * «Картка працівника» — what the HR manager opens on a person.
 *
 * It grew out of the one-field «Змінити посаду» dialog in the HR calendar. The
 * owner, 21.08.2026: «hr мог смотреть изменять номера почту, уник код». The
 * post was the only thing she could reach, so a payroll number mistyped a
 * minute earlier had to go to the director to be corrected — and she is the
 * person who now enters everybody.
 *
 * Deliberately NOT the director's `WorkerDossierModal`. That one carries pay
 * rates, stealth, permission bundles and the delete button: a different screen
 * for a different job. This is the personnel file — who the person is and how
 * to reach them.
 *
 * Rendered conditionally by its callers, so opening a card mounts a fresh one.
 * The subject is snapshotted for the same reason the dossier snapshots it: the
 * roster behind this prop refetches every 120 s and on every mark any foreman
 * makes, and a half-typed number must not vanish under a background refetch.
 */
export default function WorkerCardModal({
    worker: liveWorker,
    onClose,
    highlightFields = [],
    canArchive = false,
    canReadRights = false,
}: {
    worker: StaffMember;
    onClose: () => void;
    /**
     * Field tags from «До заповнення» (`INCOMPLETE_FIELD_LABELS`), ringed in
     * warning so the person who clicked a row does not have to re-read it.
     *
     * A hint, never a rule: the card stays fully editable, and nothing here is
     * validated differently because a tag arrived. The blanks are gone when
     * the server says they are, not when this list empties.
     */
    highlightFields?: string[];
    /**
     * archive_workers — whether «Архівувати» is offered on this card.
     *
     * «This person has left» lands on the HR manager's desk first, and until
     * batch «Г5» she had to walk the card to the director: the only right
     * that reached the archive also deleted rows outright. Off by default —
     * the callers that open this card next to a full dossier keep the act
     * there.
     */
    canArchive?: boolean;
    /**
     * assign_roles — whether «Змінити посаду?» can name the exceptions a post
     * change would wipe («К-N6»). The list is read from the dossier's rights
     * payload, which is behind that right; without it the dialog still offers
     * both answers, only without the list. Off by default, like `canArchive`.
     */
    canReadRights?: boolean;
}) {
    const missing = (field: string) => highlightFields.includes(field);

    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [worker] = useState(liveWorker);
    const doorText = doorLine(liveWorker.door);
    const [specialization, setSpecialization] = useState(() =>
        normalizeRoleKey(worker.specialization),
    );
    const [fullName, setFullName] = useState(worker.full_name);
    const [uniqueCode, setUniqueCode] = useState(worker.unique_code);
    // `null` means «ще не чіпали»: the field shows whatever the contacts query
    // last answered. Seeding these from an effect instead would be a setState
    // inside an effect — a cascading render, and a half-typed number thrown
    // away the moment a refetch landed.
    const [phoneDraft, setPhoneDraft] = useState<string | null>(null);
    const [emailDraft, setEmailDraft] = useState<string | null>(null);
    const [startsOn, setStartsOn] = useState(worker.starts_on ?? '');
    const [employmentKind, setEmploymentKind] = useState<
        '' | 'official' | 'unofficial' | 'trainee'
    >(worker.employment_kind ?? '');
    // Whether «Оформлення» holds the trainee-post suggestion rather than an
    // answer somebody picked — see `employmentAfterPost`.
    const [employmentSuggested, setEmploymentSuggested] = useState(false);
    const [employedSince, setEmployedSince] = useState(worker.employed_since ?? '');
    const [error, setError] = useState<string | null>(null);
    // «К-N6»: the open «Змінити посаду?» question and the exceptions it names;
    // null while nothing is being asked.
    const [postChange, setPostChange] = useState<{
        exceptions: RightsException[] | null;
    } | null>(null);
    // Held locally, not read from the roster, for the same reason the rest of
    // this card is a snapshot: the roster refetches on its own schedule, and a
    // face that only appears two minutes after it was uploaded reads as an
    // upload that did not work. The invalidations below still fire, for every
    // other screen.
    const [photoVersion, setPhotoVersion] = useState<number | null>(worker.photo_version ?? null);
    /**
     * The window the photograph was cut at, once this session knows it.
     *
     * Undefined for a picture that was already there when the card opened —
     * the roster carries the version and nothing else, and the editor reads
     * the window off the source-frame route instead.
     */
    const [photoCrop, setPhotoCrop] = useState<PhotoCrop | undefined>(undefined);
    /** Set by an upload, cleared by «Так» — see AvatarPicker's `crop` prop. */
    const [cropUnchecked, setCropUnchecked] = useState(false);

    const { data: directory } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });
    // A post change here goes through the same ladder the dossier's does — this
    // card writes `specialization` and the server re-points the bundle behind
    // it — so the list is judged by the same shared rule. HR stands at rank 4
    // and «Довідник посад» has held «Директор» and «Керівник зміни» since
    // «Ж-1b»: without this she picks one, fills the card in, and is answered
    // 403 on the screen she spends her day on.
    const specOptions = postOptions(directory, 'assign');

    // The contacts are fetched when the card opens rather than read from the
    // roster: `/admin/leaderboard` is refetched every two minutes on every
    // management screen, and the server keeps personal contacts out of it.
    const { data: contacts, isLoading: contactsLoading } = useQuery({
        queryKey: staffKeys.workerContacts(worker.id),
        queryFn: () => adminApi.getWorkerContacts(worker.id),
        staleTime: 0,
        gcTime: 0,
    });

    const storedPhone = contacts?.phone ?? null;
    const storedEmail = contacts?.email ?? null;
    const phone = phoneDraft ?? storedPhone ?? '';
    const email = emailDraft ?? storedEmail ?? '';
    // Normalised on the way out, never while typing. `lib/validators.ts` — the
    // same rules the registration form, the dossier and the server apply.
    const nextPhone = normalizePhone(phone) || null;
    const nextEmail = email.trim().toLowerCase() || null;
    const nextName = fullName.trim().replace(/\s+/g, ' ');
    const nextCode = uniqueCode.trim();
    // An emptied date means «вже працює» — a real answer, and the only way to
    // cancel a start that was pushed in by mistake.
    const nextStart = startsOn || null;
    const nextEmployment = employmentKind || null;
    const nextSince = employedSince || null;

    /**
     * Does this viewer get the two office columns at all?
     *
     * `/admin/leaderboard` emits both of them together, or neither: they ride
     * on `export_salary`, and a foreman's roster simply has no such keys. So
     * `undefined` is «not yours to see» and `null` is «nobody has said yet» —
     * two different answers that would collapse into one if this were written
     * as a truthiness check.
     */
    const officeFields = worker.employed_since !== undefined;

    // The shared trainee-post suggestion (owner, 11.09.2026), applied when a
    // post is PICKED and never on open: a card opened from «До заповнення»
    // must not come up with a change in it that nobody made.
    const pickPost = (post: string) => {
        setSpecialization(post);
        if (!officeFields) return;
        const next = employmentAfterPost(
            isTraineePost(directory?.posts, post),
            employmentKind || null,
            employmentSuggested,
        );
        setEmploymentKind(next.kind ?? '');
        setEmploymentSuggested(next.suggested);
    };
    const employmentHint = traineePostHint(
        isTraineePost(directory?.posts, specialization),
        employmentKind || null,
        employmentSuggested,
    );

    // An emptied number field is not «прибрати номер» — there is no such state,
    // every person has one — so it simply means "unchanged".
    // Same shape as the number below: an emptied name is not «стерти ім'я»,
    // there is no such state, so it simply means unchanged.
    const nameChanged = nextName !== '' && nextName !== worker.full_name;
    const codeChanged = nextCode !== '' && nextCode !== worker.unique_code;
    // Only what is actually being changed is checked. This card is opened from
    // the «До заповнення» worklist precisely BECAUSE a field is missing, and a
    // save that fills in the phone must not be blocked by a name somebody
    // entered as one word three years ago.
    const nameProblem = nameChanged ? fullNameError(nextName) : null;
    const codeProblem = codeChanged ? uniqueCodeError(nextCode) : null;
    const phoneProblem = phoneError(phone);
    const emailProblem = emailError(email);
    const problem = firstError(nameProblem, codeProblem, phoneProblem, emailProblem);
    const contactsChanged =
        !contactsLoading && (nextPhone !== storedPhone || nextEmail !== storedEmail);
    const startChanged = nextStart !== (worker.starts_on ?? null);
    const employmentChanged = officeFields && nextEmployment !== (worker.employment_kind ?? null);
    const sinceChanged = officeFields && nextSince !== (worker.employed_since ?? null);
    const changed =
        specialization !== normalizeRoleKey(worker.specialization) ||
        nameChanged ||
        codeChanged ||
        startChanged ||
        employmentChanged ||
        sinceChanged ||
        contactsChanged;

    /** Every screen that draws this face, after it changes. */
    const refreshFaces = () => {
        void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
    };

    const photoUpload = useMutation({
        mutationFn: (file: File) => adminApi.uploadWorkerPhoto(worker.id, file),
        onSuccess: (result) => {
            setPhotoVersion(result.version);
            setPhotoCrop(result.crop);
            setCropUnchecked(true);
            setError(null);
            refreshFaces();
            toast.success(
                result.bg_removed ? 'Фото оновлено' : 'Фото збережено, але фон прибрати не вдалося',
            );
        },
        onError: (e: Error) => setError(e.message),
    });

    const photoRecrop = useMutation({
        mutationFn: (box: PhotoCrop) => adminApi.recropWorkerPhoto(worker.id, box),
        onSuccess: (result) => {
            setPhotoVersion(result.version);
            setPhotoCrop(result.crop);
            // Answered by doing something about it.
            setCropUnchecked(false);
            setError(null);
            refreshFaces();
            toast.success('Кадр збережено');
        },
        onError: (e: Error) => setError(e.message),
    });

    const photoRemoval = useMutation({
        mutationFn: () => adminApi.deleteWorkerPhoto(worker.id),
        onSuccess: () => {
            setPhotoVersion(null);
            setPhotoCrop(undefined);
            setCropUnchecked(false);
            setError(null);
            refreshFaces();
            toast.success('Фото видалено');
        },
        onError: (e: Error) => setError(e.message),
    });

    const removePhoto = async () => {
        const ok = await confirm({
            title: 'Видалити фото?',
            message: `Замість обличчя ${worker.full_name} скрізь будуть ініціали. Можна завантажити нове будь-коли.`,
            confirmLabel: 'Так, видалити',
            danger: true,
        });
        if (ok) photoRemoval.mutate();
    };

    // The same route, the same dialog and the same words as the dossier's
    // «Архівувати» — two doors, one act («Ш-3»: the only way off the roster).
    // Everything that draws this person refetches: the director prefix also
    // covers the «Архів» list the row lands in.
    const [archiveAsked, setArchiveAsked] = useState(false);
    const archiveMut = useMutation({
        mutationFn: (reason: ArchiveChoice) => foremanApi.archiveWorker(worker.id, reason),
        onSuccess: (res, reason) => {
            setArchiveAsked(false);
            toast.success(
                reason === 'duplicate'
                    ? `${res.data.full_name} — в архіві як дубль реєстрації. Номер ${res.data.unique_code} лишається за карткою.`
                    : `${res.data.full_name} — в архіві. Номер ${res.data.unique_code} лишається за ним.`,
                6000,
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            onClose();
        },
        onError: (e: Error) => {
            setArchiveAsked(false);
            setError(e.message || 'Помилка сервера');
        },
    });

    const save = useMutation({
        // `keepOverrides` is the answer to «Змінити посаду?» («К-N6»), false
        // on every save that leaves the post alone.
        mutationFn: (keepOverrides: boolean) => {
            const payload: WorkerProfileUpdate = {
                specialization,
                // Only as true: an absent key is the default answer, the wipe.
                ...(keepOverrides && { keep_overrides: true }),
                // Spread, not `field: undefined` — the tsconfig sets
                // exactOptionalPropertyTypes, and the server tells an absent
                // key («не чіпати») from one sent as null («стерти контакт») by
                // reading pydantic's model_fields_set.
                ...(nameChanged && { full_name: nextName }),
                ...(codeChanged && { unique_code: nextCode }),
                ...(nextPhone !== storedPhone && { phone: nextPhone }),
                ...(nextEmail !== storedEmail && { email: nextEmail }),
                ...(startChanged && { starts_on: nextStart }),
                ...(employmentChanged && { employment_kind: nextEmployment }),
                ...(sinceChanged && { employed_since: nextSince }),
            };
            return adminApi.updateWorkerProfile(worker.id, payload);
        },
        onSuccess: (res) => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerContacts(worker.id) });
            // The two HR worklists are computed from exactly what this card
            // just wrote, and both are opened FROM the list: filling the last
            // blank, or re-filing a paper trainee, has to take the row away
            // rather than leave it there until the tab is visited again.
            void queryClient.invalidateQueries({ queryKey: staffKeys.incompleteWorkers() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.finishedTrainees() });
            toast.success('Картку збережено');
            // A post change applies the new post's base server-side, the
            // overlay wiped or kept as «Змінити посаду?» was answered before
            // the save (see submit); here we only say what the server did.
            const reset = res.data?.rights_reset;
            if (reset) {
                toast.success(rightsResetLine(reset), 8000);
                void queryClient.invalidateQueries({
                    queryKey: staffKeys.workerRights(worker.id),
                });
            }
            onClose();
        },
        onError: (e: Error) => setError(e.message || "Помилка з'єднання з сервером"),
    });

    // The post carries the base rights (D1), so changing it is a rights
    // event: the server applies the new post's base and ends the person's
    // sessions. Asked before the save — after it there is nothing to decline.
    // Since «К-N6» the question names every exception and offers to keep
    // them (`PostChangeRightsDialog`).
    const submit = async () => {
        if (specialization !== normalizeRoleKey(worker.specialization)) {
            setPostChange({
                exceptions: canReadRights
                    ? await fetchRightsExceptions(queryClient, worker.id)
                    : null,
            });
            return;
        }
        save.mutate(false);
    };

    const answerPostChange = (keepOverrides: boolean) => {
        setPostChange(null);
        save.mutate(keepOverrides);
    };

    return (
        <Modal
            isOpen
            onClose={onClose}
            title="Картка працівника"
            size="sm"
            footer={
                <>
                    <Button
                        variant="success"
                        size="lg"
                        className="flex-[2]"
                        onClick={() => void submit()}
                        isLoading={save.isPending}
                        disabled={!changed || Boolean(problem) || archiveMut.isPending}
                    >
                        Зберегти
                    </Button>
                    {canArchive && (
                        <Button
                            variant="secondary"
                            size="lg"
                            className="flex-1"
                            onClick={() => setArchiveAsked(true)}
                            isLoading={archiveMut.isPending}
                            disabled={save.isPending}
                        >
                            <Archive size={16} aria-hidden="true" />
                            Архівувати
                        </Button>
                    )}
                </>
            }
        >
            <div className="flex flex-col gap-4">
                {archiveAsked && (
                    <ArchiveWorkerDialog
                        fullName={worker.full_name}
                        message={
                            `Зникне з явки, з ростера і з дошки в цеху. Табельний номер ` +
                            `${worker.unique_code} лишається закріпленим за карткою назавжди — ` +
                            'нікому іншому його видати не можна. Явка, виробіток і журнал друку ' +
                            'залишаються у звітах і у зарплаті. Повернути можна у «Штат» → «Архів».'
                        }
                        isPending={archiveMut.isPending}
                        onConfirm={(reason) => archiveMut.mutate(reason)}
                        onCancel={() => setArchiveAsked(false)}
                    />
                )}
                {postChange && (
                    <PostChangeRightsDialog
                        fullName={worker.full_name}
                        fromLabel={getRoleLabel(worker.specialization) || 'Без посади'}
                        toLabel={getRoleLabel(specialization) || 'Без посади'}
                        // This card is never the viewer's own: HR edits people
                        // from the calendar and «До заповнення», and her own
                        // record is opened from the cabinet.
                        isSelf={false}
                        exceptions={postChange.exceptions}
                        onApply={() => answerPostChange(false)}
                        onKeep={() => answerPostChange(true)}
                        onCancel={() => setPostChange(null)}
                    />
                )}
                <AvatarPicker
                    name={worker.full_name}
                    src={workerPhotoUrl(worker.id, 'full', photoVersion)}
                    // 64px is a marker beside a name, not a face you can be
                    // sure of. Nothing here wraps the picture in a button, so
                    // tapping it opens the picture.
                    fullSrc={workerPhotoUrl(worker.id, 'full', photoVersion)}
                    size="lg"
                    isBusy={photoUpload.isPending || photoRemoval.isPending}
                    onPick={(file) => photoUpload.mutate(file)}
                    {...(photoVersion !== null ? { onRemove: () => void removePhoto() } : {})}
                    awaitingCropCheck={cropUnchecked}
                    onAcceptCrop={() => setCropUnchecked(false)}
                    crop={
                        photoVersion === null
                            ? undefined
                            : {
                                  sourceUrl: workerPhotoSourceUrl(worker.id, photoVersion),
                                  current: photoCrop,
                                  isSaving: photoRecrop.isPending,
                                  onSave: (box: PhotoCrop) => photoRecrop.mutate(box),
                              }
                    }
                    hint={
                        missing('photo')
                            ? 'Фото ще немає — додайте, і людину впізнають у списках'
                            : 'Фон і кадр система підбирає сама'
                    }
                />

                <p className="m-0 text-sm text-ink-muted">
                    <b className="text-ink">{worker.full_name}</b> · зараз:{' '}
                    <b className="text-ink">{getRoleLabel(worker.specialization)}</b>
                </p>
                {/* «Прохід» («ХК-3»): from the live roster row, not the
                    snapshot — nothing here edits it, and a run that finishes
                    while the card is open should show. */}
                {doorText && (
                    <p
                        className={`m-0 text-sm ${
                            liveWorker.door?.status === 'failed' ? 'text-danger' : 'text-ink-muted'
                        }`}
                    >
                        {doorText}
                    </p>
                )}

                {/* Editable since 27.08.2026: the «До заповнення» worklist
                    names «ПІБ повністю» as something to go and fix, and until
                    now there was nowhere to fix it. The line above still shows the
                    STORED name, so a mistyped correction is visibly a
                    correction and not the person quietly becoming somebody
                    else. */}
                <Input
                    label="Прізвище та ім’я"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    error={nameProblem || undefined}
                    highlight={missing('full_name')}
                    hint="Щонайменше два слова — так це друкується в табелі"
                    autoComplete="off"
                />

                {error && (
                    <div
                        role="alert"
                        className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                    >
                        {error}
                    </div>
                )}

                {/* No empty option on purpose. The endpoint writes the post
                    unconditionally, so an empty value CLEARS it — «без посади»
                    is a state to reach deliberately from the full dossier, not
                    by mis-picking a dropdown. */}
                <Select
                    label="Посада"
                    placeholder="Оберіть посаду"
                    value={specialization}
                    onChange={(e) => pickPost(e.target.value)}
                    options={specOptions}
                />

                <Input
                    label="Табельний номер"
                    inputMode="numeric"
                    highlight={missing('unique_code')}
                    value={uniqueCode}
                    error={codeProblem || undefined}
                    onChange={(e) => setUniqueCode(digitsOnly(e.target.value))}
                    hint="Лише цифри. Номер лишається закріпленим за людиною назавжди"
                    autoComplete="off"
                />

                {officeFields && (
                    <Select
                        label="Оформлення"
                        placeholder="Не вказано"
                        highlight={missing('employment_kind')}
                        value={employmentKind}
                        onChange={(e) => {
                            setEmploymentKind(
                                e.target.value as '' | 'official' | 'unofficial' | 'trainee',
                            );
                            setEmploymentSuggested(false);
                        }}
                        options={[
                            { value: 'official', label: 'Офіційно' },
                            { value: 'unofficial', label: 'Неофіційно' },
                            { value: 'trainee', label: 'Стажер' },
                        ]}
                        hint={employmentHint ?? 'Показується в HR-календарі відтінком картки'}
                    />
                )}

                {officeFields && (
                    <Input
                        label="Працює з"
                        type="date"
                        highlight={missing('employed_since')}
                        // No future: «Працює з» is the first day already worked,
                        // and a first day still to come is «Дата виходу» below.
                        max={todayLocalISO()}
                        value={employedSince}
                        onChange={(e) => setEmployedSince(e.target.value)}
                        hint="Перший робочий день. Заповнено з першої відмітки явки, якщо вона є"
                    />
                )}

                {/* Only for somebody who has not started yet. For everybody
                    else the field was a date picker offering to postpone a
                    person who has worked here for two years — and setting it
                    would put them straight into the archive until that day
                    (owner, 27.08.2026). A start that was entered by mistake is
                    still cancellable: the field is here while it is set. */}
                {!hasStarted(worker.starts_on, todayLocalISO()) && (
                    <Input
                        label="Дата виходу"
                        type="date"
                        min={todayLocalISO()}
                        value={startsOn}
                        onChange={(e) => setStartsOn(e.target.value)}
                        hint="Людина в архіві до цього дня. Порожньо — вивести на роботу зараз"
                    />
                )}

                <Input
                    label="Телефон"
                    type="tel"
                    highlight={missing('phone')}
                    inputMode="tel"
                    placeholder={contactsLoading ? 'Завантаження…' : '+380…'}
                    value={phone}
                    error={phoneProblem || undefined}
                    onChange={(e) => setPhoneDraft(e.target.value)}
                    disabled={contactsLoading}
                    autoComplete="off"
                />

                <Input
                    label="Пошта"
                    type="email"
                    placeholder={contactsLoading ? 'Завантаження…' : 'ivan@example.com'}
                    value={email}
                    error={emailProblem || undefined}
                    onChange={(e) => setEmailDraft(e.target.value)}
                    disabled={contactsLoading}
                    autoComplete="off"
                />

                <p className="m-0 text-xs text-ink-subtle">
                    Порожні телефон і пошта — теж відповідь: контакти потрібні лише для входу з
                    власного телефона. Ставки й доступи лишаються як були.
                </p>
            </div>
        </Modal>
    );
}
