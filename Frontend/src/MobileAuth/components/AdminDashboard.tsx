import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useWindowVirtualizer } from '@tanstack/react-virtual';

import { Button, Input, Select, useConfirm, useToast } from '@/components/ui';
import { useAuthStore } from '@/store/useAuthStore';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { authApi } from '@/api/authService';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { staffKeys } from '@/api/queryKeys';
import { todayLocalISO } from '@/lib/date';

interface AdminDashboardProps {
    workerName: string;
    workerNumber: string;
    role: string;
    onPrintClick: (targetCode?: string) => void;
}

const SPECIALIZATIONS = [
    { value: '', label: '-- Без спеціальності --' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'solderer', label: 'Пайщик' },
    { value: 'welder', label: 'Сварщик' },
    { value: 'packer', label: 'Упаковщик' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'assembler', label: 'Оператор позиції комплектування' },
    { value: 'student', label: 'Студент' },
    { value: 'trainee', label: 'Стажер' },
];

/** Editable numeric pay rates, in the order they appear on the card. */
const RATE_FIELDS = [
    { field: 'hourly_rate', label: 'Погодинна (1 год)' },
    { field: 'rate_solder', label: 'Пайка (1 шт)' },
    { field: 'rate_weld', label: 'Сварка (1 шт)' },
    { field: 'rate_assemble', label: 'Збірка (1 шт)' },
] as const;

type RateField = (typeof RATE_FIELDS)[number]['field'];
type EditableField = RateField | 'specialization';

/** Unsaved edits, keyed by worker id, merged over the server's copy. */
type Draft = Partial<Record<EditableField, string | number>>;

/**
 * A rough card height, used only to size the scroll area before the real rows
 * are measured. The financial block roughly doubles the card, hence the split.
 */
const estimateCardHeight = (isSuperAdmin: boolean) => (isSuperAdmin ? 420 : 220);

export function AdminDashboard({
    workerName,
    workerNumber,
    role,
    onPrintClick,
}: AdminDashboardProps) {
    const { clearAuth } = useAuthStore();
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const isSuperAdmin = role === 'super_admin';

    const [search, setSearch] = useState('');
    const [reportDate, setReportDate] = useState<string>(todayLocalISO());
    const [drafts, setDrafts] = useState<Record<number, Draft>>({});

    const { data: staff = [], isLoading } = useStaffQuery();

    const filtered = useMemo(() => {
        const safeSearch = search.trim().toLowerCase();
        if (!safeSearch) return staff;
        return staff.filter((w) => {
            const safeName = (w.full_name || '').toLowerCase();
            const safeCode = (w.unique_code || '').toLowerCase();
            return safeName.includes(safeSearch) || safeCode.includes(safeSearch);
        });
    }, [staff, search]);

    // The list scrolls with the page rather than in a box of its own — a nested
    // scroll area inside a phone screen is a well-known way to trap a thumb.
    // Window virtualization needs to know where the list starts on the page;
    // that offset lives in state because reading `ref.current` during render
    // is a Rules of React violation and the React Compiler is enabled here.
    const listRef = useRef<HTMLDivElement>(null);
    const [listOffset, setListOffset] = useState(0);

    // Whether the list is on screen at all — the empty and loading states
    // render different markup above it, which moves where the list begins.
    const hasRows = !isLoading && filtered.length > 0;

    useLayoutEffect(() => {
        const measure = () => setListOffset(listRef.current?.offsetTop ?? 0);
        measure();
        // The header above the list reflows when the roster loads and when the
        // phone rotates; a stale offset shifts every card by that difference.
        window.addEventListener('resize', measure);
        return () => window.removeEventListener('resize', measure);
    }, [hasRows]);

    const virtualizer = useWindowVirtualizer({
        count: filtered.length,
        estimateSize: () => estimateCardHeight(isSuperAdmin),
        overscan: 4,
        scrollMargin: listOffset,
    });

    /** Current value of a field: the unsaved edit if there is one, else the server's. */
    const valueOf = (worker: StaffMember, field: EditableField): string | number =>
        drafts[worker.id]?.[field] ?? worker[field];

    const setDraft = (workerId: number, field: EditableField, value: string | number) => {
        setDrafts((prev) => ({ ...prev, [workerId]: { ...prev[workerId], [field]: value } }));
    };

    const saveMutation = useMutation({
        mutationFn: ({ worker }: { worker: StaffMember }) =>
            adminApi.updateWorkerProfile(worker.id, {
                specialization: String(valueOf(worker, 'specialization') || ''),
                hourly_rate: Number(valueOf(worker, 'hourly_rate')) || 0,
                rate_solder: Number(valueOf(worker, 'rate_solder')) || 0,
                rate_weld: Number(valueOf(worker, 'rate_weld')) || 0,
                rate_assemble: Number(valueOf(worker, 'rate_assemble')) || 0,
                // Carried through unchanged — omitting it resets the worker to
                // visible, see WorkerProfileUpdate.
                is_hidden: worker.is_hidden,
            }),
        onSuccess: (_data, { worker }) => {
            // Drop the draft only once the server has it, then refetch — this
            // is what makes a failed save visible instead of silently lost.
            setDrafts((prev) => {
                const next = { ...prev };
                // eslint-disable-next-line @typescript-eslint/no-dynamic-delete -- dropping one draft from a local copy keyed by worker id
                delete next[worker.id];
                return next;
            });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        },
        onError: (error: Error) => {
            // Was `console.error` — the rate looked saved and was not.
            toast.error(error.message || 'Не вдалося зберегти зміни', 6000);
        },
    });

    const exportMutation = useMutation({
        mutationFn: () => adminApi.exportDailyShift(reportDate),
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const handleLogout = async () => {
        // Previously: the button "armed" itself for 3 seconds and quietly reverted.
        // Anyone who looked away had no way to tell which state it was in.
        const ok = await confirm({
            title: 'Вийти з профілю?',
            message: 'Доступ до панелі керування буде закрито.',
            confirmLabel: 'Вийти',
            danger: true,
        });
        if (!ok) return;

        try {
            await authApi.logout();
        } finally {
            clearAuth();
        }
    };

    const virtualRows = virtualizer.getVirtualItems();

    return (
        <div className="flex flex-col w-full min-h-screen bg-canvas animate-fade-in">
            {/* Header */}
            <div className="text-center mb-10">
                <p className="text-sm text-ink-muted font-black uppercase tracking-widest mb-3">
                    Панель керування
                </p>
                <h1 className="text-4xl font-black text-ink uppercase mb-4 leading-tight">
                    {workerName}
                </h1>
                <div className="inline-flex items-center bg-surface border-2 border-line-strong px-5 py-2.5 rounded-full">
                    <span className="text-danger font-black text-sm tracking-widest uppercase">
                        {role === 'sub_admin' ? `SUB ADMIN (ID: ${workerNumber})` : 'SUPER ADMIN'}
                    </span>
                </div>
            </div>

            {/* Search */}
            <div className="mb-8 w-full">
                <Input
                    placeholder="Пошук (ім'я або ID)..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                />
            </div>

            {/* Workers List */}
            <div className="flex flex-col flex-grow w-full mb-10">
                {isLoading ? (
                    <div className="text-center text-ink-muted font-bold py-10 uppercase tracking-widest animate-pulse">
                        Завантаження...
                    </div>
                ) : filtered.length === 0 ? (
                    <div className="text-center text-ink-muted font-bold py-10 uppercase tracking-widest">
                        Співробітників не знайдено
                    </div>
                ) : (
                    // Only the cards near the viewport exist in the DOM. The whole
                    // roster used to render at once — with four number inputs per
                    // person for a super admin, that is thousands of nodes on a phone.
                    <div
                        ref={listRef}
                        style={{ height: virtualizer.getTotalSize(), position: 'relative' }}
                    >
                        {virtualRows.map((virtualRow) => {
                            const w = filtered[virtualRow.index];
                            if (!w) return null;
                            return (
                                <div
                                    key={w.id}
                                    data-index={virtualRow.index}
                                    ref={virtualizer.measureElement}
                                    className="absolute left-0 top-0 w-full pb-5"
                                    style={{
                                        transform: `translateY(${virtualRow.start - listOffset}px)`,
                                    }}
                                >
                                    <div className="bg-surface p-6 rounded-[24px] border border-line-strong flex flex-col gap-5 shadow-lg w-full">
                                        <div className="flex flex-col gap-1.5">
                                            <h2 className="text-ink font-black text-xl uppercase tracking-wide leading-tight">
                                                {w.full_name}
                                            </h2>
                                            <div className="text-ink-muted text-sm font-bold flex items-center gap-2">
                                                <span>ID: {w.unique_code}</span>
                                                <span className="text-ink-subtle">|</span>
                                                <span>
                                                    Друк:{' '}
                                                    <span className="text-accent-text">
                                                        {w.today_total} шт.
                                                    </span>
                                                </span>
                                            </div>
                                        </div>

                                        <div className="flex gap-3 items-end w-full">
                                            <Select
                                                aria-label={`Посада: ${w.full_name}`}
                                                value={String(valueOf(w, 'specialization') || '')}
                                                onChange={(e) => {
                                                    setDraft(
                                                        w.id,
                                                        'specialization',
                                                        e.target.value,
                                                    );
                                                    saveMutation.mutate({ worker: w });
                                                }}
                                                options={SPECIALIZATIONS}
                                                className={
                                                    valueOf(w, 'specialization')
                                                        ? 'text-success'
                                                        : ''
                                                }
                                            />

                                            <Button
                                                size="md"
                                                className="shrink-0"
                                                onClick={() => onPrintClick(w.unique_code)}
                                            >
                                                🖨️ Друк
                                            </Button>
                                        </div>

                                        {/* Financial Block (Super Admin Only) */}
                                        {isSuperAdmin && (
                                            <div className="bg-canvas rounded-2xl p-5 border border-line mt-2">
                                                <div className="text-success text-xs font-black uppercase tracking-widest mb-4">
                                                    💳 Персональні ставки (грн)
                                                </div>
                                                <div className="grid grid-cols-2 gap-4">
                                                    {RATE_FIELDS.map((item) => (
                                                        <Input
                                                            key={item.field}
                                                            label={item.label}
                                                            inputSize="sm"
                                                            type="number"
                                                            value={valueOf(w, item.field)}
                                                            onChange={(e) =>
                                                                setDraft(
                                                                    w.id,
                                                                    item.field,
                                                                    e.target.value,
                                                                )
                                                            }
                                                            onBlur={() => {
                                                                if (drafts[w.id])
                                                                    saveMutation.mutate({
                                                                        worker: w,
                                                                    });
                                                            }}
                                                        />
                                                    ))}
                                                </div>
                                            </div>
                                        )}
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                )}
            </div>

            {/* Global Analytics Section */}
            {isSuperAdmin && (
                <div className="bg-surface p-8 rounded-[24px] border border-accent/50 shadow-lg w-full mb-10 flex flex-col gap-6">
                    <div className="text-center">
                        <h2 className="text-xl text-accent-text uppercase font-black tracking-widest mb-2">
                            📊 Глобальна Аналітика
                        </h2>
                        <p className="text-ink-muted text-sm font-bold">
                            Вивантаження зведеного звіту.
                        </p>
                    </div>

                    <div className="flex flex-col gap-4">
                        <Input
                            label="Дата звіту"
                            type="date"
                            inputSize="lg"
                            value={reportDate}
                            onChange={(e) => setReportDate(e.target.value)}
                        />
                        <Button
                            variant="success"
                            onClick={() => exportMutation.mutate()}
                            isLoading={exportMutation.isPending}
                        >
                            Завантажити EXCEL
                        </Button>
                    </div>
                </div>
            )}

            {/* Footer Buttons */}
            <div className="flex flex-col items-center w-full gap-4 pt-4 pb-2 mt-auto">
                <Button
                    variant="outline"
                    className="border-line-strong text-accent-text hover:border-accent"
                    onClick={() => onPrintClick()}
                >
                    🖨️ Друкувати для себе
                </Button>

                <Button variant="ghost" onClick={handleLogout}>
                    🚪 Вийти з профілю
                </Button>
            </div>
        </div>
    );
}
