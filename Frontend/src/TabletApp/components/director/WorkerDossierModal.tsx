import { useState, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorApi, type LiveAttendanceRow, type ShiftLiveStatus } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { Modal, Switch, useConfirm, useToast } from '@/components/ui';
import {
    REASON_LABELS,
    formatTime,
    shortenName,
} from '@/TabletApp/components/director/director.utils';
import { getRoleLabel, normalizeRoleKey } from '@/lib/roles';

interface WorkerDossierModalProps {
    worker: StaffMember;
    onClose: () => void;
    loadData: () => void;
    liveAttendance: LiveAttendanceRow[];
    liveShifts: ShiftLiveStatus[];
}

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
    onClose,
    loadData,
    liveAttendance,
}: WorkerDossierModalProps) {
    const toast = useToast();
    const confirm = useConfirm();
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
                is_hidden: editData.is_hidden || false,
            });
            onClose();
            loadData();
        } catch (e) {
            setModalError(`❌ ${e instanceof Error ? e.message : "Помилка з'єднання з сервером"}`);
        }
    };

    const handleDeleteWorker = async () => {
        setModalError(null);
        if (worker.system_role === 'super_admin')
            return setModalError('🛡️ Неможливо видалити Творця.');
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
            setModalError(`❌ ${e instanceof Error ? e.message : 'Помилка сервера'}`);
        }
    };

    const handleOverrideSubmit = async () => {
        if (!overrideData?.att_id) return setModalError('❌ Критична помилка: Немає att_id');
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
            setModalError(`❌ ${e instanceof Error ? e.message : 'Помилка перезапису'}`);
        } finally {
            setIsOverriding(false);
        }
    };

    const footer = (
        <div className="flex w-full gap-3">
            <button
                type="button"
                className="flex-[2] rounded-xl bg-success py-4 font-black uppercase tracking-widest text-on-accent transition-transform hover:opacity-90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-success active:scale-95"
                onClick={handleSaveWorker}
            >
                💾 ЗБЕРЕГТИ ДАНІ
            </button>
            <button
                type="button"
                disabled={worker.system_role === 'super_admin'}
                className={`flex-1 rounded-xl py-4 font-black uppercase tracking-widest transition-transform focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger active:scale-95 ${worker.system_role === 'super_admin' ? 'bg-line-strong text-ink-subtle' : 'bg-danger-solid text-white hover:opacity-90'}`}
                onClick={handleDeleteWorker}
            >
                {worker.system_role === 'super_admin' ? '🛡️ ТВОРЕЦЬ' : '🗑️ ВИДАЛИТИ'}
            </button>
        </div>
    );

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            className="max-w-[500px]"
            title={
                <>
                    🕵️‍♂️ ДОСЬЄ:{' '}
                    <span className="text-accent-text">{shortenName(worker.full_name)}</span>
                </>
            }
            footer={footer}
        >
            {modalError && (
                <div
                    role="alert"
                    className="bg-danger/15 text-danger p-3 rounded-xl mb-4 border border-danger/30 text-sm font-bold"
                >
                    {modalError}
                </div>
            )}

            <div className="grid grid-cols-2 gap-4 mb-6">
                <div className="flex flex-col gap-1.5">
                    <span className="text-xs text-ink-muted font-black uppercase tracking-widest">
                        ID-код ✎
                    </span>
                    <input
                        className="w-full bg-canvas text-accent-text border border-accent/50 rounded-xl px-4 py-3 font-black outline-none focus:border-accent transition-colors"
                        value={editData.unique_code}
                        onChange={(e) => setEditData({ ...editData, unique_code: e.target.value })}
                    />
                </div>
                <div className="flex flex-col gap-1.5">
                    <span className="text-xs text-ink-muted font-black uppercase tracking-widest">
                        Посада
                    </span>
                    <select
                        className="w-full bg-canvas text-ink border border-line-strong rounded-xl px-4 py-3 font-bold outline-none focus:border-accent transition-colors cursor-pointer"
                        value={editData.specialization || ''}
                        onChange={(e) =>
                            setEditData({ ...editData, specialization: e.target.value })
                        }
                    >
                        {specOptions.map((s) => (
                            <option key={s.value} value={s.value}>
                                {s.label}
                            </option>
                        ))}
                    </select>
                </div>
            </div>

            {/* ATTENDANCE HISTORY */}
            <div className="bg-surface p-4 rounded-2xl border border-surface-hover mb-6 shadow-inner">
                <span className="text-xs text-info font-black uppercase tracking-widest mb-3 block">
                    📋 Історія відміток (Сьогодні)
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
                                    className={`flex justify-between items-center bg-canvas px-4 py-2.5 rounded-xl border-l-4 ${b.classes}`}
                                >
                                    <span className="text-ink-muted text-sm font-bold">
                                        {shortenName(m.foreman)}
                                    </span>
                                    <span className="font-black text-sm">{b.text}</span>
                                </div>
                            );
                        })}
                    </div>
                ) : (
                    <div className="text-ink-subtle text-sm font-bold italic text-center py-2">
                        Ніхто з бригадирів ще не відмітив працівника.
                    </div>
                )}
            </div>

            {/* ATTENDANCE CORRECTION */}
            {overrideData && (
                <div className="bg-accent/5 p-5 rounded-2xl border border-accent/30 mb-6">
                    <span className="text-xs text-accent-text font-black uppercase tracking-widest mb-4 block">
                        🔧 Корекція явки (Директор)
                    </span>

                    <div className="flex gap-3 mb-4">
                        <button
                            className={`flex-1 py-3 rounded-xl font-black uppercase text-sm transition-colors ${overrideData.is_present ? 'bg-success text-on-accent' : 'bg-surface-hover text-ink-muted'}`}
                            onClick={() =>
                                setOverrideData({
                                    ...overrideData,
                                    is_present: true,
                                    absence_reason: '',
                                })
                            }
                        >
                            Присутній
                        </button>
                        <button
                            className={`flex-1 py-3 rounded-xl font-black uppercase text-sm transition-colors ${!overrideData.is_present ? 'bg-danger-solid text-white' : 'bg-surface-hover text-ink-muted'}`}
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
                        </button>
                    </div>

                    {overrideData.is_present ? (
                        <div className="flex gap-3">
                            <div className="flex-1">
                                <small className="text-xs text-ink-muted font-bold block mb-1">
                                    Годин:
                                </small>
                                <input
                                    type="number"
                                    className="w-full bg-canvas text-ink border border-line-strong rounded-xl px-4 py-3 font-black outline-none focus:border-accent"
                                    value={overrideData.hours === 0 ? '' : overrideData.hours}
                                    onChange={(e) =>
                                        setOverrideData({
                                            ...overrideData,
                                            hours: Number(e.target.value),
                                        })
                                    }
                                />
                            </div>
                            <div className="flex-1">
                                <small className="text-xs text-ink-muted font-bold block mb-1">
                                    Хвилин:
                                </small>
                                <input
                                    type="number"
                                    className="w-full bg-canvas text-ink border border-line-strong rounded-xl px-4 py-3 font-black outline-none focus:border-accent"
                                    value={overrideData.minutes === 0 ? '' : overrideData.minutes}
                                    onChange={(e) =>
                                        setOverrideData({
                                            ...overrideData,
                                            minutes: Number(e.target.value),
                                        })
                                    }
                                />
                            </div>
                        </div>
                    ) : (
                        <div className="mt-2">
                            <small className="text-xs text-ink-muted font-bold block mb-1">
                                Причина відсутності:
                            </small>
                            <select
                                className="w-full bg-canvas text-ink border border-line-strong rounded-xl px-4 py-3 font-bold outline-none focus:border-accent"
                                value={overrideData.absence_reason || 'sick'}
                                onChange={(e) =>
                                    setOverrideData({
                                        ...overrideData,
                                        absence_reason: e.target.value,
                                    })
                                }
                            >
                                <option value="sick">{REASON_LABELS.sick}</option>
                                <option value="vacation">{REASON_LABELS.vacation}</option>
                                <option value="personal">{REASON_LABELS.personal}</option>
                                <option value="truancy">{REASON_LABELS.truancy}</option>
                            </select>
                        </div>
                    )}

                    <button
                        className="w-full mt-5 bg-transparent border-2 border-accent text-accent-text hover:bg-accent hover:text-on-accent py-3 rounded-xl font-black uppercase tracking-wider transition-colors disabled:opacity-50"
                        onClick={handleOverrideSubmit}
                        disabled={isOverriding}
                    >
                        {isOverriding ? '⏳ ЗАПИС...' : 'ПЕРЕЗАПИСАТИ ТАБЕЛЬ'}
                    </button>
                </div>
            )}

            {/* FINANCES */}
            <div className="bg-canvas p-4 rounded-2xl border border-surface-hover mb-6">
                {/* A real button, not a <div onClick>: this is a disclosure block,
                        and without aria-expanded a screen reader does not say whether it
                        is open, while the keyboard cannot reach it at all. */}
                <button
                    type="button"
                    aria-expanded={showPersonalRates}
                    onClick={() => setShowPersonalRates(!showPersonalRates)}
                    className="flex w-full select-none items-center justify-between rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                >
                    <span className="text-xs text-accent-text font-black uppercase tracking-widest">
                        💳 Персональні фінанси (грн)
                    </span>
                    <span aria-hidden="true" className="text-ink-muted">
                        {showPersonalRates ? '▲' : '▼'}
                    </span>
                </button>
                {showPersonalRates && (
                    <div className="grid grid-cols-2 gap-3 mt-4 pt-4 border-t border-surface-hover">
                        <div>
                            <small className="text-xs text-ink-subtle font-bold mb-1 block">
                                Годинна ставка:
                            </small>
                            <input
                                type="number"
                                className="w-full bg-surface text-ink border border-line-strong rounded-lg px-3 py-2 font-bold outline-none focus:border-info"
                                value={editData.hourly_rate ?? 0}
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        hourly_rate: Number(e.target.value),
                                    })
                                }
                            />
                        </div>
                        <div>
                            <small className="text-xs text-ink-subtle font-bold mb-1 block">
                                За 1 Пайку:
                            </small>
                            <input
                                type="number"
                                className="w-full bg-surface text-ink border border-line-strong rounded-lg px-3 py-2 font-bold outline-none focus:border-info"
                                value={editData.rate_solder ?? 0}
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        rate_solder: Number(e.target.value),
                                    })
                                }
                            />
                        </div>
                        <div>
                            <small className="text-xs text-ink-subtle font-bold mb-1 block">
                                За 1 Сварку:
                            </small>
                            <input
                                type="number"
                                className="w-full bg-surface text-ink border border-line-strong rounded-lg px-3 py-2 font-bold outline-none focus:border-info"
                                value={editData.rate_weld ?? 0}
                                onChange={(e) =>
                                    setEditData({ ...editData, rate_weld: Number(e.target.value) })
                                }
                            />
                        </div>
                        <div>
                            <small className="text-xs text-ink-subtle font-bold mb-1 block">
                                За 1 Збірку:
                            </small>
                            <input
                                type="number"
                                className="w-full bg-surface text-ink border border-line-strong rounded-lg px-3 py-2 font-bold outline-none focus:border-info"
                                value={editData.rate_assemble ?? 0}
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        rate_assemble: Number(e.target.value),
                                    })
                                }
                            />
                        </div>
                    </div>
                )}
            </div>

            {/* STEALTH MODE */}
            <Switch
                checked={editData.is_hidden}
                onChange={(checked) => setEditData({ ...editData, is_hidden: checked })}
                label="👁️‍🗨️ Стелс-режим"
                description="Сховати людину з табелів бригадирів"
                className="rounded-2xl border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50"
            />
        </Modal>
    );
}
