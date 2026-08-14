import { useState, useMemo } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { EyeOff, FileText, Save, Trash2, UserCog, Wallet } from 'lucide-react';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorApi, type LiveAttendanceRow, type ShiftLiveStatus } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import { directorKeys, staffKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Select, Switch, useConfirm, useToast } from '@/components/ui';
import {
    REASON_LABELS,
    formatTime,
    shortenName,
} from '@/features/control-panel/sections/director.utils';
import {
    SYSTEM_ROLE_LABELS,
    SYSTEM_ROLE_RANK,
    getRoleLabel,
    normalizeRoleKey,
} from '@/lib/roles';

interface WorkerDossierModalProps {
    worker: StaffMember;
    /** Whether the viewer holds manage_system — only they may flip the elite switch. */
    canGrantElite: boolean;
    /** The viewer's own system role: only roles strictly below it are offered. */
    viewerRole: string;
    onClose: () => void;
    loadData: () => void;
    liveAttendance: LiveAttendanceRow[];
    liveShifts: ShiftLiveStatus[];
}

/** The absence-reason options, from the de-emoji'd REASON_LABELS. */
const REASON_OPTIONS = (['sick', 'vacation', 'personal', 'truancy'] as const).map((value) => ({
    value,
    label: REASON_LABELS[value] ?? value,
}));

/** The attendance mark being rewritten by the director. */
interface OverrideDraft {
    att_id: number;
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string;
}

/**
 * The most recent mark, in editable form.
 *
 * `marks[0]` is deliberate: the board is ordered newest-first, so a correction
 * starts from what the last foreman entered, not the first.
 */
function draftFromRecord(record: LiveAttendanceRow | undefined): OverrideDraft | null {
    const mark = record?.marks[0];
    if (!mark) return null;
    return {
        att_id: mark.att_id,
        is_present: mark.is_present,
        hours: mark.hours,
        minutes: mark.minutes,
        absence_reason: mark.absence_reason || '',
    };
}

export default function WorkerDossierModal({
    worker,
    canGrantElite,
    viewerRole,
    onClose,
    loadData,
    liveAttendance,
}: WorkerDossierModalProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [editData, setEditData] = useState({
        ...worker,
        specialization: normalizeRoleKey(worker.specialization),
    });
    const [showPersonalRates, setShowPersonalRates] = useState(false);
    const [modalError, setModalError] = useState<string | null>(null);
    const [isOverriding, setIsOverriding] = useState(false);

    // The assignable posts come from the server dictionary (owner decision
    // D-5), not the static list: the director adds and retires posts at
    // runtime, and the static list also carried management roles — which the
    // backend now refuses, so offering them here would only produce errors.
    const { data: dictionary = [] } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });
    const specOptions = useMemo(() => {
        const options = [
            { value: '', label: 'Без посади' },
            ...dictionary.map((s) => ({ value: s.value, label: s.label })),
        ];
        // A worker may hold a retired or legacy post. It stays selectable so a
        // rates-only edit round-trips unchanged (the backend allows keeping
        // the current value; it refuses only NEW assignment).
        const current = editData.specialization;
        if (current && !options.some((o) => o.value === current)) {
            options.push({ value: current, label: `${getRoleLabel(current)} (не активна)` });
        }
        return options;
    }, [dictionary, editData.specialization]);

    const activeAttRecord = useMemo(
        // By id, not full_name — two workers sharing a name are two people,
        // and the dossier used to show one person's marks under the other.
        () => liveAttendance.find((la) => la.worker_id === worker.id),
        [liveAttendance, worker.id],
    );
    // Lazy initializer, so the form is already filled on the very first render
    // — the effect this replaced left it empty until after the first paint.
    const [overrideData, setOverrideData] = useState<OverrideDraft | null>(() =>
        draftFromRecord(activeAttRecord),
    );

    /**
     * Seeds the correction form from the current attendance mark, and reseeds it
     * whenever a different mark arrives.
     *
     * This is React's documented "adjust state when props change" shape rather
     * than an effect: the effect version rendered the form once with the
     * previous worker's hours in it before overwriting them, which on a live
     * dashboard was a visible flash of someone else's numbers.
     */
    const [seededFrom, setSeededFrom] = useState(activeAttRecord);
    if (activeAttRecord !== seededFrom) {
        setSeededFrom(activeAttRecord);
        setOverrideData(draftFromRecord(activeAttRecord));
    }

    const eliteMutation = useMutation({
        mutationFn: (next: boolean) => adminApi.setWorkerElite(worker.id, next),
        onSuccess: () => {
            // The dashboard key carries a date this modal does not know, so the
            // `all` prefix covers every date's copy of it.
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        },
        onError: (error: Error) => toast.error(error.message),
    });

    // The strictly-below ladder, mirrored from the backend: the Select offers
    // only roles the server would accept, and the whole section turns
    // read-only for a peer or superior.
    const viewerRank = SYSTEM_ROLE_RANK[viewerRole] ?? 0;
    const targetRank = SYSTEM_ROLE_RANK[worker.system_role] ?? 0;
    const canChangeRole = canGrantElite && targetRank < viewerRank;
    const roleOptions = Object.entries(SYSTEM_ROLE_RANK)
        .filter(([, rank]) => rank < viewerRank)
        .map(([value]) => ({ value, label: SYSTEM_ROLE_LABELS[value] ?? value }));

    const roleMutation = useMutation({
        mutationFn: (newRole: string) => adminApi.updateWorkerRole(worker.id, newRole),
        onSuccess: (_res, newRole) => {
            toast.success(
                `Роль змінено: ${SYSTEM_ROLE_LABELS[newRole] ?? newRole}. ` +
                    'Активну сесію користувача завершено.',
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            loadData();
            onClose();
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const handleRoleChange = async (newRole: string) => {
        if (!newRole || newRole === worker.system_role) return;
        const ok = await confirm({
            title: 'Змінити системну роль?',
            message:
                `${worker.full_name}: ` +
                `${SYSTEM_ROLE_LABELS[worker.system_role] ?? worker.system_role} → ` +
                `${SYSTEM_ROLE_LABELS[newRole] ?? newRole}. ` +
                'Активну сесію користувача буде завершено — увійти доведеться заново.',
            confirmLabel: 'Змінити роль',
            danger: true,
        });
        if (!ok) return;
        roleMutation.mutate(newRole);
    };

    const handleSaveWorker = async () => {
        setModalError(null);
        try {
            await adminApi.updateWorkerProfile(editData.id, {
                unique_code: editData.unique_code,
                specialization: editData.specialization || '',
                hourly_rate: editData.hourly_rate || 0,
                rate_solder: editData.rate_solder || 0,
                rate_weld: editData.rate_weld || 0,
                rate_assemble: editData.rate_assemble || 0,
                // Only when actually changed: an omitted flag means "leave it
                // alone", and only super_admin/director may send one at all —
                // an elite foreman's rates-only save must not trip the 403.
                ...(editData.is_hidden !== worker.is_hidden && {
                    is_hidden: editData.is_hidden || false,
                }),
                ...(Boolean(editData.is_hidden_from_status) !==
                    Boolean(worker.is_hidden_from_status) && {
                    is_hidden_from_status: editData.is_hidden_from_status || false,
                }),
            });
            onClose();
            loadData();
        } catch (e) {
            setModalError(e instanceof Error ? e.message : "Помилка з'єднання з сервером");
        }
    };

    const handleDeleteWorker = async () => {
        setModalError(null);
        if (worker.system_role === 'super_admin')
            return setModalError('Неможливо видалити Творця.');
        const ok = await confirm({
            title: `Видалити ${worker.full_name}?`,
            message:
                'Явка та виробіток залишаться у звітах як «Видалений працівник», ' +
                'журнал друку зникне. Дію не можна скасувати.',
            confirmLabel: 'Видалити назавжди',
            danger: true,
        });
        if (!ok) return;

        try {
            await foremanApi.deleteWorker(worker.id);
            onClose();
            loadData();
        } catch (e) {
            setModalError(e instanceof Error ? e.message : 'Помилка сервера');
        }
    };

    const handleOverrideSubmit = async () => {
        if (!overrideData?.att_id) return setModalError('Критична помилка: Немає att_id');
        setIsOverriding(true);
        setModalError(null);

        try {
            await directorApi.overrideAttendance(overrideData.att_id, {
                is_present: overrideData.is_present,
                hours: overrideData.is_present ? overrideData.hours || 0 : 0,
                minutes: overrideData.is_present ? overrideData.minutes || 0 : 0,
                absence_reason: overrideData.is_present
                    ? null
                    : overrideData.absence_reason || 'sick',
            });
            toast.success('Табель перезаписано');
            loadData();
            onClose();
        } catch (e) {
            setModalError(e instanceof Error ? e.message : 'Помилка перезапису');
        } finally {
            setIsOverriding(false);
        }
    };

    const footer = (
        <div className="flex w-full gap-3">
            <Button variant="primary" className="flex-[2]" onClick={handleSaveWorker}>
                <Save size={16} aria-hidden="true" />
                Зберегти
            </Button>
            <Button
                variant="danger"
                className="flex-1"
                disabled={worker.system_role === 'super_admin'}
                onClick={handleDeleteWorker}
            >
                {worker.system_role === 'super_admin' ? (
                    'Творець'
                ) : (
                    <>
                        <Trash2 size={16} aria-hidden="true" />
                        Видалити
                    </>
                )}
            </Button>
        </div>
    );

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            className="max-w-[500px]"
            title={
                <span className="inline-flex items-center gap-2">
                    <FileText size={16} aria-hidden="true" />
                    Досьє:{' '}
                    <span className="text-accent-text">{shortenName(worker.full_name)}</span>
                </span>
            }
            footer={footer}
        >
            {modalError && (
                <div
                    role="alert"
                    className="bg-danger/15 text-danger p-3 rounded-md mb-4 border border-danger/30 text-sm font-semibold"
                >
                    {modalError}
                </div>
            )}

            <div className="grid grid-cols-2 gap-4 mb-6">
                <Input
                    label="ID-код"
                    inputSize="sm"
                    className="font-semibold"
                    value={editData.unique_code}
                    onChange={(e) => setEditData({ ...editData, unique_code: e.target.value })}
                />
                <Select
                    label="Посада"
                    selectSize="sm"
                    className="font-semibold"
                    options={specOptions}
                    value={editData.specialization || ''}
                    onChange={(e) => setEditData({ ...editData, specialization: e.target.value })}
                />
            </div>

            {/* ATTENDANCE HISTORY */}
            <div className="bg-surface p-4 rounded-lg border border-surface-hover mb-6 shadow-inner">
                <span className="overline mb-3 block">
                    Історія відміток (Сьогодні)
                </span>
                {activeAttRecord && activeAttRecord.marks.length > 0 ? (
                    <div className="flex flex-col gap-2">
                        {activeAttRecord.marks.map((m) => {
                            const reasonKey = m.absence_reason || 'truancy';
                            let absColor = 'border-danger text-danger';
                            if (reasonKey === 'sick') absColor = 'border-info text-info';
                            else if (reasonKey === 'vacation')
                                absColor = 'border-success text-success';
                            else if (reasonKey === 'personal')
                                absColor = 'border-accent text-accent-text';

                            const b = m.is_present
                                ? {
                                      classes: 'border-success text-success',
                                      text: `Є (${formatTime(m.hours, m.minutes)})`,
                                  }
                                : { classes: absColor, text: REASON_LABELS[reasonKey] || 'Прогул' };

                            return (
                                // One attendance row per foreman, so att_id is the stable key.
                                <div
                                    key={m.att_id}
                                    className={`flex justify-between items-center bg-canvas px-4 py-2.5 rounded-md border-l-4 ${b.classes}`}
                                >
                                    <span className="text-ink-muted text-sm font-semibold">
                                        {shortenName(m.foreman)}
                                    </span>
                                    <span className="font-semibold text-sm">{b.text}</span>
                                </div>
                            );
                        })}
                    </div>
                ) : (
                    <div className="text-ink-subtle text-sm font-semibold italic text-center py-2">
                        Ніхто з бригадирів ще не відмітив працівника.
                    </div>
                )}
            </div>

            {/* ATTENDANCE CORRECTION */}
            {overrideData && (
                <div className="bg-accent/5 p-5 rounded-lg border border-accent/30 mb-6">
                    <span className="overline mb-4 block">
                        Корекція явки (Директор)
                    </span>

                    <div className="flex gap-3 mb-4">
                        <Button
                            variant={overrideData.is_present ? 'success' : 'secondary'}
                            size="sm"
                            className="flex-1"
                            aria-pressed={overrideData.is_present}
                            onClick={() =>
                                setOverrideData({
                                    ...overrideData,
                                    is_present: true,
                                    absence_reason: '',
                                })
                            }
                        >
                            Присутній
                        </Button>
                        <Button
                            variant={!overrideData.is_present ? 'danger' : 'secondary'}
                            size="sm"
                            className="flex-1"
                            aria-pressed={!overrideData.is_present}
                            onClick={() =>
                                setOverrideData({
                                    ...overrideData,
                                    is_present: false,
                                    hours: 0,
                                    minutes: 0,
                                })
                            }
                        >
                            Відсутній
                        </Button>
                    </div>

                    {overrideData.is_present ? (
                        <div className="flex gap-3">
                            <Input
                                label="Годин:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={overrideData.hours === 0 ? '' : overrideData.hours}
                                onChange={(e) =>
                                    setOverrideData({
                                        ...overrideData,
                                        hours: Number(e.target.value),
                                    })
                                }
                            />
                            <Input
                                label="Хвилин:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={overrideData.minutes === 0 ? '' : overrideData.minutes}
                                onChange={(e) =>
                                    setOverrideData({
                                        ...overrideData,
                                        minutes: Number(e.target.value),
                                    })
                                }
                            />
                        </div>
                    ) : (
                        <div className="mt-2">
                            <Select
                                label="Причина відсутності:"
                                selectSize="sm"
                                className="font-semibold"
                                options={REASON_OPTIONS}
                                value={overrideData.absence_reason || 'sick'}
                                onChange={(e) =>
                                    setOverrideData({
                                        ...overrideData,
                                        absence_reason: e.target.value,
                                    })
                                }
                            />
                        </div>
                    )}

                    <Button
                        variant="outline"
                        className="mt-5 w-full"
                        onClick={handleOverrideSubmit}
                        isLoading={isOverriding}
                    >
                        Перезаписати табель
                    </Button>
                </div>
            )}

            {/* FINANCES */}
            <div className="bg-canvas p-4 rounded-lg border border-surface-hover mb-6">
                {/* A real button, not a <div onClick>: this is a disclosure block,
                        and without aria-expanded a screen reader does not say whether it
                        is open, while the keyboard cannot reach it at all. */}
                <button
                    type="button"
                    aria-expanded={showPersonalRates}
                    onClick={() => setShowPersonalRates(!showPersonalRates)}
                    className="flex w-full select-none items-center justify-between rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                >
                    <span className="overline inline-flex items-center gap-2">
                        <Wallet size={16} aria-hidden="true" />
                        Персональні фінанси (грн)
                    </span>
                    <span aria-hidden="true" className="text-ink-muted">
                        {showPersonalRates ? '▲' : '▼'}
                    </span>
                </button>
                {showPersonalRates && (
                    <div className="grid grid-cols-2 gap-3 mt-4 pt-4 border-t border-surface-hover">
                        <Input
                            label="Годинна ставка:"
                            type="number"
                            inputSize="sm"
                            className="font-semibold"
                            value={editData.hourly_rate ?? 0}
                            onChange={(e) =>
                                setEditData({
                                    ...editData,
                                    hourly_rate: Number(e.target.value),
                                })
                            }
                        />
                        <Input
                            label="За 1 паяння:"
                            type="number"
                            inputSize="sm"
                            className="font-semibold"
                            value={editData.rate_solder ?? 0}
                            onChange={(e) =>
                                setEditData({
                                    ...editData,
                                    rate_solder: Number(e.target.value),
                                })
                            }
                        />
                        <Input
                            label="За 1 зварювання:"
                            type="number"
                            inputSize="sm"
                            className="font-semibold"
                            value={editData.rate_weld ?? 0}
                            onChange={(e) =>
                                setEditData({ ...editData, rate_weld: Number(e.target.value) })
                            }
                        />
                        <Input
                            label="За 1 Збірку:"
                            type="number"
                            inputSize="sm"
                            className="font-semibold"
                            value={editData.rate_assemble ?? 0}
                            onChange={(e) =>
                                setEditData({
                                    ...editData,
                                    rate_assemble: Number(e.target.value),
                                })
                            }
                        />
                    </div>
                )}
            </div>

            {/* STEALTH MODE — two levels (owner decision, 2026-08). Rendered
                only for viewers who can actually persist it: the backend
                accepts the flags from super_admin and director alone, and an
                elite foreman saving the dossier must not trip a 403. */}
            {canGrantElite && (
                <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50">
                    <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                        <EyeOff size={16} aria-hidden="true" />
                        Видимість (стелс-режим)
                    </span>
                    <Select
                        value={editData.is_hidden ? 'full' : editData.is_hidden_from_status ? 'status' : ''}
                        onChange={(e) =>
                            setEditData({
                                ...editData,
                                is_hidden: e.target.value === 'full',
                                is_hidden_from_status: e.target.value === 'status',
                            })
                        }
                        options={[
                            { value: '', label: 'Видимий усім' },
                            {
                                value: 'status',
                                label: 'Стелс 1 — прихований зі «Статусів бригадирів»',
                            },
                            {
                                value: 'full',
                                label: 'Стелс 2 — повний стелс (табелі, рейтинг, розсилки, ТВ)',
                            },
                        ]}
                    />
                    <p className="mt-2 text-xs text-ink-muted">
                        Стелс 1: людина лишається у табелях і звітах, але зникає з панелі
                        «Статуси бригадирів». Стелс 2: зникає всюди — її неможливо відмітити.
                    </p>
                </div>
            )}

            {/* SYSTEM ROLE — access rights, not the trade. The Select offers
                only roles strictly below the viewer (the server enforces the
                same ladder, plus Telegram for management promotion), and the
                section turns read-only for a peer or superior. */}
            {canGrantElite && (
                <div className="mt-6 rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50">
                    <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                        <UserCog size={16} aria-hidden="true" />
                        Системна роль (права доступу)
                    </span>
                    {canChangeRole ? (
                        <>
                            <Select
                                selectSize="sm"
                                className="font-semibold"
                                value={worker.system_role}
                                disabled={roleMutation.isPending}
                                options={roleOptions}
                                onChange={(e) => void handleRoleChange(e.target.value)}
                            />
                            <p className="mt-2 text-xs text-ink-muted">
                                Роль керує правами доступу; посада вгорі — це професія у
                                звітах. Після зміни активну сесію людини буде завершено.
                            </p>
                        </>
                    ) : (
                        <p className="text-sm text-ink-muted">
                            {SYSTEM_ROLE_LABELS[worker.system_role] ?? worker.system_role} — роль,
                            рівну вашій або вищу, може змінити лише вищий керівник.
                        </p>
                    )}
                </div>
            )}

            {/* ELITE ACCESS — only management roles can carry the permission,
                and only a manage_system holder may flip it. */}
            {canGrantElite &&
                ['sub_admin', 'shift_supervisor', 'hr', 'director', 'super_admin'].includes(
                    worker.system_role,
                ) && (
                    <Switch
                        checked={Boolean(worker.is_elite)}
                        onChange={(next) => eliteMutation.mutate(next)}
                        label="Доступ до Панелі керування"
                        description="Елітний бригадир бачить панель, але не журнал дій і не системні налаштування"
                        className="rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50"
                    />
                )}
        </Modal>
    );
}
