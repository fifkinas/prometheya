import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Crop as CropIcon } from 'lucide-react';

import {
    Avatar,
    AvatarPicker,
    Badge,
    Button,
    Card,
    DateField,
    Input,
    PhotoCropEditor,
    Select,
    Spinner,
    useToast,
} from '@/components/ui';
import { workerPhotoSourceUrl, workerPhotoUrl } from '@/api/workerPhotos.api';
import { ApiError } from '@/api/client';
import { adminApi, type PhotoCrop } from '@/api/admin.api';
import {
    postOptions,
    similarFromRefusal,
    staffApi,
    type CreatedWorker,
    type SimilarPerson,
} from '@/api/staff.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { useIdleValue } from '@/hooks/useIdleValue';
import SimilarPeopleNotice from '@/features/staff/SimilarPeopleNotice';
import { useSimilarPeople } from '@/features/staff/useSimilarPeople';
import { todayLocalISO } from '@/lib/date';
import {
    EMPLOYMENT_SINCE_AHEAD,
    EMPLOYMENT_SINCE_HINTS,
    EMPLOYMENT_SINCE_LABELS,
    employmentAfterPost,
    isTraineePost,
    traineePostHint,
    withFloorLine,
    type EmploymentKind,
} from '@/lib/employment';
import {
    digitsOnly,
    emailError,
    firstError,
    fullNameError,
    normalizePhone,
    phoneError,
    uniqueCodeError,
} from '@/lib/validators';

/** The form's own card on a page; on the sheet, the sheet is the frame. */
function FormFrame({ inSheet, children }: { inSheet: boolean; children: ReactNode }) {
    return inSheet ? (
        <div className="min-w-0">{children}</div>
    ) : (
        <Card padding="lg">{children}</Card>
    );
}

/**
 * Add a person to the staff list without the tablet QR flow.
 *
 * The QR path needs the new hire's own phone, a free tablet and a two-minute
 * window — three things a foreman rarely has at once, and two foremen working
 * the same tablet knocked each other's sessions out. This panel just posts the
 * name and the post, and shows back the payroll number that was assigned.
 */
interface RegisterWorkerPanelProps {
    /**
     * May this viewer say how the person is employed?
     *
     * Gated on `export_salary`, the same office-versus-shop-floor line the two
     * new columns ride on everywhere else. The form is mounted on the foreman's
     * tablet as well as in the office, and «офіційно чи ні» is not a foreman's
     * question — he adds the person, and they land in HR's «До заповнення» with
     * the answer missing, which is exactly what that tab is for.
     */
    canSetEmployment?: boolean;
    /**
     * Drawn inside the sheet «Новий працівник» opens from the people list
     * («Р-27d» 3d-1, R5): the sheet's own title names the form, so the card's
     * frame and heading go and the form sits on the sheet directly.
     */
    inSheet?: boolean;
    /**
     * archive_workers — an archived card under «Схожі люди вже є в системі»
     * offers «Відновити з архіву» rather than a second card («ДЛ-1a»).
     */
    canRestore?: boolean;
    /**
     * Open a similar card where this screen opens people (the panel's drawer
     * or person page). Without it the row links to the person page.
     */
    onOpenPerson?: ((workerId: number) => void) | undefined;
    /**
     * «Ж-11b»: the earliest day this session may date «Оформлення» to, as
     * check-session's `guards.employment.earliest_since` names it: the date
     * field's `min` and the line under it. Null at full authority (no floor)
     * and from an older server; the server refuses an earlier day either way.
     */
    earliestKindSince?: string | null | undefined;
}

/** Said beside the tick when the button is pressed with similar cards still standing. */
const TICK_FIRST = 'Перевірте схожі картки вище: якщо це інша людина, поставте позначку';

export default function RegisterWorkerPanel({
    canSetEmployment = false,
    inSheet = false,
    canRestore = false,
    onOpenPerson,
    earliestKindSince = null,
}: RegisterWorkerPanelProps = {}) {
    const toast = useToast();
    const queryClient = useQueryClient();

    const [fullName, setFullName] = useState('');
    /**
     * The name the preview circle is drawn from — the typed one, once it has
     * been still for a moment.
     *
     * The circle takes both its letters and its colour from the name, so
     * «Петренко Іван» repainted it on every keystroke: «П», then «Пе», each in
     * whatever tint that string happened to hash to, a few centimetres from
     * the field being typed in (owner, 28.08.2026). 1.2 s is a pause, not a
     * gap between letters — long enough that nobody typing normally ever sees
     * an intermediate state, short enough that the circle is already right
     * when the eye moves down to it.
     */
    const idleName = useIdleValue(fullName.trim(), 1200);
    // An empty field is not «still typing». The form clears itself in one go
    // after a successful save, and waiting out the pause there would leave the
    // person who has just been added lettered onto a blank form.
    const previewName = fullName.trim() ? idleName : '';
    const [specialization, setSpecialization] = useState('');
    const [uniqueCode, setUniqueCode] = useState('');
    const [phone, setPhone] = useState('');
    const [email, setEmail] = useState('');
    const [phoneError_, setPhoneError] = useState<string | null>(null);
    const [emailError_, setEmailError] = useState<string | null>(null);
    const [showContacts, setShowContacts] = useState(false);
    // Empty means «вже працює», and that is the default on purpose: a foreman
    // adding somebody to today's crew is adding somebody standing in front of
    // him. The field is for HR, who does the hiring days ahead.
    const [startsOn, setStartsOn] = useState('');
    // Required when the field is shown at all: the whole point of asking is
    // that «не знаю» is the state HR is trying to get out of.
    const [employmentKind, setEmploymentKind] = useState<
        '' | 'official' | 'unofficial' | 'trainee'
    >('');
    // Whether «Оформлення» holds the trainee-post suggestion rather than an
    // answer somebody picked — see `employmentAfterPost`.
    const [employmentSuggested, setEmploymentSuggested] = useState(false);
    // «Ж-11» (P-233 D4): the day the kind counts from. Null is untouched: the
    // field shows today and nothing is sent, so the server keeps its own rule
    // («Дата виходу» or today). Sent only when somebody typed a date.
    const [kindSince, setKindSince] = useState<string | null>(null);
    // A first day ahead is the kind's day as well, so the field is not drawn.
    const startsAhead = Boolean(startsOn) && startsOn > todayLocalISO();

    // Errors are per-field so the message sits under the input it belongs to.
    // A single shared string put one field's problem under another's input.
    //
    // There is no post error any more: a person may be added on a name alone
    // (owner, 21.08.2026), so «без посади» is an answer, not a mistake.
    const [nameError, setNameError] = useState<string | null>(null);
    const [codeError, setCodeError] = useState<string | null>(null);
    const [employmentError, setEmploymentError] = useState<string | null>(null);
    const [kindSinceError, setKindSinceError] = useState<string | null>(null);

    /**
     * «ДЛ-1a» (P-159 D3): the similar cards are a state on the form, said
     * before the button. The live read answers while the name is typed; a
     * 409 that arrives anyway (the read had not answered yet, or somebody
     * registered the person a second ago) draws its own `matches` into the
     * same block. Both belong to one name, so editing the name drops the
     * refusal's list and the tick with it.
     */
    const similar = useSimilarPeople(fullName);
    const [refusalMatches, setRefusalMatches] = useState<SimilarPerson[] | null>(null);
    const [acknowledged, setAcknowledged] = useState(false);
    const [tickError, setTickError] = useState<string | null>(null);
    const similarShown = refusalMatches !== null || similar?.any === true;
    const similarMatches = similar?.any ? similar.matches : (refusalMatches ?? []);

    // Everyone added in this sitting. A foreman onboarding a new crew needs to
    // write these numbers down, and a toast disappears too fast for that.
    const [justAdded, setJustAdded] = useState<CreatedWorker[]>([]);

    /**
     * What happened to each new person's photograph, kept per id.
     *
     * A failed upload used to be an eight-second toast, and eight seconds is
     * how long it took HR to type the next name. The person was in the system,
     * the face was not, and nothing on the screen said so afterwards — twenty
     * of them were found and re-uploaded by hand the following afternoon
     * (prod journal, 26.08.2026 14:24–14:29). It is a state on the card now,
     * and it stays there with the button that fixes it.
     */
    const [photoState, setPhotoState] = useState<
        Record<
            number,
            | { status: 'saving' }
            // `crop` null: somebody changed the picture since, and this row
            // cannot say what the new one is («Ж-16d»). Its card can.
            | { status: 'saved'; version: number; crop: PhotoCrop | null }
            | { status: 'failed'; error: string; file: File }
        >
    >({});

    /** Whose picture is open in the crop editor, when one is. */
    const [cropping, setCropping] = useState<CreatedWorker | null>(null);

    // The photograph waits here until the person exists. It cannot ride along
    // in the create request: a similar card is answered with 409 and the form
    // resends the whole payload once «Це інша людина» is ticked, which would
    // push the file over factory Wi-Fi twice.
    const [photo, setPhoto] = useState<File | null>(null);
    const [photoPreview, setPhotoPreview] = useState<string | null>(null);
    // Written from the handler and the unmount cleanup, never during a render
    // — the same shape `useLabelPreview` uses for the same reason.
    const previewUrlRef = useRef<string | null>(null);

    /**
     * Take a file (or drop the one that was there), and keep the preview URL
     * in step.
     *
     * An object URL lives as long as the document unless it is revoked, and
     * this screen stays open all morning while HR enters a dozen people. Doing
     * it here rather than in an effect keeps the creation and the revocation
     * one line apart, and keeps React from re-rendering to learn about it.
     */
    const choosePhoto = (file: File | null) => {
        if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current);
        previewUrlRef.current = file ? URL.createObjectURL(file) : null;
        setPhoto(file);
        setPhotoPreview(previewUrlRef.current);
    };

    useEffect(
        () => () => {
            if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current);
            previewUrlRef.current = null;
        },
        [],
    );

    /**
     * A new hire shows up in three places: the foreman's crew list (so the
     * attendance tab picks them up without a reload), the shared roster, and
     * every director screen — the HR calendar among them.
     */
    const refetchEverywhere = () => {
        void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
        void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        void queryClient.invalidateQueries({ queryKey: directorKeys.all });
    };

    /**
     * The photograph, sent once the person has an id, and awaited before
     * anything is told to refetch.
     *
     * The ordering is the whole point. This used to fire the upload and
     * invalidate the roster in the same breath, so the refetch asked the
     * server for the new person while their photograph was still on its way
     * up — and got back the row as it stood a moment earlier, with no
     * `photo_version` on it. That answer is what every screen then drew: a set
     * of initials for somebody HR had just photographed, and no sign anywhere
     * that a photograph had been sent at all (owner, 27.08.2026).
     *
     * Its failure is still not the create's failure (invariant 29): the worker
     * IS in the system, and saying otherwise would send HR to add them a
     * second time. What changed is where the failure is said — on the person's
     * own row in «Додані щойно», next to the button that retries it.
     */
    const sendPhoto = async (id: number, file: File) => {
        setPhotoState((prev) => ({ ...prev, [id]: { status: 'saving' } }));
        try {
            const result = await adminApi.uploadWorkerPhoto(id, file);
            setPhotoState((prev) => ({
                ...prev,
                // The crop rides along so «Кадрування» opens on the window the
                // server actually cut, not on the middle of the frame.
                [id]: { status: 'saved', version: result.version, crop: result.crop },
            }));
            if (!result.bg_removed) {
                // Not an error. The owner: a photo the model could not read is
                // kept as it came in, background and all.
                toast.info('Фото збережено, але фон прибрати не вдалося', 5000);
            }
        } catch (err) {
            setPhotoState((prev) => ({
                ...prev,
                [id]: {
                    status: 'failed',
                    error: err instanceof Error ? err.message : "Помилка з'єднання",
                    // Kept so «Повторити» has something to send. The file the
                    // form held was cleared the moment the person was created.
                    file,
                },
            }));
        }
        refetchEverywhere();
    };

    // The same act as the card's «Кадрування», an hour earlier: the server
    // centres the face on its own reading of the silhouette, and this list is
    // where HR is already looking at the result. The editor closes once the
    // server took the crop, and prints a refusal itself; the row keeps showing
    // the old frame until then, which is the truth.
    const recrop = useMutation({
        mutationFn: ({ id, box, version }: { id: number; box: PhotoCrop; version: number }) =>
            adminApi.recropWorkerPhoto(id, box, version),
        onSuccess: (result, { id }) => {
            setPhotoState((prev) => ({
                ...prev,
                [id]: { status: 'saved', version: result.version, crop: result.crop },
            }));
            refetchEverywhere();
            toast.success('Кадр збережено');
        },
        // Another photograph may be on the card by now («Ж-16d»).
        onError: refetchEverywhere,
    });

    const { data: directory, isLoading: specsLoading } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });
    // 'register', not 'assign': the door is narrower here than on a card that
    // already exists. `assert_registrable_bundle` refuses a bundle equal to the
    // registrar's own from everybody, the director included, so «Директор» is
    // greyed for every reader of this form — a new account is created below
    // whoever creates it and promoted afterwards, where the journal records it.
    const specOptions = postOptions(directory, 'register');

    // The shared trainee-post suggestion (owner, 11.09.2026). Nothing happens
    // where the field is not drawn: the payload sends `employment_kind` either
    // way, and a foreman's registration must not carry an answer he was never
    // shown.
    const suggestEmployment = (
        post: string,
        current: EmploymentKind | null,
        suggested: boolean,
    ) => {
        if (!canSetEmployment) return;
        const next = employmentAfterPost(isTraineePost(directory?.posts, post), current, suggested);
        setEmploymentKind(next.kind ?? '');
        setEmploymentSuggested(next.suggested);
        if (next.kind) setEmploymentError(null);
    };
    const employmentHint = traineePostHint(
        isTraineePost(directory?.posts, specialization),
        employmentKind || null,
        employmentSuggested,
    );

    const createMut = useMutation({
        mutationFn: staffApi.createWorker,
        onSuccess: (worker) => {
            // Read before the form is cleared, and cleared straight away, so
            // the next person cannot be created carrying this one's face.
            const file = photo;
            choosePhoto(null);
            setJustAdded((prev) => [worker, ...prev]);
            setFullName('');
            setUniqueCode('');
            setPhone('');
            setEmail('');
            setShowContacts(false);
            setStartsOn('');
            // Not carried over to the next person: two hires in a row are
            // often the same kind, but assuming so is how «неофіційно» ends up
            // on somebody who was never asked about. The post IS carried
            // over, so a trainee post suggests «Стажер» again — read off the
            // post on screen, not off the last person's answer.
            setEmploymentKind('');
            setEmploymentSuggested(false);
            setKindSince(null);
            setKindSinceError(null);
            suggestEmployment(specialization, null, false);
            setNameError(null);
            setCodeError(null);
            setEmploymentError(null);
            setRefusalMatches(null);
            setAcknowledged(false);
            setTickError(null);
            toast.success(`${worker.full_name} - табельний № ${worker.unique_code}`, 6000);

            // The second request, and only now: until the first answered there
            // was no id to hang a photograph on. Fired, not awaited — awaiting
            // here kept the mutation pending for the length of the upload, so
            // «Додати до штату» sat disabled while a photograph crossed the
            // factory Wi-Fi and HR could not start on the next person (owner,
            // 28.08.2026). The ordering that matters — upload first, refetch
            // after, so no screen draws initials for a face already sent —
            // lives inside sendPhoto and is unchanged.
            if (file) {
                void sendPhoto(worker.id, file);
            } else {
                refetchEverywhere();
            }
        },
        onError: (err: Error, sent) => {
            // A similar card is a question, not a verdict: father and son
            // with one full name exist. The refusal names the cards, and they
            // join the block under the name field with the tick that answers
            // it — no dialog after the fact. Not when the tick was already
            // sent: a second refusal is then a real error, said as one.
            const named =
                err instanceof ApiError && !sent.allow_duplicate_name
                    ? similarFromRefusal(err.data)
                    : null;
            if (named !== null) {
                setRefusalMatches(named);
                setAcknowledged(false);
                setTickError(err.message);
                return;
            }
            // The server carries the useful half of the message — which
            // existing person the name clashes with, and their number. A
            // number conflict lands under the number field, not the name.
            if (err.message.includes('Табельний номер')) {
                setCodeError(err.message);
            } else if (/дат[аиу] оформлення/i.test(err.message)) {
                // «Ж-11»: the server's word on the kind's date, under that date.
                setKindSinceError(err.message);
            } else {
                setNameError(err.message);
            }
            toast.error(err.message, 6000);
        },
    });

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        const name = fullName.trim();

        const code = uniqueCode.trim();

        // The same rules the server applies, from `lib/validators.ts` so the
        // four screens that edit a person cannot drift apart. Repeated here
        // rather than replacing the server's copy: the API is reachable
        // without this form, and a message that appears while you type beats
        // one that arrives after a round trip.
        const nameProblem = fullNameError(name);
        // The number is optional here — empty means «assign the next free
        // one» — so `uniqueCodeError`'s «вкажіть» does not apply.
        const codeProblem = code ? uniqueCodeError(code) : null;
        const phoneProblem = phoneError(phone);
        const emailProblem = emailError(email);

        // Only when the field is on screen. A foreman cannot answer this, and
        // refusing his registration over a question he was never asked would
        // be the form failing rather than the person.
        const employmentProblem = canSetEmployment && !employmentKind ? 'Оберіть оформлення' : null;
        // «Ж-11»: the server's own rule, said before the round trip. Only for
        // a date that would be sent, so a hidden field never blocks the form.
        const sentKindSince = employmentKind && !startsAhead ? kindSince : null;
        const kindSinceProblem =
            sentKindSince !== null && sentKindSince > todayLocalISO()
                ? EMPLOYMENT_SINCE_AHEAD
                : null;

        setNameError(nameProblem);
        setCodeError(codeProblem);
        setEmploymentError(employmentProblem);
        setKindSinceError(kindSinceProblem);
        setPhoneError(phoneProblem);
        setEmailError(emailProblem);
        if (
            firstError(
                nameProblem,
                codeProblem,
                employmentProblem,
                kindSinceProblem,
                phoneProblem,
                emailProblem,
            )
        ) {
            return;
        }
        // Similar cards stand and nobody has said this is somebody else: the
        // round trip would only bring the same list back as a refusal.
        if (similarShown && !acknowledged) {
            setTickError(TICK_FIRST);
            return;
        }

        createMut.mutate({
            full_name: name,
            specialization,
            // Normalised on the way out, not while typing: rewriting the field
            // under somebody's cursor as they enter «066…» is how a form
            // fights the person filling it in.
            phone: normalizePhone(phone),
            email: email.trim().toLowerCase(),
            unique_code: code,
            starts_on: startsOn,
            employment_kind: employmentKind || null,
            ...(sentKindSince ? { employment_kind_since: sentKindSince } : {}),
            // Only past a warning the person saw and answered.
            ...(similarShown && acknowledged ? { allow_duplicate_name: true } : {}),
        });
    };

    // «Додані щойно» is the second column, and it only exists once somebody has
    // been added. Splitting the grid in two regardless left the form pinned to
    // a 560px left column with the other 340 empty beside it, which on the
    // foreman's «Штат» tab reads as a form nudged off to one side (owner,
    // 26.08.2026: «оно не оцентровано прям по центру»). A column with nothing
    // in it is not a column.
    const showAdded = justAdded.length > 0;

    return (
        // Two columns from `md` once there is a second column to fill: on an HR
        // screen the single centred column left two empty thirds of the display
        // beside a form, and «Додані щойно» — the numbers being written down —
        // sat below the fold. Under `md` it stacks, which is the tablet.
        <div
            className={`mx-auto grid w-full items-start gap-4 ${
                showAdded
                    ? 'max-w-[1040px] md:grid-cols-[minmax(0,560px)_minmax(0,1fr)]'
                    : 'max-w-[560px]'
            }`}
        >
            <FormFrame inSheet={inSheet}>
                {!inSheet && (
                    <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Новий працівник
                    </h2>
                )}
                <p className="mb-5 text-sm text-ink-muted">
                    Табельний номер система призначить сама. QR-код не потрібен.
                </p>

                {/* A real <form>: without it Enter did nothing on this screen,
                    and the tablet keyboard showed no «Готово» key. */}
                <form onSubmit={submit} className="flex flex-col gap-4">
                    <Input
                        label="Прізвище, ім’я, по батькові"
                        placeholder="Петренко Іван Петрович"
                        hint="По батькові - якщо є"
                        value={fullName}
                        onChange={(e) => {
                            setFullName(e.target.value);
                            setNameError(null);
                            setRefusalMatches(null);
                            setAcknowledged(false);
                            setTickError(null);
                        }}
                        error={nameError || undefined}
                        autoComplete="off"
                        autoFocus
                    />

                    {similarShown && (
                        <SimilarPeopleNotice
                            matches={similarMatches}
                            acknowledged={acknowledged}
                            onAcknowledge={(next) => {
                                setAcknowledged(next);
                                if (next) setTickError(null);
                            }}
                            canRestore={canRestore}
                            onOpenPerson={onOpenPerson}
                            error={tickError}
                            actionWord="Додати до штату"
                        />
                    )}

                    {/* «Без посади» is a real choice, not the empty placeholder
                        state: a person hired today may not have a post yet, and
                        the exports price them as «Різноробочий» either way. */}
                    <Select
                        label="Посада (необов’язково)"
                        placeholder={specsLoading ? 'Завантаження…' : 'Без посади'}
                        value={specialization}
                        onChange={(e) => {
                            setSpecialization(e.target.value);
                            suggestEmployment(
                                e.target.value,
                                employmentKind || null,
                                employmentSuggested,
                            );
                        }}
                        options={specOptions}
                        hint="Посада сама несе базові права. Можна залишити порожнім - людина отримає номер і буде без посади"
                        disabled={specsLoading}
                    />

                    <Input
                        label="Табельний номер (необов’язково)"
                        placeholder="авто"
                        inputMode="numeric"
                        value={uniqueCode}
                        onChange={(e) => {
                            setUniqueCode(digitsOnly(e.target.value));
                            setCodeError(null);
                        }}
                        error={codeError || undefined}
                        hint="Порожнє поле - номер призначиться автоматично"
                        autoComplete="off"
                    />

                    {/* Above «Дата виходу» on purpose: it is a fact about the
                        person, and the date below is a fact about the calendar.
                        Required, so no placeholder «оберіть» that could be
                        submitted — the empty option is what the error is
                        about. */}
                    {canSetEmployment && (
                        <Select
                            label="Оформлення"
                            placeholder="Оберіть"
                            value={employmentKind}
                            onChange={(e) => {
                                setEmploymentKind(
                                    e.target.value as '' | 'official' | 'unofficial' | 'trainee',
                                );
                                setEmploymentSuggested(false);
                                setEmploymentError(null);
                            }}
                            options={[
                                { value: 'official', label: 'Офіційно' },
                                { value: 'unofficial', label: 'Неофіційно' },
                                { value: 'trainee', label: 'Стажер' },
                            ]}
                            error={employmentError || undefined}
                            {...(employmentHint && { hint: employmentHint })}
                        />
                    )}

                    {/* «Ж-11» (P-233 D4): the same date the card names by the
                        kind, today unless somebody types another. */}
                    {canSetEmployment && employmentKind && !startsAhead && (
                        <DateField
                            label={EMPLOYMENT_SINCE_LABELS[employmentKind]}
                            min={earliestKindSince ?? undefined}
                            max={todayLocalISO()}
                            value={kindSince ?? todayLocalISO()}
                            onChange={(iso) => {
                                setKindSince(iso);
                                setKindSinceError(null);
                            }}
                            hint={withFloorLine(
                                EMPLOYMENT_SINCE_HINTS[employmentKind],
                                earliestKindSince,
                            )}
                            error={kindSinceError || undefined}
                        />
                    )}

                    <DateField
                        label="Дата виходу (необов’язково)"
                        min={todayLocalISO()}
                        value={startsOn}
                        onChange={(iso) => setStartsOn(iso ?? '')}
                        hint="Порожнє поле - людина вже працює. З майбутньою датою вона чекатиме в архіві й вийде в усі списки того ранку"
                    />

                    {showContacts ? (
                        <div className="flex flex-col gap-4">
                            <Input
                                label="Телефон"
                                type="tel"
                                inputMode="tel"
                                placeholder="+380…"
                                value={phone}
                                onChange={(e) => {
                                    setPhone(e.target.value);
                                    setPhoneError(null);
                                }}
                                error={phoneError_ || undefined}
                                autoComplete="off"
                            />
                            <Input
                                label="Пошта"
                                type="email"
                                placeholder="ivan@example.com"
                                value={email}
                                onChange={(e) => {
                                    setEmail(e.target.value);
                                    setEmailError(null);
                                }}
                                error={emailError_ || undefined}
                                autoComplete="off"
                            />
                        </div>
                    ) : (
                        <button
                            type="button"
                            onClick={() => setShowContacts(true)}
                            className="self-start rounded-lg px-2 py-1 text-sm font-semibold text-accent-text hover:underline"
                        >
                            + Додати телефон і пошту
                        </button>
                    )}

                    <AvatarPicker
                        name={previewName}
                        src={photoPreview ?? undefined}
                        // The object URL again, so the thumbnail opens full
                        // screen before anything is saved: «чи той це файл» is
                        // a question best answered before «Додати до штату».
                        fullSrc={photoPreview ?? undefined}
                        size="lg"
                        disabled={createMut.isPending}
                        onPick={choosePhoto}
                        {...(photo ? { onRemove: () => choosePhoto(null) } : {})}
                        hint="Необов’язково. Фон система прибере сама"
                    />

                    <Button type="submit" size="lg" isLoading={createMut.isPending}>
                        Додати до штату
                    </Button>
                </form>

                <p className="mt-4 text-xs leading-relaxed text-ink-subtle">
                    Контакти потрібні лише для входу з власного телефона - їх можна заповнити
                    пізніше.
                </p>
            </FormFrame>

            {showAdded && (
                <Card padding="md" surface="raised" className="md:sticky md:top-4">
                    <h3 className="mb-3 overline">Додані щойно</h3>
                    <ul className="flex flex-col gap-2">
                        {justAdded.map((w) => {
                            const state = photoState[w.id];
                            return (
                                <li
                                    key={w.id}
                                    className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-line bg-surface px-4 py-3"
                                >
                                    {/* The row is not a button, so the face can
                                        be one: this list is where HR checks
                                        that the picture that just uploaded is
                                        the picture they meant to upload. */}
                                    <span className="relative shrink-0">
                                        <Avatar
                                            name={w.full_name}
                                            src={workerPhotoUrl(
                                                w.id,
                                                'thumb',
                                                state?.status === 'saved' ? state.version : null,
                                            )}
                                            fullSrc={workerPhotoUrl(
                                                w.id,
                                                'full',
                                                state?.status === 'saved' ? state.version : null,
                                            )}
                                            size="sm"
                                        />
                                        {/* On the circle the picture is headed
                                            for, because that is where the eye
                                            checks whether it arrived. */}
                                        {state?.status === 'saving' && (
                                            <span className="absolute inset-0 flex items-center justify-center rounded-full bg-surface/70">
                                                <Spinner size="sm" />
                                            </span>
                                        )}
                                    </span>
                                    <span className="min-w-0 flex-1 truncate text-sm font-semibold text-ink">
                                        {w.full_name}
                                    </span>
                                    <Badge tone="success">№ {w.unique_code}</Badge>

                                    {state?.status === 'saved' && state.crop && (
                                        <Button
                                            type="button"
                                            variant="ghost"
                                            size="sm"
                                            onClick={() => setCropping(w)}
                                        >
                                            <CropIcon size={16} aria-hidden="true" />
                                            Кадрування
                                        </Button>
                                    )}

                                    {state?.status === 'saving' && (
                                        <span className="w-full text-xs text-ink-subtle">
                                            Фото завантажується…
                                        </span>
                                    )}
                                    {/* The whole reason this list holds state:
                                        the person is in the system, the face is
                                        not, and this is the only place that
                                        still says so a minute later. */}
                                    {state?.status === 'failed' && (
                                        <div className="flex w-full flex-wrap items-center gap-2">
                                            <span className="min-w-0 flex-1 text-xs text-danger">
                                                Фото не збереглося: {state.error}
                                            </span>
                                            <Button
                                                type="button"
                                                variant="secondary"
                                                size="sm"
                                                onClick={() => void sendPhoto(w.id, state.file)}
                                            >
                                                Повторити
                                            </Button>
                                        </div>
                                    )}
                                </li>
                            );
                        })}
                    </ul>
                </Card>
            )}

            {cropping &&
                (() => {
                    // Resolved at render, not stored: a retry that finished
                    // while the editor was open bumps the version, and the
                    // frame fetched must be the one the row shows.
                    const saved = photoState[cropping.id];
                    if (saved?.status !== 'saved' || !saved.crop) return null;
                    const close = () => {
                        setCropping(null);
                        const { error, variables } = recrop;
                        if (
                            variables?.id === cropping.id &&
                            error instanceof ApiError &&
                            error.code === 'photo_changed'
                        ) {
                            setPhotoState((prev) => ({
                                ...prev,
                                [cropping.id]: { ...saved, crop: null },
                            }));
                        }
                    };
                    return (
                        <PhotoCropEditor
                            isOpen
                            onClose={close}
                            sourceUrl={workerPhotoSourceUrl(cropping.id, saved.version)}
                            initialCrop={saved.crop}
                            name={cropping.full_name}
                            onSave={(box) =>
                                recrop.mutateAsync({
                                    id: cropping.id,
                                    box,
                                    version: saved.version,
                                })
                            }
                        />
                    );
                })()}
        </div>
    );
}
