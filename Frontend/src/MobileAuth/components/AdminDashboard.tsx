import { useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useWindowVirtualizer } from '@tanstack/react-virtual';
import { LogOut, Printer, TrendingUp } from 'lucide-react';

import { Badge, Button, Card, CardHeader, Input, useConfirm, useToast } from '@/components/ui';
import { useAuthStore } from '@/store/useAuthStore';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { staffApi } from '@/api/staff.api';
import { authApi } from '@/api/authService';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { staffKeys } from '@/api/queryKeys';
import { useVirtualScaleReset } from '@/hooks/useVirtualScaleReset';
import { useWindowListOffset } from '@/hooks/useWindowListOffset';
import { todayLocalISO } from '@/lib/date';
import StaffCard, { type EditableField } from '@/MobileAuth/components/StaffCard';

interface AdminDashboardProps {
    workerName: string;
    workerNumber: string;
    role: string;
    onPrintClick: (targetCode?: string) => void;
}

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
    // Window virtualization needs to know where the list starts on the page.
    const listRef = useRef<HTMLDivElement>(null);

    // Whether the list is on screen at all — the empty and loading states
    // render different markup above it, which moves where the list begins.
    const hasRows = !isLoading && filtered.length > 0;

    // The header above the list reflows when the roster loads, when the phone
    // rotates and when the page is zoomed; a stale offset shifts every card by
    // that difference. This used to be a hand-rolled `offsetTop` + `resize`
    // pair here and a second copy in the director's roster, and both were
    // wrong the same way — see the hook.
    const listOffset = useWindowListOffset(listRef, hasRows);

    const virtualizer = useWindowVirtualizer({
        count: filtered.length,
        estimateSize: () => estimateCardHeight(isSuperAdmin),
        overscan: 4,
        scrollMargin: listOffset,
    });

    // Turning the phone sideways makes every card wider and therefore shorter,
    // but the heights measured in portrait survive the rotation — the
    // virtualizer never drops them on its own. No rescale callback here: the
    // estimate above is a constant, so there is nothing to carry across.
    useVirtualScaleReset(listRef, virtualizer, undefined, hasRows);

    // The assignable posts, from the server dictionary rather than the static
    // list — same source the dossier uses (owner decision D-5). The static one
    // offered management roles the backend refuses, so choosing one only ever
    // produced an error.
    const { data: dictionary = [] } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });
    const specOptions = useMemo(
        () => [
            { value: '', label: 'Без посади' },
            ...dictionary.map((s) => ({ value: s.value, label: s.label })),
        ],
        [dictionary],
    );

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
                // Stealth is deliberately NOT sent: the backend now treats an
                // omitted flag as "leave it alone", and only super_admin or a
                // director may send it at all. This panel edits rates and
                // posts; hiding people is the dossier's job.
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

    // Which card is mid-save. The mutation is shared by the whole roster, so
    // its own isPending would freeze every card at once.
    const savingWorkerId = saveMutation.isPending ? saveMutation.variables?.worker.id : undefined;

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
                <p className="text-sm text-ink-muted font-semibold mb-3">Панель керування</p>
                {/* break-words at a smaller phone size: a full name with a
                    patronymic at a flat text-4xl took three lines and still
                    reached past the edge on a 360px screen. */}
                <h1 className="text-3xl sm:text-4xl font-semibold text-ink mb-4 leading-tight break-words">
                    {workerName}
                </h1>
                <Badge tone="accent">
                    {role === 'sub_admin' ? `Бригадир · ID ${workerNumber}` : 'Керівник'}
                </Badge>
            </div>

            {/* Search */}
            <div className="mb-8 w-full">
                <Input
                    placeholder="Пошук (ім'я або ID)…"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                />
            </div>

            {/* Workers List */}
            <div className="flex flex-col flex-grow w-full mb-10">
                {isLoading ? (
                    <div className="text-center text-ink-muted font-semibold py-10 animate-pulse">
                        Завантаження...
                    </div>
                ) : filtered.length === 0 ? (
                    <div className="text-center text-ink-muted font-semibold py-10">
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
                                        // options.scrollMargin, not the local
                                        // variable: the same number, but this
                                        // way render and virtualizer cannot
                                        // disagree for a frame.
                                        transform: `translateY(${virtualRow.start - virtualizer.options.scrollMargin}px)`,
                                    }}
                                >
                                    <StaffCard
                                        worker={w}
                                        isSuperAdmin={isSuperAdmin}
                                        valueOf={valueOf}
                                        setDraft={setDraft}
                                        hasDraft={Boolean(drafts[w.id])}
                                        isSaving={savingWorkerId === w.id}
                                        specOptions={specOptions}
                                        onSave={(worker) => saveMutation.mutate({ worker })}
                                        onPrint={(code) => onPrintClick(code)}
                                    />
                                </div>
                            );
                        })}
                    </div>
                )}
            </div>

            {/* Global Analytics Section */}
            {isSuperAdmin && (
                <Card padding="lg" className="mb-10 w-full">
                    <CardHeader
                        title={
                            <span className="inline-flex items-center gap-2">
                                <TrendingUp size={16} aria-hidden="true" />
                                Глобальна Аналітика
                            </span>
                        }
                        subtitle="Вивантаження зведеного звіту."
                    />

                    <div className="flex flex-col gap-4">
                        <Input
                            label="Дата звіту"
                            type="date"
                            inputSize="lg"
                            value={reportDate}
                            onChange={(e) => setReportDate(e.target.value)}
                        />
                        <Button
                            variant="primary"
                            onClick={() => exportMutation.mutate()}
                            isLoading={exportMutation.isPending}
                        >
                            Завантажити Excel
                        </Button>
                    </div>
                </Card>
            )}

            {/* Footer Buttons */}
            <div className="flex flex-col items-center w-full gap-4 pt-4 pb-2 mt-auto">
                <Button variant="outline" onClick={() => onPrintClick()}>
                    <Printer size={16} aria-hidden="true" />
                    Друкувати для себе
                </Button>

                <Button variant="ghost" onClick={handleLogout}>
                    <LogOut size={16} aria-hidden="true" />
                    Вийти з профілю
                </Button>
            </div>
        </div>
    );
}
