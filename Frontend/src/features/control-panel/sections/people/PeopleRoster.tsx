import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Printer, UserPlus } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Card, EmptyState, Modal } from '@/components/ui';
import BadgeSheetDialog from '@/features/control-panel/sections/people/BadgeSheetDialog';
import PeopleList from '@/features/control-panel/sections/people/PeopleList';
import { placePhotoOnly } from '@/features/control-panel/sections/people/photoOnly';
import ArchivedWorkersPanel from '@/features/staff/ArchivedWorkersPanel';
import DuplicatesPanel from '@/features/staff/DuplicatesPanel';
import IncompleteWorkersPanel from '@/features/staff/IncompleteWorkersPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';
import TraineeEmploymentPanel from '@/features/staff/TraineeEmploymentPanel';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { TRADE_GROUPS, tradeGroupOf, type TradeGroup } from '@/lib/roles';

/** The filters of the one list: who is on it, never a second screen. */
export type RosterFilter = 'working' | 'trainees' | 'archive' | 'duplicates' | 'todo';

type TradeFilter = 'all' | TradeGroup['key'];

interface PeopleRosterProps {
    /**
     * The staff this viewer reads, or null for a viewer with no list at all —
     * the foreman's «Штат» carried the form alone, and so does this.
     */
    workers: StaffMember[] | null;
    /** «Новий працівник»: the sheet with the one registration form (R5). */
    offerNewWorker: boolean;
    /** `mayHandOutTableSignIn` — «Бейджі на A4…», the route's own pair of rights («Т-8», «Ж-16c»). */
    canPrintBadges: boolean;
    /** archive_workers — the chip «Архів». */
    canArchive: boolean;
    /**
     * merge_workers — the chip «Можливі дублі» beside «Архів» («ДЛ-1c», S1),
     * with the count of open pairs. Without the right no request is sent.
     */
    canMerge?: boolean;
    /**
     * The chip «До заповнення» — two worklists, each on its own route's
     * right: the blank cards on `register_workers` (`canSeeIncomplete`), the
     * finished trials on `export_salary` (`canSetEmployment`). The panel
     * passes true only when the viewer holds one of them; false keeps both
     * requests unsent.
     */
    showTodo: boolean;
    /**
     * register_workers — the blank-cards worklist and its count request
     * (`/admin/workers/incomplete` refuses anybody else). The accountant has
     * the chip for the finished trials alone (night smoke, 14.11.2026).
     */
    canSeeIncomplete: boolean;
    /** export_salary — «Оформлення» on the form, «Стажування закінчено» in the worklist. */
    canSetEmployment: boolean;
    /** «Ж-11b»: the session's floor for a date of «Оформлення» (`RegisterWorkerPanel`). */
    earliestKindSince?: string | null | undefined;
    /** Open a person: the drawer, or the page with the blanks to ring (`usePersonOpener`). */
    onOpen: (workerId: number, highlight?: readonly string[]) => void;
    /**
     * edit_any_photo («Ж-16b») - open a person this list hides, for the
     * photograph alone. Given, «Працюють» draws those people too, marked
     * «лише фото»; absent, no request is sent. No other list here has them.
     */
    onOpenPhotoOnly?: ((workerId: number) => void) | undefined;
    /** A person the search or «Розподіл» asked for, opened as if tapped. */
    focusWorkerId?: number | null | undefined;
}

/** The segmented row of one choice: `aria-pressed` buttons, there is no tab panel. */
function Chips<T extends string>({
    label,
    options,
    value,
    onChange,
}: {
    label: string;
    options: readonly { id: T; label: string; count?: number | undefined }[];
    value: T;
    onChange: (next: T) => void;
}) {
    return (
        <div
            role="group"
            aria-label={label}
            className="flex max-w-full flex-wrap gap-1 rounded-md border border-line bg-surface p-1"
        >
            {options.map((option) => (
                <button
                    key={option.id}
                    type="button"
                    aria-pressed={value === option.id}
                    onClick={() => onChange(option.id)}
                    className={`inline-flex min-h-11 items-center gap-2 rounded-sm px-3 text-sm font-semibold whitespace-nowrap transition-colors duration-100 md:min-h-9 ${
                        value === option.id
                            ? 'bg-surface-raised text-ink shadow-1'
                            : 'text-ink-muted hover:text-ink'
                    }`}
                >
                    {option.label}
                    {option.count !== undefined && (
                        <span className="font-mono text-xs text-ink-muted">{option.count}</span>
                    )}
                </button>
            ))}
        </div>
    );
}

/**
 * «Люди › Список» — ONE list of people («Р-27d» 3d-1, P-105b R1/R5).
 *
 * Before, a person lived in two lists and three inner rows: «Люди › Люди»
 * with its five inner tabs and the HR page's «Штат» with its five, the
 * registration form in three places. Now the list is one object and
 * the chips «Працюють · Стажери · Архів · Можливі дублі · До заповнення» say who is on it —
 * filters, not tabs: the frame, the buttons and the trade chips stay put.
 * The trainees' decisions and «Не пройшли» are «Стажування»'s; the posts and
 * the payments are tabs of their own.
 *
 * A tap on a person opens the one card (R4): the drawer, «Відкрити сторінку»
 * in it. A row of «До заповнення» opens the page with the blanks ringed. The
 * order is «посада → прізвище → id» (`PeopleList`, invariant 28).
 */
export default function PeopleRoster({
    workers,
    offerNewWorker,
    canPrintBadges,
    canArchive,
    canMerge = false,
    showTodo,
    canSeeIncomplete,
    canSetEmployment,
    earliestKindSince = null,
    onOpen,
    onOpenPhotoOnly,
    focusWorkerId = null,
}: PeopleRosterProps) {
    const [filter, setFilter] = useState<RosterFilter>('working');
    const [trade, setTrade] = useState<TradeFilter>('all');
    const [sheetOpen, setSheetOpen] = useState(false);
    // «Т-8»: mounted only while open, so closing it drops the sheet's codes.
    const [badgesOpen, setBadgesOpen] = useState(false);

    // The count on «До заповнення», on the keys the two worklists inside it
    // read — opening the chip costs no second request. The finished-trial
    // worklist is behind export_salary, as its route is; the blank cards
    // behind register_workers, as theirs is.
    const incomplete = useQuery({
        queryKey: staffKeys.incompleteWorkers(),
        queryFn: staffApi.getIncompleteWorkers,
        enabled: showTodo && canSeeIncomplete,
    });
    const finishedTrainees = useQuery({
        queryKey: staffKeys.finishedTrainees(),
        queryFn: staffApi.getFinishedTrainees,
        enabled: showTodo && canSetEmployment,
    });
    const todoCount = (incomplete.data?.length ?? 0) + (finishedTrainees.data?.length ?? 0);
    // The chip's count and the panel's first block are one read.
    const duplicates = useQuery({
        queryKey: staffKeys.duplicates(),
        queryFn: staffApi.getDuplicates,
        enabled: canMerge && workers !== null,
    });
    const duplicateCount = duplicates.data?.open.length ?? 0;
    // «Ж-16b»: the people the reader opens for the photograph alone, put where
    // the one order of people has them (`placePhotoOnly`).
    const seesPhotoOnly = onOpenPhotoOnly !== undefined && workers !== null;
    const photoOnly = useQuery({
        queryKey: staffKeys.photoOnly(),
        queryFn: staffApi.getPhotoOnlyPeople,
        enabled: seesPhotoOnly,
    });
    const directory = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        enabled: seesPhotoOnly,
        staleTime: 1000 * 60 * 60,
    });
    const specLabel = useSpecLabels();
    const photoRows = useMemo(() => {
        const listed = new Set((workers ?? []).map((w) => w.id));
        return placePhotoOnly(
            (photoOnly.data ?? []).filter((p) => !listed.has(p.id)),
            workers ?? [],
            directory.data?.posts ?? [],
            specLabel,
        );
    }, [photoOnly.data, workers, directory.data, specLabel]);

    // A person the search or the board named: opened once per ask. The panel
    // puts the ask back to null whenever the search opens, so the same
    // person asked twice is still a change.
    useEffect(() => {
        if (focusWorkerId !== null) onOpen(focusWorkerId);
        // Only a new ask opens; `onOpen` changing identity is not one.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [focusWorkerId]);

    const trainees = useMemo(() => (workers ?? []).filter((w) => w.trial), [workers]);
    const shown = useMemo(() => {
        const base = filter === 'trainees' ? trainees : (workers ?? []);
        return trade === 'all'
            ? base
            : base.filter((w) => tradeGroupOf(w.specialization)?.key === trade);
    }, [workers, trainees, filter, trade]);

    const filters: { id: RosterFilter; label: string; count?: number }[] =
        workers === null
            ? []
            : [
                  {
                      id: 'working',
                      label: 'Працюють',
                      count: workers.length + photoRows.length,
                  },
                  { id: 'trainees', label: 'Стажери', count: trainees.length },
                  ...(canArchive ? [{ id: 'archive' as const, label: 'Архів' }] : []),
                  ...(canMerge
                      ? [
                            {
                                id: 'duplicates' as const,
                                label: 'Можливі дублі',
                                ...(duplicateCount ? { count: duplicateCount } : {}),
                            },
                        ]
                      : []),
                  ...(showTodo
                      ? [
                            {
                                id: 'todo' as const,
                                label: 'До заповнення',
                                ...(todoCount ? { count: todoCount } : {}),
                            },
                        ]
                      : []),
              ];
    const trades: { id: TradeFilter; label: string }[] = [
        { id: 'all', label: 'Усі цехи' },
        ...TRADE_GROUPS.map((group) => ({ id: group.key, label: group.peopleLabel })),
    ];
    const listed = filter === 'working' || filter === 'trainees';

    return (
        <div className="flex min-w-0 flex-col gap-4">
            <div className="flex flex-wrap items-center gap-3">
                {filters.length > 0 && (
                    <Chips
                        label="Кого показати"
                        options={filters}
                        value={filter}
                        onChange={setFilter}
                    />
                )}
                <div className="ml-auto flex flex-wrap gap-2">
                    {canPrintBadges && workers !== null && (
                        <Button variant="outline" onClick={() => setBadgesOpen(true)}>
                            <Printer size={16} aria-hidden="true" />
                            Бейджі на A4…
                        </Button>
                    )}
                    {offerNewWorker && (
                        <Button variant="primary" onClick={() => setSheetOpen(true)}>
                            <UserPlus size={16} aria-hidden="true" />
                            Новий працівник
                        </Button>
                    )}
                </div>
            </div>

            {/* The foreman's «Штат», the form alone: a title and one button
                read as a broken page, so the screen says why there is no list
                and which right opens it — the server's own label for
                view_all_logs (`PERMISSION_LABELS`), the right «Люди» opens on. */}
            {workers === null && offerNewWorker && (
                <p className="max-w-[640px] text-sm text-ink-muted">
                    Список людей вам не відкрито - його бачить той, хто має право «Бачить явку і
                    виробіток усіх». Тут ви додаєте нового працівника.
                </p>
            )}

            {workers !== null && listed && (
                <>
                    <Chips label="Цех" options={trades} value={trade} onChange={setTrade} />
                    <Card padding="sm" className="w-full max-w-[760px]">
                        {shown.length === 0 && filter === 'trainees' && trade === 'all' ? (
                            <EmptyState
                                title="Ніхто зараз не стажується"
                                description="Тут з'являються люди на стажерських посадах: скільки днів відмічено і скільки лишилось."
                            />
                        ) : (
                            <PeopleList
                                workers={shown}
                                selectedId={null}
                                onSelect={(id) => onOpen(id)}
                                // A trade's chip lists the trade: the server
                                // sends no trade with a photo-only row.
                                {...(filter === 'working' &&
                                    trade === 'all' && { photoOnly: photoRows })}
                                onSelectPhotoOnly={onOpenPhotoOnly}
                            />
                        )}
                    </Card>
                </>
            )}

            {filter === 'archive' && canArchive && <ArchivedWorkersPanel />}

            {filter === 'duplicates' && canMerge && workers !== null && (
                <DuplicatesPanel onOpen={(id) => onOpen(id)} />
            )}

            {filter === 'todo' && showTodo && (
                <div className="flex min-w-0 flex-col gap-5">
                    {/* Above the blanks: a finished trial is a person paid the
                        wrong rate today, while a missing phone number waits. */}
                    {canSetEmployment && (
                        <TraineeEmploymentPanel
                            onOpen={(person) => onOpen(person.id, ['employment_kind'])}
                        />
                    )}
                    {canSeeIncomplete && (
                        <IncompleteWorkersPanel
                            onOpen={(person) => onOpen(person.id, person.missing)}
                        />
                    )}
                </div>
            )}

            {workers === null && !offerNewWorker && (
                <EmptyState title="Список людей вам не відкрито" />
            )}

            {offerNewWorker && (
                <Modal
                    isOpen={sheetOpen}
                    onClose={() => setSheetOpen(false)}
                    title="Новий працівник"
                    size="xl"
                >
                    <RegisterWorkerPanel
                        canSetEmployment={canSetEmployment}
                        earliestKindSince={earliestKindSince}
                        inSheet
                        // «ДЛ-1a»: a similar card opens where every card of
                        // this list opens, with the sheet out of its way.
                        canRestore={canArchive}
                        onOpenPerson={(workerId) => {
                            setSheetOpen(false);
                            onOpen(workerId);
                        }}
                    />
                </Modal>
            )}
            {canPrintBadges && badgesOpen && (
                <BadgeSheetDialog onClose={() => setBadgesOpen(false)} />
            )}
        </div>
    );
}
