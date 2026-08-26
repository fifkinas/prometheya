import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    AvatarPicker,
    Badge,
    Button,
    Card,
    Input,
    Select,
    useConfirm,
    useToast,
} from '@/components/ui';
import { ApiError } from '@/api/client';
import { adminApi } from '@/api/admin.api';
import { staffApi, type CreatedWorker, type WorkerCreatePayload } from '@/api/staff.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { todayLocalISO } from '@/lib/date';

/**
 * Add a person to the staff list without the tablet QR flow.
 *
 * The QR path needs the new hire's own phone, a free tablet and a two-minute
 * window — three things a foreman rarely has at once, and two foremen working
 * the same tablet knocked each other's sessions out. This panel just posts the
 * name and the post, and shows back the payroll number that was assigned.
 */
export default function RegisterWorkerPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [fullName, setFullName] = useState('');
    const [specialization, setSpecialization] = useState('');
    const [uniqueCode, setUniqueCode] = useState('');
    const [phone, setPhone] = useState('');
    const [email, setEmail] = useState('');
    const [showContacts, setShowContacts] = useState(false);
    // Empty means «вже працює», and that is the default on purpose: a foreman
    // adding somebody to today's crew is adding somebody standing in front of
    // him. The field is for HR, who does the hiring days ahead.
    const [startsOn, setStartsOn] = useState('');

    // Errors are per-field so the message sits under the input it belongs to.
    // A single shared string put one field's problem under another's input.
    //
    // There is no post error any more: a person may be added on a name alone
    // (owner, 21.08.2026), so «без посади» is an answer, not a mistake.
    const [nameError, setNameError] = useState<string | null>(null);
    const [codeError, setCodeError] = useState<string | null>(null);

    // Everyone added in this sitting. A foreman onboarding a new crew needs to
    // write these numbers down, and a toast disappears too fast for that.
    const [justAdded, setJustAdded] = useState<CreatedWorker[]>([]);

    // The photograph waits here until the person exists. It cannot ride along
    // in the create request: a namesake is answered with 409 and the form
    // resends the whole payload after the «це інша людина» question, which
    // would push the file over factory Wi-Fi twice.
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
     * The photograph, sent once the person has an id.
     *
     * Its failure is not the create's failure (invariant 29): the worker IS in
     * the system, and saying otherwise would send HR to add them a second
     * time. The message says exactly that, and where to finish the job.
     */
    const photoMut = useMutation({
        mutationFn: ({ id, file }: { id: number; file: File }) =>
            adminApi.uploadWorkerPhoto(id, file),
        onSuccess: (result) => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            if (!result.bg_removed) {
                // Not an error. The owner: a photo the model could not read is
                // kept as it came in, background and all.
                toast.info('Фото збережено, але фон прибрати не вдалося', 5000);
            }
        },
        onError: (err: Error) => {
            toast.error(
                `Працівника додано, але фото не завантажено: ${err.message}. ` +
                    'Додайте його у картці працівника',
                8000,
            );
        },
    });

    const { data: specs = [], isLoading: specsLoading } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });

    // A post hands out a «набір прав», and until now no screen said so: HR
    // picked «Керівник зміни»-like post from a dropdown and the new hire came
    // out holding that post's rights, mentioned nowhere on the form. Nothing
    // is forbidden here — it is said out loud.
    const chosenSpec = specs.find((s) => s.value === specialization);
    const grantedRights = chosenSpec?.default_role_label
        ? `Ця посада дає права: «${chosenSpec.default_role_label}»`
        : 'Можна залишити порожнім — людина отримає номер і буде без посади';

    const createMut = useMutation({
        mutationFn: staffApi.createWorker,
        onSuccess: (worker) => {
            // Second request, and only now: until this answered there was no
            // id to hang a photograph on.
            if (photo) photoMut.mutate({ id: worker.id, file: photo });
            choosePhoto(null);
            setJustAdded((prev) => [worker, ...prev]);
            setFullName('');
            setUniqueCode('');
            setPhone('');
            setEmail('');
            setShowContacts(false);
            setStartsOn('');
            setNameError(null);
            setCodeError(null);
            toast.success(`${worker.full_name} — табельний № ${worker.unique_code}`, 6000);
            // A new hire shows up in three places: the foreman's crew list
            // (so the attendance tab picks them up without a reload), the
            // shared roster, and every director screen.
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        },
        onError: (err: Error, sent) => {
            // A namesake is a question, not a verdict: the plant genuinely
            // has two people called «Петренко», and the index on the name is
            // deliberately not unique. The server names the existing person
            // and their payroll number, and this asks whether that is who is
            // standing here. Guarded by `sent.allow_duplicate_name` so a
            // second refusal cannot loop.
            if (
                err instanceof ApiError &&
                err.code === 'duplicate_name' &&
                !sent.allow_duplicate_name
            ) {
                void askAboutNamesake(err.message, sent);
                return;
            }
            // The server carries the useful half of the message — which
            // existing person the name clashes with, and their number. A
            // number conflict lands under the number field, not the name.
            if (err.message.includes('Табельний номер')) {
                setCodeError(err.message);
            } else {
                setNameError(err.message);
            }
            toast.error(err.message, 6000);
        },
    });

    /**
     * The way out of the duplicate-name dead end.
     *
     * Until now the 409 landed under the name field and that was the end of
     * the screen: the message was correct, useful and impossible to act on.
     * Answering «це інша людина» resends the same payload with the flag that
     * lifts the name check — and only the name check, so the payroll number,
     * the phone and the email are still refused if they clash.
     */
    const askAboutNamesake = async (detail: string, sent: WorkerCreatePayload) => {
        const agreed = await confirm({
            title: 'Такий працівник уже є',
            message: `${detail}. Це інша людина з таким самим іменем?`,
            confirmLabel: 'Так, це інша людина',
            cancelLabel: 'Скасувати',
        });
        if (!agreed) {
            // Declined means the foreman recognised the namesake, so the
            // message stays under the field with the number they need.
            setNameError(detail);
            return;
        }
        createMut.mutate({ ...sent, allow_duplicate_name: true });
    };

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        const name = fullName.trim();

        const code = uniqueCode.trim();

        // The same rule the server applies (admin_service.normalized_full_name),
        // repeated here so the message appears while you type rather than
        // after a round trip. Repeated, not replacing it: the API is reachable
        // without this form.
        const nameProblem =
            name.length < 3 || name.split(/\s+/).filter(Boolean).length < 2
                ? 'Вкажіть прізвище та ім’я працівника'
                : null;
        const codeProblem =
            code && !/^\d+$/.test(code) ? 'Табельний номер має складатися лише з цифр' : null;

        setNameError(nameProblem);
        setCodeError(codeProblem);
        if (nameProblem || codeProblem) return;

        createMut.mutate({
            full_name: name,
            specialization,
            phone,
            email,
            unique_code: code,
            starts_on: startsOn,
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
            <Card padding="lg">
                <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                    Новий працівник
                </h2>
                <p className="mb-5 text-sm text-ink-muted">
                    Табельний номер система призначить сама. QR-код не потрібен.
                </p>

                {/* A real <form>: without it Enter did nothing on this screen,
                    and the tablet keyboard showed no «Готово» key. */}
                <form onSubmit={submit} className="flex flex-col gap-4">
                    <Input
                        label="Прізвище та ім’я"
                        placeholder="Петренко Іван"
                        value={fullName}
                        onChange={(e) => {
                            setFullName(e.target.value);
                            setNameError(null);
                        }}
                        error={nameError || undefined}
                        autoComplete="off"
                        autoFocus
                    />

                    {/* «Без посади» is a real choice, not the empty placeholder
                        state: a person hired today may not have a post yet, and
                        the exports price them as «Різноробочий» either way. */}
                    <Select
                        label="Посада (необов’язково)"
                        placeholder={specsLoading ? 'Завантаження…' : 'Без посади'}
                        value={specialization}
                        onChange={(e) => setSpecialization(e.target.value)}
                        options={specs.map((s) => ({ value: s.value, label: s.label }))}
                        hint={grantedRights}
                        disabled={specsLoading}
                    />

                    <Input
                        label="Табельний номер (необов’язково)"
                        placeholder="авто"
                        inputMode="numeric"
                        value={uniqueCode}
                        onChange={(e) => {
                            setUniqueCode(e.target.value);
                            setCodeError(null);
                        }}
                        error={codeError || undefined}
                        hint="Порожнє поле — номер призначиться автоматично"
                        autoComplete="off"
                    />

                    <Input
                        label="Дата виходу (необов’язково)"
                        type="date"
                        min={todayLocalISO()}
                        value={startsOn}
                        onChange={(e) => setStartsOn(e.target.value)}
                        hint="Порожнє поле — людина вже працює. З майбутньою датою вона з’явиться у бригадирів того дня"
                    />

                    {showContacts ? (
                        <div className="flex flex-col gap-4">
                            <Input
                                label="Телефон"
                                type="tel"
                                inputMode="tel"
                                placeholder="+380…"
                                value={phone}
                                onChange={(e) => setPhone(e.target.value)}
                                autoComplete="off"
                            />
                            <Input
                                label="Пошта"
                                type="email"
                                placeholder="ivan@example.com"
                                value={email}
                                onChange={(e) => setEmail(e.target.value)}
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
                        name={fullName || '?'}
                        src={photoPreview ?? undefined}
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
                    Контакти потрібні лише для входу з власного телефона — їх можна заповнити
                    пізніше.
                </p>
            </Card>

            {showAdded && (
                <Card padding="md" surface="raised" className="md:sticky md:top-4">
                    <h3 className="mb-3 overline">Додані щойно</h3>
                    <ul className="flex flex-col gap-2">
                        {justAdded.map((w) => (
                            <li
                                key={w.id}
                                className="flex items-center justify-between gap-3 rounded-lg border border-line bg-surface px-4 py-3"
                            >
                                <span className="min-w-0 truncate text-sm font-semibold text-ink">
                                    {w.full_name}
                                </span>
                                <Badge tone="success">№ {w.unique_code}</Badge>
                            </li>
                        ))}
                    </ul>
                </Card>
            )}
        </div>
    );
}
