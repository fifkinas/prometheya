import { useQuery } from '@tanstack/react-query';
import { GraduationCap, UserX } from 'lucide-react';

import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorKeys } from '@/api/queryKeys';
import { EmptyState, TabPanel, Tabs, type TabItem } from '@/components/ui';
import { usePersistentState } from '@/hooks/usePersistentState';
import TraineePromotionsPanel, {
    TraineeStagesPanel,
} from '@/features/control-panel/sections/people/TraineePromotionsPanel';
import FailedTraineesPanel from '@/features/staff/FailedTraineesPanel';

interface PeopleTabProps {
    workers: StaffMember[];
    /** register_workers — the trial questions and the running stages. */
    canRegister: boolean;
    /**
     * Whether the viewer may answer «Не пройшов стажування» — «Груп лідер» and
     * above since 20.09.2026 («Р-17»), from check-session.
     */
    mayEndTrial?: boolean;
    /** archive_workers — «Не пройшли стажування». */
    canArchive: boolean;
    loadData: () => void;
    /** The inner sections this mount draws; one section draws no strip. */
    only?: readonly PeopleSectionId[] | undefined;
}

export type PeopleSectionId = 'trainees' | 'failed';

/**
 * «Люди › Стажування» for a reader behind the panel's door: the decisions due
 * (`TraineePromotionsPanel`), the stages still running, and «Не пройшли».
 *
 * What was «Люди › Люди» with five inner tabs. Since «Р-27d» 3d-1 the list,
 * the registration form and «Архів» are «Люди › Список» (`PeopleRoster`: one
 * list, its chips, the sheet «Новий працівник»), and the person's card is the
 * person page — so only the trainees are left here, and the panel mounts each
 * section on its own, which draws no strip.
 */
export default function PeopleTab({
    workers,
    canRegister,
    mayEndTrial = false,
    canArchive,
    loadData,
    only,
}: PeopleTabProps) {
    // The count beside «Не пройшли стажування», on the key the panel inside
    // uses — so opening it costs no second request. Behind `canArchive`, the
    // right the route asks for: without it the query must not fire a 403.
    const { data: failedTrainees = [] } = useQuery({
        queryKey: directorKeys.failedTrainees(),
        queryFn: adminApi.getFailedTrainees,
        enabled: canArchive,
    });

    const traineesRunning = workers.filter((w) => w.trial && !w.trial.waiting).length;
    const allSections: TabItem[] = [
        ...(canRegister
            ? [
                  {
                      // «Э-4»: the stages still running, «день N з M» each,
                      // and «Завершити стажування зараз» («Э-3»).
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
                      // A category of its own, never inside the archive
                      // («К-N16b», owner 12.09.2026). The count is drawn only
                      // when somebody is in there.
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

    const [storedSection, setSection] = usePersistentState<PeopleSectionId>(
        'people_section_trainees',
        'trainees',
    );
    const section: PeopleSectionId = sections.some((s) => s.id === storedSection)
        ? storedSection
        : ((sections[0]?.id as PeopleSectionId | undefined) ?? 'trainees');
    const nested = sections.length <= 1;

    return (
        <div className="flex flex-col gap-4">
            {sections.length > 1 && (
                <Tabs
                    label="Розділи"
                    tabs={sections}
                    active={section}
                    onChange={(id) => setSection(id as PeopleSectionId)}
                />
            )}

            {canRegister && (
                <TabPanel id="trainees" active={section} nested={nested}>
                    <div className="flex flex-col gap-4">
                        {/* The decisions due, above the stages: a trial that
                            ended is a question the plant is being asked. It
                            renders nothing on the ordinary day. */}
                        <TraineePromotionsPanel
                            workers={workers}
                            loadData={loadData}
                            mayEndTrial={mayEndTrial}
                        />
                        {traineesRunning > 0 ? (
                            <TraineeStagesPanel workers={workers} loadData={loadData} />
                        ) : (
                            <EmptyState
                                title="Ніхто зараз не стажується"
                                description="Тут з'являються люди на стажерських посадах: скільки днів відмічено і скільки лишилось."
                            />
                        )}
                    </div>
                </TabPanel>
            )}

            {canArchive && (
                <TabPanel id="failed" active={section} nested={nested}>
                    <section className="flex flex-col gap-3" aria-label="Не пройшли стажування">
                        <h2 className="m-0 text-lg font-semibold tracking-tight text-ink">
                            Не пройшли стажування
                            {failedTrainees.length > 0 && (
                                <span className="ml-2 font-mono text-sm text-ink-muted">
                                    {failedTrainees.length}
                                </span>
                            )}
                        </h2>
                        <FailedTraineesPanel />
                    </section>
                </TabPanel>
            )}
        </div>
    );
}
