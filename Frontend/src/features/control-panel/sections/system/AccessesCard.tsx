import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { KeyRound } from 'lucide-react';

import {
    ACCESS_KINDS,
    ACCESS_ROTATIONS,
    accessesApi,
    type AccessChanges,
    type AccessHolder,
    type AccessKind,
    type AccessRotation,
    type AccessRegistry,
    type NewAccess,
    type PersonChip,
    type SharedAccess,
} from '@/api/accesses.api';
import { accessKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, Input, Modal, Select, Skeleton } from '@/components/ui';
import OffboardingSteps from '@/features/staff/OffboardingSteps';
import { day } from '@/features/staff/offboardingDates';
import { compareWorkers } from '@/lib/roles';

/**
 * «Доступи та офбординг» on «Система» («И-5b», decisions 5, 6 and 11).
 *
 * Two lists on one card, in the order a director needs them: first the people
 * who left and what is still open after them (the reason to open the card on
 * a given morning), then the registry itself — every shared mailbox, cabinet,
 * device and key, who answers for it and who holds it.
 *
 * The card holds no secret and has no field for one. «Сховище» is the NAME of
 * the vault item; the password lives in the vault («И-5a») and nowhere here.
 *
 * Drawn by `SystemTab` only for `manage_accesses` («Директор», «Програміст»).
 * The four writes each open a dialog that names exactly what will change: a
 * holder row closed stays in the history, and a «пароль змінено» stamp cannot
 * be taken back, so both say so before they are pressed.
 *
 * «И-5c»: «Змінити» edits an access and its person responsible with the same
 * form «Додати доступ» uses, sending only the fields that changed. A Workspace
 * access («Закривати через Google Workspace») must name its Google account —
 * the field appears with that choice and the form waits for it — and the
 * registry prints the address under the name.
 *
 * «И-5f» (decision «В-45»): a shared mailbox is rotated by hand behind a link, so
 * the address is asked for every mailbox — the leaver's step opens it in the
 * admin console — and «через Google Workspace» is no longer offered; a row
 * still carrying it keeps the choice so the form can show what it is.
 */

const KIND_LABELS: Record<AccessKind, string> = {
    mailbox: 'Пошта',
    service: 'Сервіс',
    device: 'Пристрій',
    key: 'Ключ',
    site_account: 'Обліковий запис на сайті',
};

const ROTATION_LABELS: Record<AccessRotation, string> = {
    api_google: 'Закривати через Google Workspace',
    manual: 'Закривати зміною пароля',
    retrieve: 'Закривати — забрати',
};

/** The same choice as the row prints it, after the kind («Пошта · …»). */
const ROTATION_ROW: Record<AccessRotation, string> = {
    api_google: 'закривати через Google Workspace',
    manual: 'закривати зміною пароля',
    retrieve: 'закривати — забрати',
};

type Workspace = AccessRegistry['workspace'];

type Dialog =
    | { kind: 'create' }
    | { kind: 'edit'; access: SharedAccess }
    | { kind: 'holder'; access: SharedAccess }
    | { kind: 'close'; access: SharedAccess; holder: AccessHolder }
    | { kind: 'rotated'; access: SharedAccess };

const EMPTY: NewAccess = {
    name: '',
    kind: 'mailbox',
    rotation: 'manual',
    account_address: '',
    owner_worker_id: null,
    vault_item_hint: '',
    notes: '',
};

/** The pickers' people, «посада → прізвище → id» (invariant 28). */
function pickable(people: PersonChip[]): { value: number; label: string }[] {
    return people
        .filter((p): p is PersonChip & { id: number } => p.id !== null)
        .sort(compareWorkers)
        .map((p) => ({ value: p.id, label: p.full_name }));
}

function ErrorLine({ error }: { error: Error | null }) {
    if (!error) return null;
    return (
        <p role="alert" className="m-0 text-sm text-danger">
            {error.message || 'Сервер не відповів — спробуйте ще раз'}
        </p>
    );
}

/** The first field a director has not filled yet, said as what to do. */
function missingField(draft: NewAccess): string | null {
    if (!draft.name.trim()) return 'Назвіть доступ';
    if (draft.rotation === 'api_google' && !draft.account_address.trim()) {
        return 'Вкажіть адресу акаунта Google — без неї пароль не змінити автоматично';
    }
    if (draft.owner_worker_id === null) return 'Оберіть відповідального';
    return null;
}

/** «И-5f»: the API path stays dark by decision «В-45»; the hint says what happens instead. */
const HAND_ROTATION = 'ротація — вручну за посиланням (рішення В-45)';

function addressHint(): string {
    return `Адреса скриньки: крок офбордингу відкриє її в консолі Google; ${HAND_ROTATION}`;
}

/** Whether the form asks for the mailbox's address. */
function asksAddress(draft: NewAccess): boolean {
    return draft.kind === 'mailbox' || draft.rotation === 'api_google';
}

function AccessFields({
    draft,
    setDraft,
    people,
    workspace,
}: {
    draft: NewAccess;
    setDraft: (update: (d: NewAccess) => NewAccess) => void;
    people: { value: number; label: string }[];
    workspace: Workspace | undefined;
}) {
    return (
        <>
            <Input
                label="Назва"
                placeholder="Пошта відділу кадрів"
                value={draft.name}
                maxLength={120}
                onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
            />
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Select
                    label="Вид"
                    value={draft.kind}
                    options={ACCESS_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] }))}
                    onChange={(e) =>
                        setDraft((d) => ({ ...d, kind: e.target.value as AccessKind }))
                    }
                />
                <Select
                    label="Як закривати, коли людина йде"
                    value={draft.rotation}
                    options={ACCESS_ROTATIONS.filter(
                        (r) => r !== 'api_google' || draft.rotation === 'api_google',
                    ).map((r) => ({
                        value: r,
                        label: ROTATION_LABELS[r],
                    }))}
                    onChange={(e) =>
                        setDraft((d) => ({ ...d, rotation: e.target.value as AccessRotation }))
                    }
                />
            </div>
            {asksAddress(draft) && (
                <Input
                    label="Адреса скриньки"
                    type="email"
                    autoComplete="off"
                    placeholder={workspace?.domain ? `sklad@${workspace.domain}` : 'name@domain'}
                    hint={addressHint()}
                    value={draft.account_address}
                    maxLength={254}
                    required={draft.rotation === 'api_google'}
                    onChange={(e) => setDraft((d) => ({ ...d, account_address: e.target.value }))}
                />
            )}
            <Select
                label="Відповідальний"
                hint="Йому прийде крок «Змінити пароль», коли тримач піде"
                placeholder="Оберіть людину"
                value={draft.owner_worker_id ?? ''}
                options={people}
                onChange={(e) =>
                    setDraft((d) => ({
                        ...d,
                        owner_worker_id: e.target.value ? Number(e.target.value) : null,
                    }))
                }
            />
            <Input
                label="Запис у сховищі паролів"
                hint="Назва запису, де лежить пароль, — не сам пароль"
                value={draft.vault_item_hint}
                maxLength={200}
                onChange={(e) => setDraft((d) => ({ ...d, vault_item_hint: e.target.value }))}
            />
            <Input
                label="Примітка"
                value={draft.notes}
                maxLength={2000}
                onChange={(e) => setDraft((d) => ({ ...d, notes: e.target.value }))}
            />
        </>
    );
}

/** What «Додати доступ» sends: the address only where it is asked for. */
function forCreate(draft: NewAccess): NewAccess {
    return asksAddress(draft) ? draft : { ...draft, account_address: '' };
}

function CreateDialog({
    people,
    workspace,
    onClose,
}: {
    people: PersonChip[];
    workspace: Workspace | undefined;
    onClose: () => void;
}) {
    const queryClient = useQueryClient();
    const [draft, setDraft] = useState<NewAccess>(EMPTY);
    const create = useMutation({
        mutationFn: (body: NewAccess) => accessesApi.createAccess(forCreate(body)),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: accessKeys.all });
            setDraft(EMPTY);
            onClose();
        },
    });
    const missing = missingField(draft);

    return (
        <Modal
            isOpen
            onClose={onClose}
            title="Додати доступ"
            description="Сайт запише назву, відповідального і запис у сховищі — сам пароль сюди не вводиться."
            footer={
                <>
                    <Button variant="ghost" onClick={onClose} disabled={create.isPending}>
                        Скасувати
                    </Button>
                    <Button
                        disabled={missing !== null}
                        isLoading={create.isPending}
                        onClick={() => create.mutate(draft)}
                    >
                        Додати доступ
                    </Button>
                </>
            }
        >
            <div className="flex flex-col gap-4">
                <AccessFields
                    draft={draft}
                    setDraft={setDraft}
                    people={pickable(people)}
                    workspace={workspace}
                />
                {missing && <p className="m-0 text-sm text-ink-muted">{missing}</p>}
                <ErrorLine error={create.error} />
            </div>
        </Modal>
    );
}

function draftOf(access: SharedAccess): NewAccess {
    return {
        name: access.name,
        kind: access.kind,
        rotation: access.rotation,
        account_address: access.account_address ?? '',
        owner_worker_id: access.owner.id,
        vault_item_hint: access.vault_item_hint ?? '',
        notes: access.notes ?? '',
    };
}

/**
 * The fields that differ from the row, trimmed as the server will store them.
 * The owner is sent only when it changed: an archived or masked owner is not
 * in the picker, and resending them would be refused for a field nobody
 * touched. Leaving the mailbox kind (and Workspace) clears the address, so the
 * row cannot keep an account it no longer acts on.
 */
function changesOf(access: SharedAccess, draft: NewAccess): AccessChanges {
    const before = draftOf(access);
    const after: NewAccess = {
        ...draft,
        account_address: asksAddress(draft) ? draft.account_address.trim() : '',
    };
    const changes: AccessChanges = {};
    if (after.name.trim() !== before.name) changes.name = after.name;
    if (after.kind !== before.kind) changes.kind = after.kind;
    if (after.rotation !== before.rotation) changes.rotation = after.rotation;
    if (after.account_address.toLowerCase() !== before.account_address) {
        changes.account_address = after.account_address;
    }
    if (after.owner_worker_id !== null && after.owner_worker_id !== before.owner_worker_id) {
        changes.owner_worker_id = after.owner_worker_id;
    }
    if (after.vault_item_hint.trim() !== before.vault_item_hint) {
        changes.vault_item_hint = after.vault_item_hint;
    }
    if (after.notes.trim() !== before.notes) changes.notes = after.notes;
    return changes;
}

function EditDialog({
    access,
    people,
    workspace,
    onClose,
}: {
    access: SharedAccess;
    people: PersonChip[];
    workspace: Workspace | undefined;
    onClose: () => void;
}) {
    const queryClient = useQueryClient();
    const [draft, setDraft] = useState<NewAccess>(() => draftOf(access));
    const save = useMutation({
        mutationFn: (changes: AccessChanges) => accessesApi.updateAccess(access.id, changes),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: accessKeys.all });
            onClose();
        },
    });
    const options = pickable(people);
    // The current owner may be archived or masked: name them, keep the choice open.
    const ownerListed = options.some((o) => o.value === access.owner.id);
    const changes = changesOf(access, draft);
    const missing = missingField(
        draft.owner_worker_id === null && !ownerListed
            ? { ...draft, owner_worker_id: access.owner.id ?? -1 }
            : draft,
    );
    const nothing = Object.keys(changes).length === 0;

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={`Змінити доступ: ${access.name}`}
            description="Зміни потраплять у журнал «Доступи». Пароля тут немає і не буде."
            footer={
                <>
                    <Button variant="ghost" onClick={onClose} disabled={save.isPending}>
                        Скасувати
                    </Button>
                    <Button
                        disabled={missing !== null || nothing}
                        isLoading={save.isPending}
                        onClick={() => save.mutate(changes)}
                    >
                        Зберегти зміни
                    </Button>
                </>
            }
        >
            <div className="flex flex-col gap-4">
                <AccessFields
                    draft={draft}
                    setDraft={setDraft}
                    people={options}
                    workspace={workspace}
                />
                {!ownerListed && (
                    <p className="m-0 text-sm text-ink-muted">
                        Зараз відповідає {access.owner.full_name} — цієї людини немає серед
                        працюючих. Оберіть нового відповідального або лишіть як є.
                    </p>
                )}
                {missing && <p className="m-0 text-sm text-ink-muted">{missing}</p>}
                {!missing && nothing && (
                    <p className="m-0 text-sm text-ink-muted">Поля такі самі, як були</p>
                )}
                <ErrorLine error={save.error} />
            </div>
        </Modal>
    );
}

function HolderDialog({
    access,
    people,
    onClose,
}: {
    access: SharedAccess;
    people: PersonChip[];
    onClose: () => void;
}) {
    const queryClient = useQueryClient();
    const [workerId, setWorkerId] = useState<number | null>(null);
    const holding = new Set(access.holders.map((h) => h.person.id));
    const add = useMutation({
        mutationFn: (id: number) => accessesApi.addHolder(access.id, id),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: accessKeys.all });
            setWorkerId(null);
            onClose();
        },
    });

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={`Додати тримача: ${access.name}`}
            description="Запишіть кожного, хто знає пароль чи тримає ключ: коли людина піде, сайт попросить відповідального закрити саме цей доступ."
            footer={
                <>
                    <Button variant="ghost" onClick={onClose} disabled={add.isPending}>
                        Скасувати
                    </Button>
                    <Button
                        disabled={workerId === null}
                        isLoading={add.isPending}
                        onClick={() => workerId !== null && add.mutate(workerId)}
                    >
                        Записати тримача
                    </Button>
                </>
            }
        >
            <div className="flex flex-col gap-4">
                <Select
                    label="Хто тримає доступ"
                    placeholder="Оберіть людину"
                    value={workerId ?? ''}
                    options={pickable(people).filter((o) => !holding.has(o.value))}
                    onChange={(e) => setWorkerId(e.target.value ? Number(e.target.value) : null)}
                />
                <ErrorLine error={add.error} />
            </div>
        </Modal>
    );
}

function CloseDialog({
    access,
    holder,
    onClose,
}: {
    access: SharedAccess;
    holder: AccessHolder;
    onClose: () => void;
}) {
    const queryClient = useQueryClient();
    const close = useMutation({
        mutationFn: () => accessesApi.closeHolder(holder.holder_id),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: accessKeys.all });
            onClose();
        },
    });
    const name = holder.person.full_name;

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={`Закрити тримача: ${name}`}
            footer={
                <>
                    <Button variant="ghost" onClick={onClose} disabled={close.isPending}>
                        Скасувати
                    </Button>
                    <Button
                        variant="danger"
                        isLoading={close.isPending}
                        onClick={() => close.mutate()}
                    >
                        Закрити тримача
                    </Button>
                </>
            }
        >
            <div className="flex flex-col gap-3 text-sm text-ink">
                <p className="m-0">
                    {name} більше не тримає «{access.name}». Рядок лишиться в історії з
                    сьогоднішньою датою.
                </p>
                {access.rotation !== 'retrieve' && (
                    <p className="m-0 text-ink-muted">
                        Якщо {name} знає пароль — змініть його і відмітьте «Відмічено: пароль
                        змінено».
                    </p>
                )}
                <ErrorLine error={close.error} />
            </div>
        </Modal>
    );
}

function RotatedDialog({ access, onClose }: { access: SharedAccess; onClose: () => void }) {
    const queryClient = useQueryClient();
    const mark = useMutation({
        mutationFn: () => accessesApi.markRotated(access.id),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: accessKeys.all });
            onClose();
        },
    });

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={`Пароль змінено: ${access.name}`}
            footer={
                <>
                    <Button variant="ghost" onClick={onClose} disabled={mark.isPending}>
                        Скасувати
                    </Button>
                    <Button isLoading={mark.isPending} onClick={() => mark.mutate()}>
                        Відмітити: пароль змінено сьогодні
                    </Button>
                </>
            }
        >
            <div className="flex flex-col gap-3 text-sm text-ink">
                <p className="m-0">
                    Сайт запише лише дату зміни. Новий пароль покладіть у сховище паролів
                    {access.vault_item_hint ? `, у запис «${access.vault_item_hint}»` : ''}.
                </p>
                <ErrorLine error={mark.error} />
            </div>
        </Modal>
    );
}

function AccessRow({ access, open }: { access: SharedAccess; open: (d: Dialog) => void }) {
    return (
        <li
            className={`flex flex-col gap-2 border-b border-line py-3 last:border-b-0 ${access.is_active ? '' : 'opacity-70'}`}
        >
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-sm font-semibold text-ink">{access.name}</span>
                <span className="text-xs text-ink-muted">
                    {KIND_LABELS[access.kind]} · {ROTATION_ROW[access.rotation]}
                </span>
                {!access.is_active && (
                    <Badge tone="neutral" size="sm">
                        вимкнено
                    </Badge>
                )}
            </div>
            {access.account_address && (
                <p className="m-0 -mt-1 text-sm text-ink-muted break-all">
                    {access.account_address}
                </p>
            )}
            <dl className="m-0 grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
                <div className="min-w-0">
                    <dt className="text-xs text-ink-subtle">Відповідає</dt>
                    <dd className="m-0 truncate text-ink">{access.owner.full_name}</dd>
                </div>
                <div className="min-w-0">
                    <dt className="text-xs text-ink-subtle">Запис у сховищі</dt>
                    <dd className="m-0 truncate text-ink">
                        {access.vault_item_hint ?? (
                            <span className="text-ink-muted">не вказано</span>
                        )}
                    </dd>
                </div>
                <div className="min-w-0">
                    <dt className="text-xs text-ink-subtle">Пароль змінено</dt>
                    <dd className="m-0 text-ink tabular-nums">
                        {access.rotation === 'retrieve' ? (
                            <span className="text-ink-muted">пароля немає — забирають</span>
                        ) : access.last_rotated_at ? (
                            <>
                                {day(access.last_rotated_at)}
                                {access.last_rotated_by && (
                                    <span className="text-ink-muted">
                                        {' · '}
                                        {access.last_rotated_by.full_name}
                                    </span>
                                )}
                            </>
                        ) : (
                            <span className="text-ink-muted">ще не відмічали</span>
                        )}
                    </dd>
                </div>
            </dl>
            <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-ink-subtle">Тримають:</span>
                {access.holders.length === 0 && (
                    <span className="text-sm text-ink-muted">нікого не записано</span>
                )}
                {access.holders.map((holder) => (
                    <span
                        key={holder.holder_id}
                        className="inline-flex items-center gap-1 rounded-md border border-line bg-surface-raised py-0.5 pr-1 pl-2 text-sm text-ink"
                    >
                        {holder.person.full_name}
                        <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`Закрити тримача ${holder.person.full_name} для «${access.name}»`}
                            onClick={() => open({ kind: 'close', access, holder })}
                        >
                            Закрити
                        </Button>
                    </span>
                ))}
            </div>
            <div className="flex flex-wrap gap-2">
                <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => open({ kind: 'edit', access })}
                >
                    Змінити
                </Button>
                {access.is_active && (
                    <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => open({ kind: 'holder', access })}
                    >
                        Додати тримача
                    </Button>
                )}
                {access.is_active && access.rotation !== 'retrieve' && (
                    <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => open({ kind: 'rotated', access })}
                    >
                        Відмічено: пароль змінено
                    </Button>
                )}
            </div>
        </li>
    );
}

export default function AccessesCard() {
    const [dialog, setDialog] = useState<Dialog | null>(null);
    const registry = useQuery({
        queryKey: accessKeys.registry(),
        queryFn: accessesApi.getRegistry,
    });
    const checklists = useQuery({
        queryKey: accessKeys.checklists(),
        queryFn: accessesApi.getChecklists,
    });
    const people = registry.data?.people ?? [];
    const workspace = registry.data?.workspace;
    const closeDialog = () => setDialog(null);

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <KeyRound size={16} aria-hidden="true" />
                        Доступи та офбординг
                    </span>
                }
                subtitle="Спільні пошти, кабінети, пристрої й ключі: хто відповідає і в кого вони є. Паролів тут немає — лише назва запису у сховищі."
                action={
                    <Button
                        size="sm"
                        disabled={!registry.data}
                        onClick={() => setDialog({ kind: 'create' })}
                    >
                        Додати доступ
                    </Button>
                }
            />

            <div className="flex flex-col gap-6">
                <section aria-labelledby="offboarding-heading" className="flex flex-col gap-2">
                    <h4 id="offboarding-heading" className="m-0 text-sm font-semibold text-ink">
                        Хто пішов: що ще закрити
                    </h4>
                    {checklists.isLoading && <Skeleton lines={2} />}
                    {checklists.isError && !checklists.data && (
                        <p className="m-0 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                            Не вдалося прочитати списки офбордингу: {checklists.error.message}
                        </p>
                    )}
                    {checklists.data && checklists.data.length === 0 && (
                        <p className="m-0 text-sm text-ink-muted">
                            Відкритих списків немає. Список з’являється сам, коли людину звільняють
                            або вона не проходить стажування.
                        </p>
                    )}
                    {/* Mounted even when empty: a password dialog outlives its list's closing. */}
                    {checklists.data && (
                        <OffboardingSteps checklists={checklists.data} showPerson />
                    )}
                </section>

                <section aria-labelledby="registry-heading" className="flex flex-col gap-2">
                    <h4 id="registry-heading" className="m-0 text-sm font-semibold text-ink">
                        Реєстр доступів
                    </h4>
                    <p className="m-0 text-xs text-ink-muted">
                        Спільні скриньки Google: {HAND_ROTATION} — пароль генерує крок офбордингу.
                    </p>
                    {registry.isLoading && <Skeleton lines={4} />}
                    {registry.isError && !registry.data && (
                        <p className="m-0 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                            Не вдалося прочитати реєстр доступів: {registry.error.message}
                        </p>
                    )}
                    {registry.data && registry.data.accesses.length === 0 && (
                        <p className="m-0 text-sm text-ink-muted">
                            Реєстр порожній. Додайте спільну пошту, кабінет чи ключ і запишіть, у
                            кого він є, — тоді при звільненні людини сайт складе список, що змінити
                            й забрати.
                        </p>
                    )}
                    {registry.data && registry.data.accesses.length > 0 && (
                        <ul className="m-0 list-none p-0">
                            {registry.data.accesses.map((access) => (
                                <AccessRow key={access.id} access={access} open={setDialog} />
                            ))}
                        </ul>
                    )}
                </section>
            </div>

            {dialog?.kind === 'create' && (
                <CreateDialog people={people} workspace={workspace} onClose={closeDialog} />
            )}
            {dialog?.kind === 'edit' && (
                <EditDialog
                    access={dialog.access}
                    people={people}
                    workspace={workspace}
                    onClose={closeDialog}
                />
            )}
            {dialog?.kind === 'holder' && (
                <HolderDialog access={dialog.access} people={people} onClose={closeDialog} />
            )}
            {dialog?.kind === 'close' && (
                <CloseDialog access={dialog.access} holder={dialog.holder} onClose={closeDialog} />
            )}
            {dialog?.kind === 'rotated' && (
                <RotatedDialog access={dialog.access} onClose={closeDialog} />
            )}
        </Card>
    );
}
