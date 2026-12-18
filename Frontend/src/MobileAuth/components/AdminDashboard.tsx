import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { LogOut, Printer, QrCode, TrendingUp } from 'lucide-react';

import {
    Badge,
    Button,
    Card,
    CardHeader,
    DateField,
    Input,
    Modal,
    useConfirm,
    useToast,
} from '@/components/ui';
import { useLogout } from '@/features/auth/hooks/useLogout';
import { adminApi, type FirstPasswordHour, type StaffMember } from '@/api/admin.api';
import { postOptions, staffApi } from '@/api/staff.api';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { CODE_READ_RULE } from '@/features/auth/signInWords';
import { staffKeys } from '@/api/queryKeys';
import { bundleLabel, getRoleLabel, normalizeRoleKey } from '@/lib/roles';
import { todayLocalISO } from '@/lib/date';
import StaffCard, { type EditableField } from '@/MobileAuth/components/StaffCard';
import { MyBadge } from '@/MobileAuth/components/MyBadge';
import { useMyBadgeOffer } from '@/MobileAuth/hooks/useMyBadgeOffer';

interface AdminDashboardProps {
    workerName: string;
    workerNumber: string;
    role: string;
    /**
     * What that bundle is called, from the server.
     *
     * Null for a session answered by an older backend; the badge then falls
     * back to the local map, which names the seven builtins.
     */
    roleLabel?: string | null;
    /** This session's rights, from check-session — the gate below reads one. */
    permissions?: string[];
    /**
     * Print for one of the cards, or for the reader when called bare.
     *
     * The name rides along since «Л-1d»: the dialog that opens next names the
     * person on every step, and a foreman running fifty stickers answers
     * «Хто ви сьогодні?» about somebody else entirely.
     */
    onPrintClick: (targetCode?: string, targetName?: string) => void;
}

/** Unsaved edits, keyed by worker id, merged over the server's copy. */
type Draft = Partial<Record<EditableField, string | number>>;

export function AdminDashboard({
    workerName,
    workerNumber,
    role,
    roleLabel = null,
    permissions = [],
    onPrintClick,
}: AdminDashboardProps) {
    const logout = useLogout();
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    // «Т-11»: the same server flag as the one-person cabinet decides the button
    // here too. Today every bundle that lands here is management and reads
    // `phone_badge: false`; a director-made bundle that leads the whole plant
    // without the management flag reads true and must get its badge.
    const [badgeOpen, setBadgeOpen] = useState(false);
    // «СК-54»: the code a keeper's promotion answered, held as a state until
    // the person closes it; a toast that leaves on a timer lost it.
    const [codeShown, setCodeShown] = useState<FirstPasswordHour | null>(null);
    const { profile, offersBadge, ownPhoto } = useMyBadgeOffer();

    /**
     * Who sees the whole-plant Excel («Л-2d», fix 7iii).
     *
     * This was `role === 'super_admin'`, which is a name, not a right: the
     * director on a post bundle would lose the card and the programmer never
     * had it. `manage_system` is the same audience said as a right — today's
     * plus the programmer.
     *
     * Deliberately NOT the server's own gate on this export
     * (`download_excel`): every foreman holds that one, and this screen is a
     * foreman's, so reading it here would put the plant's day on his phone.
     * A narrower door than the route behind it is the safe direction.
     */
    const canExportPlantReport = permissions.includes('manage_system');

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

    // The assignable posts, from the server dictionary rather than the static
    // list — same source the dossier uses (owner decision D-5). The static one
    // offered management roles the backend refuses, so choosing one only ever
    // produced an error.
    const { data: directory } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });
    // Judged by the shared rule, like the three other «Посада» dropdowns. This
    // is the one that needed it most: the reader here is a foreman at rank 3,
    // and since «Ж-1b» the dictionary he is offered contains «Директор» and
    // «Керівник зміни» — a save through this panel goes through the same
    // `role_grant_refusal` as the dossier's and would come back 403.
    // «Ж-13»: per card, because the person's present post stays in the list as
    // a disabled row for a reader who cannot move them off it.
    const specOptionsFor = (current: string | null | undefined) => [
        { value: '', label: 'Без посади' },
        ...postOptions(directory, 'assign', current),
    ];

    /** Current value of a field: the unsaved edit if there is one, else the server's. */
    const valueOf = (worker: StaffMember, field: EditableField): string | number =>
        drafts[worker.id]?.[field] ?? worker[field] ?? '';

    const setDraft = (workerId: number, field: EditableField, value: string | number) => {
        setDrafts((prev) => ({ ...prev, [workerId]: { ...prev[workerId], [field]: value } }));
    };

    const saveMutation = useMutation({
        mutationFn: ({ worker }: { worker: StaffMember }) =>
            adminApi.updateWorkerProfile(worker.id, {
                specialization: String(valueOf(worker, 'specialization') || ''),
                // Stealth is deliberately NOT sent: the backend treats an
                // omitted flag as "leave it alone", and only super_admin or a
                // director may send it at all. This panel edits posts; hiding
                // people is the dossier's job.
            }),
        onSuccess: (res, { worker }) => {
            // Drop the draft only once the server has it, then refetch — this
            // is what makes a failed save visible instead of silently lost.
            setDrafts((prev) => {
                const next = { ...prev };
                // eslint-disable-next-line @typescript-eslint/no-dynamic-delete -- dropping one draft from a local copy keyed by worker id
                delete next[worker.id];
                return next;
            });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            // Since D1 a post change resets the personal overlay server-side;
            // the question was asked BEFORE the save (see handleSave). Here we
            // only report what the server did.
            const reset = res.data?.rights_reset;
            if (reset) {
                toast.success(
                    `Права скинуто до базових: ${reset.new_role_label}` +
                        (reset.removed_overrides > 0
                            ? ` (знято особистих змін: ${reset.removed_overrides})`
                            : ''),
                    8000,
                );
                void queryClient.invalidateQueries({
                    queryKey: staffKeys.workerRights(worker.id),
                });
                // «СК-54»: a keeper's promotion opened the hour and answered
                // its code once. This panel has no card to hold it on, so a
                // dialog holds it until the person closes it.
                if (reset.first_password) setCodeShown(reset.first_password);
            }
        },
        onError: (error: Error) => {
            // Was `console.error` — the rate looked saved and was not.
            toast.error(error.message || 'Не вдалося зберегти зміни', 6000);
        },
    });

    // The post here is a picker on a card, so this is the one screen where a
    // post change is nearly a single tap — which is exactly why the rights
    // consequence has to be said out loud, and BEFORE the save: since D1 the
    // server resets the personal overlay and ends the person's sessions.
    const handleSave = async (worker: StaffMember) => {
        const nextSpec = String(valueOf(worker, 'specialization') || '');
        if (nextSpec !== normalizeRoleKey(worker.specialization)) {
            const ok = await confirm({
                title: 'Змінити посаду?',
                message:
                    `${worker.full_name}: ${getRoleLabel(worker.specialization) || 'Без посади'} → ` +
                    `${getRoleLabel(nextSpec) || 'Без посади'}. ` +
                    'Права буде скинуто до базових нової посади, особисті винятки зникнуть. ' +
                    'Активні сесії людини буде завершено - увійти доведеться заново.',
                confirmLabel: 'Змінити посаду',
                danger: true,
            });
            if (!ok) return;
        }
        saveMutation.mutate({ worker });
    };

    // Which card is mid-save. The mutation is shared by the whole roster, so
    // its own isPending would freeze every card at once.
    const savingWorkerId = saveMutation.isPending ? saveMutation.variables?.worker.id : undefined;

    const exportMutation = useMutation({
        mutationFn: () => adminApi.exportDailyShift(reportDate),
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    // Previously: the button "armed" itself for 3 seconds and quietly reverted.
    // Anyone who looked away had no way to tell which state it was in.
    const handleLogout = () =>
        void logout({
            title: 'Вийти з профілю?',
            message: 'Доступ до панелі керування буде закрито.',
            confirmLabel: 'Вийти',
            danger: true,
        });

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
                {/* «Бригадир», and it says so through the same map every other
                    screen names a bundle from rather than as a literal — one
                    place to rename a bundle, not eight.

                    The map knows the seven builtins and nothing about a post
                    bundle, and its caption for «post_12» is deliberately empty
                    — which is right under a name in a roster and wrong here,
                    where it would leave a bare « · ID 28» over the plant's one
                    foreman the morning «Л-2c» moves her. The server sends the
                    bundle's own name, which for a post clone IS the post's
                    name, and `bundleLabel` pairs the two («Л-2d», fix 8). */}
                <Badge tone="accent">{`${bundleLabel(role, roleLabel)} · ID ${workerNumber}`}</Badge>
                {offersBadge && (
                    <Button size="xl" className="mt-6 w-full" onClick={() => setBadgeOpen(true)}>
                        <QrCode size={20} aria-hidden="true" />
                        Мій бейдж
                    </Button>
                )}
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
                    /* A plain list, deliberately — see RosterPanel for the whole
                       story. Window virtualization here shared the same failure:
                       when the viewport does not overlap the measured span the
                       range collapses to the first few cards and the rest of the
                       container is empty. Fifty cards on a phone are cheap, and
                       StaffCard already holds its own state. */
                    <div className="flex flex-col gap-5">
                        {filtered.map((w) => (
                            <StaffCard
                                key={w.id}
                                worker={w}
                                valueOf={valueOf}
                                setDraft={setDraft}
                                isSaving={savingWorkerId === w.id}
                                specOptions={specOptionsFor(normalizeRoleKey(w.specialization))}
                                onSave={(worker) => void handleSave(worker)}
                                onPrint={(code) => onPrintClick(code, w.full_name)}
                            />
                        ))}
                    </div>
                )}
            </div>

            {/* Global Analytics Section */}
            {canExportPlantReport && (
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
                        <DateField
                            label="Дата звіту"
                            inputSize="lg"
                            value={reportDate}
                            onChange={(iso) => setReportDate(iso ?? '')}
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

            <PromotionCodeDialog hour={codeShown} onClose={() => setCodeShown(null)} />

            {badgeOpen && (
                <MyBadge
                    name={workerName}
                    post={profile.data?.specialization_label}
                    photoSrc={ownPhoto('full')}
                    onClose={() => setBadgeOpen(false)}
                />
            )}
        </div>
    );
}

/**
 * The code a keeper's promotion answered («СК-54»), held as a state: open
 * while `hour` is set, closed only by the person pressing «Закрити»,
 * never by a timer, a backdrop tap or Escape.
 */
export function PromotionCodeDialog({
    hour,
    onClose,
}: {
    hour: FirstPasswordHour | null;
    onClose: () => void;
}) {
    return (
        <Modal
            isOpen={hour !== null}
            onClose={onClose}
            title="Код для людини"
            size="sm"
            dismissible={false}
            footer={
                <Button type="button" onClick={onClose}>
                    Закрити
                </Button>
            }
        >
            {hour && (
                <div data-testid="promotion-code">
                    <p className="font-mono text-4xl font-semibold tnum text-ink">
                        {hour.code.slice(0, 3)} {hour.code.slice(3)}
                    </p>
                    <p className="mt-3 text-sm text-ink-muted">{CODE_READ_RULE}</p>
                    <p className="mt-2 text-sm text-ink">
                        Діє до{' '}
                        {new Date(hour.open_until).toLocaleTimeString('uk-UA', {
                            hour: '2-digit',
                            minute: '2-digit',
                            timeZone: 'Europe/Kyiv',
                        })}
                    </p>
                </div>
            )}
        </Modal>
    );
}
