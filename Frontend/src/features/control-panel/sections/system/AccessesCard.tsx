import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { KeyRound } from 'lucide-react';

import {
    ACCESS_KINDS,
    ACCESS_ROTATIONS,
    accessesApi,
    type AccessHolder,
    type AccessKind,
    type AccessRotation,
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
 */

const KIND_LABELS: Record<AccessKind, string> = {
    mailbox: 'Пошта',
    service: 'Сервіс',
    device: 'Пристрій',
    key: 'Ключ',
    site_account: 'Обліковий запис на сайті',
};

const ROTATION_LABELS: Record<AccessRotation, string> = {
    api_google: 'Закривати через Google',
    manual: 'Закривати зміною пароля',
    retrieve: 'Закривати — забрати',
};

type Dialog =
    | { kind: 'create' }
    | { kind: 'holder'; access: SharedAccess }
    | { kind: 'close'; access: SharedAccess; holder: AccessHolder }
    | { kind: 'rotated'; access: SharedAccess };

const EMPTY: NewAccess = {
    name: '',
    kind: 'mailbox',
    rotation: 'manual',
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

function CreateDialog({ people, onClose }: { people: PersonChip[]; onClose: () => void }) {
    const queryClient = useQueryClient();
    const [draft, setDraft] = useState<NewAccess>(EMPTY);
    const create = useMutation({
        mutationFn: (body: NewAccess) => accessesApi.createAccess(body),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: accessKeys.all });
            setDraft(EMPTY);
            onClose();
        },
    });

    const missing = !draft.name.trim()
        ? 'Назвіть доступ'
        : draft.owner_worker_id === null
          ? 'Оберіть відповідального'
          : null;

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
                        options={ACCESS_ROTATIONS.map((r) => ({
                            value: r,
                            label: ROTATION_LABELS[r],
                        }))}
                        onChange={(e) =>
                            setDraft((d) => ({ ...d, rotation: e.target.value as AccessRotation }))
                        }
                    />
                </div>
                <Select
                    label="Відповідальний"
                    hint="Йому прийде крок «Змінити пароль», коли тримач піде"
                    placeholder="Оберіть людину"
                    value={draft.owner_worker_id ?? ''}
                    options={pickable(people)}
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
                {missing && <p className="m-0 text-sm text-ink-muted">{missing}</p>}
                <ErrorLine error={create.error} />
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
                    {KIND_LABELS[access.kind]} · {ROTATION_LABELS[access.rotation].toLowerCase()}
                </span>
                {!access.is_active && (
                    <Badge tone="neutral" size="sm">
                        вимкнено
                    </Badge>
                )}
            </div>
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
                            day(access.last_rotated_at)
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
            {access.is_active && (
                <div className="flex flex-wrap gap-2">
                    <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => open({ kind: 'holder', access })}
                    >
                        Додати тримача
                    </Button>
                    {access.rotation !== 'retrieve' && (
                        <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => open({ kind: 'rotated', access })}
                        >
                            Відмічено: пароль змінено
                        </Button>
                    )}
                </div>
            )}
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
                    {checklists.data && checklists.data.length > 0 && (
                        <OffboardingSteps checklists={checklists.data} showPerson />
                    )}
                </section>

                <section aria-labelledby="registry-heading" className="flex flex-col gap-2">
                    <h4 id="registry-heading" className="m-0 text-sm font-semibold text-ink">
                        Реєстр доступів
                    </h4>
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

            {dialog?.kind === 'create' && <CreateDialog people={people} onClose={closeDialog} />}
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
