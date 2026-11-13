import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Archive, GraduationCap, Printer, UserPlus, UserX, Users } from 'lucide-react';

import { adminApi, type StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Card, EmptyState, TabPanel, Tabs, type TabItem } from '@/components/ui';
import { usePersistentState } from '@/hooks/usePersistentState';
import BadgeSheetDialog from '@/features/control-panel/sections/people/BadgeSheetDialog';
import PeopleList from '@/features/control-panel/sections/people/PeopleList';
import PersonCard from '@/features/control-panel/sections/people/PersonCard';
import TraineePromotionsPanel, {
    TraineeStagesPanel,
} from '@/features/control-panel/sections/people/TraineePromotionsPanel';
import ArchivedWorkersPanel from '@/features/staff/ArchivedWorkersPanel';
import FailedTraineesPanel from '@/features/staff/FailedTraineesPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';

interface PeopleTabProps {
    workers: StaffMember[];
    liveAttendance: LiveAttendanceRow[];
    /** manage_system — visibility and stealth on the person's card. */
    canManageSystem: boolean;
    /** view_action_logs — the card's «Журнал» tab (since 24.09.2026, «Р-16»). */
    canViewActionLogs: boolean;
    /** Whether the viewer holds `assign_roles` — see MainTab for the split. */
    canAssignRoles: boolean;
    canOverrideAttendance: boolean;
    /** Whether the viewer may add people — «Новий працівник» is absent without it. */
    canRegister: boolean;
    /**
     * Whether the viewer may answer «Не пройшов стажування» — «Груп лідер» and
     * above since 20.09.2026 («Р-17»), from check-session.
     */
    mayEndTrial?: boolean;
    /** archive_workers — «Архівувати», «Повернути» and the «Архів» section. */
    canArchive: boolean;
    /** Whether «Оформлення» is asked for on the registration form (export_salary). */
    canSetEmployment: boolean;
    /** view_production — the person's «Сканування» tab («З-8»). */
    canViewProduction: boolean;
    /** correct_production — the «Сканування» rows open «Змінити виріб» («КЯ-14»). */
    canCorrectProduction?: boolean;
    viewerCode: string | null;
    viewerRole: string;
    /** The viewer's own rank, as the server answered it («Л-2d», fix 8). */
    viewerRank?: number | null;
    /**
     * Whether the stealth switches on a card are live for this viewer, with the
     * server's own sentence when they are not («Л-2d», fix 4).
     */
    stealthGuard?: { editable: boolean; refusal: string | null } | null;
    attDate: string;
    loadData: () => void;
    /**
     * A person the global search asked for, opened as if they had been tapped.
     *
     * The panel puts it back to null every time the palette opens, so asking
     * for the same person twice still registers as a change here.
     */
    focusWorkerId?: number | null;
    /**
     * «Р-27d» 3d-3: the inner sections this mount draws, for the panel's tabs
     * «Список» and «Стажування». One section draws no strip of its own.
     */
    only?: readonly PeopleSectionId[] | undefined;
}

export type PeopleSectionId = 'roster' | 'register' | 'trainees' | 'archive' | 'failed';

/**
 * «Люди» — one section for everything about one person.
 *
 * The owner, 21.08.2026: the panel is «не интуитивно понятный, просто ужас».
 * Part of why was that dealing with a person meant knowing which of three
 * sections they lived in — «Штат» to register them, «HR-календар» to mark them,
 * «Журнал» to see what was done to them — and their dossier opened from a
 * roster in a fourth. A list on the left, the person on the right, and the five
 * things you can want to know as tabs.
 *
 * «HR-календар» stays where it is: it answers a different question — a whole
 * day at once, not a whole person.
 *
 * **The three sections are tabs, not folds.** They used to be two Collapsibles
 * stacked under the roster, and «Архів» was the lower of the two — so reaching
 * it meant scrolling past the entire staff list and a registration form, and
 * it then opened into a card that folded a second time under the same word
 * (owner, 26.08.2026:
 * «чтобы добраться до архива не нужно было листать в самый низ»).
 * A section is not a footnote to the section above it; the strip names all
 * three at the top and each costs one tap from anywhere.
 */
export default function PeopleTab({
    workers,
    liveAttendance,
    canManageSystem,
    canViewActionLogs,
    canAssignRoles,
    canOverrideAttendance,
    canRegister,
    mayEndTrial = false,
    canArchive,
    canSetEmployment,
    canViewProduction,
    canCorrectProduction = false,
    viewerCode,
    viewerRole,
    viewerRank = null,
    stealthGuard = null,
    attDate,
    loadData,
    focusWorkerId = null,
    only,
}: PeopleTabProps) {
    const [selectedId, setSelectedId] = useState<number | null>(null);
    // «Т-8»: mounted only while open, so closing it drops the sheet's codes.
    const [sheetOpen, setSheetOpen] = useState(false);
    // Looked up rather than stored: the roster refetches every couple of
    // minutes, and holding the object would pin a copy from before the last
    // save. Somebody archived while selected simply falls out of the list.
    const selected = workers.find((w) => w.id === selectedId) ?? null;

    // The count beside the fourth tab's name, on the same key the panel
    // inside it uses — so opening the tab costs no second request. Behind
    // `canArchive`, the right the route itself asks for: without it the tab
    // is not drawn and the query must not fire a 403 into the console.
    const { data: failedTrainees = [] } = useQuery({
        queryKey: directorKeys.failedTrainees(),
        queryFn: adminApi.getFailedTrainees,
        enabled: canArchive,
    });

    const traineesRunning = workers.filter((w) => w.trial && !w.trial.waiting).length;
    const allSections: TabItem[] = [
        {
            id: 'roster',
            label: (
                <>
                    <Users size={16} aria-hidden="true" />
                    Штат
                </>
            ),
            badge: workers.length,
        },
        ...(canRegister
            ? [
                  {
                      id: 'register',
                      label: (
                          <>
                              <UserPlus size={16} aria-hidden="true" />
                              Новий працівник
                          </>
                      ),
                  },
                  {
                      // «Э-4»: the stages still running, «день N з M» each,
                      // and «Завершити стажування зараз» («Э-3»). Behind the
                      // same right as the questions above the strip.
                      id: 'trainees',
                      label: (
                          <>
                              <GraduationCap size={16} aria-hidden="true" />
                              Стажування
                          </>
                      ),
                      badge: traineesRunning > 0 ? traineesRunning : undefined,
                  },
              ]
            : []),
        ...(canArchive
            ? [
                  {
                      id: 'archive',
                      label: (
                          <>
                              <Archive size={16} aria-hidden="true" />
                              Архів
                          </>
                      ),
                  },
                  {
                      // A category of its own, beside «Архів» rather than
                      // inside it («К-N16b», owner 12.09.2026:
                      // «не должны в архив попадать»). The count is drawn only
                      // when somebody is in there — a permanent «0» beside a
                      // tab name is a number that says nothing.
                      id: 'failed',
                      label: (
                          <>
                              <UserX size={16} aria-hidden="true" />
                              Не пройшли стажування
                          </>
                      ),
                      badge: failedTrainees.length > 0 ? failedTrainees.length : undefined,
                  },
              ]
            : []),
    ];

    const sections = only
        ? allSections.filter((entry) => only.includes(entry.id as PeopleSectionId))
        : allSections;
    // The trial questions belong where the trainees are: everywhere when the
    // strip is whole, only on «Стажування» when the panel splits it.
    const asksAboutTrials = !only || only.includes('trainees');

    const [storedSection, setSection] = usePersistentState<PeopleSectionId>(
        'people_section',
        'roster',
    );
    // The remembered section may be one this viewer cannot open — a bundle
    // can hold register_workers without archive_workers — so fall back
    // rather than paint an empty panel.
    const section: PeopleSectionId = sections.some((s) => s.id === storedSection)
        ? storedSection
        : ((sections[0]?.id as PeopleSectionId | undefined) ?? 'roster');

    // Adjusted during the render that brings the request in, not from an
    // effect: an effect would draw «Оберіть людину» once and replace it on the
    // next frame, which on a tablet reads as the panel opening and then
    // changing its mind.
    // Starts at null rather than at the incoming value: the section mounts
    // when the panel switches to it, which is AFTER the palette has already
    // named the person, so a request that arrives with the mount is the normal
    // case and has to be honoured too.
    const [lastFocus, setLastFocus] = useState<number | null>(null);
    if (focusWorkerId !== lastFocus) {
        setLastFocus(focusWorkerId);
        if (focusWorkerId !== null) {
            setSelectedId(focusWorkerId);
            // The palette named a person, so the person is what must appear —
            // even if this section was last left on «Архів».
            if (section !== 'roster' && sections.some((s) => s.id === 'roster')) {
                setSection('roster');
            }
        }
    }

    return (
        <div className="flex flex-col gap-4">
            {/* Above the section strip rather than inside «Штат»: a trial that
                ended is a question the plant is being asked, and burying it in
                one of three sections would hide it from whoever last left this
                panel on «Архів». It renders nothing on the ordinary day when
                nobody's trial has ended, so it costs that reader nothing.
                Behind register_workers, which is the right the route itself
                asks for. */}
            {canRegister && asksAboutTrials && (
                <TraineePromotionsPanel
                    workers={workers}
                    loadData={loadData}
                    mayEndTrial={mayEndTrial}
                />
            )}

            {sections.length > 1 && (
                <Tabs
                    label="Розділи"
                    tabs={sections}
                    active={section}
                    onChange={(id) => setSection(id as PeopleSectionId)}
                />
            )}

            <TabPanel id="roster" active={section} nested={sections.length <= 1}>
                {/* «Т-8»: badges for many people at once, on the office
                    printer. Behind register_workers, the route's own right. */}
                {canRegister && (
                    <div className="mb-4 flex justify-end">
                        <Button size="sm" variant="outline" onClick={() => setSheetOpen(true)}>
                            <Printer size={16} aria-hidden="true" />
                            Бейджі на A4…
                        </Button>
                    </div>
                )}
                {/* `grid-cols-1` is `minmax(0, 1fr)`: without it the phone's one
                    implicit column grew to the cards' min-content width and
                    pushed the page to 385px on a 375 screen (16.10.2026). */}
                <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,320px)_minmax(0,1fr)]">
                    <Card padding="sm" className="lg:sticky lg:top-4">
                        <PeopleList
                            workers={workers}
                            selectedId={selectedId}
                            onSelect={setSelectedId}
                        />
                    </Card>

                    {selected ? (
                        // Remounted per person on purpose: the dossier hook
                        // snapshots its subject and the day's marks on mount, and
                        // carrying one person's half-typed correction over to the
                        // next one is exactly the bug the snapshot exists to avoid.
                        <PersonCard
                            key={selected.id}
                            worker={selected}
                            canManageSystem={canManageSystem}
                            canViewActionLogs={canViewActionLogs}
                            canAssignRoles={canAssignRoles}
                            canOverrideAttendance={canOverrideAttendance}
                            canEditContacts={canRegister}
                            // The same right the payroll workbook is behind;
                            // «Оплати» in the panel reads the same rows.
                            canSeePay={canSetEmployment}
                            canViewProduction={canViewProduction}
                            canCorrectProduction={canCorrectProduction}
                            canArchive={canArchive}
                            viewerCode={viewerCode}
                            viewerRole={viewerRole}
                            viewerRank={viewerRank}
                            stealthGuard={stealthGuard}
                            liveAttendance={liveAttendance}
                            attDate={attDate}
                            loadData={loadData}
                            onClosed={() => setSelectedId(null)}
                        />
                    ) : (
                        // No «зліва» and no «праворуч»: the two columns stack
                        // on a phone, so the list is above this and the card
                        // opens in its place. Directions that are wrong on the
                        // device you are holding are worse than no directions.
                        <EmptyState
                            title="Оберіть людину"
                            description="Знайдіть її у списку за прізвищем або за табельним номером — і побачите дані, явку, виробіток, права та журнал."
                        />
                    )}
                </div>
            </TabPanel>

            {canRegister && sheetOpen && <BadgeSheetDialog onClose={() => setSheetOpen(false)} />}

            {canRegister && (
                <TabPanel id="register" active={section} nested={sections.length <= 1}>
                    <RegisterWorkerPanel canSetEmployment={canSetEmployment} />
                </TabPanel>
            )}

            {canRegister && (
                <TabPanel id="trainees" active={section} nested={sections.length <= 1}>
                    {traineesRunning > 0 ? (
                        <TraineeStagesPanel workers={workers} loadData={loadData} />
                    ) : (
                        <EmptyState
                            title="Ніхто зараз не стажується"
                            description="Тут з'являються люди на стажерських посадах: скільки днів відмічено і скільки лишилось."
                        />
                    )}
                </TabPanel>
            )}

            {canArchive && (
                <TabPanel id="archive" active={section} nested={sections.length <= 1}>
                    <ArchivedWorkersPanel />
                </TabPanel>
            )}

            {canArchive && (
                <TabPanel id="failed" active={section} nested={sections.length <= 1}>
                    <FailedTraineesPanel />
                </TabPanel>
            )}
        </div>
    );
}
